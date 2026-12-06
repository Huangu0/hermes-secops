import type {
  AlertItem,
  FollowupNoteType,
  IncidentItem,
  IncidentStatus,
  IncidentTimelineItem,
} from '../../types';

export const INCIDENT_TRANSITIONS: Record<IncidentStatus, IncidentStatus[]> = {
  open: ['triaging', 'containing', 'false_positive', 'closed'],
  triaging: ['containing', 'resolved', 'false_positive', 'closed'],
  containing: ['resolved', 'triaging', 'closed'],
  resolved: ['closed', 'triaging'],
  closed: ['triaging'],
  false_positive: ['triaging'],
};

export const LIFECYCLE_STEPS: Array<{ status: IncidentStatus; label: string }> = [
  { status: 'open', label: '新建待研判' },
  { status: 'triaging', label: '研判分析中' },
  { status: 'containing', label: '遏制处置中' },
  { status: 'resolved', label: '已处置待关闭' },
  { status: 'closed', label: '已关闭' },
];

export const SEVERITY_LABEL: Record<string, string> = {
  critical: '严重',
  high: '高危',
  medium: '中危',
  low: '低危',
};

export const SEVERITY_WEIGHT: Record<string, number> = {
  critical: 4,
  high: 3,
  medium: 2,
  low: 1,
};

export const CATEGORY_LABEL: Record<string, string> = {
  intrusion: '主机入侵',
  malware: '恶意软件',
  c2: 'C2 外联',
  web_attack: 'Web 攻击',
  data_exfil: '数据外泄',
  policy_violation: '策略违规',
  other: '其他',
};

export const SOURCE_TYPE_LABEL: Record<string, string> = {
  alert: '告警升级',
  manual: '人工新建',
  chat: '对话升级',
  conversation: '对话升级',
  playbook: '剧本创建',
  webhook: 'Webhook 接入',
};

export const STATUS_LABEL: Record<string, string> = {
  open: '新建待研判',
  triaging: '研判分析中',
  containing: '遏制处置中',
  resolved: '已处置待关闭',
  closed: '已关闭',
  false_positive: '已定性误报',
};

export const ALERT_STATUS_LABEL: Record<string, string> = {
  new: '待分诊',
  acknowledged: '已确认',
  promoted: '已升级事件',
  suppressed: '已抑制',
};

export const VERDICT_LABEL: Record<string, string> = {
  pending: '待研判',
  true_positive: '真实攻击',
  false_positive: '误报',
  benign_positive: '良性触发',
  suspicious: '高度可疑',
};

export const REPUTATION_LABEL: Record<string, string> = {
  unknown: '未知',
  benign: '良性',
  suspicious: '可疑',
  malicious: '恶意',
};

export const LINK_TYPE_LABEL: Record<string, string> = {
  conversation: '研判对话',
  task: '单次任务',
  swarm: 'Swarm 协作',
  playbook_run: '剧本实例',
  approval: '审批单',
  kb_doc: '知识库复盘',
};

export const FOLLOWUP_NOTE_TYPE_LABEL: Record<FollowupNoteType, string> = {
  manual_note: '人工跟进',
  triage_result: '研判结果',
  remediation_result: '处理结果',
  handoff: '交接/升级说明',
};

export const FOLLOWUP_NOTE_OPTIONS: Array<{ value: FollowupNoteType; label: string }> = [
  { value: 'manual_note', label: '人工跟进' },
  { value: 'triage_result', label: '研判结果' },
  { value: 'remediation_result', label: '处理结果' },
  { value: 'handoff', label: '交接/升级说明' },
];

export const INCIDENT_TASK_STATUS_LABEL: Record<string, string> = {
  pending: '待处置',
  in_progress: '处理中',
  done: '已完成',
};

export const LOOKUP_KEY_TYPE_LABEL: Record<string, string> = {
  ip_cidr: 'IP / CIDR',
  domain: '域名',
  asset: '资产主机',
  hash: '样本哈希',
  mixed: '混合指标',
};

export const RULE_EVENT_LABEL: Record<string, string> = {
  alert_ingest: '告警接入时',
  incident_created: '事件创建时',
};

export const RULE_OP_LABEL: Record<string, string> = {
  eq: '等于',
  neq: '不等于',
  contains: '包含',
  in: '属于列表',
  in_lookup_table: '命中查找表',
};

export const RULE_ACTION_LABEL: Record<string, string> = {
  suppress_alert: '自动抑制告警',
  escalate_severity: '提级严重程度',
  add_tags: '追加标签',
  auto_promote: '自动升级为事件',
  trigger_triage: '自动触发 AI 研判',
  trigger_playbook: '自动执行 SOAR 剧本',
};

export interface FollowupSlashCommandMeta {
  cmd: string;
  usage: string;
  label: string;
  description: string;
}

export const FOLLOWUP_SLASH_COMMANDS: FollowupSlashCommandMeta[] = [
  {
    cmd: '/enrich',
    usage: '/enrich 185.220.101.42',
    label: 'IOC 威胁富化',
    description: '经 MCP Gateway (ti/enrich_ioc) 查询信誉评分并更新证据库',
  },
  {
    cmd: '/whois',
    usage: '/whois 185.220.101.42',
    label: 'Whois / ASN 查询',
    description: '经 MCP Gateway 查询 IP/域名归属 ASN 与注册信息',
  },
  {
    cmd: '/asset',
    usage: '/asset prod-app-07.corp.local',
    label: 'CMDB 资产反查',
    description: '查询资产等级、业务负责人与安全暴露面',
  },
  {
    cmd: '/waf',
    usage: '/waf 185.220.101.42',
    label: 'WAF 阻断日志',
    description: '检索外网 WAF 针对该 IP/域名的近端拦截日志',
  },
  {
    cmd: '/lookup',
    usage: '/lookup 10.20.14.88',
    label: '查找表比对',
    description: '核对目标是否命中扫描器白名单、核心资产或可信外联表',
  },
  {
    cmd: '/triage',
    usage: '/triage 请结合新提取 IOC 复核研判',
    label: '快速 AI 研判',
    description: '直接派发一次结构化 AI 研判任务并追加跟进说明',
  },
];

const FOLLOWUP_EVENT_TYPES = new Set([
  'followup_note',
  'triage_note',
  'remediation_note',
  'handoff_note',
  'comment',
  'agent_finding',
]);

export function isFollowupTimelineEntry(ev: IncidentTimelineItem): boolean {
  if (FOLLOWUP_EVENT_TYPES.has(ev.event_type)) return true;
  return Boolean(ev.detail && ev.detail.is_followup);
}

export function getFollowupNoteType(ev: IncidentTimelineItem): FollowupNoteType {
  const raw = String(ev.detail?.note_type || '').toLowerCase();
  if (
    raw === 'manual_note' ||
    raw === 'triage_result' ||
    raw === 'remediation_result' ||
    raw === 'handoff'
  ) {
    return raw;
  }
  if (ev.event_type === 'triage_note' || ev.event_type === 'agent_finding') return 'triage_result';
  if (ev.event_type === 'remediation_note') return 'remediation_result';
  if (ev.event_type === 'handoff_note') return 'handoff';
  return 'manual_note';
}

export function followupNoteBadgeClass(noteType: FollowupNoteType): string {
  switch (noteType) {
    case 'triage_result':
      return 'border-[#1476ff]/30 bg-blue-50/80 dark:bg-blue-950/30 text-[#1476ff] dark:text-[#6ea8ff]';
    case 'remediation_result':
      return 'border-emerald-500/30 bg-emerald-50/80 dark:bg-emerald-950/30 text-emerald-700 dark:text-emerald-300';
    case 'handoff':
      return 'border-amber-500/30 bg-amber-50/80 dark:bg-amber-950/30 text-amber-700 dark:text-amber-300';
    default:
      return 'border-slate-300/80 dark:border-[#394152] bg-slate-50 dark:bg-[#1c202a] text-slate-700 dark:text-slate-300';
  }
}

export function severityTextClass(sev: string): string {
  switch (sev) {
    case 'critical':
      return 'text-rose-600 dark:text-rose-400 font-semibold';
    case 'high':
      return 'text-orange-600 dark:text-orange-400 font-semibold';
    case 'medium':
      return 'text-amber-600 dark:text-amber-400 font-medium';
    default:
      return 'text-slate-500 dark:text-slate-400';
  }
}

export function statusTextClass(st: string): string {
  switch (st) {
    case 'open':
      return 'text-[#1476ff] dark:text-[#6ea8ff] font-medium';
    case 'triaging':
      return 'text-amber-600 dark:text-amber-400 font-medium';
    case 'containing':
      return 'text-orange-600 dark:text-orange-400 font-medium';
    case 'resolved':
    case 'closed':
      return 'text-emerald-600 dark:text-emerald-400 font-medium';
    case 'false_positive':
      return 'text-slate-500 dark:text-slate-400';
    default:
      return 'text-slate-600 dark:text-slate-300';
  }
}

export function verdictTextClass(v: string): string {
  switch (v) {
    case 'true_positive':
      return 'text-rose-600 dark:text-rose-400 font-semibold';
    case 'suspicious':
      return 'text-amber-600 dark:text-amber-400 font-semibold';
    case 'false_positive':
    case 'benign_positive':
      return 'text-emerald-600 dark:text-emerald-400 font-medium';
    default:
      return 'text-slate-500 dark:text-slate-400';
  }
}

export function reputationTextClass(rep: string): string {
  switch (rep) {
    case 'malicious':
      return 'text-rose-600 dark:text-rose-400 font-semibold';
    case 'suspicious':
      return 'text-amber-600 dark:text-amber-400 font-medium';
    case 'benign':
      return 'text-emerald-600 dark:text-emerald-400';
    default:
      return 'text-slate-500 dark:text-slate-400';
  }
}

export function formatTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16).replace('T', ' ');
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (diffSec < 60) return '刚刚';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  const days = Math.floor(diffSec / 86400);
  if (days < 30) return `${days} 天前`;
  return formatTime(iso).slice(0, 10);
}

export function formatOpenDuration(
  createdAt?: string | null,
  closedAt?: string | null
): string {
  if (!createdAt) return '—';
  const start = new Date(createdAt).getTime();
  const end = closedAt ? new Date(closedAt).getTime() : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end)) return '—';
  const mins = Math.max(1, Math.floor((end - start) / 60000));
  if (mins < 60) return `${mins}m`;
  const hours = mins / 60;
  if (hours < 24) return `${hours.toFixed(1)}h`;
  const days = Math.floor(hours / 24);
  const remHours = Math.floor(hours % 24);
  return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
}

export function defangIocValue(artifactType: string, value: string): string {
  const t = (artifactType || '').toLowerCase();
  if (t === 'url') {
    return value
      .replace(/^https:\/\//i, 'hxxps://')
      .replace(/^http:\/\//i, 'hxxp://')
      .replace(/\./g, '[.]');
  }
  if (t === 'ipv4' || t === 'domain' || t === 'hostname') {
    return value.replace(/\./g, '[.]');
  }
  if (t === 'email') {
    return value.replace('@', '[@]').replace(/\./g, '[.]');
  }
  return value;
}

export interface MergeRecommendation {
  incident: IncidentItem;
  score: number;
  reasons: string[];
}

export function rankMergeIncidents(
  alert: AlertItem,
  openIncidents: IncidentItem[]
): MergeRecommendation[] {
  const alertAsset = (alert.asset || '').trim().toLowerCase();
  const alertIps = [alert.src_ip, alert.dst_ip]
    .map((s) => (s || '').trim().toLowerCase())
    .filter(Boolean);
  const alertMitre = (alert.mitre_technique || '').trim().toLowerCase();
  const alertIocVals = (alert.extracted_iocs || [])
    .map((i) => (i.normalized_value || i.value || '').trim().toLowerCase())
    .filter(Boolean);

  return openIncidents
    .map((inc) => {
      let score = 0;
      const reasons: string[] = [];
      const incAssets = (inc.affected_assets || []).map((a) => a.trim().toLowerCase());
      const incMitres = (inc.mitre_techniques || []).map((m) => m.trim().toLowerCase());
      const incHaystack = `${inc.title} ${inc.summary}`.toLowerCase();

      if (alertAsset && incAssets.includes(alertAsset)) {
        score += 50;
        reasons.push(`命中相同资产 ${alert.asset}`);
      } else if (alertAsset && incHaystack.includes(alertAsset)) {
        score += 25;
        reasons.push(`摘要提及资产 ${alert.asset}`);
      }

      for (const ip of alertIps) {
        if (incAssets.includes(ip) || incHaystack.includes(ip)) {
          score += 35;
          reasons.push(`关联相同 IP ${ip}`);
          break;
        }
      }

      for (const ioc of alertIocVals) {
        if (ioc.length >= 6 && incHaystack.includes(ioc)) {
          score += 30;
          reasons.push(`命中相同 IOC ${ioc.length > 24 ? `${ioc.slice(0, 24)}…` : ioc}`);
          break;
        }
      }

      if (alertMitre && incMitres.includes(alertMitre)) {
        score += 18;
        reasons.push(`命中相同 ATT&CK ${alert.mitre_technique}`);
      }

      return { incident: inc, score, reasons };
    })
    .sort((a, b) => {
      if (b.score !== a.score) return b.score - a.score;
      return (b.incident.updated_at || '').localeCompare(a.incident.updated_at || '');
    });
}
