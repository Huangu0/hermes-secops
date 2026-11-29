#!/usr/bin/env python3
"""
Built-in OpenViking Progressive Knowledge Base MCP Server (Stdio JSON-RPC 2.0).

Spawned per ACP session by `hermes --yolo acp` (`Option C`), allowing the agent to
dynamically refine search queries and progressively load knowledge during reasoning:
  1. `kb_find`     (L0 abstract + relevance score + viking:// URI)
  2. `kb_overview` (L1 structure & key sections, ~2k tokens)
  3. `kb_read`     (L2 full document / segment content)

Strictly scoped to the active Profile's `BOUND_KB_IDS` so different agents never
cross-contaminate context windows. Pure Python stdlib (zero external deps).
"""

import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_URI_KB_RE = re.compile(r"^viking://resources/([a-z0-9][a-z0-9_-]*)(?:/(.*))?$")


def _bound_kb_ids() -> Set[str]:
    raw = os.getenv("BOUND_KB_IDS", "")
    return {x.strip() for x in raw.split(",") if x.strip()}


def _profile_name() -> str:
    return os.getenv("PROFILE_NAME", "default").strip() or "default"


def _openviking_url() -> str:
    return os.getenv("OPENVIKING_URL", "").strip().rstrip("/")


def _strict_remote() -> bool:
    return os.getenv("OPENVIKING_STRICT_REMOTE", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _bridge_data_dir() -> Path:
    return Path(os.getenv("BRIDGE_DATA_DIR", ".runtime_data/bridge")).resolve()


def _auth_mode() -> str:
    raw = os.getenv("OPENVIKING_AUTH_MODE", "trusted").strip().lower()
    return raw if raw in ("trusted", "api_key") else "trusted"


def _openviking_api_key() -> str:
    direct = os.getenv("OPENVIKING_API_KEY", "").strip()
    if direct:
        return direct
    key_file = os.getenv("OPENVIKING_KEY_FILE", "").strip()
    if key_file:
        try:
            p = Path(key_file)
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()
        except Exception:
            return ""
    return ""


def _ov_headers() -> Dict[str, str]:
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    api_key = _openviking_api_key()
    if _auth_mode() == "api_key":
        if api_key:
            headers["X-API-Key"] = api_key
        return headers
    headers["X-OpenViking-Account"] = os.getenv("OPENVIKING_ACCOUNT", "default") or "default"
    headers["X-OpenViking-User"] = _profile_name()
    headers["X-OpenViking-Role"] = "user"
    if api_key:
        headers["X-API-Key"] = api_key
    return headers


def _http_json(
    method: str, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 5.0
) -> Tuple[int, Any]:
    base = _openviking_url()
    if not base:
        return 0, None
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, headers=_ov_headers(), method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw)
    except Exception:
        return 0, None


def _load_local_kbs() -> List[Dict[str, Any]]:
    db_path = _bridge_data_dir() / "bridge.db"
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        row = conn.execute("SELECT value FROM kv_state WHERE key = 'knowledge_bases'").fetchone()
        return json.loads(row[0]) if row else []
    except Exception:
        return []
    finally:
        conn.close()


def _read_local_doc(kb_id: str, filename: str) -> Optional[str]:
    res_dir = _bridge_data_dir() / "openviking" / "resources" / kb_id
    if res_dir.exists():
        exact = res_dir / filename
        if exact.is_file():
            return exact.read_text(encoding="utf-8", errors="replace")
        for p in sorted(res_dir.iterdir()):
            if p.is_file() and (p.name == filename or p.name.endswith(f"_{filename}")):
                return p.read_text(encoding="utf-8", errors="replace")
    # Seed docs without disk file still exist in kv_state metadata
    for kb in _load_local_kbs():
        if kb.get("id") == kb_id:
            doc = next((d for d in kb.get("documents", []) if d.get("filename") == filename), None)
            if doc:
                return (
                    f"# {filename}\n\n"
                    f"- 所属知识库：{kb.get('name')} (`{kb_id}`)\n"
                    f"- OpenViking URI：`viking://resources/{kb_id}/{filename}`\n"
                    f"- 分块数：{doc.get('chunks', 1)} | 状态：{doc.get('status', 'indexed')}\n"
                    f"- 核心指引：请结合资产安全域、只读证据与 {kb.get('description', '')} 输出结论。\n"
                )
    return None


def _validate_uri_scope(uri: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    m = _URI_KB_RE.match((uri or "").strip())
    if not m:
        return None, None, f"非法 OpenViking URI 格式：{uri!r}（仅允许 viking://resources/<kb_id>/...）"
    kb_id = m.group(1)
    rel = (m.group(2) or "").strip("/")
    allowed = _bound_kb_ids()
    if kb_id not in allowed:
        return (
            None,
            None,
            f"越权拦截：Profile [{_profile_name()}] 未绑定知识库 [{kb_id}]，仅可访问 {sorted(allowed)}",
        )
    return kb_id, rel, None


def _tool_kb_find(args: Dict[str, Any]) -> str:
    query = str(args.get("query") or "").strip()
    if not query:
        return json.dumps({"error": "query 不能为空"}, ensure_ascii=False)
    allowed = _bound_kb_ids()
    if not allowed:
        return json.dumps(
            {"profile": _profile_name(), "hits": [], "note": "当前智能体未绑定任何知识库"},
            ensure_ascii=False,
        )
    req_kb = str(args.get("kb_id") or "").strip()
    if req_kb:
        if req_kb not in allowed:
            return json.dumps(
                {"error": f"越权拦截：Profile [{_profile_name()}] 未绑定知识库 [{req_kb}]", "allowed_kbs": sorted(allowed)},
                ensure_ascii=False,
            )
        target_kbs = [req_kb]
    else:
        target_kbs = sorted(allowed)
    limit = max(1, min(12, int(args.get("limit") or 5)))

    hits: List[Dict[str, Any]] = []
    source = "openviking_embedded"
    if _openviking_url():
        remote_failed = False
        for kid in target_kbs:
            code, data = _http_json(
                "POST",
                "/api/v1/search/find",
                {"query": query, "target_uri": f"viking://resources/{kid}/", "limit": limit},
            )
            if code == 200 and isinstance(data, dict):
                raw_items = (
                    data.get("result", {}).get("resources")
                    or data.get("resources")
                    or data.get("items")
                    or []
                )
                for item in raw_items:
                    uri = str(item.get("uri") or f"viking://resources/{kid}/")
                    hits.append(
                        {
                            "kb_id": kid,
                            "uri": uri,
                            "score": round(float(item.get("score") or 0.85), 2),
                            "l0_abstract": str(item.get("abstract") or item.get("snippet") or "")[:240],
                        }
                    )
            else:
                remote_failed = True
        if hits:
            source = "openviking_remote"
        elif _strict_remote():
            if remote_failed:
                return json.dumps(
                    {
                        "error": "OpenViking 远端检索不可达或返回异常（严格远端模式已禁用本地缓存回退）",
                        "source": "openviking_remote",
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "profile": _profile_name(),
                    "scoped_kbs": target_kbs,
                    "query": query,
                    "layer": "L0_abstract",
                    "source": "openviking_remote",
                    "hits": [],
                },
                ensure_ascii=False,
                indent=2,
            )

    if not hits:
        tokens = [t for t in re.split(r"[\s,，。;；/]+", query.lower()) if t]
        for kb in _load_local_kbs():
            if kb.get("id") not in target_kbs:
                continue
            kid = kb["id"]
            for doc in kb.get("documents", []):
                fname = doc.get("filename", "")
                content = _read_local_doc(kid, fname) or ""
                hay = f"{fname} {kb.get('name', '')} {content[:4000]}".lower()
                matched = sum(1 for tok in tokens if tok in hay)
                score = 0.72 + min(0.26, matched * 0.08) if tokens else 0.75
                first_lines = [ln.strip().lstrip("#").strip() for ln in content.splitlines() if ln.strip()]
                abstract = f"{fname}: {' '.join(first_lines[:3])}"[:220]
                hits.append(
                    {
                        "kb_id": kid,
                        "uri": doc.get("viking_uri") or f"viking://resources/{kid}/{fname}",
                        "score": round(score, 2),
                        "l0_abstract": abstract,
                    }
                )

    hits.sort(key=lambda x: x["score"], reverse=True)
    return json.dumps(
        {
            "profile": _profile_name(),
            "scoped_kbs": target_kbs,
            "query": query,
            "layer": "L0_abstract",
            "source": source,
            "hits": hits[:limit],
        },
        ensure_ascii=False,
        indent=2,
    )


def _tool_kb_overview(args: Dict[str, Any]) -> str:
    uri = str(args.get("uri") or "").strip()
    kb_id, rel, err = _validate_uri_scope(uri)
    if err or not kb_id:
        return json.dumps({"error": err}, ensure_ascii=False)

    if _openviking_url():
        qs = urllib.parse.urlencode({"uri": uri})
        code, data = _http_json("GET", f"/api/v1/content/overview?{qs}")
        if code == 200 and isinstance(data, dict):
            ov = data.get("result") or data.get("overview") or data.get("content")
            if isinstance(ov, str) and ov.strip():
                return json.dumps(
                    {"uri": uri, "layer": "L1_overview", "source": "openviking_remote", "overview": ov[:2400]},
                    ensure_ascii=False,
                )
        if _strict_remote():
            return json.dumps(
                {"error": f"OpenViking 远端未找到或无法读取 L1 概览：{uri}", "source": "openviking_remote"},
                ensure_ascii=False,
            )

    filename = rel.split("/")[-1] if rel else ""
    text = _read_local_doc(kb_id, filename) if filename else None
    if text is None:
        return json.dumps({"error": f"未找到文档：{uri}"}, ensure_ascii=False)
    headings = [ln.strip() for ln in text.splitlines() if ln.lstrip().startswith("#")]
    preview = "\n".join(text.splitlines()[:30])
    overview = f"# L1 结构概览 · {filename}\n"
    if headings:
        overview += "\n## 章节目录\n" + "\n".join(f"- {h.lstrip('#').strip()}" for h in headings[:20])
    overview += f"\n\n## 首段摘要\n{preview[:1600]}"
    return json.dumps(
        {"uri": uri, "layer": "L1_overview", "source": "openviking_embedded", "overview": overview[:2400]},
        ensure_ascii=False,
    )


def _tool_kb_read(args: Dict[str, Any]) -> str:
    uri = str(args.get("uri") or "").strip()
    max_chars = max(500, min(20000, int(args.get("max_chars") or 8000)))
    kb_id, rel, err = _validate_uri_scope(uri)
    if err or not kb_id:
        return json.dumps({"error": err}, ensure_ascii=False)

    if _openviking_url():
        qs = urllib.parse.urlencode({"uri": uri})
        code, data = _http_json("GET", f"/api/v1/content/read?{qs}")
        if code == 200 and isinstance(data, dict):
            txt = data.get("result") or data.get("content")
            if isinstance(txt, str) and txt.strip():
                return json.dumps(
                    {
                        "uri": uri,
                        "layer": "L2_detail",
                        "source": "openviking_remote",
                        "content": txt[:max_chars],
                    },
                    ensure_ascii=False,
                )
        if _strict_remote():
            return json.dumps(
                {"error": f"OpenViking 远端未找到或无法读取文档正文：{uri}", "source": "openviking_remote"},
                ensure_ascii=False,
            )

    filename = rel.split("/")[-1] if rel else ""
    text = _read_local_doc(kb_id, filename) if filename else None
    if text is None:
        return json.dumps({"error": f"未找到文档：{uri}"}, ensure_ascii=False)
    return json.dumps(
        {
            "uri": uri,
            "layer": "L2_detail",
            "source": "openviking_embedded",
            "truncated": len(text) > max_chars,
            "content": text[:max_chars],
        },
        ensure_ascii=False,
    )


TOOLS_SCHEMA = [
    {
        "name": "kb_find",
        "description": (
            "在当前智能体绑定的 OpenViking 知识库中执行 L0 语义检索，支持在推理过程中随时改写关键词二次追查。"
            "返回高相关文档的 L0 摘要、匹配分和 viking:// URI。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词或安全事件描述"},
                "kb_id": {"type": "string", "description": "可选，指定单个已绑定的知识库 ID"},
                "limit": {"type": "integer", "description": "返回条数上限（默认 5）"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "kb_overview",
        "description": "读取指定 viking://resources/<kb_id>/<doc> 文档的 L1 结构概览与核心要点，用于判断是否需要读取全文。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "kb_find 返回的 viking://resources/... 文档 URI"},
            },
            "required": ["uri"],
        },
    },
    {
        "name": "kb_read",
        "description": "按需读取指定 viking://resources/<kb_id>/<doc> 文档的 L2 完整正文内容（用于精确核查 SOP 或合规条款）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "description": "kb_find 返回的 viking://resources/... 文档 URI"},
                "max_chars": {"type": "integer", "description": "最大返回字符数（默认 8000）"},
            },
            "required": ["uri"],
        },
    },
]


def _write_rpc(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_request(msg: Dict[str, Any]) -> None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if req_id is None:
        return

    if method == "initialize":
        proto = params.get("protocolVersion") or "2025-03-26"
        _write_rpc(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "openviking-kb", "version": "1.2.0"},
                },
            }
        )
        return

    if method == "ping":
        _write_rpc({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        _write_rpc({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}})
        return

    if method == "tools/call":
        tname = params.get("name")
        targs = params.get("arguments") or {}
        if tname == "kb_find":
            out = _tool_kb_find(targs)
        elif tname == "kb_overview":
            out = _tool_kb_overview(targs)
        elif tname == "kb_read":
            out = _tool_kb_read(targs)
        else:
            _write_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tname}"},
                }
            )
            return
        _write_rpc(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": out}], "isError": False},
            }
        )
        return

    _write_rpc(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    )


def main() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        handle_request(msg)


if __name__ == "__main__":
    main()
