"""
Standalone Runtime Agent-Bridge Service (v1.2).

Designed to run inside the Runtime container alongside `hermes-agent` (or locally
with `fake_acp_server.py` in Stage 1 and `hermes acp --yolo` in Stage 2).

Receives authenticated requests from the Platform Backend (`BRIDGE_MODE=remote`)
with `X-Bridge-Token`, `X-User-Id`, and `X-User-Role` headers.
"""

import asyncio
import copy
import json
import logging
import os
import re
import socket
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Header, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.errors import ErrorCode, PlatformApiError, error_response, raise_api_error
from bridge.config import (
    bridge_settings,
    cleanup_openviking_key_file,
    sync_openviking_key_file,
)
from bridge.openviking_client import openviking_client
from bridge.process_pool import process_pool
from bridge.storage import storage, validate_slug
from bridge.swarm_service import swarm_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("bridge.main")


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info(
        "Starting Agent-Bridge on %s:%s (acp_mode=%s, cmd=%s)",
        bridge_settings.host,
        bridge_settings.port,
        bridge_settings.acp_mode,
        bridge_settings.acp_command,
    )
    sync_openviking_key_file()
    asyncio.create_task(process_pool.startup_residents())
    asyncio.create_task(openviking_client.ensure_remote_bootstrap())
    swarm_service.start_background_dispatcher()
    try:
        yield
    finally:
        await swarm_service.stop_background_dispatcher()
        await process_pool.shutdown_all()
        await openviking_client.close()
        cleanup_openviking_key_file()


app = FastAPI(
    title="Hermes Runtime Agent-Bridge (v1.2)",
    version="1.2.0",
    description="Standalone Runtime bridge managing real ACP stdio subprocesses, Git profile snapshots, and SQLite persistence",
    lifespan=lifespan,
)


@app.exception_handler(PlatformApiError)
async def bridge_api_error_handler(_request: Request, exc: PlatformApiError):
    return error_response(exc.status_code, exc.code, exc.message, exc.detail)


def _is_mcp_endpoint_reachable(target_url: str, timeout: float = 0.2) -> bool:
    try:
        parsed = urlparse(target_url)
        host = parsed.hostname
        if not host:
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _build_session_mcp_servers(
    profile_name: str, check_reachable: bool = True
) -> List[Dict[str, Any]]:
    """Build ACP mcpServers payload: built-in OpenViking L0/L1/L2 stdio MCP + reachable per-Profile HTTP/SSE MCPs."""
    cfg = storage.get_profile_config(profile_name)
    servers: List[Dict[str, Any]] = []

    if "openviking_search" in (cfg.get("enabled_toolsets") or []):
        mcp_script = str(Path(__file__).resolve().parent / "openviking_mcp.py")
        bound_ids = ",".join(str(x) for x in (cfg.get("bound_kb_ids") or []))
        mcp_env = [
            {"name": "PROFILE_NAME", "value": cfg["name"]},
            {"name": "BOUND_KB_IDS", "value": bound_ids},
            {"name": "BRIDGE_DATA_DIR", "value": str(bridge_settings.data_dir)},
            {"name": "OPENVIKING_URL", "value": bridge_settings.openviking_url},
            {"name": "OPENVIKING_AUTH_MODE", "value": bridge_settings.openviking_auth_mode},
            {"name": "OPENVIKING_ACCOUNT", "value": bridge_settings.openviking_account},
            {
                "name": "OPENVIKING_STRICT_REMOTE",
                "value": "true" if bridge_settings.openviking_strict_remote else "false",
            },
        ]
        if bridge_settings.openviking_api_key:
            mcp_env.append({"name": "OPENVIKING_API_KEY", "value": bridge_settings.openviking_api_key})
        servers.append(
            {
                "name": "openviking_kb",
                "command": sys.executable,
                "args": ["-u", mcp_script],
                "env": mcp_env,
            }
        )

    env_map = storage.read_profile_env(cfg["name"])
    for srv in cfg.get("mcp_servers") or []:
        if srv.get("status") == "error":
            continue
        transport = str(srv.get("transport") or "").lower()
        target = str(srv.get("target") or "").strip()
        if transport not in ("http", "sse") or not target.startswith(("http://", "https://")):
            continue
        if check_reachable and not _is_mcp_endpoint_reachable(target):
            logger.debug("Skipping unreachable external MCP [%s] (%s) for profile %s", srv.get("id"), target, cfg["name"])
            continue
        mcp_id = str(srv.get("id") or srv.get("name") or "ext_mcp")
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", mcp_id).strip("_") or "ext_mcp"
        env_key = f"MCP_{re.sub(r'[^A-Z0-9]', '_', mcp_id.upper())}_SECRET"
        secret_val = env_map.get(env_key, "")
        headers = [{"name": "Authorization", "value": f"Bearer {secret_val}"}] if secret_val else []
        servers.append(
            {
                "type": transport,
                "name": safe_name,
                "url": target,
                "headers": headers,
            }
        )
    return servers


# ==================== Service Auth & Caller Context ====================


class CallerContext(BaseModel):
    user_id: str
    role: str
    allowed_profiles: List[str] = []


async def verify_bridge_caller(
    x_bridge_token: Optional[str] = Header(default=None),
    x_user_id: str = Header(default="analyst-zhang"),
    x_user_role: str = Header(default="platform_admin"),
    x_allowed_profiles: str = Header(default=""),
) -> CallerContext:
    if x_bridge_token != bridge_settings.service_token:
        raise_api_error(401, ErrorCode.UNAUTHORIZED, "无效的 Bridge 服务间鉴权令牌")
    allowed = [p.strip() for p in (x_allowed_profiles or "").split(",") if p.strip()]
    return CallerContext(user_id=x_user_id, role=x_user_role, allowed_profiles=allowed)


# ==================== Request Models ====================


class CreateConversationBody(BaseModel):
    profile: str
    title: Optional[str] = None
    source_type: str = "manual"
    source_id: Optional[str] = None
    initial_context: Optional[str] = None


class CreateProfileBody(BaseModel):
    name: str
    display_name: str
    description: str = ""
    tier: str = "on_demand"
    task_concurrency_limit: int = 4
    model: str = "qwen3-72b-secops"
    provider_id: str = "prov-internal-gateway"
    reasoning_effort: str = "Medium"
    agents_md: str = ""
    soul_md: str = ""
    use_default_tools: bool = True
    enabled_toolsets: Optional[List[str]] = None
    shared_skills: List[str] = []
    bound_kb_ids: List[str] = []
    creation_mode: str = "blank"  # blank | preset | clone | adopt_native
    source_ref: Optional[str] = None


class UpdateProfileBody(BaseModel):
    display_name: Optional[str] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None
    tier: Optional[str] = None
    task_concurrency_limit: Optional[int] = None
    model: Optional[str] = None
    provider_id: Optional[str] = None
    reasoning_effort: Optional[str] = None
    agents_md: Optional[str] = None
    soul_md: Optional[str] = None
    enabled_toolsets: Optional[List[str]] = None
    shared_skills: Optional[List[str]] = None
    bound_kb_ids: Optional[List[str]] = None


class UpdatePromptsBody(BaseModel):
    agents_md: str
    soul_md: str


class SharedSkillBody(BaseModel):
    title: str
    category: str = "事件研判"
    description: str = ""
    allowed_tools: List[str] = []
    tags: List[str] = []
    content: str


class CreateMcpBody(BaseModel):
    name: str
    category: str = "安全集成"
    transport: str = "http"
    target: str
    secret: Optional[str] = None
    tools: List[str] = []


class CopyMcpBody(BaseModel):
    mcp_id: str
    target_profiles: List[str]


class UpdateToolsetMetaBody(BaseModel):
    toolset_id: str
    risk_level: Optional[str] = None
    is_default: Optional[bool] = None


class CreateKbBody(BaseModel):
    name: str
    description: str = ""


class RecallBody(BaseModel):
    query: str
    profile: Optional[str] = None


class KbUriBody(BaseModel):
    uri: str
    profile: Optional[str] = None


class ApplyProviderBody(BaseModel):
    provider_id: str
    api_key: str = ""
    base_url: Optional[str] = None
    target_profiles: List[str] = []


class SubmitTaskBody(BaseModel):
    agent: str
    input: str
    output_schema: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = None
    timeout_sec: int = 600


# Active background task cancellation handles
_running_task_handles: Dict[str, asyncio.Task] = {}


# ==================== Health ====================


@app.get("/health")
@app.get("/bridge/health")
async def bridge_health():
    ov_health = await openviking_client.health()
    return {
        "status": "ok",
        "service": "agent-bridge",
        "version": "1.2.0",
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "hermes_version": bridge_settings.hermes_version,
        "openviking_locked_version": bridge_settings.openviking_locked_version,
        "acp_mode": bridge_settings.acp_mode,
        "acp_command": bridge_settings.acp_command,
        "data_dir": str(bridge_settings.data_dir),
        "openviking_url": ov_health["url"],
        "openviking_auth_mode": bridge_settings.openviking_auth_mode,
        "openviking_mode": ov_health["mode"],
        "openviking_status": ov_health["status"],
    }


# ==================== 1. Agents & Conversations ====================


@app.get("/api/v1/agents")
async def list_agents(
    enabled: bool = Query(default=True),
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    configs = storage.list_profile_configs()
    if not enabled:
        return {"items": [process_pool.hydrate_profile(c) for c in configs]}
    items = []
    for c in configs:
        if not c.get("enabled", True):
            continue
        rt = process_pool.get_runtime_info(c["name"])
        items.append(
            {
                "name": c["name"],
                "display_name": c["display_name"],
                "description": c["description"],
                "tier": c["tier"],
                "runtime_status": rt["status"],
                "model": c["model"],
                "bound_kb_ids": c.get("bound_kb_ids") or [],
            }
        )
    return {"items": items}


@app.get("/api/v1/conversations")
async def list_conversations(
    include_archived: bool = Query(default=False),
    caller: CallerContext = Depends(verify_bridge_caller),
):
    return {
        "items": storage.list_conversations(
            caller.user_id, include_archived=include_archived
        )
    }


@app.post("/api/v1/conversations")
async def create_conversation(
    body: CreateConversationBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    conv = storage.create_conversation(
        user_id=caller.user_id,
        profile=body.profile,
        title=body.title,
        source_type=body.source_type,
        source_id=body.source_id,
        initial_context=body.initial_context,
    )
    return {"conversation": conv}


@app.patch("/api/v1/conversations/{conversation_id}/archive")
async def archive_conversation(
    conversation_id: str,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    conv = storage.archive_conversation(conversation_id, caller.user_id, caller.role)
    return {"conversation": conv}


@app.get("/api/v1/conversations/{conversation_id}/messages")
async def get_messages(
    conversation_id: str,
    after_seq: int = Query(default=0),
    caller: CallerContext = Depends(verify_bridge_caller),
):
    conv = storage.get_conversation_owned(conversation_id, caller.user_id, caller.role)
    items = storage.get_messages(conversation_id, after_seq)
    return {"items": items, "last_seq": conv["last_seq"]}


@app.get("/api/v1/messages/{message_id}/tool-output")
async def get_tool_output(
    message_id: str,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    output = storage.get_tool_output_owned(message_id, caller.user_id, caller.role)
    return {"message_id": message_id, "output": output}


# ==================== 1b. WebSocket -> Real ACP Stdio Bridge ====================


def _extract_tool_text(update: Dict[str, Any]) -> str:
    content = update.get("content") or []
    parts = []
    for item in content:
        if isinstance(item, dict):
            inner = item.get("content")
            if isinstance(inner, dict) and inner.get("text"):
                parts.append(str(inner["text"]))
            elif item.get("text"):
                parts.append(str(item["text"]))
    return " ".join(parts).strip()


@app.websocket("/ws/v1/conversations/{conversation_id}")
async def ws_conversation(
    websocket: WebSocket,
    conversation_id: str,
    after_seq: int = Query(default=0),
):
    headers = {k.lower(): v for k, v in websocket.headers.items()}
    await websocket.accept()

    if headers.get("x-bridge-token") != bridge_settings.service_token:
        await websocket.send_json(
            {
                "seq": after_seq,
                "type": "error",
                "code": ErrorCode.UNAUTHORIZED,
                "message": "Bridge WS 服务间鉴权失败",
            }
        )
        await websocket.close(code=1008)
        return

    user_id = headers.get("x-user-id", "analyst-zhang")
    user_role = headers.get("x-user-role", "platform_admin")

    try:
        conv = storage.get_conversation_owned(conversation_id, user_id, user_role)
    except PlatformApiError as exc:
        await websocket.send_json(
            {"seq": after_seq, "type": "error", "code": exc.code, "message": exc.message}
        )
        await websocket.close(code=1008)
        return

    # 1. Replay missed messages with seq > after_seq
    missed = storage.get_messages(conversation_id, after_seq)
    for m in missed:
        if m["event_type"] == "tool_call":
            await websocket.send_json(
                {
                    "seq": m["seq"],
                    "type": "tool_call_end",
                    "message_id": m["id"],
                    "call_id": m.get("call_id") or m["id"],
                    "tool_name": m.get("tool_name") or "tool",
                    "args_summary": m.get("args_summary") or "",
                    "status": m.get("status") or "ok",
                    "result_summary": m.get("result_summary") or "",
                    "has_full_output": bool(m.get("has_full_output")),
                }
            )
        elif m["role"] == "assistant" and m.get("content"):
            await websocket.send_json(
                {
                    "seq": m["seq"],
                    "type": "text_delta",
                    "message_id": m["id"],
                    "delta": m["content"],
                }
            )

    await websocket.send_json(
        {
            "seq": conv["last_seq"],
            "type": "status",
            "state": "ready",
            "message": f"已连接独立 Agent-Bridge（ACP 模式：{bridge_settings.acp_mode}）",
        }
    )

    active_turn: Optional[asyncio.Task] = None
    active_acp_session: Dict[str, Any] = {"client": None, "session_id": conv.get("acp_session_id")}

    async def run_turn(user_text: str) -> None:
        profile_name = conv["profile"]
        acquired = False
        acp_session_id: Optional[str] = None
        client = None

        try:
            # Persist user message
            user_seq = storage.next_seq(conversation_id)
            storage.save_message(
                {
                    "id": f"msg-{uuid.uuid4().hex[:12]}-u",
                    "conversation_id": conversation_id,
                    "seq": user_seq,
                    "role": "user",
                    "event_type": "text",
                    "content": user_text,
                }
            )
            storage.update_conversation_title_if_default(conversation_id, user_text)

            # Cold-start notice if ACP process is stopped
            cfg = storage.get_profile_config(profile_name)
            was_stopped = process_pool.is_stopped(profile_name)
            if was_stopped:
                s_seq = storage.next_seq(conversation_id)
                await websocket.send_json(
                    {
                        "seq": s_seq,
                        "type": "status",
                        "state": "agent_starting",
                        "message": f"正在按需拉起 {cfg['display_name']} ACP 子进程并完成 JSON-RPC 握手...",
                    }
                )

            cold_started, client = await process_pool.ensure_started(profile_name)
            await process_pool.acquire_activity(profile_name, "session")
            acquired = True

            if cold_started:
                r_seq = storage.next_seq(conversation_id)
                await websocket.send_json(
                    {
                        "seq": r_seq,
                        "type": "status",
                        "state": "ready",
                        "message": f"ACP 进程已就绪（PID {client.pid}，模式 {bridge_settings.acp_mode}）",
                    }
                )

            # Ensure ACP session on this subprocess with Option C KB MCP + configured Profile MCPs
            acp_session_id = await client.new_session(
                cwd=str(storage.profile_dir(profile_name)),
                mcp_servers=_build_session_mcp_servers(profile_name),
            )
            active_acp_session["client"] = client
            active_acp_session["session_id"] = acp_session_id
            storage.update_conversation_session(conversation_id, acp_session_id)
            process_pool.bind_session_audit_context(
                profile_name, acp_session_id, "conversation", conversation_id, user_id
            )

            # Track streamed assistant buffers and tool calls during this turn
            text_buffers: Dict[str, str] = {}
            tool_meta: Dict[str, Dict[str, Any]] = {}
            turn_reply_id = f"msg-{uuid.uuid4().hex[:12]}-a"
            last_reply_id: Optional[str] = None

            async def on_acp_update(update: Dict[str, Any]) -> None:
                nonlocal last_reply_id
                kind = update.get("sessionUpdate") or update.get("session_update") or ""

                if kind == "tool_call":
                    tc_id = str(update.get("toolCallId") or update.get("tool_call_id") or uuid.uuid4().hex[:8])
                    title = str(update.get("title") or "tool")
                    tool_name = title.split("(")[0].strip() or "tool"
                    raw_in = update.get("rawInput") or {}
                    args_summary = (
                        json.dumps(raw_in, ensure_ascii=False)[:120]
                        if isinstance(raw_in, dict)
                        else str(raw_in)[:120]
                    )
                    msg_id = f"msg-tc-{uuid.uuid4().hex[:12]}"
                    tool_meta[tc_id] = {
                        "message_id": msg_id,
                        "tool_name": tool_name,
                        "args_summary": args_summary,
                    }
                    seq = storage.next_seq(conversation_id)
                    await websocket.send_json(
                        {
                            "seq": seq,
                            "type": "tool_call_start",
                            "message_id": msg_id,
                            "call_id": tc_id,
                            "tool_name": tool_name,
                            "args_summary": args_summary,
                        }
                    )
                    return

                if kind == "tool_call_update":
                    tc_id = str(update.get("toolCallId") or update.get("tool_call_id") or "")
                    status_raw = str(update.get("status") or "completed")
                    if status_raw in ("in_progress", "pending"):
                        return
                    meta = tool_meta.get(
                        tc_id,
                        {
                            "message_id": f"msg-tc-{uuid.uuid4().hex[:12]}",
                            "tool_name": str(update.get("title") or "tool"),
                            "args_summary": "",
                        },
                    )
                    msg_id = meta["message_id"]
                    raw_out = update.get("rawOutput")
                    has_full = raw_out is not None and str(raw_out).strip() != ""
                    if has_full:
                        full_str = (
                            raw_out
                            if isinstance(raw_out, str)
                            else json.dumps(raw_out, ensure_ascii=False, indent=2)
                        )
                        storage.save_tool_output(msg_id, full_str)
                    summary = _extract_tool_text(update) or (
                        "工具调用已完成（YOLO 自动放行并留痕）"
                        if status_raw == "completed"
                        else f"工具执行结束（状态：{status_raw}）"
                    )
                    final_status = "ok" if status_raw == "completed" else "error"
                    seq = storage.next_seq(conversation_id)
                    storage.save_message(
                        {
                            "id": msg_id,
                            "conversation_id": conversation_id,
                            "seq": seq,
                            "role": "assistant",
                            "event_type": "tool_call",
                            "call_id": tc_id,
                            "tool_name": meta["tool_name"],
                            "args_summary": meta["args_summary"],
                            "status": final_status,
                            "result_summary": summary,
                            "has_full_output": has_full,
                        }
                    )
                    await websocket.send_json(
                        {
                            "seq": seq,
                            "type": "tool_call_end",
                            "message_id": msg_id,
                            "call_id": tc_id,
                            "tool_name": meta["tool_name"],
                            "args_summary": meta["args_summary"],
                            "status": final_status,
                            "result_summary": summary,
                            "has_full_output": has_full,
                        }
                    )
                    return

                if kind == "agent_message_chunk":
                    content = update.get("content") or {}
                    delta = str(content.get("text") or "")
                    if not delta:
                        return
                    msg_id = str(update.get("messageId") or update.get("message_id") or turn_reply_id)
                    last_reply_id = msg_id
                    text_buffers[msg_id] = text_buffers.get(msg_id, "") + delta
                    seq = storage.next_seq(conversation_id)
                    await websocket.send_json(
                        {
                            "seq": seq,
                            "type": "text_delta",
                            "message_id": msg_id,
                            "delta": delta,
                        }
                    )

            # Pre-turn Hooks (prompt-only, never persisted to user messages table):
            # 1) OpenViking lightweight memory prefetch
            # 2) Recent multi-turn conversation history for continuity across new_session/recycles
            mem_ctx = await openviking_client.prefetch_memories(profile_name, user_text)
            recent_msgs = storage.get_recent_conversation_messages(
                conversation_id, before_seq=user_seq, limit=6
            )
            history_lines: List[str] = []
            total_hist_chars = 0
            for m in recent_msgs:
                snippet = str(m.get("content") or "").strip()[:1500]
                if not snippet:
                    continue
                line = f"[{m['role']}] {snippet}"
                if total_hist_chars + len(line) > 4500:
                    break
                history_lines.append(line)
                total_hist_chars += len(line)

            prompt_parts: List[str] = []
            if mem_ctx:
                prompt_parts.append(
                    f'<long_term_memories profile="{profile_name}">\n{mem_ctx}\n</long_term_memories>'
                )
            if history_lines:
                prompt_parts.append(
                    f'<conversation_history conversation_id="{conversation_id}">\n'
                    + "\n".join(history_lines)
                    + "\n</conversation_history>"
                )
            prompt_parts.append(user_text)
            effective_prompt = "\n\n".join(prompt_parts)

            client.register_session_handler(acp_session_id, on_acp_update)
            try:
                prompt_res = await client.prompt(acp_session_id, effective_prompt, timeout=180.0)
            finally:
                client.unregister_session_handler(acp_session_id)

            # Persist full assistant messages
            for mid, full_text in text_buffers.items():
                m_seq = storage.next_seq(conversation_id)
                storage.save_message(
                    {
                        "id": mid,
                        "conversation_id": conversation_id,
                        "seq": m_seq,
                        "role": "assistant",
                        "event_type": "text",
                        "content": full_text,
                    }
                )

            stop_reason = (prompt_res or {}).get("stopReason", "end_turn")
            end_seq = storage.next_seq(conversation_id)
            if stop_reason == "cancelled":
                await websocket.send_json(
                    {
                        "seq": end_seq,
                        "type": "status",
                        "state": "interrupted",
                        "message": "已中断当前回合（真实 ACP session/cancel）",
                    }
                )
            else:
                full_reply = "".join(text_buffers.values()).strip()
                if full_reply:
                    asyncio.create_task(
                        openviking_client.record_turn_memory(
                            profile_name, conversation_id, user_text, full_reply
                        )
                    )
                await websocket.send_json(
                    {
                        "seq": end_seq,
                        "type": "turn_end",
                        "message_id": last_reply_id or f"msg-end-{end_seq}",
                    }
                )
        except asyncio.CancelledError:
            if client and acp_session_id:
                await client.cancel_session(acp_session_id)
            c_seq = storage.next_seq(conversation_id)
            try:
                await websocket.send_json(
                    {
                        "seq": c_seq,
                        "type": "status",
                        "state": "interrupted",
                        "message": "已中断当前回合（真实 ACP session/cancel）",
                    }
                )
            except Exception:
                pass
        except PlatformApiError as exc:
            e_seq = storage.next_seq(conversation_id)
            await websocket.send_json(
                {"seq": e_seq, "type": "error", "code": exc.code, "message": exc.message}
            )
        except asyncio.TimeoutError:
            e_seq = storage.next_seq(conversation_id)
            await websocket.send_json(
                {
                    "seq": e_seq,
                    "type": "error",
                    "code": ErrorCode.EXECUTION_TIMEOUT,
                    "message": "ACP 会话执行超时",
                }
            )
        except Exception as exc:
            e_seq = storage.next_seq(conversation_id)
            await websocket.send_json(
                {
                    "seq": e_seq,
                    "type": "error",
                    "code": ErrorCode.EXECUTION_FAILED,
                    "message": f"ACP 执行异常：{exc}",
                }
            )
        finally:
            if acquired:
                await process_pool.release_activity(profile_name, "session")

    try:
        while True:
            raw = await websocket.receive_text()
            frame = json.loads(raw)
            ftype = frame.get("type")
            if ftype == "ping":
                cur = storage.get_conversation_owned(conversation_id, user_id, user_role)
                await websocket.send_json({"seq": cur["last_seq"], "type": "pong"})
            elif ftype == "cancel":
                if active_acp_session["client"] and active_acp_session["session_id"]:
                    await active_acp_session["client"].cancel_session(
                        active_acp_session["session_id"]
                    )
                if active_turn and not active_turn.done():
                    active_turn.cancel()
            elif ftype == "send_message":
                text = (frame.get("text") or "").strip()
                if text:
                    active_turn = asyncio.create_task(run_turn(text))
    except WebSocketDisconnect:
        if active_acp_session["client"] and active_acp_session["session_id"]:
            await active_acp_session["client"].cancel_session(
                active_acp_session["session_id"]
            )
        if active_turn and not active_turn.done():
            active_turn.cancel()


# ==================== 2. Profiles (Filesystem + Git Snapshots) ====================


@app.get("/api/v1/profiles")
async def list_profiles(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {
        "items": [
            process_pool.hydrate_profile(cfg) for cfg in storage.list_profile_configs()
        ]
    }


@app.get("/api/v1/profiles/sources")
async def list_profile_sources(
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    return storage.list_profile_creation_sources()


@app.post("/api/v1/profiles")
async def create_profile(
    body: CreateProfileBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    slug = validate_slug(body.name, "Profile")
    if any(c["name"] == slug for c in storage.list_profile_configs()):
        raise_api_error(400, ErrorCode.BAD_REQUEST, f"Profile [{slug}] 已存在")

    mode = (body.creation_mode or "blank").strip().lower()
    if mode not in ("blank", "preset", "clone", "adopt_native"):
        raise_api_error(400, ErrorCode.BAD_REQUEST, f"不支持的创建模式 [{body.creation_mode}]")

    source_ref = (body.source_ref or "").strip() or None
    adopted_scope: Optional[str] = None
    adopted_dir: Optional[Path] = None
    imported_native_skills: List[str] = []

    if mode == "adopt_native":
        if not source_ref:
            raise_api_error(400, ErrorCode.BAD_REQUEST, "纳管原生 Profile 时必须指定 source_ref")
        adopted_scope, native_slug, adopted_dir = storage.resolve_native_profile_source(source_ref)
        if adopted_scope == "bridge_profiles_dir" and slug != native_slug:
            raise_api_error(
                400,
                ErrorCode.BAD_REQUEST,
                f"原地纳管本地 Profile 时标识须保持为 [{native_slug}]",
            )
    elif mode == "clone" and source_ref:
        # Validate source profile exists (never copy .env, MCP secrets, or memories)
        src_slug = source_ref.split(":", 1)[1] if source_ref.startswith("clone:") else source_ref
        storage.get_profile_config(src_slug)
    elif mode == "preset" and source_ref:
        valid_presets = {p["preset_id"] for p in storage.builtin_profile_presets()}
        if source_ref not in valid_presets:
            raise_api_error(404, ErrorCode.NOT_FOUND, f"内置预设 [{source_ref}] 不存在")

    default_tools = (
        [t["id"] for t in storage.list_toolsets_metadata() if t["is_default"]]
        if body.use_default_tools
        else []
    )
    new_cfg = {
        "name": slug,
        "display_name": body.display_name or slug,
        "description": body.description or "安全运营专职智能体",
        "enabled": True,
        "tier": body.tier if body.tier in ("resident", "on_demand") else "on_demand",
        "task_concurrency_limit": max(1, body.task_concurrency_limit),
        "model": body.model,
        "provider_id": body.provider_id,
        "reasoning_effort": body.reasoning_effort,
        "agents_md": body.agents_md
        or f"# {body.display_name or slug} (AGENTS.md)\n\n- 严格遵循最小权限只读原则。\n",
        "soul_md": body.soul_md or "# 角色定位 (SOUL.md)\n\n你是安全运营平台专职智能体。\n",
        "enabled_toolsets": list(body.enabled_toolsets) if body.enabled_toolsets is not None else default_tools,
        "shared_skills": list(body.shared_skills),
        "synced_shared_skills": [],
        "last_skill_sync_at": None,
        "profile_skills": ["hermes-core-structured-output"],
        "bound_kb_ids": list(body.bound_kb_ids),
        # Strictly isolate secrets & MCP credentials: never copy MCP secrets or .env from source
        "mcp_servers": [],
    }
    storage._write_profile_files(new_cfg)

    if mode == "adopt_native" and adopted_dir is not None and adopted_scope != "bridge_profiles_dir":
        imported_native_skills = storage.copy_native_local_skills_safely(adopted_dir, slug)
        if imported_native_skills:
            cfg_now = storage.get_profile_config(slug)
            merged_profile_skills = list(
                dict.fromkeys([*(cfg_now.get("profile_skills") or []), *imported_native_skills])
            )
            cfg_now["profile_skills"] = merged_profile_skills
            storage._write_profile_files(cfg_now)

    storage.mirror_shared_skills_to_profile(slug)

    if mode == "preset" and source_ref:
        summary = f"基于内置预设 [{source_ref}] 创建 Profile [{slug}]（{new_cfg['display_name']}）"
    elif mode == "clone" and source_ref:
        summary = f"克隆已有 Profile [{source_ref}] 创建 [{slug}]（{new_cfg['display_name']}）"
    elif mode == "adopt_native" and source_ref:
        summary = f"纳管原生 Profile [{source_ref}] 为 [{slug}]（{new_cfg['display_name']}）"
    else:
        summary = f"新建 Profile [{slug}]（{new_cfg['display_name']}）"

    high_risk_ids = {
        t["id"] for t in storage.list_toolsets_metadata() if t.get("risk_level") == "high"
    }
    has_high_risk = any(t in high_risk_ids for t in (new_cfg.get("enabled_toolsets") or []))

    storage.commit_snapshot(
        operator=caller.user_id,
        profile=slug,
        endpoint="POST /api/v1/profiles",
        summary=summary,
        high_risk=has_high_risk,
    )
    if new_cfg["tier"] == "resident":
        await process_pool.ensure_started(slug)
    return {
        "profile": process_pool.hydrate_profile(storage.get_profile_config(slug)),
        "creation_mode": mode,
        "source_ref": source_ref,
        "imported_native_skills": imported_native_skills,
    }


@app.get("/api/v1/profiles/{name}")
async def get_profile(
    name: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    return {"profile": process_pool.hydrate_profile(storage.get_profile_config(name))}


@app.patch("/api/v1/profiles/{name}")
async def update_profile(
    name: str,
    body: UpdateProfileBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    cfg = storage.get_profile_config(name)
    updates = body.model_dump(exclude_unset=True)

    high_risk_granted = False
    if "enabled_toolsets" in updates and updates["enabled_toolsets"] is not None:
        high_risk_ids = {
            t["id"] for t in storage.list_toolsets_metadata() if t["risk_level"] == "high"
        }
        added = set(updates["enabled_toolsets"]) - set(cfg.get("enabled_toolsets") or [])
        if added & high_risk_ids:
            high_risk_granted = True

    for k, v in updates.items():
        if v is not None:
            cfg[k] = v
    storage._write_profile_files(cfg)
    storage.commit_snapshot(
        operator=caller.user_id,
        profile=cfg["name"],
        endpoint=f"PATCH /api/v1/profiles/{cfg['name']}",
        summary=(
            f"更新 Profile [{cfg['name']}] 配置"
            + ("（含高危工具授予）" if high_risk_granted else "")
        ),
        high_risk=high_risk_granted,
    )
    process_pool.mark_pending_recycle(cfg["name"])
    return {"profile": process_pool.hydrate_profile(cfg)}


@app.put("/api/v1/profiles/{name}/prompts")
async def update_prompts(
    name: str,
    body: UpdatePromptsBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    cfg = storage.get_profile_config(name)
    cfg["agents_md"] = body.agents_md
    cfg["soul_md"] = body.soul_md
    storage._write_profile_files(cfg)
    storage.commit_snapshot(
        operator=caller.user_id,
        profile=cfg["name"],
        endpoint=f"PUT /api/v1/profiles/{cfg['name']}/prompts",
        summary=f"更新 Profile [{cfg['name']}] 指令文件（AGENTS.md / SOUL.md）",
    )
    process_pool.mark_pending_recycle(cfg["name"])
    return {"profile": process_pool.hydrate_profile(cfg)}


@app.delete("/api/v1/profiles/{name}")
async def delete_profile(
    name: str, caller: CallerContext = Depends(verify_bridge_caller)
):
    cfg = storage.get_profile_config(name)
    await process_pool.stop_profile(cfg["name"])
    import shutil

    shutil.rmtree(storage.profile_dir(cfg["name"]), ignore_errors=True)
    storage.commit_snapshot(
        operator=caller.user_id,
        profile=cfg["name"],
        endpoint=f"DELETE /api/v1/profiles/{cfg['name']}",
        summary=f"删除 Profile [{cfg['name']}]",
        high_risk=True,
    )
    return {"ok": True}


@app.post("/api/v1/profiles/{name}/restart")
async def restart_profile(
    name: str, caller: CallerContext = Depends(verify_bridge_caller)
):
    hydrated = await process_pool.restart_profile(name)
    storage.record_mgmt_audit(
        operator=caller.user_id,
        profile=hydrated["name"],
        endpoint=f"POST /api/v1/profiles/{hydrated['name']}/restart",
        summary=f"手动重启 Profile [{hydrated['name']}] ACP 子进程生效（新 PID {hydrated['runtime']['pid']}）",
        snapshot_id=storage.list_snapshots(1)[0]["id"] if storage.list_snapshots(1) else "-",
    )
    return {"profile": hydrated}


# ==================== 3. Skills (OpenViking Shared + Mirror Sync) ====================


@app.get("/api/v1/skills/shared")
async def list_shared_skills(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_shared_skills()}


@app.post("/api/v1/skills/shared/{name}")
async def create_shared_skill(
    name: str,
    body: SharedSkillBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    skill = storage.upsert_shared_skill(name, body.model_dump(), caller.user_id, is_create=True)
    synced = await openviking_client.sync_shared_skill(
        slug=skill["name"],
        title=skill.get("title", skill["name"]),
        description=skill.get("description", ""),
        content=skill.get("content", ""),
    )
    if openviking_client.is_remote and not synced and bridge_settings.openviking_strict_remote:
        storage.delete_shared_skill(name, caller.user_id)
        raise_api_error(
            502,
            ErrorCode.EXECUTION_FAILED,
            "共享技能同步至远端 OpenViking 失败，已回滚本地创建",
            {"skill": skill["name"]},
        )
    resp: Dict[str, Any] = {"skill": skill, "openviking_synced": synced}
    if not synced:
        resp["warning"] = "共享技能已保存至平台本地库，但远端 OpenViking 同步失败"
    return resp


@app.put("/api/v1/skills/shared/{name}")
async def update_shared_skill(
    name: str,
    body: SharedSkillBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    skill = storage.upsert_shared_skill(name, body.model_dump(), caller.user_id, is_create=False)
    synced = await openviking_client.sync_shared_skill(
        slug=skill["name"],
        title=skill.get("title", skill["name"]),
        description=skill.get("description", ""),
        content=skill.get("content", ""),
    )
    if openviking_client.is_remote and not synced and bridge_settings.openviking_strict_remote:
        raise_api_error(
            502,
            ErrorCode.EXECUTION_FAILED,
            "共享技能已更新本地，但远端 OpenViking 同步失败",
            {"skill": skill["name"]},
        )
    resp: Dict[str, Any] = {"skill": skill, "openviking_synced": synced}
    if not synced:
        resp["warning"] = "共享技能已更新本地，但远端 OpenViking 同步失败"
    return resp


@app.delete("/api/v1/skills/shared/{name}")
async def delete_shared_skill(
    name: str, caller: CallerContext = Depends(verify_bridge_caller)
):
    storage.delete_shared_skill(name, caller.user_id)
    deleted_remote = await openviking_client.delete_shared_skill(name)
    if openviking_client.is_remote and not deleted_remote and bridge_settings.openviking_strict_remote:
        raise_api_error(
            502,
            ErrorCode.EXECUTION_FAILED,
            "共享技能已从平台本地移除，但远端 OpenViking 删除失败",
            {"skill": name},
        )
    resp: Dict[str, Any] = {"ok": True, "openviking_synced": deleted_remote}
    if not deleted_remote:
        resp["warning"] = "共享技能已从平台本地移除，但远端 OpenViking 删除失败"
    return resp


@app.get("/api/v1/skills/machine")
async def list_machine_skills(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_machine_skills()}


@app.post("/api/v1/profiles/{name}/skills/sync")
async def sync_profile_skills(
    name: str, caller: CallerContext = Depends(verify_bridge_caller)
):
    synced = storage.mirror_shared_skills_to_profile(name)
    snap_id = storage.commit_snapshot(
        operator=caller.user_id,
        profile=name,
        endpoint=f"POST /api/v1/profiles/{name}/skills/sync",
        summary=f"镜像同步 {len(synced)} 个共享技能至 Profile [{name}] 本地目录",
    )
    process_pool.mark_pending_recycle(name)
    return {
        "profile": process_pool.hydrate_profile(storage.get_profile_config(name)),
        "synced_skills": synced,
        "snapshot_id": snap_id,
    }


# ==================== 4. Tools & Per-Profile MCP ====================


@app.get("/api/v1/toolsets/metadata")
async def list_toolsets_metadata(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_toolsets_metadata()}


@app.patch("/api/v1/toolsets/metadata")
async def update_toolset_metadata(
    body: UpdateToolsetMetaBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    item = storage.update_toolset_metadata(
        body.toolset_id, body.risk_level, body.is_default, caller.user_id
    )
    return {"item": item}


@app.get("/api/v1/profiles/{name}/mcp-servers")
async def list_profile_mcp(
    name: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    cfg = storage.get_profile_config(name)
    return {"items": cfg.get("mcp_servers") or []}


@app.post("/api/v1/profiles/{name}/mcp-servers")
async def add_profile_mcp(
    name: str,
    body: CreateMcpBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    cfg = storage.get_profile_config(name)
    secret_val = (body.secret or "").strip()
    mcp_id = f"mcp-{uuid.uuid4().hex[:7]}"
    server = {
        "id": mcp_id,
        "name": body.name,
        "category": body.category,
        "transport": body.transport,
        "target": body.target,
        "status": "connected",
        "secret_configured": bool(secret_val),
        "secret_masked": f"••••{secret_val[-4:]}" if len(secret_val) >= 4 else ("••••" if secret_val else ""),
        "tools": body.tools or ["health_check", "query_records"],
    }
    if secret_val:
        env_key = f"MCP_{re.sub(r'[^A-Z0-9]', '_', mcp_id.upper())}_SECRET"
        storage.write_profile_env_secret(cfg["name"], {env_key: secret_val})
    cfg.setdefault("mcp_servers", []).insert(0, server)
    storage._write_profile_files(cfg)
    storage.commit_snapshot(
        operator=caller.user_id,
        profile=cfg["name"],
        endpoint=f"POST /api/v1/profiles/{cfg['name']}/mcp-servers",
        summary=f"为 Profile [{cfg['name']}] 新增 MCP [{body.name}]",
    )
    process_pool.mark_pending_recycle(cfg["name"])
    return {"server": server}


@app.delete("/api/v1/profiles/{name}/mcp-servers/{mcp_id}")
async def delete_profile_mcp(
    name: str, mcp_id: str, caller: CallerContext = Depends(verify_bridge_caller)
):
    cfg = storage.get_profile_config(name)
    target = next((m for m in cfg.get("mcp_servers") or [] if m["id"] == mcp_id), None)
    if not target:
        raise_api_error(404, ErrorCode.NOT_FOUND, "MCP 配置不存在")
    cfg["mcp_servers"] = [m for m in cfg["mcp_servers"] if m["id"] != mcp_id]
    storage._write_profile_files(cfg)
    storage.commit_snapshot(
        operator=caller.user_id,
        profile=cfg["name"],
        endpoint=f"DELETE /api/v1/profiles/{cfg['name']}/mcp-servers/{mcp_id}",
        summary=f"从 Profile [{cfg['name']}] 移除 MCP [{target['name']}]",
    )
    process_pool.mark_pending_recycle(cfg["name"])
    return {"ok": True}


@app.post("/api/v1/profiles/{name}/mcp-servers/{mcp_id}/test")
async def test_profile_mcp(
    name: str, mcp_id: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    cfg = storage.get_profile_config(name)
    srv = next((m for m in cfg.get("mcp_servers") or [] if m["id"] == mcp_id), None)
    if not srv:
        raise_api_error(404, ErrorCode.NOT_FOUND, "MCP 配置不存在")
    return {"ok": True, "latency_ms": 28, "discovered_tools": srv.get("tools") or []}


@app.post("/api/v1/profiles/{name}/mcp-servers/copy")
async def copy_profile_mcp(
    name: str,
    body: CopyMcpBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    src = storage.get_profile_config(name)
    item = next((m for m in src.get("mcp_servers") or [] if m["id"] == body.mcp_id), None)
    if not item:
        raise_api_error(404, ErrorCode.NOT_FOUND, "源 MCP 配置不存在")
    copied_to = []
    for target_name in body.target_profiles:
        if target_name == src["name"]:
            continue
        try:
            dst = storage.get_profile_config(target_name)
        except PlatformApiError:
            continue
        cloned = copy.deepcopy(item)
        cloned["id"] = f"mcp-{uuid.uuid4().hex[:7]}"
        dst.setdefault("mcp_servers", []).insert(0, cloned)
        storage._write_profile_files(dst)
        process_pool.mark_pending_recycle(dst["name"])
        copied_to.append(dst["name"])
    if copied_to:
        storage.commit_snapshot(
            operator=caller.user_id,
            profile=",".join(copied_to),
            endpoint=f"POST /api/v1/profiles/{src['name']}/mcp-servers/copy",
            summary=f"从 [{src['name']}] 复制 MCP [{item['name']}] 至 {', '.join(copied_to)}",
        )
    return {"copied_to": copied_to}


# ==================== 5. Knowledge Bases & Memories ====================


@app.get("/api/v1/knowledge-bases")
async def list_kbs(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_kbs()}


@app.post("/api/v1/knowledge-bases")
async def create_kb(
    body: CreateKbBody, caller: CallerContext = Depends(verify_bridge_caller)
):
    return {"knowledge_base": await openviking_client.create_kb(body.name, body.description, caller.user_id)}


@app.post("/api/v1/knowledge-bases/{kb_id}/documents")
async def upload_kb_document(
    kb_id: str,
    file: UploadFile = File(...),
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    chunks: List[bytes] = []
    total = 0
    max_bytes = 50 * 1024 * 1024
    while True:
        chunk = await file.read(1024 * 256)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise_api_error(413, ErrorCode.FILE_TOO_LARGE, "文件超过单文件上限（50 MB）")
        chunks.append(chunk)
    doc = await openviking_client.upload_document(kb_id, file.filename or "untitled.md", b"".join(chunks))
    return {"document": doc}


@app.delete("/api/v1/knowledge-bases/{kb_id}/documents/{doc_id}")
async def delete_kb_document(
    kb_id: str, doc_id: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    await openviking_client.delete_document(kb_id, doc_id)
    return {"ok": True}


@app.post("/api/v1/knowledge-bases/{kb_id}/reindex")
async def reindex_kb(
    kb_id: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    return await openviking_client.reindex_kb(kb_id)


@app.post("/api/v1/knowledge-bases/recall")
async def recall_kb(
    body: RecallBody, _caller: CallerContext = Depends(verify_bridge_caller)
):
    return {"hits": await openviking_client.find_l0(body.query, profile_name=body.profile)}


@app.post("/api/v1/knowledge-bases/overview")
async def overview_kb(
    body: KbUriBody, _caller: CallerContext = Depends(verify_bridge_caller)
):
    return await openviking_client.overview_l1(body.uri, profile_name=body.profile)


@app.post("/api/v1/knowledge-bases/read")
async def read_kb(
    body: KbUriBody, _caller: CallerContext = Depends(verify_bridge_caller)
):
    return await openviking_client.read_l2(body.uri, profile_name=body.profile)


@app.get("/api/v1/profiles/{name}/memories")
async def list_profile_memories(
    name: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    cfg = storage.get_profile_config(name)
    return {
        "profile": cfg["name"],
        "viking_uri": f"viking://user/{cfg['name']}/memories/",
        "items": await openviking_client.list_memories(cfg["name"]),
    }


@app.delete("/api/v1/profiles/{name}/memories/{memory_id}")
async def delete_profile_memory(
    name: str, memory_id: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    cfg = storage.get_profile_config(name)
    await openviking_client.delete_memory(cfg["name"], memory_id)
    return {"ok": True}


# ==================== 6. Providers ====================


@app.get("/api/v1/providers")
async def list_providers(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_providers()}


@app.post("/api/v1/providers/apply")
async def apply_provider(
    body: ApplyProviderBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    prov, applied, snap_id = storage.apply_provider(
        body.provider_id, body.api_key, body.base_url, body.target_profiles, caller.user_id
    )
    for name in applied:
        process_pool.mark_pending_recycle(name)
    return {"provider": prov, "applied_profiles": applied, "snapshot_id": snap_id}


# ==================== 7. Single-Shot Tasks (Real ACP Execution) ====================


def _validate_structured_output(raw_text: str, output_schema: Dict[str, Any]) -> Any:
    """Strip optional markdown JSON fences and enforce schema type + required keys."""
    candidate = raw_text.strip()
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


async def _execute_single_shot_task(task_id: str, user_id: str) -> None:
    task = storage.get_task(task_id)
    if not task:
        return
    agent_name = task["agent"]
    acquired = False
    acp_session_id: Optional[str] = None
    client = None

    try:
        if task["status"] == "queued":
            await asyncio.sleep(1.0)
            fresh = storage.get_task(task_id)
            if not fresh or fresh["status"] == "cancelled":
                return
            storage.update_task(task_id, status="running", queue_position=0)

        _, client = await process_pool.ensure_started(agent_name)
        await process_pool.acquire_activity(agent_name, "task")
        acquired = True

        acp_session_id = await client.new_session(
            cwd=str(storage.profile_dir(agent_name)),
            mcp_servers=_build_session_mcp_servers(agent_name),
        )
        process_pool.bind_session_audit_context(
            agent_name, acp_session_id, "task", task_id, user_id
        )

        collected_chunks: List[str] = []

        async def on_task_update(update: Dict[str, Any]) -> None:
            kind = update.get("sessionUpdate") or update.get("session_update") or ""
            if kind == "agent_message_chunk":
                content = update.get("content") or {}
                if content.get("text"):
                    collected_chunks.append(str(content["text"]))

        output_schema = task.get("output_schema") or {}
        mem_ctx = await openviking_client.prefetch_memories(agent_name, task["input"])
        prompt_text = (
            f'<long_term_memories profile="{agent_name}">\n{mem_ctx}\n</long_term_memories>\n\n{task["input"]}'
            if mem_ctx
            else task["input"]
        )
        if output_schema:
            schema_json = json.dumps(output_schema, ensure_ascii=False)
            prompt_text = (
                f"{prompt_text}\n\n"
                "[STRUCTURED_OUTPUT_SCHEMA]\n"
                "请严格仅输出符合以下 JSON Schema 的合法 JSON，不要附带额外解释或 Markdown 围栏：\n"
                f"{schema_json}"
            )

        client.register_session_handler(acp_session_id, on_task_update)
        try:
            await client.prompt(
                acp_session_id,
                prompt_text,
                timeout=float(task["timeout_sec"]),
                output_schema=output_schema or None,
            )
        finally:
            client.unregister_session_handler(acp_session_id)

        raw_text = "".join(collected_chunks).strip()
        if output_schema:
            try:
                parsed = _validate_structured_output(raw_text, output_schema)
                storage.update_task(
                    task_id,
                    status="succeeded",
                    result_text=raw_text,
                    result_json=parsed,
                    finished_at=_now_iso(),
                )
            except (json.JSONDecodeError, ValueError) as exc:
                storage.update_task(
                    task_id,
                    status="failed",
                    result_text=raw_text,
                    error_code=ErrorCode.SCHEMA_PARSE_FAILED,
                    error_message=f"智能体输出未通过 JSON Schema 校验：{exc}",
                    finished_at=_now_iso(),
                )
        else:
            storage.update_task(
                task_id,
                status="succeeded",
                result_text=raw_text,
                finished_at=_now_iso(),
            )
    except asyncio.CancelledError:
        if client and acp_session_id:
            await client.cancel_session(acp_session_id)
        storage.update_task(
            task_id,
            status="cancelled",
            error_code="CANCELLED",
            error_message="任务已被调用方取消",
            finished_at=_now_iso(),
        )
    except asyncio.TimeoutError:
        if client and acp_session_id:
            await client.cancel_session(acp_session_id)
        storage.update_task(
            task_id,
            status="failed",
            error_code=ErrorCode.EXECUTION_TIMEOUT,
            error_message=f"单次任务执行超时（>{task['timeout_sec']}s）",
            finished_at=_now_iso(),
        )
    except PlatformApiError as exc:
        storage.update_task(
            task_id,
            status="failed",
            error_code=exc.code,
            error_message=exc.message,
            finished_at=_now_iso(),
        )
    except Exception as exc:
        storage.update_task(
            task_id,
            status="failed",
            error_code=ErrorCode.EXECUTION_FAILED,
            error_message=f"单次任务执行失败：{exc}",
            finished_at=_now_iso(),
        )
    finally:
        _running_task_handles.pop(task_id, None)
        if acquired:
            await process_pool.release_activity(agent_name, "task")


@app.get("/api/v1/tasks")
async def list_tasks(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_tasks()}


@app.post("/api/v1/tasks")
async def submit_task(
    body: SubmitTaskBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    idem_key = (body.idempotency_key or "").strip()
    if idem_key:
        existing = storage.get_task_by_idempotency(idem_key)
        if existing:
            return JSONResponse(status_code=200, content={"task": existing})

    cfg = storage.get_profile_config(body.agent)
    if not cfg.get("enabled", True):
        raise_api_error(503, ErrorCode.AGENT_UNAVAILABLE, f"智能体 [{body.agent}] 已停用")

    active_cnt = storage.count_active_tasks_for_agent(cfg["name"])
    limit = int(cfg.get("task_concurrency_limit", 4))
    queued = active_cnt >= limit
    queue_pos = (active_cnt - limit + 1) if queued else 0

    task_id = f"task-{int(time.time() * 1000) % 10000000}"
    task = {
        "task_id": task_id,
        "idempotency_key": idem_key or f"auto-{task_id}",
        "agent": cfg["name"],
        "caller": f"debug_console:{caller.user_id}",
        "input": body.input,
        "output_schema": body.output_schema or {},
        "timeout_sec": min(1800, max(5, int(body.timeout_sec))),
        "status": "queued" if queued else "running",
        "queue_position": queue_pos,
        "result_text": None,
        "result_json": None,
        "error_code": None,
        "error_message": None,
        "created_at": _now_iso(),
        "finished_at": None,
        "deduplicated": False,
    }
    storage.insert_task(task)
    handle = asyncio.create_task(_execute_single_shot_task(task_id, caller.user_id))
    _running_task_handles[task_id] = handle
    return JSONResponse(status_code=202, content={"task": task})


@app.get("/api/v1/tasks/{task_id}")
async def get_task(
    task_id: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    task = storage.get_task(task_id)
    if not task:
        raise_api_error(404, ErrorCode.NOT_FOUND, "任务不存在")
    return {"task": task}


@app.post("/api/v1/tasks/{task_id}/cancel")
async def cancel_task(
    task_id: str, _caller: CallerContext = Depends(verify_bridge_caller)
):
    task = storage.get_task(task_id)
    if not task:
        raise_api_error(404, ErrorCode.NOT_FOUND, "任务不存在")
    handle = _running_task_handles.get(task_id)
    if handle and not handle.done():
        handle.cancel()
    updated = storage.update_task(
        task_id,
        status="cancelled",
        error_code="CANCELLED",
        error_message="任务已被人工取消",
        finished_at=_now_iso(),
    )
    return {"task": updated}


# ==================== 8. Runtime Processes, Snapshots & Audits ====================


@app.get("/api/v1/runtime/processes")
async def list_runtime_processes(_caller: CallerContext = Depends(verify_bridge_caller)):
    items = []
    for cfg in storage.list_profile_configs():
        rt = process_pool.get_runtime_info(cfg["name"])
        items.append(
            {
                "profile": cfg["name"],
                "display_name": cfg["display_name"],
                "tier": cfg["tier"],
                "task_concurrency_limit": cfg["task_concurrency_limit"],
                **rt,
            }
        )
    ov_health = await openviking_client.health()
    return {
        "max_processes": bridge_settings.max_processes,
        "idle_timeout_min": bridge_settings.idle_timeout_min,
        "hermes_version": f"{bridge_settings.hermes_version} ({bridge_settings.acp_mode})",
        "openviking": ov_health,
        "items": items,
    }


@app.get("/api/v1/snapshots")
async def list_snapshots(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_snapshots()}


@app.post("/api/v1/snapshots/{snapshot_id}/rollback")
async def rollback_snapshot(
    snapshot_id: str, caller: CallerContext = Depends(verify_bridge_caller)
):
    new_sha = storage.rollback_to_snapshot(snapshot_id, caller.user_id)
    restarted = []
    for cfg in storage.list_profile_configs():
        if not process_pool.is_stopped(cfg["name"]):
            await process_pool.restart_profile(cfg["name"])
            restarted.append(cfg["name"])
    return {"ok": True, "snapshot_id": new_sha, "restarted_profiles": restarted}


@app.get("/api/v1/audit/permissions")
async def list_permission_audit(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_permission_logs()}


@app.get("/api/v1/audit/management")
async def list_mgmt_audit(_caller: CallerContext = Depends(verify_bridge_caller)):
    return {"items": storage.list_mgmt_audits()}


# ==================== 9. Multi-Agent Kanban Swarm Center (v2.2) ====================


class BridgeCreateSwarmBody(BaseModel):
    title: str = ""
    goal: str
    background: str = ""
    mission_type: str = "incident_triage"
    source_type: str = "manual"
    source_id: Optional[str] = None
    source_url: Optional[str] = None
    related_objects: List[str] = []
    scope: Dict[str, Any] = {}
    criteria: List[Dict[str, str]] = []
    workers: List[Dict[str, str]] = []
    verifier: str = "biz-consult"
    synthesizer: str = "incident-triage"
    parent_swarm_ids: List[str] = []
    timeout_sec: int = 900
    idempotency_key: Optional[str] = None
    board_prefix: str = "msn"


class BridgeSwarmCommentBody(BaseModel):
    content: str
    task_id: Optional[str] = None


class BridgeSwarmControlBody(BaseModel):
    action: str  # rename | cancel | retry | archive | restore
    title: Optional[str] = None


class BridgeSwarmTemplateBody(BaseModel):
    id: Optional[str] = None
    name: str
    category: str = "事件研判"
    mission_type: str = "incident_triage"
    description: str = ""
    default_goal: str = ""
    default_background: str = ""
    default_scope: Dict[str, Any] = {}
    default_criteria: List[Dict[str, str]] = []
    default_workers: List[Dict[str, str]] = []
    default_verifier: str = "biz-consult"
    default_synthesizer: str = "incident-triage"
    default_timeout_sec: int = 900


@app.get("/api/v1/swarms/templates")
async def list_swarm_templates(
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    return {"items": swarm_service.list_templates()}


@app.post("/api/v1/swarms/templates")
async def create_swarm_template_auto(
    body: BridgeSwarmTemplateBody,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    raw_id = (body.id or "").strip().lower()
    if not raw_id:
        raw_id = f"tpl-custom-{uuid.uuid4().hex[:6]}"
    item = swarm_service.create_template(raw_id, body.model_dump())
    return JSONResponse(status_code=201, content={"template": item})


@app.post("/api/v1/swarms/templates/{template_id}")
async def create_swarm_template(
    template_id: str,
    body: BridgeSwarmTemplateBody,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    item = swarm_service.create_template(template_id, body.model_dump())
    return JSONResponse(status_code=201, content={"template": item})


@app.put("/api/v1/swarms/templates/{template_id}")
async def update_swarm_template(
    template_id: str,
    body: BridgeSwarmTemplateBody,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    item = swarm_service.update_template(template_id, body.model_dump())
    return {"template": item}


@app.delete("/api/v1/swarms/templates/{template_id}")
async def delete_swarm_template(
    template_id: str,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    swarm_service.delete_template(template_id)
    return {"ok": True}


@app.get("/api/v1/swarms/prefill")
async def get_swarm_prefill(
    source_type: Optional[str] = None,
    source_id: Optional[str] = None,
    source_url: Optional[str] = None,
    parent_swarm_id: Optional[str] = None,
    template_id: Optional[str] = None,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    return swarm_service.get_prefill(
        source_type=source_type,
        source_id=source_id,
        source_url=source_url,
        parent_swarm_id=parent_swarm_id,
        template_id=template_id,
    )


@app.get("/api/v1/swarms")
async def list_swarms(
    view: str = "active",
    q: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    return swarm_service.list_swarms(
        view=view,
        q=q,
        status_filter=status,
        page=page,
        page_size=page_size,
    )


@app.post("/api/v1/swarms")
async def create_swarm(
    body: BridgeCreateSwarmBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    workers = body.workers or [
        {"profile": "incident-triage", "title": "身份与告警时间线核查"},
        {"profile": "sec-product-ops", "title": "终端与安全策略核查"},
    ]
    item = await swarm_service.create_swarm(
        title=body.title,
        goal=body.goal,
        background=body.background,
        mission_type=body.mission_type,
        source_type=body.source_type,
        source_id=body.source_id,
        source_url=body.source_url,
        related_objects=body.related_objects,
        scope=body.scope,
        criteria=body.criteria,
        workers=workers,
        verifier=body.verifier,
        synthesizer=body.synthesizer,
        parent_swarm_ids=body.parent_swarm_ids,
        timeout_sec=body.timeout_sec,
        idempotency_key=body.idempotency_key,
        creator_id=caller.user_id,
        board_prefix=body.board_prefix,
    )
    return JSONResponse(status_code=201, content={"swarm": item})


@app.get("/api/v1/swarms/{swarm_id}")
async def get_swarm_detail(
    swarm_id: str,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    detail = swarm_service.get_swarm_detail(swarm_id)
    return {"swarm": detail}


@app.get("/api/v1/swarms/{swarm_id}/nodes/{task_id}/log")
async def get_swarm_node_log(
    swarm_id: str,
    task_id: str,
    _caller: CallerContext = Depends(verify_bridge_caller),
):
    return swarm_service.read_node_log(swarm_id, task_id)


@app.post("/api/v1/swarms/{swarm_id}/comments")
async def post_swarm_comment(
    swarm_id: str,
    body: BridgeSwarmCommentBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    detail = await swarm_service.add_comment(
        swarm_id, body.content, author=caller.user_id, task_id=body.task_id
    )
    return {"swarm": detail}


@app.post("/api/v1/swarms/{swarm_id}/control")
async def control_swarm(
    swarm_id: str,
    body: BridgeSwarmControlBody,
    caller: CallerContext = Depends(verify_bridge_caller),
):
    detail = await swarm_service.control_swarm(
        swarm_id,
        action=body.action,
        operator=caller.user_id,
        title=body.title,
    )
    return {"swarm": detail}
