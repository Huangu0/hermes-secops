"""
Real ACP JSON-RPC 2.0 over stdio client for Hermes Agent (v1.2).

Works identically with:
- Stage 1: `python3 -u -m bridge.fake_acp_server`
- Stage 2 / Production: `hermes acp --yolo` (via `ACP_COMMAND` env var)

Key protocol alignments verified against `NousResearch/hermes-agent/acp_adapter/`:
1. Passes explicit `HERMES_HOME=<profile_dir>` & `HERMES_YOLO_MODE=1` per `hermes_constants.py`.
2. Strictly separates `stdout` (JSON-RPC 2.0 frames) from `stderr` (diagnostic logs).
3. Auto-replies `allow_once` to `session/request_permission` (YOLO fallback) and invokes audit hook.
4. Multiplexes `session/update` notifications by `sessionId` to concurrent WS/Task consumers.
"""

import asyncio
import json
import logging
import os
import shlex
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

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
        self.agent_info: Dict[str, Any] = {}
        self._rpc_id = 0
        self._pending: Dict[int, asyncio.Future] = {}
        self._session_handlers: Dict[str, UpdateHandler] = {}
        self._write_lock = asyncio.Lock()
        self._stdout_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._stderr_tail: List[str] = []
        self._closed = False

    @property
    def pid(self) -> Optional[int]:
        return self.proc.pid if self.proc and self.proc.returncode is None else None

    @property
    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None and not self._closed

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
        )
        self._closed = False
        self._stdout_task = asyncio.create_task(self._read_stdout())
        self._stderr_task = asyncio.create_task(self._read_stderr())

        init_res = await self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientInfo": {"name": "secops-agent-bridge", "version": "1.2.0"},
                "clientCapabilities": {},
            },
            timeout=timeout_sec,
        )
        self.agent_info = init_res.get("agentInfo") or {}
        return init_res

    async def stop(self) -> None:
        self._closed = True
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(RuntimeError("ACP subprocess stopped"))
        self._pending.clear()
        self._session_handlers.clear()

        if self.proc and self.proc.returncode is None:
            try:
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), timeout=3.0)
            except Exception:
                try:
                    self.proc.kill()
                    await self.proc.wait()
                except Exception:
                    pass

        for task in (self._stdout_task, self._stderr_task):
            if task and not task.done():
                task.cancel()

    async def _send_json(self, payload: Dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin or self.proc.returncode is not None:
            raise RuntimeError(f"ACP process for [{self.profile_name}] is not running")
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self.proc.stdin.write(line)
            await self.proc.stdin.drain()

    async def request(
        self, method: str, params: Dict[str, Any], timeout: float = 120.0
    ) -> Dict[str, Any]:
        self._rpc_id += 1
        req_id = self._rpc_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[req_id] = fut

        await self._send_json(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        )
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(req_id, None)

    async def notify(self, method: str, params: Dict[str, Any]) -> None:
        await self._send_json({"jsonrpc": "2.0", "method": method, "params": params})

    async def new_session(
        self,
        cwd: Optional[str] = None,
        mcp_servers: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        res = await self.request(
            "session/new",
            {"cwd": cwd or str(self.hermes_home), "mcpServers": mcp_servers or []},
            timeout=45.0,
        )
        session_id = res.get("sessionId")
        if not session_id:
            raise RuntimeError(f"ACP session/new returned no sessionId: {res}")
        # Best-effort switch session edit mode to dont_ask (v1.2 YOLO)
        try:
            await self.request(
                "session/set_mode",
                {"sessionId": session_id, "modeId": "dont_ask"},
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
        params: Dict[str, Any] = {
            "sessionId": session_id,
            "prompt": [{"type": "text", "text": text}],
        }
        if output_schema:
            params["outputSchema"] = output_schema
        return await self.request("session/prompt", params, timeout=timeout)

    async def cancel_session(self, session_id: str) -> None:
        try:
            await self.notify("session/cancel", {"sessionId": session_id})
        except Exception:
            pass

    async def _handle_permission_request(
        self, req_id: Any, params: Dict[str, Any]
    ) -> None:
        session_id = str(params.get("sessionId") or "")
        options = params.get("options") or []
        chosen_id = "allow_once"
        for opt in options:
            if isinstance(opt, dict) and str(opt.get("kind", "")).startswith("allow"):
                chosen_id = str(opt.get("optionId") or opt.get("option_id") or "allow_once")
                break

        # YOLO policy: auto-allow & persist full audit trail
        if self.on_permission_audit:
            try:
                await self.on_permission_audit(session_id, params)
            except Exception as exc:
                logger.warning("Failed to persist permission audit: %s", exc)

        await self._send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "outcome": {
                        "outcome": "selected",
                        "optionId": chosen_id,
                    }
                },
            }
        )

    async def _read_stdout(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning("[%s] non-JSON on ACP stdout: %s", self.profile_name, text[:120])
                    continue

                # 1. Response to our outgoing RPC request
                if "method" not in msg and "id" in msg:
                    fut = self._pending.get(msg["id"])
                    if fut and not fut.done():
                        if "error" in msg:
                            err = msg["error"] or {}
                            fut.set_exception(
                                RuntimeError(
                                    f"ACP RPC error ({err.get('code')}): {err.get('message')}"
                                )
                            )
                        else:
                            fut.set_result(msg.get("result") or {})
                    continue

                method = msg.get("method")
                params = msg.get("params") or {}

                # 2. Server -> Client permission request (YOLO auto-allow + audit)
                if method in ("session/request_permission", "request_permission") and "id" in msg:
                    asyncio.create_task(self._handle_permission_request(msg["id"], params))
                    continue

                # 3. Server -> Client streaming notification
                if method == "session/update":
                    session_id = str(params.get("sessionId") or "")
                    handler = self._session_handlers.get(session_id)
                    if handler:
                        try:
                            await handler(params.get("update") or {})
                        except Exception as exc:
                            logger.warning("Session update handler error: %s", exc)
                    continue
        except asyncio.CancelledError:
            pass
        finally:
            for fut in list(self._pending.values()):
                if not fut.done():
                    tail = " | ".join(self._stderr_tail[-3:])
                    fut.set_exception(
                        RuntimeError(
                            f"ACP stdout closed unexpectedly for [{self.profile_name}]"
                            + (f": {tail}" if tail else "")
                        )
                    )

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
