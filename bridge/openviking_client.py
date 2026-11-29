"""
OpenViking HTTP Client & Progressive L0/L1/L2 Knowledge Adapter (v1.2 — Option C).

Supports two operating modes seamlessly:
1. Remote Container Mode (`OPENVIKING_URL=http://openviking:1933`):
   - Talks to OpenViking REST API (`/health`, `/api/v1/resources`, `/api/v1/fs/*`,
     `/api/v1/content/*`, `/api/v1/search/find`, `/api/v1/skills`, `/api/v1/sessions`).
   - Enforces per-Profile isolation (`bound_kb_ids` URI scoping and `X-OpenViking-User=<profile>`).
   - Mirrors metadata/documents locally in `BridgeStorage` as an operational cache/fallback.
2. Embedded Local Mode (`OPENVIKING_URL` empty — zero-container AI Studio / local dev):
   - Uses `BridgeStorage` (`bridge.db` + `$BRIDGE_DATA_DIR/openviking/`) directly with real
     L0 abstract, L1 overview, and L2 document read operations so Option C progressive retrieval
     behaves identically in both local and containerized deployments.
"""

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from backend.errors import ErrorCode, PlatformApiError, raise_api_error
from bridge.config import bridge_settings
from bridge.storage import storage, validate_slug

logger = logging.getLogger("bridge.openviking_client")

_URI_KB_RE = re.compile(r"^viking://resources/([a-z0-9][a-z0-9_-]*)(?:/(.*))?$")


def extract_kb_id_from_uri(uri: str) -> Optional[str]:
    m = _URI_KB_RE.match((uri or "").strip())
    return m.group(1) if m else None


def _build_l0_abstract(filename: str, text: str) -> str:
    lines = [ln.strip().lstrip("#").strip() for ln in text.splitlines() if ln.strip()]
    snippet = " ".join(lines[:3]) if lines else filename
    return f"{filename}: {snippet}"[:220]


def _build_l1_overview(filename: str, text: str) -> str:
    headings = [ln.strip() for ln in text.splitlines() if ln.lstrip().startswith("#")]
    preview = "\n".join(text.splitlines()[:30])
    parts = [f"# L1 概览 · {filename}"]
    if headings:
        parts.append("## 目录结构\n" + "\n".join(f"- {h.lstrip('#').strip()}" for h in headings[:20]))
    if preview.strip():
        parts.append("## 核心摘要片段\n" + preview[:1600])
    return "\n\n".join(parts)[:2400]


class OpenVikingClient:
    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None
        self._bootstrapped_remote = False

    @property
    def is_remote(self) -> bool:
        return bool(bridge_settings.openviking_url)

    def _headers(self, profile: Optional[str] = None, *, admin: bool = False) -> Dict[str, str]:
        if bridge_settings.openviking_auth_mode == "api_key":
            headers: Dict[str, str] = {}
            if bridge_settings.openviking_api_key:
                headers["X-API-Key"] = bridge_settings.openviking_api_key
            return headers

        # Default `trusted` mode (internal secops-net only):
        # - Profile-scoped requests assert X-OpenViking-Account + X-OpenViking-User=<profile> + Role=user
        #   and NEVER attach X-API-Key so OpenViking strictly isolates each Profile's memories/sessions.
        # - Platform-admin operations (shared KB/skill writes) assert Role=admin and attach optional root/admin key.
        headers = {
            "X-OpenViking-Account": bridge_settings.openviking_account,
        }
        if profile:
            headers["X-OpenViking-User"] = profile
            headers["X-OpenViking-Role"] = "user"
        elif admin:
            headers["X-OpenViking-User"] = "admin"
            headers["X-OpenViking-Role"] = "admin"
            if bridge_settings.openviking_api_key:
                headers["X-API-Key"] = bridge_settings.openviking_api_key
        return headers

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=bridge_settings.openviking_url,
                timeout=20.0,
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    # ==================== Health & Bootstrap ====================

    async def health(self) -> Dict[str, Any]:
        if not self.is_remote:
            return {
                "mode": "embedded",
                "status": "embedded",
                "url": "embedded",
            }
        client = self._http()
        last_err = "health check failed"
        for path in ("/health", "/ready"):
            try:
                res = await client.get(path, headers=self._headers(), timeout=3.0)
                if res.status_code < 400:
                    return {
                        "mode": "remote",
                        "status": "connected",
                        "url": bridge_settings.openviking_url,
                    }
                last_err = f"HTTP {res.status_code} on {path}"
            except Exception as exc:
                last_err = str(exc)
        return {
            "mode": "remote",
            "status": "unreachable",
            "url": bridge_settings.openviking_url,
            "error": last_err,
        }

    async def ensure_remote_bootstrap(self) -> None:
        """Idempotently push seed KBs & shared skills into a fresh OpenViking container."""
        if not self.is_remote or self._bootstrapped_remote:
            return
        h = await self.health()
        if h.get("status") != "connected":
            return
        try:
            client = self._http()
            for kb in storage.list_kbs():
                await client.post(
                    "/api/v1/fs/mkdir",
                    headers=self._headers(admin=True),
                    json={"uri": kb["viking_uri"]},
                )
            for sk in storage.list_shared_skills():
                await self.sync_shared_skill(
                    slug=sk["name"],
                    title=sk.get("title", sk["name"]),
                    description=sk.get("description", ""),
                    content=sk.get("content", ""),
                )
            self._bootstrapped_remote = True
            logger.info("Bootstrapped seed KBs and shared skills into OpenViking (%s)", bridge_settings.openviking_url)
        except Exception as exc:
            logger.warning("OpenViking bootstrap skipped/deferred: %s", exc)

    # ==================== Knowledge Bases (L0 / L1 / L2) ====================

    def _allowed_kb_ids_for_profile(self, profile_name: Optional[str]) -> Optional[set[str]]:
        if not profile_name:
            return None
        try:
            cfg = storage.get_profile_config(profile_name)
            return set(cfg.get("bound_kb_ids") or [])
        except Exception:
            return set()

    def _local_doc_path(self, kb_id: str, doc: Dict[str, Any]) -> Optional[Path]:
        kb_dir = storage.openviking_dir / "resources" / kb_id
        candidate = kb_dir / f"{doc['id']}_{doc['filename']}"
        if candidate.exists():
            return candidate
        matches = list(kb_dir.glob(f"*_{doc['filename']}")) if kb_dir.exists() else []
        return matches[0] if matches else None

    def _read_local_doc_text(self, kb_id: str, doc: Dict[str, Any]) -> str:
        path = self._local_doc_path(kb_id, doc)
        if path and path.exists():
            raw = path.read_bytes()
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return f"[二进制文档 {doc['filename']}，大小 {len(raw)} 字节]"
        return f"# {doc['filename']}\n\n所属知识库：{kb_id}（URI: viking://resources/{kb_id}/{doc['filename']}）"

    async def create_kb(self, name: str, description: str, operator: str) -> Dict[str, Any]:
        kb = storage.create_kb(name, description, operator)
        if self.is_remote:
            try:
                await self._http().post(
                    "/api/v1/fs/mkdir",
                    headers=self._headers(admin=True),
                    json={"uri": kb["viking_uri"]},
                )
            except Exception as exc:
                logger.warning("OpenViking mkdir %s failed (kept local metadata): %s", kb["viking_uri"], exc)
        return kb

    async def upload_document(self, kb_id: str, filename: str, raw_bytes: bytes) -> Dict[str, Any]:
        kbs = storage.list_kbs()
        kb = next((k for k in kbs if k["id"] == kb_id), None)
        if not kb:
            raise_api_error(404, ErrorCode.NOT_FOUND, "知识库不存在")

        safe_name = Path(filename or "untitled.md").name.replace("..", "_")
        remote_uri: Optional[str] = None

        if self.is_remote:
            client = self._http()
            # Official OpenViking 2-step resource ingest API:
            # 1) POST /api/v1/resources/temp_upload -> returns temp_file_id
            # 2) POST /api/v1/resources with temp_file_id + target (no path field)
            files = {"file": (safe_name, raw_bytes, "application/octet-stream")}
            try:
                up_res = await client.post(
                    "/api/v1/resources/temp_upload",
                    headers=self._headers(admin=True),
                    files=files,
                )
            except Exception as exc:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 临时上传失败：{exc}",
                    {"kb_id": kb_id, "filename": safe_name},
                )

            if up_res.status_code >= 400:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 临时上传失败（HTTP {up_res.status_code}）：{up_res.text[:200]}",
                    {"kb_id": kb_id, "filename": safe_name, "upstream_status": up_res.status_code},
                )

            try:
                up_data = up_res.json()
            except ValueError:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    "OpenViking 临时上传返回非 JSON 响应，导入已中止",
                    {"kb_id": kb_id, "filename": safe_name},
                )

            up_result = up_data.get("result") if isinstance(up_data.get("result"), dict) else {}
            temp_file_id = str(
                up_result.get("temp_file_id") or up_data.get("temp_file_id") or ""
            ).strip()
            if not temp_file_id:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    "OpenViking 临时上传未返回 temp_file_id，无法继续导入",
                    {"kb_id": kb_id, "filename": safe_name},
                )

            target_uri = f"viking://resources/{kb_id}/{safe_name}"
            try:
                res = await client.post(
                    "/api/v1/resources",
                    headers=self._headers(admin=True),
                    json={
                        "temp_file_id": temp_file_id,
                        "to": target_uri,
                        "reason": f"Upload {safe_name} to {kb_id}",
                        "wait": True,
                    },
                )
            except Exception as exc:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 文档导入请求异常：{exc}",
                    {"kb_id": kb_id, "filename": safe_name},
                )

            if res.status_code >= 400:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 文档导入失败（HTTP {res.status_code}）：{res.text[:200]}",
                    {"kb_id": kb_id, "filename": safe_name, "upstream_status": res.status_code},
                )

            try:
                res_data = res.json()
            except ValueError:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    "OpenViking 文档导入返回非 JSON 响应，导入已中止",
                    {"kb_id": kb_id, "filename": safe_name},
                )

            if not isinstance(res_data, dict):
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    "OpenViking 文档导入返回格式异常，导入已中止",
                    {"kb_id": kb_id, "filename": safe_name},
                )

            res_obj = res_data.get("result") if isinstance(res_data.get("result"), dict) else {}
            raw_status = str(
                res_obj.get("status") or res_data.get("status") or ""
            ).strip().lower()
            raw_errors = res_obj.get("errors") or res_data.get("errors")
            if raw_status in ("error", "failed", "failure") or (
                isinstance(raw_errors, list) and len(raw_errors) > 0
            ):
                err_msg = (
                    str(raw_errors[0])
                    if isinstance(raw_errors, list) and raw_errors
                    else str(res_data.get("error") or res_obj.get("error") or raw_status)
                )
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 文档导入失败：{err_msg[:200]}",
                    {"kb_id": kb_id, "filename": safe_name},
                )

            remote_uri = str(
                res_obj.get("root_uri")
                or res_obj.get("uri")
                or res_data.get("root_uri")
                or res_data.get("uri")
                or target_uri
            ).strip()
            doc_status = (
                "indexing"
                if raw_status in ("pending", "processing", "indexing", "queued")
                else "indexed"
            )
        else:
            doc_status = "indexed"

        return storage.add_kb_document(
            kb_id,
            safe_name,
            raw_bytes,
            viking_uri=remote_uri,
            status=doc_status,
        )

    async def delete_document(self, kb_id: str, doc_id: str) -> None:
        kbs = storage.list_kbs()
        kb = next((k for k in kbs if k["id"] == kb_id), None)
        if not kb:
            raise_api_error(404, ErrorCode.NOT_FOUND, "知识库不存在")
        doc = next((d for d in kb.get("documents", []) if d["id"] == doc_id), None)
        if self.is_remote and doc:
            target_uri = doc.get("viking_uri") or f"viking://resources/{kb_id}/{doc['filename']}"
            try:
                res = await self._http().delete(
                    "/api/v1/fs",
                    headers=self._headers(admin=True),
                    params={"uri": target_uri, "recursive": "true"},
                )
            except Exception as exc:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 删除远端文档失败：{exc}",
                    {"kb_id": kb_id, "doc_id": doc_id, "uri": target_uri},
                )
            if res.status_code >= 400 and res.status_code != 404:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 删除远端文档失败（HTTP {res.status_code}）：{res.text[:200]}",
                    {"kb_id": kb_id, "doc_id": doc_id, "uri": target_uri},
                )
        storage.delete_kb_document(kb_id, doc_id)

    async def reindex_kb(self, kb_id: str) -> None:
        if not self.is_remote:
            return
        try:
            await self._http().post(
                "/api/v1/relations/wait",
                headers=self._headers(admin=True),
                json={"target": f"viking://resources/{kb_id}/"},
            )
        except Exception as exc:
            logger.debug("OpenViking reindex wait skipped for %s: %s", kb_id, exc)

    async def find_l0(
        self,
        query: str,
        profile_name: Optional[str] = None,
        kb_id: Optional[str] = None,
        limit: int = 6,
    ) -> List[Dict[str, Any]]:
        allowed = self._allowed_kb_ids_for_profile(profile_name)
        if kb_id:
            if allowed is not None and kb_id not in allowed:
                return []
            target_kbs = [kb_id]
        else:
            target_kbs = sorted(allowed) if allowed is not None else [k["id"] for k in storage.list_kbs()]

        if self.is_remote and target_kbs:
            remote_hits: List[Dict[str, Any]] = []
            remote_errors: List[str] = []
            client = self._http()
            for kid in target_kbs:
                target_uri = f"viking://resources/{kid}/"
                try:
                    res = await client.post(
                        "/api/v1/search/find",
                        headers=self._headers(profile_name),
                        json={"query": query, "target_uri": target_uri, "limit": limit},
                    )
                    if res.status_code == 200:
                        data = res.json()
                        raw_items = (
                            data.get("result", {}).get("resources")
                            or data.get("resources")
                            or data.get("items")
                            or []
                        )
                        for item in raw_items:
                            uri = str(item.get("uri") or target_uri)
                            fname = uri.rstrip("/").split("/")[-1]
                            score = float(item.get("score") or 0.85)
                            abstract = str(item.get("abstract") or item.get("overview") or item.get("snippet") or "")
                            remote_hits.append(
                                {
                                    "kb_id": kid,
                                    "kb_name": kid,
                                    "viking_uri": uri,
                                    "filename": fname,
                                    "score": round(score, 2),
                                    "abstract": abstract[:220],
                                    "snippet": abstract or f"【OpenViking L0 · {fname}】命中语义检索（score={score:.2f}）",
                                }
                            )
                    else:
                        remote_errors.append(f"HTTP {res.status_code} on {target_uri}")
                except Exception as exc:
                    remote_errors.append(str(exc))
                    logger.warning("OpenViking find_l0 remote error on %s: %s", target_uri, exc)
            if remote_hits:
                remote_hits.sort(key=lambda x: x["score"], reverse=True)
                return remote_hits[:limit]
            if bridge_settings.openviking_strict_remote:
                if remote_errors:
                    raise_api_error(
                        502,
                        ErrorCode.EXECUTION_FAILED,
                        f"OpenViking 远端检索失败：{remote_errors[0]}",
                    )
                return []

        # Embedded / fallback L0 search strictly scoped to target_kbs
        q = query.strip().lower()
        tokens = [t for t in re.split(r"[\s,，。;；/]+", q) if t]
        hits: List[Dict[str, Any]] = []
        for kb in storage.list_kbs():
            if kb["id"] not in target_kbs:
                continue
            for doc in kb.get("documents", []):
                text = self._read_local_doc_text(kb["id"], doc)
                hay = f"{doc['filename']} {kb['name']} {text[:4000]}".lower()
                matched_tokens = sum(1 for tok in tokens if tok in hay)
                score = 0.72 + min(0.25, matched_tokens * 0.08) if tokens else 0.75
                abstract = _build_l0_abstract(doc["filename"], text)
                uri = doc.get("viking_uri") or f"viking://resources/{kb['id']}/{doc['filename']}"
                hits.append(
                    {
                        "kb_id": kb["id"],
                        "kb_name": kb["name"],
                        "viking_uri": uri,
                        "filename": doc["filename"],
                        "score": round(score, 2),
                        "abstract": abstract,
                        "snippet": f"【OpenViking L0 · {doc['filename']}】{abstract}",
                    }
                )
        hits.sort(key=lambda x: x["score"], reverse=True)
        return hits[:limit]

    def _validate_kb_uri_scope(
        self, uri: str, profile_name: Optional[str] = None
    ) -> tuple[str, str]:
        cleaned = (uri or "").strip()
        kb_id = extract_kb_id_from_uri(cleaned)
        if not kb_id:
            raise_api_error(
                400,
                ErrorCode.BAD_REQUEST,
                f"无效的 OpenViking 资源 URI（期望 viking://resources/<kb_id>/<doc>）: {uri}",
            )
        allowed = self._allowed_kb_ids_for_profile(profile_name)
        if allowed is not None and kb_id not in allowed:
            raise_api_error(
                403,
                ErrorCode.FORBIDDEN,
                f"越权拦截：Profile [{profile_name}] 未绑定知识库 [{kb_id}]",
            )
        fname = cleaned.rstrip("/").split("/")[-1]
        return kb_id, fname

    def _find_local_doc(self, kb_id: str, fname: str, full_uri: str = "") -> Dict[str, Any]:
        kb = next((k for k in storage.list_kbs() if k["id"] == kb_id), None)
        if not kb:
            raise_api_error(404, ErrorCode.NOT_FOUND, f"知识库 [{kb_id}] 不存在")
        docs = kb.get("documents") or []
        doc = next(
            (
                d
                for d in docs
                if (full_uri and d.get("viking_uri") == full_uri) or d["filename"] == fname
            ),
            None,
        )
        if not doc and fname == kb_id and docs:
            doc = docs[0]
        if not doc:
            raise_api_error(404, ErrorCode.NOT_FOUND, f"文档 [{fname}] 不存在于知识库 [{kb_id}]")
        return doc

    async def overview_l1(
        self, uri: str, profile_name: Optional[str] = None
    ) -> Dict[str, Any]:
        kb_id, fname = self._validate_kb_uri_scope(uri, profile_name)
        if self.is_remote:
            remote_err = ""
            try:
                res = await self._http().get(
                    "/api/v1/content/overview",
                    headers=self._headers(profile_name),
                    params={"uri": uri},
                )
                if res.status_code == 200:
                    data = res.json()
                    ov_text = (
                        data.get("result")
                        if isinstance(data.get("result"), str)
                        else (data.get("overview") or data.get("content") or "")
                    )
                    if ov_text:
                        return {
                            "uri": uri,
                            "kb_id": kb_id,
                            "filename": fname,
                            "layer": "L1_overview",
                            "overview": str(ov_text),
                            "source": "openviking_remote",
                        }
                    remote_err = "远端未返回 L1 概览内容"
                elif res.status_code == 404:
                    if bridge_settings.openviking_strict_remote:
                        raise_api_error(404, ErrorCode.NOT_FOUND, f"OpenViking 中未找到文档：{uri}")
                    remote_err = "HTTP 404"
                else:
                    remote_err = f"HTTP {res.status_code}"
            except PlatformApiError:
                raise
            except Exception as exc:
                remote_err = str(exc)
                logger.warning("OpenViking overview_l1 remote fallback for %s: %s", uri, exc)
            if bridge_settings.openviking_strict_remote:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 读取 L1 概览失败：{remote_err}",
                )

        doc = self._find_local_doc(kb_id, fname, full_uri=uri)
        text = self._read_local_doc_text(kb_id, doc)
        return {
            "uri": doc.get("viking_uri") or f"viking://resources/{kb_id}/{doc['filename']}",
            "kb_id": kb_id,
            "filename": doc["filename"],
            "layer": "L1_overview",
            "overview": _build_l1_overview(doc["filename"], text),
            "source": "openviking_embedded",
        }

    async def read_l2(
        self, uri: str, profile_name: Optional[str] = None, max_chars: int = 8000
    ) -> Dict[str, Any]:
        kb_id, fname = self._validate_kb_uri_scope(uri, profile_name)
        if self.is_remote:
            remote_err = ""
            try:
                res = await self._http().get(
                    "/api/v1/content/read",
                    headers=self._headers(profile_name),
                    params={"uri": uri},
                )
                if res.status_code == 200:
                    data = res.json()
                    raw = (
                        data.get("result")
                        if isinstance(data.get("result"), str)
                        else (data.get("content") or "")
                    )
                    if raw:
                        full = str(raw)
                        return {
                            "uri": uri,
                            "kb_id": kb_id,
                            "filename": fname,
                            "layer": "L2_detail",
                            "content": full[:max_chars],
                            "truncated": len(full) > max_chars,
                            "source": "openviking_remote",
                        }
                    remote_err = "远端未返回 L2 正文内容"
                elif res.status_code == 404:
                    if bridge_settings.openviking_strict_remote:
                        raise_api_error(404, ErrorCode.NOT_FOUND, f"OpenViking 中未找到文档：{uri}")
                    remote_err = "HTTP 404"
                else:
                    remote_err = f"HTTP {res.status_code}"
            except PlatformApiError:
                raise
            except Exception as exc:
                remote_err = str(exc)
                logger.warning("OpenViking read_l2 remote fallback for %s: %s", uri, exc)
            if bridge_settings.openviking_strict_remote:
                raise_api_error(
                    502,
                    ErrorCode.EXECUTION_FAILED,
                    f"OpenViking 读取 L2 正文失败：{remote_err}",
                )

        doc = self._find_local_doc(kb_id, fname, full_uri=uri)
        full = self._read_local_doc_text(kb_id, doc)
        return {
            "uri": doc.get("viking_uri") or f"viking://resources/{kb_id}/{doc['filename']}",
            "kb_id": kb_id,
            "filename": doc["filename"],
            "layer": "L2_detail",
            "content": full[:max_chars],
            "truncated": len(full) > max_chars,
            "source": "openviking_embedded",
        }

    # ==================== Shared Skills ====================

    async def sync_shared_skill(
        self, slug: str, title: str, description: str, content: str
    ) -> None:
        if not self.is_remote:
            return
        try:
            await self._http().post(
                "/api/v1/skills",
                headers=self._headers(admin=True),
                json={
                    "data": {
                        "name": slug,
                        "title": title,
                        "description": description,
                        "content": content,
                    },
                    "wait": False,
                },
            )
        except Exception as exc:
            logger.debug("OpenViking add_skill skipped for %s: %s", slug, exc)

    async def delete_shared_skill(self, slug: str) -> None:
        if not self.is_remote:
            return
        try:
            await self._http().delete(
                "/api/v1/fs",
                headers=self._headers(admin=True),
                params={"uri": f"viking://agent/skills/{slug}/", "recursive": "true"},
            )
        except Exception as exc:
            logger.debug("OpenViking delete skill skipped for %s: %s", slug, exc)

    # ==================== Per-Agent Long-Term Memories ====================

    async def list_memories(self, profile_name: str) -> List[Dict[str, Any]]:
        slug = validate_slug(profile_name, "Profile")
        local_items = storage.list_profile_memories(slug)
        if not self.is_remote:
            return local_items
        try:
            res = await self._http().get(
                "/api/v1/fs/ls",
                headers=self._headers(slug),
                params={"uri": f"viking://user/{slug}/memories/"},
            )
            if res.status_code == 200:
                entries = res.json().get("result") or res.json().get("items") or []
                remote_items: List[Dict[str, Any]] = []
                for idx, entry in enumerate(entries):
                    if isinstance(entry, dict):
                        uri = str(entry.get("uri") or "")
                        mem_id = str(entry.get("name") or uri.rstrip("/").split("/")[-1] or f"ov-mem-{idx}")
                        remote_items.append(
                            {
                                "id": mem_id,
                                "viking_uri": uri or f"viking://user/{slug}/memories/{mem_id}",
                                "category": str(entry.get("category") or "openviking_memory"),
                                "summary": str(entry.get("abstract") or entry.get("summary") or mem_id),
                                "source_conversation_id": str(
                                    entry.get("source_conversation_id")
                                    or entry.get("source_session")
                                    or "openviking"
                                ),
                                "committed_at": str(
                                    entry.get("committed_at") or entry.get("updated_at") or ""
                                )[:19]
                                or "openviking",
                            }
                        )
                if remote_items:
                    return remote_items
        except Exception as exc:
            logger.debug("OpenViking list_memories fallback to local for %s: %s", slug, exc)
        return local_items

    async def delete_memory(self, profile_name: str, memory_id: str) -> None:
        slug = validate_slug(profile_name, "Profile")
        storage.delete_profile_memory(slug, memory_id)
        if self.is_remote:
            try:
                await self._http().delete(
                    "/api/v1/fs",
                    headers=self._headers(slug),
                    params={"uri": f"viking://user/{slug}/memories/{memory_id}", "recursive": "true"},
                )
            except Exception as exc:
                logger.debug("OpenViking delete_memory skipped for %s/%s: %s", slug, memory_id, exc)

    async def prefetch_memories(self, profile_name: str, query: str, limit: int = 3) -> str:
        """Lightweight pre-turn Hook: recall top profile memories without polluting user history."""
        slug = validate_slug(profile_name, "Profile")
        if self.is_remote:
            try:
                res = await self._http().post(
                    "/api/v1/search/find",
                    headers=self._headers(slug),
                    json={
                        "query": query[:500],
                        "target_uri": f"viking://user/{slug}/memories/",
                        "limit": limit,
                    },
                    timeout=3.0,
                )
                if res.status_code == 200:
                    data = res.json()
                    mems = data.get("result", {}).get("memories") or data.get("memories") or []
                    lines = [
                        f"- [{m.get('uri', 'memory')}] {m.get('abstract') or m.get('summary', '')}"
                        for m in mems[:limit]
                        if m.get("abstract") or m.get("summary")
                    ]
                    if lines:
                        return "\n".join(lines)
            except Exception:
                pass

        # Fallback: relevant items from per-profile memory store
        items = storage.list_profile_memories(slug)
        if not items:
            return ""
        q = query.lower()
        scored = sorted(
            items,
            key=lambda m: sum(1 for w in q.split() if w and w in str(m.get("summary", "")).lower()),
            reverse=True,
        )[:limit]
        return "\n".join(f"- [{m['id']} / {m['category']}] {m['summary']}" for m in scored)

    async def record_turn_memory(
        self,
        profile_name: str,
        session_id: str,
        user_text: str,
        assistant_text: str,
    ) -> None:
        """Async post-turn Hook: push turn to OpenViking session for automated memory extraction."""
        if not self.is_remote or not assistant_text.strip():
            return
        slug = validate_slug(profile_name, "Profile")
        client = self._http()
        headers = self._headers(slug)
        try:
            target_sid = session_id
            res = await client.post(
                f"/api/v1/sessions/{target_sid}/messages",
                headers=headers,
                json={"role": "user", "content": user_text[:2000]},
                timeout=5.0,
            )
            if res.status_code == 404:
                # Auto-create remote OpenViking session on first turn if missing
                create_res = await client.post(
                    "/api/v1/sessions",
                    headers=headers,
                    json={"session_id": session_id},
                    timeout=5.0,
                )
                if create_res.status_code < 400:
                    try:
                        cdata = create_res.json()
                        target_sid = str(
                            (cdata.get("result") or {}).get("session_id")
                            or cdata.get("session_id")
                            or session_id
                        )
                    except Exception:
                        target_sid = session_id
                    await client.post(
                        f"/api/v1/sessions/{target_sid}/messages",
                        headers=headers,
                        json={"role": "user", "content": user_text[:2000]},
                        timeout=5.0,
                    )
            await client.post(
                f"/api/v1/sessions/{target_sid}/messages",
                headers=headers,
                json={"role": "assistant", "content": assistant_text[:4000]},
                timeout=5.0,
            )
            await client.post(
                f"/api/v1/sessions/{target_sid}/commit",
                headers=headers,
                json={},
                timeout=5.0,
            )
        except Exception as exc:
            logger.debug("OpenViking post-turn memory sync deferred for %s: %s", session_id, exc)


openviking_client = OpenVikingClient()
