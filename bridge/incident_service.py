"""
Native Alert & Incident Hub Service (PRD v5.0).

Self-contained domain module operating on the shared `bridge.db` SQLite database
via parameterized SQL queries (ready to be split into an independent container
if production scale requires it).

Tables owned (5 independent tables, zero mutation of legacy tables):
  - `alerts`
  - `incidents`
  - `incident_artifacts`
  - `incident_timeline`
  - `incident_links`
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.errors import ErrorCode, raise_api_error
from bridge.ioc_extractor import extract_iocs, normalize_artifact_value

SEED_INCIDENTS: Tuple[str, ...] = (
    "seed-inc-powershell-c2",
    "seed-inc-waf-sqli",
)

SEED_ALERTS: Tuple[str, ...] = (
    "seed-alt-edr-ps-001",
    "seed-alt-siem-c2-002",
    "seed-alt-waf-sqli-003",
    "seed-alt-dns-tunnel-004",
)

VALID_SEVERITIES: Set[str] = {"critical", "high", "medium", "low"}
VALID_PRIORITIES: Set[str] = {"P0", "P1", "P2", "P3"}
VALID_CATEGORIES: Set[str] = {
    "intrusion",
    "malware",
    "c2",
    "web_attack",
    "data_exfil",
    "policy_violation",
    "other",
}
VALID_ALERT_SOURCES: Set[str] = {"siem", "edr", "waf", "ids", "webhook", "manual"}
VALID_ALERT_STATUSES: Set[str] = {"new", "acknowledged", "promoted", "suppressed"}
VALID_INCIDENT_STATUSES: Set[str] = {
    "open",
    "triaging",
    "containing",
    "resolved",
    "closed",
    "false_positive",
}
VALID_VERDICTS: Set[str] = {
    "pending",
    "true_positive",
    "false_positive",
    "benign_positive",
    "suspicious",
}
VALID_ARTIFACT_TYPES: Set[str] = {
    "ipv4",
    "ipv6",
    "domain",
    "url",
    "md5",
    "sha1",
    "sha256",
    "cve",
    "email",
    "hostname",
}
VALID_REPUTATIONS: Set[str] = {"unknown", "benign", "suspicious", "malicious"}
VALID_LINK_TYPES: Set[str] = {
    "conversation",
    "task",
    "swarm",
    "playbook_run",
    "approval",
    "kb_doc",
}

ALERT_TRANSITIONS: Dict[str, Set[str]] = {
    "new": {"acknowledged", "promoted", "suppressed"},
    "acknowledged": {"promoted", "suppressed"},
    "suppressed": {"new"},
    "promoted": set(),
}

INCIDENT_TRANSITIONS: Dict[str, Set[str]] = {
    "open": {"triaging", "containing", "false_positive", "closed"},
    "triaging": {"containing", "resolved", "false_positive", "closed"},
    "containing": {"resolved", "triaging", "closed"},
    "resolved": {"closed", "triaging"},
    "closed": {"triaging"},
    "false_positive": {"triaging"},
}

SEVERITY_TO_PRIORITY: Dict[str, str] = {
    "critical": "P0",
    "high": "P1",
    "medium": "P2",
    "low": "P3",
}

VERDICT_OUTPUT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["true_positive", "false_positive", "benign_positive", "suspicious"],
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "recommended_severity": {
            "type": "string",
            "enum": ["critical", "high", "medium", "low"],
        },
        "summary": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "recommended_actions": {"type": "array", "items": {"type": "string"}},
        "extracted_iocs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string"},
                    "value": {"type": "string"},
                    "reputation": {"type": "string"},
                },
            },
        },
    },
    "required": ["verdict", "confidence", "summary"],
}


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def compute_alert_fingerprint(
    source: str,
    rule_id: str,
    asset: str,
    src_ip: str,
    dst_ip: str,
    title: str = "",
) -> str:
    key = "|".join(
        [
            (source or "manual").strip().lower(),
            (rule_id or "").strip().lower(),
            (asset or "").strip().lower(),
            (src_ip or "").strip().lower(),
            (dst_ip or "").strip().lower(),
        ]
    )
    if key.replace("|", "") == (source or "manual").strip().lower():
        key = f"{key}|{(title or '').strip().lower()}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:24]


class IncidentService:
    """Self-contained Alert & Incident management engine backed by SQLite."""

    def __init__(self, storage_ref: Any) -> None:
        self._storage = storage_ref
        self.init_tables()
        self.seed_if_missing()

    def _conn(self) -> sqlite3.Connection:
        return self._storage._conn()

    def init_tables(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    id TEXT PRIMARY KEY,
                    external_id TEXT,
                    fingerprint TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    rule_id TEXT NOT NULL DEFAULT '',
                    rule_name TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    severity TEXT NOT NULL DEFAULT 'medium',
                    status TEXT NOT NULL DEFAULT 'new',
                    asset TEXT NOT NULL DEFAULT '',
                    src_ip TEXT NOT NULL DEFAULT '',
                    dst_ip TEXT NOT NULL DEFAULT '',
                    mitre_tactic TEXT NOT NULL DEFAULT '',
                    mitre_technique TEXT NOT NULL DEFAULT '',
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    incident_id TEXT,
                    raw_payload_json TEXT NOT NULL DEFAULT '{}',
                    extracted_iocs_json TEXT NOT NULL DEFAULT '[]',
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_alerts_status_sev
                    ON alerts (status, severity, last_seen_at DESC);
                CREATE INDEX IF NOT EXISTS idx_alerts_fingerprint
                    ON alerts (fingerprint);
                CREATE INDEX IF NOT EXISTS idx_alerts_incident_id
                    ON alerts (incident_id);

                CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'intrusion',
                    severity TEXT NOT NULL DEFAULT 'high',
                    status TEXT NOT NULL DEFAULT 'open',
                    priority TEXT NOT NULL DEFAULT 'P2',
                    source_type TEXT NOT NULL DEFAULT 'manual',
                    source_id TEXT,
                    dedup_key TEXT,
                    affected_assets_json TEXT NOT NULL DEFAULT '[]',
                    mitre_techniques_json TEXT NOT NULL DEFAULT '[]',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    assignee TEXT NOT NULL DEFAULT 'admin',
                    verdict TEXT NOT NULL DEFAULT 'pending',
                    verdict_confidence REAL,
                    verdict_json TEXT NOT NULL DEFAULT '{}',
                    resolution_summary TEXT NOT NULL DEFAULT '',
                    alert_count INTEGER NOT NULL DEFAULT 0,
                    ioc_count INTEGER NOT NULL DEFAULT 0,
                    last_timeline_seq INTEGER NOT NULL DEFAULT 0,
                    creator_id TEXT NOT NULL DEFAULT 'admin',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    resolved_at TEXT,
                    closed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_incidents_status_sev
                    ON incidents (status, severity, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_incidents_verdict
                    ON incidents (verdict, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_incidents_dedup_key
                    ON incidents (dedup_key);

                CREATE TABLE IF NOT EXISTS incident_artifacts (
                    id TEXT PRIMARY KEY,
                    incident_id TEXT NOT NULL,
                    artifact_type TEXT NOT NULL,
                    value TEXT NOT NULL,
                    normalized_value TEXT NOT NULL,
                    is_internal INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'auto_extracted',
                    reputation TEXT NOT NULL DEFAULT 'unknown',
                    enrichment_json TEXT NOT NULL DEFAULT '{}',
                    first_seen_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(incident_id, artifact_type, normalized_value)
                );
                CREATE INDEX IF NOT EXISTS idx_artifacts_norm_val
                    ON incident_artifacts (normalized_value);
                CREATE INDEX IF NOT EXISTS idx_artifacts_incident
                    ON incident_artifacts (incident_id);

                CREATE TABLE IF NOT EXISTS incident_timeline (
                    id TEXT PRIMARY KEY,
                    incident_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    actor_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_timeline_inc_seq
                    ON incident_timeline (incident_id, seq ASC);

                CREATE TABLE IF NOT EXISTS incident_links (
                    id TEXT PRIMARY KEY,
                    incident_id TEXT NOT NULL,
                    link_type TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    UNIQUE(incident_id, link_type, target_id)
                );
                CREATE INDEX IF NOT EXISTS idx_links_incident
                    ON incident_links (incident_id);
                CREATE INDEX IF NOT EXISTS idx_links_target
                    ON incident_links (link_type, target_id);
                """
            )

    def seed_if_missing(self) -> None:
        now = _now_iso()
        with self._conn() as conn:
            # 1. Seed incident: PowerShell C2
            inc1 = conn.execute(
                "SELECT id FROM incidents WHERE id = ?", ("seed-inc-powershell-c2",)
            ).fetchone()
            if not inc1:
                verdict_1 = {
                    "verdict": "true_positive",
                    "confidence": 0.94,
                    "recommended_severity": "critical",
                    "summary": (
                        "主机 prod-app-07.corp.local (10.20.14.88) 存在 w3wp.exe 拉起混淆 PowerShell "
                        "并持续外联境外高危 C2 地址 185.220.101.42:443 的完整攻击链，确认为真实入侵事件。"
                    ),
                    "evidence": [
                        "EDR 进程树命中 w3wp.exe -> powershell.exe -enc，父子进程异常",
                        "SIEM NetFlow 记录近 15 分钟向 185.220.101.42:443 建立 14 次心跳连接",
                        "边界威胁情报标记 185.220.101.42 为活跃 C2 节点（置信度 92/100）",
                    ],
                    "recommended_actions": [
                        "通过 DBOS 剧本在边界 WAF/防火墙封禁 185.220.101.42（需人工审批确认）",
                        "对 prod-app-07.corp.local 发起 EDR 网络隔离并留存内存镜像",
                        "核查同网段 10.20.14.0/24 横向移动痕迹",
                    ],
                    "source_type": "agent",
                    "source_id": "seed-triage-001",
                    "agent": "incident-triage",
                    "updated_at": now,
                }
                conn.execute(
                    """
                    INSERT INTO incidents (
                        id, title, summary, category, severity, status, priority,
                        source_type, source_id, dedup_key,
                        affected_assets_json, mitre_techniques_json, tags_json,
                        assignee, verdict, verdict_confidence, verdict_json,
                        resolution_summary, alert_count, ioc_count, last_timeline_seq,
                        creator_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "seed-inc-powershell-c2",
                        "核心业务主机 PowerShell 混淆执行并外联疑似 C2",
                        (
                            "EDR 与 SIEM 联合检出生产应用主机 prod-app-07.corp.local (10.20.14.88) "
                            "执行编码 PowerShell 并向 185.220.101.42:443 周期性回连，疑似 Webshell 落地后控守。"
                        ),
                        "c2",
                        "critical",
                        "triaging",
                        "P0",
                        "alert",
                        "seed-alt-edr-ps-001",
                        "prod-app-07.corp.local:c2",
                        json.dumps(["prod-app-07.corp.local", "10.20.14.88"], ensure_ascii=False),
                        json.dumps(["T1059.001", "T1071.001"], ensure_ascii=False),
                        json.dumps(["核心业务区", "C2外联", "EDR+SIEM关联"], ensure_ascii=False),
                        "admin",
                        "true_positive",
                        0.94,
                        json.dumps(verdict_1, ensure_ascii=False),
                        "",
                        2,
                        4,
                        3,
                        "system",
                        now,
                        now,
                    ),
                )
                seed_artifacts_1 = [
                    (
                        "seed-art-001",
                        "seed-inc-powershell-c2",
                        "ipv4",
                        "185.220.101.42",
                        "185.220.101.42",
                        0,
                        "auto_extracted",
                        "malicious",
                        json.dumps({"threat_score": 92, "tags": ["C2", "CobaltStrike"]}, ensure_ascii=False),
                    ),
                    (
                        "seed-art-002",
                        "seed-inc-powershell-c2",
                        "ipv4",
                        "10.20.14.88",
                        "10.20.14.88",
                        1,
                        "auto_extracted",
                        "suspicious",
                        json.dumps({"zone": "核心业务区", "owner": "订单交易组"}, ensure_ascii=False),
                    ),
                    (
                        "seed-art-003",
                        "seed-inc-powershell-c2",
                        "hostname",
                        "prod-app-07.corp.local",
                        "prod-app-07.corp.local",
                        1,
                        "auto_extracted",
                        "suspicious",
                        json.dumps({"os": "Linux/Windows Hybrid", "criticality": "Tier-0"}, ensure_ascii=False),
                    ),
                    (
                        "seed-art-004",
                        "seed-inc-powershell-c2",
                        "sha256",
                        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                        0,
                        "alert",
                        "malicious",
                        json.dumps({"sample": "stage2_loader.ps1"}, ensure_ascii=False),
                    ),
                ]
                for a in seed_artifacts_1:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO incident_artifacts (
                            id, incident_id, artifact_type, value, normalized_value,
                            is_internal, source, reputation, enrichment_json,
                            first_seen_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (*a, now, now),
                    )
                seed_tl_1 = [
                    (
                        "seed-tl-001",
                        "seed-inc-powershell-c2",
                        1,
                        "created",
                        "system",
                        "alert-engine",
                        "由高危 EDR 告警 seed-alt-edr-ps-001 自动升级创建事件",
                        json.dumps({"alert_id": "seed-alt-edr-ps-001"}, ensure_ascii=False),
                    ),
                    (
                        "seed-tl-002",
                        "seed-inc-powershell-c2",
                        2,
                        "alert_attached",
                        "system",
                        "alert-engine",
                        "归并关联 SIEM 告警 seed-alt-siem-c2-002（同资产外联 C2），自动提取 4 项 IOC",
                        json.dumps({"alert_id": "seed-alt-siem-c2-002", "ioc_count": 4}, ensure_ascii=False),
                    ),
                    (
                        "seed-tl-003",
                        "seed-inc-powershell-c2",
                        3,
                        "verdict_updated",
                        "agent",
                        "incident-triage",
                        "智能体 incident-triage 输出研判结论：确认真实威胁（置信度 94%），建议封禁 185.220.101.42",
                        json.dumps({"verdict": "true_positive", "confidence": 0.94}, ensure_ascii=False),
                    ),
                ]
                for tl in seed_tl_1:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO incident_timeline (
                            id, incident_id, seq, event_type, actor_type, actor_id,
                            summary, detail_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (*tl, now),
                    )

            # 2. Seed incident: WAF SQLi
            inc2 = conn.execute(
                "SELECT id FROM incidents WHERE id = ?", ("seed-inc-waf-sqli",)
            ).fetchone()
            if not inc2:
                conn.execute(
                    """
                    INSERT INTO incidents (
                        id, title, summary, category, severity, status, priority,
                        source_type, source_id, dedup_key,
                        affected_assets_json, mitre_techniques_json, tags_json,
                        assignee, verdict, verdict_confidence, verdict_json,
                        resolution_summary, alert_count, ioc_count, last_timeline_seq,
                        creator_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "seed-inc-waf-sqli",
                        "财务结算接口触发 WAF 942100 SQL 注入拦截核查",
                        (
                            "外网边界 WAF（华东一区）拦截针对 portal.corp.example 接口 /api/v2/settlement/export "
                            "的规则 942100 (SQLi) 请求，来源 IP 198.51.100.77，需核查属于外部攻击还是业务报文误报。"
                        ),
                        "web_attack",
                        "medium",
                        "open",
                        "P2",
                        "alert",
                        "seed-alt-waf-sqli-003",
                        "portal.corp.example:waf-942100",
                        json.dumps(["portal.corp.example"], ensure_ascii=False),
                        json.dumps(["T1190"], ensure_ascii=False),
                        json.dumps(["WAF误报核查", "财务接口"], ensure_ascii=False),
                        "admin",
                        "pending",
                        None,
                        "{}",
                        "",
                        1,
                        2,
                        1,
                        "system",
                        now,
                        now,
                    ),
                )
                seed_artifacts_2 = [
                    (
                        "seed-art-005",
                        "seed-inc-waf-sqli",
                        "ipv4",
                        "198.51.100.77",
                        "198.51.100.77",
                        0,
                        "auto_extracted",
                        "suspicious",
                        json.dumps({"waf_hits_1h": 18}, ensure_ascii=False),
                    ),
                    (
                        "seed-art-006",
                        "seed-inc-waf-sqli",
                        "domain",
                        "portal.corp.example",
                        "portal.corp.example",
                        0,
                        "auto_extracted",
                        "benign",
                        json.dumps({"asset_role": "对外结算门户"}, ensure_ascii=False),
                    ),
                ]
                for a in seed_artifacts_2:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO incident_artifacts (
                            id, incident_id, artifact_type, value, normalized_value,
                            is_internal, source, reputation, enrichment_json,
                            first_seen_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (*a, now, now),
                    )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO incident_timeline (
                        id, incident_id, seq, event_type, actor_type, actor_id,
                        summary, detail_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "seed-tl-004",
                        "seed-inc-waf-sqli",
                        1,
                        "created",
                        "system",
                        "alert-engine",
                        "由 WAF 拦截告警 seed-alt-waf-sqli-003 创建事件，等待安全运营研判",
                        json.dumps({"alert_id": "seed-alt-waf-sqli-003"}, ensure_ascii=False),
                        now,
                    ),
                )

            # 3. Seed alerts (4 total: 3 promoted + 1 new)
            seed_alerts = [
                (
                    "seed-alt-edr-ps-001",
                    "EDR-2026-90412",
                    compute_alert_fingerprint("edr", "EDR-PS-001", "prod-app-07.corp.local", "10.20.14.88", "185.220.101.42"),
                    "edr",
                    "EDR-PS-001",
                    "异常 PowerShell 编码执行",
                    "EDR 检测到 w3wp.exe 拉起编码 PowerShell 脚本",
                    "主机 prod-app-07.corp.local (10.20.14.88) 执行 powershell.exe -enc 混淆命令，疑似落盘 stage2_loader.ps1。",
                    "critical",
                    "promoted",
                    "prod-app-07.corp.local",
                    "10.20.14.88",
                    "185.220.101.42",
                    "TA0002 Execution",
                    "T1059.001",
                    3,
                    "seed-inc-powershell-c2",
                    json.dumps(
                        {
                            "host": "prod-app-07.corp.local",
                            "src_ip": "10.20.14.88",
                            "dst_ip": "185.220.101.42",
                            "parent_process": "w3wp.exe",
                            "command_line": "powershell.exe -NoP -W Hidden -enc JABj...",
                            "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                        },
                        ensure_ascii=False,
                    ),
                ),
                (
                    "seed-alt-siem-c2-002",
                    "SIEM-2026-77210",
                    compute_alert_fingerprint("siem", "SIEM-C2-019", "prod-app-07.corp.local", "10.20.14.88", "185.220.101.42"),
                    "siem",
                    "SIEM-C2-019",
                    "核心区主机周期性外联高危境外 IP",
                    "SIEM NetFlow 检出 prod-app-07 持续回连 185.220.101.42:443",
                    "近 15 分钟内建立 14 次周期性 HTTPS 心跳外联至 185.220.101.42，命中 C2 威胁情报库。",
                    "high",
                    "promoted",
                    "prod-app-07.corp.local",
                    "10.20.14.88",
                    "185.220.101.42",
                    "TA0011 Command and Control",
                    "T1071.001",
                    14,
                    "seed-inc-powershell-c2",
                    json.dumps(
                        {
                            "host": "prod-app-07.corp.local",
                            "src_ip": "10.20.14.88",
                            "dst_ip": "185.220.101.42",
                            "dst_port": 443,
                            "connections_15m": 14,
                        },
                        ensure_ascii=False,
                    ),
                ),
                (
                    "seed-alt-waf-sqli-003",
                    "WAF-2026-33108",
                    compute_alert_fingerprint("waf", "WAF-942100", "portal.corp.example", "198.51.100.77", ""),
                    "waf",
                    "WAF-942100",
                    "OWASP CRS 942100 SQL Injection",
                    "外网 WAF 拦截 /api/v2/settlement/export SQL 注入特征",
                    "来源 IP 198.51.100.77 访问 portal.corp.example 财务导出接口命中规则 942100，近 1 小时触发 18 次。",
                    "medium",
                    "promoted",
                    "portal.corp.example",
                    "198.51.100.77",
                    "",
                    "TA0001 Initial Access",
                    "T1190",
                    18,
                    "seed-inc-waf-sqli",
                    json.dumps(
                        {
                            "domain": "portal.corp.example",
                            "uri": "/api/v2/settlement/export",
                            "src_ip": "198.51.100.77",
                            "rule_id": "942100",
                        },
                        ensure_ascii=False,
                    ),
                ),
                (
                    "seed-alt-dns-tunnel-004",
                    "IDS-2026-55019",
                    compute_alert_fingerprint("ids", "IDS-DNS-042", "dev-jump-02.corp.local", "10.20.30.15", "203.0.113.99"),
                    "ids",
                    "IDS-DNS-042",
                    "疑似 DNS 隐蔽隧道高频 TXT 查询",
                    "跳板机 dev-jump-02 向异常域名 exfil-c2.evil-example.net 发起高频高熵 DNS 查询",
                    "10 分钟内向 hxxp://exfil-c2[.]evil-example[.]net 及解析器 203.0.113.99 发送 420 次超长子域名 TXT 请求，疑似数据外泄通道。",
                    "high",
                    "new",
                    "dev-jump-02.corp.local",
                    "10.20.30.15",
                    "203.0.113.99",
                    "TA0010 Exfiltration",
                    "T1048.003",
                    6,
                    None,
                    json.dumps(
                        {
                            "host": "dev-jump-02.corp.local",
                            "src_ip": "10.20.30.15",
                            "dst_ip": "203.0.113.99",
                            "queried_domain": "exfil-c2[.]evil-example[.]net",
                            "cve_ref": "CVE-2024-3094",
                            "query_count_10m": 420,
                        },
                        ensure_ascii=False,
                    ),
                ),
            ]
            for alt in seed_alerts:
                exists = conn.execute("SELECT id FROM alerts WHERE id = ?", (alt[0],)).fetchone()
                if exists:
                    continue
                iocs = extract_iocs(
                    {"title": alt[6], "description": alt[7], "payload": _safe_json_loads(alt[17], {})},
                    source="alert",
                )
                conn.execute(
                    """
                    INSERT INTO alerts (
                        id, external_id, fingerprint, source, rule_id, rule_name,
                        title, description, severity, status, asset, src_ip, dst_ip,
                        mitre_tactic, mitre_technique, hit_count, incident_id,
                        raw_payload_json, extracted_iocs_json,
                        first_seen_at, last_seen_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        *alt,
                        json.dumps(iocs, ensure_ascii=False),
                        now,
                        now,
                        now,
                        now,
                    ),
                )

    # ==================== Row Serializers ====================

    def _row_to_alert(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": str(row["id"]),
            "external_id": row["external_id"],
            "fingerprint": str(row["fingerprint"]),
            "source": str(row["source"]),
            "rule_id": str(row["rule_id"] or ""),
            "rule_name": str(row["rule_name"] or ""),
            "title": str(row["title"]),
            "description": str(row["description"] or ""),
            "severity": str(row["severity"]),
            "status": str(row["status"]),
            "asset": str(row["asset"] or ""),
            "src_ip": str(row["src_ip"] or ""),
            "dst_ip": str(row["dst_ip"] or ""),
            "mitre_tactic": str(row["mitre_tactic"] or ""),
            "mitre_technique": str(row["mitre_technique"] or ""),
            "hit_count": int(row["hit_count"] or 1),
            "incident_id": row["incident_id"],
            "raw_payload": _safe_json_loads(row["raw_payload_json"], {}),
            "extracted_iocs": _safe_json_loads(row["extracted_iocs_json"], []),
            "first_seen_at": str(row["first_seen_at"]),
            "last_seen_at": str(row["last_seen_at"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _row_to_incident(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": str(row["id"]),
            "title": str(row["title"]),
            "summary": str(row["summary"] or ""),
            "category": str(row["category"] or "intrusion"),
            "severity": str(row["severity"] or "high"),
            "status": str(row["status"] or "open"),
            "priority": str(row["priority"] or "P2"),
            "source_type": str(row["source_type"] or "manual"),
            "source_id": row["source_id"],
            "dedup_key": row["dedup_key"],
            "affected_assets": _safe_json_loads(row["affected_assets_json"], []),
            "mitre_techniques": _safe_json_loads(row["mitre_techniques_json"], []),
            "tags": _safe_json_loads(row["tags_json"], []),
            "assignee": str(row["assignee"] or "admin"),
            "verdict": str(row["verdict"] or "pending"),
            "verdict_confidence": row["verdict_confidence"],
            "verdict_detail": _safe_json_loads(row["verdict_json"], {}),
            "resolution_summary": str(row["resolution_summary"] or ""),
            "alert_count": int(row["alert_count"] or 0),
            "ioc_count": int(row["ioc_count"] or 0),
            "last_timeline_seq": int(row["last_timeline_seq"] or 0),
            "creator_id": str(row["creator_id"] or "admin"),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "resolved_at": row["resolved_at"],
            "closed_at": row["closed_at"],
        }

    def _row_to_artifact(self, row: sqlite3.Row, related_count: int = 0) -> Dict[str, Any]:
        return {
            "id": str(row["id"]),
            "incident_id": str(row["incident_id"]),
            "artifact_type": str(row["artifact_type"]),
            "value": str(row["value"]),
            "normalized_value": str(row["normalized_value"]),
            "is_internal": bool(row["is_internal"]),
            "source": str(row["source"] or "auto_extracted"),
            "reputation": str(row["reputation"] or "unknown"),
            "enrichment": _safe_json_loads(row["enrichment_json"], {}),
            "related_incident_count": related_count,
            "first_seen_at": str(row["first_seen_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _row_to_timeline(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": str(row["id"]),
            "incident_id": str(row["incident_id"]),
            "seq": int(row["seq"]),
            "event_type": str(row["event_type"]),
            "actor_type": str(row["actor_type"]),
            "actor_id": str(row["actor_id"]),
            "summary": str(row["summary"]),
            "detail": _safe_json_loads(row["detail_json"], {}),
            "created_at": str(row["created_at"]),
        }

    def _row_to_link(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": str(row["id"]),
            "incident_id": str(row["incident_id"]),
            "link_type": str(row["link_type"]),
            "target_id": str(row["target_id"]),
            "title": str(row["title"] or ""),
            "meta": _safe_json_loads(row["meta_json"], {}),
            "created_at": str(row["created_at"]),
        }

    # ==================== Internal Helpers ====================

    def _append_timeline(
        self,
        conn: sqlite3.Connection,
        incident_id: str,
        *,
        event_type: str,
        actor_type: str,
        actor_id: str,
        summary: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        row = conn.execute(
            "SELECT last_timeline_seq FROM incidents WHERE id = ?", (incident_id,)
        ).fetchone()
        next_seq = (int(row["last_timeline_seq"]) if row else 0) + 1
        now = _now_iso()
        tl_id = f"tl-{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO incident_timeline (
                id, incident_id, seq, event_type, actor_type, actor_id,
                summary, detail_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tl_id,
                incident_id,
                next_seq,
                event_type,
                actor_type,
                actor_id,
                summary[:600],
                json.dumps(detail or {}, ensure_ascii=False),
                now,
            ),
        )
        conn.execute(
            "UPDATE incidents SET last_timeline_seq = ?, updated_at = ? WHERE id = ?",
            (next_seq, now, incident_id),
        )
        return {
            "id": tl_id,
            "incident_id": incident_id,
            "seq": next_seq,
            "event_type": event_type,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "summary": summary[:600],
            "detail": detail or {},
            "created_at": now,
        }

    def _merge_artifacts_conn(
        self,
        conn: sqlite3.Connection,
        incident_id: str,
        artifacts: List[Dict[str, Any]],
    ) -> int:
        if not artifacts:
            return 0
        now = _now_iso()
        inserted = 0
        for item in artifacts:
            atype = str(item.get("artifact_type") or item.get("type") or "").strip().lower()
            raw_val = str(item.get("value") or "").strip()
            if not raw_val or atype not in VALID_ARTIFACT_TYPES:
                continue
            norm, detected_internal = normalize_artifact_value(atype, raw_val)
            is_internal = 1 if (item.get("is_internal") or detected_internal) else 0
            source = str(item.get("source") or "auto_extracted").strip() or "auto_extracted"
            reputation = str(item.get("reputation") or "unknown").strip().lower()
            if reputation not in VALID_REPUTATIONS:
                reputation = "unknown"
            enrichment = item.get("enrichment") if isinstance(item.get("enrichment"), dict) else {}

            existing = conn.execute(
                """
                SELECT id, reputation, enrichment_json FROM incident_artifacts
                WHERE incident_id = ? AND artifact_type = ? AND normalized_value = ?
                """,
                (incident_id, atype, norm),
            ).fetchone()
            if existing:
                # Upgrade reputation or merge enrichment if richer info provided
                new_rep = reputation if (reputation != "unknown") else str(existing["reputation"])
                old_enr = _safe_json_loads(existing["enrichment_json"], {})
                merged_enr = {**old_enr, **enrichment} if enrichment else old_enr
                if new_rep != existing["reputation"] or enrichment:
                    conn.execute(
                        """
                        UPDATE incident_artifacts
                        SET reputation = ?, enrichment_json = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (new_rep, json.dumps(merged_enr, ensure_ascii=False), now, existing["id"]),
                    )
            else:
                art_id = f"art-{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO incident_artifacts (
                        id, incident_id, artifact_type, value, normalized_value,
                        is_internal, source, reputation, enrichment_json,
                        first_seen_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        art_id,
                        incident_id,
                        atype,
                        raw_val[:500],
                        norm[:500],
                        is_internal,
                        source,
                        reputation,
                        json.dumps(enrichment, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                inserted += 1

        cnt_row = conn.execute(
            "SELECT COUNT(*) AS c FROM incident_artifacts WHERE incident_id = ?",
            (incident_id,),
        ).fetchone()
        conn.execute(
            "UPDATE incidents SET ioc_count = ?, updated_at = ? WHERE id = ?",
            (int(cnt_row["c"]) if cnt_row else 0, now, incident_id),
        )
        return inserted

    def _add_link_conn(
        self,
        conn: sqlite3.Connection,
        incident_id: str,
        *,
        link_type: str,
        target_id: str,
        title: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if link_type not in VALID_LINK_TYPES:
            raise_api_error(400, ErrorCode.BAD_REQUEST, f"不支持的关联类型 [{link_type}]")
        now = _now_iso()
        existing = conn.execute(
            "SELECT * FROM incident_links WHERE incident_id = ? AND link_type = ? AND target_id = ?",
            (incident_id, link_type, target_id),
        ).fetchone()
        if existing:
            if title or meta:
                merged_meta = {**_safe_json_loads(existing["meta_json"], {}), **(meta or {})}
                conn.execute(
                    "UPDATE incident_links SET title = ?, meta_json = ? WHERE id = ?",
                    (title or existing["title"], json.dumps(merged_meta, ensure_ascii=False), existing["id"]),
                )
                existing = conn.execute(
                    "SELECT * FROM incident_links WHERE id = ?", (existing["id"],)
                ).fetchone()
            return self._row_to_link(existing)

        lnk_id = f"lnk-{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO incident_links (
                id, incident_id, link_type, target_id, title, meta_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lnk_id,
                incident_id,
                link_type,
                target_id,
                (title or target_id)[:200],
                json.dumps(meta or {}, ensure_ascii=False),
                now,
            ),
        )
        row = conn.execute("SELECT * FROM incident_links WHERE id = ?", (lnk_id,)).fetchone()
        return self._row_to_link(row)

    def _get_pending_approvals_for_incident(
        self, conn: sqlite3.Connection, incident_id: str
    ) -> List[Dict[str, Any]]:
        rows = conn.execute(
            "SELECT target_id FROM incident_links WHERE incident_id = ? AND link_type = 'playbook_run'",
            (incident_id,),
        ).fetchall()
        run_ids = [str(r["target_id"]) for r in rows]
        if not run_ids:
            return []
        placeholders = ",".join("?" for _ in run_ids)
        apr_rows = conn.execute(
            f"SELECT * FROM playbook_approvals WHERE run_id IN ({placeholders}) ORDER BY created_at DESC",
            tuple(run_ids),
        ).fetchall()
        return [self._storage._row_to_playbook_approval(r) for r in apr_rows]

    # ==================== Alerts API ====================

    def list_alerts(
        self,
        *,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        source: Optional[str] = None,
        incident_id: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        clauses: List[str] = []
        params: List[Any] = []
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if severity and severity != "all":
            clauses.append("severity = ?")
            params.append(severity)
        if source and source != "all":
            clauses.append("source = ?")
            params.append(source)
        if incident_id:
            clauses.append("incident_id = ?")
            params.append(incident_id)
        if q:
            like = f"%{q.strip()}%"
            clauses.append("(title LIKE ? OR description LIKE ? OR asset LIKE ? OR src_ip LIKE ? OR dst_ip LIKE ? OR id LIKE ?)")
            params.extend([like, like, like, like, like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM alerts {where} ORDER BY last_seen_at DESC LIMIT ?",
                (*params, max(1, min(limit, 300))),
            ).fetchall()
            stats_rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM alerts GROUP BY status"
            ).fetchall()
        counts = {str(r["status"]): int(r["c"]) for r in stats_rows}
        return {
            "items": [self._row_to_alert(r) for r in rows],
            "summary": {
                "total": sum(counts.values()),
                "new": counts.get("new", 0),
                "acknowledged": counts.get("acknowledged", 0),
                "promoted": counts.get("promoted", 0),
                "suppressed": counts.get("suppressed", 0),
            },
        }

    def get_alert(self, alert_id: str) -> Dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
        if not row:
            raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到告警 [{alert_id}]")
        return self._row_to_alert(row)

    def ingest_alert(
        self,
        payload: Dict[str, Any],
        *,
        operator: str = "admin",
    ) -> Tuple[int, Dict[str, Any], bool, Optional[Dict[str, Any]]]:
        """
        Ingest an alert with fingerprint folding.
        Returns (http_status, alert_dict, folded_bool, auto_promoted_incident_or_None).
        """
        title = str(payload.get("title") or "").strip()
        if not title:
            raise_api_error(400, ErrorCode.BAD_REQUEST, "告警标题 title 不能为空")

        source = str(payload.get("source") or "manual").strip().lower()
        if source not in VALID_ALERT_SOURCES:
            source = "webhook"
        severity = str(payload.get("severity") or "medium").strip().lower()
        if severity not in VALID_SEVERITIES:
            raise_api_error(400, ErrorCode.BAD_REQUEST, f"不合法的告警级别 [{severity}]")

        rule_id = str(payload.get("rule_id") or "").strip()
        rule_name = str(payload.get("rule_name") or "").strip()
        description = str(payload.get("description") or "").strip()
        asset = str(payload.get("asset") or "").strip()
        src_ip = str(payload.get("src_ip") or "").strip()
        dst_ip = str(payload.get("dst_ip") or "").strip()
        mitre_tactic = str(payload.get("mitre_tactic") or "").strip()
        mitre_technique = str(payload.get("mitre_technique") or "").strip()
        external_id = str(payload.get("external_id") or "").strip() or None
        raw_payload = payload.get("raw_payload") if isinstance(payload.get("raw_payload"), dict) else {}
        auto_promote = bool(payload.get("auto_promote", False))
        custom_id = str(payload.get("id") or "").strip()

        fingerprint = str(payload.get("fingerprint") or "").strip() or compute_alert_fingerprint(
            source, rule_id, asset, src_ip, dst_ip, title
        )

        iocs = extract_iocs(
            {
                "title": title,
                "description": description,
                "asset": asset,
                "src_ip": src_ip,
                "dst_ip": dst_ip,
                "raw_payload": raw_payload,
            },
            source="alert",
        )
        now = _now_iso()

        with self._conn() as conn:
            # Check active alert with same fingerprint for folding
            existing = conn.execute(
                """
                SELECT * FROM alerts
                WHERE fingerprint = ? AND status IN ('new', 'acknowledged')
                ORDER BY last_seen_at DESC LIMIT 1
                """,
                (fingerprint,),
            ).fetchone()
            if existing:
                old_iocs = _safe_json_loads(existing["extracted_iocs_json"], [])
                seen_k = {(x.get("artifact_type"), x.get("normalized_value")) for x in old_iocs if isinstance(x, dict)}
                merged_iocs = list(old_iocs)
                for x in iocs:
                    k = (x["artifact_type"], x["normalized_value"])
                    if k not in seen_k:
                        seen_k.add(k)
                        merged_iocs.append(x)
                new_hits = int(existing["hit_count"] or 1) + 1
                sev_rank = {"low": 1, "medium": 2, "high": 3, "critical": 4}
                old_sev = str(existing["severity"] or "medium")
                merged_sev = severity if sev_rank.get(severity, 0) > sev_rank.get(old_sev, 0) else old_sev
                conn.execute(
                    """
                    UPDATE alerts
                    SET hit_count = ?, severity = ?, last_seen_at = ?, updated_at = ?, extracted_iocs_json = ?
                    WHERE id = ?
                    """,
                    (
                        new_hits,
                        merged_sev,
                        now,
                        now,
                        json.dumps(merged_iocs, ensure_ascii=False),
                        existing["id"],
                    ),
                )
                updated_row = conn.execute("SELECT * FROM alerts WHERE id = ?", (existing["id"],)).fetchone()
                alert_dict = self._row_to_alert(updated_row)
                promoted_inc = None
                if auto_promote and not alert_dict.get("incident_id"):
                    promoted_inc, alert_dict = self.promote_alert(alert_dict["id"], operator=operator)
                return 200, alert_dict, True, promoted_inc

            alert_id = custom_id or f"alt-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
            conn.execute(
                """
                INSERT INTO alerts (
                    id, external_id, fingerprint, source, rule_id, rule_name,
                    title, description, severity, status, asset, src_ip, dst_ip,
                    mitre_tactic, mitre_technique, hit_count, incident_id,
                    raw_payload_json, extracted_iocs_json,
                    first_seen_at, last_seen_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alert_id,
                    external_id,
                    fingerprint,
                    source,
                    rule_id,
                    rule_name,
                    title[:300],
                    description[:4000],
                    severity,
                    "new",
                    asset[:200],
                    src_ip[:120],
                    dst_ip[:120],
                    mitre_tactic[:120],
                    mitre_technique[:60],
                    1,
                    None,
                    json.dumps(raw_payload, ensure_ascii=False),
                    json.dumps(iocs, ensure_ascii=False),
                    now,
                    now,
                    now,
                    now,
                ),
            )
            created_row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
            alert_dict = self._row_to_alert(created_row)

        promoted_inc = None
        if auto_promote:
            promoted_inc, alert_dict = self.promote_alert(
                alert_dict["id"],
                dedup_key=str(payload.get("dedup_key") or "").strip() or None,
                operator=operator,
            )
        return 201, alert_dict, False, promoted_inc

    def update_alert(
        self,
        alert_id: str,
        *,
        status: Optional[str] = None,
        severity: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
            if not row:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到告警 [{alert_id}]")
            cur_status = str(row["status"])
            next_status = cur_status
            if status is not None and status != cur_status:
                if status not in VALID_ALERT_STATUSES:
                    raise_api_error(400, ErrorCode.BAD_REQUEST, f"不合法的告警状态 [{status}]")
                if status not in ALERT_TRANSITIONS.get(cur_status, set()):
                    raise_api_error(
                        400,
                        ErrorCode.BAD_REQUEST,
                        f"告警状态不支持从 [{cur_status}] 流转至 [{status}]",
                    )
                next_status = status

            next_sev = str(row["severity"])
            if severity is not None:
                if severity not in VALID_SEVERITIES:
                    raise_api_error(400, ErrorCode.BAD_REQUEST, f"不合法的告警级别 [{severity}]")
                next_sev = severity

            now = _now_iso()
            conn.execute(
                "UPDATE alerts SET status = ?, severity = ?, updated_at = ? WHERE id = ?",
                (next_status, next_sev, now, alert_id),
            )
            updated = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
        return self._row_to_alert(updated)

    def promote_alert(
        self,
        alert_id: str,
        *,
        target_incident_id: Optional[str] = None,
        title: Optional[str] = None,
        category: Optional[str] = None,
        dedup_key: Optional[str] = None,
        operator: str = "admin",
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Promote an alert into a new incident or merge into an existing incident."""
        now = _now_iso()
        with self._conn() as conn:
            alt_row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
            if not alt_row:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到告警 [{alert_id}]")
            alt = self._row_to_alert(alt_row)
            if alt["status"] == "promoted" and alt.get("incident_id"):
                raise_api_error(
                    409,
                    ErrorCode.CONFLICT,
                    f"告警 [{alert_id}] 已关联事件 [{alt['incident_id']}]，无需重复升级",
                )

            resolved_target_id = (target_incident_id or "").strip() or None
            if not resolved_target_id and dedup_key:
                match_inc = conn.execute(
                    """
                    SELECT id FROM incidents
                    WHERE dedup_key = ? AND status NOT IN ('closed', 'false_positive')
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (dedup_key,),
                ).fetchone()
                if match_inc:
                    resolved_target_id = str(match_inc["id"])

            if resolved_target_id:
                inc_row = conn.execute(
                    "SELECT * FROM incidents WHERE id = ?", (resolved_target_id,)
                ).fetchone()
                if not inc_row:
                    raise_api_error(404, ErrorCode.NOT_FOUND, f"目标事件 [{resolved_target_id}] 不存在")
                inc = self._row_to_incident(inc_row)
                assets = list(dict.fromkeys([*inc["affected_assets"], *([alt["asset"]] if alt["asset"] else []), *([alt["src_ip"]] if alt["src_ip"] else [])]))
                mitres = list(dict.fromkeys([*inc["mitre_techniques"], *([alt["mitre_technique"]] if alt["mitre_technique"] else [])]))
                conn.execute(
                    "UPDATE alerts SET status = 'promoted', incident_id = ?, updated_at = ? WHERE id = ?",
                    (resolved_target_id, now, alert_id),
                )
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS c FROM alerts WHERE incident_id = ?", (resolved_target_id,)
                ).fetchone()
                conn.execute(
                    """
                    UPDATE incidents
                    SET affected_assets_json = ?, mitre_techniques_json = ?, alert_count = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        json.dumps(assets, ensure_ascii=False),
                        json.dumps(mitres, ensure_ascii=False),
                        int(cnt_row["c"]) if cnt_row else inc["alert_count"] + 1,
                        now,
                        resolved_target_id,
                    ),
                )
                added_iocs = self._merge_artifacts_conn(conn, resolved_target_id, alt["extracted_iocs"])
                self._append_timeline(
                    conn,
                    resolved_target_id,
                    event_type="alert_attached",
                    actor_type="user",
                    actor_id=operator,
                    summary=f"归并告警 [{alert_id}]（{alt['title']}），新增 {added_iocs} 项 IOC",
                    detail={"alert_id": alert_id, "added_iocs": added_iocs},
                )
                final_inc_row = conn.execute("SELECT * FROM incidents WHERE id = ?", (resolved_target_id,)).fetchone()
                final_alt_row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
                return self._row_to_incident(final_inc_row), self._row_to_alert(final_alt_row)

            # Create a fresh incident from this alert
            inc_id = f"inc-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
            inc_title = (title or "").strip() or alt["title"]
            inc_cat = (category or "").strip().lower()
            if inc_cat not in VALID_CATEGORIES:
                if alt["source"] == "waf":
                    inc_cat = "web_attack"
                elif "c2" in inc_title.lower() or "隧道" in inc_title or "tunnel" in inc_title.lower():
                    inc_cat = "c2"
                else:
                    inc_cat = "intrusion"
            sev = alt["severity"]
            prio = SEVERITY_TO_PRIORITY.get(sev, "P2")
            assets = [x for x in dict.fromkeys([alt["asset"], alt["src_ip"]]) if x]
            mitres = [alt["mitre_technique"]] if alt["mitre_technique"] else []

            conn.execute(
                """
                INSERT INTO incidents (
                    id, title, summary, category, severity, status, priority,
                    source_type, source_id, dedup_key,
                    affected_assets_json, mitre_techniques_json, tags_json,
                    assignee, verdict, verdict_confidence, verdict_json,
                    resolution_summary, alert_count, ioc_count, last_timeline_seq,
                    creator_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    inc_id,
                    inc_title[:300],
                    alt["description"][:4000],
                    inc_cat,
                    sev,
                    "open",
                    prio,
                    "alert",
                    alert_id,
                    dedup_key,
                    json.dumps(assets, ensure_ascii=False),
                    json.dumps(mitres, ensure_ascii=False),
                    json.dumps([alt["source"].upper()], ensure_ascii=False),
                    operator,
                    "pending",
                    None,
                    "{}",
                    "",
                    1,
                    0,
                    0,
                    operator,
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE alerts SET status = 'promoted', incident_id = ?, updated_at = ? WHERE id = ?",
                (inc_id, now, alert_id),
            )
            added_iocs = self._merge_artifacts_conn(conn, inc_id, alt["extracted_iocs"])
            self._append_timeline(
                conn,
                inc_id,
                event_type="created",
                actor_type="user",
                actor_id=operator,
                summary=f"由告警 [{alert_id}] 升级创建安全事件，自动提取 {added_iocs} 项 IOC",
                detail={"alert_id": alert_id, "added_iocs": added_iocs},
            )
            final_inc_row = conn.execute("SELECT * FROM incidents WHERE id = ?", (inc_id,)).fetchone()
            final_alt_row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
            return self._row_to_incident(final_inc_row), self._row_to_alert(final_alt_row)

    # ==================== Incidents API ====================

    def list_incidents(
        self,
        *,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        verdict: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        clauses: List[str] = []
        params: List[Any] = []
        if status and status != "all":
            if status == "active":
                clauses.append("status NOT IN ('closed', 'false_positive')")
            else:
                clauses.append("status = ?")
                params.append(status)
        if severity and severity != "all":
            clauses.append("severity = ?")
            params.append(severity)
        if verdict and verdict != "all":
            clauses.append("verdict = ?")
            params.append(verdict)
        if q:
            like = f"%{q.strip()}%"
            clauses.append("(title LIKE ? OR summary LIKE ? OR id LIKE ? OR affected_assets_json LIKE ?)")
            params.extend([like, like, like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM incidents {where} ORDER BY updated_at DESC LIMIT ?",
                (*params, max(1, min(limit, 300))),
            ).fetchall()

            # Compute KPI summary
            open_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM incidents WHERE status NOT IN ('closed', 'false_positive')"
            ).fetchone()["c"]
            crit_high_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM incidents WHERE status NOT IN ('closed', 'false_positive') AND severity IN ('critical', 'high')"
            ).fetchone()["c"]
            new_alert_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM alerts WHERE status = 'new'"
            ).fetchone()["c"]

            # Pending approvals map per incident
            pending_apr_rows = conn.execute(
                """
                SELECT l.incident_id, COUNT(a.id) AS c
                FROM incident_links l
                JOIN playbook_approvals a ON a.run_id = l.target_id
                WHERE l.link_type = 'playbook_run' AND a.status = 'pending'
                GROUP BY l.incident_id
                """
            ).fetchall()
            pending_map = {str(r["incident_id"]): int(r["c"]) for r in pending_apr_rows}

        items: List[Dict[str, Any]] = []
        for r in rows:
            inc = self._row_to_incident(r)
            inc["pending_approval_count"] = pending_map.get(inc["id"], 0)
            items.append(inc)

        return {
            "items": items,
            "summary": {
                "total_open": int(open_cnt or 0),
                "critical_high": int(crit_high_cnt or 0),
                "pending_approvals": sum(pending_map.values()),
                "new_alerts": int(new_alert_cnt or 0),
            },
        }

    def create_incident(
        self,
        payload: Dict[str, Any],
        *,
        operator: str = "admin",
    ) -> Dict[str, Any]:
        title = str(payload.get("title") or "").strip()
        if not title:
            raise_api_error(400, ErrorCode.BAD_REQUEST, "事件标题 title 不能为空")
        summary = str(payload.get("summary") or "").strip()
        category = str(payload.get("category") or "intrusion").strip().lower()
        if category not in VALID_CATEGORIES:
            category = "other"
        severity = str(payload.get("severity") or "high").strip().lower()
        if severity not in VALID_SEVERITIES:
            raise_api_error(400, ErrorCode.BAD_REQUEST, f"不合法的事件级别 [{severity}]")
        priority = str(payload.get("priority") or SEVERITY_TO_PRIORITY.get(severity, "P2")).strip().upper()
        if priority not in VALID_PRIORITIES:
            priority = SEVERITY_TO_PRIORITY.get(severity, "P2")

        source_type = str(payload.get("source_type") or "manual").strip().lower()
        source_id = str(payload.get("source_id") or "").strip() or None
        dedup_key = str(payload.get("dedup_key") or "").strip() or None
        affected_assets = [str(x).strip() for x in (payload.get("affected_assets") or []) if str(x).strip()]
        mitre_techniques = [str(x).strip() for x in (payload.get("mitre_techniques") or []) if str(x).strip()]
        tags = [str(x).strip() for x in (payload.get("tags") or []) if str(x).strip()]
        assignee = str(payload.get("assignee") or operator or "admin").strip()
        custom_id = str(payload.get("id") or "").strip()
        inc_id = custom_id or f"inc-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
        now = _now_iso()

        auto_iocs = extract_iocs(
            {
                "title": title,
                "summary": summary,
                "affected_assets": affected_assets,
                "raw_text": payload.get("raw_text") or "",
            },
            source="auto_extracted",
        )
        manual_iocs = payload.get("artifacts") if isinstance(payload.get("artifacts"), list) else []

        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO incidents (
                    id, title, summary, category, severity, status, priority,
                    source_type, source_id, dedup_key,
                    affected_assets_json, mitre_techniques_json, tags_json,
                    assignee, verdict, verdict_confidence, verdict_json,
                    resolution_summary, alert_count, ioc_count, last_timeline_seq,
                    creator_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    inc_id,
                    title[:300],
                    summary[:8000],
                    category,
                    severity,
                    "open",
                    priority,
                    source_type,
                    source_id,
                    dedup_key,
                    json.dumps(affected_assets, ensure_ascii=False),
                    json.dumps(mitre_techniques, ensure_ascii=False),
                    json.dumps(tags, ensure_ascii=False),
                    assignee,
                    "pending",
                    None,
                    "{}",
                    "",
                    0,
                    0,
                    0,
                    operator,
                    now,
                    now,
                ),
            )
            added_iocs = self._merge_artifacts_conn(conn, inc_id, [*auto_iocs, *manual_iocs])
            if source_type in VALID_LINK_TYPES and source_id:
                self._add_link_conn(
                    conn,
                    inc_id,
                    link_type=source_type,
                    target_id=source_id,
                    title=f"来源 {source_type}: {source_id}",
                    meta={"origin": True},
                )
            self._append_timeline(
                conn,
                inc_id,
                event_type="created",
                actor_type="user",
                actor_id=operator,
                summary=f"创建安全事件（来源：{source_type}），自动提取 {added_iocs} 项 IOC",
                detail={"source_type": source_type, "source_id": source_id, "added_iocs": added_iocs},
            )
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (inc_id,)).fetchone()
        return self._row_to_incident(row)

    def get_incident_detail(self, incident_id: str) -> Dict[str, Any]:
        with self._conn() as conn:
            inc_row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if not inc_row:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到安全事件 [{incident_id}]")

            alert_rows = conn.execute(
                "SELECT * FROM alerts WHERE incident_id = ? ORDER BY last_seen_at DESC",
                (incident_id,),
            ).fetchall()
            art_rows = conn.execute(
                "SELECT * FROM incident_artifacts WHERE incident_id = ? ORDER BY is_internal ASC, updated_at DESC",
                (incident_id,),
            ).fetchall()
            # Cross-incident correlation count per normalized_value
            norm_vals = list({str(r["normalized_value"]) for r in art_rows})
            rel_counts: Dict[str, int] = {}
            if norm_vals:
                placeholders = ",".join("?" for _ in norm_vals)
                cnt_rows = conn.execute(
                    f"""
                    SELECT normalized_value, COUNT(DISTINCT incident_id) AS c
                    FROM incident_artifacts
                    WHERE normalized_value IN ({placeholders}) AND incident_id != ?
                    GROUP BY normalized_value
                    """,
                    (*norm_vals, incident_id),
                ).fetchall()
                rel_counts = {str(r["normalized_value"]): int(r["c"]) for r in cnt_rows}

            tl_rows = conn.execute(
                "SELECT * FROM incident_timeline WHERE incident_id = ? ORDER BY seq ASC",
                (incident_id,),
            ).fetchall()
            link_rows = conn.execute(
                "SELECT * FROM incident_links WHERE incident_id = ? ORDER BY created_at DESC",
                (incident_id,),
            ).fetchall()
            approvals = self._get_pending_approvals_for_incident(conn, incident_id)

        inc = self._row_to_incident(inc_row)
        inc["pending_approval_count"] = sum(1 for a in approvals if a.get("status") == "pending")
        return {
            "incident": inc,
            "alerts": [self._row_to_alert(r) for r in alert_rows],
            "artifacts": [
                self._row_to_artifact(r, related_count=rel_counts.get(str(r["normalized_value"]), 0))
                for r in art_rows
            ],
            "timeline": [self._row_to_timeline(r) for r in tl_rows],
            "links": [self._row_to_link(r) for r in link_rows],
            "approvals": approvals,
        }

    def update_incident(
        self,
        incident_id: str,
        patch: Dict[str, Any],
        *,
        operator: str = "admin",
    ) -> Dict[str, Any]:
        now = _now_iso()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if not row:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到安全事件 [{incident_id}]")
            inc = self._row_to_incident(row)

            updates: Dict[str, Any] = {}
            tl_events: List[Tuple[str, str, Dict[str, Any]]] = []

            if "status" in patch and patch["status"] is not None:
                next_status = str(patch["status"]).strip().lower()
                if next_status not in VALID_INCIDENT_STATUSES:
                    raise_api_error(400, ErrorCode.BAD_REQUEST, f"不合法的事件状态 [{next_status}]")
                cur_status = inc["status"]
                if next_status != cur_status:
                    allowed = INCIDENT_TRANSITIONS.get(cur_status, set())
                    if next_status not in allowed:
                        raise_api_error(
                            400,
                            ErrorCode.BAD_REQUEST,
                            f"事件状态不允许从 [{cur_status}] 直接流转至 [{next_status}]",
                        )
                    updates["status"] = next_status
                    if next_status == "resolved":
                        updates["resolved_at"] = now
                    elif next_status in ("closed", "false_positive"):
                        updates["closed_at"] = now
                    elif next_status == "triaging" and cur_status in ("closed", "false_positive", "resolved"):
                        updates["closed_at"] = None
                    tl_events.append(
                        (
                            "status_changed",
                            f"事件状态从 {cur_status} 流转至 {next_status}",
                            {"from": cur_status, "to": next_status},
                        )
                    )

            if "severity" in patch and patch["severity"] is not None:
                next_sev = str(patch["severity"]).strip().lower()
                if next_sev not in VALID_SEVERITIES:
                    raise_api_error(400, ErrorCode.BAD_REQUEST, f"不合法的事件级别 [{next_sev}]")
                if next_sev != inc["severity"]:
                    updates["severity"] = next_sev
                    if "priority" not in patch:
                        updates["priority"] = SEVERITY_TO_PRIORITY.get(next_sev, inc["priority"])
                    tl_events.append(
                        (
                            "severity_changed",
                            f"事件级别调整：{inc['severity']} → {next_sev}",
                            {"from": inc["severity"], "to": next_sev},
                        )
                    )

            if "priority" in patch and patch["priority"] is not None:
                prio = str(patch["priority"]).strip().upper()
                if prio in VALID_PRIORITIES:
                    updates["priority"] = prio

            if "category" in patch and patch["category"] is not None:
                cat = str(patch["category"]).strip().lower()
                if cat in VALID_CATEGORIES:
                    updates["category"] = cat

            for text_col in ("title", "summary", "assignee", "resolution_summary"):
                if text_col in patch and patch[text_col] is not None:
                    updates[text_col] = str(patch[text_col]).strip()

            if "tags" in patch and isinstance(patch["tags"], list):
                updates["tags_json"] = json.dumps(
                    [str(x).strip() for x in patch["tags"] if str(x).strip()], ensure_ascii=False
                )
            if "affected_assets" in patch and isinstance(patch["affected_assets"], list):
                updates["affected_assets_json"] = json.dumps(
                    [str(x).strip() for x in patch["affected_assets"] if str(x).strip()], ensure_ascii=False
                )

            if updates:
                updates["updated_at"] = now
                set_clause = ", ".join(f"{col} = ?" for col in updates.keys())
                conn.execute(
                    f"UPDATE incidents SET {set_clause} WHERE id = ?",
                    (*updates.values(), incident_id),
                )

            for ev_type, ev_summary, ev_detail in tl_events:
                self._append_timeline(
                    conn,
                    incident_id,
                    event_type=ev_type,
                    actor_type="user",
                    actor_id=operator,
                    summary=ev_summary,
                    detail=ev_detail,
                )

            # Extract any new IOCs if summary or resolution_summary changed
            extra_text = " ".join(
                [str(patch.get("summary") or ""), str(patch.get("resolution_summary") or "")]
            ).strip()
            if extra_text:
                new_iocs = extract_iocs(extra_text, source="auto_extracted")
                self._merge_artifacts_conn(conn, incident_id, new_iocs)

            updated_row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return self._row_to_incident(updated_row)

    def add_comment(
        self,
        incident_id: str,
        *,
        content: str,
        operator: str = "admin",
        actor_type: str = "user",
        event_type: str = "comment",
    ) -> Dict[str, Any]:
        body = (content or "").strip()
        if not body:
            raise_api_error(400, ErrorCode.BAD_REQUEST, "评论内容不能为空")
        with self._conn() as conn:
            exists = conn.execute("SELECT id FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if not exists:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到安全事件 [{incident_id}]")
            extracted = extract_iocs(body, source="auto_extracted")
            added = self._merge_artifacts_conn(conn, incident_id, extracted)
            tl = self._append_timeline(
                conn,
                incident_id,
                event_type=event_type,
                actor_type=actor_type,
                actor_id=operator,
                summary=body,
                detail={"extracted_iocs_added": added},
            )
        return {"timeline_entry": tl, "extracted_iocs_added": added}

    def upsert_artifacts(
        self,
        incident_id: str,
        artifacts: List[Dict[str, Any]],
        *,
        operator: str = "admin",
        actor_type: str = "user",
    ) -> Dict[str, Any]:
        with self._conn() as conn:
            exists = conn.execute("SELECT id FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if not exists:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到安全事件 [{incident_id}]")
            added = self._merge_artifacts_conn(conn, incident_id, artifacts)
            if artifacts:
                self._append_timeline(
                    conn,
                    incident_id,
                    event_type="ioc_extracted",
                    actor_type=actor_type,
                    actor_id=operator,
                    summary=f"更新/补充 {len(artifacts)} 项 IOC 证据（新增 {added} 项）",
                    detail={"submitted": len(artifacts), "added": added},
                )
            art_rows = conn.execute(
                "SELECT * FROM incident_artifacts WHERE incident_id = ? ORDER BY is_internal ASC, updated_at DESC",
                (incident_id,),
            ).fetchall()
        return {"added": added, "items": [self._row_to_artifact(r) for r in art_rows]}

    def update_verdict(
        self,
        incident_id: str,
        verdict_payload: Dict[str, Any],
        *,
        operator: str = "incident-triage",
        actor_type: str = "agent",
    ) -> Dict[str, Any]:
        verdict_val = str(verdict_payload.get("verdict") or "").strip().lower()
        if verdict_val not in VALID_VERDICTS:
            raise_api_error(400, ErrorCode.BAD_REQUEST, f"不合法的研判结论 [{verdict_val}]")
        summary = str(verdict_payload.get("summary") or "").strip()
        if not summary:
            raise_api_error(400, ErrorCode.BAD_REQUEST, "研判摘要 summary 不能为空")

        confidence_raw = verdict_payload.get("confidence")
        confidence: Optional[float] = None
        if confidence_raw is not None:
            try:
                confidence = max(0.0, min(1.0, float(confidence_raw)))
            except Exception:
                confidence = None

        rec_sev = str(verdict_payload.get("recommended_severity") or "").strip().lower()
        if rec_sev not in VALID_SEVERITIES:
            rec_sev = ""
        evidence = [str(x).strip() for x in (verdict_payload.get("evidence") or []) if str(x).strip()]
        rec_actions = [
            str(x).strip() for x in (verdict_payload.get("recommended_actions") or []) if str(x).strip()
        ]

        now = _now_iso()
        verdict_doc = {
            "verdict": verdict_val,
            "confidence": confidence,
            "recommended_severity": rec_sev or None,
            "summary": summary[:2000],
            "evidence": evidence[:20],
            "recommended_actions": rec_actions[:20],
            "source_type": str(verdict_payload.get("source_type") or actor_type),
            "source_id": verdict_payload.get("source_id"),
            "agent": str(verdict_payload.get("agent") or operator),
            "updated_at": now,
        }

        with self._conn() as conn:
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if not row:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到安全事件 [{incident_id}]")
            cur_status = str(row["status"])
            next_status = "triaging" if cur_status == "open" else cur_status

            conn.execute(
                """
                UPDATE incidents
                SET verdict = ?, verdict_confidence = ?, verdict_json = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    verdict_val,
                    confidence,
                    json.dumps(verdict_doc, ensure_ascii=False),
                    next_status,
                    now,
                    incident_id,
                ),
            )
            # Extract IOCs from summary + explicit extracted_iocs
            extra_iocs = extract_iocs({"summary": summary, "evidence": evidence}, source="agent")
            explicit_iocs = verdict_payload.get("extracted_iocs") or []
            if isinstance(explicit_iocs, list):
                for item in explicit_iocs:
                    if isinstance(item, dict) and item.get("value"):
                        extra_iocs.append(
                            {
                                "artifact_type": str(item.get("artifact_type") or item.get("type") or "ipv4").lower(),
                                "value": str(item["value"]),
                                "reputation": str(item.get("reputation") or "suspicious").lower(),
                                "source": "agent",
                            }
                        )
            added_iocs = self._merge_artifacts_conn(conn, incident_id, extra_iocs)
            conf_str = f"（置信度 {int(confidence * 100)}%）" if confidence is not None else ""
            self._append_timeline(
                conn,
                incident_id,
                event_type="verdict_updated",
                actor_type=actor_type,
                actor_id=operator,
                summary=f"更新研判结论：{verdict_val}{conf_str} — {summary[:240]}",
                detail={"verdict": verdict_val, "confidence": confidence, "added_iocs": added_iocs},
            )
            updated_row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return self._row_to_incident(updated_row)

    def add_link(
        self,
        incident_id: str,
        *,
        link_type: str,
        target_id: str,
        title: str = "",
        meta: Optional[Dict[str, Any]] = None,
        operator: str = "admin",
        actor_type: str = "user",
        auto_advance_status: Optional[str] = None,
        timeline_summary: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if not row:
                raise_api_error(404, ErrorCode.NOT_FOUND, f"未找到安全事件 [{incident_id}]")
            lnk = self._add_link_conn(
                conn,
                incident_id,
                link_type=link_type,
                target_id=target_id,
                title=title,
                meta=meta,
            )
            cur_status = str(row["status"])
            if auto_advance_status and auto_advance_status in INCIDENT_TRANSITIONS.get(cur_status, set()):
                conn.execute(
                    "UPDATE incidents SET status = ?, updated_at = ? WHERE id = ?",
                    (auto_advance_status, _now_iso(), incident_id),
                )
            self._append_timeline(
                conn,
                incident_id,
                event_type="playbook_triggered" if link_type == "playbook_run" else "link_added",
                actor_type=actor_type,
                actor_id=operator,
                summary=timeline_summary or f"关联 {link_type}：{title or target_id}",
                detail={"link_type": link_type, "target_id": target_id},
            )
        return lnk

    # ==================== Cross-Engine Sync Callbacks ====================

    def find_incident_ids_by_link(self, link_type: str, target_id: str) -> List[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT incident_id FROM incident_links WHERE link_type = ? AND target_id = ?",
                (link_type, target_id),
            ).fetchall()
        return [str(r["incident_id"]) for r in rows]

    def on_playbook_approval_created(self, run_id: str, approval_record: Dict[str, Any]) -> None:
        inc_ids = self.find_incident_ids_by_link("playbook_run", run_id)
        if not inc_ids:
            return
        apr_id = str(approval_record.get("id") or "")
        summary = str(approval_record.get("action_summary") or "剧本高危节点等待审批")
        with self._conn() as conn:
            for inc_id in inc_ids:
                self._add_link_conn(
                    conn,
                    inc_id,
                    link_type="approval",
                    target_id=apr_id,
                    title=summary[:120],
                    meta={"run_id": run_id, "status": "pending"},
                )
                self._append_timeline(
                    conn,
                    inc_id,
                    event_type="approval_required",
                    actor_type="playbook",
                    actor_id=str(approval_record.get("playbook_id") or "playbook"),
                    summary=f"处置剧本挂起等待人工审批：{summary}",
                    detail={"run_id": run_id, "approval_id": apr_id},
                )

    def on_playbook_approval_decided(self, run_id: str, approval_record: Dict[str, Any]) -> None:
        inc_ids = self.find_incident_ids_by_link("playbook_run", run_id)
        if not inc_ids:
            return
        apr_id = str(approval_record.get("id") or "")
        decision = str(approval_record.get("status") or "")
        decided_by = str(approval_record.get("decided_by") or "admin")
        comment = str(approval_record.get("decision_comment") or "")
        label = "已批准" if decision == "approved" else "已驳回"
        with self._conn() as conn:
            for inc_id in inc_ids:
                self._append_timeline(
                    conn,
                    inc_id,
                    event_type="approval_decided",
                    actor_type="user",
                    actor_id=decided_by,
                    summary=f"审批单 [{apr_id}] {label}{f'（意见：{comment}）' if comment else ''}",
                    detail={"run_id": run_id, "approval_id": apr_id, "decision": decision, "comment": comment},
                )

    def on_playbook_run_finished(self, run_id: str, status: str, playbook_name: str = "") -> None:
        inc_ids = self.find_incident_ids_by_link("playbook_run", run_id)
        if not inc_ids:
            return
        with self._conn() as conn:
            for inc_id in inc_ids:
                self._append_timeline(
                    conn,
                    inc_id,
                    event_type="playbook_triggered",
                    actor_type="playbook",
                    actor_id=playbook_name or "playbook",
                    summary=f"关联处置剧本 [{playbook_name or run_id}] 执行结束（状态：{status}）",
                    detail={"run_id": run_id, "status": status},
                )

    # ==================== Context & KB Builders ====================

    def build_deeplink_context(self, incident_id: str) -> Dict[str, str]:
        detail = self.get_incident_detail(incident_id)
        inc = detail["incident"]
        arts = detail["artifacts"]
        alerts = detail["alerts"]
        lines = [
            f"### 关联安全事件上下文（{inc['id']}）",
            f"- **事件标题**：{inc['title']}",
            f"- **级别 / 优先级 / 状态**：{inc['severity'].upper()} / {inc['priority']} / {inc['status']}",
            f"- **事件分类**：{inc['category']}",
        ]
        if inc["affected_assets"]:
            lines.append(f"- **受影响资产**：`{', '.join(inc['affected_assets'])}`")
        if inc["mitre_techniques"]:
            lines.append(f"- **ATT&CK 技战术**：`{', '.join(inc['mitre_techniques'])}`")
        if inc["summary"]:
            lines.append(f"- **事件摘要**：{inc['summary']}")
        if inc["verdict"] != "pending" and inc["verdict_detail"]:
            vd = inc["verdict_detail"]
            lines.append(
                f"- **当前研判结论**：{inc['verdict']}（置信度 {vd.get('confidence')}）— {vd.get('summary', '')}"
            )
        if arts:
            ioc_preview = ", ".join(
                f"`{a['value']}`({a['artifact_type']}/{a['reputation']})" for a in arts[:12]
            )
            lines.append(f"- **已提取 IOC（共 {len(arts)} 项）**：{ioc_preview}")
        if alerts:
            lines.append(f"- **关联原始告警（共 {len(alerts)} 条）**：" + "; ".join(a["title"] for a in alerts[:5]))
        lines.append("- **请协助**：结合以上事件证据与授权工具/知识库开展深入研判，并输出结构化发现与处置建议。")
        return {
            "title": f"事件研判 · {inc['title']}"[:60],
            "context_markdown": "\n".join(lines),
        }

    def build_kb_archive_markdown(self, incident_id: str) -> Tuple[str, str]:
        detail = self.get_incident_detail(incident_id)
        inc = detail["incident"]
        arts = detail["artifacts"]
        alerts = detail["alerts"]
        timeline = detail["timeline"]
        vd = inc.get("verdict_detail") or {}

        filename = f"incident-{inc['id']}-postmortem.md"
        lines = [
            f"# 安全事件复盘报告：{inc['title']}",
            "",
            f"- **事件编号**：`{inc['id']}`",
            f"- **严重等级 / 优先级**：{inc['severity'].upper()} / {inc['priority']}",
            f"- **当前状态**：{inc['status']}",
            f"- **分类**：{inc['category']}",
            f"- **受影响资产**：{', '.join(inc['affected_assets']) or '无'}",
            f"- **ATT&CK 技战术**：{', '.join(inc['mitre_techniques']) or '无'}",
            f"- **创建时间**：{inc['created_at']}",
            f"- **更新时间**：{inc['updated_at']}",
            "",
            "## 1. 事件概述",
            inc["summary"] or "（无详细描述）",
            "",
            "## 2. 研判结论（Agent Verdict）",
            f"- **结论**：`{inc['verdict']}`（置信度：{inc['verdict_confidence'] if inc['verdict_confidence'] is not None else '未评估'}）",
            f"- **研判摘要**：{vd.get('summary') or '暂无'}",
        ]
        if vd.get("evidence"):
            lines.append("- **关键证据**：")
            for ev in vd["evidence"]:
                lines.append(f"  - {ev}")
        if vd.get("recommended_actions"):
            lines.append("- **处置建议**：")
            for act in vd["recommended_actions"]:
                lines.append(f"  - {act}")

        lines.extend(["", f"## 3. IOC 证据清单（共 {len(arts)} 项）"])
        if arts:
            lines.append("| 类型 | 指标值 | 内外网 | 信誉 | 来源 |")
            lines.append("| :--- | :--- | :---: | :---: | :--- |")
            for a in arts:
                scope = "内网" if a["is_internal"] else "外网"
                lines.append(
                    f"| `{a['artifact_type']}` | `{a['value']}` | {scope} | `{a['reputation']}` | {a['source']} |"
                )
        else:
            lines.append("（无提取指标）")

        lines.extend(["", f"## 4. 关联告警（共 {len(alerts)} 条）"])
        for a in alerts:
            lines.append(
                f"- `{a['id']}` [{a['source'].upper()}/{a['severity']}] {a['title']}（命中 {a['hit_count']} 次）"
            )

        lines.extend(["", "## 5. 根因与结案总结", inc["resolution_summary"] or "（暂未填写根因总结）"])

        lines.extend(["", "## 6. 处置时间线"])
        for tl in timeline:
            lines.append(f"- `#{tl['seq']}` [{tl['created_at']}] ({tl['actor_type']}:{tl['actor_id']}) {tl['summary']}")

        return filename, "\n".join(lines) + "\n"


def create_incident_service(storage_ref: Any) -> IncidentService:
    return IncidentService(storage_ref)

