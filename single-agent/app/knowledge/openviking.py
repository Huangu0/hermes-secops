"""
Optional OpenViking KnowledgeAdapter for single-agent.

Connects to an isolated-zone OpenViking server (`OPENVIKING_URL`) using the
active profile identity (`X-OpenViking-User`), exposing the exact same
`/v1/knowledge/*` contract as `llm-wiki`.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import httpx

from ..config import SingleAgentSettings
from ..errors import ErrorCode, raise_error
from ..security import redact_sensitive_text
from .base import KnowledgeAdapter

_VIKING_URI_RE = re.compile(r"^viking://[a-zA-Z0-9._/\-]+$")


class OpenVikingAdapter(KnowledgeAdapter):
    backend_name = "openviking"

    def __init__(self, settings: SingleAgentSettings) -> None:
        self.settings = settings
        self._client: Optional[httpx.AsyncClient] = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.settings.openviking_timeout_sec)
        return self._client

    def _headers(self) -> Dict[str, str]:
        headers = {
            "X-OpenViking-User": self.settings.active_profile,
            "X-OpenViking-Account": self.settings.openviking_account,
        }
        if self.settings.openviking_api_key:
            headers["X-API-Key"] = self.settings.openviking_api_key
        return headers

    def _require_url(self) -> str:
        if not self.settings.openviking_url:
            raise_error(
                503,
                ErrorCode.KNOWLEDGE_UNAVAILABLE,
                "KNOWLEDGE_BACKEND=openviking 但未配置 OPENVIKING_URL",
            )
        return self.settings.openviking_url

    async def list_index(self, *, category: Optional[str] = None) -> Dict[str, Any]:
        base = self._require_url()
        target_uri = f"viking://resources/{category.strip()}" if category else "viking://resources/"
        try:
            resp = await self._http().get(
                f"{base}/api/v1/fs/ls",
                params={"uri": target_uri, "simple": "true"},
                headers=self._headers(),
            )
            if resp.status_code >= 400:
                raise_error(502, ErrorCode.KNOWLEDGE_UNAVAILABLE, f"OpenViking 目录查询失败 (HTTP {resp.status_code})")
            payload = resp.json()
            raw_items = payload.get("result") if isinstance(payload, dict) else payload
            items: List[Dict[str, Any]] = []
            for entry in raw_items or []:
                if isinstance(entry, str):
                    items.append({"ref": entry, "title": entry.rsplit("/", 1)[-1], "category": "openviking", "summary": ""})
                elif isinstance(entry, dict):
                    uri = str(entry.get("uri") or entry.get("path") or "")
                    items.append(
                        {
                            "ref": uri,
                            "title": str(entry.get("name") or uri.rsplit("/", 1)[-1]),
                            "category": "openviking",
                            "summary": str(entry.get("abstract") or ""),
                        }
                    )
            return {
                "backend": self.backend_name,
                "profile": self.settings.active_profile,
                "total": len(items),
                "index_markdown": "",
                "items": items,
            }
        except httpx.HTTPError as exc:
            raise_error(503, ErrorCode.KNOWLEDGE_UNAVAILABLE, f"OpenViking 服务不可达：{exc}")

    async def search(self, query: str, *, top_k: int = 8) -> Dict[str, Any]:
        base = self._require_url()
        try:
            resp = await self._http().post(
                f"{base}/api/v1/search/find",
                headers=self._headers(),
                json={
                    "query": query,
                    "target_uri": "viking://resources/",
                    "limit": max(1, min(50, int(top_k))),
                },
            )
            if resp.status_code >= 400:
                raise_error(502, ErrorCode.KNOWLEDGE_UNAVAILABLE, f"OpenViking 检索失败 (HTTP {resp.status_code})")
            payload = resp.json()
            result = payload.get("result") if isinstance(payload, dict) else payload
            resources = (
                result.get("resources")
                if isinstance(result, dict)
                else (result if isinstance(result, list) else [])
            )
            hits: List[Dict[str, Any]] = []
            for item in resources or []:
                if not isinstance(item, dict):
                    continue
                uri = str(item.get("uri") or "")
                hits.append(
                    {
                        "ref": uri,
                        "title": uri.rsplit("/", 1)[-1] or uri,
                        "category": "openviking",
                        "snippet": str(item.get("abstract") or item.get("overview") or "")[:360],
                        "score": round(float(item.get("score") or 0.0), 3),
                    }
                )
            return {
                "backend": self.backend_name,
                "profile": self.settings.active_profile,
                "query": query,
                "count": len(hits),
                "hits": hits,
            }
        except httpx.HTTPError as exc:
            raise_error(503, ErrorCode.KNOWLEDGE_UNAVAILABLE, f"OpenViking 服务不可达：{exc}")

    async def read_doc(self, ref: str) -> Dict[str, Any]:
        uri = (ref or "").strip()
        if not _VIKING_URI_RE.match(uri) or ".." in uri:
            raise_error(400, ErrorCode.BAD_REQUEST, f"非法 OpenViking URI：{ref!r}")
        base = self._require_url()
        try:
            resp = await self._http().get(
                f"{base}/api/v1/content/read",
                params={"uri": uri},
                headers=self._headers(),
            )
            if resp.status_code == 404:
                raise_error(404, ErrorCode.NOT_FOUND, f"文档 [{uri}] 不存在")
            if resp.status_code >= 400:
                raise_error(502, ErrorCode.KNOWLEDGE_UNAVAILABLE, f"OpenViking 读取失败 (HTTP {resp.status_code})")
            payload = resp.json()
            content = payload.get("result") if isinstance(payload, dict) else payload
            text = content if isinstance(content, str) else str(content or "")
            return {
                "backend": self.backend_name,
                "profile": self.settings.active_profile,
                "ref": uri,
                "title": uri.rsplit("/", 1)[-1] or uri,
                "content": redact_sensitive_text(text, self.settings.max_response_bytes),
            }
        except httpx.HTTPError as exc:
            raise_error(503, ErrorCode.KNOWLEDGE_UNAVAILABLE, f"OpenViking 服务不可达：{exc}")

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
