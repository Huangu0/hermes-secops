<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import {
  AlertTriangle,
  Archive,
  BookOpen,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  ExternalLink,
  FileText,
  Filter,
  GitMerge,
  Layers,
  Link2,
  Loader2,
  MessageSquare,
  Network,
  Play,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShieldAlert,
  Sparkles,
  Workflow,
  X,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  AlertItem,
  AlertSeverity,
  AlertStatus,
  AlertSummaryStats,
  IncidentArtifactItem,
  IncidentDetailPayload,
  IncidentItem,
  IncidentLinkItem,
  IncidentStatus,
  IncidentSummaryStats,
  IncidentVerdictType,
  PendingIncidentLaunch,
  PlaybookItem,
} from '../../types';

const props = defineProps<{
  pendingLaunch?: PendingIncidentLaunch | null;
}>();

const emit = defineEmits<{
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
  (e: 'consumed-launch'): void;
  (e: 'start-incident-chat', incidentId: string): void;
  (e: 'open-conversation', convId: string): void;
  (e: 'open-swarm', swarmId: string): void;
  (e: 'open-task', taskId: string): void;
  (e: 'open-playbook-run', runId: string): void;
  (e: 'open-kb', kbId: string): void;
}>();

// ---- Top-level tab & loading ----
const activeTab = ref<'cases' | 'alerts'>('cases');
const detailSubTab = ref<'iocs' | 'alerts' | 'timeline' | 'links'>('iocs');

const loadingIncidents = ref(false);
const loadingDetail = ref(false);
const loadingAlerts = ref(false);
const actionBusy = ref<string | null>(null);

// ---- Data stores ----
const incidents = ref<IncidentItem[]>([]);
const incidentSummary = ref<IncidentSummaryStats>({
  total_open: 0,
  critical_high: 0,
  pending_approvals: 0,
  new_alerts: 0,
});
const selectedIncidentId = ref<string>('');
const detail = ref<IncidentDetailPayload | null>(null);

const alerts = ref<AlertItem[]>([]);
const alertSummary = ref<AlertSummaryStats>({
  total: 0,
  new: 0,
  acknowledged: 0,
  promoted: 0,
  suppressed: 0,
});

const playbooks = ref<PlaybookItem[]>([]);

// ---- Filters ----
const incFilterStatus = ref('');
const incFilterSeverity = ref('');
const incSearch = ref('');

const alertFilterStatus = ref('');
const alertFilterSeverity = ref('');
const alertFilterSource = ref('');
const alertSearch = ref('');

// ---- Detail interactions ----
const commentInput = ref('');
const sendingComment = ref(false);
const selectedIocValues = ref<string[]>([]);
const expandedAlertRaw = ref<Record<string, boolean>>({});
const approvalComments = ref<Record<string, string>>({});

// Manual IOC add
const newIocType = ref('ipv4');
const newIocValue = ref('');
const newIocReputation = ref('suspicious');
const addingIoc = ref(false);

// Inline Verdict editor
const editingVerdict = ref(false);
const verdictForm = ref<{
  verdict: IncidentVerdictType;
  confidence: number;
  summary: string;
  evidenceText: string;
  actionsText: string;
}>({
  verdict: 'true_positive',
  confidence: 85,
  summary: '',
  evidenceText: '',
  actionsText: '',
});

// Inline Resolution editor
const editingResolution = ref(false);
const resolutionDraft = ref('');

// ---- Modals ----
const showCreateIncidentModal = ref(false);
const createIncForm = ref({
  title: '',
  severity: 'high' as AlertSeverity,
  category: 'intrusion',
  assetsText: '',
  summary: '',
});

const showCreateAlertModal = ref(false);
const createAlertForm = ref({
  title: '',
  source: 'edr',
  severity: 'high' as AlertSeverity,
  rule_id: '',
  rule_name: '',
  asset: '',
  src_ip: '',
  dst_ip: '',
  mitre_tactic: '',
  mitre_technique: '',
  description: '',
  auto_promote: false,
});

const mergeAlertTarget = ref<AlertItem | null>(null);
const mergeIncidentId = ref('');

const showPlaybookModal = ref(false);
const selectedPlaybookId = ref('tpl-pb-high-risk-triage');
const playbookUseSelectedIocs = ref(false);

// ---- State machine & display helpers ----
const INCIDENT_TRANSITIONS: Record<IncidentStatus, IncidentStatus[]> = {
  open: ['triaging', 'containing', 'false_positive', 'closed'],
  triaging: ['containing', 'resolved', 'false_positive', 'closed'],
  containing: ['resolved', 'triaging', 'closed'],
  resolved: ['closed', 'triaging'],
  closed: ['triaging'],
  false_positive: ['triaging'],
};

const SEVERITY_LABEL: Record<string, string> = {
  critical: '严重',
  high: '高危',
  medium: '中危',
  low: '低危',
};

const STATUS_LABEL: Record<string, string> = {
  open: '新建待研判',
  triaging: '研判分析中',
  containing: '遏制处置中',
  resolved: '已处置待关闭',
  closed: '已关闭',
  false_positive: '已定性误报',
};

const ALERT_STATUS_LABEL: Record<AlertStatus, string> = {
  new: '待分诊',
  acknowledged: '已确认',
  promoted: '已升级事件',
  suppressed: '已抑制',
};

const VERDICT_LABEL: Record<string, string> = {
  pending: '待研判',
  true_positive: '真实攻击',
  false_positive: '误报',
  benign_positive: '良性触发',
  suspicious: '高度可疑',
};

const REPUTATION_LABEL: Record<string, string> = {
  unknown: '未知',
  benign: '良性',
  suspicious: '可疑',
  malicious: '恶意',
};

const LINK_TYPE_LABEL: Record<string, string> = {
  conversation: '研判对话',
  task: '单次任务',
  swarm: 'Swarm 协作',
  playbook_run: '剧本实例',
  approval: '审批单',
  kb_doc: '知识库复盘',
};

function severityTextClass(sev: string): string {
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

function statusTextClass(st: string): string {
  switch (st) {
    case 'open':
      return 'text-[#1476ff] dark:text-[#6ea8ff]';
    case 'triaging':
      return 'text-amber-600 dark:text-amber-400';
    case 'containing':
      return 'text-orange-600 dark:text-orange-400';
    case 'resolved':
    case 'closed':
      return 'text-emerald-600 dark:text-emerald-400';
    case 'false_positive':
      return 'text-slate-500 dark:text-slate-400';
    default:
      return 'text-slate-600 dark:text-slate-300';
  }
}

function verdictTextClass(v: string): string {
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

function reputationTextClass(rep: string): string {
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

function formatTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16).replace('T', ' ');
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const activeIncident = computed(() => detail.value?.incident || null);

const legalStatusOptions = computed<IncidentStatus[]>(() => {
  const cur = activeIncident.value?.status;
  if (!cur) return [];
  return [cur, ...(INCIDENT_TRANSITIONS[cur] || [])];
});

const pendingApprovals = computed(() =>
  (detail.value?.approvals || []).filter((a) => a.status === 'pending')
);

const openIncidentsForMerge = computed(() =>
  incidents.value.filter((i) => !['closed', 'false_positive'].includes(i.status))
);

// ---- Data loaders ----
async function loadIncidents(selectId?: string) {
  loadingIncidents.value = true;
  try {
    const res = await platformApi.listIncidents({
      status: incFilterStatus.value || undefined,
      severity: incFilterSeverity.value || undefined,
      q: incSearch.value.trim() || undefined,
    });
    incidents.value = res.items;
    incidentSummary.value = res.summary;

    const targetId =
      selectId ||
      (selectedIncidentId.value &&
      res.items.some((i) => i.id === selectedIncidentId.value)
        ? selectedIncidentId.value
        : res.items[0]?.id || '');

    if (targetId) {
      await selectIncident(targetId);
    } else {
      selectedIncidentId.value = '';
      detail.value = null;
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载安全事件失败', 'warn');
  } finally {
    loadingIncidents.value = false;
  }
}

async function selectIncident(incidentId: string) {
  selectedIncidentId.value = incidentId;
  loadingDetail.value = true;
  selectedIocValues.value = [];
  editingVerdict.value = false;
  editingResolution.value = false;
  try {
    const res = await platformApi.getIncidentDetail(incidentId);
    detail.value = res;
    resolutionDraft.value = res.incident.resolution_summary || '';
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载事件详情失败', 'warn');
  } finally {
    loadingDetail.value = false;
  }
}

async function loadAlerts() {
  loadingAlerts.value = true;
  try {
    const res = await platformApi.listAlerts({
      status: alertFilterStatus.value || undefined,
      severity: alertFilterSeverity.value || undefined,
      source: alertFilterSource.value || undefined,
      q: alertSearch.value.trim() || undefined,
    });
    alerts.value = res.items;
    alertSummary.value = res.summary;
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载告警队列失败', 'warn');
  } finally {
    loadingAlerts.value = false;
  }
}

async function loadPlaybooks() {
  try {
    const res = await platformApi.listPlaybooks();
    playbooks.value = res.items;
    if (
      res.items.length > 0 &&
      !res.items.some((p) => p.id === selectedPlaybookId.value)
    ) {
      selectedPlaybookId.value = res.items[0].id;
    }
  } catch {
    playbooks.value = [];
  }
}

async function refreshAll() {
  await Promise.all([loadIncidents(selectedIncidentId.value || undefined), loadAlerts()]);
}

// ---- Incident mutations ----
async function handleStatusChange(newStatus: string) {
  if (!activeIncident.value || newStatus === activeIncident.value.status) return;
  actionBusy.value = 'status';
  try {
    await platformApi.patchIncident(activeIncident.value.id, { status: newStatus });
    emit('toast', `事件状态已流转至「${STATUS_LABEL[newStatus] || newStatus}」`, 'success');
    await loadIncidents(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '状态流转失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleSeverityChange(newSeverity: string) {
  if (!activeIncident.value || newSeverity === activeIncident.value.severity) return;
  actionBusy.value = 'severity';
  try {
    await platformApi.patchIncident(activeIncident.value.id, { severity: newSeverity });
    emit('toast', `事件级别已调整为「${SEVERITY_LABEL[newSeverity] || newSeverity}」`, 'success');
    await loadIncidents(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '级别更新失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function saveResolutionSummary() {
  if (!activeIncident.value) return;
  actionBusy.value = 'resolution';
  try {
    await platformApi.patchIncident(activeIncident.value.id, {
      resolution_summary: resolutionDraft.value.trim(),
    });
    editingResolution.value = false;
    emit('toast', '处置结论已保存', 'success');
    await selectIncident(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '保存处置结论失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

function openVerdictEditor() {
  const inc = activeIncident.value;
  if (!inc) return;
  const vd = inc.verdict_detail || {};
  verdictForm.value = {
    verdict: (inc.verdict === 'pending' ? 'true_positive' : inc.verdict) as IncidentVerdictType,
    confidence: Math.round((inc.verdict_confidence ?? 0.85) * 100),
    summary: vd.summary || '',
    evidenceText: (vd.evidence || []).join('\n'),
    actionsText: (vd.recommended_actions || []).join('\n'),
  };
  editingVerdict.value = true;
}

async function submitVerdict() {
  if (!activeIncident.value) return;
  if (!verdictForm.value.summary.trim()) {
    emit('toast', '请填写研判摘要', 'warn');
    return;
  }
  actionBusy.value = 'verdict';
  try {
    await platformApi.updateIncidentVerdict(activeIncident.value.id, {
      verdict: verdictForm.value.verdict,
      confidence: Math.max(0, Math.min(1, verdictForm.value.confidence / 100)),
      summary: verdictForm.value.summary.trim(),
      evidence: verdictForm.value.evidenceText
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean),
      recommended_actions: verdictForm.value.actionsText
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean),
    });
    editingVerdict.value = false;
    emit('toast', '研判结论已写回事件', 'success');
    await loadIncidents(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '更新研判失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleSendComment() {
  if (!activeIncident.value || !commentInput.value.trim()) return;
  sendingComment.value = true;
  try {
    const res = await platformApi.addIncidentComment(
      activeIncident.value.id,
      commentInput.value.trim()
    );
    commentInput.value = '';
    const msg =
      res.extracted_iocs_added > 0
        ? `已记录调查笔记，并自动提取 ${res.extracted_iocs_added} 条新 IOC`
        : '已记录调查笔记';
    emit('toast', msg, 'success');
    await selectIncident(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '提交评论失败', 'warn');
  } finally {
    sendingComment.value = false;
  }
}

async function handleAddIoc() {
  if (!activeIncident.value || !newIocValue.value.trim()) return;
  addingIoc.value = true;
  try {
    await platformApi.upsertIncidentArtifacts(activeIncident.value.id, [
      {
        artifact_type: newIocType.value,
        value: newIocValue.value.trim(),
        reputation: newIocReputation.value,
        source: 'manual',
      },
    ]);
    newIocValue.value = '';
    emit('toast', '已登记 IOC 指标', 'success');
    await selectIncident(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '添加 IOC 失败', 'warn');
  } finally {
    addingIoc.value = false;
  }
}

async function handleIocReputationChange(art: IncidentArtifactItem, rep: string) {
  if (!activeIncident.value || rep === art.reputation) return;
  try {
    await platformApi.upsertIncidentArtifacts(activeIncident.value.id, [
      {
        artifact_type: art.artifact_type,
        value: art.value,
        reputation: rep,
        source: art.source || 'manual',
      },
    ]);
    emit('toast', `IOC ${art.value} 信誉已标记为「${REPUTATION_LABEL[rep] || rep}」`, 'success');
    await selectIncident(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '更新 IOC 信誉失败', 'warn');
  }
}

function toggleIocSelection(val: string) {
  if (selectedIocValues.value.includes(val)) {
    selectedIocValues.value = selectedIocValues.value.filter((v) => v !== val);
  } else {
    selectedIocValues.value = [...selectedIocValues.value, val];
  }
}

// ---- Cross-engine actions ----
async function handleTriggerTriage(mode: 'single' | 'swarm') {
  if (!activeIncident.value) return;
  actionBusy.value = mode;
  try {
    const res = await platformApi.triggerIncidentTriage(activeIncident.value.id, {
      mode,
    });
    if (mode === 'single') {
      emit(
        'toast',
        `已发起结构化 AI 研判任务 ${res.task?.task_id || ''}`,
        'success'
      );
    } else {
      emit(
        'toast',
        `已启动多智能体 Swarm 联合会诊 ${res.swarm?.id || ''}`,
        'success'
      );
    }
    await loadIncidents(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '发起智能体研判失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

function openPlaybookLauncher(forBatchIocs = false) {
  playbookUseSelectedIocs.value = forBatchIocs;
  if (forBatchIocs) {
    const batchPb = playbooks.value.find((p) => p.id === 'tpl-pb-batch-ioc-hunt');
    if (batchPb) selectedPlaybookId.value = batchPb.id;
  } else if (!selectedPlaybookId.value && playbooks.value.length > 0) {
    selectedPlaybookId.value = playbooks.value[0].id;
  }
  showPlaybookModal.value = true;
}

async function handleRunPlaybook() {
  if (!activeIncident.value || !selectedPlaybookId.value) return;
  actionBusy.value = 'playbook';
  try {
    const res = await platformApi.triggerIncidentPlaybook(activeIncident.value.id, {
      playbook_id: selectedPlaybookId.value,
      selected_iocs: playbookUseSelectedIocs.value ? selectedIocValues.value : undefined,
    });
    showPlaybookModal.value = false;
    emit('toast', `已启动剧本实例 ${res.run.id}`, 'success');
    await loadIncidents(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '触发剧本失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleDecideApproval(
  approvalId: string,
  decision: 'approve' | 'reject'
) {
  if (!activeIncident.value) return;
  actionBusy.value = `approval-${approvalId}`;
  try {
    const comment = (approvalComments.value[approvalId] || '').trim();
    await platformApi.decidePlaybookApproval(approvalId, {
      decision,
      comment: comment || (decision === 'approve' ? '事件中心一键批准处置' : '事件中心驳回处置'),
    });
    emit(
      'toast',
      decision === 'approve' ? '已批准高危处置并恢复剧本执行' : '已驳回处置请求',
      'success'
    );
    await loadIncidents(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '审批操作失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleArchiveKb() {
  if (!activeIncident.value) return;
  actionBusy.value = 'kb';
  try {
    await platformApi.archiveIncidentToKb(activeIncident.value.id, 'kb-soc-runbooks');
    emit('toast', '复盘报告已沉淀至「SOC 应急处置手册」知识库', 'success');
    await selectIncident(activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '归档知识库失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

function handleOpenLink(link: IncidentLinkItem) {
  if (link.link_type === 'conversation') {
    emit('open-conversation', link.target_id);
  } else if (link.link_type === 'swarm') {
    emit('open-swarm', link.target_id);
  } else if (link.link_type === 'task') {
    emit('open-task', link.target_id);
  } else if (link.link_type === 'playbook_run') {
    emit('open-playbook-run', link.target_id);
  } else if (link.link_type === 'approval') {
    const runId = String(link.meta?.run_id || '');
    if (runId) emit('open-playbook-run', runId);
  } else if (link.link_type === 'kb_doc') {
    emit('open-kb', String(link.meta?.kb_id || 'kb-soc-runbooks'));
  }
}

// ---- Create Incident modal ----
async function submitCreateIncident() {
  if (!createIncForm.value.title.trim()) {
    emit('toast', '请填写事件标题', 'warn');
    return;
  }
  actionBusy.value = 'create-inc';
  try {
    const assets = createIncForm.value.assetsText
      .split(/[,，\n]/)
      .map((s) => s.trim())
      .filter(Boolean);
    const res = await platformApi.createIncident({
      title: createIncForm.value.title.trim(),
      severity: createIncForm.value.severity,
      category: createIncForm.value.category,
      summary: createIncForm.value.summary.trim(),
      affected_assets: assets,
    });
    showCreateIncidentModal.value = false;
    createIncForm.value = {
      title: '',
      severity: 'high',
      category: 'intrusion',
      assetsText: '',
      summary: '',
    };
    activeTab.value = 'cases';
    emit('toast', `已创建安全事件 ${res.incident.id}`, 'success');
    await loadIncidents(res.incident.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '创建事件失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

// ---- Alert queue mutations ----
function fillSampleAlert() {
  createAlertForm.value = {
    title: 'EDR 检测到可疑 certutil 下载载荷并尝试外联 C2',
    source: 'edr',
    severity: 'high',
    rule_id: 'EDR-CERTUTIL-882',
    rule_name: 'LOLBin Certutil Download',
    asset: 'srv-app-04.corp.internal',
    src_ip: '10.24.8.41',
    dst_ip: '198.51.100.77',
    mitre_tactic: 'Command and Control',
    mitre_technique: 'T1105',
    description:
      '检测到进程 certutil.exe 从 hxxp://198[.]51[.]100[.]77/stage.bin 下载载荷，样本 SHA256: 44d88612fea8a8f36de82e1278abb02f44d88612fea8a8f36de82e1278abb02f，关联漏洞 CVE-2024-3400。',
    auto_promote: false,
  };
}

async function submitCreateAlert() {
  if (!createAlertForm.value.title.trim()) {
    emit('toast', '请填写告警标题', 'warn');
    return;
  }
  actionBusy.value = 'create-alert';
  try {
    const res = await platformApi.createAlert({
      title: createAlertForm.value.title.trim(),
      source: createAlertForm.value.source || 'siem',
      severity: createAlertForm.value.severity,
      rule_id: createAlertForm.value.rule_id.trim(),
      rule_name: createAlertForm.value.rule_name.trim(),
      asset: createAlertForm.value.asset.trim(),
      src_ip: createAlertForm.value.src_ip.trim(),
      dst_ip: createAlertForm.value.dst_ip.trim(),
      mitre_tactic: createAlertForm.value.mitre_tactic.trim(),
      mitre_technique: createAlertForm.value.mitre_technique.trim(),
      description: createAlertForm.value.description.trim(),
      auto_promote: createAlertForm.value.auto_promote,
    });
    showCreateAlertModal.value = false;
    createAlertForm.value = {
      title: '',
      source: 'edr',
      severity: 'high',
      rule_id: '',
      rule_name: '',
      asset: '',
      src_ip: '',
      dst_ip: '',
      mitre_tactic: '',
      mitre_technique: '',
      description: '',
      auto_promote: false,
    };
    const msg = res.folded
      ? `命中指纹折叠：告警 ${res.alert.id} 计数已累计至 ${res.alert.hit_count} 次`
      : res.incident
        ? `已接入告警并自动升级为事件 ${res.incident.id}`
        : `已接入新告警 ${res.alert.id}（提取 ${res.alert.extracted_iocs.length} 条 IOC）`;
    emit('toast', msg, 'success');
    await Promise.all([loadAlerts(), loadIncidents(res.incident?.id || selectedIncidentId.value || undefined)]);
    if (res.incident) {
      activeTab.value = 'cases';
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '录入告警失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handlePromoteAlertNew(alert: AlertItem) {
  actionBusy.value = `promote-${alert.id}`;
  try {
    const res = await platformApi.promoteAlert(alert.id, {});
    emit('toast', `告警已升级为安全事件 ${res.incident.id}`, 'success');
    activeTab.value = 'cases';
    await Promise.all([loadAlerts(), loadIncidents(res.incident.id)]);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '升级事件失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

function openMergeModal(alert: AlertItem) {
  mergeAlertTarget.value = alert;
  mergeIncidentId.value = openIncidentsForMerge.value[0]?.id || '';
}

async function confirmMergeAlert() {
  if (!mergeAlertTarget.value || !mergeIncidentId.value) return;
  actionBusy.value = 'merge-alert';
  try {
    const res = await platformApi.promoteAlert(mergeAlertTarget.value.id, {
      target_incident_id: mergeIncidentId.value,
    });
    mergeAlertTarget.value = null;
    emit('toast', `告警已归并至事件 ${res.incident.id}`, 'success');
    activeTab.value = 'cases';
    await Promise.all([loadAlerts(), loadIncidents(res.incident.id)]);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '归并告警失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleToggleSuppressAlert(alert: AlertItem) {
  const nextStatus = alert.status === 'suppressed' ? 'new' : 'suppressed';
  actionBusy.value = `suppress-${alert.id}`;
  try {
    await platformApi.patchAlert(alert.id, { status: nextStatus });
    emit(
      'toast',
      nextStatus === 'suppressed' ? '告警已标记抑制' : '告警已重新激活',
      'info'
    );
    await Promise.all([loadAlerts(), loadIncidents(selectedIncidentId.value || undefined)]);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '更新告警状态失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

function jumpToIncident(incidentId: string) {
  activeTab.value = 'cases';
  selectIncident(incidentId);
}

// ---- Launch sync ----
watch(
  () => props.pendingLaunch,
  async (launch) => {
    if (!launch) return;
    if (launch.action === 'open' && launch.incidentId) {
      activeTab.value = 'cases';
      await loadIncidents(launch.incidentId);
    } else if (launch.action === 'create') {
      createIncForm.value.title = launch.title || '';
      createIncForm.value.summary = launch.summary || '';
      showCreateIncidentModal.value = true;
    }
    emit('consumed-launch');
  },
  { immediate: true }
);

watch([incFilterStatus, incFilterSeverity], () => {
  loadIncidents();
});

watch([alertFilterStatus, alertFilterSeverity, alertFilterSource], () => {
  loadAlerts();
});

onMounted(async () => {
  await Promise.all([
    loadIncidents(props.pendingLaunch?.incidentId),
    loadAlerts(),
    loadPlaybooks(),
  ]);
});
</script>

<template>
  <div class="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden bg-[#f5f7fb] dark:bg-[#111318]">
    <!-- Top Workspace Header + Flat 4-Metric Strip -->
    <div
      class="shrink-0 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c]"
    >
      <div class="px-5 h-12 flex items-center justify-between gap-4 border-b border-slate-100 dark:border-[#232836]">
        <div class="flex items-center gap-4 min-w-0">
          <div class="flex items-center gap-2 shrink-0">
            <ShieldAlert class="w-4 h-4 text-[#1476ff]" />
            <h1 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100 whitespace-nowrap">
              安全事件中心
            </h1>
          </div>

          <!-- Interactive Segmented Tabs -->
          <div
            class="inline-flex items-center rounded-md bg-slate-100 dark:bg-[#111318] p-0.5 border border-slate-200/80 dark:border-[#2a2f3c]"
          >
            <button
              type="button"
              :class="[
                'px-3 py-1 rounded text-[12px] font-medium transition-colors inline-flex items-center gap-1.5',
                activeTab === 'cases'
                  ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
              ]"
              @click="activeTab = 'cases'"
            >
              <span>安全事件</span>
              <span class="font-mono text-[11px] tabular-nums text-slate-400">
                {{ incidents.length }}
              </span>
            </button>
            <button
              type="button"
              :class="[
                'px-3 py-1 rounded text-[12px] font-medium transition-colors inline-flex items-center gap-1.5',
                activeTab === 'alerts'
                  ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
              ]"
              @click="activeTab = 'alerts'"
            >
              <span>告警队列</span>
              <span class="font-mono text-[11px] tabular-nums text-slate-400">
                {{ alertSummary.total }}
              </span>
            </button>
          </div>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <button
            type="button"
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1.5"
            @click="refreshAll"
          >
            <RefreshCw class="w-3.5 h-3.5" />
            <span>刷新</span>
          </button>
          <button
            v-if="activeTab === 'cases'"
            type="button"
            class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5"
            @click="showCreateIncidentModal = true"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>新建事件</span>
          </button>
          <button
            v-else
            type="button"
            class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5"
            @click="showCreateAlertModal = true"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>模拟告警接入</span>
          </button>
        </div>
      </div>

      <!-- Compact Single-Row KPI Strip -->
      <div class="grid grid-cols-2 sm:grid-cols-4 divide-x divide-slate-200 dark:divide-[#2a2f3c]">
        <div class="px-5 py-2.5 flex items-baseline justify-between gap-2">
          <span class="text-[12px] text-slate-500 dark:text-slate-400">未闭环事件</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">
            {{ incidentSummary.total_open }}
          </span>
        </div>
        <div class="px-5 py-2.5 flex items-baseline justify-between gap-2">
          <span class="text-[12px] text-slate-500 dark:text-slate-400">严重 / 高危</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-rose-600 dark:text-rose-400">
            {{ incidentSummary.critical_high }}
          </span>
        </div>
        <div class="px-5 py-2.5 flex items-baseline justify-between gap-2">
          <span class="text-[12px] text-slate-500 dark:text-slate-400">待审批处置</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-amber-600 dark:text-amber-400">
            {{ incidentSummary.pending_approvals }}
          </span>
        </div>
        <button
          type="button"
          class="px-5 py-2.5 flex items-baseline justify-between gap-2 text-left hover:bg-slate-50 dark:hover:bg-[#1e2330] transition-colors"
          @click="activeTab = 'alerts'"
        >
          <span class="text-[12px] text-slate-500 dark:text-slate-400">待分诊新告警</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-[#1476ff] dark:text-[#6ea8ff]">
            {{ incidentSummary.new_alerts }}
          </span>
        </button>
      </div>
    </div>

    <!-- ==================== TAB 1: CASES (MASTER-DETAIL) ==================== -->
    <div v-if="activeTab === 'cases'" class="flex-1 flex min-h-0 overflow-hidden">
      <!-- Left Incident List Rail -->
      <aside
        class="w-[340px] shrink-0 bg-white dark:bg-[#181b22] border-r border-slate-200 dark:border-[#2a2f3c] flex flex-col min-h-0"
      >
        <div class="p-3 border-b border-slate-200 dark:border-[#2a2f3c] space-y-2">
          <div class="relative">
            <Search
              class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2"
            />
            <input
              v-model="incSearch"
              type="text"
              placeholder="检索事件 ID、标题、资产..."
              class="w-full h-8 pl-8 pr-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
              @keyup.enter="loadIncidents()"
            />
          </div>
          <div class="grid grid-cols-2 gap-1.5">
            <select
              v-model="incFilterStatus"
              class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[11.5px] focus:outline-none focus:border-[#1476ff]"
            >
              <option value="">全部状态</option>
              <option value="open">新建待研判</option>
              <option value="triaging">研判分析中</option>
              <option value="containing">遏制处置中</option>
              <option value="resolved">已处置待关闭</option>
              <option value="closed">已关闭</option>
              <option value="false_positive">已定性误报</option>
            </select>
            <select
              v-model="incFilterSeverity"
              class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[11.5px] focus:outline-none focus:border-[#1476ff]"
            >
              <option value="">全部级别</option>
              <option value="critical">严重</option>
              <option value="high">高危</option>
              <option value="medium">中危</option>
              <option value="low">低危</option>
            </select>
          </div>
        </div>

        <div class="flex-1 min-h-0 overflow-y-auto divide-y divide-slate-100 dark:divide-[#232836]">
          <div
            v-if="loadingIncidents"
            class="py-10 text-center text-[12px] text-slate-400 inline-flex items-center justify-center w-full gap-1.5"
          >
            <Loader2 class="w-3.5 h-3.5 animate-spin" />
            <span>正在加载事件列表...</span>
          </div>
          <div
            v-else-if="incidents.length === 0"
            class="py-10 px-4 text-center text-[12px] text-slate-400"
          >
            暂无匹配的安全事件
          </div>
          <button
            v-for="inc in incidents"
            :key="inc.id"
            type="button"
            :class="[
              'w-full text-left px-3.5 py-3 transition-colors space-y-1.5',
              selectedIncidentId === inc.id
                ? 'bg-[#1476ff]/8 dark:bg-[#3b8bff]/12'
                : 'hover:bg-slate-50 dark:hover:bg-[#1e2330]',
            ]"
            @click="selectIncident(inc.id)"
          >
            <div class="flex items-center justify-between gap-2 text-[11px]">
              <span class="font-mono text-slate-400 truncate">{{ inc.id }}</span>
              <span :class="['shrink-0', severityTextClass(inc.severity)]">
                {{ SEVERITY_LABEL[inc.severity] || inc.severity }} · {{ inc.priority }}
              </span>
            </div>
            <div class="text-[13px] font-medium text-slate-900 dark:text-slate-100 line-clamp-2 leading-snug">
              {{ inc.title }}
            </div>
            <div class="flex items-center justify-between gap-2 text-[11px] text-slate-500 dark:text-slate-400">
              <div class="flex items-center gap-1.5 truncate">
                <span :class="statusTextClass(inc.status)">
                  {{ STATUS_LABEL[inc.status] || inc.status }}
                </span>
                <span>·</span>
                <span :class="verdictTextClass(inc.verdict)">
                  {{ VERDICT_LABEL[inc.verdict] || inc.verdict }}
                </span>
              </div>
              <span class="font-mono tabular-nums shrink-0 text-slate-400">
                {{ inc.alert_count }} 告警 · {{ inc.ioc_count }} IOC
              </span>
            </div>
            <div
              v-if="(inc.pending_approval_count || 0) > 0"
              class="text-[11px] text-amber-600 dark:text-amber-400 font-medium inline-flex items-center gap-1"
            >
              <AlertTriangle class="w-3 h-3" />
              <span>{{ inc.pending_approval_count }} 项高危动作待审批</span>
            </div>
          </button>
        </div>
      </aside>

      <!-- Right Incident Detail Stage -->
      <section class="flex-1 min-w-0 min-h-0 overflow-y-auto">
        <div
          v-if="loadingDetail && !activeIncident"
          class="h-full flex items-center justify-center text-[13px] text-slate-400 gap-2"
        >
          <Loader2 class="w-4 h-4 animate-spin" />
          <span>加载事件上下文...</span>
        </div>

        <div
          v-else-if="!activeIncident || !detail"
          class="h-full flex flex-col items-center justify-center text-slate-400 gap-2 p-8"
        >
          <ShieldAlert class="w-8 h-8 opacity-40" />
          <p class="text-[13px]">请从左侧选择一个安全事件，或点击右上角新建事件</p>
        </div>

        <div v-else class="p-5 space-y-4 max-w-[1200px]">
          <!-- Case Header -->
          <div class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg p-4 space-y-3">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="space-y-1 min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2 text-[11.5px] text-slate-500 dark:text-slate-400">
                  <span class="font-mono text-slate-600 dark:text-slate-300">{{ activeIncident.id }}</span>
                  <span>·</span>
                  <span>分类：{{ activeIncident.category }}</span>
                  <span>·</span>
                  <span>来源：{{ activeIncident.source_type }}</span>
                  <span>·</span>
                  <span class="font-mono tabular-nums">更新于 {{ formatTime(activeIncident.updated_at) }}</span>
                </div>
                <h2 class="text-[16px] font-semibold text-slate-900 dark:text-slate-100 leading-snug">
                  {{ activeIncident.title }}
                </h2>
              </div>

              <!-- State Machine & Severity Controls -->
              <div class="flex items-center gap-2 shrink-0">
                <select
                  :value="activeIncident.severity"
                  :disabled="actionBusy === 'severity'"
                  class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] font-medium focus:outline-none focus:border-[#1476ff]"
                  @change="handleSeverityChange(($event.target as HTMLSelectElement).value)"
                >
                  <option value="critical">严重 (P0)</option>
                  <option value="high">高危 (P1)</option>
                  <option value="medium">中危 (P2)</option>
                  <option value="low">低危 (P3)</option>
                </select>
                <select
                  :value="activeIncident.status"
                  :disabled="actionBusy === 'status'"
                  class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] font-medium focus:outline-none focus:border-[#1476ff]"
                  @change="handleStatusChange(($event.target as HTMLSelectElement).value)"
                >
                  <option
                    v-for="st in legalStatusOptions"
                    :key="st"
                    :value="st"
                  >
                    {{ STATUS_LABEL[st] || st }}
                  </option>
                </select>
              </div>
            </div>

            <!-- Cross-Engine Action Toolbar -->
            <div class="pt-3 border-t border-slate-100 dark:border-[#232836] flex flex-wrap items-center gap-2">
              <button
                type="button"
                class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5"
                @click="emit('start-incident-chat', activeIncident.id)"
              >
                <MessageSquare class="w-3.5 h-3.5" />
                <span>对话深挖</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 disabled:opacity-50"
                @click="handleTriggerTriage('single')"
              >
                <Loader2 v-if="actionBusy === 'single'" class="w-3.5 h-3.5 animate-spin" />
                <Bot v-else class="w-3.5 h-3.5 text-[#1476ff]" />
                <span>AI 结构化研判</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 disabled:opacity-50"
                @click="handleTriggerTriage('swarm')"
              >
                <Loader2 v-if="actionBusy === 'swarm'" class="w-3.5 h-3.5 animate-spin" />
                <Network v-else class="w-3.5 h-3.5 text-[#1476ff]" />
                <span>Swarm 联合会诊</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 disabled:opacity-50"
                @click="openPlaybookLauncher(false)"
              >
                <Workflow class="w-3.5 h-3.5 text-amber-500" />
                <span>触发 SOAR 剧本</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 disabled:opacity-50"
                @click="handleArchiveKb"
              >
                <Loader2 v-if="actionBusy === 'kb'" class="w-3.5 h-3.5 animate-spin" />
                <BookOpen v-else class="w-3.5 h-3.5 text-emerald-500" />
                <span>归档复盘至知识库</span>
              </button>
            </div>
          </div>

          <!-- Pending Approval Gate Strip (DBOS Unified Approvals) -->
          <div
            v-for="ap in pendingApprovals"
            :key="ap.id"
            class="bg-amber-50/80 dark:bg-amber-950/25 border border-amber-300/80 dark:border-amber-800/60 rounded-lg p-4 space-y-2.5"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex items-center gap-2 text-[13px] font-semibold text-amber-800 dark:text-amber-300">
                <AlertTriangle class="w-4 h-4 shrink-0" />
                <span>待审批高危处置 · {{ ap.playbook_name }}</span>
                <span class="font-mono text-[11px] font-normal opacity-80">{{ ap.id }}</span>
              </div>
              <button
                type="button"
                class="text-[11.5px] text-amber-700 dark:text-amber-300 hover:underline inline-flex items-center gap-1"
                @click="emit('open-playbook-run', ap.run_id)"
              >
                <span>查看剧本实例</span>
                <ExternalLink class="w-3 h-3" />
              </button>
            </div>
            <p class="text-[12.5px] text-slate-700 dark:text-slate-200">
              {{ ap.action_summary || ap.node_label }}
            </p>
            <div class="flex flex-wrap items-center gap-2">
              <input
                v-model="approvalComments[ap.id]"
                type="text"
                placeholder="审批意见（可选）..."
                class="flex-1 min-w-[200px] h-8 px-2.5 rounded-md border border-amber-300/70 dark:border-amber-800/70 bg-white dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
              />
              <button
                type="button"
                :disabled="actionBusy === `approval-${ap.id}`"
                class="h-8 px-3 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-50"
                @click="handleDecideApproval(ap.id, 'approve')"
              >
                <Check class="w-3.5 h-3.5" />
                <span>批准执行</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy === `approval-${ap.id}`"
                class="h-8 px-3 rounded-md border border-rose-300 dark:border-rose-800 text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/30 text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-50"
                @click="handleDecideApproval(ap.id, 'reject')"
              >
                <X class="w-3.5 h-3.5" />
                <span>驳回</span>
              </button>
            </div>
          </div>

          <!-- Context Summary + Agent Verdict (2-Column Flat Split) -->
          <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <!-- Left: Event Summary & Assets -->
            <div class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg p-4 space-y-3">
              <div class="flex items-center justify-between">
                <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                  事件摘要与影响面
                </h3>
                <button
                  type="button"
                  class="text-[11.5px] text-[#1476ff] hover:underline"
                  @click="editingResolution = !editingResolution"
                >
                  {{ editingResolution ? '取消编辑结论' : '编辑处置结论' }}
                </button>
              </div>
              <p class="text-[12.5px] text-slate-600 dark:text-slate-300 leading-relaxed whitespace-pre-wrap">
                {{ activeIncident.summary || '暂无详细摘要。' }}
              </p>
              <div class="pt-2 border-t border-slate-100 dark:border-[#232836] space-y-1.5 text-[12px]">
                <div class="flex items-baseline gap-2">
                  <span class="text-slate-400 shrink-0 w-16">受影响资产</span>
                  <span class="font-mono text-slate-700 dark:text-slate-200 break-all">
                    {{ activeIncident.affected_assets.length > 0 ? activeIncident.affected_assets.join(' · ') : '未登记' }}
                  </span>
                </div>
                <div class="flex items-baseline gap-2">
                  <span class="text-slate-400 shrink-0 w-16">ATT&amp;CK</span>
                  <span class="font-mono text-slate-700 dark:text-slate-200">
                    {{ activeIncident.mitre_techniques.length > 0 ? activeIncident.mitre_techniques.join(' · ') : '未映射' }}
                  </span>
                </div>
              </div>

              <div
                v-if="editingResolution"
                class="pt-2 border-t border-slate-100 dark:border-[#232836] space-y-2"
              >
                <textarea
                  v-model="resolutionDraft"
                  rows="3"
                  placeholder="记录最终遏制动作、根因结论与加固建议..."
                  class="w-full p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
                />
                <div class="flex justify-end">
                  <button
                    type="button"
                    :disabled="actionBusy === 'resolution'"
                    class="h-7 px-3 rounded bg-[#1476ff] text-white text-[12px] font-medium"
                    @click="saveResolutionSummary"
                  >
                    保存结论
                  </button>
                </div>
              </div>
              <div
                v-else-if="activeIncident.resolution_summary"
                class="pt-2 border-t border-slate-100 dark:border-[#232836] text-[12px] text-emerald-700 dark:text-emerald-300"
              >
                <span class="font-medium">处置结论：</span>{{ activeIncident.resolution_summary }}
              </div>
            </div>

            <!-- Right: Agent Verdict Panel -->
            <div class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg p-4 space-y-3">
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-2">
                  <Sparkles class="w-3.5 h-3.5 text-[#1476ff]" />
                  <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                    智能体定性研判
                  </h3>
                </div>
                <button
                  type="button"
                  class="text-[11.5px] text-[#1476ff] hover:underline"
                  @click="editingVerdict ? (editingVerdict = false) : openVerdictEditor()"
                >
                  {{ editingVerdict ? '取消' : '手动/复核研判' }}
                </button>
              </div>

              <div v-if="!editingVerdict" class="space-y-2.5">
                <div class="flex items-baseline justify-between gap-2">
                  <span :class="['text-[15px]', verdictTextClass(activeIncident.verdict)]">
                    {{ VERDICT_LABEL[activeIncident.verdict] || activeIncident.verdict }}
                  </span>
                  <span
                    v-if="activeIncident.verdict_confidence !== null && activeIncident.verdict_confidence !== undefined"
                    class="text-[12px] font-mono tabular-nums text-slate-500 dark:text-slate-400"
                  >
                    置信度 {{ Math.round(activeIncident.verdict_confidence * 100) }}%
                  </span>
                </div>
                <p class="text-[12.5px] text-slate-600 dark:text-slate-300 leading-relaxed">
                  {{ activeIncident.verdict_detail?.summary || '尚未生成结构化研判结论，可点击上方「AI 结构化研判」或「Swarm 联合会诊」自动写回。' }}
                </p>
                <div
                  v-if="activeIncident.verdict_detail?.evidence?.length"
                  class="space-y-1 text-[12px]"
                >
                  <div class="text-slate-400 font-medium">关键证据</div>
                  <ul class="list-disc pl-4 space-y-0.5 text-slate-600 dark:text-slate-300">
                    <li v-for="(ev, idx) in activeIncident.verdict_detail.evidence" :key="idx">
                      {{ ev }}
                    </li>
                  </ul>
                </div>
                <div
                  v-if="activeIncident.verdict_detail?.recommended_actions?.length"
                  class="space-y-1 text-[12px]"
                >
                  <div class="text-slate-400 font-medium">建议动作</div>
                  <ul class="list-disc pl-4 space-y-0.5 text-slate-600 dark:text-slate-300">
                    <li
                      v-for="(act, idx) in activeIncident.verdict_detail.recommended_actions"
                      :key="idx"
                    >
                      {{ act }}
                    </li>
                  </ul>
                </div>
              </div>

              <!-- Inline Verdict Editor -->
              <div v-else class="space-y-2.5">
                <div class="grid grid-cols-2 gap-2">
                  <select
                    v-model="verdictForm.verdict"
                    class="h-8 px-2 rounded border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
                  >
                    <option value="true_positive">真实攻击 (TP)</option>
                    <option value="suspicious">高度可疑</option>
                    <option value="false_positive">误报 (FP)</option>
                    <option value="benign_positive">良性触发 (BP)</option>
                  </select>
                  <div class="flex items-center gap-1.5">
                    <span class="text-[11.5px] text-slate-500 shrink-0">置信度</span>
                    <input
                      v-model.number="verdictForm.confidence"
                      type="number"
                      min="0"
                      max="100"
                      class="w-full h-8 px-2 rounded border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] font-mono tabular-nums"
                    />
                    <span class="text-[11.5px] text-slate-500">%</span>
                  </div>
                </div>
                <textarea
                  v-model="verdictForm.summary"
                  rows="2"
                  placeholder="研判结论摘要..."
                  class="w-full p-2 rounded border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
                />
                <textarea
                  v-model="verdictForm.evidenceText"
                  rows="2"
                  placeholder="关键证据（每行一条）..."
                  class="w-full p-2 rounded border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
                />
                <textarea
                  v-model="verdictForm.actionsText"
                  rows="2"
                  placeholder="建议动作（每行一条）..."
                  class="w-full p-2 rounded border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
                />
                <div class="flex justify-end">
                  <button
                    type="button"
                    :disabled="actionBusy === 'verdict'"
                    class="h-7 px-3 rounded bg-[#1476ff] text-white text-[12px] font-medium"
                    @click="submitVerdict"
                  >
                    提交研判
                  </button>
                </div>
              </div>
            </div>
          </div>

          <!-- Detail Sub-Tabs Container -->
          <div class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg overflow-hidden">
            <div class="px-4 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-4">
              <div class="flex items-center gap-5">
                <button
                  type="button"
                  :class="[
                    'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors',
                    detailSubTab === 'iocs'
                      ? 'border-[#1476ff] text-[#1476ff]'
                      : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                  ]"
                  @click="detailSubTab = 'iocs'"
                >
                  IOC 证据库 ({{ detail.artifacts.length }})
                </button>
                <button
                  type="button"
                  :class="[
                    'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors',
                    detailSubTab === 'alerts'
                      ? 'border-[#1476ff] text-[#1476ff]'
                      : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                  ]"
                  @click="detailSubTab = 'alerts'"
                >
                  关联告警 ({{ detail.alerts.length }})
                </button>
                <button
                  type="button"
                  :class="[
                    'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors',
                    detailSubTab === 'timeline'
                      ? 'border-[#1476ff] text-[#1476ff]'
                      : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                  ]"
                  @click="detailSubTab = 'timeline'"
                >
                  统一时间线 ({{ detail.timeline.length }})
                </button>
                <button
                  type="button"
                  :class="[
                    'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors',
                    detailSubTab === 'links'
                      ? 'border-[#1476ff] text-[#1476ff]'
                      : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                  ]"
                  @click="detailSubTab = 'links'"
                >
                  关联对象 ({{ detail.links.length }})
                </button>
              </div>

              <button
                v-if="detailSubTab === 'iocs' && selectedIocValues.length > 0"
                type="button"
                class="h-7 px-2.5 rounded bg-[#1476ff] text-white text-[11.5px] font-medium inline-flex items-center gap-1"
                @click="openPlaybookLauncher(true)"
              >
                <Play class="w-3 h-3" />
                <span>批量狩猎已选 {{ selectedIocValues.length }} 条 IOC</span>
              </button>
            </div>

            <!-- SUB-TAB: IOC Artifacts -->
            <div v-if="detailSubTab === 'iocs'" class="p-4 space-y-3">
              <!-- Manual IOC Input Bar -->
              <div class="flex flex-wrap items-center gap-2">
                <select
                  v-model="newIocType"
                  class="h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
                >
                  <option value="ipv4">IPv4</option>
                  <option value="domain">域名</option>
                  <option value="url">URL</option>
                  <option value="sha256">SHA256</option>
                  <option value="md5">MD5</option>
                  <option value="cve">CVE</option>
                  <option value="hostname">主机名</option>
                  <option value="email">邮箱</option>
                </select>
                <input
                  v-model="newIocValue"
                  type="text"
                  placeholder="手动登记 IOC（支持 defanged 如 198[.]51[.]100[.]22）..."
                  class="flex-1 min-w-[220px] h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] font-mono focus:outline-none focus:border-[#1476ff]"
                  @keyup.enter="handleAddIoc"
                />
                <select
                  v-model="newIocReputation"
                  class="h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
                >
                  <option value="unknown">未知</option>
                  <option value="suspicious">可疑</option>
                  <option value="malicious">恶意</option>
                  <option value="benign">良性</option>
                </select>
                <button
                  type="button"
                  :disabled="addingIoc || !newIocValue.trim()"
                  class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] font-medium disabled:opacity-50"
                  @click="handleAddIoc"
                >
                  添加 IOC
                </button>
              </div>

              <div v-if="detail.artifacts.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                暂未提取到 IOC，提交含 IP/域名/Hash/CVE 的评论或关联告警后将自动入库。
              </div>

              <div v-else class="overflow-x-auto">
                <table class="w-full text-left border-collapse text-[12px]">
                  <thead>
                    <tr class="border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-400 font-medium">
                      <th class="py-2 pr-2 w-7"></th>
                      <th class="py-2 pr-3 w-20">类型</th>
                      <th class="py-2 pr-3">指标值</th>
                      <th class="py-2 pr-3 w-20">边界</th>
                      <th class="py-2 pr-3 w-28">来源</th>
                      <th class="py-2 pr-3 w-28">跨事件关联</th>
                      <th class="py-2 w-28">信誉定性</th>
                    </tr>
                  </thead>
                  <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
                    <tr
                      v-for="art in detail.artifacts"
                      :key="art.id"
                      class="hover:bg-slate-50/80 dark:hover:bg-[#1e2330]"
                    >
                      <td class="py-2 pr-2">
                        <input
                          type="checkbox"
                          :checked="selectedIocValues.includes(art.value)"
                          class="rounded border-slate-300"
                          @change="toggleIocSelection(art.value)"
                        />
                      </td>
                      <td class="py-2 pr-3 font-mono uppercase text-[11px] text-slate-500">
                        {{ art.artifact_type }}
                      </td>
                      <td class="py-2 pr-3 font-mono text-slate-800 dark:text-slate-100 break-all">
                        {{ art.value }}
                      </td>
                      <td class="py-2 pr-3 text-[11.5px] text-slate-500">
                        {{ art.is_internal ? '内网' : '外网' }}
                      </td>
                      <td class="py-2 pr-3 text-[11.5px] text-slate-500">
                        {{ art.source }}
                      </td>
                      <td class="py-2 pr-3 font-mono tabular-nums text-[11.5px]">
                        <span
                          v-if="art.related_incident_count > 0"
                          class="text-amber-600 dark:text-amber-400 font-medium"
                        >
                          关联 {{ art.related_incident_count }} 起事件
                        </span>
                        <span v-else class="text-slate-400">—</span>
                      </td>
                      <td class="py-2">
                        <select
                          :value="art.reputation"
                          :class="[
                            'h-7 px-1.5 rounded border border-slate-200 dark:border-[#323846] bg-transparent text-[11.5px] focus:outline-none focus:border-[#1476ff]',
                            reputationTextClass(art.reputation),
                          ]"
                          @change="handleIocReputationChange(art, ($event.target as HTMLSelectElement).value)"
                        >
                          <option value="unknown">未知</option>
                          <option value="suspicious">可疑</option>
                          <option value="malicious">恶意</option>
                          <option value="benign">良性</option>
                        </select>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <!-- SUB-TAB: Linked Alerts -->
            <div v-else-if="detailSubTab === 'alerts'" class="divide-y divide-slate-100 dark:divide-[#232836]">
              <div v-if="detail.alerts.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                当前事件暂无关联告警。
              </div>
              <div
                v-for="al in detail.alerts"
                :key="al.id"
                class="p-4 space-y-2"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="flex items-center gap-2 min-w-0">
                    <span :class="['text-[11.5px]', severityTextClass(al.severity)]">
                      {{ SEVERITY_LABEL[al.severity] || al.severity }}
                    </span>
                    <span class="text-[13px] font-medium text-slate-900 dark:text-slate-100 truncate">
                      {{ al.title }}
                    </span>
                  </div>
                  <div class="flex items-center gap-2 text-[11.5px] font-mono tabular-nums text-slate-500">
                    <span>{{ al.source }}</span>
                    <span>·</span>
                    <span>命中 {{ al.hit_count }} 次</span>
                    <span>·</span>
                    <span>{{ formatTime(al.last_seen_at) }}</span>
                  </div>
                </div>
                <p v-if="al.description" class="text-[12px] text-slate-600 dark:text-slate-300">
                  {{ al.description }}
                </p>
                <div class="flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-slate-500">
                  <div class="font-mono flex flex-wrap items-center gap-3">
                    <span v-if="al.asset">资产: {{ al.asset }}</span>
                    <span v-if="al.src_ip || al.dst_ip">{{ al.src_ip || '—' }} → {{ al.dst_ip || '—' }}</span>
                    <span v-if="al.mitre_technique">{{ al.mitre_technique }}</span>
                  </div>
                  <button
                    type="button"
                    class="text-[#1476ff] hover:underline inline-flex items-center gap-1"
                    @click="expandedAlertRaw[al.id] = !expandedAlertRaw[al.id]"
                  >
                    <ChevronDown v-if="expandedAlertRaw[al.id]" class="w-3.5 h-3.5" />
                    <ChevronRight v-else class="w-3.5 h-3.5" />
                    <span>原始日志 JSON</span>
                  </button>
                </div>
                <pre
                  v-if="expandedAlertRaw[al.id]"
                  class="p-3 rounded bg-slate-50 dark:bg-[#111318] border border-slate-200 dark:border-[#2a2f3c] text-[11px] font-mono text-slate-700 dark:text-slate-300 overflow-x-auto"
                >{{ JSON.stringify(al.raw_payload, null, 2) }}</pre>
              </div>
            </div>

            <!-- SUB-TAB: Unified Timeline -->
            <div v-else-if="detailSubTab === 'timeline'" class="p-4 space-y-4">
              <div class="flex items-start gap-2">
                <textarea
                  v-model="commentInput"
                  rows="2"
                  placeholder="记录调查发现或分析笔记（包含 IP、域名、Hash 或 CVE 时将自动提取至 IOC 证据库）..."
                  class="flex-1 p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
                />
                <button
                  type="button"
                  :disabled="sendingComment || !commentInput.trim()"
                  class="h-9 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 disabled:opacity-50 shrink-0"
                  @click="handleSendComment"
                >
                  <Loader2 v-if="sendingComment" class="w-3.5 h-3.5 animate-spin" />
                  <Send v-else class="w-3.5 h-3.5" />
                  <span>记录</span>
                </button>
              </div>

              <div class="divide-y divide-slate-100 dark:divide-[#232836]">
                <div
                  v-for="ev in detail.timeline"
                  :key="ev.id"
                  class="py-2.5 flex items-start justify-between gap-4 text-[12px]"
                >
                  <div class="flex items-start gap-3 min-w-0">
                    <span class="font-mono tabular-nums text-[11px] text-slate-400 shrink-0 w-7">
                      #{{ ev.seq }}
                    </span>
                    <div class="space-y-0.5 min-w-0">
                      <div class="text-slate-800 dark:text-slate-100 break-words">
                        {{ ev.summary }}
                      </div>
                      <div class="text-[11px] text-slate-400 font-mono">
                        {{ ev.event_type }} · {{ ev.actor_type }}:{{ ev.actor_id }}
                      </div>
                    </div>
                  </div>
                  <span class="font-mono tabular-nums text-[11px] text-slate-400 shrink-0">
                    {{ formatTime(ev.created_at) }}
                  </span>
                </div>
              </div>
            </div>

            <!-- SUB-TAB: Cross-Module Links -->
            <div v-else class="divide-y divide-slate-100 dark:divide-[#232836]">
              <div v-if="detail.links.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                暂无关联对象，可使用顶部工具栏发起对话、AI 研判、Swarm 会诊、SOAR 剧本或知识库归档。
              </div>
              <button
                v-for="lk in detail.links"
                :key="lk.id"
                type="button"
                class="w-full px-4 py-3 text-left hover:bg-slate-50 dark:hover:bg-[#1e2330] flex items-center justify-between gap-3 transition-colors"
                @click="handleOpenLink(lk)"
              >
                <div class="flex items-center gap-3 min-w-0">
                  <Link2 class="w-3.5 h-3.5 text-[#1476ff] shrink-0" />
                  <div class="min-w-0">
                    <div class="text-[12.5px] font-medium text-slate-800 dark:text-slate-100 truncate">
                      {{ lk.title || lk.target_id }}
                    </div>
                    <div class="text-[11px] text-slate-400 font-mono truncate">
                      {{ LINK_TYPE_LABEL[lk.link_type] || lk.link_type }} · {{ lk.target_id }}
                    </div>
                  </div>
                </div>
                <div class="flex items-center gap-2 shrink-0 text-[11px] text-slate-400">
                  <span class="font-mono tabular-nums">{{ formatTime(lk.created_at) }}</span>
                  <ExternalLink class="w-3.5 h-3.5 text-[#1476ff]" />
                </div>
              </button>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- ==================== TAB 2: ALERTS QUEUE ==================== -->
    <div v-else class="flex-1 flex flex-col min-h-0 overflow-hidden p-5 gap-4">
      <!-- Alert Filter Bar -->
      <div
        class="shrink-0 bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg px-4 py-3 flex flex-wrap items-center gap-2.5"
      >
        <div class="relative flex-1 min-w-[220px]">
          <Search class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
          <input
            v-model="alertSearch"
            type="text"
            placeholder="检索告警标题、规则 ID、资产或 IP..."
            class="w-full h-8 pl-8 pr-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
            @keyup.enter="loadAlerts"
          />
        </div>
        <select
          v-model="alertFilterStatus"
          class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
        >
          <option value="">全部状态</option>
          <option value="new">待分诊</option>
          <option value="acknowledged">已确认</option>
          <option value="promoted">已升级事件</option>
          <option value="suppressed">已抑制</option>
        </select>
        <select
          v-model="alertFilterSeverity"
          class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
        >
          <option value="">全部级别</option>
          <option value="critical">严重</option>
          <option value="high">高危</option>
          <option value="medium">中危</option>
          <option value="low">低危</option>
        </select>
        <select
          v-model="alertFilterSource"
          class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
        >
          <option value="">全部来源</option>
          <option value="edr">EDR</option>
          <option value="siem">SIEM</option>
          <option value="waf">WAF</option>
          <option value="ids">IDS</option>
          <option value="webhook">Webhook</option>
          <option value="manual">手动录入</option>
        </select>
        <button
          type="button"
          class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] inline-flex items-center gap-1"
          @click="loadAlerts"
        >
          <Filter class="w-3.5 h-3.5" />
          <span>筛选</span>
        </button>
      </div>

      <!-- High-Density Alerts Table -->
      <div
        class="flex-1 min-h-0 overflow-auto bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg"
      >
        <div v-if="loadingAlerts" class="py-12 text-center text-[12.5px] text-slate-400">
          正在加载告警队列...
        </div>
        <div v-else-if="alerts.length === 0" class="py-12 text-center text-[12.5px] text-slate-400">
          暂无符合条件的告警记录
        </div>
        <table v-else class="w-full text-left border-collapse text-[12px]">
          <thead class="sticky top-0 bg-slate-50 dark:bg-[#14171f] border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-500">
            <tr>
              <th class="py-2.5 px-4 w-16">级别</th>
              <th class="py-2.5 px-3">告警标题 / 规则</th>
              <th class="py-2.5 px-3 w-20">来源</th>
              <th class="py-2.5 px-3 w-44">资产 / IP</th>
              <th class="py-2.5 px-3 w-16 text-right">命中</th>
              <th class="py-2.5 px-3 w-16 text-right">IOC</th>
              <th class="py-2.5 px-3 w-28">状态</th>
              <th class="py-2.5 px-4 w-56 text-right">分诊操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
            <tr
              v-for="al in alerts"
              :key="al.id"
              class="hover:bg-slate-50/80 dark:hover:bg-[#1e2330]"
            >
              <td class="py-3 px-4 align-top">
                <span :class="severityTextClass(al.severity)">
                  {{ SEVERITY_LABEL[al.severity] || al.severity }}
                </span>
              </td>
              <td class="py-3 px-3 align-top space-y-0.5">
                <div class="font-medium text-slate-900 dark:text-slate-100">
                  {{ al.title }}
                </div>
                <div class="text-[11px] font-mono text-slate-400">
                  {{ al.id }}
                  <span v-if="al.rule_id"> · {{ al.rule_id }}</span>
                  <span v-if="al.mitre_technique"> · {{ al.mitre_technique }}</span>
                </div>
              </td>
              <td class="py-3 px-3 align-top font-mono text-slate-600 dark:text-slate-300">
                {{ al.source }}
              </td>
              <td class="py-3 px-3 align-top font-mono text-[11.5px] text-slate-600 dark:text-slate-300 space-y-0.5">
                <div v-if="al.asset" class="truncate max-w-[180px]" :title="al.asset">
                  {{ al.asset }}
                </div>
                <div v-if="al.src_ip || al.dst_ip" class="text-slate-400">
                  {{ al.src_ip || '—' }} → {{ al.dst_ip || '—' }}
                </div>
              </td>
              <td class="py-3 px-3 align-top text-right font-mono tabular-nums text-slate-700 dark:text-slate-200">
                {{ al.hit_count }}
              </td>
              <td class="py-3 px-3 align-top text-right font-mono tabular-nums text-slate-700 dark:text-slate-200">
                {{ al.extracted_iocs.length }}
              </td>
              <td class="py-3 px-3 align-top text-[11.5px]">
                <span
                  :class="
                    al.status === 'promoted'
                      ? 'text-emerald-600 dark:text-emerald-400 font-medium'
                      : al.status === 'suppressed'
                        ? 'text-slate-400'
                        : 'text-[#1476ff] dark:text-[#6ea8ff] font-medium'
                  "
                >
                  {{ ALERT_STATUS_LABEL[al.status] || al.status }}
                </span>
              </td>
              <td class="py-3 px-4 align-top text-right whitespace-nowrap space-x-2">
                <template v-if="al.incident_id">
                  <button
                    type="button"
                    class="text-[#1476ff] hover:underline font-mono text-[11.5px]"
                    @click="jumpToIncident(al.incident_id)"
                  >
                    查看 {{ al.incident_id }}
                  </button>
                </template>
                <template v-else>
                  <button
                    type="button"
                    :disabled="actionBusy === `promote-${al.id}`"
                    class="text-[#1476ff] hover:underline font-medium"
                    @click="handlePromoteAlertNew(al)"
                  >
                    升级为事件
                  </button>
                  <button
                    type="button"
                    class="text-slate-600 dark:text-slate-300 hover:underline"
                    @click="openMergeModal(al)"
                  >
                    归并
                  </button>
                  <button
                    type="button"
                    :disabled="actionBusy === `suppress-${al.id}`"
                    class="text-slate-500 hover:underline"
                    @click="handleToggleSuppressAlert(al)"
                  >
                    {{ al.status === 'suppressed' ? '激活' : '抑制' }}
                  </button>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ==================== MODAL: CREATE INCIDENT ==================== -->
    <div
      v-if="showCreateIncidentModal"
      class="fixed inset-0 z-50 bg-black/45 flex items-center justify-center p-4"
    >
      <div
        class="w-full max-w-lg rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold">新建安全事件</h3>
          <button type="button" class="text-slate-400 hover:text-slate-600" @click="showCreateIncidentModal = false">
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3 text-[12.5px]">
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">事件标题 *</label>
            <input
              v-model="createIncForm.title"
              type="text"
              placeholder="例如：生产核心网关疑似凭证窃取与异常外联"
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
            />
          </div>
          <div class="grid grid-cols-2 gap-3">
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">严重级别</label>
              <select
                v-model="createIncForm.severity"
                class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option value="critical">严重 (P0)</option>
                <option value="high">高危 (P1)</option>
                <option value="medium">中危 (P2)</option>
                <option value="low">低危 (P3)</option>
              </select>
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">事件分类</label>
              <select
                v-model="createIncForm.category"
                class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option value="intrusion">主机入侵</option>
                <option value="malware">恶意软件</option>
                <option value="c2">C2 外联</option>
                <option value="web_attack">Web 攻击</option>
                <option value="data_exfil">数据外泄</option>
                <option value="policy_violation">策略违规</option>
                <option value="other">其他</option>
              </select>
            </div>
          </div>
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">受影响资产（逗号分隔）</label>
            <input
              v-model="createIncForm.assetsText"
              type="text"
              placeholder="srv-prod-01.corp.internal, api.example.com"
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono"
            />
          </div>
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">初始摘要（将自动提取其中 IOC）</label>
            <textarea
              v-model="createIncForm.summary"
              rows="4"
              placeholder="描述告警背景、可疑 IP/域名/Hash 或复现线索..."
              class="w-full p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
            />
          </div>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="showCreateIncidentModal = false"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="actionBusy === 'create-inc'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium"
            @click="submitCreateIncident"
          >
            创建事件
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: SIMULATE / CREATE ALERT ==================== -->
    <div
      v-if="showCreateAlertModal"
      class="fixed inset-0 z-50 bg-black/45 flex items-center justify-center p-4"
    >
      <div
        class="w-full max-w-xl rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold">录入 / 模拟 Webhook 告警</h3>
          <div class="flex items-center gap-3">
            <button
              type="button"
              class="text-[11.5px] text-[#1476ff] hover:underline"
              @click="fillSampleAlert"
            >
              填充 EDR 载荷示例
            </button>
            <button type="button" class="text-slate-400 hover:text-slate-600" @click="showCreateAlertModal = false">
              <X class="w-4 h-4" />
            </button>
          </div>
        </div>
        <div class="p-4 space-y-3 text-[12px] max-h-[72vh] overflow-y-auto">
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">告警标题 *</label>
            <input
              v-model="createAlertForm.title"
              type="text"
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
            />
          </div>
          <div class="grid grid-cols-3 gap-2.5">
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">来源</label>
              <select
                v-model="createAlertForm.source"
                class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option value="edr">EDR</option>
                <option value="siem">SIEM</option>
                <option value="waf">WAF</option>
                <option value="ids">IDS</option>
                <option value="webhook">Webhook</option>
                <option value="manual">手动录入</option>
              </select>
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">级别</label>
              <select
                v-model="createAlertForm.severity"
                class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option value="critical">严重</option>
                <option value="high">高危</option>
                <option value="medium">中危</option>
                <option value="low">低危</option>
              </select>
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">规则 ID</label>
              <input
                v-model="createAlertForm.rule_id"
                type="text"
                placeholder="EDR-1001"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono"
              />
            </div>
          </div>
          <div class="grid grid-cols-3 gap-2.5">
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">受影响资产</label>
              <input
                v-model="createAlertForm.asset"
                type="text"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono"
              />
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">源 IP</label>
              <input
                v-model="createAlertForm.src_ip"
                type="text"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono"
              />
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">目的 IP</label>
              <input
                v-model="createAlertForm.dst_ip"
                type="text"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono"
              />
            </div>
          </div>
          <div class="grid grid-cols-2 gap-2.5">
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">MITRE Tactic</label>
              <input
                v-model="createAlertForm.mitre_tactic"
                type="text"
                placeholder="Command and Control"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              />
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">MITRE Technique</label>
              <input
                v-model="createAlertForm.mitre_technique"
                type="text"
                placeholder="T1105"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono"
              />
            </div>
          </div>
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">
              详细描述 / 原始文本（自动还原 defanged IOC 如 hxxp://、[.) 并入库）
            </label>
            <textarea
              v-model="createAlertForm.description"
              rows="3"
              class="w-full p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono text-[11.5px]"
            />
          </div>
          <label class="inline-flex items-center gap-2 text-[12px] text-slate-700 dark:text-slate-200">
            <input v-model="createAlertForm.auto_promote" type="checkbox" class="rounded border-slate-300" />
            <span>接入后直接自动升级为安全事件</span>
          </label>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="showCreateAlertModal = false"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="actionBusy === 'create-alert'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium"
            @click="submitCreateAlert"
          >
            接入告警
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: MERGE ALERT INTO INCIDENT ==================== -->
    <div
      v-if="mergeAlertTarget"
      class="fixed inset-0 z-50 bg-black/45 flex items-center justify-center p-4"
    >
      <div
        class="w-full max-w-md rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold">归并告警至已有事件</h3>
          <button type="button" class="text-slate-400 hover:text-slate-600" @click="mergeAlertTarget = null">
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3 text-[12px]">
          <p class="text-slate-600 dark:text-slate-300">
            将告警 <span class="font-mono">{{ mergeAlertTarget.id }}</span>（{{ mergeAlertTarget.title }}）归并到：
          </p>
          <select
            v-model="mergeIncidentId"
            class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
          >
            <option
              v-for="inc in openIncidentsForMerge"
              :key="inc.id"
              :value="inc.id"
            >
              [{{ inc.id }}] {{ inc.title }}
            </option>
          </select>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="mergeAlertTarget = null"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="!mergeIncidentId || actionBusy === 'merge-alert'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] text-white text-[12px] font-medium disabled:opacity-50"
            @click="confirmMergeAlert"
          >
            确认归并
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: TRIGGER SOAR PLAYBOOK ==================== -->
    <div
      v-if="showPlaybookModal && activeIncident"
      class="fixed inset-0 z-50 bg-black/45 flex items-center justify-center p-4"
    >
      <div
        class="w-full max-w-md rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold">触发 SOAR 处置剧本</h3>
          <button type="button" class="text-slate-400 hover:text-slate-600" @click="showPlaybookModal = false">
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3 text-[12px]">
          <div class="text-slate-500">
            目标事件：<span class="font-mono text-slate-800 dark:text-slate-200">{{ activeIncident.id }}</span>
          </div>
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">选择剧本</label>
            <select
              v-model="selectedPlaybookId"
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
            >
              <option v-for="pb in playbooks" :key="pb.id" :value="pb.id">
                {{ pb.name }} ({{ pb.id }})
              </option>
            </select>
          </div>
          <div v-if="playbookUseSelectedIocs && selectedIocValues.length > 0" class="text-slate-500">
            将携带已选 IOC（{{ selectedIocValues.length }} 条）：
            <div class="mt-1 font-mono text-[11px] text-slate-700 dark:text-slate-300 break-all">
              {{ selectedIocValues.join(', ') }}
            </div>
          </div>
          <p class="text-[11.5px] text-slate-400">
            若剧本包含高危动作审批节点，审批单将自动回挂在当前事件顶部审批横幅，可直接在此批准或驳回。
          </p>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="showPlaybookModal = false"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="!selectedPlaybookId || actionBusy === 'playbook'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] text-white text-[12px] font-medium disabled:opacity-50"
            @click="handleRunPlaybook"
          >
            启动剧本
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
