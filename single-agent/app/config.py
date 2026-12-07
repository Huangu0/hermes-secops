"""Configuration loader and profile confinement for standalone single-agent."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .errors import ErrorCode, raise_error

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def validate_slug(value: str, label: str = "profile") -> str:
    cleaned = (value or "").strip().lower()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned or not SLUG_RE.match(cleaned):
        raise_error(400, ErrorCode.BAD_REQUEST, f"非法 {label} 标识：{value!r}")
    return cleaned


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _resolve_hermes_bin(raw_acp_cmd: str) -> str:
    explicit = os.getenv("HERMES_BIN", "").strip()
    if explicit:
        return explicit
    if raw_acp_cmd:
        first_token = raw_acp_cmd.split()[0]
        if "hermes" in Path(first_token).name:
            return first_token
    for candidate in (
        "/opt/hermes/.venv/bin/hermes",
        "/tmp/hermes-venv/bin/hermes",
        "/opt/hermes-venv/bin/hermes",
    ):
        if Path(candidate).exists():
            return candidate
    return "hermes"


@dataclass(frozen=True)
class SingleAgentSettings:
    host: str
    port: int
    hermes_home: Path
    active_profile: str
    profile_dir: Path
    data_dir: Path
    db_path: Path
    acp_command: str
    acp_mode: str  # "hermes" | "fake" | "custom"
    hermes_bin: str
    cold_start_timeout_sec: float
    default_timeout_sec: int
    max_timeout_sec: int
    max_concurrency: int
    max_sync_wait_sec: int
    max_response_bytes: int
    auth_mode: str  # "strict" | "dev"
    service_token: str
    hmac_secret: str
    hmac_skew_sec: int
    knowledge_backend: str  # "llm-wiki" | "openviking"
    openviking_url: str
    openviking_api_key: str
    openviking_account: str
    openviking_auth_mode: str
    openviking_timeout_sec: float
    extra_skills_dirs: List[Path]
    dashboard_enabled: bool
    dashboard_host: str
    dashboard_port: int
    auto_init_profile: bool
    seed_kb_dir: Optional[Path] = None


def resolve_profile_dir(hermes_home: Path, active_profile: str, auto_init: bool = True) -> Path:
    """
    Resolve active profile directory within HERMES_HOME safely.
    - If `<HERMES_HOME>/profiles/<active_profile>` exists, use it (standard multi-profile layout).
    - If `active_profile == "default"` and `<HERMES_HOME>/profiles/default` does not exist,
      use `<HERMES_HOME>` directly (native Hermes default profile location).
    - Otherwise initialize `<HERMES_HOME>/profiles/<active_profile>` if `auto_init=True`.
    """
    hermes_home.mkdir(parents=True, exist_ok=True)
    profiles_root = (hermes_home / "profiles").resolve()
    candidate = (profiles_root / active_profile).resolve()
    if not candidate.is_relative_to(profiles_root):
        raise_error(400, ErrorCode.BAD_REQUEST, "Profile path escapes profiles root")

    if candidate.is_dir():
        return candidate
    if active_profile == "default":
        return hermes_home
    if auto_init:
        candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def load_settings() -> SingleAgentSettings:
    host = os.getenv("SINGLE_AGENT_HOST", "0.0.0.0").strip() or "0.0.0.0"
    port = int(os.getenv("SINGLE_AGENT_PORT", "19200"))

    raw_home = os.getenv("HERMES_HOME", "").strip()
    hermes_home = (
        Path(raw_home).expanduser().resolve()
        if raw_home
        else (Path.home() / ".hermes").resolve()
    )
    active_profile = validate_slug(os.getenv("ACTIVE_PROFILE", "default"), "ACTIVE_PROFILE")
    auto_init_profile = _parse_bool(os.getenv("AUTO_INIT_PROFILE"), True)
    profile_dir = resolve_profile_dir(hermes_home, active_profile, auto_init=auto_init_profile)

    raw_data = os.getenv("SINGLE_AGENT_DATA_DIR", "").strip()
    data_dir = (
        Path(raw_data).expanduser().resolve()
        if raw_data
        else (hermes_home / ".single-agent").resolve()
    )
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "single_agent.db"

    raw_acp_cmd = os.getenv("ACP_COMMAND", "").strip()
    if raw_acp_cmd:
        acp_command = raw_acp_cmd
        acp_mode = "hermes" if "hermes" in raw_acp_cmd else "custom"
    else:
        acp_command = f"{sys.executable} -u -m app.fake_acp"
        acp_mode = "fake"

    hermes_bin = _resolve_hermes_bin(raw_acp_cmd)
    cold_start_timeout_sec = max(5.0, float(os.getenv("ACP_COLD_START_TIMEOUT_SEC", "30")))
    default_timeout_sec = max(10, min(1800, int(os.getenv("SINGLE_AGENT_DEFAULT_TIMEOUT_SEC", "180"))))
    max_timeout_sec = max(default_timeout_sec, min(3600, int(os.getenv("SINGLE_AGENT_MAX_TIMEOUT_SEC", "600"))))
    max_concurrency = max(1, min(16, int(os.getenv("SINGLE_AGENT_MAX_CONCURRENCY", "2"))))
    max_sync_wait_sec = max(0, min(25, int(os.getenv("SINGLE_AGENT_MAX_SYNC_WAIT_SEC", "20"))))
    max_response_bytes = max(32768, min(4 * 1024 * 1024, int(os.getenv("SINGLE_AGENT_MAX_RESPONSE_BYTES", str(512 * 1024)))))

    raw_auth_mode = os.getenv("SINGLE_AGENT_AUTH_MODE", "strict").strip().lower()
    auth_mode = raw_auth_mode if raw_auth_mode in ("strict", "dev") else "strict"
    service_token = os.getenv("SINGLE_AGENT_TOKEN", "").strip()
    hmac_secret = os.getenv("SINGLE_AGENT_HMAC_SECRET", "").strip()
    hmac_skew_sec = max(10, min(300, int(os.getenv("SINGLE_AGENT_HMAC_SKEW_SEC", "60"))))

    raw_kb = os.getenv("KNOWLEDGE_BACKEND", "llm-wiki").strip().lower()
    knowledge_backend = raw_kb if raw_kb in ("llm-wiki", "openviking") else "llm-wiki"
    openviking_url = os.getenv("OPENVIKING_URL", "").strip().rstrip("/")
    openviking_api_key = os.getenv("OPENVIKING_API_KEY", "").strip()
    openviking_account = os.getenv("OPENVIKING_ACCOUNT", "default").strip() or "default"
    raw_ov_auth = os.getenv("OPENVIKING_AUTH_MODE", "trusted").strip().lower()
    openviking_auth_mode = raw_ov_auth if raw_ov_auth in ("trusted", "api_key") else "trusted"
    openviking_timeout_sec = max(2.0, float(os.getenv("OPENVIKING_TIMEOUT_SEC", "15")))

    raw_extra_skills = os.getenv("EXTRA_SKILLS_DIRS", "").strip()
    extra_skills_dirs: List[Path] = []
    if raw_extra_skills:
        for item in raw_extra_skills.split(","):
            p = item.strip()
            if p:
                extra_skills_dirs.append(Path(p).expanduser().resolve())

    dashboard_enabled = _parse_bool(os.getenv("HERMES_DASHBOARD_ENABLED"), True)
    dashboard_host = os.getenv("HERMES_DASHBOARD_HOST", "127.0.0.1").strip() or "127.0.0.1"
    dashboard_port = int(os.getenv("HERMES_DASHBOARD_PORT", "9119"))
    raw_seed_kb = os.getenv("SEED_KB_DIR", "").strip()
    seed_kb_dir = Path(raw_seed_kb).expanduser().resolve() if raw_seed_kb else None

    return SingleAgentSettings(
        host=host,
        port=port,
        hermes_home=hermes_home,
        active_profile=active_profile,
        profile_dir=profile_dir,
        data_dir=data_dir,
        db_path=db_path,
        acp_command=acp_command,
        acp_mode=acp_mode,
        hermes_bin=hermes_bin,
        cold_start_timeout_sec=cold_start_timeout_sec,
        default_timeout_sec=default_timeout_sec,
        max_timeout_sec=max_timeout_sec,
        max_concurrency=max_concurrency,
        max_sync_wait_sec=max_sync_wait_sec,
        max_response_bytes=max_response_bytes,
        auth_mode=auth_mode,
        service_token=service_token,
        hmac_secret=hmac_secret,
        hmac_skew_sec=hmac_skew_sec,
        knowledge_backend=knowledge_backend,
        openviking_url=openviking_url,
        openviking_api_key=openviking_api_key,
        openviking_account=openviking_account,
        openviking_auth_mode=openviking_auth_mode,
        openviking_timeout_sec=openviking_timeout_sec,
        extra_skills_dirs=extra_skills_dirs,
        dashboard_enabled=dashboard_enabled,
        dashboard_host=dashboard_host,
        dashboard_port=dashboard_port,
        auto_init_profile=auto_init_profile,
        seed_kb_dir=seed_kb_dir,
    )


def build_hermes_subprocess_env(settings: SingleAgentSettings) -> dict[str, str]:
    """
    Build clean allowlisted environment for Hermes ACP child process.
    Strips outer PYTHONPATH (except fake_acp test mode) and strips cross-network
    gateway/auth credentials so the agent process cannot leak service tokens.
    """
    allowlist_keys = (
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "TZ",
        "TMPDIR",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "HERMES_MODEL",
        "OPENVIKING_URL",
        "OPENVIKING_ACCOUNT",
        "OPENVIKING_AUTH_MODE",
        "OPENVIKING_API_KEY",
        "KNOWLEDGE_BACKEND",
    )
    env: dict[str, str] = {}
    for k in allowlist_keys:
        val = os.getenv(k)
        if val is not None:
            env[k] = val

    env["HERMES_HOME"] = str(settings.profile_dir)
    env["HERMES_PROFILE_NAME"] = settings.active_profile
    env["HERMES_YOLO_MODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env
