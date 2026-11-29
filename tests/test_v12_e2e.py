"""
Hermes SecOps v1.2 Full-Stack Automated Verification Test Suite.

Validates the live end-to-end stack:
  Express Proxy (3000) -> FastAPI Platform Backend (18080, BRIDGE_MODE=remote)
  -> Standalone Agent-Bridge (19000) -> Real trimmed `hermes --yolo acp`
  -> Local Fake OpenAI LLM (18999) + Real Git Snapshots + SQLite Persistence.

Usage:
  PYTHONPATH=/app/applet/.pydeps:. python3 tests/test_v12_e2e.py
"""

import argparse
import asyncio
import json
import os
import re
import socket
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Coroutine, List, Optional

import httpx
import websockets

BASE_URL = os.getenv("TEST_BASE_URL", "http://127.0.0.1:3000")
WS_BASE_URL = BASE_URL.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
BRIDGE_URL = os.getenv("TEST_BRIDGE_URL", "http://127.0.0.1:19000")
BRIDGE_DATA_DIR = Path(os.getenv("BRIDGE_DATA_DIR", "/app/applet/.runtime_data/bridge"))


@dataclass
class CaseResult:
    case_id: str
    suite: str
    title: str
    passed: bool
    duration_ms: int
    detail: str = ""
    error: str = ""


class TestRunner:
    def __init__(self) -> None:
        self.results: List[CaseResult] = []
        self.ctx: dict[str, Any] = {}

    async def run_case(
        self,
        case_id: str,
        suite: str,
        title: str,
        fn: Callable[[httpx.AsyncClient], Coroutine[Any, Any, str]],
        client: httpx.AsyncClient,
    ) -> None:
        t0 = time.perf_counter()
        try:
            detail = await fn(client)
            ms = int((time.perf_counter() - t0) * 1000)
            self.results.append(CaseResult(case_id, suite, title, True, ms, detail=detail or "OK"))
            print(f"  [PASS] {case_id} ({ms}ms) - {title} | {detail}")
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            err_msg = f"{type(exc).__name__}: {exc}"
            self.results.append(CaseResult(case_id, suite, title, False, ms, error=err_msg))
            print(f"  [FAIL] {case_id} ({ms}ms) - {title} | {err_msg}")


runner = TestRunner()


# ==================== Suite A: Health & RBAC ====================


async def tc_a1_health(client: httpx.AsyncClient) -> str:
    r = await client.get("/api/health")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["version"] == "1.2.0", data
    assert data["bridge_mode"] == "remote", data
    async with httpx.AsyncClient(base_url=BRIDGE_URL, timeout=10.0) as bc:
        bh = (await bc.get("/bridge/health")).json()
        assert bh["status"] == "ok", bh
        runner.ctx["acp_mode"] = bh["acp_mode"]
    return f"bridge_mode={data['bridge_mode']}, acp_mode={bh['acp_mode']}"


async def tc_a2_me(client: httpx.AsyncClient) -> str:
    r = await client.get("/api/v1/me")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["user"]["role"] == "platform_admin", data
    assert data["max_upload_mb"] == 50, data
    return f"user={data['user']['user_id']}, role={data['user']['role']}"


async def tc_a3_rbac(client: httpx.AsyncClient) -> str:
    # readonly cannot mutate profile or provider
    r1 = await client.patch(
        "/api/v1/profiles/biz-consult",
        headers={"X-Dev-Role": "readonly"},
        json={"description": "should fail"},
    )
    assert r1.status_code == 403 and r1.json()["code"] == "FORBIDDEN", (r1.status_code, r1.text)

    r2 = await client.post(
        "/api/v1/providers/apply",
        headers={"X-Dev-Role": "agent_admin", "X-Dev-Allowed-Profiles": "biz-consult"},
        json={"provider_id": "prov-internal-gateway", "api_key": "", "target_profiles": ["biz-consult"]},
    )
    assert r2.status_code == 403 and r2.json()["code"] == "FORBIDDEN", (r2.status_code, r2.text)

    # agent_admin allowed only biz-consult -> forbidden on incident-triage
    r3 = await client.patch(
        "/api/v1/profiles/incident-triage",
        headers={"X-Dev-Role": "agent_admin", "X-Dev-Allowed-Profiles": "biz-consult"},
        json={"description": "cross-profile forbidden"},
    )
    assert r3.status_code == 403, (r3.status_code, r3.text)

    # agent_admin allowed biz-consult -> succeeds on biz-consult
    orig = (await client.get("/api/v1/profiles/biz-consult")).json()["profile"]["description"]
    r4 = await client.patch(
        "/api/v1/profiles/biz-consult",
        headers={"X-Dev-Role": "agent_admin", "X-Dev-Allowed-Profiles": "biz-consult"},
        json={"description": orig},
    )
    assert r4.status_code == 200, (r4.status_code, r4.text)
    return "readonly=403, agent_admin cross-profile=403, allowed=200"


async def tc_a4_bridge_token(client: httpx.AsyncClient) -> str:
    async with httpx.AsyncClient(base_url=BRIDGE_URL, timeout=10.0) as bc:
        r_missing = await bc.get("/api/v1/profiles")
        assert r_missing.status_code == 401, (r_missing.status_code, r_missing.text)
        r_wrong = await bc.get("/api/v1/profiles", headers={"X-Bridge-Token": "wrong-token"})
        assert r_wrong.status_code == 401, (r_wrong.status_code, r_wrong.text)
    return "missing/wrong X-Bridge-Token rejected with 401"


# ==================== Suite B: Profiles (1 Agent = 1 Profile) ====================


async def tc_b1_seed_profiles(client: httpx.AsyncClient) -> str:
    r = await client.get("/api/v1/profiles")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    names = [p["name"] for p in items]
    assert names[:3] == ["incident-triage", "sec-product-ops", "biz-consult"], names
    by_name = {p["name"]: p for p in items}
    assert by_name["incident-triage"]["tier"] == "resident"
    assert by_name["sec-product-ops"]["tier"] == "on_demand"
    assert by_name["biz-consult"]["tier"] == "on_demand"
    # Verify no lightweight agent mode fields remain
    assert all("mode" not in p for p in items)
    return f"3 finalized profiles verified: {names[:3]}"


async def tc_b2_create_and_slug_guard(client: httpx.AsyncClient) -> str:
    # Path traversal slug must be rejected
    bad = await client.post(
        "/api/v1/profiles",
        json={"name": "../evil-path", "display_name": "Bad"},
    )
    assert bad.status_code == 400 and bad.json()["code"] == "BAD_REQUEST", (bad.status_code, bad.text)

    slug = f"vrf-prof-{int(time.time()) % 100000}"
    r = await client.post(
        "/api/v1/profiles",
        json={
            "name": slug,
            "display_name": "vrf-临时研判助手",
            "description": "自动化测试临时 Profile",
            "tier": "on_demand",
            "task_concurrency_limit": 2,
        },
    )
    assert r.status_code == 200, r.text
    runner.ctx["qa_profile"] = slug
    pdir = BRIDGE_DATA_DIR / "profiles" / slug
    assert (pdir / "AGENTS.md").exists() and (pdir / "config.yaml").exists()
    return f"traversal=400, created={slug} with AGENTS.md & config.yaml"


async def tc_b3_update_prompts(client: httpx.AsyncClient) -> str:
    slug = runner.ctx["qa_profile"]
    marker = "# QA Custom Agents Instructions\n- Verify disk persistence.\n"
    r = await client.put(
        f"/api/v1/profiles/{slug}/prompts",
        json={"agents_md": marker, "soul_md": "# QA Soul\nStrict readonly."},
    )
    assert r.status_code == 200, r.text
    on_disk = (BRIDGE_DATA_DIR / "profiles" / slug / "AGENTS.md").read_text(encoding="utf-8")
    assert on_disk == marker, on_disk
    return f"AGENTS.md/SOUL.md persisted on disk for {slug}"


async def tc_b4_high_risk_tool_audit(client: httpx.AsyncClient) -> str:
    slug = runner.ctx["qa_profile"]
    r = await client.patch(
        f"/api/v1/profiles/{slug}",
        json={"enabled_toolsets": ["openviking_search", "terminal"]},
    )
    assert r.status_code == 200, r.text
    audits = (await client.get("/api/v1/audit/management")).json()["items"]
    matched = [a for a in audits if a["profile"] == slug and a["high_risk"] is True]
    assert matched, f"Expected high_risk mgmt_audit for {slug}"
    return f"high_risk mgmt_audit recorded ({matched[0]['id']})"


async def tc_b5_restart_and_delete_profile(client: httpx.AsyncClient) -> str:
    slug = runner.ctx["qa_profile"]
    rr = await client.post(f"/api/v1/profiles/{slug}/restart")
    assert rr.status_code == 200, rr.text
    rt = rr.json()["profile"]["runtime"]
    assert rt["status"] == "running" and rt["pid"] is not None, rt

    dr = await client.delete(f"/api/v1/profiles/{slug}")
    assert dr.status_code == 200, dr.text
    check = await client.get(f"/api/v1/profiles/{slug}")
    assert check.status_code == 404, check.status_code
    return f"restarted PID={rt['pid']} then cleanly deleted {slug}"


# ==================== Suite C: Conversations, Deep-Link & WS Streaming ====================


async def tc_c1_deeplink_conversation(client: httpx.AsyncClient) -> str:
    r = await client.post(
        "/api/v1/conversations",
        json={
            "profile": "incident-triage",
            "source_type": "alert",
            "source_id": "vrf-ALERT-2026-888",
        },
    )
    assert r.status_code == 200, r.text
    conv = r.json()["conversation"]
    assert conv["source_type"] == "alert" and conv["source_id"] == "vrf-ALERT-2026-888"
    assert conv["last_seq"] == 1
    msgs = (await client.get(f"/api/v1/conversations/{conv['id']}/messages?after_seq=0")).json()["items"]
    assert len(msgs) == 1 and "vrf-ALERT-2026-888" in (msgs[0]["content"] or "")
    runner.ctx["qa_conv_id"] = conv["id"]
    return f"conv={conv['id']} prefilled alert context (seq=1)"


async def tc_c2_ws_streaming_real_acp(client: httpx.AsyncClient) -> str:
    conv_id = runner.ctx["qa_conv_id"]
    # Wait for resident incident-triage if still warming up
    for _ in range(40):
        procs = (await client.get("/api/v1/runtime/processes")).json()["items"]
        it = next(p for p in procs if p["profile"] == "incident-triage")
        if it["status"] == "running":
            break
        await asyncio.sleep(0.5)

    uri = f"{WS_BASE_URL}/ws/v1/conversations/{conv_id}?after_seq=1"
    deltas: List[str] = []
    seqs: List[int] = []
    async with websockets.connect(uri, open_timeout=10) as ws:
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        assert ready["type"] == "status" and ready["state"] == "ready", ready

        await ws.send(json.dumps({"type": "ping"}))
        pong = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        assert pong["type"] == "pong", pong

        await ws.send(json.dumps({"type": "send_message", "text": "请研判主机 10.20.14.88 异常外联"}))
        while True:
            ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=60))
            if "seq" in ev:
                seqs.append(ev["seq"])
            if ev["type"] == "text_delta":
                deltas.append(ev["delta"])
            elif ev["type"] == "error":
                raise AssertionError(f"WS returned error frame: {ev}")
            elif ev["type"] == "turn_end":
                break

    full_text = "".join(deltas)
    assert len(full_text) > 20, f"Empty streamed text: {full_text!r}"
    # Verify monotonic seq
    assert all(seqs[i] <= seqs[i + 1] for i in range(len(seqs) - 1)), seqs
    # Verify SQLite persistence matches
    hist = (await client.get(f"/api/v1/conversations/{conv_id}/messages?after_seq=0")).json()
    assert len(hist["items"]) >= 3, hist
    runner.ctx["qa_conv_last_seq"] = hist["last_seq"]
    return f"streamed {len(deltas)} chunks ({len(full_text)} chars), persisted last_seq={hist['last_seq']}"


async def tc_c3_ws_after_seq_replay(client: httpx.AsyncClient) -> str:
    conv_id = runner.ctx["qa_conv_id"]
    uri = f"{WS_BASE_URL}/ws/v1/conversations/{conv_id}?after_seq=1"
    replayed_seqs: List[int] = []
    async with websockets.connect(uri, open_timeout=10) as ws:
        while True:
            ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            if ev["type"] == "status" and ev.get("state") == "ready":
                break
            replayed_seqs.append(ev["seq"])
    assert len(replayed_seqs) >= 1, "Expected replayed assistant message(s) for seq > 1"
    assert all(s > 1 for s in replayed_seqs), replayed_seqs
    return f"replayed seqs={replayed_seqs} (all > after_seq=1)"


async def tc_c4_ondemand_cold_start(client: httpx.AsyncClient) -> str:
    r = await client.post(
        "/api/v1/conversations",
        json={"profile": "sec-product-ops", "title": "vrf-按需冷启验证"},
    )
    assert r.status_code == 200, r.text
    conv_id = r.json()["conversation"]["id"]
    runner.ctx["qa_ondemand_conv_id"] = conv_id

    uri = f"{WS_BASE_URL}/ws/v1/conversations/{conv_id}?after_seq=0"
    saw_starting = False
    deltas: List[str] = []
    async with websockets.connect(uri, open_timeout=10) as ws:
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        assert ready["state"] == "ready"
        await ws.send(json.dumps({"type": "send_message", "text": "核查 WAF 942100 误报规则"}))
        while True:
            ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=60))
            if ev["type"] == "status" and ev.get("state") == "agent_starting":
                saw_starting = True
            elif ev["type"] == "text_delta":
                deltas.append(ev["delta"])
            elif ev["type"] == "error":
                raise AssertionError(f"Cold-start WS error: {ev}")
            elif ev["type"] == "turn_end":
                break

    assert len("".join(deltas)) > 15
    procs = (await client.get("/api/v1/runtime/processes")).json()["items"]
    ops = next(p for p in procs if p["profile"] == "sec-product-ops")
    assert ops["status"] == "running" and ops["pid"] is not None, ops
    return f"saw_agent_starting={saw_starting}, sec-product-ops PID={ops['pid']}, RSS={ops['memory_rss_mb']}MB"


async def tc_c5_archive_conversations(client: httpx.AsyncClient) -> str:
    for key in ("qa_conv_id", "qa_ondemand_conv_id"):
        cid = runner.ctx.get(key)
        if cid:
            ar = await client.patch(f"/api/v1/conversations/{cid}/archive")
            assert ar.status_code == 200 and ar.json()["conversation"]["archived"] is True
    active_ids = [c["id"] for c in (await client.get("/api/v1/conversations?include_archived=false")).json()["items"]]
    assert runner.ctx["qa_conv_id"] not in active_ids
    all_ids = [c["id"] for c in (await client.get("/api/v1/conversations?include_archived=true")).json()["items"]]
    assert runner.ctx["qa_conv_id"] in all_ids
    return "archived sessions hidden from active list and visible with include_archived=true"


# ==================== Suite D: Shared Skills & Mirror Sync ====================


async def tc_d1_d2_shared_skills_sync(client: httpx.AsyncClient) -> str:
    shared = (await client.get("/api/v1/skills/shared")).json()["items"]
    machine = (await client.get("/api/v1/skills/machine")).json()["items"]
    assert len(shared) >= 3 and len(machine) >= 2

    sk_name = f"vrf-skill-{int(time.time()) % 100000}"
    cr = await client.post(
        f"/api/v1/skills/shared/{sk_name}",
        json={
            "title": "QA 测试技能",
            "category": "事件研判",
            "description": "自动化测试共享技能",
            "allowed_tools": ["openviking_search"],
            "tags": ["qa"],
            "content": "# QA Skill v1\nInitial content.\n",
        },
    )
    assert cr.status_code == 200, cr.text

    ur = await client.put(
        f"/api/v1/skills/shared/{sk_name}",
        json={
            "title": "QA 测试技能 v2",
            "category": "事件研判",
            "description": "已更新",
            "allowed_tools": ["openviking_search"],
            "tags": ["qa", "v2"],
            "content": "# QA Skill v2\nUpdated content.\n",
        },
    )
    assert ur.status_code == 200, ur.text

    # Bind to biz-consult & sync mirror
    orig_skills = (await client.get("/api/v1/profiles/biz-consult")).json()["profile"]["shared_skills"]
    await client.patch(
        "/api/v1/profiles/biz-consult",
        json={"shared_skills": [*orig_skills, sk_name]},
    )
    sr = await client.post("/api/v1/profiles/biz-consult/skills/sync")
    assert sr.status_code == 200, sr.text
    mirrored = BRIDGE_DATA_DIR / "profiles" / "biz-consult" / "skills" / f"shared-{sk_name}.md"
    assert mirrored.exists() and "QA Skill v2" in mirrored.read_text(encoding="utf-8")

    # Cleanup
    dr = await client.delete(f"/api/v1/skills/shared/{sk_name}")
    assert dr.status_code == 200, dr.text
    await client.post("/api/v1/profiles/biz-consult/skills/sync")
    assert not mirrored.exists()
    return f"created/updated/mirrored/cleaned shared skill {sk_name}"


# ==================== Suite E: Tools & Per-Profile MCP ====================


async def tc_e1_toolset_metadata(client: httpx.AsyncClient) -> str:
    items = (await client.get("/api/v1/toolsets/metadata")).json()["items"]
    term = next(t for t in items if t["id"] == "terminal")
    assert term["risk_level"] == "high" and term["is_default"] is False

    pr = await client.patch(
        "/api/v1/toolsets/metadata",
        json={"toolset_id": "http_readonly_query", "is_default": True},
    )
    assert pr.status_code == 200 and pr.json()["item"]["is_default"] is True
    # Restore
    await client.patch(
        "/api/v1/toolsets/metadata",
        json={"toolset_id": "http_readonly_query", "is_default": False},
    )
    return f"{len(items)} built-in toolsets metadata verified & toggled cleanly"


async def tc_e2_profile_mcp_lifecycle(client: httpx.AsyncClient) -> str:
    secret_plain = "qa-super-secret-token-9876"
    ar = await client.post(
        "/api/v1/profiles/incident-triage/mcp-servers",
        json={
            "name": "QA EDR 只读 MCP",
            "category": "终端安全",
            "transport": "http",
            "target": "http://edr-mcp.internal:8099/mcp",
            "secret": secret_plain,
            "tools": ["list_host_alerts", "get_process_tree"],
        },
    )
    assert ar.status_code == 200, ar.text
    srv = ar.json()["server"]
    # Secret must NEVER be echoed in plaintext
    assert secret_plain not in json.dumps(srv), srv
    assert srv["secret_configured"] is True and srv["secret_masked"].endswith("9876")

    tr = await client.post(f"/api/v1/profiles/incident-triage/mcp-servers/{srv['id']}/test")
    assert tr.status_code == 200 and tr.json()["ok"] is True

    cr = await client.post(
        "/api/v1/profiles/incident-triage/mcp-servers/copy",
        json={"mcp_id": srv["id"], "target_profiles": ["biz-consult"]},
    )
    assert cr.status_code == 200 and "biz-consult" in cr.json()["copied_to"]

    # Cleanup both profiles
    await client.delete(f"/api/v1/profiles/incident-triage/mcp-servers/{srv['id']}")
    biz_mcps = (await client.get("/api/v1/profiles/biz-consult/mcp-servers")).json()["items"]
    for m in biz_mcps:
        if m["name"] == "QA EDR 只读 MCP":
            await client.delete(f"/api/v1/profiles/biz-consult/mcp-servers/{m['id']}")
    return f"added (masked secret), tested, copied to biz-consult, cleaned up"


# ==================== Suite F: OpenViking KB & Per-Agent Memories ====================


async def tc_f1_kb_streaming_upload_recall(client: httpx.AsyncClient) -> str:
    kbs = (await client.get("/api/v1/knowledge-bases")).json()["items"]
    assert len(kbs) >= 3
    kb_id = next((k["id"] for k in kbs if k["id"] == "kb-soc-runbooks"), kbs[0]["id"])

    payload_bytes = b"# QA Zero-Day Playbook\nCheck PowerShell parent process and C2 beacons.\n" * 20
    up = await client.post(
        f"/api/v1/knowledge-bases/{kb_id}/documents",
        files={"file": ("vrf-zeroday-playbook.md", payload_bytes, "text/markdown")},
    )
    assert up.status_code == 200, (up.status_code, up.text)
    doc = up.json()["document"]
    assert doc["filename"] == "vrf-zeroday-playbook.md" and doc["status"] == "indexed"

    reidx = await client.post(f"/api/v1/knowledge-bases/{kb_id}/reindex")
    assert reidx.status_code == 200 and reidx.json()["ok"] is True

    rec = await client.post(
        "/api/v1/knowledge-bases/recall",
        json={"query": "zeroday playbook powershell", "profile": "incident-triage"},
    )
    assert rec.status_code == 200 and len(rec.json()["hits"]) >= 1
    assert any(h["filename"] == "vrf-zeroday-playbook.md" for h in rec.json()["hits"])

    await client.delete(f"/api/v1/knowledge-bases/{kb_id}/documents/{doc['id']}")
    return f"stream-uploaded {doc['id']}, reindexed, recalled hit, cleaned up"


async def tc_f2_agent_memories(client: httpx.AsyncClient) -> str:
    r = await client.get("/api/v1/profiles/incident-triage/memories")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["viking_uri"] == "viking://user/incident-triage/memories/"
    assert len(data["items"]) >= 1
    return f"uri={data['viking_uri']}, count={len(data['items'])}"


# ==================== Suite G: Single-Shot Tasks ====================


async def tc_g1_g2_task_idempotency_and_text(client: httpx.AsyncClient) -> str:
    idem = f"vrf-idem-text-{int(time.time())}"
    body = {
        "agent": "incident-triage",
        "input": "简述对核心主机异常外联的只读研判要点",
        "idempotency_key": idem,
        "timeout_sec": 60,
    }
    r1 = await client.post("/api/v1/tasks", json=body)
    assert r1.status_code == 202, (r1.status_code, r1.text)
    tid = r1.json()["task"]["task_id"]

    r2 = await client.post("/api/v1/tasks", json=body)
    assert r2.status_code == 200 and r2.json()["task"]["deduplicated"] is True
    assert r2.json()["task"]["task_id"] == tid

    final = None
    for _ in range(120):
        t = (await client.get(f"/api/v1/tasks/{tid}")).json()["task"]
        if t["status"] in ("succeeded", "failed", "cancelled"):
            final = t
            break
        await asyncio.sleep(0.5)
    assert final and final["status"] == "succeeded", final
    assert len(final["result_text"] or "") > 15
    return f"202->200 dedup ok, task={tid} succeeded ({len(final['result_text'])} chars)"


async def tc_g3_task_structured_json(client: httpx.AsyncClient) -> str:
    idem = f"vrf-idem-json-{int(time.time())}"
    body = {
        "agent": "incident-triage",
        "input": "对主机 10.20.14.88 异常外联 185.220.101.42 输出结构化研判结论",
        "idempotency_key": idem,
        "output_schema": {
            "type": "object",
            "required": ["verdict", "confidence", "summary"],
        },
        "timeout_sec": 60,
    }
    r = await client.post("/api/v1/tasks", json=body)
    assert r.status_code == 202, r.text
    tid = r.json()["task"]["task_id"]

    final = None
    for _ in range(120):
        t = (await client.get(f"/api/v1/tasks/{tid}")).json()["task"]
        if t["status"] in ("succeeded", "failed", "cancelled"):
            final = t
            break
        await asyncio.sleep(0.5)
    assert final and final["status"] == "succeeded", f"Expected succeeded with valid JSON, got: {final}"
    assert isinstance(final["result_json"], dict) and "verdict" in final["result_json"], final
    return f"structured task={tid} parsed JSON keys={list(final['result_json'].keys())}"


async def tc_g4_task_schema_parse_failed(client: httpx.AsyncClient) -> str:
    idem = f"vrf-idem-badjson-{int(time.time())}"
    body = {
        "agent": "incident-triage",
        "input": "[sim:bad_json] 请输出非 JSON 文本用于校验 SCHEMA_PARSE_FAILED",
        "idempotency_key": idem,
        "output_schema": {"type": "object", "required": ["verdict"]},
        "timeout_sec": 60,
    }
    r = await client.post("/api/v1/tasks", json=body)
    assert r.status_code == 202, r.text
    tid = r.json()["task"]["task_id"]

    final = None
    for _ in range(120):
        t = (await client.get(f"/api/v1/tasks/{tid}")).json()["task"]
        if t["status"] in ("succeeded", "failed", "cancelled"):
            final = t
            break
        await asyncio.sleep(0.5)
    assert final and final["status"] == "failed" and final["error_code"] == "SCHEMA_PARSE_FAILED", final
    return f"task={tid} accurately returned SCHEMA_PARSE_FAILED"


async def tc_g5_task_cancel(client: httpx.AsyncClient) -> str:
    idem = f"vrf-idem-cancel-{int(time.time())}"
    r = await client.post(
        "/api/v1/tasks",
        json={
            "agent": "biz-consult",
            "input": "测试任务取消流程",
            "idempotency_key": idem,
            "timeout_sec": 60,
        },
    )
    assert r.status_code == 202, r.text
    tid = r.json()["task"]["task_id"]
    cr = await client.post(f"/api/v1/tasks/{tid}/cancel")
    assert cr.status_code == 200 and cr.json()["task"]["status"] == "cancelled", cr.text
    return f"task={tid} cancelled cleanly"


async def tc_g6_task_ui_presets_schema(client: httpx.AsyncClient) -> str:
    ts = int(time.time())
    # Default 4-field TaskDebugView schema
    r1 = await client.post(
        "/api/v1/tasks",
        json={
            "agent": "incident-triage",
            "input": "研判主机 prod-app-07 外连 185.220.101.42:443 的高危 PowerShell 告警",
            "output_schema": {
                "type": "object",
                "required": ["verdict", "confidence", "iocs", "suggested_action"],
            },
            "idempotency_key": f"vrf-ui-default-{ts}",
            "timeout_sec": 60,
        },
    )
    assert r1.status_code == 202, r1.text
    t1_id = r1.json()["task"]["task_id"]
    t1 = None
    for _ in range(120):
        cur = (await client.get(f"/api/v1/tasks/{t1_id}")).json()["task"]
        if cur["status"] in ("succeeded", "failed", "cancelled"):
            t1 = cur
            break
        await asyncio.sleep(0.5)
    assert t1 and t1["status"] == "succeeded", t1
    assert {"verdict", "confidence", "iocs", "suggested_action"}.issubset(
        (t1["result_json"] or {}).keys()
    ), t1

    # UI preset [simulate_schema_error]
    r2 = await client.post(
        "/api/v1/tasks",
        json={
            "agent": "incident-triage",
            "input": "[simulate_schema_error] 测试任务调试台 Schema 失败预设",
            "output_schema": {"type": "object", "required": ["verdict"]},
            "idempotency_key": f"vrf-ui-serr-{ts}",
            "timeout_sec": 60,
        },
    )
    assert r2.status_code == 202, r2.text
    t2_id = r2.json()["task"]["task_id"]
    t2 = None
    for _ in range(120):
        cur = (await client.get(f"/api/v1/tasks/{t2_id}")).json()["task"]
        if cur["status"] in ("succeeded", "failed", "cancelled"):
            t2 = cur
            break
        await asyncio.sleep(0.5)
    assert t2 and t2["status"] == "failed" and t2["error_code"] == "SCHEMA_PARSE_FAILED", t2
    return f"default 4-field schema ok ({t1_id}) & [simulate_schema_error] -> SCHEMA_PARSE_FAILED ({t2_id})"


async def tc_g7_task_timeout_execution(client: httpx.AsyncClient) -> str:
    ts = int(time.time())
    r = await client.post(
        "/api/v1/tasks",
        json={
            "agent": "incident-triage",
            "input": "[simulate_timeout] 测试任务超时并自动触发 ACP session/cancel",
            "idempotency_key": f"vrf-ui-timeout-{ts}",
            "timeout_sec": 5,
        },
    )
    assert r.status_code == 202, r.text
    tid = r.json()["task"]["task_id"]
    final = None
    for _ in range(60):
        cur = (await client.get(f"/api/v1/tasks/{tid}")).json()["task"]
        if cur["status"] in ("succeeded", "failed", "cancelled"):
            final = cur
            break
        await asyncio.sleep(0.5)
    assert final and final["status"] == "failed" and final["error_code"] == "EXECUTION_TIMEOUT", final
    return f"task={tid} accurately timed out with EXECUTION_TIMEOUT"


# ==================== Suite H: Providers, Pool, Snapshots & Audits ====================


async def tc_h1_provider_write_only_secret(client: httpx.AsyncClient) -> str:
    secret_val = "sk-qa-writeonly-secret-4321"
    r = await client.post(
        "/api/v1/providers/apply",
        json={
            "provider_id": "prov-internal-gateway",
            "api_key": secret_val,
            "base_url": "http://127.0.0.1:18999/v1",
            "target_profiles": ["biz-consult"],
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert secret_val not in json.dumps(data), "Plaintext API key leaked in response!"
    assert data["provider"]["api_key_masked"].endswith("4321")

    env_file = BRIDGE_DATA_DIR / "profiles" / "biz-consult" / ".env"
    assert env_file.exists()
    mode = stat.S_IMODE(env_file.stat().st_mode)
    assert mode == 0o600, f"Expected 0600 on .env, got {oct(mode)}"
    # Verify .env is NOT tracked in Git
    tracked = subprocess.check_output(
        ["git", "ls-files"], cwd=str(BRIDGE_DATA_DIR / "profiles"), text=True
    )
    assert ".env" not in tracked, f".env leaked into git tracking: {tracked}"
    return "write-only secret masked, .env chmod 0600, excluded from git"


async def tc_h2_runtime_processes(client: httpx.AsyncClient) -> str:
    r = await client.get("/api/v1/runtime/processes")
    assert r.status_code == 200, r.text
    data = r.json()
    running = [p for p in data["items"] if p["status"] in ("running", "pending_recycle")]
    assert len(running) >= 1 and running[0]["pid"] and running[0]["memory_rss_mb"] > 0, data
    return f"running={len(running)}, sample={running[0]['profile']}(PID={running[0]['pid']}, RSS={running[0]['memory_rss_mb']}MB)"


async def tc_h3_git_snapshot_rollback(client: httpx.AsyncClient) -> str:
    snaps = (await client.get("/api/v1/snapshots")).json()["items"]
    assert len(snaps) >= 2
    target_sha = snaps[0]["id"]
    orig_desc = (await client.get("/api/v1/profiles/biz-consult")).json()["profile"]["description"]

    await client.patch(
        "/api/v1/profiles/biz-consult",
        json={"description": "QA 即将被 Git 回滚的临时描述"},
    )
    changed = (await client.get("/api/v1/profiles/biz-consult")).json()["profile"]["description"]
    assert changed == "QA 即将被 Git 回滚的临时描述"

    rb = await client.post(f"/api/v1/snapshots/{target_sha}/rollback")
    assert rb.status_code == 200 and rb.json()["ok"] is True, rb.text

    restored = (await client.get("/api/v1/profiles/biz-consult")).json()["profile"]["description"]
    assert restored == orig_desc, (restored, orig_desc)
    return f"rolled back to {target_sha} and restored profile config cleanly"


async def tc_h4_audits(client: httpx.AsyncClient) -> str:
    perms = (await client.get("/api/v1/audit/permissions")).json()["items"]
    mgmts = (await client.get("/api/v1/audit/management")).json()["items"]
    assert len(perms) >= 1 and len(mgmts) >= 3
    return f"permission_logs={len(perms)}, mgmt_audits={len(mgmts)}"


# ==================== Suite I: Frontend Entry ====================


async def tc_i1_frontend_html(client: httpx.AsyncClient) -> str:
    r = await client.get("/")
    assert r.status_code == 200, r.status_code
    assert '<div id="root"></div>' in r.text and "Hermes SecOps" in r.text, r.text[:300]

    entry = await client.get("/src/main.ts")
    assert entry.status_code == 200 and ('mount("#root")' in entry.text or "mount('#root')" in entry.text), (
        entry.status_code,
        entry.text[:240],
    )

    spa_route = await client.get("/agents", headers={"Accept": "text/html"})
    assert spa_route.status_code == 200 and '<div id="root"></div>' in spa_route.text, spa_route.status_code
    return f"GET / ({len(r.text)}B), /src/main.ts (200), SPA fallback /agents (200) verified"


async def tc_i2_preview_host_and_vite_crawl(client: httpx.AsyncClient) -> str:
    dev_host = "ais-dev-preview-check.asia-northeast1.run.app"
    pre_host = "ais-pre-preview-check.asia-northeast1.run.app"
    for h in (dev_host, pre_host):
        res = await client.get("/", headers={"Host": h})
        assert res.status_code == 200 and '<div id="root"></div>' in res.text, (h, res.status_code)

    headers = {"Host": dev_host, "Origin": f"https://{dev_host}", "Referer": f"https://{dev_host}/"}
    visited: set[str] = set()
    queue = ["/", "/src/main.ts"]
    import_re = re.compile(r'''(?:from|import)\s*["'](/[^"']+)["']|src=["'](/[^"']+)["']''')
    failures: List[tuple[str, int]] = []
    while queue:
        path = queue.pop(0)
        if path in visited:
            continue
        visited.add(path)
        res = await client.get(path, headers=headers)
        if res.status_code >= 400:
            failures.append((path, res.status_code))
        elif any(t in res.headers.get("content-type", "") for t in ("javascript", "html", "css")):
            for m in import_re.finditer(res.text):
                nxt = m.group(1) or m.group(2)
                if nxt and not nxt.startswith("//") and nxt not in visited:
                    queue.append(nxt)
    assert not failures, f"Vite asset failures under preview Host: {failures[:5]}"
    assert len(visited) >= 30, f"Too few crawled assets: {len(visited)}"
    return f"dev/pre Hosts allowed; crawled {len(visited)} Vite HTML/JS/CSS assets with 0 errors"


async def tc_i3_vite_client_ws_disabled(client: httpx.AsyncClient) -> str:
    h = "ais-dev-preview-check.asia-northeast1.run.app"
    r = await client.get("/@vite/client", headers={"Host": h})
    assert r.status_code == 200, r.status_code
    assert "transport.connect(createHMRHandler(handleMessage))" not in r.text, (
        "/@vite/client still invokes dead HMR WebSocket connect!"
    )
    assert "updateStyle" in r.text and "createHotContext" in r.text, (
        "/@vite/client missing required Vue/CSS runtime exports"
    )
    return "/@vite/client WS connect disabled; updateStyle/createHotContext exports intact"


async def tc_i4_proxy_headers_and_ws_404_guard(client: httpx.AsyncClient) -> str:
    h = "ais-dev-preview-check.asia-northeast1.run.app"
    # Hop-by-hop headers must be stripped cleanly without causing FastAPI/h11 400
    r = await client.get(
        "/api/v1/me",
        headers={
            "Host": h,
            "Origin": f"https://{h}",
            "Connection": "keep-alive",
            "TE": "trailers",
        },
    )
    assert r.status_code == 200, (r.status_code, r.text)

    # Unknown non-/ws/ WebSocket upgrade must immediately return 404 (not hang)
    def _probe_unknown_ws() -> str:
        with socket.create_connection(("127.0.0.1", 3000), timeout=3.0) as s:
            req = (
                "GET /not-a-ws-endpoint HTTP/1.1\r\n"
                f"Host: {h}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            )
            s.sendall(req.encode("ascii"))
            return s.recv(256).decode("latin1", errors="ignore")

    raw_resp = await asyncio.to_thread(_probe_unknown_ws)
    assert "404 Not Found" in raw_resp, f"Expected immediate 404 on unknown WS upgrade, got: {raw_resp!r}"
    return "hop-by-hop headers stripped (200) & unknown WS upgrade closed with 404"


async def tc_i5_all_seven_pages_zero_400_sweep(client: httpx.AsyncClient) -> str:
    h = "ais-dev-preview-check.asia-northeast1.run.app"
    headers = {"Host": h, "Origin": f"https://{h}", "Referer": f"https://{h}/"}
    endpoints = [
        "/api/v1/me",
        "/api/v1/agents?enabled=true",
        "/api/v1/conversations?include_archived=false",
        "/api/v1/conversations?include_archived=true",
        "/api/v1/profiles",
        "/api/v1/profiles/incident-triage/mcp-servers",
        "/api/v1/profiles/sec-product-ops/mcp-servers",
        "/api/v1/profiles/biz-consult/mcp-servers",
        "/api/v1/skills/shared",
        "/api/v1/skills/machine",
        "/api/v1/toolsets/metadata",
        "/api/v1/knowledge-bases",
        "/api/v1/profiles/incident-triage/memories",
        "/api/v1/profiles/sec-product-ops/memories",
        "/api/v1/profiles/biz-consult/memories",
        "/api/v1/tasks",
        "/api/v1/providers",
        "/api/v1/runtime/processes",
        "/api/v1/snapshots",
        "/api/v1/audit/permissions",
        "/api/v1/audit/management",
    ]
    bad: List[tuple[str, int]] = []
    for ep in endpoints:
        r = await client.get(ep, headers=headers)
        if r.status_code >= 400:
            bad.append((ep, r.status_code))
    assert not bad, f"Page read endpoints returned 4xx/5xx: {bad}"
    return f"all {len(endpoints)} read endpoints across 7 pages returned 200 (zero 400s)"


async def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Hermes SecOps v1.2 E2E Verification Suite")
    parser.add_argument(
        "--group",
        default="",
        help="Comma-separated core domain groups to run: auth,profile,chat,kb-skill,task,preview (default: all)",
    )
    parser.add_argument(
        "--report-json",
        default=os.getenv("TEST_REPORT_JSON", ""),
        help="Optional path to write structured JSON results",
    )
    args = parser.parse_args(argv)

    cases = [
        ("TC-A1", "auth", "系统健康与鉴权", "健康检查与远端 Bridge/Hermes 连通性", tc_a1_health),
        ("TC-A2", "auth", "系统健康与鉴权", "当前用户身份与上传配额查询", tc_a2_me),
        ("TC-A3", "auth", "系统健康与鉴权", "RBAC 角色与 Profile 越权拦截", tc_a3_rbac),
        ("TC-A4", "auth", "系统健康与鉴权", "Bridge 服务间令牌鉴权拦截", tc_a4_bridge_token),
        ("TC-B1", "profile", "Profile 生命周期", "初始三大固化 Profile 与无轻量智能体验证", tc_b1_seed_profiles),
        ("TC-B2", "profile", "Profile 生命周期", "新建 Profile 与路径穿越 Slug 防护", tc_b2_create_and_slug_guard),
        ("TC-B3", "profile", "Profile 生命周期", "AGENTS.md / SOUL.md 在线编辑落盘", tc_b3_update_prompts),
        ("TC-B4", "profile", "Profile 生命周期", "高危工具授予触发高危管理审计", tc_b4_high_risk_tool_audit),
        ("TC-B5", "profile", "Profile 生命周期", "Profile 立即重启生效与删除清理", tc_b5_restart_and_delete_profile),
        ("TC-C1", "chat", "对话与 WS 透传", "告警深链创建会话并预填上下文", tc_c1_deeplink_conversation),
        ("TC-C2", "chat", "对话与 WS 透传", "真实 Hermes ACP 1:1 WS 流式对话与落盘", tc_c2_ws_streaming_real_acp),
        ("TC-C3", "chat", "对话与 WS 透传", "断线重连 after_seq 游标精准补帧", tc_c3_ws_after_seq_replay),
        ("TC-C4", "chat", "对话与 WS 透传", "按需 Profile 冷启动 agent_starting 与拉起", tc_c4_ondemand_cold_start),
        ("TC-C5", "chat", "对话与 WS 透传", "会话归档与活跃列表过滤", tc_c5_archive_conversations),
        ("TC-D1", "kb-skill", "技能库与同步", "共享技能增改删与 Profile 镜像同步落盘", tc_d1_d2_shared_skills_sync),
        ("TC-E1", "kb-skill", "工具与 MCP", "全局内置工具风险等级与默认标记维护", tc_e1_toolset_metadata),
        ("TC-E2", "kb-skill", "工具与 MCP", "Profile 级 MCP 新增(只写脱敏)、测试与跨 Profile 复制", tc_e2_profile_mcp_lifecycle),
        ("TC-F1", "kb-skill", "知识库与记忆", "OpenViking 知识库流式上传、重索引与召回", tc_f1_kb_streaming_upload_recall),
        ("TC-F2", "kb-skill", "知识库与记忆", "每智能体 OpenViking 长期记忆隔离读取", tc_f2_agent_memories),
        ("TC-G1", "task", "单次任务调试台", "单次任务幂等去重(202->200)与真实 Hermes 执行", tc_g1_g2_task_idempotency_and_text),
        ("TC-G2", "task", "单次任务调试台", "带 output_schema 结构化 JSON 任务执行校验", tc_g3_task_structured_json),
        ("TC-G3", "task", "单次任务调试台", "非法结构化输出准确触发 SCHEMA_PARSE_FAILED", tc_g4_task_schema_parse_failed),
        ("TC-G4", "task", "单次任务调试台", "单次任务主动取消接口校验", tc_g5_task_cancel),
        ("TC-G5", "task", "单次任务调试台", "调试台默认 4 字段 Schema 与失败预设校验", tc_g6_task_ui_presets_schema),
        ("TC-G6", "task", "单次任务调试台", "任务超时自动触发 EXECUTION_TIMEOUT 与取消", tc_g7_task_timeout_execution),
        ("TC-H1", "profile", "运行时运维中心", "模型提供商只写凭据、0600 权限与 Git 忽略", tc_h1_provider_write_only_secret),
        ("TC-H2", "profile", "运行时运维中心", "ACP 进程池实时 PID 与内存 RSS 监控", tc_h2_runtime_processes),
        ("TC-H3", "profile", "运行时运维中心", "Git 配置快照生成与一键回滚还原", tc_h3_git_snapshot_rollback),
        ("TC-H4", "profile", "运行时运维中心", "YOLO 权限日志与管理变更审计可读", tc_h4_audits),
        ("TC-I1", "preview", "前端与预览网关", "前端首页路由与 SPA 挂载点可用性", tc_i1_frontend_html),
        ("TC-I2", "preview", "前端与预览网关", "Preview 域名 Host 放行与全量 Vite 模块无报错加载", tc_i2_preview_host_and_vite_crawl),
        ("TC-I3", "preview", "前端与预览网关", "/@vite/client 无死链 HMR WebSocket 建连校验", tc_i3_vite_client_ws_disabled),
        ("TC-I4", "preview", "前端与预览网关", "反代逐跳头剥离与非 /ws/ 升级 404 防挂起", tc_i4_proxy_headers_and_ws_404_guard),
        ("TC-I5", "preview", "前端与预览网关", "全部 7 个页面只读接口零 400 全量巡检", tc_i5_all_seven_pages_zero_400_sweep),
    ]

    selected_groups = {g.strip() for g in args.group.split(",") if g.strip()}
    valid_groups = {c[1] for c in cases}
    unknown = selected_groups - valid_groups
    if unknown:
        print(f"Unknown --group value(s): {sorted(unknown)}. Valid: {sorted(valid_groups)}", file=sys.stderr)
        return 2

    if selected_groups:
        cases = [c for c in cases if c[1] in selected_groups]

    scope_label = ",".join(sorted(selected_groups)) if selected_groups else "all"
    print(f"=== Running {len(cases)} E2E Test Cases (group={scope_label}) against {BASE_URL} ===")
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=60.0) as client:
        for cid, _group, suite, title, fn in cases:
            await runner.run_case(cid, suite, title, fn, client)

    passed = sum(1 for r in runner.results if r.passed)
    failed = len(runner.results) - passed
    print(f"\n=== SUMMARY: {passed}/{len(runner.results)} PASSED, {failed} FAILED ===")

    if args.report_json:
        Path(args.report_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_json).write_text(
            json.dumps([r.__dict__ for r in runner.results], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
