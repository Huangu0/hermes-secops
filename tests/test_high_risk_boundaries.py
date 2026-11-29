"""
Hermes SecOps v1.2 Lightweight High-Risk Boundary & State-Machine Tests (L4-lite).

Covers the 2 highest-risk state machines without heavy formal toolchains:
1. ACP Process Pool (`bridge.process_pool.AcpProcessPool`):
   - LRU eviction prefers oldest idle on-demand process and never evicts resident.
   - Raises 503 POOL_EXHAUSTED when cap is reached and all running slots are resident or busy.
   - `pending_recycle` drains active_sessions & active_tasks to 0 before restarting.
   - Disabled profiles are rejected with 503 AGENT_UNAVAILABLE.
2. Structured Output Schema & WS `after_seq` Cursor:
   - `_validate_structured_output` handles raw JSON, fenced JSON, wrong type, missing required keys, non-JSON prose.
   - Isolated SQLite `BridgeStorage` guarantees monotonic `seq` and lossless, duplicate-free `after_seq` replay.

Assumptions & Scope:
- Subprocess spawn/stop is mocked in-process via `_FakeAcpClient` so tests execute deterministically in <1s
  without disturbing live ACP processes on port 19000.
- SQLite cursor replay runs in a temporary directory that is automatically deleted on exit.

Usage:
  PYTHONPATH=/app/applet/.pydeps:. python3 tests/test_high_risk_boundaries.py [--report-json <path>]
"""

import argparse
import asyncio
import json
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, List, Optional
from unittest.mock import patch

from backend.errors import ErrorCode, PlatformApiError
import bridge.process_pool as pool_mod
import bridge.storage as storage_mod
from bridge.main import _validate_structured_output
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
