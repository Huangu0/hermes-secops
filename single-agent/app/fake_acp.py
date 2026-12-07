#!/usr/bin/env python3
"""
Lightweight Fake ACP stdio JSON-RPC 2.0 server for standalone single-agent tests & local dev.
Mirrors Hermes `acp_adapter` wire format cleanly when real `hermes --yolo acp` is absent.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Dict


class FakeSingleAgentAcpServer:
    def __init__(self) -> None:
        self.hermes_home = Path(os.getenv("HERMES_HOME", ".")).resolve()
        self.profile_name = os.getenv("HERMES_PROFILE_NAME", self.hermes_home.name)
        self.sessions: Dict[str, Dict[str, Any]] = {}
        self.active_turns: Dict[str, asyncio.Task] = {}
        self._write_lock = asyncio.Lock()

    async def send(self, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False) + "\n"
        async with self._write_lock:
            sys.stdout.write(raw)
            sys.stdout.flush()

    async def send_update(self, session_id: str, update: Dict[str, Any]) -> None:
        await self.send(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"sessionId": session_id, "update": update},
            }
        )

    @staticmethod
    def _extract_prompt_text(params: Dict[str, Any]) -> str:
        prompt = params.get("prompt")
        if isinstance(prompt, list):
            parts = []
            for blk in prompt:
                if isinstance(blk, dict) and blk.get("type") == "text":
                    parts.append(str(blk.get("text") or ""))
            return "\n".join(parts)
        return str(prompt or "")


    async def _run_turn(self, req_id: Any, session_id: str, params: Dict[str, Any]) -> None:
        text = self._extract_prompt_text(params)
        meta_secops = ((params.get("_meta") or {}).get("secops") or {})
        output_schema = meta_secops.get("outputSchema") or {}

        try:
            tc_id = f"tc-{uuid.uuid4().hex[:8]}"
            await self.send_update(
                session_id,
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": tc_id,
                    "title": f"local_zone_probe({self.profile_name})",
                    "status": "in_progress",
                    "rawInput": {"target": "isolated-zone", "query": text[:120]},
                },
            )
            await asyncio.sleep(0.03)
            await self.send_update(
                session_id,
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": tc_id,
                    "title": f"local_zone_probe({self.profile_name})",
                    "status": "completed",
                    "content": [
                        {
                            "type": "content",
                            "content": {
                                "type": "text",
                                "text": f"[{self.profile_name}] isolated-zone inspection completed cleanly.",
                            },
                        }
                    ],
                },
            )

            if "SLOW_TASK" in text:
                await asyncio.sleep(1.2)

            if isinstance(output_schema, dict) and output_schema.get("properties"):
                props = output_schema.get("properties") or {}
                obj: Dict[str, Any] = {}
                for k, spec in props.items():
                    t = (spec or {}).get("type", "string") if isinstance(spec, dict) else "string"
                    if t == "boolean":
                        obj[k] = True
                    elif t in ("integer", "number"):
                        obj[k] = 1
                    elif t == "array":
                        obj[k] = [f"evidence:{self.profile_name}"]
                    elif t == "object":
                        obj[k] = {"profile": self.profile_name}
                    else:
                        obj[k] = f"[{self.profile_name}] ok: {text.splitlines()[0][:60]}"
                reply = json.dumps(obj, ensure_ascii=False)
            else:
                # Echo sanitized prompt core without secret words
                m = re.search(r"<task_prompt>\s*(.*?)\s*</task_prompt>", text, re.DOTALL)
                core = (m.group(1) if m else text).strip()
                reply = f"[{self.profile_name}] 跨网单次任务已完成：{core[:240]}"

            await self.send_update(
                session_id,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": reply},
                },
            )
            await self.send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
        except asyncio.CancelledError:
            await self.send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "cancelled"}})
            raise

    async def handle_message(self, msg: Dict[str, Any]) -> None:
        method = str(msg.get("method") or "")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            await self.send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": 1,
                        "agentInfo": {
                            "name": "single-agent-fake-acp",
                            "version": "0.23.1-fake",
                            "profile": self.profile_name,
                        },
                        "agentCapabilities": {"loadSession": True},
                    },
                }
            )
        elif method == "session/new":
            sid = f"acp-{uuid.uuid4().hex[:10]}"
            self.sessions[sid] = {"cwd": params.get("cwd", ".")}
            await self.send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "sessionId": sid,
                        "modes": {
                            "currentModeId": "dont_ask",
                            "availableModes": [{"id": "dont_ask", "name": "Dont Ask"}],
                        },
                    },
                }
            )
        elif method == "session/load":
            sid = str(params.get("sessionId") or "")
            if sid in self.sessions:
                await self.send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "modes": {
                                "currentModeId": "dont_ask",
                                "availableModes": [{"id": "dont_ask", "name": "Dont Ask"}],
                            }
                        },
                    }
                )
            else:
                await self.send({"jsonrpc": "2.0", "id": req_id, "result": None})
        elif method == "session/set_mode":
            await self.send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "session/prompt":
            sid = str(params.get("sessionId") or "")
            task = asyncio.create_task(self._run_turn(req_id, sid, params))
            self.active_turns[sid] = task
        elif method == "session/cancel":
            sid = str(params.get("sessionId") or "")
            task = self.active_turns.get(sid)
            if task and not task.done():
                task.cancel()
        elif method in ("session/close", "close_session"):
            sid = str(params.get("sessionId") or "")
            self.sessions.pop(sid, None)
            if req_id is not None:
                await self.send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif req_id is not None:
            await self.send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unsupported method: {method}"},
                }
            )


async def _main() -> None:
    srv = FakeSingleAgentAcpServer()
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    await asyncio.get_running_loop().connect_read_pipe(lambda: protocol, sys.stdin)

    while True:
        line = await reader.readline()
        if not line:
            break
        raw = line.decode("utf-8", errors="ignore").strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        asyncio.create_task(srv.handle_message(msg))


if __name__ == "__main__":
    asyncio.run(_main())
