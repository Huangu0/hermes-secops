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

import ipaddress
import json
import os
import re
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
        "name": "ti/enrich_ioc",
        "title": "多源威胁情报与资产上下文富化",
        "description": "聚合内外部威胁情报源、ASN/归属地、攻击家族、CVE CVSS 及内网 CMDB 上下文，对 IP/域名/URL/Hash/CVE 进行全量富化。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "ioc": {"type": "string", "description": "待富化的 IOC 指标值"},
                "ioc_type": {"type": "string", "description": "ipv4 / domain / url / sha256 / md5 / cve / hostname / email", "default": ""},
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
    {
        "name": "out-net/ti/whois_lookup",
        "title": "外网 WHOIS / RDAP 归属查询",
        "description": "经由 MCP Gateway 跨网查询公网 IP 或域名的注册商、ASN 自治域、Netblock CIDR 与注册主体信息。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "公网 IP 或域名"},
            },
            "required": ["target"],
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
    # ---- Cross-Network Single-Agent (out-net/agent/*) ----
    {
        "name": "out-net/agent/run_task",
        "title": "外网跨网智能体单次执行（聚合轮询）",
        "description": "经由 MCP Gateway 委派外网隔离区 single-agent 执行单次任务，并在网关内部自动完成短 HTTP 异步轮询直至返回结果。",
        "annotations": {"readOnlyHint": False, "riskLevel": "medium"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "下发给跨网单兵智能体的任务指令"},
                "session_key": {"type": "string", "description": "可选会话键，用于多轮上下文关联"},
                "context": {"type": "object", "description": "结构化上下文（事件号、IOC 列表等）"},
                "output_schema": {"type": "object", "description": "可选 JSON Schema 强约束结构化输出"},
                "memory_mode": {"type": "string", "description": "read_only | read_write | none", "default": "read_only"},
                "max_wait_sec": {"type": "integer", "description": "网关聚合等待上限（秒），默认 30", "default": 30},
                "idempotency_key": {"type": "string", "description": "可选幂等键"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "out-net/agent/submit_task",
        "title": "外网跨网智能体异步提交任务",
        "description": "向隔离区 single-agent 提交单次任务并立即返回 run_id（支持 Idempotency-Key 与 wait_sec 混合短等待）。",
        "annotations": {"readOnlyHint": False, "riskLevel": "medium"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "任务指令"},
                "session_key": {"type": "string"},
                "context": {"type": "object"},
                "output_schema": {"type": "object"},
                "timeout_sec": {"type": "integer", "default": 180},
                "wait_sec": {"type": "integer", "default": 0},
                "memory_mode": {"type": "string", "default": "read_only"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "out-net/agent/get_task",
        "title": "外网跨网智能体任务状态与游标查询",
        "description": "按 run_id 与 after_seq 增量轮询跨网 single-agent 任务执行进度与最终结论。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "任务 ID"},
                "after_seq": {"type": "integer", "description": "事件游标", "default": 0},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "out-net/agent/list_runs",
        "title": "外网跨网智能体任务列表查询",
        "description": "分页查询隔离区 single-agent 的跨网任务历史记录。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "状态过滤（可选）"},
                "session_key": {"type": "string", "description": "会话键过滤（可选）"},
                "limit": {"type": "integer", "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "out-net/agent/cancel_task",
        "title": "外网跨网智能体任务取消",
        "description": "协作取消正在运行的跨网 single-agent 任务并回收执行资源。",
        "annotations": {"readOnlyHint": False, "riskLevel": "medium"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "待取消的 run_id"},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "out-net/agent/list_tools",
        "title": "外网跨网智能体工具清单查询",
        "description": "只读查询隔离区 single-agent 当前主 Profile 已启用的内置工具与本地 MCP 清单。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "out-net/agent/list_skills",
        "title": "外网跨网智能体技能清单查询",
        "description": "只读查询隔离区 single-agent 主 Profile 已加载的本地技能列表或指定技能详情。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "skill_name": {"type": "string", "description": "可选：指定技能标识以读取 SKILL.md 正文"},
            },
            "required": [],
        },
    },
    {
        "name": "out-net/agent/search_knowledge",
        "title": "外网跨网智能体知识库检索",
        "description": "毫秒级直查隔离区 single-agent 的本地知识库（llm-wiki 或可选 OpenViking），无需消耗对端 LLM 推理。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词（留空则返回知识目录索引）"},
                "top_k": {"type": "integer", "default": 8},
            },
            "required": [],
        },
    },
    {
        "name": "out-net/agent/get_knowledge_doc",
        "title": "外网跨网智能体知识文档读取",
        "description": "按相对路径或 viking:// URI 读取隔离区 single-agent 中的单篇知识库文档。",
        "annotations": {"readOnlyHint": True, "riskLevel": "low"},
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "文档相对路径（如 raw/run-1.md）或 viking:// URI"},
            },
            "required": ["ref"],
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


def _call_single_agent_json(
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    extra_headers: Optional[Dict[str, str]] = None,
) -> tuple[int, Dict[str, Any]]:
    base = os.getenv("OUT_NET_SINGLE_AGENT_URL", "").strip().rstrip("/")
    if not base:
        return 0, {}
    url = f"{base}{path}"
    headers: Dict[str, str] = {"Accept": "application/json"}
    token = os.getenv("OUT_NET_SINGLE_AGENT_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update({k: v for k, v in extra_headers.items() if v})
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    timeout_sec = max(3.0, float(os.getenv("OUT_NET_SINGLE_AGENT_TIMEOUT_SEC", "15")))
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw else {"ok": True})
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err_body)
        except Exception:
            parsed = {"error": f"Single-Agent HTTP {exc.code}", "detail": err_body[:400]}
        return exc.code, parsed
    except Exception as exc:
        return 502, {"error": f"Single-Agent unreachable: {exc}"}


def _execute_single_agent_tool(name: str, args: Dict[str, Any], profile: str, ts: str) -> Dict[str, Any]:
    import time

    base = os.getenv("OUT_NET_SINGLE_AGENT_URL", "").strip().rstrip("/")
    route = "平台内网 → MCP Gateway → 跨网 HTTP 网关 → out-net/single-agent"

    if base:
        if name == "out-net/agent/submit_task":
            idem = str(args.get("idempotency_key") or f"gw-{profile}-{secrets.token_hex(6)}")
            payload = {
                "prompt": str(args.get("prompt") or ""),
                "session_key": args.get("session_key"),
                "context": args.get("context"),
                "output_schema": args.get("output_schema"),
                "timeout_sec": int(args.get("timeout_sec") or 180),
                "wait_sec": max(0, min(15, int(args.get("wait_sec") or 0))),
                "memory_mode": str(args.get("memory_mode") or "read_only"),
            }
            code, data = _call_single_agent_json(
                "POST",
                "/v1/runs",
                payload,
                extra_headers={"Idempotency-Key": idem, "X-Trace-Id": f"mcp-{profile}"},
            )
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/get_task":
            rid = urllib.parse.quote(str(args.get("run_id") or ""), safe="")
            after_seq = max(0, int(args.get("after_seq") or 0))
            code, data = _call_single_agent_json("GET", f"/v1/runs/{rid}?after_seq={after_seq}")
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/list_runs":
            qs: Dict[str, Any] = {"limit": max(1, min(100, int(args.get("limit") or 20)))}
            if args.get("status"):
                qs["status"] = str(args["status"])
            if args.get("session_key"):
                qs["session_key"] = str(args["session_key"])
            code, data = _call_single_agent_json("GET", f"/v1/runs?{urllib.parse.urlencode(qs)}")
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/cancel_task":
            rid = urllib.parse.quote(str(args.get("run_id") or ""), safe="")
            code, data = _call_single_agent_json("POST", f"/v1/runs/{rid}/cancel", {})
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/list_tools":
            code, data = _call_single_agent_json("GET", "/v1/tools")
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/list_skills":
            sname = str(args.get("skill_name") or "").strip()
            path = f"/v1/skills/{urllib.parse.quote(sname, safe='')}" if sname else "/v1/skills"
            code, data = _call_single_agent_json("GET", path)
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/search_knowledge":
            q = str(args.get("query") or "").strip()
            if not q:
                code, data = _call_single_agent_json("GET", "/v1/knowledge/index")
            else:
                code, data = _call_single_agent_json(
                    "POST",
                    "/v1/knowledge/search",
                    {"query": q, "top_k": max(1, min(50, int(args.get("top_k") or 8)))},
                )
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/get_knowledge_doc":
            ref = str(args.get("ref") or "").strip()
            code, data = _call_single_agent_json(
                "GET", f"/v1/knowledge/doc?{urllib.parse.urlencode({'ref': ref})}"
            )
            return {"tool": name, "route": route, "http_status": code, **data}

        if name == "out-net/agent/run_task":
            max_wait = max(1, min(90, int(args.get("max_wait_sec") or 30)))
            idem = str(args.get("idempotency_key") or f"gw-run-{profile}-{secrets.token_hex(6)}")
            payload = {
                "prompt": str(args.get("prompt") or ""),
                "session_key": args.get("session_key"),
                "context": args.get("context"),
                "output_schema": args.get("output_schema"),
                "memory_mode": str(args.get("memory_mode") or "read_only"),
                "wait_sec": min(10, max_wait),
            }
            code, resp = _call_single_agent_json(
                "POST",
                "/v1/runs",
                payload,
                extra_headers={"Idempotency-Key": idem, "X-Trace-Id": f"mcp-{profile}"},
            )
            run = resp.get("run") or {}
            run_id = str(run.get("run_id") or "")
            if code >= 400 or not run_id:
                return {"tool": name, "route": route, "http_status": code, **resp}
            events = list(resp.get("events") or [])
            last_seq = int(run.get("last_seq") or (events[-1]["seq"] if events else 0))
            deadline = time.monotonic() + max_wait
            while run.get("status") in ("queued", "running") and time.monotonic() < deadline:
                time.sleep(min(0.6, max(0.1, deadline - time.monotonic())))
                pcode, pdata = _call_single_agent_json("GET", f"/v1/runs/{run_id}?after_seq={last_seq}")
                if pcode >= 400:
                    break
                run = pdata.get("run") or run
                new_evs = pdata.get("events") or []
                events.extend(new_evs)
                last_seq = int(pdata.get("last_seq") or last_seq)
            if run.get("status") in ("queued", "running"):
                return {
                    "tool": name,
                    "route": route,
                    "status": "still_running",
                    "run_id": run_id,
                    "last_seq": last_seq,
                    "recent_events": events[-5:],
                    "hint": "任务仍在隔离区执行中，可通过 out-net/agent/get_task 凭 run_id 继续轮询。",
                }
            return {
                "tool": name,
                "route": route,
                "status": run.get("status"),
                "run_id": run_id,
                "profile": run.get("profile"),
                "result_text": run.get("result_text"),
                "structured_output": run.get("structured_output"),
                "events_count": len(events),
            }

    # Simulated local-dev fallback when OUT_NET_SINGLE_AGENT_URL is not set
    if name == "out-net/agent/list_tools":
        return {
            "tool": name,
            "route": route,
            "mode": "local_dev_simulated",
            "profile": "out-net-responder",
            "count": 3,
            "tools": [
                {"name": "read_file", "source": "builtin", "risk_level": "low", "read_only": True},
                {"name": "llm-wiki", "source": "builtin", "risk_level": "low", "read_only": False},
                {"name": "mcp/edge-waf-readonly", "source": "local_mcp:http", "risk_level": "low", "read_only": True},
            ],
        }
    if name == "out-net/agent/list_skills":
        return {
            "tool": name,
            "route": route,
            "mode": "local_dev_simulated",
            "profile": "out-net-responder",
            "count": 1,
            "skills": [
                {"skill_id": "edge-waf-triage", "name": "Edge WAF Triage", "description": "外网边界 WAF 攻击排查 SOP", "tags": ["waf", "out-net"]},
            ],
        }
    if name in ("out-net/agent/search_knowledge", "out-net/agent/get_knowledge_doc"):
        return {
            "tool": name,
            "route": route,
            "mode": "local_dev_simulated",
            "backend": "llm-wiki",
            "profile": "out-net-responder",
            "hits": [{"ref": "runbooks/edge-waf.md", "title": "外网 WAF 排查基线", "snippet": "核对 X-Forwarded-For 与 942100 规则命中记录。", "score": 0.92}],
            "queried_at": ts,
        }
    prompt_txt = str(args.get("prompt") or "检查外网边界状态")
    return {
        "tool": name,
        "route": route,
        "mode": "local_dev_simulated",
        "status": "succeeded" if name != "out-net/agent/submit_task" else "queued",
        "run_id": f"srun-sim-{secrets.token_hex(4)}",
        "profile": "out-net-responder",
        "result_text": f"[out-net-responder] 已在模拟隔离区完成单次任务：{prompt_txt[:180]}",
        "executed_at": ts,
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_KNOWN_MALICIOUS_IPS = {
    "185.220.101.42": {
        "threat_score": 94,
        "confidence": 0.96,
        "asn": "AS205100",
        "org": "Tor-Exit / F3Netze Relay",
        "country": "DE",
        "tags": ["C2", "Tor-Exit", "CobaltStrike"],
        "threat_families": ["CobaltStrike", "Beacon-HTTPS"],
        "summary": "高危已知 C2 出口节点与 Tor 匿名中继，近 24h 在多家威胁情报源命中率 94%。",
        "passive_dns": [
            {"domain": "cdn-update-sync.example", "ip": "185.220.101.42", "first_seen": "2026-10-18", "last_seen": "2026-12-05"},
            {"domain": "exfil-c2.evil-example.net", "ip": "185.220.101.42", "first_seen": "2026-11-10", "last_seen": "2026-12-06"},
        ],
    },
    "45.155.205.19": {
        "threat_score": 89,
        "confidence": 0.91,
        "asn": "AS49392",
        "org": "FastFlux Hosting Ltd",
        "country": "NL",
        "tags": ["Credential-Stuffing", "BruteForce", "Proxy"],
        "threat_families": ["CredentialStuffing-Botnet"],
        "summary": "公网撞库与暴力破解高频源站 IP，多个 WAF 边缘节点已阻断。",
        "passive_dns": [
            {"domain": "auth-check.fastflux.example", "ip": "45.155.205.19", "first_seen": "2026-11-02", "last_seen": "2026-12-06"},
        ],
    },
}

_KNOWN_SUSPICIOUS_IPS = {
    "198.51.100.77": {
        "threat_score": 68,
        "confidence": 0.78,
        "asn": "AS64512",
        "org": "Cloud Edge Probe Pool",
        "country": "US",
        "tags": ["WAF-Probe", "SQLi-Scanner", "Automation"],
        "threat_families": ["Automated-SQLi-Probe"],
        "summary": "公网 SQLi / 敏感路径自动化探测源，建议结合 WAF 阻断记录观察。",
    },
    "203.0.113.99": {
        "threat_score": 62,
        "confidence": 0.74,
        "asn": "AS64513",
        "org": "Bulletproof VPS TestNet",
        "country": "SG",
        "tags": ["DNS-Tunneling", "DGA-Suspect"],
        "threat_families": ["DNSCat2-Suspect"],
        "summary": "疑似 DNS 隧道对端解析服务器，存在高频 TXT 子域请求特征。",
    },
}

_KNOWN_BENIGN_VALUES = {
    "192.0.2.50": ("benign", "企业授权周期性漏洞扫描器出口节点。", ["Authorized-Scanner"]),
    "198.51.100.200": ("benign", "企业授权红蓝对抗演练白名单地址。", ["RedTeam-Allowlist"]),
    "8.8.8.8": ("benign", "Google Public DNS 解析节点。", ["Public-DNS"]),
    "1.1.1.1": ("benign", "Cloudflare Public DNS 解析节点。", ["Public-DNS"]),
    "portal.corp.example": ("benign", "企业对外门户主站域名，归属核心应用资产。", ["Corp-Portal", "DMZ"]),
    "update.corp.example": ("benign", "企业内网/终端软件分发可信域。", ["Trusted-Egress"]),
    "auth-sso.corp.example": ("benign", "企业统一身份认证网关域名。", ["Trusted-Egress", "SSO"]),
}

_CMDB_ASSETS: Dict[str, Dict[str, Any]] = {
    "10.20.14.88": {
        "asset_id": "AST-PROD-007",
        "hostname": "prod-app-07.corp.local",
        "ip": "10.20.14.88",
        "owner": "核心支付业务研发组",
        "owner_contact": "pay-sre@corp.example",
        "tier": "P0-核心生产",
        "zone": "intranet-prod",
        "os": "Windows Server 2022",
        "edr_status": "online",
        "tags": ["VIP-Asset", "Payment-Core", "Internet-Facing-Behind-LB"],
    },
    "prod-app-07.corp.local": {
        "asset_id": "AST-PROD-007",
        "hostname": "prod-app-07.corp.local",
        "ip": "10.20.14.88",
        "owner": "核心支付业务研发组",
        "owner_contact": "pay-sre@corp.example",
        "tier": "P0-核心生产",
        "zone": "intranet-prod",
        "os": "Windows Server 2022",
        "edr_status": "online",
        "tags": ["VIP-Asset", "Payment-Core", "Internet-Facing-Behind-LB"],
    },
    "portal.corp.example": {
        "asset_id": "AST-DMZ-012",
        "hostname": "portal.corp.example",
        "ip": "203.0.113.18",
        "owner": "门户运维团队",
        "owner_contact": "portal-ops@corp.example",
        "tier": "P1-核心门户",
        "zone": "dmz-edge",
        "os": "Linux / Nginx + WAF",
        "edr_status": "online",
        "tags": ["DMZ-Ingress", "VIP-Asset"],
    },
    "10.10.20.15": {
        "asset_id": "AST-CORP-041",
        "hostname": "workstation-fin-15.corp.local",
        "ip": "10.10.20.15",
        "owner": "财务部终端",
        "owner_contact": "it-helpdesk@corp.example",
        "tier": "P2-办公终端",
        "zone": "corp-office",
        "os": "Windows 11 Enterprise",
        "edr_status": "online",
        "tags": ["Finance-Endpoint"],
    },
}


def _detect_ioc_type(value: str, hint: str = "") -> str:
    h = (hint or "").strip().lower()
    if h in ("ip", "ipv4", "ipv6", "domain", "url", "hash", "sha256", "md5", "sha1", "cve", "email", "host", "hostname"):
        if h in ("ipv4", "ipv6"):
            return "ip"
        if h in ("sha256", "md5", "sha1"):
            return "hash"
        if h == "hostname":
            return "host"
        return h
    v = value.strip()
    if re.match(r"^CVE-\d{4}-\d{4,}$", v, re.IGNORECASE):
        return "cve"
    if re.match(r"^[a-fA-F0-9]{64}$", v) or re.match(r"^[a-fA-F0-9]{32}$", v) or re.match(r"^[a-fA-F0-9]{40}$", v):
        return "hash"
    if v.lower().startswith(("http://", "https://")):
        return "url"
    if "@" in v and "." in v.split("@", 1)[1]:
        return "email"
    try:
        ipaddress.ip_address(v)
        return "ip"
    except ValueError:
        pass
    if v.lower().endswith(".corp.local"):
        return "host"
    if "." in v:
        return "domain"
    return "host"


def _is_internal_indicator(value: str, ioc_type: str) -> bool:
    v = value.strip().lower()
    if ioc_type == "ip":
        try:
            ip_obj = ipaddress.ip_address(v)
            return bool(ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local)
        except ValueError:
            return False
    if v.endswith(".corp.local") or v.endswith(".internal") or v in _CMDB_ASSETS:
        return True
    return False


def simulate_asset_lookup(target: str, ts: str = "") -> Dict[str, Any]:
    ts = ts or _now_iso()
    key = (target or "10.20.14.88").strip()
    lower = key.lower()
    matched = None
    for k, record in _CMDB_ASSETS.items():
        if k.lower() == lower:
            matched = dict(record)
            break
    if matched is None:
        is_priv = _is_internal_indicator(key, _detect_ioc_type(key))
        matched = {
            "asset_id": f"AST-AUTO-{abs(hash(lower)) % 900 + 100}",
            "hostname": key if not re.match(r"^\d+\.\d+\.\d+\.\d+$", key) else f"host-{key.replace('.', '-')}.corp.local",
            "ip": key if re.match(r"^\d+\.\d+\.\d+\.\d+$", key) else "10.20.88.19",
            "owner": "内网基础设施组" if is_priv else "外部公网地址（非 CMDB 纳管）",
            "owner_contact": "infra-oncall@corp.example" if is_priv else "external-unknown",
            "tier": "P2-内网常规资产" if is_priv else "External",
            "zone": "intranet" if is_priv else "external",
            "os": "Linux 6.x" if is_priv else "Unknown",
            "edr_status": "online" if is_priv else "unmanaged",
            "tags": ["CMDB-Managed"] if is_priv else ["External-Address"],
        }
    return {
        "tool": "cmdb/lookup_asset",
        "network_zone": "intranet",
        "service_type": "cmdb",
        "target": key,
        "queried_at": ts,
        **matched,
    }


def simulate_whois_lookup(target: str, ts: str = "") -> Dict[str, Any]:
    ts = ts or _now_iso()
    key = (target or "185.220.101.42").strip()
    lower = key.lower()
    if lower in _KNOWN_MALICIOUS_IPS:
        info = _KNOWN_MALICIOUS_IPS[lower]
        return {
            "tool": "out-net/ti/whois_lookup",
            "network_zone": "out-net",
            "service_type": "ti",
            "route": "平台内网 → MCP Gateway → out-net → ti",
            "target": key,
            "asn": info["asn"],
            "org": info["org"],
            "country": info["country"],
            "cidr": "185.220.101.0/24" if lower == "185.220.101.42" else "45.155.205.0/24",
            "abuse_contact": "abuse@ripe-relay.example",
            "created": "2024-03-14",
            "queried_at": ts,
        }
    if lower in _KNOWN_SUSPICIOUS_IPS:
        info = _KNOWN_SUSPICIOUS_IPS[lower]
        return {
            "tool": "out-net/ti/whois_lookup",
            "network_zone": "out-net",
            "service_type": "ti",
            "route": "平台内网 → MCP Gateway → out-net → ti",
            "target": key,
            "asn": info["asn"],
            "org": info["org"],
            "country": info["country"],
            "cidr": f"{key.rsplit('.', 1)[0]}.0/24",
            "abuse_contact": "abuse@cloud-probe.example",
            "created": "2025-01-20",
            "queried_at": ts,
        }
    if _is_internal_indicator(key, _detect_ioc_type(key)):
        return {
            "tool": "out-net/ti/whois_lookup",
            "network_zone": "out-net",
            "service_type": "ti",
            "route": "平台内网 → MCP Gateway → out-net → ti",
            "target": key,
            "asn": "PRIVATE-RFC1918",
            "org": "Enterprise Internal Network",
            "country": "INTERNAL",
            "cidr": "10.0.0.0/8",
            "abuse_contact": "soc@corp.example",
            "created": "2020-01-01",
            "queried_at": ts,
        }
    return {
        "tool": "out-net/ti/whois_lookup",
        "network_zone": "out-net",
        "service_type": "ti",
        "route": "平台内网 → MCP Gateway → out-net → ti",
        "target": key,
        "asn": "AS13335" if key in ("1.1.1.1", "8.8.8.8") else f"AS{40000 + (abs(hash(lower)) % 9000)}",
        "org": "Cloud / Registrar Network" if "." in key else "Unknown",
        "country": "US",
        "registrar": "Example Registrar Inc.",
        "created": "2023-08-11",
        "queried_at": ts,
    }


def simulate_ioc_enrichment(ioc: str, ioc_type: str = "", ts: str = "") -> Dict[str, Any]:
    ts = ts or _now_iso()
    val = (ioc or "").strip()
    lower = val.lower()
    detected_type = _detect_ioc_type(val, hint=ioc_type)
    is_internal = _is_internal_indicator(val, detected_type)

    if lower in _KNOWN_MALICIOUS_IPS:
        info = _KNOWN_MALICIOUS_IPS[lower]
        return {
            "tool": "ti/enrich_ioc",
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": val,
            "ioc_type": detected_type,
            "is_internal": False,
            "reputation": "malicious",
            "confidence": info["confidence"],
            "threat_score": info["threat_score"],
            "asn": info["asn"],
            "org": info["org"],
            "country": info["country"],
            "tags": list(info["tags"]),
            "threat_families": list(info["threat_families"]),
            "passive_dns": list(info["passive_dns"]),
            "sources": [
                {"provider": "MCP-TI-Feed", "verdict": "malicious", "score": info["threat_score"]},
                {"provider": "MCP-PassiveDNS", "verdict": "malicious", "hits": len(info["passive_dns"])},
                {"provider": "MCP-AbuseDB", "verdict": "malicious", "reports": 142},
            ],
            "summary": info["summary"],
            "enriched_at": ts,
        }

    if lower in _KNOWN_SUSPICIOUS_IPS:
        info = _KNOWN_SUSPICIOUS_IPS[lower]
        return {
            "tool": "ti/enrich_ioc",
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": val,
            "ioc_type": detected_type,
            "is_internal": False,
            "reputation": "suspicious",
            "confidence": info["confidence"],
            "threat_score": info["threat_score"],
            "asn": info["asn"],
            "org": info["org"],
            "country": info["country"],
            "tags": list(info["tags"]),
            "threat_families": list(info["threat_families"]),
            "passive_dns": [],
            "sources": [
                {"provider": "MCP-TI-Feed", "verdict": "suspicious", "score": info["threat_score"]},
                {"provider": "MCP-WAF-Intel", "verdict": "suspicious", "reports": 29},
            ],
            "summary": info["summary"],
            "enriched_at": ts,
        }

    if lower in _KNOWN_BENIGN_VALUES:
        rep, summary, tags = _KNOWN_BENIGN_VALUES[lower]
        return {
            "tool": "ti/enrich_ioc",
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": val,
            "ioc_type": detected_type,
            "is_internal": is_internal,
            "reputation": rep,
            "confidence": 0.94,
            "threat_score": 5,
            "asn": "CORP-ALLOWLIST" if is_internal or "corp" in lower else "AS13335",
            "country": "CORP" if is_internal or "corp" in lower else "US",
            "tags": list(tags),
            "threat_families": [],
            "passive_dns": [],
            "sources": [
                {"provider": "MCP-Allowlist-Catalog", "verdict": "benign", "score": 5},
            ],
            "summary": summary,
            "enriched_at": ts,
        }

    if is_internal:
        asset = simulate_asset_lookup(val, ts=ts)
        is_vip = "prod-app-07" in lower or lower == "10.20.14.88"
        return {
            "tool": "ti/enrich_ioc",
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": val,
            "ioc_type": detected_type,
            "is_internal": True,
            "reputation": "suspicious" if is_vip else "benign",
            "confidence": 0.88,
            "threat_score": 55 if is_vip else 12,
            "asn": "PRIVATE-RFC1918",
            "country": "INTERNAL",
            "tags": list(asset.get("tags") or ["Internal-Asset"]),
            "threat_families": [],
            "cmdb_asset": {
                "asset_id": asset.get("asset_id"),
                "hostname": asset.get("hostname"),
                "owner": asset.get("owner"),
                "tier": asset.get("tier"),
                "zone": asset.get("zone"),
                "edr_status": asset.get("edr_status"),
            },
            "sources": [
                {"provider": "MCP-CMDB", "verdict": "matched", "tier": asset.get("tier")},
            ],
            "summary": f"内网 CMDB 匹配资产 {asset.get('hostname')}（{asset.get('tier')} · 负责人 {asset.get('owner')}）。",
            "enriched_at": ts,
        }

    if detected_type == "cve":
        return {
            "tool": "ti/enrich_ioc",
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": val.upper(),
            "ioc_type": "cve",
            "is_internal": False,
            "reputation": "malicious" if "2024" in val or "2025" in val or "2026" in val else "suspicious",
            "confidence": 0.90,
            "threat_score": 88 if "2024" in val or "2025" in val or "2026" in val else 70,
            "cvss": 9.8 if "2024" in val or "2025" in val or "2026" in val else 7.5,
            "tags": ["KEV-Active-Exploit", "RCE-Risk"],
            "threat_families": ["In-The-Wild-Exploitation"],
            "sources": [
                {"provider": "MCP-NVD-Mirror", "cvss": 9.8},
                {"provider": "MCP-CISA-KEV", "listed": True},
            ],
            "summary": f"漏洞情报 {val.upper()} 已纳入高危主动利用清单，建议核查边界与主机受影响组件版本。",
            "enriched_at": ts,
        }

    if (
        "evil" in lower
        or "c2" in lower
        or "mal" in lower
        or lower in ("44d88612fea8a8f36de82e1278abb02f", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
    ):
        return {
            "tool": "ti/enrich_ioc",
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": val,
            "ioc_type": detected_type,
            "is_internal": False,
            "reputation": "malicious",
            "confidence": 0.92,
            "threat_score": 90,
            "asn": "AS209854",
            "country": "RU",
            "tags": ["Malicious-Indicator", "High-Confidence"],
            "threat_families": ["Malware-Loader" if detected_type == "hash" else "C2-Infrastructure"],
            "passive_dns": [
                {"domain": val if detected_type == "domain" else "exfil.evil-example.net", "ip": "185.220.101.42", "first_seen": "2026-11-12", "last_seen": "2026-12-06"},
            ],
            "sources": [
                {"provider": "MCP-TI-Feed", "verdict": "malicious", "score": 90},
                {"provider": "MCP-Sandbox", "verdict": "malicious", "detections": "42/68"},
            ],
            "summary": f"威胁情报命中高危恶意 {detected_type.upper()} 指标，建议立即封禁并排查关联会话。",
            "enriched_at": ts,
        }

    return {
        "tool": "ti/enrich_ioc",
        "network_zone": "intranet",
        "service_type": "ti",
        "ioc": val,
        "ioc_type": detected_type,
        "is_internal": False,
        "reputation": "suspicious" if detected_type in ("url", "domain") and ("login" in lower or "tunnel" in lower) else "unknown",
        "confidence": 0.65,
        "threat_score": 42 if detected_type in ("url", "domain") and ("login" in lower or "tunnel" in lower) else 18,
        "asn": f"AS{30000 + (abs(hash(lower)) % 9000)}" if detected_type in ("ip", "domain") else "",
        "country": "US" if detected_type in ("ip", "domain") else "",
        "tags": ["Observed-External"],
        "threat_families": [],
        "sources": [
            {"provider": "MCP-TI-Feed", "verdict": "unclassified", "score": 18},
        ],
        "summary": "MCP Gateway 暂未命中明确恶意家族标签，已补充基础网络上下文供结合原始日志研判。",
        "enriched_at": ts,
    }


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
        target = str(args.get("target") or "10.20.14.88").strip()
        return simulate_asset_lookup(target, ts=ts)
    if name == "ti/lookup_ioc":
        ioc = str(args.get("ioc") or "185.220.101.42").strip()
        ioc_type = str(args.get("ioc_type") or "").strip().lower()
        enr = simulate_ioc_enrichment(ioc, ioc_type=ioc_type, ts=ts)
        return {
            "tool": name,
            "network_zone": "intranet",
            "service_type": "ti",
            "ioc": enr["ioc"],
            "ioc_type": enr["ioc_type"],
            "verdict": enr["reputation"],
            "confidence": enr["confidence"],
            "threat_score": enr["threat_score"],
            "tags": enr["tags"],
            "summary": enr["summary"],
        }
    if name == "ti/enrich_ioc":
        ioc = str(args.get("ioc") or "").strip()
        ioc_type = str(args.get("ioc_type") or "").strip().lower()
        return simulate_ioc_enrichment(ioc, ioc_type=ioc_type, ts=ts)
    if name == "out-net/ti/query_passive_dns":
        ind = str(args.get("indicator") or "185.220.101.42").strip()
        lower = ind.lower()
        if lower in ("185.220.101.42", "evil-example.net") or "evil" in lower or "c2" in lower:
            records = [
                {"domain": "cdn-update-sync.example", "ip": "185.220.101.42", "first_seen": "2026-10-18", "last_seen": "2026-12-05"},
                {"domain": "exfil-c2.evil-example.net", "ip": "185.220.101.42", "first_seen": "2026-11-10", "last_seen": "2026-12-06"},
            ]
        else:
            records = [
                {"domain": ind if "." in ind and not ind.replace(".", "").isdigit() else f"edge-{abs(hash(ind)) % 90 + 10}.corp-cdn.example", "ip": ind if ind.replace(".", "").isdigit() else "198.51.100.77", "first_seen": "2026-11-01", "last_seen": "2026-12-04"},
            ]
        return {
            "tool": name,
            "network_zone": "out-net",
            "service_type": "ti",
            "route": "平台内网 → MCP Gateway → out-net → ti",
            "indicator": ind,
            "records": records,
        }
    if name == "out-net/ti/whois_lookup":
        target = str(args.get("target") or "").strip()
        return simulate_whois_lookup(target, ts=ts)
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
    if name.startswith("out-net/agent/"):
        return _execute_single_agent_tool(name, args, profile, ts)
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
