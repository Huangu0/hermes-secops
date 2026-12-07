"""Cross-network authentication, replay protection, path confinement, and outbound redaction."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from pathlib import Path
from typing import Optional

from fastapi import Request

from .config import SingleAgentSettings
from .errors import ErrorCode, raise_error
from .store import SingleAgentStore

_REDACT_PATTERNS = [
    re.compile(r"(Bearer\s+)([A-Za-z0-9._\-]{8,})", re.IGNORECASE),
    re.compile(r"(X-Single-Agent-Token[\"']?\s*[:=]\s*[\"']?)([^\"'\s,}]+)", re.IGNORECASE),
    re.compile(r"(X-Bridge-Token[\"']?\s*[:=]\s*[\"']?)([^\"'\s,}]+)", re.IGNORECASE),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z\-_]{20,})\b"),
    re.compile(r"\b(ghp_[0-9A-Za-z]{20,})\b"),
    re.compile(r"\b(AKIA[0-9A-Z]{16})\b"),
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
        re.MULTILINE,
    ),
]


def redact_sensitive_text(text: str, max_bytes: int = 512 * 1024) -> str:
    """Scrub common credentials/private keys and cap outbound payload size."""
    if not text:
        return ""
    out = text
    for idx, pat in enumerate(_REDACT_PATTERNS):
        if idx <= 2:
            out = pat.sub(lambda m: f"{m.group(1)}***REDACTED***", out)
        else:
            out = pat.sub("***REDACTED***", out)
    encoded = out.encode("utf-8", errors="ignore")
    if len(encoded) > max_bytes:
        truncated = encoded[: max(1024, max_bytes - 128)].decode("utf-8", errors="ignore")
        return f"{truncated}\n\n[TRUNCATED: exceeded outbound limit of {max_bytes} bytes]"
    return out


def safe_resolve_under(base_dir: Path, rel_path: str) -> Path:
    """
    Strictly resolve a user-supplied relative path under `base_dir`,
    rejecting path traversal, absolute paths, and escaping symlinks.
    """
    raw = (rel_path or "").strip()
    if not raw or raw.startswith(("/", "\\")) or "\x00" in raw:
        raise_error(400, ErrorCode.BAD_REQUEST, "非法文档路径")
    if ".." in Path(raw).parts:
        raise_error(400, ErrorCode.BAD_REQUEST, "禁止路径穿越")
    root = base_dir.resolve()
    target = (root / raw).resolve()
    if target == root or not target.is_relative_to(root):
        raise_error(403, ErrorCode.FORBIDDEN, "路径越界访问被拒绝")
    return target


def compute_hmac_signature(
    secret: str,
    timestamp: str,
    nonce: str,
    method: str,
    path: str,
    body_bytes: bytes,
) -> str:
    body_hash = hashlib.sha256(body_bytes or b"").hexdigest()
    canonical = f"{timestamp}\n{nonce}\n{method.upper()}\n{path}\n{body_hash}"
    return hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


async def verify_cross_network_request(
    request: Request,
    settings: SingleAgentSettings,
    store: SingleAgentStore,
) -> str:
    """
    Verify incoming cross-network request against Bearer Token and optional HMAC-SHA256
    anti-replay headers. Returns caller trace identifier.
    """
    if settings.auth_mode == "strict" and not settings.service_token and not settings.hmac_secret:
        raise_error(
            401,
            ErrorCode.UNAUTHORIZED,
            "Cross-network authentication credentials are not configured on this node",
        )

    # 1. Bearer / custom token verification when configured
    if settings.service_token:
        auth_header = (request.headers.get("authorization") or "").strip()
        bearer_token = ""
        if auth_header.lower().startswith("bearer "):
            bearer_token = auth_header[7:].strip()
        alt_token = (request.headers.get("x-single-agent-token") or "").strip()
        provided = bearer_token or alt_token
        if not provided or not hmac.compare_digest(provided, settings.service_token):
            raise_error(401, ErrorCode.UNAUTHORIZED, "跨网网关令牌无效或缺失")

    # 2. Optional HMAC-SHA256 + anti-replay timestamp/nonce verification
    if settings.hmac_secret:
        ts_raw = (request.headers.get("x-timestamp") or "").strip()
        nonce = (request.headers.get("x-nonce") or "").strip()
        sig = (request.headers.get("x-signature") or "").strip().lower()
        if not ts_raw or not nonce or not sig:
            raise_error(401, ErrorCode.UNAUTHORIZED, "缺少跨网 HMAC 签名头 (X-Timestamp/X-Nonce/X-Signature)")
        try:
            ts_int = int(ts_raw)
        except ValueError:
            raise_error(401, ErrorCode.UNAUTHORIZED, "无效 X-Timestamp")
        now_int = int(time.time())
        if abs(now_int - ts_int) > settings.hmac_skew_sec:
            raise_error(401, ErrorCode.UNAUTHORIZED, "跨网请求时间戳超出允许窗口")
        if len(nonce) < 8 or len(nonce) > 128:
            raise_error(401, ErrorCode.UNAUTHORIZED, "无效 X-Nonce")
        if not store.consume_nonce(nonce, now_int, ttl_sec=settings.hmac_skew_sec * 2):
            raise_error(401, ErrorCode.UNAUTHORIZED, "检测到重复 Nonce（防重放拦截）")

        body_bytes = await request.body()
        expected_sig = compute_hmac_signature(
            settings.hmac_secret,
            ts_raw,
            nonce,
            request.method,
            request.url.path,
            body_bytes,
        )
        if not hmac.compare_digest(sig, expected_sig):
            raise_error(401, ErrorCode.UNAUTHORIZED, "跨网 HMAC 签名校验失败")

    trace_id = (request.headers.get("x-trace-id") or "").strip()[:128]
    return trace_id or "cross-net"
