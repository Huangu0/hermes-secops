"""
Hermes Dashboard API Client (`hermes serve`) with CLI Fallback.

Connects to an internal loopback-only headless `hermes serve` instance (or an
explicitly configured HERMES_DASHBOARD_URL) using X-Hermes-Session-Token so
Agent-Bridge can natively list, derive (`POST /api/profiles` with `clone_from`),
and delete Hermes profiles while preserving shared platform `.env` keys.
Falls back seamlessly to `hermes profile create --clone-from --no-alias` when
the headless server is disabled or unreachable.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import socket
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from backend.errors import ErrorCode, raise_api_error
from bridge.config import bridge_settings, build_hermes_subprocess_env

logger = logging.getLogger("secops.bridge.hermes_dashboard")


def _pick_free_loopback_port(preferred: int = 19119) -> int:
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", candidate))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    return preferred


class HermesDashboardClient:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._managed_url: str = ""
        self._managed_token: str = ""
        self._client: Optional[httpx.AsyncClient] = None

    def _effective_hermes_bin(self) -> Optional[str]:
        hbin = bridge_settings.hermes_bin
        if not hbin:
            return None
        p = Path(hbin)
        if p.is_file():
            return str(p)
        return None

    def _effective_native_home(self) -> Path:
        return (bridge_settings.hermes_native_home or (Path.home() / ".hermes")).resolve()

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=15.0)
        return self._client

    async def _ensure_endpoint(self) -> Optional[tuple[str, str]]:
        """Return (base_url, session_token) for Hermes Dashboard API, or None if unavailable."""
        if bridge_settings.hermes_dashboard_url:
            return bridge_settings.hermes_dashboard_url, bridge_settings.hermes_dashboard_token

        if not bridge_settings.hermes_dashboard_autostart:
            return None

        hbin = self._effective_hermes_bin()
        if not hbin:
            return None

        async with self._lock:
            if self._proc is not None and self._proc.returncode is None and self._managed_url:
                return self._managed_url, self._managed_token

            port = _pick_free_loopback_port(19119)
            token = bridge_settings.hermes_dashboard_token or secrets.token_hex(24)
            native_home = self._effective_native_home()
            native_home.mkdir(parents=True, exist_ok=True)
            env = build_hermes_subprocess_env(
                extra={
                    "HERMES_HOME": str(native_home),
                    "HERMES_DASHBOARD_SESSION_TOKEN": token,
                    "PYTHONUNBUFFERED": "1",
                }
            )
            env.pop("PYTHONPATH", None)

            try:
                self._proc = await asyncio.create_subprocess_exec(
                    hbin,
                    "serve",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    env=env,
                )
            except Exception as exc:
                logger.warning("Failed to launch loopback hermes serve: %s", exc)
                self._proc = None
                return None

            base_url = f"http://127.0.0.1:{port}"
            headers = {"X-Hermes-Session-Token": token}
            http = self._http_client()
            for _ in range(30):
                if self._proc.returncode is not None:
                    self._proc = None
                    return None
                try:
                    resp = await http.get(f"{base_url}/api/profiles", headers=headers, timeout=1.5)
                    if resp.status_code == 200:
                        self._managed_url = base_url
                        self._managed_token = token
                        logger.info("Loopback Hermes Dashboard API ready on %s", base_url)
                        return base_url, token
                except Exception:
                    pass
                await asyncio.sleep(0.25)

            logger.warning("Timed out waiting for loopback hermes serve; falling back to CLI")
            await self.close()
            return None

    async def list_profiles(self) -> Optional[List[Dict[str, Any]]]:
        ep = await self._ensure_endpoint()
        if not ep:
            return None
        base_url, token = ep
        headers = {"X-Hermes-Session-Token": token} if token else {}
        try:
            resp = await self._http_client().get(f"{base_url}/api/profiles", headers=headers)
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, dict) and isinstance(payload.get("profiles"), list):
                    return payload["profiles"]
                if isinstance(payload, list):
                    return payload
        except Exception as exc:
            logger.warning("Hermes Dashboard GET /api/profiles failed: %s", exc)
        return None

    async def create_or_clone_profile(
        self,
        *,
        name: str,
        clone_from: Optional[str] = None,
        description: Optional[str] = None,
        soul: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create or clone a native Hermes profile via Hermes Dashboard API (`POST /api/profiles`),
        falling back cleanly to `hermes profile create [--clone-from SOURCE] --no-alias`.
        """
        ep = await self._ensure_endpoint()
        if ep:
            base_url, token = ep
            headers = {"X-Hermes-Session-Token": token} if token else {}
            body: Dict[str, Any] = {
                "name": name,
                "clone_channels": False,
            }
            if clone_from:
                body["clone_from"] = clone_from
            else:
                body["clone_from_default"] = False
            if description:
                body["description"] = description
            if soul is not None:
                body["soul"] = soul
            try:
                resp = await self._http_client().post(
                    f"{base_url}/api/profiles",
                    headers=headers,
                    json=body,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return {
                        "ok": True,
                        "channel": "hermes_dashboard_api",
                        "name": name,
                        "path": str(data.get("path") or (self._effective_native_home() / "profiles" / name)),
                    }
                if resp.status_code in (400, 404, 409):
                    detail = ""
                    try:
                        detail = str(resp.json().get("detail") or resp.text)
                    except Exception:
                        detail = resp.text
                    raise_api_error(resp.status_code, ErrorCode.BAD_REQUEST, f"Hermes Dashboard 派生失败：{detail}")
            except httpx.HTTPError as exc:
                logger.warning("Hermes Dashboard POST /api/profiles failed, falling back to CLI: %s", exc)

        # CLI fallback: identical underlying `hermes_cli.profiles.create_profile`
        hbin = self._effective_hermes_bin()
        if not hbin:
            return {"ok": False, "channel": "unavailable", "name": name, "path": ""}

        cmd = [hbin, "profile", "create", name, "--no-alias"]
        if clone_from:
            cmd.extend(["--clone-from", clone_from])
        if description:
            cmd.extend(["--description", description])

        native_home = self._effective_native_home()
        native_home.mkdir(parents=True, exist_ok=True)
        env = build_hermes_subprocess_env(extra={"HERMES_HOME": str(native_home)})
        env.pop("PYTHONPATH", None)

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout_b, stderr_b = await proc.communicate()
        if proc.returncode != 0:
            err_msg = (stderr_b or stdout_b).decode("utf-8", errors="ignore").strip()
            raise_api_error(400, ErrorCode.BAD_REQUEST, f"Hermes CLI 派生 Profile 失败：{err_msg[:300]}")

        pdir = native_home / "profiles" / name
        if soul is not None and pdir.is_dir():
            (pdir / "SOUL.md").write_text(soul, encoding="utf-8")
        return {
            "ok": True,
            "channel": "hermes_cli_fallback",
            "name": name,
            "path": str(pdir),
        }

    async def delete_profile(self, name: str) -> Dict[str, Any]:
        if name == "default":
            raise_api_error(400, ErrorCode.BAD_REQUEST, "禁止删除 Hermes 内置 default Profile")

        ep = await self._ensure_endpoint()
        if ep:
            base_url, token = ep
            headers = {"X-Hermes-Session-Token": token} if token else {}
            try:
                resp = await self._http_client().delete(
                    f"{base_url}/api/profiles/{name}",
                    headers=headers,
                )
                if resp.status_code in (200, 404):
                    return {"ok": True, "channel": "hermes_dashboard_api"}
            except httpx.HTTPError as exc:
                logger.warning("Hermes Dashboard DELETE /api/profiles/%s failed: %s", name, exc)

        hbin = self._effective_hermes_bin()
        if hbin:
            native_home = self._effective_native_home()
            env = build_hermes_subprocess_env(extra={"HERMES_HOME": str(native_home)})
            env.pop("PYTHONPATH", None)
            proc = await asyncio.create_subprocess_exec(
                hbin,
                "profile",
                "delete",
                name,
                "--yes",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            await proc.communicate()
            return {"ok": proc.returncode == 0, "channel": "hermes_cli_fallback"}

        return {"ok": False, "channel": "unavailable"}

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
        if self._proc is not None:
            if self._proc.returncode is None:
                try:
                    self._proc.terminate()
                    await asyncio.wait_for(self._proc.wait(), timeout=3.0)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
            self._proc = None
        self._managed_url = ""
        self._managed_token = ""


hermes_dashboard_client = HermesDashboardClient()
