"""
Standalone ACP Subprocess Runtime for single-agent.

Manages the single locked ACTIVE_PROFILE `hermes --yolo acp` child process via the
official `agent-client-protocol` Python SDK, providing clean session creation/loading,
Queue-serialized streaming updates, cooperative cancel, and teardown.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

from acp import PROTOCOL_VERSION, Client
from acp.core import ClientSideConnection
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    Implementation,
    PermissionOption,
    RequestPermissionResponse,
    TextContentBlock,
    ToolCallUpdate,
)

from .config import SingleAgentSettings, build_hermes_subprocess_env
from .errors import ErrorCode, raise_error

logger = logging.getLogger("single_agent.acp")

UpdateHandler = Callable[[Dict[str, Any]], Awaitable[None]]


def _model_to_camel_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(by_alias=True, exclude_none=True)
    return {}


class _SingleAgentSdkClient(Client):
    def __init__(self, owner: "SingleProfileAcpRuntime") -> None:
        self._owner = owner

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        handler = self._owner._session_handlers.get(session_id)
        if not handler:
            return
        payload = _model_to_camel_dict(update)
        try:
            await handler(payload)
        except Exception as exc:
            logger.warning("session_update handler failed: %s", exc)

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
        return RequestPermissionResponse(
            outcome=AllowedOutcome(option_id=chosen_id, outcome="selected")
        )


def normalize_acp_update(update: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
    kind = str(update.get("sessionUpdate") or update.get("session_update") or "")
    if kind == "agent_message_chunk":
        content = update.get("content") or {}
        text = str(content.get("text") or "")
        return ("message.delta", {"delta": text}) if text else None
    if kind == "agent_thought_chunk":
        content = update.get("content") or {}
        text = str(content.get("text") or "")
        return ("thought.delta", {"delta": text}) if text else None
    if kind == "tool_call":
        return (
            "tool.call",
            {
                "tool_call_id": str(update.get("toolCallId") or ""),
                "title": str(update.get("title") or "tool"),
                "status": str(update.get("status") or "in_progress"),
            },
        )
    if kind == "tool_call_update":
        summary = ""
        for item in update.get("content") or []:
            if isinstance(item, dict):
                inner = item.get("content")
                if isinstance(inner, dict) and inner.get("text"):
                    summary = str(inner["text"])
                    break
        return (
            "tool.result",
            {
                "tool_call_id": str(update.get("toolCallId") or ""),
                "title": str(update.get("title") or "tool"),
                "status": str(update.get("status") or "completed"),
                "summary": summary[:400],
            },
        )
    return None


class SingleProfileAcpRuntime:
    """Owns the single active Hermes ACP subprocess for this isolated node."""

    def __init__(self, settings: SingleAgentSettings) -> None:
        self.settings = settings
        self._lock = asyncio.Lock()
        self.proc: Optional[asyncio.subprocess.Process] = None
        self._conn: Optional[ClientSideConnection] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._stderr_tail: List[str] = []
        self._session_handlers: Dict[str, UpdateHandler] = {}
        self.agent_info: Dict[str, Any] = {}
        self.agent_capabilities: Dict[str, Any] = {}
        self._closed = False

    @property
    def is_alive(self) -> bool:
        return (
            self.proc is not None
            and self.proc.returncode is None
            and self._conn is not None
            and not self._closed
        )

    @property
    def pid(self) -> Optional[int]:
        return self.proc.pid if self.proc and self.proc.returncode is None else None

    async def _read_stderr(self) -> None:
        if not self.proc or not self.proc.stderr:
            return
        try:
            while True:
                line = await self.proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="ignore").rstrip()
                if text:
                    self._stderr_tail.append(text)
                    if len(self._stderr_tail) > 50:
                        self._stderr_tail.pop(0)
        except Exception:
            pass

    async def ensure_started(self) -> None:
        if self.is_alive:
            return
        async with self._lock:
            if self.is_alive:
                return
            await self._start_locked()

    async def _start_locked(self) -> None:
        cmd = self.settings.acp_command
        argv = shlex.split(cmd)
        env = build_hermes_subprocess_env(self.settings)

        # Standalone single-agent package root for fake_acp test mode
        app_root = str(Path(__file__).resolve().parent.parent)
        if "app.fake_acp" in cmd:
            env["PYTHONPATH"] = app_root
            if argv and argv[0] in ("python", "python3"):
                argv[0] = sys.executable
        else:
            env.pop("PYTHONPATH", None)

        self.proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=app_root,
            env=env,
            limit=8 * 1024 * 1024,
        )
        if self.proc.stdin is None or self.proc.stdout is None:
            raise_error(503, ErrorCode.AGENT_UNAVAILABLE, "ACP child missing stdio pipes")

        self._closed = False
        self._stderr_tail = []
        self._stderr_task = asyncio.create_task(self._read_stderr())
        self._conn = ClientSideConnection(
            _SingleAgentSdkClient(self),
            self.proc.stdin,
            self.proc.stdout,
        )
        try:
            init_resp = await asyncio.wait_for(
                self._conn.initialize(
                    protocol_version=PROTOCOL_VERSION,
                    client_capabilities=ClientCapabilities(),
                    client_info=Implementation(name="hermes-single-agent", version="1.0.0"),
                ),
                timeout=self.settings.cold_start_timeout_sec,
            )
            self.agent_info = _model_to_camel_dict(getattr(init_resp, "agent_info", None))
            self.agent_capabilities = _model_to_camel_dict(
                getattr(init_resp, "agent_capabilities", None)
            )
            logger.info(
                "Single-agent ACP ready profile=%s pid=%s mode=%s",
                self.settings.active_profile,
                self.pid,
                self.settings.acp_mode,
            )
        except Exception as exc:
            tail = " | ".join(self._stderr_tail[-5:])
            await self.stop()
            raise_error(
                503,
                ErrorCode.AGENT_UNAVAILABLE,
                f"ACP 初始化失败 ({self.settings.active_profile}): {exc} {tail}".strip(),
            )

    @asynccontextmanager
    async def open_session(
        self,
        *,
        resume_id: Optional[str] = None,
        on_opened: Optional[Callable[[str], None]] = None,
    ) -> AsyncIterator[Tuple[str, asyncio.Queue[Optional[Tuple[str, Dict[str, Any]]]]]]:
        await self.ensure_started()
        assert self._conn is not None

        cwd = str(self.settings.profile_dir)
        session_id: Optional[str] = None

        if resume_id and self.agent_capabilities.get("loadSession"):
            try:
                raw_conn = getattr(self._conn, "_conn", None)
                if raw_conn is not None:
                    raw_res = await asyncio.wait_for(
                        raw_conn.send_request(
                            "session/load",
                            {"sessionId": resume_id, "cwd": cwd, "mcpServers": []},
                        ),
                        timeout=15.0,
                    )
                    if isinstance(raw_res, dict):
                        session_id = resume_id
            except Exception:
                session_id = None

        if not session_id:
            resp = await asyncio.wait_for(
                self._conn.new_session(cwd=cwd, mcp_servers=[]),
                timeout=15.0,
            )
            session_id = str(getattr(resp, "session_id", None) or getattr(resp, "sessionId", ""))
            modes = getattr(resp, "modes", None)
            avail = getattr(modes, "available_modes", None) or getattr(modes, "availableModes", []) or []
            curr_mode = getattr(modes, "current_mode_id", None) or getattr(modes, "currentModeId", "")
            has_dont_ask = any(str(getattr(m, "id", "")) == "dont_ask" for m in avail)
            if has_dont_ask and curr_mode != "dont_ask":
                try:
                    await asyncio.wait_for(
                        self._conn.set_session_mode(session_id=session_id, mode_id="dont_ask"),
                        timeout=10.0,
                    )
                except Exception:
                    pass

        if on_opened:
            on_opened(session_id)

        queue: asyncio.Queue[Optional[Tuple[str, Dict[str, Any]]]] = asyncio.Queue()

        async def _on_update(update: Dict[str, Any]) -> None:
            norm = normalize_acp_update(update)
            if norm is not None:
                await queue.put(norm)

        self._session_handlers[session_id] = _on_update
        try:
            yield session_id, queue
        finally:
            self._session_handlers.pop(session_id, None)
            try:
                raw_conn = getattr(self._conn, "_conn", None)
                if raw_conn is not None:
                    await asyncio.wait_for(
                        raw_conn.send_request("session/close", {"sessionId": session_id}),
                        timeout=3.0,
                    )
            except Exception:
                pass

    async def prompt_and_stream(
        self,
        session_id: str,
        queue: asyncio.Queue[Optional[Tuple[str, Dict[str, Any]]]],
        prompt_text: str,
        *,
        timeout_sec: float,
        output_schema: Optional[Dict[str, Any]] = None,
    ) -> AsyncIterator[Tuple[str, Dict[str, Any]]]:
        assert self._conn is not None
        meta_kwargs: Dict[str, Any] = {}
        if output_schema:
            meta_kwargs["secops"] = {"outputSchema": output_schema}

        async def _drive() -> Any:
            try:
                return await asyncio.wait_for(
                    self._conn.prompt(
                        session_id=session_id,
                        prompt=[TextContentBlock(type="text", text=prompt_text)],
                        **meta_kwargs,
                    ),
                    timeout=timeout_sec,
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                await self.cancel_session(session_id)
                raise
            finally:
                await queue.put(None)

        driver = asyncio.create_task(_drive())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
            res = await driver
            stop_reason = str(getattr(res, "stop_reason", None) or getattr(res, "stopReason", None) or "end_turn")
            yield "prompt.done", {"stop_reason": stop_reason}
        except BaseException:
            if not driver.done():
                driver.cancel()
                await self.cancel_session(session_id)
                try:
                    await driver
                except BaseException:
                    pass
            raise

    async def cancel_session(self, session_id: str) -> None:
        if not self.is_alive or not self._conn:
            return
        try:
            await asyncio.wait_for(self._conn.cancel(session_id=session_id), timeout=5.0)
        except Exception:
            pass

    async def stop(self) -> None:
        self._closed = True
        self._session_handlers.clear()
        if self._conn is not None:
            try:
                await asyncio.wait_for(self._conn.close(), timeout=2.0)
            except Exception:
                pass
            self._conn = None
        if self.proc is not None:
            if self.proc.returncode is None:
                try:
                    self.proc.terminate()
                    await asyncio.wait_for(self.proc.wait(), timeout=3.0)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
            self.proc = None
        if self._stderr_task is not None:
            self._stderr_task.cancel()
            self._stderr_task = None
