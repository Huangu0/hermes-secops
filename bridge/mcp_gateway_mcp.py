#!/usr/bin/env python3
"""
Per-Profile Internal MCP Gateway Stdio Proxy (JSON-RPC 2.0).

Spawned by Hermes ACP / Swarm CLI for Profiles with authorized `gateway_tools`.
Enforces strict per-Profile tool-level allowlists on BOTH `tools/list` and
`tools/call`, forwards authorized calls exclusively to the server-configured
`MCP_GATEWAY_URL`, and reads the Gateway Bearer token from an external `0600`
key file (`MCP_GATEWAY_KEY_FILE`) so platform gateway secrets never enter
Profile `.env` files.

Pure Python stdlib (zero external runtime dependencies).
"""

import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


def _profile_name() -> str:
    return os.getenv("PROFILE_NAME", "default").strip() or "default"


def _gateway_url() -> str:
    return os.getenv("MCP_GATEWAY_URL", "").strip()


def _bridge_data_dir() -> Path:
    return Path(os.getenv("BRIDGE_DATA_DIR", ".runtime_data/bridge")).resolve()


def _timeout_sec() -> float:
    try:
        return max(2.0, float(os.getenv("MCP_GATEWAY_TIMEOUT_SEC", "15")))
    except Exception:
        return 15.0


def _allowed_tools() -> Set[str]:
    raw = os.getenv("ALLOWED_GATEWAY_TOOLS", "").strip()
    if not raw:
        return set()
    if raw.startswith("["):
        try:
            arr = json.loads(raw)
            if isinstance(arr, list):
                return {str(x).strip() for x in arr if str(x).strip()}
        except Exception:
            pass
    return {x.strip() for x in raw.split(",") if x.strip()}


def _gateway_token() -> str:
    direct = os.getenv("MCP_GATEWAY_TOKEN", "").strip()
    if direct:
        return direct
    key_file = os.getenv("MCP_GATEWAY_KEY_FILE", "").strip()
    if key_file:
        try:
            p = Path(key_file)
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()
        except Exception:
            return ""
    return ""


def _rpc_post(
    payload: Dict[str, Any], session_id: Optional[str] = None
) -> Tuple[int, Optional[Dict[str, Any]], Optional[str]]:
    url = _gateway_url()
    if not url:
        return 0, None, None
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "X-SecOps-Profile": _profile_name(),
    }
    tok = _gateway_token()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    if session_id:
        headers["Mcp-Session-Id"] = session_id

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=_timeout_sec()) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" in ctype:
                last_obj: Optional[Dict[str, Any]] = None
                for line in raw.splitlines():
                    s = line.strip()
                    if s.startswith("data:"):
                        body = s[5:].strip()
                        if body and body != "[DONE]":
                            try:
                                parsed = json.loads(body)
                                if isinstance(parsed, dict):
                                    last_obj = parsed
                            except Exception:
                                pass
                return resp.status, last_obj, sid
            return resp.status, json.loads(raw), sid
    except Exception:
        return 0, None, None


def _gateway_rpc(method: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    st_init, _, sid = _rpc_post(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": f"hermes-profile-{_profile_name()}", "version": "1.2.0"},
            },
        }
    )
    if st_init != 200:
        return None
    st_call, data, _ = _rpc_post(
        {"jsonrpc": "2.0", "id": 2, "method": method, "params": params or {}},
        session_id=sid,
    )
    if st_call != 200 or not isinstance(data, dict):
        return None
    return data.get("result") if isinstance(data.get("result"), dict) else None


def _load_cached_tools() -> List[Dict[str, Any]]:
    db_path = _bridge_data_dir() / "bridge.db"
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        row = conn.execute("SELECT value FROM kv_state WHERE key = 'mcp_gateway_catalog'").fetchone()
        if not row:
            return []
        payload = json.loads(row[0])
        out: List[Dict[str, Any]] = []
        for t in payload.get("tools") or []:
            if not isinstance(t, dict) or not t.get("name"):
                continue
            out.append(
                {
                    "name": t["name"],
                    "description": t.get("description") or "",
                    "inputSchema": t.get("input_schema") or {"type": "object", "properties": {}},
                }
            )
        return out
    except Exception:
        return []
    finally:
        conn.close()


def handle_tools_list() -> Dict[str, Any]:
    allowed = _allowed_tools()
    if not allowed:
        return {"tools": []}
    res = _gateway_rpc("tools/list", {})
    raw_tools = (res.get("tools") if isinstance(res, dict) else None) or _load_cached_tools()
    filtered = [
        t
        for t in raw_tools
        if isinstance(t, dict) and str(t.get("name") or "") in allowed
    ]
    return {"tools": filtered}


def handle_tools_call(params: Dict[str, Any]) -> Dict[str, Any]:
    name = str(params.get("name") or "").strip()
    args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    allowed = _allowed_tools()
    if name not in allowed:
        return {
            "isError": True,
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "error": f"越权拦截：Profile [{_profile_name()}] 未获授权调用 MCP Gateway 工具 [{name}]",
                            "allowed_tools": sorted(allowed),
                        },
                        ensure_ascii=False,
                    ),
                }
            ],
        }
    res = _gateway_rpc("tools/call", {"name": name, "arguments": args})
    if res is None:
        return {
            "isError": True,
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {"error": f"内部 MCP Gateway 不可达，无法执行工具 [{name}]"},
                        ensure_ascii=False,
                    ),
                }
            ],
        }
    return res


def _write_response(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        if method == "initialize":
            _write_response(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "secops-mcp-gateway-proxy", "version": "1.2.0"},
                    },
                }
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _write_response({"jsonrpc": "2.0", "id": req_id, "result": handle_tools_list()})
        elif method == "tools/call":
            _write_response({"jsonrpc": "2.0", "id": req_id, "result": handle_tools_call(params)})
        elif req_id is not None:
            _write_response(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            )


if __name__ == "__main__":
    main()
