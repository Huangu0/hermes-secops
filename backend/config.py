import os
from dataclasses import dataclass


@dataclass(frozen=True)
class PlatformSettings:
    bridge_mode: str
    bridge_base_url: str
    bridge_ws_base_url: str
    bridge_service_token: str
    auth_mode: str
    max_upload_mb: int

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


def load_settings() -> PlatformSettings:
    bridge_mode = os.getenv("BRIDGE_MODE", "mock").strip().lower()
    if bridge_mode not in ("mock", "remote"):
        bridge_mode = "mock"

    bridge_base_url = os.getenv("BRIDGE_BASE_URL", "http://127.0.0.1:18081").rstrip("/")
    default_ws = (
        bridge_base_url.replace("https://", "wss://", 1)
        if bridge_base_url.startswith("https://")
        else bridge_base_url.replace("http://", "ws://", 1)
    )
    bridge_ws_base_url = os.getenv("BRIDGE_WS_BASE_URL", default_ws).rstrip("/")
    bridge_service_token = os.getenv("BRIDGE_SERVICE_TOKEN", "dev-bridge-token")

    auth_mode = os.getenv("AUTH_MODE", "dev").strip().lower()
    if auth_mode not in ("dev", "platform"):
        auth_mode = "dev"

    try:
        max_upload_mb = max(1, int(os.getenv("MAX_UPLOAD_MB", "50")))
    except ValueError:
        max_upload_mb = 50

    return PlatformSettings(
        bridge_mode=bridge_mode,
        bridge_base_url=bridge_base_url,
        bridge_ws_base_url=bridge_ws_base_url,
        bridge_service_token=bridge_service_token,
        auth_mode=auth_mode,
        max_upload_mb=max_upload_mb,
    )


settings = load_settings()
