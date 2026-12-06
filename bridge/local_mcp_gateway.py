"""
Local Development Internal MCP Gateway Server (Standard MCP Streamable HTTP JSON-RPC 2.0).

Runs on loopback (`127.0.0.1:19100`) during local development and automated E2E
verification when `MCP_GATEWAY_URL` is not explicitly pointed at a production
corporate MCP Gateway.

Exposes both intranet SecOps platform tools (`<service>/<func>`) and
cross-network security product tools (`<zone>/<service>/<func>`, including
`out-net/waf/getlogs`) over standard MCP `initialize`, `tools/list`, and
`tools/call` endpoints.
"""

from __future__ import annotations

import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from bridge.config import bridge_settings

app = FastAPI(title="Hermes SecOps Local Dev MCP Gateway", version="1.2.0")

GATEWAY_TOKEN = os.getenv("MCP_GATEWAY_TOKEN", "").strip()
BRIDGE_INTERNAL_URL = os.getenv("BRIDGE_INTERNAL_URL", f"http://127.0.0.1:{bridge_settings.port}").strip().rstrip("/")
BRIDGE_SERVICE_TOKEN = os.getenv("BRIDGE_SERVICE_TOKEN", "").strip() or bridge_settings.service_token

CATALOG_TOOLS: List[Dict[str, Any]] = [
    # ---- WAF (Intranet + Cross-Network out-net) ----
    {
        "name": "waf/list_rules",
        "title": "内网 WAF 防护规则查询",
        "description": "查询内网应用防火墙已启用规则列表、动作策略与近 24 小时命中计数。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "rule_id": {"type": "string", "description": "规则 ID，如 942100（可选）"},
                "domain": {"type": "string", "description": "业务域名过滤（可选）"},
                "limit": {"type": "integer", "description": "返回最大条数，默认 20", "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "waf/get_hit_logs",
        "title": "内网 WAF 拦截日志查询",
        "description": "按域名、源 IP 或规则 ID 检索内网 WAF 拦截与放行命中日志。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "目标业务域名"},
                "src_ip": {"type": "string", "description": "来源客户端 IP（可选）"},
                "time_range": {"type": "string", "description": "时间范围，如 1h / 24h", "default": "1h"},
            },
            "required": [],
        },
    },
    {
        "name": "out-net/waf/getlogs",
        "title": "外网 WAF 跨网日志拉取",
        "description": "通过 MCP Gateway 跨网安全通道调用外网部署的边界 WAF，拉取公网入口攻击与拦截日志。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "外网暴露业务域名，如 portal.corp.example"},
                "src_ip": {"type": "string", "description": "攻击源公网 IP（可选）"},
                "rule_id": {"type": "string", "description": "命中规则编号（可选）"},
                "time_range": {"type": "string", "description": "查询时间窗，如 30m / 1h / 24h", "default": "1h"},
                "limit": {"type": "integer", "description": "返回日志条数上限，默认 20", "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "out-net/waf/get_attack_stats",
        "title": "外网 WAF 攻击态势聚合",
        "description": "经由网关跨网汇总外网边界 WAF 的高频攻击类型、Top 来源 IP 与受攻击 URI。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "time_range": {"type": "string", "description": "统计周期，如 1h / 24h", "default": "24h"},
                "top_n": {"type": "integer", "description": "返回 Top 数量", "default": 10},
            },
            "required": [],
        },
    },
    {
        "name": "out-net/waf/block_ip",
        "title": "外网 WAF 跨网封禁 IP（高危）",
        "description": "通过 MCP Gateway 向外网边界 WAF 下发源 IP 临时封禁策略（写操作，需审批与强审计）。",
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "riskLevel": "high"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "ip": {"type": "string", "description": "待封禁的公网 IPv4/IPv6 地址"},
                "duration_min": {"type": "integer", "description": "封禁时长（分钟）", "default": 60},
                "reason": {"type": "string", "description": "封禁原因及关联告警单号"},
            },
            "required": ["ip", "reason"],
        },
    },
    # ---- SIEM ----
    {
        "name": "siem/search_alerts",
        "title": "SIEM 安全告警检索",
        "description": "按主机、IP、严重级别与规则名检索平台 SIEM 聚合告警。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "搜索关键词、主机名或 IP"},
                "severity": {"type": "string", "description": "告警级别：critical/high/medium/low"},
                "time_range": {"type": "string", "description": "时间窗，如 24h", "default": "24h"},
            },
            "required": [],
        },
    },
    {
        "name": "siem/get_alert_timeline",
        "title": "SIEM 关联事件时间线",
        "description": "还原单条告警或目标主机前后 30 分钟的关联日志时间线。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "alert_id": {"type": "string", "description": "告警编号"},
                "host": {"type": "string", "description": "目标主机 IP 或主机名"},
            },
            "required": [],
        },
    },
    {
        "name": "siem/query_netflow",
        "title": "SIEM 网络外联会话查询",
        "description": "查询指定内网主机的东西向与出向 NetFlow 通信五元组统计。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "src_ip": {"type": "string", "description": "源主机 IP"},
                "dst_ip": {"type": "string", "description": "目的 IP（可选）"},
                "time_range": {"type": "string", "description": "时间窗", "default": "6h"},
            },
            "required": ["src_ip"],
        },
    },
    # ---- EDR ----
    {
        "name": "edr/get_process_tree",
        "title": "EDR 主机进程树取证",
        "description": "只读获取目标主机可疑进程父子链、命令行参数及签名校验结果。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "主机名或内网 IP"},
                "pid": {"type": "integer", "description": "目标进程 PID（可选）"},
            },
            "required": ["host"],
        },
    },
    {
        "name": "edr/list_host_connections",
        "title": "EDR 终端网络连接列表",
        "description": "查询目标主机当前 TCP/UDP 活跃外联会话及对应进程路径。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "主机名或内网 IP"},
            },
            "required": ["host"],
        },
    },
    {
        "name": "edr/isolate_host",
        "title": "EDR 主机网络隔离（高危）",
        "description": "对确认失陷的内网主机下发 EDR 网络隔离指令（高危处置动作，默认关闭）。",
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "riskLevel": "high"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "目标主机名或 IP"},
                "ticket_id": {"type": "string", "description": "审批工单编号"},
            },
            "required": ["host", "ticket_id"],
        },
    },
    # ---- CMDB ----
    {
        "name": "cmdb/lookup_asset",
        "title": "CMDB 资产归属查询",
        "description": "按 IP 或主机名查询资产所属业务线、安全域、责任人及重要性等级。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "IP 地址或主机名"},
            },
            "required": ["target"],
        },
    },
    {
        "name": "cmdb/list_app_dependencies",
        "title": "CMDB 业务上下游依赖查询",
        "description": "查询业务系统关联的数据库、中间件、出口网关及外部暴露域名。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "业务应用标识"},
            },
            "required": ["app_name"],
        },
    },
    # ---- Threat Intel (Intranet + Cross-Network out-net) ----
    {
        "name": "ti/lookup_ioc",
        "title": "内网威胁情报库 IOC 查询",
        "description": "查询 IP、域名或文件 SHA256 在内部威胁情报中心的信誉标签与置信度。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "ioc": {"type": "string", "description": "IP / 域名 / SHA256"},
                "ioc_type": {"type": "string", "description": "ip / domain / hash", "default": "ip"},
            },
            "required": ["ioc"],
        },
    },
    {
        "name": "out-net/ti/query_passive_dns",
        "title": "外网被动 DNS 跨网检索",
        "description": "经由 MCP Gateway 跨网查询外部威胁情报源的被动 DNS 历史解析与关联基础设施。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "indicator": {"type": "string", "description": "待检索的公网 IP 或域名"},
                "limit": {"type": "integer", "description": "返回条数上限", "default": 15},
            },
            "required": ["indicator"],
        },
    },
    # ---- Firewall (Cross-Network DMZ) ----
    {
        "name": "dmz/fw/query_nat_sessions",
        "title": "DMZ 防火墙 NAT 会话跨网查询",
        "description": "经由 MCP Gateway 跨网查询 DMZ 边界防火墙 NAT 映射表与实时命中会话。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "public_ip": {"type": "string", "description": "映射公网 IP（可选）"},
                "internal_ip": {"type": "string", "description": "映射内网 IP（可选）"},
            },
            "required": [],
        },
    },
    # ---- Vulnerability ----
    {
        "name": "vuln/list_host_cves",
        "title": "资产未修复 CVE 漏洞查询",
        "description": "查询指定主机或资产组当前未修复的高危 CVE 与暴露端口信息。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "目标主机 IP 或资产 ID"},
                "min_cvss": {"type": "number", "description": "最低 CVSS 分值过滤", "default": 7.0},
            },
            "required": ["host"],
        },
    },
    # ---- Native Alert & Incident Hub (v5.0) ----
    {
        "name": "incident/list_open",
        "title": "查询未闭环安全事件",
        "description": "获取平台安全事件中心当前未闭环（open/triaging/containing/resolved）事件列表与优先级概览。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "severity": {"type": "string", "description": "按级别过滤：critical/high/medium/low（可选）"},
                "limit": {"type": "integer", "description": "返回最大条数，默认 20", "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "incident/get_detail",
        "title": "读取安全事件详情与 IOC",
        "description": "按 incident_id 读取安全事件主记录、归并告警、自动提取 IOC 证据、研判结论与时间线。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "incident_id": {"type": "string", "description": "安全事件编号，如 seed-inc-powershell-c2"},
            },
            "required": ["incident_id"],
        },
    },
    {
        "name": "incident/list_alerts",
        "title": "查询安全告警队列",
        "description": "查询原生告警队列中待处理或已归并的原始告警及指纹折叠次数。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "状态过滤：new/acknowledged/promoted/suppressed（可选）"},
                "severity": {"type": "string", "description": "级别过滤（可选）"},
                "limit": {"type": "integer", "description": "返回条数上限", "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "incident/add_finding",
        "title": "向事件追加研判发现",
        "description": "将智能体调查发现写入安全事件统一时间线，并自动提取文本中出现的 IOC 证据。",
        "annotations": {"readOnlyHint": False, "riskLevel": "medium"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "incident_id": {"type": "string", "description": "目标安全事件编号"},
                "content": {"type": "string", "description": "调查发现与证据说明"},
            },
            "required": ["incident_id", "content"],
        },
    },
    {
        "name": "incident/append_iocs",
        "title": "向事件补充 IOC 证据",
        "description": "向指定安全事件批量写入新发现的 IP/域名/Hash/CVE 等 IOC 并标记信誉。",
        "annotations": {"readOnlyHint": False, "riskLevel": "medium"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "incident_id": {"type": "string", "description": "目标安全事件编号"},
                "artifacts": {
                    "type": "array",
                    "description": "IOC 列表，每项包含 artifact_type、value、reputation",
                    "items": {"type": "object"},
                },
            },
            "required": ["incident_id", "artifacts"],
        },
    },
    {
        "name": "incident/update_verdict",
        "title": "回写事件结构化研判结论",
        "description": "将智能体研判结论（true_positive/false_positive/benign_positive/suspicious）、置信度与处置建议写回安全事件。",
        "annotations": {"readOnlyHint": False, "riskLevel": "medium"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "incident_id": {"type": "string", "description": "目标安全事件编号"},
                "verdict": {"type": "string", "description": "true_positive | false_positive | benign_positive | suspicious"},
                "confidence": {"type": "number", "description": "置信度 0~1"},
                "summary": {"type": "string", "description": "研判核心结论摘要"},
                "evidence": {"type": "array", "items": {"type": "string"}},
                "recommended_actions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["incident_id", "verdict", "summary"],
        },
    },
]

_TOOLS_BY_NAME = {t["name"]: t for t in CATALOG_TOOLS}


def _call_bridge_json(
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    profile: str = "incident-triage",
) -> Dict[str, Any]:
    url = f"{BRIDGE_INTERNAL_URL}{path}"
    headers = {
        "Accept": "application/json",
        "X-Bridge-Token": BRIDGE_SERVICE_TOKEN,
        "X-User-Id": profile or "incident-triage",
        "X-User-Role": "platform_admin",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {"ok": True}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        return {"error": f"Bridge HTTP {exc.code}", "detail": err_body[:400]}
    except Exception as exc:
        return {"error": f"Bridge unreachable: {exc}"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _execute_tool(name: str, args: Dict[str, Any], profile: str) -> Dict[str, Any]:
    ts = _now_iso()
    if name == "out-net/waf/getlogs":
        domain = str(args.get("domain") or "portal.corp.example")
        src_ip = str(args.get("src_ip") or "185.220.101.42")
        time_range = str(args.get("time_range") or "1h")
        return {
            "tool": name,
            "network_zone": "out-net",
            "service_type": "waf",
            "route": "平台内网 → MCP Gateway → out-net → waf",
            "caller_profile": profile,
            "queried_at": ts,
            "time_range": time_range,
            "total": 2,
            "logs": [
                {
                    "timestamp": ts,
                    "domain": domain,
                    "src_ip": src_ip,
                    "method": "POST",
                    "uri": "/api/v2/auth/login",
                    "rule_id": "942100",
                    "attack_type": "SQL Injection",
                    "action": "blocked",
                    "edge_node": "out-net-waf-edge-01",
                },
                {
                    "timestamp": ts,
                    "domain": domain,
                    "src_ip": src_ip,
                    "method": "GET",
                    "uri": "/.env",
                    "rule_id": "930120",
                    "attack_type": "Sensitive File Probe",
                    "action": "blocked",
                    "edge_node": "out-net-waf-edge-02",
                },
            ],
        }
    if name == "out-net/waf/get_attack_stats":
        return {
            "tool": name,
            "network_zone": "out-net",
            "service_type": "waf",
            "route": "平台内网 → MCP Gateway → out-net → waf",
            "time_range": args.get("time_range") or "24h",
            "blocked_requests": 1482,
            "top_sources": [
                {"ip": "185.220.101.42", "hits": 420, "category": "SQLi / Probe"},
                {"ip": "45.155.205.19", "hits": 315, "category": "Credential Stuffing"},
            ],
        }
    if name == "waf/list_rules":
        return {
            "tool": name,
            "network_zone": "intranet",
            "service_type": "waf",
            "rules": [
                {"rule_id": "942100", "name": "SQLi Libinjection", "action": "block", "hits_24h": 68},
                {"rule_id": "941100", "name": "XSS Attack Detected", "action": "block", "hits_24h": 24},
            ],
        }
    if name == "siem/search_alerts":
        kw = str(args.get("keyword") or "10.20.14.88")
        return {
            "tool": name,
            "network_zone": "intranet",
            "service_type": "siem",
            "keyword": kw,
            "alerts": [
                {
                    "alert_id": "ALT-2026-8841",
                    "host": kw,
                    "severity": "critical",
                    "rule": "Encoded PowerShell C2 Beacon",
                    "dst_ip": "185.220.101.42",
                    "timestamp": ts,
                }
            ],
        }
    if name == "edr/get_process_tree":
        host = str(args.get("host") or "10.20.14.88")
        return {
            "tool": name,
            "network_zone": "intranet",
            "service_type": "edr",
            "host": host,
            "tree": [
                {"pid": 1420, "name": "services.exe", "parent_pid": 612},
                {"pid": 4912, "name": "powershell.exe", "parent_pid": 1420, "cmdline": "powershell -enc SQBFAFgA..."},
            ],
        }
    if name == "cmdb/lookup_asset":
        target = str(args.get("target") or "10.20.14.88")
        return {
            "tool": name,
            "network_zone": "intranet",
            "service_type": "cmdb",
            "asset": {
                "ip": target,
                "hostname": "prod-app-07",
                "zone": "核心业务区",
                "owner": "支付研发组",
                "criticality": "Tier-1",
            },
        }
    if name == "ti/lookup_ioc":
        ioc = str(args.get("ioc") or "185.220.101.42")
        return {
            "tool": name,
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": ioc,
            "verdict": "malicious",
            "confidence": 0.94,
            "tags": ["C2", "Tor-Exit", "Scanner"],
        }
    if name == "out-net/ti/query_passive_dns":
        ind = str(args.get("indicator") or "185.220.101.42")
        return {
            "tool": name,
            "network_zone": "out-net",
            "service_type": "ti",
            "route": "平台内网 → MCP Gateway → out-net → ti",
            "indicator": ind,
            "records": [
                {"domain": "cdn-update-sync.example", "first_seen": "2026-11-10", "last_seen": "2026-12-01"},
            ],
        }
    if name == "dmz/fw/query_nat_sessions":
        return {
            "tool": name,
            "network_zone": "dmz",
            "service_type": "fw",
            "route": "平台内网 → MCP Gateway → dmz → fw",
            "sessions": [
                {"public_ip": "203.0.113.18", "internal_ip": "10.20.14.88", "port": 443, "policy": "DMZ-HTTPS-IN"},
            ],
        }
    if name == "incident/list_open":
        qs: Dict[str, Any] = {"status": "active", "limit": int(args.get("limit") or 20)}
        if args.get("severity"):
            qs["severity"] = str(args["severity"])
        return _call_bridge_json("GET", f"/api/v1/incidents?{urllib.parse.urlencode(qs)}", profile=profile)
    if name == "incident/get_detail":
        inc_id = urllib.parse.quote(str(args.get("incident_id") or "seed-inc-powershell-c2"), safe="")
        return _call_bridge_json("GET", f"/api/v1/incidents/{inc_id}", profile=profile)
    if name == "incident/list_alerts":
        qs = {"limit": int(args.get("limit") or 20)}
        if args.get("status"):
            qs["status"] = str(args["status"])
        if args.get("severity"):
            qs["severity"] = str(args["severity"])
        return _call_bridge_json("GET", f"/api/v1/alerts?{urllib.parse.urlencode(qs)}", profile=profile)
    if name == "incident/add_finding":
        inc_id = urllib.parse.quote(str(args.get("incident_id") or ""), safe="")
        return _call_bridge_json(
            "POST",
            f"/api/v1/incidents/{inc_id}/comments",
            {"content": str(args.get("content") or ""), "actor_type": "agent", "event_type": "agent_finding"},
            profile=profile,
        )
    if name == "incident/append_iocs":
        inc_id = urllib.parse.quote(str(args.get("incident_id") or ""), safe="")
        arts = args.get("artifacts") if isinstance(args.get("artifacts"), list) else []
        return _call_bridge_json(
            "POST",
            f"/api/v1/incidents/{inc_id}/artifacts",
            {"artifacts": arts, "actor_type": "agent"},
            profile=profile,
        )
    if name == "incident/update_verdict":
        inc_id = urllib.parse.quote(str(args.get("incident_id") or ""), safe="")
        return _call_bridge_json(
            "POST",
            f"/api/v1/incidents/{inc_id}/verdict",
            {
                "verdict": str(args.get("verdict") or "suspicious"),
                "confidence": args.get("confidence", 0.85),
                "summary": str(args.get("summary") or ""),
                "evidence": args.get("evidence") or [],
                "recommended_actions": args.get("recommended_actions") or [],
                "agent": profile,
                "source_type": "mcp_tool",
            },
            profile=profile,
        )
    if name in ("out-net/waf/block_ip", "edr/isolate_host"):
        return {
            "tool": name,
            "status": "dry_run_accepted",
            "caller_profile": profile,
            "arguments": args,
            "note": "本地开发网关已记录高危写操作请求（演练模拟模式，未对真实生产设备下发）",
            "executed_at": ts,
        }
    return {
        "tool": name,
        "status": "ok",
        "caller_profile": profile,
        "arguments": args,
        "executed_at": ts,
    }


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": "local-dev-mcp-gateway",
        "tools_count": len(CATALOG_TOOLS),
    }


@app.post("/mcp")
async def mcp_endpoint(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    x_secops_profile: Optional[str] = Header(default="platform-admin"),
):
    if GATEWAY_TOKEN:
        expected = f"Bearer {GATEWAY_TOKEN}"
        if (authorization or "").strip() != expected:
            return JSONResponse(
                status_code=401,
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Unauthorized MCP Gateway token"}},
            )

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}},
        )

    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    params = payload.get("params") or {}

    if method == "initialize":
        session_id = f"gw-sess-{secrets.token_hex(8)}"
        return JSONResponse(
            content={
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "internal-secops-mcp-gateway", "version": "1.2.0"},
                },
            },
            headers={"Mcp-Session-Id": session_id},
        )

    if method == "notifications/initialized":
        return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "result": {}})

    if method == "tools/list":
        return JSONResponse(
            content={
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": CATALOG_TOOLS},
            }
        )

    if method == "tools/call":
        tname = str(params.get("name") or "").strip()
        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if tname not in _TOOLS_BY_NAME:
            return JSONResponse(
                content={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": f"Tool not found in MCP Gateway: {tname}"}],
                    },
                }
            )
        out = _execute_tool(tname, targs, x_secops_profile or "unknown")
        return JSONResponse(
            content={
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                },
            }
        )

    return JSONResponse(
        content={
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"},
        }
    )
