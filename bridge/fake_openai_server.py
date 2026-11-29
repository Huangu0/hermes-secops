"""
Stage 2 Zero-Cost Local OpenAI-Compatible Mock LLM Server.

Allows testing REAL `hermes --yolo acp` locally or in Docker without an API key
or token spend by pointing `OPENAI_BASE_URL=http://127.0.0.1:18999/v1`.

Supports:
- GET  /health
- GET  /v1/models
- POST /v1/chat/completions (both `stream=true` SSE and `stream=false` JSON)
- Structured JSON responses when `[STRUCTURED_OUTPUT_SCHEMA]` is present in prompt
- Intentionally malformed non-JSON output when `[sim:bad_json]` is present
"""

import asyncio
import json
import re
import time
import uuid
from typing import Any, Dict, List

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="Stage 2 Fake OpenAI-Compatible LLM Server")


def _extract_last_user_prompt(messages: List[Dict[str, Any]]) -> str:
    for msg in reversed(messages):
        if msg.get("role") == "user":
            content = msg.get("content", "")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return " ".join(
                    str(part.get("text", ""))
                    for part in content
                    if isinstance(part, dict)
                )
    return ""


def _build_reply_text(model: str, user_text: str) -> str:
    if "[sim:bad_json]" in user_text or "[simulate_schema_error]" in user_text:
        return "非结构化文本回复：当前模拟模型未返回合法 JSON 格式（用于触发 SCHEMA_PARSE_FAILED 校验）。"

    if "[STRUCTURED_OUTPUT_SCHEMA]" in user_text:
        schema: Dict[str, Any] = {}
        match = re.search(r"(\{.*\})\s*$", user_text, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(1))
                if isinstance(parsed, dict):
                    schema = parsed
            except json.JSONDecodeError:
                schema = {}

        base_question = user_text.split("[STRUCTURED_OUTPUT_SCHEMA]")[0].strip()
        defaults: Dict[str, Any] = {
            "verdict": "malicious_c2_suspected",
            "confidence": 0.92,
            "summary": f"基于只读研判分析，针对请求“{base_question[:80]}”判定存在高置信度异常外联风险，建议封禁目标 IP 并核查父进程链。",
            "severity": "high",
            "iocs": ["185.220.101.42:443", "prod-app-07", "powershell.exe"],
            "suggested_action": "仅执行只读取证：导出异常 PowerShell 父进程树与网络连接快照，交由值班人员审批后在边界防火墙封禁 185.220.101.42。",
            "recommended_actions": [
                "核查异常外联进程父子链与命令行参数",
                "在出口防火墙临时封禁可疑远端 IP",
                "留存主机内存与网络连接快照用于溯源",
            ],
            "model": model,
        }
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        keys_to_fill: List[str] = [str(k) for k in required]
        if not keys_to_fill and isinstance(schema.get("properties"), dict):
            keys_to_fill = [str(k) for k in schema["properties"].keys()]
        if not keys_to_fill and schema:
            keys_to_fill = [
                str(k)
                for k in schema.keys()
                if k not in ("type", "required", "properties", "additionalProperties", "$schema", "title", "description")
            ]

        payload: Dict[str, Any] = {}
        for k in keys_to_fill:
            payload[k] = defaults.get(k, f"auto_value_{k}")
        if not payload:
            payload = {
                "verdict": defaults["verdict"],
                "confidence": defaults["confidence"],
                "summary": defaults["summary"],
            }
        return json.dumps(payload, ensure_ascii=False)

    return (
        f"### Stage 2 真实 Hermes ACP 离线联调回复\n\n"
        f"- **命中模型**：`{model}`（本地零费用 Fake OpenAI 端点）\n"
        f"- **收到提问**：`{user_text[:100]}`\n"
        f"- **联调结论**：真实 `hermes --yolo acp` 子进程已完成请求路由、Profile 加载与流式输出验证。\n"
    )


@app.get("/health")
async def health():
    return {"status": "ok", "service": "fake-openai-stage2"}


@app.get("/v1/models")
async def list_models():
    now = int(time.time())
    return {
        "object": "list",
        "data": [
            {"id": "qwen3-72b-secops", "object": "model", "created": now, "owned_by": "local-stage2"},
            {"id": "deepseek-r1-secops", "object": "model", "created": now, "owned_by": "local-stage2"},
        ],
    }


def _find_kb_tool_name(tools: List[Dict[str, Any]], target: str = "kb_find") -> str:
    for item in tools or []:
        fn = item.get("function") if isinstance(item, dict) else None
        name = str((fn or {}).get("name") or "")
        if name == target or name.endswith(f"_{target}") or target in name:
            return name
    return ""


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    model = body.get("model", "qwen3-72b-secops")
    stream = bool(body.get("stream", False))
    messages = body.get("messages") or []
    tools = body.get("tools") or []
    user_text = _extract_last_user_prompt(messages)

    if "[simulate_timeout]" in user_text:
        await asyncio.sleep(12.0)

    comp_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    created = int(time.time())
    last_msg = messages[-1] if messages else {}
    kb_find_tool = _find_kb_tool_name(tools, "kb_find")

    # Turn 1 of [kb_probe]: trigger real Hermes ACP -> MCP stdio tool call (kb_find)
    if "[kb_probe]" in user_text and last_msg.get("role") != "tool" and kb_find_tool:
        tool_args = json.dumps({"query": "powershell c2", "limit": 3}, ensure_ascii=False)
        if not stream:
            return JSONResponse(
                {
                    "id": comp_id,
                    "object": "chat.completion",
                    "created": created,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_kb_probe_1",
                                        "type": "function",
                                        "function": {"name": kb_find_tool, "arguments": tool_args},
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                }
            )

        async def tool_sse_gen():
            yield (
                "data: "
                + json.dumps(
                    {
                        "id": comp_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_kb_probe_1",
                                            "type": "function",
                                            "function": {"name": kb_find_tool, "arguments": ""},
                                        }
                                    ],
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
            )
            yield (
                "data: "
                + json.dumps(
                    {
                        "id": comp_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "function": {"arguments": tool_args},
                                        }
                                    ]
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
            )
            yield (
                "data: "
                + json.dumps(
                    {
                        "id": comp_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
            )
            yield "data: [DONE]\n\n"

        return StreamingResponse(tool_sse_gen(), media_type="text/event-stream")

    # Turn 2 after MCP tool execution: summarize real kb_find result returned by openviking_mcp.py
    if last_msg.get("role") == "tool":
        tool_out = str(last_msg.get("content") or "")
        reply_text = (
            f"### Option C OpenViking MCP 渐进式检索联调结论\n\n"
            f"- **模型**：`{model}`（已完成 MCP `kb_find` 工具调用回合）\n"
            f"- **MCP 工具返回片段**：\n```json\n{tool_out[:900]}\n```\n"
        )
    else:
        reply_text = _build_reply_text(model, user_text)

    if not stream:
        return JSONResponse(
            {
                "id": comp_id,
                "object": "chat.completion",
                "created": created,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply_text},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 32, "completion_tokens": 64, "total_tokens": 96},
            }
        )

    async def sse_gen():
        chunks = [reply_text[i : i + 28] for i in range(0, len(reply_text), 28)]
        for piece in chunks:
            frame = {
                "id": comp_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(frame, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.06)
        end_frame = {
            "id": comp_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        yield f"data: {json.dumps(end_frame, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(sse_gen(), media_type="text/event-stream")
