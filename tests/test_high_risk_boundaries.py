"""
Hermes SecOps v1.2 Lightweight High-Risk Boundary & State-Machine Tests (L4-lite).

Covers the highest-risk state machines, isolation contracts, and deployment invariants:
1. ACP Process Pool (`bridge.process_pool.AcpProcessPool`):
   - LRU eviction prefers oldest idle on-demand process and never evicts resident.
   - Raises 503 POOL_EXHAUSTED when cap is reached and all running slots are resident or busy.
   - `pending_recycle` drains active_sessions & active_tasks to 0 before restarting.
   - Disabled profiles are rejected with 503 AGENT_UNAVAILABLE.
2. Structured Output Schema & WS `after_seq` Cursor:
   - `_validate_structured_output` handles raw JSON, fenced JSON, wrong type, missing required keys, non-JSON prose.
   - Isolated SQLite `BridgeStorage` guarantees monotonic `seq` and lossless, duplicate-free `after_seq` replay.
3. Option C OpenViking, External MCP, Secret Isolation, & Container Parity:
   - Cross-KB 403/MCP isolation, 2-step upload, 404 session create, remote unreachable degradation.
   - Per-Profile external MCP Bearer formatting, unreachable host guard, & multi-turn history filter.
   - KB JSON seed preservation, 0600 `.env` secret permissions & `.gitignore`, AMD64/ARM64 Compose sync, `hermes --yolo acp` arg order.
"""

import argparse
import asyncio
import json
import os
import stat
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, List, Optional
from unittest.mock import patch

from backend.errors import ErrorCode, PlatformApiError
import bridge.openviking_client as ov_client_mod
import bridge.openviking_mcp as ov_mcp_mod
import bridge.process_pool as pool_mod
import bridge.storage as storage_mod
import httpx
import bridge.main as bridge_main_mod
from bridge.main import _build_session_mcp_servers, _validate_structured_output
from bridge.openviking_client import OpenVikingClient
from bridge.storage import BridgeStorage


ASSUMPTIONS = [
    "ACP subprocess lifecycle is simulated in-memory via _FakeAcpClient to avoid killing live port-19000 processes.",
    "Max process cap is temporarily patched to 2 inside pool tests to exercise eviction & 503 exhaustion deterministically.",
    "WS after_seq replay cursor is verified against a real temporary SQLite BridgeStorage instance (cleaned automatically).",
]


class _FakeAcpClient:
    _pid_seq = 50000

    def __init__(self, profile_name: str, hermes_home: Path, command: str, on_permission_audit: Any) -> None:
        self.profile_name = profile_name
        self.hermes_home = hermes_home
        self.command = command
        self.on_permission_audit = on_permission_audit
        self.is_alive = False
        self.pid: Optional[int] = None
        self.memory_rss_mb = 42.0
        self.stopped = False

    async def start(self, timeout_sec: float = 30.0) -> None:
        _FakeAcpClient._pid_seq += 1
        self.pid = _FakeAcpClient._pid_seq
        self.is_alive = True

    async def stop(self) -> None:
        self.is_alive = False
        self.stopped = True


class _FakePoolStorage:
    def __init__(self, profiles: Dict[str, Dict[str, Any]]) -> None:
        self._profiles = profiles

    def get_profile_config(self, name: str) -> Dict[str, Any]:
        return self._profiles[name]

    def mirror_shared_skills_to_profile(self, _name: str) -> None:
        return None

    def profile_dir(self, name: str) -> Path:
        return Path("/tmp") / f"vrf-fake-profile-{name}"


@dataclass
class BoundaryResult:
    case_id: str
    title: str
    passed: bool
    duration_ms: int
    detail: str = ""
    error: str = ""


async def b1_lru_eviction_protects_resident() -> str:
    profiles = {
        "resident-a": {"name": "resident-a", "tier": "resident", "enabled": True},
        "ondemand-old": {"name": "ondemand-old", "tier": "on_demand", "enabled": True},
        "ondemand-new": {"name": "ondemand-new", "tier": "on_demand", "enabled": True},
    }
    pool = pool_mod.AcpProcessPool()
    fake_storage = _FakePoolStorage(profiles)

    with (
        patch.object(pool_mod, "AcpSubprocessClient", _FakeAcpClient),
        patch.object(pool_mod, "storage", fake_storage),
        patch.object(pool_mod, "bridge_settings", replace(pool_mod.bridge_settings, max_processes=2)),
    ):
        await pool.ensure_started("resident-a")
        await pool.ensure_started("ondemand-old")
        # Make resident-a appear strictly older than ondemand-old to verify resident protection
        pool.slots["resident-a"].last_active_at = "2026-01-01 00:00:01"
        pool.slots["ondemand-old"].last_active_at = "2026-01-01 00:00:10"

        started, _ = await pool.ensure_started("ondemand-new")
        assert started is True
        assert pool.slots["resident-a"].status == "running" and pool.slots["resident-a"].client.is_alive
        assert pool.slots["ondemand-old"].status == "stopped" and pool.slots["ondemand-old"].client is None
        assert pool.slots["ondemand-new"].status == "running" and pool.slots["ondemand-new"].client.is_alive
    return "evicted idle ondemand-old while protecting older resident-a (cap=2)"


async def b2_pool_exhausted_returns_503() -> str:
    profiles = {
        "resident-a": {"name": "resident-a", "tier": "resident", "enabled": True},
        "ondemand-busy": {"name": "ondemand-busy", "tier": "on_demand", "enabled": True},
        "ondemand-third": {"name": "ondemand-third", "tier": "on_demand", "enabled": True},
    }
    pool = pool_mod.AcpProcessPool()
    fake_storage = _FakePoolStorage(profiles)

    with (
        patch.object(pool_mod, "AcpSubprocessClient", _FakeAcpClient),
        patch.object(pool_mod, "storage", fake_storage),
        patch.object(pool_mod, "bridge_settings", replace(pool_mod.bridge_settings, max_processes=2)),
    ):
        await pool.ensure_started("resident-a")
        await pool.ensure_started("ondemand-busy")
        await pool.acquire_activity("ondemand-busy", "session")

        raised = False
        try:
            await pool.ensure_started("ondemand-third")
        except PlatformApiError as exc:
            raised = True
            assert exc.status_code == 503, exc.status_code
            assert exc.code == ErrorCode.POOL_EXHAUSTED, exc.code
        assert raised, "Expected 503 POOL_EXHAUSTED when all running slots are resident or busy"
    return "rejected 3rd profile with 503 POOL_EXHAUSTED when resident + active busy slot hit cap"


async def b3_pending_recycle_drains_before_restart() -> str:
    profiles = {
        "incident-triage": {"name": "incident-triage", "tier": "resident", "enabled": True},
    }
    pool = pool_mod.AcpProcessPool()
    fake_storage = _FakePoolStorage(profiles)

    with (
        patch.object(pool_mod, "AcpSubprocessClient", _FakeAcpClient),
        patch.object(pool_mod, "storage", fake_storage),
        patch.object(pool_mod, "bridge_settings", replace(pool_mod.bridge_settings, max_processes=4)),
    ):
        await pool.ensure_started("incident-triage")
        old_pid = pool.slots["incident-triage"].client.pid
        await pool.acquire_activity("incident-triage", "session")
        await pool.acquire_activity("incident-triage", "task")

        pool.mark_pending_recycle("incident-triage")
        assert pool.slots["incident-triage"].status == "pending_recycle"

        # Releasing only session must NOT trigger recycle while task is still active
        await pool.release_activity("incident-triage", "session")
        assert pool.slots["incident-triage"].status == "pending_recycle"
        assert pool.slots["incident-triage"].client.pid == old_pid

        # Releasing final task must automatically drain and restart with a fresh PID
        await pool.release_activity("incident-triage", "task")
        new_pid = pool.slots["incident-triage"].client.pid
        assert pool.slots["incident-triage"].status == "running"
        assert pool.slots["incident-triage"].pending_config_change is False
        assert new_pid != old_pid
    return f"held pending_recycle until active_sessions=0 & active_tasks=0, then recycled PID {old_pid}->{new_pid}"


async def b4_disabled_profile_rejected() -> str:
    profiles = {
        "disabled-agent": {"name": "disabled-agent", "tier": "on_demand", "enabled": False},
    }
    pool = pool_mod.AcpProcessPool()
    fake_storage = _FakePoolStorage(profiles)

    with (
        patch.object(pool_mod, "AcpSubprocessClient", _FakeAcpClient),
        patch.object(pool_mod, "storage", fake_storage),
    ):
        raised = False
        try:
            await pool.ensure_started("disabled-agent")
        except PlatformApiError as exc:
            raised = True
            assert exc.status_code == 503 and exc.code == ErrorCode.AGENT_UNAVAILABLE
        assert raised, "Expected 503 AGENT_UNAVAILABLE for disabled profile"
    return "disabled profile rejected with 503 AGENT_UNAVAILABLE"


async def b5_structured_output_schema_boundaries() -> str:
    schema_obj = {"type": "object", "required": ["verdict", "confidence"]}
    # 1. Valid raw JSON
    p1 = _validate_structured_output('{"verdict": "malicious", "confidence": 0.95}', schema_obj)
    assert p1["verdict"] == "malicious"

    # 2. Valid fenced JSON
    p2 = _validate_structured_output('```json\n{"verdict": "benign", "confidence": 0.8}\n```', schema_obj)
    assert p2["verdict"] == "benign"

    # 3. Missing required key -> ValueError
    for bad_case, schema in [
        ('{"verdict": "malicious"}', schema_obj),
        ('["not", "an", "object"]', schema_obj),
        ('{"not": "array"}', {"type": "array"}),
        ("Plain markdown prose without JSON", schema_obj),
    ]:
        failed = False
        try:
            _validate_structured_output(bad_case, schema)
        except (json.JSONDecodeError, ValueError):
            failed = True
        assert failed, f"Expected schema validation error for: {bad_case!r}"
    return "validated raw/fenced JSON pass & missing-key/wrong-type/prose rejection"


async def b6_ws_after_seq_monotonic_replay() -> str:
    with tempfile.TemporaryDirectory(prefix="vrf-seq-test-") as tmpdir:
        tmp_settings = replace(storage_mod.bridge_settings, data_dir=Path(tmpdir))
        with patch.object(storage_mod, "bridge_settings", tmp_settings):
            st = BridgeStorage()
            conv = st.create_conversation(
                user_id="vrf-user",
                profile="incident-triage",
                title="vrf-seq-replay",
                source_type="alert",
                source_id="vrf-ALERT-SEQ-1",
                initial_context="Alert context for seq replay boundary verification",
            )
            cid = conv["id"]
            assert conv["last_seq"] == 1

            # Simulate 4 sequential events across 2 turns
            for idx in range(2, 6):
                s = st.next_seq(cid)
                assert s == idx, (s, idx)
                st.save_message(
                    {
                        "id": f"vrf-msg-{idx}",
                        "conversation_id": cid,
                        "seq": s,
                        "role": "user" if idx % 2 == 0 else "assistant",
                        "event_type": "text",
                        "content": f"event-{idx}",
                    }
                )

            # Replay from cursor after_seq=2 -> must receive exactly [3, 4, 5] with zero gaps/duplicates
            replayed = st.get_messages(cid, after_seq=2)
            replayed_seqs = [m["seq"] for m in replayed]
            assert replayed_seqs == [3, 4, 5], replayed_seqs

            # Replay from latest cursor after_seq=5 -> must return []
            assert st.get_messages(cid, after_seq=5) == []
    return "monotonic seq [1..5] verified; after_seq=2 replayed [3, 4, 5] with 0 gaps/dups"


async def b7_openviking_mcp_isolation_and_remote_http() -> str:
    # 1. Verify openviking_mcp strictly enforces BOUND_KB_IDS across L0/L1/L2
    with tempfile.TemporaryDirectory(prefix="vrf-ov-mcp-") as tmpdir:
        tmp_root = Path(tmpdir)
        tmp_settings = replace(
            storage_mod.bridge_settings,
            data_dir=tmp_root,
            profiles_dir=tmp_root / "profiles",
            openviking_dir=tmp_root / "openviking",
            db_path=tmp_root / "bridge.db",
        )
        with patch.object(storage_mod, "bridge_settings", tmp_settings):
            st = BridgeStorage()
            st.add_kb_document(
                "kb-soc-runbooks",
                "vrf-c2-sop.md",
                b"# PowerShell C2 Hunt\nCheck parent process and beacon interval.\n",
            )
            env_patch = {
                "PROFILE_NAME": "incident-triage",
                "BOUND_KB_IDS": "kb-soc-runbooks",
                "BRIDGE_DATA_DIR": tmpdir,
                "OPENVIKING_URL": "",
            }
            with patch.dict("os.environ", env_patch, clear=False):
                # L0 allowed
                l0 = json.loads(ov_mcp_mod._tool_kb_find({"query": "powershell c2", "limit": 3}))
                assert l0["scoped_kbs"] == ["kb-soc-runbooks"]
                assert any("kb-soc-runbooks" in h["uri"] for h in l0["hits"]), l0

                # L0 cross-KB blocked
                denied_l0 = json.loads(
                    ov_mcp_mod._tool_kb_find({"query": "waf", "kb_id": "kb-sec-products"})
                )
                assert "越权拦截" in denied_l0.get("error", ""), denied_l0

                # L1 & L2 allowed
                uri_ok = "viking://resources/kb-soc-runbooks/vrf-c2-sop.md"
                l1 = json.loads(ov_mcp_mod._tool_kb_overview({"uri": uri_ok}))
                assert l1["layer"] == "L1_overview" and "PowerShell C2 Hunt" in l1["overview"], l1
                l2 = json.loads(ov_mcp_mod._tool_kb_read({"uri": uri_ok}))
                assert l2["layer"] == "L2_detail" and "beacon interval" in l2["content"], l2

                # L1 & L2 cross-KB URI blocked
                for fn in (ov_mcp_mod._tool_kb_overview, ov_mcp_mod._tool_kb_read):
                    denied = json.loads(fn({"uri": "viking://resources/kb-biz-compliance/secret.md"}))
                    assert "越权拦截" in denied.get("error", ""), denied

    # 2. Verify OpenVikingClient remote HTTP mode (2-step upload, 404 session auto-create, memories schema, L1/L2 scope)
    seen_requests: List[tuple[str, str, Dict[str, str], bytes]] = []
    session_created = False

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        nonlocal session_created
        seen_requests.append((request.method, str(request.url.path), dict(request.headers), request.content))
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/resources/temp_upload":
            return httpx.Response(200, json={"result": {"temp_path": "/tmp/ov_stage/vrf-doc.md"}})
        if request.url.path == "/api/v1/resources":
            return httpx.Response(200, json={"result": {"uri": "viking://resources/kb-soc-runbooks/vrf-doc.md"}})
        if request.url.path == "/api/v1/content/overview":
            return httpx.Response(200, json={"result": "# L1 Remote Overview\nSummary from container."})
        if request.url.path == "/api/v1/content/read":
            return httpx.Response(200, json={"result": "Full remote L2 content line."})
        if request.url.path == "/api/v1/fs/ls":
            return httpx.Response(
                200,
                json={
                    "result": [
                        {
                            "uri": "viking://user/incident-triage/memories/m-remote-1",
                            "name": "m-remote-1",
                            "category": "asset_context",
                            "abstract": "Remote memory item",
                            "source_session": "conv-9001",
                            "updated_at": "2026-11-28 20:00:00",
                        }
                    ]
                },
            )
        if request.url.path == "/api/v1/sessions" and request.method == "POST":
            session_created = True
            return httpx.Response(200, json={"result": {"session_id": "conv-vrf-99"}})
        if request.url.path == "/api/v1/sessions/conv-vrf-99/messages":
            if not session_created:
                return httpx.Response(404, json={"error": "session not found"})
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/sessions/conv-vrf-99/commit":
            return httpx.Response(200, json={"status": "committed"})
        if request.url.path == "/api/v1/search/find":
            body = json.loads(request.content.decode("utf-8"))
            if "memories" in body.get("target_uri", ""):
                return httpx.Response(
                    200,
                    json={
                        "result": {
                            "memories": [
                                {"uri": "viking://user/incident-triage/memories/m1", "abstract": "曾排查 185.220.101.42"}
                            ]
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "result": {
                        "resources": [
                            {
                                "uri": "viking://resources/kb-soc-runbooks/remote-sop.md",
                                "score": 0.94,
                                "abstract": "Remote OpenViking L0 abstract",
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    remote_settings = replace(
        ov_client_mod.bridge_settings,
        openviking_url="http://openviking:1933",
        openviking_api_key="vrf-ov-key",
        openviking_account="secops-tenant",
    )
    mock_http = httpx.AsyncClient(
        base_url="http://openviking:1933",
        transport=httpx.MockTransport(_mock_handler),
    )
    with tempfile.TemporaryDirectory(prefix="vrf-ov-rem-") as tmpdir2:
        tmp2 = Path(tmpdir2)
        tmp2_settings = replace(
            storage_mod.bridge_settings,
            data_dir=tmp2,
            profiles_dir=tmp2 / "profiles",
            openviking_dir=tmp2 / "openviking",
            db_path=tmp2 / "bridge.db",
        )
        with patch.object(storage_mod, "bridge_settings", tmp2_settings):
            st2 = BridgeStorage()
            ov = OpenVikingClient()
            ov._client = mock_http
            try:
                with (
                    patch.object(ov_client_mod, "bridge_settings", remote_settings),
                    patch.object(ov_client_mod, "storage", st2),
                ):
                    h = await ov.health()
                    assert h["mode"] == "remote" and h["status"] == "connected", h

                    # 2-step upload_document -> temp_upload then /api/v1/resources
                    await ov.upload_document("kb-soc-runbooks", "vrf-doc.md", b"# Test KB Doc\nBody")
                    res_reqs = [r for r in seen_requests if r[1] == "/api/v1/resources"]
                    assert len(res_reqs) == 1, res_reqs
                    res_payload = json.loads(res_reqs[0][3].decode("utf-8"))
                    assert res_payload["path"] == "/tmp/ov_stage/vrf-doc.md", res_payload
                    assert res_payload["target"] == "viking://resources/kb-soc-runbooks/", res_payload

                    # find_l0 + overview_l1 + read_l2 + cross-KB 403
                    hits = await ov.find_l0("powershell", profile_name="incident-triage")
                    assert len(hits) == 1 and hits[0]["kb_id"] == "kb-soc-runbooks", hits
                    ov_l1 = await ov.overview_l1(
                        "viking://resources/kb-soc-runbooks/remote-sop.md", profile_name="incident-triage"
                    )
                    assert ov_l1["layer"] == "L1_overview" and "L1 Remote Overview" in ov_l1["overview"], ov_l1
                    ov_l2 = await ov.read_l2(
                        "viking://resources/kb-soc-runbooks/remote-sop.md", profile_name="incident-triage"
                    )
                    assert ov_l2["layer"] == "L2_detail" and "Full remote L2 content" in ov_l2["content"], ov_l2

                    forbidden_hit = False
                    try:
                        await ov.overview_l1(
                            "viking://resources/kb-biz-compliance/api.md", profile_name="incident-triage"
                        )
                    except PlatformApiError as exc:
                        forbidden_hit = exc.status_code == 403 and exc.code == ErrorCode.FORBIDDEN
                    assert forbidden_hit, "Expected 403 FORBIDDEN on cross-KB overview_l1"

                    # list_memories aligned with OpenVikingMemoryItem UI contract
                    mems = await ov.list_memories("incident-triage")
                    assert len(mems) == 1
                    for req_key in ("id", "viking_uri", "category", "summary", "source_conversation_id", "committed_at"):
                        assert req_key in mems[0] and mems[0][req_key], (req_key, mems[0])

                    # record_turn_memory auto-creates session on 404 and commits
                    await ov.record_turn_memory("incident-triage", "conv-vrf-99", "user ask", "assistant reply")
                    assert session_created is True
                    assert any(r[1] == "/api/v1/sessions/conv-vrf-99/commit" for r in seen_requests)

                    mem = await ov.prefetch_memories("incident-triage", "185.220.101.42")
                    assert "185.220.101.42" in mem, mem
                    find_req = next(r for r in seen_requests if r[1] == "/api/v1/search/find")
                    assert find_req[2].get("x-api-key") == "vrf-ov-key"
                    assert find_req[2].get("x-openviking-account") == "secops-tenant"
                    assert find_req[2].get("x-openviking-user") == "incident-triage"
            finally:
                await ov.close()
    return "verified L0/L1/L2 isolation, 2-step temp_upload, 404 session create, & memory schema"


async def b8_session_mcp_and_history_boundaries() -> str:
    with tempfile.TemporaryDirectory(prefix="vrf-mcp-hist-") as tmpdir:
        tmp_root = Path(tmpdir)
        tmp_settings = replace(
            storage_mod.bridge_settings,
            data_dir=tmp_root,
            profiles_dir=tmp_root / "profiles",
            openviking_dir=tmp_root / "openviking",
            db_path=tmp_root / "bridge.db",
        )
        with patch.object(storage_mod, "bridge_settings", tmp_settings):
            st = BridgeStorage()
            st.write_profile_env_secret("incident-triage", {"MCP_MCP_SIEM_RO_SECRET": "tok-vrf-secret"})
            with patch.object(bridge_main_mod, "storage", st):
                # With reachability check enabled, dummy *.internal host is safely skipped (no hang)
                safe_servers = _build_session_mcp_servers("incident-triage", check_reachable=True)
                assert [s["name"] for s in safe_servers] == ["openviking_kb"], safe_servers

                # With reachability check bypassed, HttpMcpServer wire schema + Bearer header are emitted
                full_servers = _build_session_mcp_servers("incident-triage", check_reachable=False)
                ext = next(s for s in full_servers if s["name"] == "mcp-siem-ro")
                assert ext["type"] == "http" and ext["url"] == "http://siem-mcp.internal:8091/mcp", ext
                assert ext["headers"] == [{"name": "Authorization", "value": "Bearer tok-vrf-secret"}], ext

            # Multi-turn history query skips tool_call rows and returns strictly seq < before_seq
            conv = st.create_conversation(
                user_id="vrf-user",
                profile="incident-triage",
                title="vrf-hist-conv",
                source_type="manual",
                source_id=None,
                initial_context=None,
            )
            cid = conv["id"]
            s1 = st.next_seq(cid)
            st.save_message({"id": "vrf-h1", "conversation_id": cid, "seq": s1, "role": "user", "event_type": "text", "content": "turn1-user"})
            s2 = st.next_seq(cid)
            st.save_message({"id": "vrf-h2", "conversation_id": cid, "seq": s2, "role": "assistant", "event_type": "tool_call", "tool_name": "kb_find", "status": "ok"})
            s3 = st.next_seq(cid)
            st.save_message({"id": "vrf-h3", "conversation_id": cid, "seq": s3, "role": "assistant", "event_type": "text", "content": "turn1-assistant"})
            s4 = st.next_seq(cid)
            st.save_message({"id": "vrf-h4", "conversation_id": cid, "seq": s4, "role": "user", "event_type": "text", "content": "turn2-user"})

            recent = st.get_recent_conversation_messages(cid, before_seq=s4, limit=6)
            assert [m["content"] for m in recent] == ["turn1-user", "turn1-assistant"], recent
    return "verified external HttpMcpServer Bearer schema, unreachable guard, & multi-turn history filter"


async def b9_storage_seed_secret_and_memory_isolation() -> str:
    with tempfile.TemporaryDirectory(prefix="vrf-stor-sec-") as tmpdir:
        tmp_root = Path(tmpdir)
        tmp_settings = replace(
            storage_mod.bridge_settings,
            data_dir=tmp_root,
            profiles_dir=tmp_root / "profiles",
            openviking_dir=tmp_root / "openviking",
            db_path=tmp_root / "bridge.db",
        )
        with patch.object(storage_mod, "bridge_settings", tmp_settings):
            st = BridgeStorage()
            # 1. Creating custom KB preserves all 3 default seed KBs in kv_state JSON
            kb = st.create_kb("vrf-kb-audit", "边界验证临时知识库", "vrf-admin")
            kbs = st.list_kbs()
            kb_ids = {k["id"] for k in kbs}
            assert kb["id"] in kb_ids
            assert {"kb-soc-runbooks", "kb-sec-products", "kb-biz-compliance"}.issubset(kb_ids), kb_ids

            # 2. write_profile_env_secret enforces 0600 permissions & .gitignore excludes .env
            st.write_profile_env_secret("incident-triage", {"OPENAI_API_KEY": "sk-vrf-secret-0001"})
            env_path = st.profile_dir("incident-triage") / ".env"
            assert env_path.exists()
            mode = stat.S_IMODE(env_path.stat().st_mode)
            assert mode == 0o600, oct(mode)
            gitignore_text = (st.profiles_dir / ".gitignore").read_text(encoding="utf-8")
            assert ".env" in gitignore_text, gitignore_text

            # 3. delete_profile_memory deletes only targeted memory ID
            before = st.list_profile_memories("incident-triage")
            assert len(before) >= 2
            target_id = before[0]["id"]
            st.delete_profile_memory("incident-triage", target_id)
            after = st.list_profile_memories("incident-triage")
            assert all(m["id"] != target_id for m in after) and len(after) == len(before) - 1
    return "verified seed KB preservation, 0600 .env & gitignore guard, & targeted memory deletion"


async def b10_openviking_unreachable_graceful_degradation() -> str:
    def _failing_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/health", "/ready"):
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(502, json={"error": "bad gateway"})

    remote_settings = replace(
        ov_client_mod.bridge_settings,
        openviking_url="http://openviking:1933",
        openviking_api_key="vrf-key",
    )
    mock_http = httpx.AsyncClient(
        base_url="http://openviking:1933",
        transport=httpx.MockTransport(_failing_handler),
    )
    with tempfile.TemporaryDirectory(prefix="vrf-ov-deg-") as tmpdir:
        tmp_root = Path(tmpdir)
        tmp_settings = replace(
            storage_mod.bridge_settings,
            data_dir=tmp_root,
            profiles_dir=tmp_root / "profiles",
            openviking_dir=tmp_root / "openviking",
            db_path=tmp_root / "bridge.db",
        )
        with patch.object(storage_mod, "bridge_settings", tmp_settings):
            st = BridgeStorage()
            ov = OpenVikingClient()
            ov._client = mock_http
            try:
                with (
                    patch.object(ov_client_mod, "bridge_settings", remote_settings),
                    patch.object(ov_client_mod, "storage", st),
                ):
                    h = await ov.health()
                    assert h["mode"] == "remote" and h["status"] == "unreachable", h

                    # Must gracefully degrade to local embedded BridgeStorage on remote failure
                    l0 = await ov.find_l0("powershell", profile_name="incident-triage")
                    assert len(l0) >= 1 and l0[0]["kb_id"] == "kb-soc-runbooks", l0

                    l1 = await ov.overview_l1(l0[0]["viking_uri"], profile_name="incident-triage")
                    assert l1["layer"] == "L1_overview", l1

                    l2 = await ov.read_l2(l0[0]["viking_uri"], profile_name="incident-triage")
                    assert l2["layer"] == "L2_detail", l2

                    mems = await ov.list_memories("incident-triage")
                    assert len(mems) >= 1 and all("viking_uri" in m for m in mems), mems

                    prefetched = await ov.prefetch_memories("incident-triage", "prod-app-07")
                    assert "prod-app-07" in prefetched, prefetched

                    # Post-turn memory commit must also swallow remote HTTP errors cleanly
                    await ov.record_turn_memory(
                        "incident-triage", "conv-vrf-502", "user ask", "assistant reply"
                    )
            finally:
                await ov.close()

            # Embedded mode: prefetch_memories falls back to local memories & record_turn_memory safely no-ops
            ov_local = OpenVikingClient()
            local_settings = replace(ov_client_mod.bridge_settings, openviking_url="")
            with (
                patch.object(ov_client_mod, "bridge_settings", local_settings),
                patch.object(ov_client_mod, "storage", st),
            ):
                await ov_local.record_turn_memory(
                    "biz-consult",
                    "conv-vrf-local",
                    "检查对外 API 脱敏规范",
                    "需开启 mTLS 与响应字段脱敏。",
                )
                local_pref = await ov_local.prefetch_memories("biz-consult", "mTLS")
                assert "mTLS" in local_pref, local_pref
    return "verified remote unreachable fallback across health/L0/L1/L2/memories/prefetch/commit"


async def b11_container_parity_and_runtime_invariants() -> str:
    root = Path(__file__).resolve().parent.parent
    amd64_lines = (root / "docker-compose.amd64.yml").read_text(encoding="utf-8").splitlines()
    arm64_lines = (root / "docker-compose.arm64.yml").read_text(encoding="utf-8").splitlines()
    assert len(amd64_lines) == len(arm64_lines), (
        f"Compose line count drift: amd64={len(amd64_lines)} arm64={len(arm64_lines)}"
    )
    diffs = [
        (i + 1, a.strip(), b.strip())
        for i, (a, b) in enumerate(zip(amd64_lines, arm64_lines))
        if a != b
    ]
    for lineno, a, b in diffs:
        allowed_platform_diff = ("linux/amd64" in a and "linux/arm64" in b) or lineno <= 3
        assert allowed_platform_diff, f"Non-platform Compose drift at line {lineno}: {a!r} vs {b!r}"

    # Verify hermes --yolo acp arg order (never hermes acp --yolo)
    for compose_text in ("\n".join(amd64_lines), "\n".join(arm64_lines)):
        assert "hermes --yolo acp" in compose_text
        assert "hermes acp --yolo" not in compose_text

    # Verify bridge/acp_client.py strips PYTHONPATH for real hermes subprocesses
    acp_src = (root / "bridge" / "acp_client.py").read_text(encoding="utf-8")
    assert 'env.pop("PYTHONPATH", None)' in acp_src

    # Verify .pydeps has 0 symlinks
    pydeps_dir = root / ".pydeps"
    if pydeps_dir.exists():
        symlinks = [p for p in pydeps_dir.rglob("*") if p.is_symlink()]
        assert not symlinks, f".pydeps contains symlinks: {symlinks[:3]}"
    return f"verified AMD64/ARM64 Compose parity ({len(diffs)} platform-only diffs), CLI arg order, & PYTHONPATH isolation"


async def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Hermes SecOps v1.2 High-Risk Boundary Suite (L4-lite)")
    parser.add_argument("--report-json", default="", help="Optional path to write JSON evidence")
    args = parser.parse_args(argv)

    cases: List[tuple[str, str, Callable[[], Coroutine[Any, Any, str]]]] = [
        ("L4-B1", "ACP 进程池 LRU 驱逐优先回收空闲 on_demand 且保护 resident", b1_lru_eviction_protects_resident),
        ("L4-B2", "ACP 进程池全忙/常驻达上限返回 503 POOL_EXHAUSTED", b2_pool_exhausted_returns_503),
        ("L4-B3", "pending_recycle 等待活动会话与任务归零后自动重启", b3_pending_recycle_drains_before_restart),
        ("L4-B4", "已停用 Profile 拒绝拉起并返回 503 AGENT_UNAVAILABLE", b4_disabled_profile_rejected),
        ("L4-B5", "单次任务结构化输出 JSON/Fence/必填字段/类型边界校验", b5_structured_output_schema_boundaries),
        ("L4-B6", "SQLite 游标 seq 严格单调与断线 after_seq 无漏无重补帧", b6_ws_after_seq_monotonic_replay),
        ("L4-B7", "Option C OpenViking MCP 知识库越权隔离与远端 HTTP 契约校验", b7_openviking_mcp_isolation_and_remote_http),
        ("L4-B8", "Per-Profile 外接 MCP 注入格式校验与多轮历史上下文裁剪", b8_session_mcp_and_history_boundaries),
        ("L4-B9", "知识库种子保护、0600 凭据隔离与定向记忆删除校验", b9_storage_seed_secret_and_memory_isolation),
        ("L4-B10", "OpenViking 远端不可达时 L0/L1/L2/记忆优雅降级校验", b10_openviking_unreachable_graceful_degradation),
        ("L4-B11", "AMD64/ARM64 容器编排一致性与 Hermes 运行时红线校验", b11_container_parity_and_runtime_invariants),
    ]

    results: List[BoundaryResult] = []
    print(f"=== Running {len(cases)} High-Risk Boundary Checks (L4-lite) ===")
    for cid, title, fn in cases:
        t0 = time.perf_counter()
        try:
            detail = await fn()
            ms = int((time.perf_counter() - t0) * 1000)
            results.append(BoundaryResult(cid, title, True, ms, detail=detail))
            print(f"  [PASS] {cid} ({ms}ms) - {title} | {detail}")
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            err = f"{type(exc).__name__}: {exc}"
            results.append(BoundaryResult(cid, title, False, ms, error=err))
            print(f"  [FAIL] {cid} ({ms}ms) - {title} | {err}")

    passed = sum(1 for r in results if r.passed)
    failed = len(results) - passed
    print(f"\n=== L4-LITE SUMMARY: {passed}/{len(results)} PASSED, {failed} FAILED ===")

    if args.report_json:
        Path(args.report_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_json).write_text(
            json.dumps(
                {
                    "assumptions": ASSUMPTIONS,
                    "passed": passed,
                    "failed": failed,
                    "cases": [r.__dict__ for r in results],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
