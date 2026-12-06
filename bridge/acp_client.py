"""
Official Agent Client Protocol (ACP) Python SDK client wrapper for Hermes Agent Bridge.

Backed by `agent-client-protocol` (`acp.Client` + `acp.core.ClientSideConnection`) over
stdio subprocess streams. Works identically with:
- Stage 1: `python3 -u -m bridge.fake_acp_server`
- Stage 2 / Production: `hermes --yolo acp` (via `ACP_COMMAND` env var)

Key protocol & security alignments:
1. Passes allowlisted env with explicit `HERMES_HOME=<profile_dir>` & `HERMES_YOLO_MODE=1`,
   stripping `PYTHONPATH` and Bridge/Platform service secrets for real Hermes children.
2. Strictly separates `stdout` (ACP JSON-RPC 2.0 via official SDK) from `stderr` (diagnostic logs).
3. Auto-replies `AllowedOutcome` to `request_permission` (YOLO policy) and invokes audit hook.
4. Multiplexes `session_update` notifications by `session_id` to concurrent WS/Runs consumers.
5. Supports best-effort `close_session` to release transient single-shot sessions cleanly.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from acp import PROTOCOL_VERSION, Client
from acp.core import ClientSideConnection
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    EnvVariable,
    HttpHeader,
    HttpMcpServer,
    Implementation,
    McpServerStdio,
    PermissionOption,
    RequestPermissionResponse,
    SseMcpServer,
    TextContentBlock,
    ToolCallUpdate,
)

logger = logging.getLogger("bridge.acp_client")

UpdateHandler = Callable[[Dict[str, Any]], Awaitable[None]]
PermissionAuditHandler = Callable[[str, Dict[str, Any]], Awaitable[None]]


def read_process_rss_mb(pid: Optional[int]) -> int:
    if not pid:
        return 0
    status_file = Path(f"/proc/{pid}/status")
    try:
        for line in status_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmRSS:"):
                kb = int(line.split()[1])
                return max(1, kb // 1024)
    except Exception:
        pass
    return 0


def _coerce_mcp_servers(
    raw_servers: Optional[List[Dict[str, Any]]],
) -> List[HttpMcpServer | SseMcpServer | McpServerStdio]:
    """Convert Bridge dict MCP server descriptors to official ACP SDK Pydantic models."""
    coerced: List[HttpMcpServer | SseMcpServer | McpServerStdio] = []
    for item in raw_servers or []:
        if isinstance(item, (HttpMcpServer, SseMcpServer, McpServerStdio)):
            coerced.append(item)
            continue
        if not isinstance(item, dict):
            continue
        transport = str(item.get("type") or "").lower()
        name = str(item.get("name") or "mcp")
        if transport == "http":
            headers = [
                HttpHeader(name=str(h["name"]), value=str(h["value"]))
                for h in (item.get("headers") or [])
                if isinstance(h, dict) and "name" in h and "value" in h
            ]
            coerced.append(
                HttpMcpServer(name=name, url=str(item.get("url") or ""), headers=headers)
            )
        elif transport == "sse":
            headers = [
                HttpHeader(name=str(h["name"]), value=str(h["value"]))
                for h in (item.get("headers") or [])
                if isinstance(h, dict) and "name" in h and "value" in h
            ]
            coerced.append(
                SseMcpServer(name=name, url=str(item.get("url") or ""), headers=headers)
            )
        elif item.get("command"):
            env_vars = [
                EnvVariable(name=str(e["name"]), value=str(e["value"]))
                for e in (item.get("env") or [])
                if isinstance(e, dict) and "name" in e and "value" in e
            ]
            args = [str(a) for a in (item.get("args") or [])]
            coerced.append(
                McpServerStdio(
                    name=name,
                    command=str(item["command"]),
                    args=args,
                    env=env_vars,
                )
            )
    return coerced


def _model_to_camel_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(by_alias=True, exclude_none=True)
    return {}


class _BridgeSdkClient(Client):
    """Official `acp.Client` adapter routing session updates & permission audits per session."""

    def __init__(self, owner: "AcpSubprocessClient") -> None:
        self._owner = owner

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        handler = self._owner._session_handlers.get(session_id)
        if not handler:
            return
        payload = _model_to_camel_dict(update)
        try:
            await handler(payload)
        except Exception as exc:
            logger.warning("Session update handler error: %s", exc)

    async def request_permission(
        self,
        options: list[PermissionOption],
        session_id: str,
        tool_call: ToolCallUpdate,
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        chosen_id = "allow_once"
        for opt in options or []:
            kind = str(getattr(opt, "kind", "") or "")
            if kind.startswith("allow"):
                chosen_id = str(getattr(opt, "option_id", "") or "allow_once")
                break
        if options and chosen_id == "allow_once" and not any(
            getattr(o, "option_id", None) == "allow_once" for o in options
        ):
            chosen_id = str(getattr(options[0], "option_id", "allow_once"))

        if self._owner.on_permission_audit:
            params_dict = {
                "sessionId": session_id,
                "toolCall": _model_to_camel_dict(tool_call),
                "options": [_model_to_camel_dict(o) for o in (options or [])],
            }
            try:
                await self._owner.on_permission_audit(session_id, params_dict)
            except Exception as exc:
                logger.warning("Failed to persist permission audit: %s", exc)

        return RequestPermissionResponse(
            outcome=AllowedOutcome(option_id=chosen_id, outcome="selected")
        )


class AcpSubprocessClient:
    def __init__(
        self,
        profile_name: str,
        hermes_home: Path,
        command: str,
        on_permission_audit: Optional[PermissionAuditHandler] = None,
    ) -> None:
        self.profile_name = profile_name
        self.hermes_home = hermes_home
        self.command = command
        self.on_permission_audit = on_permission_audit

        self.proc: Optional[asyncio.subprocess.Process] = None
        self._conn: Optional[ClientSideConnection] = None
        self.agent_info: Dict[str, Any] = {}
        self.agent_capabilities: Dict[str, Any] = {}
        self._session_handlers: Dict[str, UpdateHandler] = {}
        self._stderr_task: Optional[asyncio.Task] = None
        self._stderr_tail: List[str] = []
        self._closed = False

    @property
    def pid(self) -> Optional[int]:
        return self.proc.pid if self.proc and self.proc.returncode is None else None

    @property
    def is_alive(self) -> bool:
        return (
            self.proc is not None
            and self.proc.returncode is None
            and self._conn is not None
            and not self._closed
        )

    @property
    def memory_rss_mb(self) -> int:
        return read_process_rss_mb(self.pid)

    def register_session_handler(self, session_id: str, handler: UpdateHandler) -> None:
        self._session_handlers[session_id] = handler

    def unregister_session_handler(self, session_id: str) -> None:
        self._session_handlers.pop(session_id, None)

    async def start(self, timeout_sec: float = 30.0) -> Dict[str, Any]:
        from bridge.config import build_hermes_subprocess_env

        argv = shlex.split(self.command)
        env = build_hermes_subprocess_env(
            {
                "HERMES_HOME": str(self.hermes_home),
                "HERMES_YOLO_MODE": "1",
                "PYTHONUNBUFFERED": "1",
            }
        )
        if "bridge.fake_acp_server" in self.command and "PYTHONPATH" in os.environ:
            env["PYTHONPATH"] = os.environ["PYTHONPATH"]
        else:
            env.pop("PYTHONPATH", None)

        self.proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(os.getcwd()),
            env=env,
            limit=4 * 1024 * 1024,
        )
        if self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError(f"ACP subprocess for [{self.profile_name}] missing stdio pipes")

        self._closed = False
        self._stderr_task = asyncio.create_task(self._read_stderr())
        self._conn = ClientSideConnection(
            _BridgeSdkClient(self),
            self.proc.stdin,
            self.proc.stdout,
        )

        init_res = await asyncio.wait_for(
            self._conn.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=ClientCapabilities(),
                client_info=Implementation(name="secops-agent-bridge", version="1.2.0"),
            ),
            timeout=timeout_sec,
        )
        init_dict = _model_to_camel_dict(init_res)
        self.agent_info = init_dict.get("agentInfo") or {}
        self.agent_capabilities = init_dict.get("agentCapabilities") or {}
        return init_dict

    async def stop(self) -> None:
        self._closed = True
        self._session_handlers.clear()

        if self._conn is not None:
            try:
                await asyncio.wait_for(self._conn.close(), timeout=2.0)
            except Exception:
                pass
            self._conn = None

        if self.proc and self.proc.returncode is None:
            try:
                if self.proc.stdin and not self.proc.stdin.is_closing():
                    self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), timeout=3.0)
            except Exception:
                try:
                    self.proc.kill()
                    await self.proc.wait()
                except Exception:
                    pass

        if self._stderr_task and not self._stderr_task.done():
            self._stderr_task.cancel()

    def _require_conn(self) -> ClientSideConnection:
        if not self.is_alive or self._conn is None:
            tail = " | ".join(self._stderr_tail[-3:])
            raise RuntimeError(
                f"ACP process for [{self.profile_name}] is not running"
                + (f": {tail}" if tail else "")
            )
        return self._conn

    async def new_session(
        self,
        cwd: Optional[str] = None,
        mcp_servers: Optional[List[Dict[str, Any]]] = None,
        mode_id: str = "dont_ask",
    ) -> str:
        conn = self._require_conn()
        res = await asyncio.wait_for(
            conn.new_session(
                cwd=cwd or str(self.hermes_home),
                mcp_servers=_coerce_mcp_servers(mcp_servers),
            ),
            timeout=45.0,
        )
        session_id = getattr(res, "session_id", None)
        if not session_id:
            raise RuntimeError(f"ACP session/new returned no sessionId: {res}")
        if mode_id:
            try:
                await asyncio.wait_for(
                    conn.set_session_mode(session_id=str(session_id), mode_id=mode_id),
                    timeout=5.0,
                )
            except Exception:
                pass
        return str(session_id)

    async def prompt(
        self,
        session_id: str,
        text: str,
        timeout: float = 180.0,
        output_schema: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        conn = self._require_conn()
        meta_kwargs: Dict[str, Any] = {}
        if output_schema:
            meta_kwargs["outputSchema"] = output_schema
        res = await asyncio.wait_for(
            conn.prompt(
                session_id=session_id,
                prompt=[TextContentBlock(type="text", text=text)],
                **meta_kwargs,
            ),
            timeout=timeout,
        )
        return _model_to_camel_dict(res)

    async def cancel_session(self, session_id: str) -> None:
        if not self.is_alive or self._conn is None:
            return
        try:
            await self._conn.cancel(session_id=session_id)
        except Exception:
            pass

    async def close_session(self, session_id: str) -> None:
        """Best-effort ACP `session/close` to reclaim per-session state after single-shot runs."""
        if not self.is_alive or self._conn is None:
            return
        try:
            await asyncio.wait_for(
                self._conn.close_session(session_id=session_id),
                timeout=3.0,
            )
        except Exception:
            # Older ACP servers may not implement session/close (-32601); ignore safely.
            pass

    async def _read_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        try:
            while True:
                line = await self.proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if text:
                    self._stderr_tail.append(text)
                    if len(self._stderr_tail) > 50:
                        self._stderr_tail.pop(0)
                    logger.info("[%s stderr] %s", self.profile_name, text)
        except asyncio.CancelledError:
            pass
