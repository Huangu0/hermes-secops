"""
Real ACP Subprocess Pool Manager for Hermes Agent Bridge (v1.2).

Responsibilities:
- Boot `tier == "resident"` profiles (`incident-triage`) on startup.
- Lazy-start `tier == "on_demand"` profiles on first WS turn or single-shot task.
- Enforce `MAX_ACP_PROCESSES` with LRU eviction of idle on-demand processes, or raise 503 POOL_EXHAUSTED.
- Mirror shared skills to `HERMES_HOME/skills/` before launch.
- Mark running profiles as `pending_recycle` upon config change and drain gracefully when active_sessions == 0 and active_tasks == 0.
- Provide live PID and `/proc/<pid>/status` VmRSS telemetry.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from backend.errors import ErrorCode, raise_api_error
from bridge.acp_client import AcpSubprocessClient
from bridge.config import bridge_settings
from bridge.storage import storage

logger = logging.getLogger("bridge.process_pool")


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class ProfileProcessSlot:
    profile_name: str
    client: Optional[AcpSubprocessClient] = None
    status: str = "stopped"  # stopped | running | pending_recycle
    active_sessions: int = 0
    active_tasks: int = 0
    pending_config_change: bool = False
    last_active_at: str = field(default_factory=_now_iso)
    # Map acp_session_id -> context dict for permission audit attribution
    session_context: Dict[str, Dict[str, str]] = field(default_factory=dict)


class AcpProcessPool:
    def __init__(self) -> None:
        self.slots: Dict[str, ProfileProcessSlot] = {}
        self._lock = asyncio.Lock()
        self._recycling: set[str] = set()

    def _slot(self, profile_name: str) -> ProfileProcessSlot:
        if profile_name not in self.slots:
            self.slots[profile_name] = ProfileProcessSlot(profile_name=profile_name)
        return self.slots[profile_name]

    def get_runtime_info(self, profile_name: str) -> Dict[str, Any]:
        slot = self._slot(profile_name)
        alive = slot.client is not None and slot.client.is_alive
        if not alive and slot.status in ("running", "pending_recycle"):
            slot.status = "stopped"
            slot.client = None
        return {
            "status": slot.status if alive else "stopped",
            "pid": slot.client.pid if alive and slot.client else None,
            "active_sessions": slot.active_sessions,
            "active_tasks": slot.active_tasks,
            "memory_rss_mb": slot.client.memory_rss_mb if alive and slot.client else 0,
            "last_active_at": slot.last_active_at,
            "pending_config_change": slot.pending_config_change,
        }

    def hydrate_profile(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        return {**cfg, "runtime": self.get_runtime_info(cfg["name"])}

    def bind_session_audit_context(
        self,
        profile_name: str,
        acp_session_id: str,
        target_type: str,
        target_id: str,
        user_id: str,
    ) -> None:
        slot = self._slot(profile_name)
        slot.session_context[acp_session_id] = {
            "target_type": target_type,
            "target_id": target_id,
            "user_id": user_id,
        }

    async def _on_permission_audit(
        self, profile_name: str, session_id: str, params: Dict[str, Any]
    ) -> None:
        slot = self._slot(profile_name)
        ctx = slot.session_context.get(
            session_id,
            {"target_type": "conversation", "target_id": session_id, "user_id": "system"},
        )
        tc = params.get("toolCall") or {}
        title = str(tc.get("title") or "tool")
        raw_input = tc.get("rawInput") or {}
        cmd = str(raw_input.get("command") or raw_input or title)[:200]
        tool_name = title.split("：")[-1].split("(")[0].strip() or "tool"
        meta_list = storage.list_toolsets_metadata()
        meta = next((t for t in meta_list if t["id"] == tool_name), None)
        risk = meta["risk_level"] if meta else "medium"
        storage.record_permission_log(
            target_type=ctx["target_type"],
            target_id=ctx["target_id"],
            profile=profile_name,
            user_id=ctx["user_id"],
            tool_name=tool_name,
            args_summary=cmd,
            risk_level=risk,
            decision="yolo_auto_allow",
        )

    async def startup_residents(self) -> None:
        for cfg in storage.list_profile_configs():
            if cfg.get("enabled", True) and cfg.get("tier") == "resident":
                try:
                    await self.ensure_started(cfg["name"])
                    logger.info("Resident ACP profile [%s] booted", cfg["name"])
                except Exception as exc:
                    logger.error("Failed to boot resident profile [%s]: %s", cfg["name"], exc)

    async def shutdown_all(self) -> None:
        for slot in list(self.slots.values()):
            if slot.client:
                await slot.client.stop()
                slot.client = None
                slot.status = "stopped"

    def is_stopped(self, profile_name: str) -> bool:
        slot = self._slot(profile_name)
        return not (slot.client and slot.client.is_alive)

    async def ensure_started(self, profile_name: str) -> Tuple[bool, AcpSubprocessClient]:
        async with self._lock:
            cfg = storage.get_profile_config(profile_name)
            if not cfg.get("enabled", True):
                raise_api_error(
                    503,
                    ErrorCode.AGENT_UNAVAILABLE,
                    f"智能体 [{profile_name}] 已停用",
                    {"profile": profile_name},
                )

            slot = self._slot(profile_name)
            if slot.client and slot.client.is_alive:
                slot.last_active_at = _now_iso()
                return False, slot.client

            # Enforce process pool cap with LRU eviction of idle on-demand processes
            running_slots = [
                s
                for s in self.slots.values()
                if s.client and s.client.is_alive
            ]
            if len(running_slots) >= bridge_settings.max_processes:
                evictable = []
                for s in running_slots:
                    try:
                        s_cfg = storage.get_profile_config(s.profile_name)
                        is_resident = s_cfg.get("tier") == "resident"
                    except Exception:
                        is_resident = False
                    if s.active_sessions == 0 and s.active_tasks == 0 and not is_resident:
                        evictable.append(s)

                if not evictable:
                    raise_api_error(
                        503,
                        ErrorCode.POOL_EXHAUSTED,
                        "当前活跃智能体已达 ACP 进程池上限，请稍后再试或使用已在线智能体",
                        {
                            "max_processes": bridge_settings.max_processes,
                            "active_profiles": [s.profile_name for s in running_slots],
                        },
                    )
                evictable.sort(key=lambda s: s.last_active_at)
                victim = evictable[0]
                logger.info("Evicting idle on-demand ACP profile [%s]", victim.profile_name)
                if victim.client:
                    await victim.client.stop()
                victim.client = None
                victim.status = "stopped"

            # Auto mirror sync shared skills into HERMES_HOME/skills/ before spawn
            storage.mirror_shared_skills_to_profile(profile_name)

            pdir = storage.profile_dir(profile_name)
            client = AcpSubprocessClient(
                profile_name=profile_name,
                hermes_home=pdir,
                command=bridge_settings.acp_command,
                on_permission_audit=lambda sid, params: self._on_permission_audit(
                    profile_name, sid, params
                ),
            )
            try:
                await client.start(timeout_sec=bridge_settings.cold_start_timeout_sec)
            except asyncio.TimeoutError:
                await client.stop()
                raise_api_error(
                    504,
                    ErrorCode.COLD_START_TIMEOUT,
                    f"拉起 [{profile_name}] ACP 进程超时（>{bridge_settings.cold_start_timeout_sec}s）",
                    {"profile": profile_name},
                )
            except Exception as exc:
                await client.stop()
                raise_api_error(
                    503,
                    ErrorCode.AGENT_UNAVAILABLE,
                    f"拉起 [{profile_name}] ACP 进程失败：{exc}",
                    {"profile": profile_name},
                )

            slot.client = client
            slot.status = "running"
            slot.pending_config_change = False
            slot.last_active_at = _now_iso()
            return True, client

    def mark_pending_recycle(self, profile_name: str) -> None:
        slot = self._slot(profile_name)
        if slot.client and slot.client.is_alive:
            slot.pending_config_change = True
            slot.status = "pending_recycle"

    async def restart_profile(self, profile_name: str) -> Dict[str, Any]:
        async with self._lock:
            slot = self._slot(profile_name)
            if slot.client:
                await slot.client.stop()
                slot.client = None
                slot.status = "stopped"
        await self.ensure_started(profile_name)
        return self.hydrate_profile(storage.get_profile_config(profile_name))

    async def stop_profile(self, profile_name: str) -> None:
        async with self._lock:
            slot = self._slot(profile_name)
            if slot.client:
                await slot.client.stop()
                slot.client = None
            slot.status = "stopped"
            slot.pending_config_change = False

    async def acquire_activity(self, profile_name: str, kind: str) -> None:
        slot = self._slot(profile_name)
        if kind == "session":
            slot.active_sessions += 1
        else:
            slot.active_tasks += 1
        slot.last_active_at = _now_iso()

    async def _safe_recycle_profile(self, profile_name: str) -> None:
        try:
            await self.restart_profile(profile_name)
        except Exception as exc:
            logger.error("Failed to recycle ACP profile [%s]: %s", profile_name, exc)
        finally:
            self._recycling.discard(profile_name)

    async def release_activity(self, profile_name: str, kind: str) -> None:
        slot = self._slot(profile_name)
        if kind == "session" and slot.active_sessions > 0:
            slot.active_sessions -= 1
        elif kind == "task" and slot.active_tasks > 0:
            slot.active_tasks -= 1
        slot.last_active_at = _now_iso()

        # Drain complete -> recycle asynchronously so caller task cancellation
        # (e.g. WebSocketDisconnect right after turn_end) cannot abort restart mid-flight.
        if (
            slot.status == "pending_recycle"
            and slot.active_sessions == 0
            and slot.active_tasks == 0
            and profile_name not in self._recycling
        ):
            self._recycling.add(profile_name)
            logger.info("Drained [%s]; recycling ACP process to apply config", profile_name)
            recycle_task = asyncio.create_task(self._safe_recycle_profile(profile_name))
            await asyncio.shield(recycle_task)


process_pool = AcpProcessPool()
