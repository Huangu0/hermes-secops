import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BridgeSettings:
    host: str
    port: int
    service_token: str
    data_dir: Path
    profiles_dir: Path
    openviking_dir: Path
    db_path: Path
    acp_command: str
    acp_mode: str  # "fake" | "hermes"
    max_processes: int
    idle_timeout_min: int
    cold_start_timeout_sec: float
    hermes_version: str
    openviking_url: str
    openviking_api_key: str
    openviking_account: str
    openviking_locked_version: str = "0.5.6.2"
    openviking_strict_remote: bool = False


def load_bridge_settings() -> BridgeSettings:
    host = os.getenv("BRIDGE_HOST", "127.0.0.1")
    port = int(os.getenv("BRIDGE_PORT", "19000"))
    service_token = os.getenv("BRIDGE_SERVICE_TOKEN", "dev-bridge-token")

    data_dir = Path(os.getenv("BRIDGE_DATA_DIR", ".runtime_data/bridge")).resolve()
    profiles_dir = data_dir / "profiles"
    openviking_dir = data_dir / "openviking"
    db_path = data_dir / "bridge.db"

    raw_acp_cmd = os.getenv("ACP_COMMAND", "").strip()
    if raw_acp_cmd:
        acp_command = raw_acp_cmd
        acp_mode = "hermes" if "hermes" in raw_acp_cmd else "custom"
    else:
        acp_command = f"{sys.executable} -u -m bridge.fake_acp_server"
        acp_mode = "fake"

    max_processes = max(1, int(os.getenv("MAX_ACP_PROCESSES", "6")))
    idle_timeout_min = max(1, int(os.getenv("IDLE_TIMEOUT_MIN", "30")))
    cold_start_timeout_sec = max(5.0, float(os.getenv("ACP_COLD_START_TIMEOUT_SEC", "30")))
    hermes_version = os.getenv("HERMES_LOCKED_VERSION", "0.23.1").strip() or "0.23.1"
    openviking_url = os.getenv("OPENVIKING_URL", "").strip().rstrip("/")
    openviking_api_key = os.getenv("OPENVIKING_API_KEY", "").strip()
    openviking_account = os.getenv("OPENVIKING_ACCOUNT", "default").strip() or "default"
    openviking_locked_version = (
        os.getenv("OPENVIKING_LOCKED_VERSION", "0.5.6.2").strip() or "0.5.6.2"
    )
    openviking_strict_remote = os.getenv("OPENVIKING_STRICT_REMOTE", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )

    return BridgeSettings(
        host=host,
        port=port,
        service_token=service_token,
        data_dir=data_dir,
        profiles_dir=profiles_dir,
        openviking_dir=openviking_dir,
        db_path=db_path,
        acp_command=acp_command,
        acp_mode=acp_mode,
        max_processes=max_processes,
        idle_timeout_min=idle_timeout_min,
        cold_start_timeout_sec=cold_start_timeout_sec,
        hermes_version=hermes_version,
        openviking_url=openviking_url,
        openviking_api_key=openviking_api_key,
        openviking_account=openviking_account,
        openviking_locked_version=openviking_locked_version,
        openviking_strict_remote=openviking_strict_remote,
    )


bridge_settings = load_bridge_settings()
