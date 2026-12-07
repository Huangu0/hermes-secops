"""
FastAPI Cross-Network Entrypoint for Standalone Hermes single-agent.

Exposes only the controlled cross-network HTTP surface:
  - GET  /healthz
  - GET  /v1/agent/card
  - POST /v1/runs
  - GET  /v1/runs
  - GET  /v1/runs/{run_id}
  - POST /v1/runs/{run_id}/cancel
  - GET  /v1/sessions
  - GET  /v1/sessions/{session_key}
  - GET  /v1/tools
  - GET  /v1/skills
  - GET  /v1/skills/{skill_name}
  - GET  /v1/knowledge/index
  - POST /v1/knowledge/search
  - GET  /v1/knowledge/doc

Native Hermes Dashboard (`hermes serve`) runs independently on the management port
and shares the same `$HERMES_HOME` directory with zero cross-network exposure.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .acp_runtime import SingleProfileAcpRuntime
from .config import SingleAgentSettings, load_settings
from .discovery import (
    get_active_profile_skill,
    list_active_profile_skills,
    list_active_profile_tools,
)
from .errors import ErrorCode, SingleAgentError
from .knowledge import KnowledgeAdapter, LlmWikiAdapter, OpenVikingAdapter
from .run_engine import SingleAgentRunEngine
from .security import verify_cross_network_request
from .store import SingleAgentStore

logger = logging.getLogger("single_agent.api")


class RunSubmitRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=64000)
    profile: Optional[str] = Field(default=None, max_length=64)
    session_key: Optional[str] = Field(default=None, max_length=128)
    context: Optional[Dict[str, Any]] = None
    output_schema: Optional[Dict[str, Any]] = None
    timeout_sec: Optional[int] = Field(default=None, ge=10, le=3600)
    wait_sec: int = Field(default=0, ge=0, le=25)
    memory_mode: str = Field(default="read_only")


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(default="", max_length=500)
    top_k: int = Field(default=8, ge=1, le=50)


def _build_knowledge_adapter(
    settings: SingleAgentSettings, store: SingleAgentStore
) -> KnowledgeAdapter:
    if settings.knowledge_backend == "openviking":
        return OpenVikingAdapter(settings)
    return LlmWikiAdapter(settings, store)


def create_app(settings: Optional[SingleAgentSettings] = None) -> FastAPI:
    cfg = settings or load_settings()
    store = SingleAgentStore(cfg.db_path)
    runtime = SingleProfileAcpRuntime(cfg)
    knowledge = _build_knowledge_adapter(cfg, store)
    engine = SingleAgentRunEngine(cfg, store, runtime, knowledge)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            await runtime.ensure_started()
        except Exception as exc:
            logger.warning("Pre-warming active profile ACP failed (will lazy-start on request): %s", exc)
        yield
        await knowledge.close()
        await runtime.stop()

    app = FastAPI(
        title="Hermes Single-Agent Cross-Network API",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.store = store
    app.state.runtime = runtime
    app.state.knowledge = knowledge
    app.state.engine = engine

    @app.exception_handler(SingleAgentError)
    async def _handle_api_error(_req: Request, exc: SingleAgentError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "detail": exc.detail},
        )

    async def _require_auth(request: Request) -> str:
        return await verify_cross_network_request(request, cfg, store)

    @app.get("/healthz")
    async def healthz() -> Dict[str, Any]:
        return {
            "status": "ok",
            "service": "hermes-single-agent",
            "active_profile": cfg.active_profile,
            "knowledge_backend": cfg.knowledge_backend,
            "acp_alive": runtime.is_alive,
        }

    @app.get("/v1/agent/card")
    async def agent_card(_trace: str = Depends(_require_auth)) -> Dict[str, Any]:
        tools_summary = list_active_profile_tools(cfg)
        skills_summary = list_active_profile_skills(cfg)
        return {
            "service": "hermes-single-agent",
            "version": "1.0.0",
            "active_profile": cfg.active_profile,
            "runtime_protocol": "acp-sdk",
            "acp_mode": cfg.acp_mode,
            "acp_alive": runtime.is_alive,
            "knowledge_backend": cfg.knowledge_backend,
            "limits": {
                "default_timeout_sec": cfg.default_timeout_sec,
                "max_timeout_sec": cfg.max_timeout_sec,
                "max_sync_wait_sec": cfg.max_sync_wait_sec,
                **engine.active_counts(),
            },
            "capabilities": {
                "runs": True,
                "sessions": True,
                "tools_count": tools_summary["count"],
                "skills_count": skills_summary["count"],
                "knowledge": True,
            },
        }

    @app.post("/v1/runs")
    async def submit_run(
        body: RunSubmitRequest,
        trace_id: str = Depends(_require_auth),
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        status_code, payload = await engine.submit_run(
            prompt=body.prompt,
            profile=body.profile,
            session_key=body.session_key,
            context=body.context,
            output_schema=body.output_schema,
            timeout_sec=body.timeout_sec,
            wait_sec=body.wait_sec,
            memory_mode=body.memory_mode,
            idempotency_key=idempotency_key,
            trace_id=trace_id,
        )
        return JSONResponse(status_code=status_code, content=payload)

    @app.get("/v1/runs")
    async def list_runs(
        status: Optional[str] = Query(default=None),
        session_key: Optional[str] = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return engine.list_runs(status=status, session_key=session_key, limit=limit, offset=offset)

    @app.get("/v1/runs/{run_id}")
    async def get_run(
        run_id: str,
        after_seq: int = Query(default=0, ge=0),
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return engine.get_run_with_events(run_id, after_seq=after_seq)

    @app.post("/v1/runs/{run_id}/cancel")
    async def cancel_run(
        run_id: str,
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return await engine.cancel_run(run_id)

    @app.get("/v1/sessions")
    async def list_sessions(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return store.list_sessions(limit=limit, offset=offset)

    @app.get("/v1/sessions/{session_key}")
    async def get_session(
        session_key: str,
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        sess = store.get_session(session_key)
        if not sess:
            from .errors import raise_error
            raise_error(404, ErrorCode.NOT_FOUND, f"会话 [{session_key}] 不存在")
        sess["runs"] = [engine._sanitize_run_view(r) for r in (sess.get("runs") or [])]
        return sess

    @app.get("/v1/tools")
    async def list_tools(_trace: str = Depends(_require_auth)) -> Dict[str, Any]:
        return list_active_profile_tools(cfg)

    @app.get("/v1/skills")
    async def list_skills(_trace: str = Depends(_require_auth)) -> Dict[str, Any]:
        return list_active_profile_skills(cfg)

    @app.get("/v1/skills/{skill_name}")
    async def get_skill(
        skill_name: str,
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return get_active_profile_skill(cfg, skill_name)

    @app.get("/v1/knowledge/index")
    async def knowledge_index(
        category: Optional[str] = Query(default=None),
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return await knowledge.list_index(category=category)

    @app.post("/v1/knowledge/search")
    async def knowledge_search(
        body: KnowledgeSearchRequest,
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return await knowledge.search(body.query, top_k=body.top_k)

    @app.get("/v1/knowledge/doc")
    async def knowledge_doc(
        ref: str = Query(..., min_length=1, max_length=512),
        _trace: str = Depends(_require_auth),
    ) -> Dict[str, Any]:
        return await knowledge.read_doc(ref)

    return app


app = None if __import__("os").getenv("SINGLE_AGENT_LAZY_APP") == "1" else create_app()

