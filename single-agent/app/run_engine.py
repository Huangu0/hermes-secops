"""
Single-Shot Cross-Network Runs Engine for single-agent.

Implements:
- Idempotency-Key deduplication
- Strict single ACTIVE_PROFILE enforcement
- Concurrency semaphore + asyncio background execution
- Hybrid `wait_sec` (returns 200 if completed quickly, else 202 Accepted to avoid gateway timeouts)
- Monotonic `seq` / `after_seq` polling events + optional JSON Schema validation
- Cooperative cancellation & optional read-only/read-write knowledge integration
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .acp_runtime import SingleProfileAcpRuntime
from .config import SingleAgentSettings
from .errors import ErrorCode, SingleAgentError, raise_error
from .knowledge.base import KnowledgeAdapter
from .security import redact_sensitive_text
from .store import SingleAgentStore


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_structured_output(raw_text: str, output_schema: Dict[str, Any]) -> Any:
    candidate = (raw_text or "").strip()
    fence_match = re.match(
        r"^```(?:json)?\s*\n(.*?)\n```\s*$", candidate, re.DOTALL | re.IGNORECASE
    )
    if fence_match:
        candidate = fence_match.group(1).strip()
    parsed = json.loads(candidate)
    expected_type = output_schema.get("type")
    if expected_type == "object" and not isinstance(parsed, dict):
        raise ValueError(f"期望 JSON 对象(object)，实际得到 {type(parsed).__name__}")
    if expected_type == "array" and not isinstance(parsed, list):
        raise ValueError(f"期望 JSON 数组(array)，实际得到 {type(parsed).__name__}")
    required_fields = output_schema.get("required") or []
    if isinstance(parsed, dict) and isinstance(required_fields, list):
        missing = [k for k in required_fields if k not in parsed]
        if missing:
            raise ValueError(f"缺少 Schema 必填字段：{', '.join(str(k) for k in missing)}")
    return parsed


def _compose_prompt(
    prompt: str,
    *,
    context: Optional[Dict[str, Any]] = None,
    recent_turns: Optional[List[Dict[str, str]]] = None,
    knowledge_context: str = "",
    output_schema: Optional[Dict[str, Any]] = None,
) -> str:
    sections: List[str] = []
    if recent_turns:
        hist_lines = ["<session_history>"]
        for idx, turn in enumerate(recent_turns, 1):
            hist_lines.append(f"[Turn {idx} User]: {turn['prompt'][:400]}")
            hist_lines.append(f"[Turn {idx} Agent]: {turn['result_text'][:600]}")
        hist_lines.append("</session_history>")
        sections.append("\n".join(hist_lines))
    if knowledge_context:
        sections.append(knowledge_context)
    if context:
        sections.append(
            "<task_context>\n"
            + json.dumps(context, ensure_ascii=False, indent=2)[:8000]
            + "\n</task_context>"
        )
    sections.append(f"<task_prompt>\n{prompt.strip()}\n</task_prompt>")
    if output_schema:
        sections.append(
            "<output_contract>\n必须严格输出合法 JSON（不要附加解释性前后缀），满足以下 JSON Schema：\n"
            + json.dumps(output_schema, ensure_ascii=False)
            + "\n</output_contract>"
        )
    return "\n\n".join(sections)


class SingleAgentRunEngine:
    def __init__(
        self,
        settings: SingleAgentSettings,
        store: SingleAgentStore,
        runtime: SingleProfileAcpRuntime,
        knowledge: KnowledgeAdapter,
    ) -> None:
        self.settings = settings
        self.store = store
        self.runtime = runtime
        self.knowledge = knowledge
        self._sem = asyncio.Semaphore(settings.max_concurrency)
        self._tasks: Dict[str, asyncio.Task] = {}
        self._active_sessions: Dict[str, str] = {}

    def _sanitize_run_view(self, run: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(run)
        if out.get("result_text"):
            out["result_text"] = redact_sensitive_text(
                str(out["result_text"]), self.settings.max_response_bytes
            )
        return out

    async def submit_run(
        self,
        *,
        prompt: str,
        profile: Optional[str] = None,
        session_key: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
        output_schema: Optional[Dict[str, Any]] = None,
        timeout_sec: Optional[int] = None,
        wait_sec: int = 0,
        memory_mode: str = "read_only",
        idempotency_key: Optional[str] = None,
        trace_id: str = "",
    ) -> Tuple[int, Dict[str, Any]]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise_error(400, ErrorCode.BAD_REQUEST, "prompt 不能为空")

        if profile is not None and profile.strip():
            req_profile = profile.strip().lower()
            if req_profile != self.settings.active_profile:
                raise_error(
                    403,
                    ErrorCode.FORBIDDEN,
                    f"单智能体节点已锁定主 Profile [{self.settings.active_profile}]，拒绝跨网调用 [{req_profile}]",
                )

        if memory_mode not in ("read_only", "read_write", "none"):
            raise_error(400, ErrorCode.BAD_REQUEST, f"非法 memory_mode：{memory_mode}")

        idem = (idempotency_key or "").strip()
        if idem:
            existing = self.store.get_run_by_idempotency(idem)
            if existing:
                events = self.store.get_run_events(existing["run_id"], after_seq=0)
                return 200, {
                    "run": self._sanitize_run_view(existing),
                    "events": events,
                    "deduplicated": True,
                }

        clamped_timeout = max(
            10,
            min(
                self.settings.max_timeout_sec,
                int(timeout_sec or self.settings.default_timeout_sec),
            ),
        )
        clamped_wait = max(0, min(self.settings.max_sync_wait_sec, int(wait_sec or 0)))
        clean_session_key = (session_key or "").strip()[:128] or None
        run_id = f"srun-{int(time.time() * 1000) % 10000000}-{uuid.uuid4().hex[:6]}"

        record = {
            "run_id": run_id,
            "idempotency_key": idem or f"auto-{run_id}",
            "trace_id": trace_id,
            "profile": self.settings.active_profile,
            "session_key": clean_session_key,
            "acp_session_id": None,
            "prompt": clean_prompt,
            "context": context or {},
            "output_schema": output_schema or {},
            "memory_mode": memory_mode,
            "timeout_sec": clamped_timeout,
            "status": "queued",
            "created_at": _now_iso(),
        }
        self.store.insert_run(record)
        self.store.append_run_event(
            run_id,
            "run.queued",
            {"profile": self.settings.active_profile, "timeout_sec": clamped_timeout},
        )

        task = asyncio.create_task(self._execute_run(run_id))
        self._tasks[run_id] = task

        if clamped_wait > 0:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=float(clamped_wait))
            except asyncio.TimeoutError:
                pass
            except Exception:
                pass

        latest = self.store.get_run(run_id) or record
        events = self.store.get_run_events(run_id, after_seq=0)
        http_status = (
            200
            if latest["status"] in ("succeeded", "failed", "cancelled", "timed_out")
            else 202
        )
        return http_status, {
            "run": self._sanitize_run_view(latest),
            "events": events,
            "deduplicated": False,
        }

    async def _execute_run(self, run_id: str) -> None:
        t_start = time.perf_counter()
        try:
            async with self._sem:
                run = self.store.get_run(run_id)
                if not run or run["status"] == "cancelled":
                    return

                self.store.update_run(run_id, status="running", started_at=_now_iso())
                self.store.append_run_event(
                    run_id,
                    "run.started",
                    {"profile": self.settings.active_profile},
                )

                # Prefetch session history & knowledge read-only context
                recent_turns = (
                    self.store.get_recent_session_turns(run["session_key"], limit=5)
                    if run.get("session_key")
                    else []
                )
                knowledge_ctx = ""
                if run.get("memory_mode") != "none":
                    try:
                        knowledge_ctx = await self.knowledge.build_prompt_context(run["prompt"], top_k=4)
                    except Exception:
                        knowledge_ctx = ""

                # If continuing a session, check last ACP session ID
                resume_acp_id: Optional[str] = None
                if run.get("session_key"):
                    sess = self.store.get_session(run["session_key"])
                    if sess and sess.get("last_acp_session_id"):
                        resume_acp_id = str(sess["last_acp_session_id"])

                full_prompt = _compose_prompt(
                    run["prompt"],
                    context=run.get("context"),
                    recent_turns=recent_turns if not resume_acp_id else None,
                    knowledge_context=knowledge_ctx,
                    output_schema=run.get("output_schema"),
                )

                chunks: List[str] = []

                def _on_opened(sid: str) -> None:
                    self._active_sessions[run_id] = sid
                    self.store.update_run(run_id, acp_session_id=sid)
                    if run.get("session_key"):
                        self.store.update_session_acp_id(run["session_key"], sid)

                async with self.runtime.open_session(
                    resume_id=resume_acp_id, on_opened=_on_opened
                ) as (sid, queue):
                    async for ev_name, ev_data in self.runtime.prompt_and_stream(
                        sid,
                        queue,
                        full_prompt,
                        timeout_sec=float(run["timeout_sec"]),
                        output_schema=run.get("output_schema") or None,
                    ):
                        if ev_name == "message.delta":
                            chunks.append(str(ev_data.get("delta") or ""))
                        elif ev_name in ("tool.call", "tool.result"):
                            self.store.append_run_event(run_id, ev_name, ev_data)
                        elif ev_name == "prompt.done":
                            stop_reason = str(ev_data.get("stop_reason") or "end_turn")
                            if stop_reason == "cancelled":
                                raise asyncio.CancelledError()

                final_text = redact_sensitive_text(
                    "".join(chunks).strip(), self.settings.max_response_bytes
                )
                structured_out: Any = None
                schema = run.get("output_schema") or {}
                if schema:
                    try:
                        structured_out = validate_structured_output(final_text, schema)
                    except Exception as exc:
                        dur_ms = int((time.perf_counter() - t_start) * 1000)
                        self.store.update_run(
                            run_id,
                            status="failed",
                            result_text=final_text,
                            error_code=ErrorCode.SCHEMA_PARSE_FAILED.value,
                            error_message=str(exc),
                            duration_ms=dur_ms,
                            finished_at=_now_iso(),
                        )
                        self.store.append_run_event(
                            run_id,
                            "run.failed",
                            {"error_code": ErrorCode.SCHEMA_PARSE_FAILED.value, "error": str(exc)},
                        )
                        return

                dur_ms = int((time.perf_counter() - t_start) * 1000)
                updated = self.store.update_run(
                    run_id,
                    status="succeeded",
                    result_text=final_text,
                    structured_output=structured_out,
                    duration_ms=dur_ms,
                    finished_at=_now_iso(),
                )
                self.store.append_run_event(
                    run_id,
                    "run.completed",
                    {"duration_ms": dur_ms, "result_preview": final_text[:300]},
                )
                if updated and updated.get("memory_mode") == "read_write":
                    await self.knowledge.enqueue_ingest(updated)

        except asyncio.TimeoutError:
            dur_ms = int((time.perf_counter() - t_start) * 1000)
            self.store.update_run(
                run_id,
                status="timed_out",
                error_code=ErrorCode.EXECUTION_TIMEOUT.value,
                error_message="单次任务执行超时",
                duration_ms=dur_ms,
                finished_at=_now_iso(),
            )
            self.store.append_run_event(
                run_id,
                "run.timed_out",
                {"error_code": ErrorCode.EXECUTION_TIMEOUT.value, "duration_ms": dur_ms},
            )
        except asyncio.CancelledError:
            dur_ms = int((time.perf_counter() - t_start) * 1000)
            self.store.update_run(
                run_id,
                status="cancelled",
                error_message="任务已取消",
                duration_ms=dur_ms,
                finished_at=_now_iso(),
            )
            self.store.append_run_event(run_id, "run.cancelled", {"duration_ms": dur_ms})
        except SingleAgentError as exc:
            dur_ms = int((time.perf_counter() - t_start) * 1000)
            self.store.update_run(
                run_id,
                status="failed",
                error_code=exc.code,
                error_message=exc.message,
                duration_ms=dur_ms,
                finished_at=_now_iso(),
            )
            self.store.append_run_event(
                run_id,
                "run.failed",
                {"error_code": exc.code, "error": exc.message},
            )
        except Exception as exc:
            dur_ms = int((time.perf_counter() - t_start) * 1000)
            self.store.update_run(
                run_id,
                status="failed",
                error_code=ErrorCode.EXECUTION_FAILED.value,
                error_message=str(exc),
                duration_ms=dur_ms,
                finished_at=_now_iso(),
            )
            self.store.append_run_event(
                run_id,
                "run.failed",
                {"error_code": ErrorCode.EXECUTION_FAILED.value, "error": str(exc)},
            )
        finally:
            self._active_sessions.pop(run_id, None)
            self._tasks.pop(run_id, None)

    def get_run_with_events(self, run_id: str, *, after_seq: int = 0) -> Dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise_error(404, ErrorCode.NOT_FOUND, f"任务 [{run_id}] 不存在")
        events = self.store.get_run_events(run_id, after_seq=after_seq)
        return {
            "run": self._sanitize_run_view(run),
            "after_seq": max(0, int(after_seq)),
            "last_seq": run["last_seq"],
            "has_more": run["status"] in ("queued", "running"),
            "events": events,
        }

    async def cancel_run(self, run_id: str) -> Dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise_error(404, ErrorCode.NOT_FOUND, f"任务 [{run_id}] 不存在")
        if run["status"] in ("succeeded", "failed", "cancelled", "timed_out"):
            return {"run": self._sanitize_run_view(run), "cancelled": False}

        acp_sid = self._active_sessions.get(run_id) or run.get("acp_session_id")
        if acp_sid:
            await self.runtime.cancel_session(acp_sid)
        task = self._tasks.get(run_id)
        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except BaseException:
                pass
        updated = self.store.get_run(run_id) or run
        if updated["status"] in ("queued", "running"):
            updated = self.store.update_run(
                run_id, status="cancelled", error_message="任务已人工取消", finished_at=_now_iso()
            ) or updated
            self.store.append_run_event(run_id, "run.cancelled", {})
        return {"run": self._sanitize_run_view(updated), "cancelled": True}

    def list_runs(
        self,
        *,
        status: Optional[str] = None,
        session_key: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        res = self.store.list_runs(status=status, session_key=session_key, limit=limit, offset=offset)
        res["items"] = [self._sanitize_run_view(r) for r in res["items"]]
        return res

    def active_counts(self) -> Dict[str, int]:
        return {
            "in_flight": len(self._tasks),
            "max_concurrency": self.settings.max_concurrency,
        }
