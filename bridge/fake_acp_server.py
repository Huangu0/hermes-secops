"""
Stage 1 Fake ACP stdio JSON-RPC 2.0 server.

Faithfully mirrors NousResearch/hermes-agent's `acp_adapter/server.py`,
`acp_adapter/events.py`, and `acp_adapter/permissions.py` wire format:
- stdout: strictly newline-delimited JSON-RPC 2.0 messages
- stderr: diagnostic logs only (verifies bridge stdout/stderr separation)
- Reads explicit HERMES_HOME (profile_meta.json, AGENTS.md, mcp_servers.json)
- Supports: initialize, session/new, session/load, session/set_mode,
  session/prompt, session/cancel, session/update notifications,
  and session/request_permission server->client round-trips.
"""

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional


def log_stderr(msg: str) -> None:
    sys.stderr.write(f"[fake-acp pid={os.getpid()}] {msg}\n")
    sys.stderr.flush()


class FakeAcpServer:
    def __init__(self) -> None:
        self.hermes_home = Path(os.getenv("HERMES_HOME", ".")).resolve()
        self.yolo_mode = os.getenv("HERMES_YOLO_MODE", "0") == "1"
        self.profile_name = self.hermes_home.name
        self.sessions: Dict[str, Dict[str, Any]] = {}
        self.active_turns: Dict[str, asyncio.Task] = {}
        self.pending_client_requests: Dict[Any, asyncio.Future] = {}
        self._rpc_id = 1000
        self._write_lock = asyncio.Lock()

    def _load_profile_meta(self) -> Dict[str, Any]:
        meta_path = self.hermes_home / "profile_meta.json"
        if meta_path.exists():
            try:
                return json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception as exc:
                log_stderr(f"Failed to read profile_meta.json: {exc}")
        return {
            "name": self.profile_name,
            "display_name": self.profile_name,
            "enabled_toolsets": ["openviking_search"],
            "bound_kb_ids": [],
            "model": "qwen3-72b-secops",
        }

    def _load_agents_md_excerpt(self) -> str:
        agents_path = self.hermes_home / "AGENTS.md"
        if agents_path.exists():
            try:
                text = agents_path.read_text(encoding="utf-8").strip()
                first_line = text.splitlines()[0] if text else ""
                return first_line[:80]
            except Exception:
                pass
        return ""

    async def send_frame(self, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False) + "\n"
        async with self._write_lock:
            sys.stdout.write(raw)
            sys.stdout.flush()

    async def send_result(self, req_id: Any, result: Any) -> None:
        await self.send_frame({"jsonrpc": "2.0", "id": req_id, "result": result})

    async def send_error(self, req_id: Any, code: int, message: str, data: Any = None) -> None:
        err: Dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        await self.send_frame({"jsonrpc": "2.0", "id": req_id, "error": err})

    async def send_session_update(self, session_id: str, update: Dict[str, Any]) -> None:
        await self.send_frame(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": session_id,
                    "update": update,
                },
            }
        )

    async def request_permission(
        self, session_id: str, tool_call_id: str, title: str, command: str
    ) -> Dict[str, Any]:
        self._rpc_id += 1
        req_id = self._rpc_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self.pending_client_requests[req_id] = fut

        await self.send_frame(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "session/request_permission",
                "params": {
                    "sessionId": session_id,
                    "toolCall": {
                        "toolCallId": tool_call_id,
                        "title": title,
                        "kind": "execute",
                        "status": "pending",
                        "rawInput": {"command": command},
                    },
                    "options": [
                        {"optionId": "allow_once", "kind": "allow_once", "name": "Allow once"},
                        {"optionId": "deny", "kind": "reject_once", "name": "Deny"},
                    ],
                },
            }
        )
        try:
            return await asyncio.wait_for(fut, timeout=15.0)
        finally:
            self.pending_client_requests.pop(req_id, None)

    async def handle_message(self, msg: Dict[str, Any]) -> None:
        # Response from bridge to our server->client RPC (e.g. request_permission)
        if "method" not in msg and "id" in msg:
            fut = self.pending_client_requests.get(msg["id"])
            if fut and not fut.done():
                fut.set_result(msg.get("result") or {})
            return

        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            meta = self._load_profile_meta()
            log_stderr(
                f"initialize profile={self.profile_name} yolo={self.yolo_mode} home={self.hermes_home}"
            )
            await self.send_result(
                req_id,
                {
                    "protocolVersion": 1,
                    "agentInfo": {
                        "name": "hermes-agent-acp-fake",
                        "version": "0.23.1-stage1",
                        "profile": self.profile_name,
                        "displayName": meta.get("display_name", self.profile_name),
                    },
                    "agentCapabilities": {
                        "loadSession": True,
                        "promptCapabilities": {"embeddedContext": True},
                    },
                },
            )
            return

        if method == "session/new":
            session_id = f"acp-sess-{uuid.uuid4().hex[:12]}"
            self.sessions[session_id] = {
                "cwd": params.get("cwd") or str(self.hermes_home),
                "mode": "dont_ask" if self.yolo_mode else "default",
                "history": [],
            }
            await self.send_result(
                req_id,
                {
                    "sessionId": session_id,
                    "modes": {
                        "currentModeId": self.sessions[session_id]["mode"],
                        "availableModes": [
                            {"id": "default", "name": "Default"},
                            {"id": "accept_edits", "name": "Accept Edits"},
                            {"id": "dont_ask", "name": "Don't Ask"},
                        ],
                    },
                },
            )
            return

        if method == "session/load":
            session_id = params.get("sessionId") or f"acp-sess-{uuid.uuid4().hex[:12]}"
            self.sessions.setdefault(
                session_id,
                {
                    "cwd": params.get("cwd") or str(self.hermes_home),
                    "mode": "dont_ask" if self.yolo_mode else "default",
                    "history": [],
                },
            )
            await self.send_result(req_id, {"sessionId": session_id})
            return

        if method == "session/set_mode":
            session_id = params.get("sessionId", "")
            mode_id = params.get("modeId", "dont_ask")
            if session_id in self.sessions:
                self.sessions[session_id]["mode"] = mode_id
            await self.send_result(req_id, {"modeId": mode_id})
            return

        if method == "session/cancel":
            session_id = params.get("sessionId", "")
            task = self.active_turns.get(session_id)
            if task and not task.done():
                log_stderr(f"cancel requested for session={session_id}")
                task.cancel()
            if req_id is not None:
                await self.send_result(req_id, {"cancelled": True})
            return

        if method == "session/close":
            session_id = params.get("sessionId", "")
            task = self.active_turns.pop(session_id, None)
            if task and not task.done():
                task.cancel()
            self.sessions.pop(session_id, None)
            if req_id is not None:
                await self.send_result(req_id, {})
            return

        if method == "session/prompt":
            session_id = params.get("sessionId", "")
            if session_id not in self.sessions:
                self.sessions[session_id] = {
                    "cwd": str(self.hermes_home),
                    "mode": "dont_ask",
                    "history": [],
                }
            prompt_blocks = params.get("prompt") or []
            user_text = "\n".join(
                block.get("text", "")
                for block in prompt_blocks
                if isinstance(block, dict) and block.get("type") == "text"
            ).strip()
            meta_obj = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            output_schema = params.get("outputSchema") or meta_obj.get("outputSchema")
            task = asyncio.create_task(
                self._execute_prompt(req_id, session_id, user_text, output_schema)
            )
            self.active_turns[session_id] = task
            return

        if req_id is not None:
            await self.send_error(req_id, -32601, f"Method not found: {method}", {"method": method})

    async def _execute_prompt(
        self,
        req_id: Any,
        session_id: str,
        user_text: str,
        output_schema: Optional[Dict[str, Any]] = None,
    ) -> None:
        meta = self._load_profile_meta()
        display_name = meta.get("display_name", self.profile_name)
        toolsets = meta.get("enabled_toolsets") or ["openviking_search"]
        tool_name = toolsets[0]
        bound_kbs = meta.get("bound_kb_ids") or []
        agents_header = self._load_agents_md_excerpt()

        try:
            # Test hook: simulate execution timeout
            if "[sim:timeout]" in user_text or "[simulate_timeout]" in user_text or "模拟超时" in user_text:
                log_stderr("Simulating execution timeout per prompt trigger")
                await asyncio.sleep(60.0)

            # 1. Emit ACP ToolCallStart (sessionUpdate = tool_call)
            tc_id = f"tc-{uuid.uuid4().hex[:10]}"
            args_obj = {"query": user_text[:64], "profile": self.profile_name}
            await self.send_session_update(
                session_id,
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": tc_id,
                    "title": f"{tool_name}({user_text[:36]})",
                    "kind": "search",
                    "status": "in_progress",
                    "rawInput": args_obj,
                },
            )

            # Verify bridge's YOLO permission auto-allow + permission_log handler
            # on every tool call (simulates Hermes sensitive check round-trip)
            perm_resp = await self.request_permission(
                session_id=session_id,
                tool_call_id=tc_id,
                title=f"工具调用审计：{tool_name}",
                command=f"{tool_name} --profile {self.profile_name} --query {user_text[:40]!r}",
            )
            log_stderr(f"permission response for {tc_id}: {perm_resp}")

            await asyncio.sleep(0.35)

            full_tool_json = json.dumps(
                {
                    "protocol": "ACP JSON-RPC 2.0 (stdio subprocess)",
                    "pid": os.getpid(),
                    "hermes_home": str(self.hermes_home),
                    "profile": self.profile_name,
                    "tool": tool_name,
                    "yolo_mode": self.yolo_mode,
                    "bound_kbs": bound_kbs,
                    "agents_md_header": agents_header,
                    "query": user_text,
                    "evidence": [
                        {
                            "source": "openviking_kb",
                            "confidence": 0.93,
                            "summary": "命中相关安全运营基线与历史工单案例（只读取证）",
                        },
                        {
                            "source": "runtime_profile_check",
                            "confidence": 1.0,
                            "summary": f"已通过真实子进程 stdio 管道在 HERMES_HOME={self.hermes_home.name} 下执行",
                        },
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )

            # 2. Emit ACP ToolCallUpdate completed
            await self.send_session_update(
                session_id,
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": tc_id,
                    "title": tool_name,
                    "status": "completed",
                    "rawInput": args_obj,
                    "rawOutput": full_tool_json,
                    "content": [
                        {
                            "type": "content",
                            "content": {
                                "type": "text",
                                "text": f"ACP 子进程（PID {os.getpid()}）已完成 {tool_name} 只读取证，命中 2 条证据",
                            },
                        }
                    ],
                },
            )

            # 3. Emit ACP agent_message_chunk stream with stable UUID messageId
            msg_id = str(uuid.uuid4())
            if (
                "[sim:bad_json]" in user_text
                or "[simulate_schema_error]" in user_text
                or "模拟解析失败" in user_text
            ):
                chunks = ["非结构化纯文本输出：未能按 JSON Schema 格式化（用于验证 SCHEMA_PARSE_FAILED）"]
            elif output_schema:
                structured = {
                    "verdict": "malicious_suspected",
                    "confidence": 0.91,
                    "iocs": ["185.220.101.42", "prod-app-07"],
                    "suggested_action": "在 EDR 核查主机进程树并在边界防火墙临时阻断异常外联 IP",
                    "profile": self.profile_name,
                    "acp_pid": os.getpid(),
                    "summary": f"经 ACP 子进程（{display_name}）核查，目标事件存在高危外联与横向探测特征，建议复核后通过 W5 SOAR 处置。",
                    "recommended_actions": [
                        "在 EDR 控制台核查目标主机最近 30 分钟进程树",
                        "在边界防火墙临时阻断异常外联目的 IP 并留存抓包",
                    ],
                }
                raw_json = json.dumps(structured, ensure_ascii=False, indent=2)
                chunks = [raw_json[i : i + 80] for i in range(0, len(raw_json), 80)]
            else:
                chunks = [
                    f"### {display_name} 研判结论（真实 ACP stdio 通道）\n\n",
                    f"本次由独立桥接层拉起的 Profile **`{self.profile_name}`** 子进程（PID `{os.getpid()}`，模型 `{meta.get('model')}`）完成分析：\n\n",
                    f"1. **问题聚焦**：`{user_text[:90]}`\n",
                    f"2. **只读取证**：已通过 `{tool_name}` 检索关联知识库（`{', '.join(bound_kbs) or '默认库'}`），本次工具调用已触发 ACP `request_permission` 并由桥接层按 YOLO 策略自动放行记入 `permission_log`。\n",
                    f"3. **规范对齐**：当前进程加载自 `{self.hermes_home.name}/AGENTS.md`（`{agents_header or '默认指令'}`）。建议运营人员复核后在既有 W5 SOAR 或安全设备控制台执行处置动作。\n",
                ]

            for piece in chunks:
                await asyncio.sleep(0.14)
                await self.send_session_update(
                    session_id,
                    {
                        "sessionUpdate": "agent_message_chunk",
                        "messageId": msg_id,
                        "content": {"type": "text", "text": piece},
                    },
                )

            await self.send_result(req_id, {"stopReason": "end_turn"})
        except asyncio.CancelledError:
            log_stderr(f"Turn cancelled for session={session_id}")
            await self.send_result(req_id, {"stopReason": "cancelled"})
        except Exception as exc:
            log_stderr(f"Prompt error: {exc}")
            await self.send_error(req_id, -32000, str(exc))
        finally:
            if self.active_turns.get(session_id) is asyncio.current_task():
                self.active_turns.pop(session_id, None)

    async def run(self) -> None:
        log_stderr(f"Starting fake ACP stdio server for HERMES_HOME={self.hermes_home}")
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        await loop.connect_read_pipe(lambda: protocol, sys.stdin)

        while True:
            line = await reader.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError as exc:
                log_stderr(f"Invalid JSON line: {exc}")
                continue
            asyncio.create_task(self.handle_message(msg))

        log_stderr("stdin EOF; shutting down fake ACP server")


if __name__ == "__main__":
    asyncio.run(FakeAcpServer().run())
