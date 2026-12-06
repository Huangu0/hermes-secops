<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  AlertTriangle,
  BookOpen,
  Bot,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Copy,
  ExternalLink,
  FilePlus2,
  Link2,
  ListChecks,
  Loader2,
  Maximize2,
  MessageSquare,
  Minimize2,
  Network,
  Play,
  Plus,
  RefreshCw,
  Send,
  Shield,
  Sparkles,
  Terminal,
  Trash2,
  User,
  Workflow,
  X,
  Zap,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  ArtifactRelatedIncidentItem,
  FollowupNoteType,
  IncidentArtifactItem,
  IncidentDetailPayload,
  IncidentLinkItem,
  IncidentStatus,
  IncidentTaskItem,
  IncidentTimelineItem,
  IncidentVerdictType,
} from '../../types';
import {
  CATEGORY_LABEL,
  FOLLOWUP_NOTE_OPTIONS,
  FOLLOWUP_NOTE_TYPE_LABEL,
  FOLLOWUP_SLASH_COMMANDS,
  INCIDENT_TASK_STATUS_LABEL,
  INCIDENT_TRANSITIONS,
  LIFECYCLE_STEPS,
  LINK_TYPE_LABEL,
  REPUTATION_LABEL,
  SEVERITY_LABEL,
  SOURCE_TYPE_LABEL,
  STATUS_LABEL,
  VERDICT_LABEL,
  defangIocValue,
  followupNoteBadgeClass,
  formatOpenDuration,
  formatTime,
  getFollowupNoteType,
  isFollowupTimelineEntry,
  reputationTextClass,
  severityTextClass,
  statusTextClass,
  verdictTextClass,
} from './incidentHelpers';

export interface ActiveExecutionTracker {
  kind: 'single' | 'swarm' | 'playbook';
  targetId: string;
  label: string;
  startedAt: number;
  baselineVerdict: string;
  baselineApprovalCount: number;
  baselineTimelineSeq: number;
}

const props = defineProps<{
  open: boolean;
  incidentId: string;
  detail: IncidentDetailPayload | null;
  loading: boolean;
  currentIndex: number;
  totalCount: number;
  modalOpen?: boolean;
  activeExecution?: ActiveExecutionTracker | null;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'navigate', direction: 'prev' | 'next'): void;
  (e: 'refresh', incidentId: string, silent?: boolean): void;
  (e: 'mutated', incidentId: string): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
  (e: 'start-incident-chat', incidentId: string): void;
  (e: 'open-conversation', convId: string): void;
  (e: 'open-swarm', swarmId: string): void;
  (e: 'open-task', taskId: string): void;
  (e: 'open-playbook-run', runId: string): void;
  (e: 'open-kb', kbId: string): void;
  (e: 'jump-incident', incidentId: string): void;
  (e: 'open-playbook-modal', payload: { batchIocs: boolean; selectedIocs: string[] }): void;
  (e: 'execution-started', tracker: ActiveExecutionTracker): void;
  (e: 'execution-dismissed'): void;
}>();

const wideMode = ref(false);
const detailSubTab = ref<'notes' | 'tasks' | 'iocs' | 'alerts' | 'links' | 'timeline'>('notes');
const actionBusy = ref<string | null>(null);
const copiedKey = ref<string>('');

// Sub-tab local filters & states
const iocFilter = ref<'all' | 'external' | 'risky'>('all');
const noteTypeFilter = ref<'all' | FollowupNoteType>('all');
const timelineFilter = ref<'all' | 'comment' | 'automation' | 'governance'>('all');
const selectedIocValues = ref<string[]>([]);
const expandedAlertRaw = ref<Record<string, boolean>>({});
const approvalComments = ref<Record<string, string>>({});

// P1: Cross-incident IOC drill-down state
const drilldownArtifact = ref<IncidentArtifactItem | null>(null);
const drilldownItems = ref<ArtifactRelatedIncidentItem[]>([]);
const drilldownLoading = ref(false);

// Manual IOC add & MCP Enrichment
const newIocType = ref('ipv4');
const newIocValue = ref('');
const newIocReputation = ref('suspicious');
const addingIoc = ref(false);
const enrichingAll = ref(false);
const enrichingArtId = ref<string | null>(null);

// Case Checklist Tasks
const newTaskTitle = ref('');
const newTaskPriority = ref<'P0' | 'P1' | 'P2' | 'P3'>('P1');
const addingTask = ref(false);
const busyTaskId = ref<string | null>(null);

// Follow-up note composer & inline /commands
const noteTypeInput = ref<FollowupNoteType>('manual_note');
const noteTitleInput = ref('');
const commentInput = ref('');
const sendingComment = ref(false);
const adoptingNoteId = ref<string | null>(null);
const noteTextareaRef = ref<HTMLTextAreaElement | null>(null);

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

const activeIncident = computed(() => props.detail?.incident || null);

const legalStatusOptions = computed<IncidentStatus[]>(() => {
  const cur = activeIncident.value?.status;
  if (!cur) return [];
  return [cur, ...(INCIDENT_TRANSITIONS[cur] || [])];
});

const pendingApprovals = computed(() =>
  (props.detail?.approvals || []).filter((a) => a.status === 'pending')
);

const filteredArtifacts = computed(() => {
  const list = props.detail?.artifacts || [];
  if (iocFilter.value === 'external') {
    return list.filter((a) => !a.is_internal);
  }
  if (iocFilter.value === 'risky') {
    return list.filter((a) => a.reputation === 'malicious' || a.reputation === 'suspicious');
  }
  return list;
});

const followupNotes = computed<IncidentTimelineItem[]>(() => {
  const list = props.detail?.timeline || [];
  return list.filter((ev) => isFollowupTimelineEntry(ev)).slice().reverse();
});

const incidentTasks = computed<IncidentTaskItem[]>(() => props.detail?.tasks || []);

const doneTasksCount = computed(
  () => incidentTasks.value.filter((t) => t.status === 'done').length
);

const isSlashCommandInput = computed(() => commentInput.value.trimStart().startsWith('/'));

const matchedSlashCommands = computed(() => {
  if (!isSlashCommandInput.value) return [];
  const token = commentInput.value.trimStart().split(/\s+/)[0].toLowerCase();
  if (token === '/') return FOLLOWUP_SLASH_COMMANDS;
  return FOLLOWUP_SLASH_COMMANDS.filter((c) => c.cmd.startsWith(token));
});

const filteredFollowupNotes = computed<IncidentTimelineItem[]>(() => {
  if (noteTypeFilter.value === 'all') return followupNotes.value;
  return followupNotes.value.filter((ev) => getFollowupNoteType(ev) === noteTypeFilter.value);
});

const filteredTimeline = computed(() => {
  const list = props.detail?.timeline || [];
  if (timelineFilter.value === 'comment') {
    return list.filter((e) => isFollowupTimelineEntry(e) || e.actor_type === 'user');
  }
  if (timelineFilter.value === 'automation') {
    return list.filter(
      (e) =>
        e.actor_type === 'agent' ||
        e.actor_type === 'playbook' ||
        e.event_type.includes('playbook') ||
        e.event_type.includes('triage') ||
        e.event_type.includes('swarm') ||
        e.event_type.includes('verdict') ||
        e.event_type.includes('ioc_enriched') ||
        e.event_type.includes('automation_rule')
    );
  }
  if (timelineFilter.value === 'governance') {
    return list.filter(
      (e) =>
        e.event_type.includes('status') ||
        e.event_type.includes('approval') ||
        e.event_type.includes('severity') ||
        e.event_type.includes('created') ||
        e.event_type.includes('archived') ||
        e.event_type.includes('task_')
    );
  }
  return list;
});

const currentStepIndex = computed(() => {
  const st = activeIncident.value?.status;
  return LIFECYCLE_STEPS.findIndex((s) => s.status === st);
});

const shouldHighlightArchive = computed(() => {
  const st = activeIncident.value?.status;
  if (st !== 'resolved' && st !== 'closed') return false;
  return !(props.detail?.links || []).some((l) => l.link_type === 'kb_doc');
});

function canTransitionTo(targetStatus: IncidentStatus): boolean {
  const cur = activeIncident.value?.status;
  if (!cur || cur === targetStatus) return false;
  return (INCIDENT_TRANSITIONS[cur] || []).includes(targetStatus);
}

watch(
  () => props.incidentId,
  () => {
    selectedIocValues.value = [];
    editingVerdict.value = false;
    editingResolution.value = false;
    iocFilter.value = 'all';
    noteTypeFilter.value = 'all';
    timelineFilter.value = 'all';
    noteTitleInput.value = '';
    commentInput.value = '';
    newTaskTitle.value = '';
    expandedAlertRaw.value = {};
    drilldownArtifact.value = null;
    drilldownItems.value = [];
  }
);

watch(
  () => props.detail?.incident.resolution_summary,
  (val) => {
    resolutionDraft.value = val || '';
  },
  { immediate: true }
);

// Lightweight polling while an execution tracker is active and drawer is open
let pollTimer: number | null = null;

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

watch(
  [() => props.open, () => props.activeExecution, () => props.incidentId],
  ([isOpen, tracker, incId]) => {
    stopPolling();
    if (!isOpen || !tracker || !incId) return;
    pollTimer = window.setInterval(() => {
      if (!props.open || !props.activeExecution) {
        stopPolling();
        return;
      }
      const elapsed = Date.now() - props.activeExecution.startedAt;
      if (elapsed > 45_000) {
        stopPolling();
        return;
      }
      emit('refresh', incId, true);
    }, 3000);
  },
  { immediate: true }
);

function handleKeydown(e: KeyboardEvent) {
  if (!props.open || props.modalOpen) return;
  if (e.key === 'Escape') {
    emit('close');
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown);
});

onBeforeUnmount(() => {
  stopPolling();
  window.removeEventListener('keydown', handleKeydown);
});

async function copyText(text: string, key: string, toastLabel?: string) {
  try {
    await navigator.clipboard.writeText(text);
    copiedKey.value = key;
    if (toastLabel) emit('toast', toastLabel, 'info');
    window.setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = '';
    }, 1600);
  } catch {
    emit('toast', '复制失败，请手动选中复制', 'warn');
  }
}

// ---- Mutations ----
async function handleStatusChange(newStatus: string) {
  if (!activeIncident.value || newStatus === activeIncident.value.status) return;
  actionBusy.value = 'status';
  try {
    await platformApi.patchIncident(activeIncident.value.id, { status: newStatus });
    emit('toast', `事件状态已流转至「${STATUS_LABEL[newStatus] || newStatus}」`, 'success');
    emit('mutated', activeIncident.value.id);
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
    emit('mutated', activeIncident.value.id);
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
    emit('refresh', activeIncident.value.id);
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
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '更新研判失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function focusFollowupComposer(defaultType?: FollowupNoteType) {
  if (defaultType) noteTypeInput.value = defaultType;
  detailSubTab.value = 'notes';
  await nextTick();
  noteTextareaRef.value?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  noteTextareaRef.value?.focus();
}

function applySlashCommandTemplate(cmd: string) {
  const firstExternalIoc = (props.detail?.artifacts || []).find((a) => !a.is_internal)?.value;
  const anyIoc = (props.detail?.artifacts || [])[0]?.value;
  const firstAsset = activeIncident.value?.affected_assets?.[0];
  let suggestedArg = '';
  if (cmd === '/asset') {
    suggestedArg = firstAsset || 'prod-app-07.corp.local';
  } else if (cmd === '/lookup') {
    suggestedArg = firstExternalIoc || firstAsset || anyIoc || '10.20.14.88';
  } else if (cmd === '/triage') {
    suggestedArg = '请结合已富化 IOC 复核威胁定性并给出处置建议';
  } else {
    suggestedArg = firstExternalIoc || anyIoc || '185.220.101.42';
  }
  commentInput.value = `${cmd} ${suggestedArg}`;
  nextTick(() => noteTextareaRef.value?.focus());
}

async function handleSendComment() {
  if (!activeIncident.value || !commentInput.value.trim()) return;
  const rawText = commentInput.value.trim();
  sendingComment.value = true;
  try {
    if (rawText.startsWith('/')) {
      const cmdRes = await platformApi.executeIncidentCommand(activeIncident.value.id, rawText);
      commentInput.value = '';
      noteTitleInput.value = '';
      const modeTag = cmdRes.gateway_used ? 'MCP Gateway' : '本地网关模拟';
      emit('toast', `指令 /${cmdRes.command} 已完成（${cmdRes.tool_used} · ${modeTag}）`, 'success');
      if (cmdRes.task?.task_id) {
        emit('execution-started', {
          kind: 'single',
          targetId: cmdRes.task.task_id,
          label: '斜杠指令发起的 AI 研判任务',
          startedAt: Date.now(),
          baselineVerdict: activeIncident.value.verdict,
          baselineApprovalCount: pendingApprovals.value.length,
          baselineTimelineSeq: activeIncident.value.last_timeline_seq,
        });
      }
      emit('mutated', activeIncident.value.id);
      return;
    }

    const res = await platformApi.addIncidentNote(activeIncident.value.id, {
      content: rawText,
      note_type: noteTypeInput.value,
      title: noteTitleInput.value.trim() || undefined,
      actor_type: 'user',
      source_type: 'manual',
    });
    commentInput.value = '';
    noteTitleInput.value = '';
    const label = FOLLOWUP_NOTE_TYPE_LABEL[noteTypeInput.value] || '跟进说明';
    const msg =
      res.extracted_iocs_added > 0
        ? `已添加「${label}」，并自动提取 ${res.extracted_iocs_added} 条新 IOC`
        : `已添加「${label}」`;
    emit('toast', msg, 'success');
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '提交跟进说明失败', 'warn');
  } finally {
    sendingComment.value = false;
  }
}

function handleCommentKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
    e.preventDefault();
    handleSendComment();
  }
}

function getNoteFullContent(ev: IncidentTimelineItem): string {
  const full = ev.detail?.full_content;
  if (typeof full === 'string' && full.trim()) return full;
  return ev.summary;
}

function getNoteTitle(ev: IncidentTimelineItem): string {
  const title = ev.detail?.title;
  return typeof title === 'string' ? title.trim() : '';
}

function getNoteSourceRef(ev: IncidentTimelineItem): { type: string; id: string; label: string } | null {
  const st = String(ev.detail?.source_type || '');
  const sid = String(ev.detail?.source_id || '');
  if (!st || !sid || st === 'manual') return null;
  const labelMap: Record<string, string> = {
    task: '查看原研判任务',
    swarm: '查看 Swarm 会诊',
    playbook_run: '查看剧本运行',
    conversation: '查看原对话',
  };
  return { type: st, id: sid, label: labelMap[st] || `查看 ${st}` };
}

function openNoteSource(refObj: { type: string; id: string }) {
  if (refObj.type === 'task') emit('open-task', refObj.id);
  else if (refObj.type === 'swarm') emit('open-swarm', refObj.id);
  else if (refObj.type === 'playbook_run') emit('open-playbook-run', refObj.id);
  else if (refObj.type === 'conversation') emit('open-conversation', refObj.id);
}

function getVerdictCandidate(ev: IncidentTimelineItem): Record<string, unknown> | null {
  const vc = ev.detail?.verdict_candidate;
  if (vc && typeof vc === 'object' && typeof (vc as Record<string, unknown>).verdict === 'string') {
    return vc as Record<string, unknown>;
  }
  return null;
}

async function adoptNoteVerdict(ev: IncidentTimelineItem) {
  if (!activeIncident.value) return;
  const vc = getVerdictCandidate(ev);
  if (!vc) return;
  adoptingNoteId.value = ev.id;
  try {
    await platformApi.updateIncidentVerdict(activeIncident.value.id, {
      verdict: String(vc.verdict),
      confidence: typeof vc.confidence === 'number' ? vc.confidence : 0.85,
      summary: String(vc.summary || getNoteFullContent(ev).slice(0, 500)),
      evidence: Array.isArray(vc.evidence) ? vc.evidence.map((x) => String(x)) : [],
      recommended_actions: Array.isArray(vc.recommended_actions)
        ? vc.recommended_actions.map((x) => String(x))
        : [],
    });
    emit('toast', '已采纳该研判记录为事件最新定性结论', 'success');
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '采纳研判结论失败', 'warn');
  } finally {
    adoptingNoteId.value = null;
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
    emit('mutated', activeIncident.value.id);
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
    emit('refresh', activeIncident.value.id);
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

async function handleEnrichArtifacts(artifactIds?: string[]) {
  if (!activeIncident.value) return;
  if (artifactIds && artifactIds.length === 1) {
    enrichingArtId.value = artifactIds[0];
  } else {
    enrichingAll.value = true;
  }
  try {
    const res = await platformApi.enrichIncidentArtifacts(
      activeIncident.value.id,
      artifactIds && artifactIds.length > 0 ? { artifact_ids: artifactIds } : {}
    );
    const modeLabel = res.gateway_used ? 'MCP Gateway' : '本地网关模拟';
    emit(
      'toast',
      `已完成 ${res.enriched_count} 项 IOC 威胁富化（${modeLabel} · ti/enrich_ioc）`,
      'success'
    );
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : 'IOC 威胁富化失败', 'warn');
  } finally {
    enrichingAll.value = false;
    enrichingArtId.value = null;
  }
}

function formatEnrichmentSummary(art: IncidentArtifactItem): {
  hasEnrichment: boolean;
  score: number | null;
  asnOrg: string;
  country: string;
  families: string[];
  lookupHits: Array<{ table_name: string; entry_value: string; note: string }>;
  summary: string;
  gatewayMode: string;
} {
  const enr = (art.enrichment || {}) as Record<string, unknown>;
  const score = typeof enr.threat_score === 'number' ? enr.threat_score : null;
  const asn = typeof enr.asn === 'string' ? enr.asn : '';
  const org = typeof enr.org === 'string' ? enr.org : '';
  const country = typeof enr.country === 'string' ? enr.country : '';
  const families = Array.isArray(enr.threat_families)
    ? enr.threat_families.map((x) => String(x)).filter(Boolean)
    : [];
  const lookupHits = Array.isArray(enr.lookup_matches)
    ? (enr.lookup_matches as Array<Record<string, unknown>>).map((m) => ({
        table_name: String(m.table_name || ''),
        entry_value: String(m.entry_value || ''),
        note: String(m.note || ''),
      }))
    : [];
  const summary = typeof enr.summary === 'string' ? enr.summary : '';
  const gatewayMode = typeof enr.gateway_mode === 'string' ? enr.gateway_mode : '';
  const hasEnrichment = Boolean(
    score !== null || asn || org || country || families.length || lookupHits.length || summary
  );
  return {
    hasEnrichment,
    score,
    asnOrg: [asn, org].filter(Boolean).join(' · '),
    country,
    families,
    lookupHits,
    summary,
    gatewayMode,
  };
}

async function handleAddTask() {
  if (!activeIncident.value || !newTaskTitle.value.trim()) return;
  addingTask.value = true;
  try {
    await platformApi.createIncidentTask(activeIncident.value.id, {
      title: newTaskTitle.value.trim(),
      priority: newTaskPriority.value,
    });
    newTaskTitle.value = '';
    emit('toast', '已添加处置清单任务', 'success');
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '添加清单任务失败', 'warn');
  } finally {
    addingTask.value = false;
  }
}

async function handleToggleTaskStatus(task: IncidentTaskItem) {
  if (!activeIncident.value) return;
  const nextStatus = task.status === 'done' ? 'pending' : 'done';
  busyTaskId.value = task.id;
  try {
    await platformApi.patchIncidentTask(activeIncident.value.id, task.id, {
      status: nextStatus,
    });
    emit('toast', nextStatus === 'done' ? '已完成处置项' : '已重新打开处置项', 'success');
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '更新处置项状态失败', 'warn');
  } finally {
    busyTaskId.value = null;
  }
}

async function handleDeleteTask(taskId: string) {
  if (!activeIncident.value) return;
  busyTaskId.value = taskId;
  try {
    await platformApi.deleteIncidentTask(activeIncident.value.id, taskId);
    emit('toast', '已移除处置清单项', 'info');
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '删除处置项失败', 'warn');
  } finally {
    busyTaskId.value = null;
  }
}

async function openArtifactDrilldown(art: IncidentArtifactItem) {
  if (!activeIncident.value) return;
  if (drilldownArtifact.value?.id === art.id) {
    drilldownArtifact.value = null;
    drilldownItems.value = [];
    return;
  }
  drilldownArtifact.value = art;
  drilldownItems.value = [];
  drilldownLoading.value = true;
  try {
    const res = await platformApi.findIncidentsByArtifact({
      value: art.value,
      artifact_type: art.artifact_type,
      exclude_incident_id: activeIncident.value.id,
      limit: 20,
    });
    drilldownItems.value = res.items;
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载跨事件关联失败', 'warn');
  } finally {
    drilldownLoading.value = false;
  }
}

async function handleTriggerTriage(mode: 'single' | 'swarm') {
  if (!activeIncident.value) return;
  actionBusy.value = mode;
  try {
    const res = await platformApi.triggerIncidentTriage(activeIncident.value.id, {
      mode,
    });
    const targetId = mode === 'single' ? res.task?.task_id || '' : res.swarm?.id || '';
    if (mode === 'single') {
      emit('toast', `已发起结构化 AI 研判任务 ${targetId}`, 'success');
    } else {
      emit('toast', `已启动多智能体 Swarm 联合会诊 ${targetId}`, 'success');
    }
    emit('execution-started', {
      kind: mode,
      targetId,
      label: mode === 'single' ? 'AI 结构化研判任务' : 'Swarm 多智能体联合会诊',
      startedAt: Date.now(),
      baselineVerdict: activeIncident.value.verdict,
      baselineApprovalCount: pendingApprovals.value.length,
      baselineTimelineSeq: activeIncident.value.last_timeline_seq,
    });
    emit('mutated', activeIncident.value.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '发起智能体研判失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleDecideApproval(approvalId: string, decision: 'approve' | 'reject') {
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
    emit('mutated', activeIncident.value.id);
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
    emit('refresh', activeIncident.value.id);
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

function handleJumpActiveExecution() {
  const exec = props.activeExecution;
  if (!exec || !exec.targetId) return;
  if (exec.kind === 'single') emit('open-task', exec.targetId);
  else if (exec.kind === 'swarm') emit('open-swarm', exec.targetId);
  else if (exec.kind === 'playbook') emit('open-playbook-run', exec.targetId);
}
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer-fade">
      <div
        v-if="open"
        class="fixed inset-0 z-40 flex justify-end bg-slate-950/35"
        @click.self="emit('close')"
      >
        <aside
          :class="[
            'h-full bg-white dark:bg-[#181b22] border-l border-slate-200 dark:border-[#2a2f3c] shadow-2xl flex flex-col min-w-0 transition-[max-width] duration-200',
            wideMode ? 'w-[1160px] max-w-[95vw]' : 'w-[800px] max-w-[92vw]',
          ]"
        >
          <!-- Sticky Drawer Top Bar -->
          <header
            class="shrink-0 px-5 py-3.5 border-b border-slate-200 dark:border-[#2a2f3c] bg-white dark:bg-[#181b22] space-y-2.5"
          >
            <div class="flex items-center justify-between gap-3">
              <div class="flex items-center gap-2 min-w-0">
                <button
                  v-if="activeIncident"
                  type="button"
                  class="inline-flex items-center gap-1.5 text-[12px] font-mono text-slate-600 dark:text-slate-300 hover:text-[#1476ff] transition-colors truncate"
                  title="点击复制事件 ID"
                  @click="copyText(activeIncident.id, 'inc-id', `已复制事件 ID: ${activeIncident.id}`)"
                >
                  <span>{{ activeIncident.id }}</span>
                  <Check v-if="copiedKey === 'inc-id'" class="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                  <Copy v-else class="w-3 h-3 opacity-60 shrink-0" />
                </button>
                <span v-else class="text-[12px] font-mono text-slate-400">
                  {{ incidentId || '事件详情' }}
                </span>

                <span v-if="totalCount > 1 && currentIndex >= 0" class="text-slate-300 dark:text-slate-600">·</span>

                <!-- Prev / Next Navigation -->
                <div
                  v-if="totalCount > 1 && currentIndex >= 0"
                  class="inline-flex items-center gap-1 text-[11.5px] text-slate-500 dark:text-slate-400 shrink-0"
                >
                  <button
                    type="button"
                    :disabled="currentIndex <= 0"
                    class="w-6 h-6 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] flex items-center justify-center disabled:opacity-35"
                    title="上一条事件"
                    @click="emit('navigate', 'prev')"
                  >
                    <ChevronLeft class="w-3.5 h-3.5" />
                  </button>
                  <span class="font-mono tabular-nums px-1">
                    {{ currentIndex + 1 }} / {{ totalCount }}
                  </span>
                  <button
                    type="button"
                    :disabled="currentIndex >= totalCount - 1"
                    class="w-6 h-6 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] flex items-center justify-center disabled:opacity-35"
                    title="下一条事件"
                    @click="emit('navigate', 'next')"
                  >
                    <ChevronRight class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <!-- Right Window Controls -->
              <div class="flex items-center gap-1.5 shrink-0">
                <button
                  v-if="activeIncident"
                  type="button"
                  class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[11.5px] text-slate-600 dark:text-slate-300 inline-flex items-center gap-1"
                  title="刷新事件详情"
                  @click="emit('refresh', activeIncident.id)"
                >
                  <RefreshCw :class="['w-3.5 h-3.5', loading ? 'animate-spin' : '']" />
                </button>
                <button
                  type="button"
                  class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[11.5px] text-slate-600 dark:text-slate-300 inline-flex items-center gap-1 whitespace-nowrap"
                  :title="wideMode ? '切回标准抽屉宽度' : '展开宽屏调查视图'"
                  @click="wideMode = !wideMode"
                >
                  <Minimize2 v-if="wideMode" class="w-3.5 h-3.5" />
                  <Maximize2 v-else class="w-3.5 h-3.5" />
                  <span class="hidden sm:inline">{{ wideMode ? '标准宽' : '宽屏' }}</span>
                </button>
                <button
                  type="button"
                  class="w-7 h-7 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-500 dark:text-slate-400 flex items-center justify-center"
                  title="关闭抽屉 (Esc)"
                  @click="emit('close')"
                >
                  <X class="w-4 h-4" />
                </button>
              </div>
            </div>

            <!-- Title + Severity/Status selectors -->
            <div v-if="activeIncident" class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0 flex-1 space-y-1">
                <h2 class="text-[16px] font-semibold text-slate-900 dark:text-slate-100 leading-snug">
                  {{ activeIncident.title }}
                </h2>
                <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11.5px] text-slate-500 dark:text-slate-400">
                  <span>{{ CATEGORY_LABEL[activeIncident.category] || activeIncident.category }}</span>
                  <span aria-hidden="true">·</span>
                  <span>{{ SOURCE_TYPE_LABEL[activeIncident.source_type] || activeIncident.source_type }}</span>
                  <span aria-hidden="true">·</span>
                  <span class="font-mono tabular-nums">
                    已持续 {{ formatOpenDuration(activeIncident.created_at, activeIncident.closed_at) }}
                  </span>
                  <span aria-hidden="true">·</span>
                  <span class="font-mono tabular-nums">更新于 {{ formatTime(activeIncident.updated_at) }}</span>
                </div>
              </div>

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
                  <option v-for="st in legalStatusOptions" :key="st" :value="st">
                    {{ STATUS_LABEL[st] || st }}
                  </option>
                </select>
              </div>
            </div>
          </header>

          <!-- Loading Skeleton -->
          <div
            v-if="loading && !activeIncident"
            class="flex-1 flex items-center justify-center text-[13px] text-slate-400 gap-2"
          >
            <Loader2 class="w-4 h-4 animate-spin" />
            <span>正在加载事件上下文...</span>
          </div>

          <!-- Drawer Scrollable Body -->
          <div
            v-else-if="activeIncident && detail"
            class="flex-1 min-h-0 overflow-y-auto divide-y divide-slate-200 dark:divide-[#2a2f3c]"
          >
            <!-- 1. Interactive Lifecycle Stepper -->
            <section class="px-5 py-3 bg-slate-50/70 dark:bg-[#14171f]">
              <div
                v-if="activeIncident.status === 'false_positive'"
                class="flex items-center justify-between gap-3 text-[12px]"
              >
                <div class="text-slate-600 dark:text-slate-300">
                  当前事件已定性为 <span class="font-semibold text-slate-800 dark:text-slate-100">误报</span>，生命周期已终止。
                </div>
                <button
                  type="button"
                  :disabled="actionBusy === 'status'"
                  class="h-7 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] font-medium text-[#1476ff] whitespace-nowrap"
                  @click="handleStatusChange('triaging')"
                >
                  重新打开研判
                </button>
              </div>
              <div v-else class="flex items-center justify-between gap-1 overflow-x-auto">
                <template v-for="(step, idx) in LIFECYCLE_STEPS" :key="step.status">
                  <button
                    type="button"
                    :disabled="!canTransitionTo(step.status) || actionBusy === 'status'"
                    :class="[
                      'px-2.5 py-1 rounded-md text-[12px] whitespace-nowrap transition-colors shrink-0 inline-flex items-center gap-1.5',
                      activeIncident.status === step.status
                        ? 'bg-[#1476ff] text-white font-medium'
                        : idx < currentStepIndex
                          ? 'text-emerald-600 dark:text-emerald-400 hover:bg-slate-200/60 dark:hover:bg-[#222733] disabled:opacity-80 disabled:hover:bg-transparent'
                          : canTransitionTo(step.status)
                            ? 'text-slate-600 dark:text-slate-300 hover:bg-slate-200/70 dark:hover:bg-[#222733] cursor-pointer'
                            : 'text-slate-400 dark:text-slate-500 cursor-default',
                    ]"
                    :title="
                      activeIncident.status === step.status
                        ? '当前所处阶段'
                        : canTransitionTo(step.status)
                          ? `点击流转至「${step.label}」`
                          : '需按生命周期顺序推进'
                    "
                    @click="canTransitionTo(step.status) && handleStatusChange(step.status)"
                  >
                    <span class="font-mono tabular-nums text-[10.5px] opacity-75">0{{ idx + 1 }}</span>
                    <span>{{ step.label }}</span>
                  </button>
                  <ChevronRight
                    v-if="idx < LIFECYCLE_STEPS.length - 1"
                    class="w-3.5 h-3.5 text-slate-300 dark:text-slate-600 shrink-0"
                  />
                </template>
              </div>
            </section>

            <!-- 2. High-Priority DBOS Pending Approvals Gate -->
            <section
              v-if="pendingApprovals.length > 0"
              class="px-5 py-3.5 bg-amber-50/75 dark:bg-amber-950/20 space-y-3"
            >
              <div
                v-for="ap in pendingApprovals"
                :key="ap.id"
                class="space-y-2.5"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="flex items-center gap-2 text-[13px] font-semibold text-amber-800 dark:text-amber-300">
                    <AlertTriangle class="w-4 h-4 shrink-0" />
                    <span>待审批高危处置 · {{ ap.playbook_name }}</span>
                    <span class="font-mono text-[11px] font-normal opacity-80">{{ ap.id }}</span>
                  </div>
                  <button
                    type="button"
                    class="text-[11.5px] text-amber-700 dark:text-amber-300 hover:underline inline-flex items-center gap-1 whitespace-nowrap"
                    @click="emit('open-playbook-run', ap.run_id)"
                  >
                    <span>查看剧本实例</span>
                    <ExternalLink class="w-3 h-3" />
                  </button>
                </div>
                <p class="text-[12.5px] text-slate-700 dark:text-slate-200 leading-relaxed">
                  {{ ap.action_summary || ap.node_label }}
                </p>
                <div class="flex flex-wrap items-center gap-2">
                  <input
                    v-model="approvalComments[ap.id]"
                    type="text"
                    placeholder="审批意见（可选）..."
                    class="flex-1 min-w-[200px] h-8 px-2.5 rounded-md border border-amber-300/80 dark:border-amber-800/70 bg-white dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
                  />
                  <button
                    type="button"
                    :disabled="actionBusy === `approval-${ap.id}`"
                    class="h-8 px-3 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white text-[12px] font-medium inline-flex items-center gap-1 whitespace-nowrap disabled:opacity-50"
                    @click="handleDecideApproval(ap.id, 'approve')"
                  >
                    <Check class="w-3.5 h-3.5" />
                    <span>批准执行</span>
                  </button>
                  <button
                    type="button"
                    :disabled="actionBusy === `approval-${ap.id}`"
                    class="h-8 px-3 rounded-md border border-rose-300 dark:border-rose-800 text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/30 text-[12px] font-medium inline-flex items-center gap-1 whitespace-nowrap disabled:opacity-50"
                    @click="handleDecideApproval(ap.id, 'reject')"
                  >
                    <X class="w-3.5 h-3.5" />
                    <span>驳回</span>
                  </button>
                </div>
              </div>
            </section>

            <!-- 3. Active Execution Live Feedback Bar -->
            <section
              v-if="activeExecution"
              class="px-5 py-2.5 bg-[#1476ff]/6 dark:bg-[#3b8bff]/10 flex flex-wrap items-center justify-between gap-2 text-[12px]"
            >
              <div class="flex items-center gap-2 text-slate-700 dark:text-slate-200 min-w-0">
                <Loader2 class="w-3.5 h-3.5 animate-spin text-[#1476ff] shrink-0" />
                <span class="truncate">
                  正在跟踪 <strong>{{ activeExecution.label }}</strong>
                  <span v-if="activeExecution.targetId" class="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                    ({{ activeExecution.targetId }})
                  </span>
                  ，研判写回或产生审批单后将自动刷新
                </span>
              </div>
              <div class="flex items-center gap-2 shrink-0">
                <button
                  v-if="activeExecution.targetId"
                  type="button"
                  class="text-[#1476ff] hover:underline inline-flex items-center gap-1 whitespace-nowrap"
                  @click="handleJumpActiveExecution"
                >
                  <span>查看详情</span>
                  <ExternalLink class="w-3 h-3" />
                </button>
                <button
                  type="button"
                  class="text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
                  title="停止自动轮询提示"
                  @click="emit('execution-dismissed')"
                >
                  <X class="w-3.5 h-3.5" />
                </button>
              </div>
            </section>

            <!-- 4. Cross-Engine Action Toolbar -->
            <section class="px-5 py-3 flex flex-wrap items-center gap-2">
              <button
                type="button"
                class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
                @click="focusFollowupComposer('manual_note')"
              >
                <FilePlus2 class="w-3.5 h-3.5" />
                <span>添加跟进说明</span>
              </button>
              <button
                type="button"
                class="h-8 px-3 rounded-md border border-[#1476ff]/40 bg-blue-50/60 dark:bg-blue-950/30 hover:bg-blue-100/70 dark:hover:bg-blue-950/50 text-[#1476ff] dark:text-[#6ea8ff] text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
                @click="emit('start-incident-chat', activeIncident.id)"
              >
                <MessageSquare class="w-3.5 h-3.5" />
                <span>对话深挖</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 whitespace-nowrap disabled:opacity-50"
                @click="handleTriggerTriage('single')"
              >
                <Loader2 v-if="actionBusy === 'single'" class="w-3.5 h-3.5 animate-spin" />
                <Bot v-else class="w-3.5 h-3.5 text-[#1476ff]" />
                <span>AI 结构化研判</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 whitespace-nowrap disabled:opacity-50"
                @click="handleTriggerTriage('swarm')"
              >
                <Loader2 v-if="actionBusy === 'swarm'" class="w-3.5 h-3.5 animate-spin" />
                <Network v-else class="w-3.5 h-3.5 text-[#1476ff]" />
                <span>Swarm 联合会诊</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 whitespace-nowrap disabled:opacity-50"
                @click="emit('open-playbook-modal', { batchIocs: false, selectedIocs: [] })"
              >
                <Workflow class="w-3.5 h-3.5 text-amber-500" />
                <span>触发 SOAR 剧本</span>
              </button>
              <button
                type="button"
                :disabled="actionBusy !== null"
                :class="[
                  'h-8 px-3 rounded-md text-[12px] inline-flex items-center gap-1.5 whitespace-nowrap disabled:opacity-50 transition-colors',
                  shouldHighlightArchive
                    ? 'border border-emerald-500/60 bg-emerald-50/80 dark:bg-emerald-950/30 text-emerald-700 dark:text-emerald-300 font-medium hover:bg-emerald-100/80'
                    : 'border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-700 dark:text-slate-200',
                ]"
                @click="handleArchiveKb"
              >
                <Loader2 v-if="actionBusy === 'kb'" class="w-3.5 h-3.5 animate-spin" />
                <BookOpen v-else class="w-3.5 h-3.5 text-emerald-500" />
                <span>{{ shouldHighlightArchive ? '建议归档复盘至知识库' : '归档复盘至知识库' }}</span>
              </button>
            </section>

            <!-- 5. Overview & Agent Verdict (Flat Hairline Layout, adapts to wideMode) -->
            <section
              :class="[
                'divide-y divide-slate-200 dark:divide-[#2a2f3c]',
                wideMode ? 'grid grid-cols-2 divide-y-0 divide-x' : '',
              ]"
            >
              <!-- Event Summary & Scope -->
              <div class="px-5 py-4 space-y-3">
                <div class="flex items-center justify-between gap-2">
                  <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                    事件摘要与影响面
                  </h3>
                  <button
                    type="button"
                    class="text-[11.5px] text-[#1476ff] hover:underline whitespace-nowrap"
                    @click="editingResolution = !editingResolution"
                  >
                    {{ editingResolution ? '取消编辑结论' : '编辑处置结论' }}
                  </button>
                </div>

                <p class="text-[12.5px] text-slate-600 dark:text-slate-300 leading-relaxed whitespace-pre-wrap">
                  {{ activeIncident.summary || '暂无详细摘要。' }}
                </p>

                <dl class="pt-2 border-t border-slate-100 dark:border-[#232836] space-y-1.5 text-[12px]">
                  <div class="flex items-baseline gap-3">
                    <dt class="text-slate-400 shrink-0 w-16">受影响资产</dt>
                    <dd class="font-mono text-slate-700 dark:text-slate-200 break-all">
                      {{ activeIncident.affected_assets.length > 0 ? activeIncident.affected_assets.join(' · ') : '未登记' }}
                    </dd>
                  </div>
                  <div class="flex items-baseline gap-3">
                    <dt class="text-slate-400 shrink-0 w-16">ATT&amp;CK</dt>
                    <dd class="font-mono text-slate-700 dark:text-slate-200">
                      {{ activeIncident.mitre_techniques.length > 0 ? activeIncident.mitre_techniques.join(' · ') : '未映射' }}
                    </dd>
                  </div>
                </dl>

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
                  class="pt-2 border-t border-slate-100 dark:border-[#232836] text-[12px] text-emerald-700 dark:text-emerald-300 leading-relaxed"
                >
                  <span class="font-medium">处置结论：</span>{{ activeIncident.resolution_summary }}
                </div>
              </div>

              <!-- Agent Verdict -->
              <div class="px-5 py-4 space-y-3">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-1.5">
                    <Sparkles class="w-3.5 h-3.5 text-[#1476ff]" />
                    <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                      智能体定性研判
                    </h3>
                  </div>
                  <button
                    type="button"
                    class="text-[11.5px] text-[#1476ff] hover:underline whitespace-nowrap"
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
            </section>

            <!-- 6. Detail Sub-Tabs -->
            <section>
              <div class="px-5 border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-3">
                <div class="flex items-center gap-5 overflow-x-auto">
                  <button
                    type="button"
                    :class="[
                      'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors whitespace-nowrap',
                      detailSubTab === 'notes'
                        ? 'border-[#1476ff] text-[#1476ff]'
                        : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                    ]"
                    @click="detailSubTab = 'notes'"
                  >
                    跟进说明 ({{ followupNotes.length }})
                  </button>
                  <button
                    type="button"
                    :class="[
                      'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors whitespace-nowrap',
                      detailSubTab === 'tasks'
                        ? 'border-[#1476ff] text-[#1476ff]'
                        : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                    ]"
                    @click="detailSubTab = 'tasks'"
                  >
                    处置清单 ({{ doneTasksCount }}/{{ incidentTasks.length }})
                  </button>
                  <button
                    type="button"
                    :class="[
                      'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors whitespace-nowrap',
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
                      'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors whitespace-nowrap',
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
                      'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors whitespace-nowrap',
                      detailSubTab === 'links'
                        ? 'border-[#1476ff] text-[#1476ff]'
                        : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                    ]"
                    @click="detailSubTab = 'links'"
                  >
                    关联对象 ({{ detail.links.length }})
                  </button>
                  <button
                    type="button"
                    :class="[
                      'py-2.5 text-[12.5px] font-medium border-b-2 transition-colors whitespace-nowrap',
                      detailSubTab === 'timeline'
                        ? 'border-[#1476ff] text-[#1476ff]'
                        : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
                    ]"
                    @click="detailSubTab = 'timeline'"
                  >
                    审计时间线 ({{ detail.timeline.length }})
                  </button>
                </div>

                <div v-if="detailSubTab === 'iocs'" class="flex items-center gap-2 shrink-0">
                  <button
                    v-if="detail.artifacts.length > 0"
                    type="button"
                    :disabled="enrichingAll"
                    class="h-7 px-2.5 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[11.5px] text-slate-700 dark:text-slate-200 font-medium inline-flex items-center gap-1 whitespace-nowrap disabled:opacity-50"
                    @click="
                      handleEnrichArtifacts(
                        selectedIocValues.length > 0
                          ? detail.artifacts.filter((a) => selectedIocValues.includes(a.value)).map((a) => a.id)
                          : undefined
                      )
                    "
                  >
                    <Loader2 v-if="enrichingAll" class="w-3 h-3 animate-spin" />
                    <Zap v-else class="w-3 h-3 text-[#1476ff]" />
                    <span>
                      {{ selectedIocValues.length > 0 ? `富化已选 (${selectedIocValues.length})` : 'MCP 全部富化' }}
                    </span>
                  </button>
                  <button
                    v-if="selectedIocValues.length > 0"
                    type="button"
                    class="h-7 px-2.5 rounded bg-[#1476ff] text-white text-[11.5px] font-medium inline-flex items-center gap-1 whitespace-nowrap"
                    @click="emit('open-playbook-modal', { batchIocs: true, selectedIocs: [...selectedIocValues] })"
                  >
                    <Play class="w-3 h-3" />
                    <span>批量狩猎已选 {{ selectedIocValues.length }} 条</span>
                  </button>
                </div>
              </div>

              <!-- SUB-TAB: Case Checklist Tasks -->
              <div v-if="detailSubTab === 'tasks'" class="px-5 py-4 space-y-3.5">
                <div class="flex flex-wrap items-center gap-2">
                  <select
                    v-model="newTaskPriority"
                    class="h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] font-mono"
                  >
                    <option value="P0">P0</option>
                    <option value="P1">P1</option>
                    <option value="P2">P2</option>
                    <option value="P3">P3</option>
                  </select>
                  <input
                    v-model="newTaskTitle"
                    type="text"
                    maxlength="220"
                    placeholder="添加标准化调查或遏制核查项（如：核对涉事账号 MFA 登录日志）..."
                    class="flex-1 min-w-[220px] h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
                    @keyup.enter="handleAddTask"
                  />
                  <button
                    type="button"
                    :disabled="addingTask || !newTaskTitle.trim()"
                    class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1 whitespace-nowrap disabled:opacity-50"
                    @click="handleAddTask"
                  >
                    <Loader2 v-if="addingTask" class="w-3.5 h-3.5 animate-spin" />
                    <Plus v-else class="w-3.5 h-3.5" />
                    <span>添加核查项</span>
                  </button>
                </div>

                <div v-if="incidentTasks.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                  暂无处置清单任务，可在上方添加标准调查与遏制核查步骤。
                </div>

                <div v-else class="divide-y divide-slate-100 dark:divide-[#232836] border border-slate-200 dark:border-[#2a2f3c] rounded-lg overflow-hidden">
                  <div
                    v-for="task in incidentTasks"
                    :key="task.id"
                    class="px-3.5 py-2.5 bg-white dark:bg-[#1a1e28] flex items-start justify-between gap-3"
                  >
                    <div class="flex items-start gap-2.5 min-w-0 flex-1">
                      <input
                        type="checkbox"
                        :checked="task.status === 'done'"
                        :disabled="busyTaskId === task.id"
                        class="mt-0.5 rounded border-slate-300"
                        @change="handleToggleTaskStatus(task)"
                      />
                      <div class="min-w-0 space-y-0.5">
                        <div
                          :class="[
                            'text-[12.5px] leading-snug',
                            task.status === 'done'
                              ? 'line-through text-slate-400'
                              : 'text-slate-800 dark:text-slate-100 font-medium',
                          ]"
                        >
                          {{ task.title }}
                        </div>
                        <div class="flex flex-wrap items-center gap-x-2 text-[11px] text-slate-400">
                          <span class="font-mono font-medium text-slate-500 dark:text-slate-300">{{ task.priority }}</span>
                          <span aria-hidden="true">·</span>
                          <span>{{ INCIDENT_TASK_STATUS_LABEL[task.status] || task.status }}</span>
                          <span aria-hidden="true">·</span>
                          <span>负责人 {{ task.assignee }}</span>
                          <template v-if="task.completed_at">
                            <span aria-hidden="true">·</span>
                            <span class="font-mono tabular-nums">完成于 {{ formatTime(task.completed_at) }}</span>
                          </template>
                        </div>
                        <p v-if="task.notes" class="text-[11.5px] text-slate-500 dark:text-slate-400">
                          {{ task.notes }}
                        </p>
                      </div>
                    </div>
                    <div class="flex items-center gap-2 shrink-0">
                      <button
                        v-if="task.playbook_id"
                        type="button"
                        class="h-6 px-2 rounded border border-[#1476ff]/40 text-[#1476ff] text-[11px] hover:bg-blue-50 dark:hover:bg-blue-950/30 whitespace-nowrap"
                        @click="emit('open-playbook-modal', { batchIocs: false, selectedIocs: [] })"
                      >
                        执行关联剧本
                      </button>
                      <button
                        type="button"
                        :disabled="busyTaskId === task.id"
                        class="text-slate-400 hover:text-rose-500 disabled:opacity-40"
                        title="删除此清单项"
                        @click="handleDeleteTask(task.id)"
                      >
                        <Trash2 class="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <!-- SUB-TAB: IOCs -->
              <div v-else-if="detailSubTab === 'iocs'" class="px-5 py-4 space-y-3">
                <!-- Quick Filter + Manual Add -->
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="inline-flex items-center rounded-md bg-slate-100 dark:bg-[#111318] p-0.5 border border-slate-200/80 dark:border-[#2a2f3c] text-[11.5px]">
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        iocFilter === 'all'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="iocFilter = 'all'"
                    >
                      全部 ({{ detail.artifacts.length }})
                    </button>
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        iocFilter === 'external'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="iocFilter = 'external'"
                    >
                      仅外网
                    </button>
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        iocFilter === 'risky'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="iocFilter = 'risky'"
                    >
                      恶意 / 可疑
                    </button>
                  </div>
                </div>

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
                    class="flex-1 min-w-[200px] h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] font-mono focus:outline-none focus:border-[#1476ff]"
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
                    class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] font-medium whitespace-nowrap disabled:opacity-50"
                    @click="handleAddIoc"
                  >
                    添加 IOC
                  </button>
                </div>

                <div v-if="filteredArtifacts.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                  {{ detail.artifacts.length === 0 ? '暂未提取到 IOC，提交含 IP/域名/Hash/CVE 的评论或关联告警后将自动入库。' : '当前筛选条件下无匹配 IOC。' }}
                </div>

                <div v-else class="overflow-x-auto">
                  <table class="w-full text-left border-collapse text-[12px]">
                    <thead>
                      <tr class="border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-400 font-medium">
                        <th class="py-2 pr-2 w-7"></th>
                        <th class="py-2 pr-3 w-16">类型</th>
                        <th class="py-2 pr-3">指标值</th>
                        <th class="py-2 pr-3 w-14">边界</th>
                        <th class="py-2 pr-3 w-24">跨事件</th>
                        <th class="py-2 w-24">信誉</th>
                      </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
                      <tr
                        v-for="art in filteredArtifacts"
                        :key="art.id"
                        class="group hover:bg-slate-50/80 dark:hover:bg-[#1e2330]"
                      >
                        <td class="py-2 pr-2">
                          <input
                            type="checkbox"
                            :checked="selectedIocValues.includes(art.value)"
                            class="rounded border-slate-300"
                            @change="toggleIocSelection(art.value)"
                          />
                        </td>
                        <td class="py-2 pr-3 font-mono text-[11px] text-slate-500">
                          {{ art.artifact_type }}
                        </td>
                        <td class="py-2 pr-3">
                          <div class="flex items-center gap-1.5">
                            <span class="font-mono text-slate-800 dark:text-slate-100 break-all">
                              {{ art.value }}
                            </span>
                            <button
                              type="button"
                              class="opacity-0 group-hover:opacity-100 text-slate-400 hover:text-[#1476ff] shrink-0 transition-opacity"
                              title="复制原值"
                              @click="copyText(art.value, `ioc-${art.id}`, `已复制 ${art.value}`)"
                            >
                              <Check v-if="copiedKey === `ioc-${art.id}`" class="w-3 h-3 text-emerald-500" />
                              <Copy v-else class="w-3 h-3" />
                            </button>
                            <button
                              v-if="['ipv4', 'domain', 'url', 'hostname', 'email'].includes(art.artifact_type)"
                              type="button"
                              class="opacity-0 group-hover:opacity-100 text-slate-400 hover:text-amber-500 shrink-0 transition-opacity"
                              title="复制防误触 (Defang) 格式"
                              @click="copyText(defangIocValue(art.artifact_type, art.value), `defang-${art.id}`, '已复制 Defang 安全格式')"
                            >
                              <Shield class="w-3 h-3" />
                            </button>
                          </div>
                          <div class="text-[10.5px] text-slate-400 flex flex-wrap items-center gap-x-2">
                            <span>来源 {{ art.source }}</span>
                            <template v-if="formatEnrichmentSummary(art).hasEnrichment">
                              <span aria-hidden="true">·</span>
                              <span
                                v-if="formatEnrichmentSummary(art).score !== null"
                                class="font-mono tabular-nums text-slate-600 dark:text-slate-300"
                              >
                                威胁分 {{ formatEnrichmentSummary(art).score }}/100
                              </span>
                              <span v-if="formatEnrichmentSummary(art).country" class="font-mono">
                                {{ formatEnrichmentSummary(art).country }}
                              </span>
                              <span v-if="formatEnrichmentSummary(art).asnOrg">
                                {{ formatEnrichmentSummary(art).asnOrg }}
                              </span>
                            </template>
                          </div>
                          <div
                            v-if="formatEnrichmentSummary(art).hasEnrichment"
                            class="mt-1 text-[11px] text-slate-600 dark:text-slate-300 space-y-0.5"
                          >
                            <div v-if="formatEnrichmentSummary(art).summary" class="leading-snug">
                              {{ formatEnrichmentSummary(art).summary }}
                            </div>
                            <div
                              v-if="formatEnrichmentSummary(art).lookupHits.length > 0"
                              class="text-[10.5px] text-amber-600 dark:text-amber-400 font-medium"
                            >
                              命中查找表：{{ formatEnrichmentSummary(art).lookupHits.map((m) => `${m.table_name}(${m.note || m.entry_value})`).join(' · ') }}
                            </div>
                          </div>
                        </td>
                        <td class="py-2 pr-3 text-[11.5px] text-slate-500 whitespace-nowrap align-top">
                          {{ art.is_internal ? '内网' : '外网' }}
                        </td>
                        <td class="py-2 pr-3 font-mono tabular-nums text-[11.5px] whitespace-nowrap align-top">
                          <button
                            v-if="art.related_incident_count > 0"
                            type="button"
                            :class="[
                              'inline-flex items-center gap-1 hover:underline font-medium',
                              drilldownArtifact?.id === art.id
                                ? 'text-[#1476ff] dark:text-[#6ea8ff]'
                                : 'text-amber-600 dark:text-amber-400',
                            ]"
                            title="点击查看关联历史事件并快速跳转"
                            @click="openArtifactDrilldown(art)"
                          >
                            <span>关联 {{ art.related_incident_count }} 起</span>
                            <ChevronDown
                              v-if="drilldownArtifact?.id === art.id"
                              class="w-3 h-3"
                            />
                            <ChevronRight v-else class="w-3 h-3" />
                          </button>
                          <span v-else class="text-slate-400">—</span>
                        </td>
                        <td class="py-2 align-top">
                          <div class="flex items-center gap-1.5">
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
                            <button
                              type="button"
                              :disabled="enrichingArtId === art.id"
                              class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[11px] text-[#1476ff] whitespace-nowrap disabled:opacity-50"
                              title="调用 MCP Gateway 富化单条 IOC"
                              @click="handleEnrichArtifacts([art.id])"
                            >
                              <Loader2 v-if="enrichingArtId === art.id" class="w-3 h-3 animate-spin" />
                              <span v-else>富化</span>
                            </button>
                          </div>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <!-- P1: Cross-Incident IOC Drill-Down Panel -->
                <div
                  v-if="drilldownArtifact"
                  class="rounded-md border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] overflow-hidden"
                >
                  <div class="px-3.5 py-2 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-2 text-[12px]">
                    <div class="flex items-center gap-2 min-w-0">
                      <Link2 class="w-3.5 h-3.5 text-[#1476ff] shrink-0" />
                      <span class="font-medium text-slate-800 dark:text-slate-100 whitespace-nowrap">
                        跨事件 IOC 关联追踪
                      </span>
                      <span class="font-mono text-[11.5px] text-slate-500 truncate">
                        {{ drilldownArtifact.artifact_type }} · {{ drilldownArtifact.value }}
                      </span>
                    </div>
                    <button
                      type="button"
                      class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                      title="收起关联面板"
                      @click="
                        drilldownArtifact = null;
                        drilldownItems = [];
                      "
                    >
                      <X class="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <div
                    v-if="drilldownLoading"
                    class="py-5 text-center text-[12px] text-slate-400 inline-flex items-center justify-center w-full gap-1.5"
                  >
                    <Loader2 class="w-3.5 h-3.5 animate-spin" />
                    <span>正在检索关联历史事件...</span>
                  </div>

                  <div
                    v-else-if="drilldownItems.length === 0"
                    class="py-5 text-center text-[12px] text-slate-400"
                  >
                    未找到包含该指标的其他事件。
                  </div>

                  <div v-else class="divide-y divide-slate-200/70 dark:divide-[#232836]">
                    <button
                      v-for="rel in drilldownItems"
                      :key="rel.id"
                      type="button"
                      class="w-full px-3.5 py-2.5 text-left hover:bg-white dark:hover:bg-[#1e2330] flex items-center justify-between gap-3 transition-colors"
                      @click="emit('jump-incident', rel.id)"
                    >
                      <div class="min-w-0 space-y-0.5">
                        <div class="flex items-center gap-2 text-[11px]">
                          <span class="font-mono text-slate-500">{{ rel.id }}</span>
                          <span :class="severityTextClass(rel.severity)">
                            {{ SEVERITY_LABEL[rel.severity] || rel.severity }} · {{ rel.priority }}
                          </span>
                          <span :class="statusTextClass(rel.status)">
                            {{ STATUS_LABEL[rel.status] || rel.status }}
                          </span>
                        </div>
                        <div class="text-[12.5px] font-medium text-slate-800 dark:text-slate-100 truncate">
                          {{ rel.title }}
                        </div>
                      </div>
                      <div class="flex items-center gap-2 shrink-0 text-[11px] text-slate-400">
                        <span class="font-mono tabular-nums">{{ formatTime(rel.updated_at) }}</span>
                        <span class="text-[#1476ff] font-medium whitespace-nowrap">切换查看</span>
                      </div>
                    </button>
                  </div>
                </div>
              </div>

              <!-- SUB-TAB: Linked Alerts -->
              <div v-else-if="detailSubTab === 'alerts'" class="divide-y divide-slate-100 dark:divide-[#232836]">
                <div v-if="detail.alerts.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                  当前事件暂无关联告警。
                </div>
                <div v-for="al in detail.alerts" :key="al.id" class="px-5 py-3.5 space-y-2">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex items-center gap-2 min-w-0">
                      <span :class="['text-[11.5px] shrink-0', severityTextClass(al.severity)]">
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
                  <p v-if="al.description" class="text-[12px] text-slate-600 dark:text-slate-300 leading-relaxed">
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
                      class="text-[#1476ff] hover:underline inline-flex items-center gap-1 whitespace-nowrap"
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

              <!-- SUB-TAB: Follow-up Notes (Human + Agent Worklog) -->
              <div v-else-if="detailSubTab === 'notes'" class="px-5 py-4 space-y-4">
                <!-- Composer -->
                <div class="rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171d] p-3.5 space-y-2.5">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="inline-flex items-center rounded-md bg-white dark:bg-[#1b1f29] p-0.5 border border-slate-200 dark:border-[#2e3545] text-[11.5px]">
                      <button
                        v-for="opt in FOLLOWUP_NOTE_OPTIONS"
                        :key="opt.value"
                        type="button"
                        :class="[
                          'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
                          noteTypeInput === opt.value
                            ? 'bg-[#1476ff] text-white font-medium'
                            : 'text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white',
                        ]"
                        @click="noteTypeInput = opt.value"
                      >
                        {{ opt.label }}
                      </button>
                    </div>
                    <span class="text-[11px] text-slate-400">
                      支持自动提取 IOC · Ctrl/Cmd + Enter 提交
                    </span>
                  </div>

                  <input
                    v-if="!isSlashCommandInput"
                    v-model="noteTitleInput"
                    type="text"
                    maxlength="160"
                    placeholder="跟进标题（可选，例如：业务侧核实情况 / WAF 封禁复测结果）"
                    class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] text-[12px] text-slate-800 dark:text-slate-100 focus:outline-none focus:border-[#1476ff]"
                  />

                  <div class="flex items-end gap-2">
                    <textarea
                      ref="noteTextareaRef"
                      v-model="commentInput"
                      rows="3"
                      placeholder="补充人工排查结论，或输入 / 调用快捷调查指令（/enrich /whois /asset /waf /lookup /triage）..."
                      class="flex-1 p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] text-[12px] text-slate-800 dark:text-slate-100 focus:outline-none focus:border-[#1476ff] leading-relaxed"
                      @keydown="handleCommentKeydown"
                    />
                    <button
                      type="button"
                      :disabled="sendingComment || !commentInput.trim()"
                      class="h-9 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 disabled:opacity-50 shrink-0 whitespace-nowrap"
                      @click="handleSendComment"
                    >
                      <Loader2 v-if="sendingComment" class="w-3.5 h-3.5 animate-spin" />
                      <Terminal v-else-if="isSlashCommandInput" class="w-3.5 h-3.5" />
                      <Send v-else class="w-3.5 h-3.5" />
                      <span>{{ isSlashCommandInput ? '执行指令' : '提交跟进' }}</span>
                    </button>
                  </div>

                  <!-- Quick /command bar or interactive slash suggestions -->
                  <div
                    v-if="isSlashCommandInput && matchedSlashCommands.length > 0"
                    class="rounded-md border border-slate-200 dark:border-[#2e3545] bg-white dark:bg-[#181b22] divide-y divide-slate-100 dark:divide-[#232836]"
                  >
                    <button
                      v-for="item in matchedSlashCommands"
                      :key="item.cmd"
                      type="button"
                      class="w-full px-3 py-1.5 text-left hover:bg-slate-50 dark:hover:bg-[#222733] flex items-center justify-between gap-3 text-[11.5px]"
                      @click="applySlashCommandTemplate(item.cmd)"
                    >
                      <div class="flex items-center gap-2 min-w-0">
                        <span class="font-mono font-semibold text-[#1476ff]">{{ item.cmd }}</span>
                        <span class="text-slate-700 dark:text-slate-200 font-medium whitespace-nowrap">{{ item.label }}</span>
                        <span class="text-slate-400 truncate">{{ item.description }}</span>
                      </div>
                      <span class="font-mono text-[10.5px] text-slate-400 shrink-0 hidden sm:inline">{{ item.usage }}</span>
                    </button>
                  </div>
                  <div v-else class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
                    <span class="inline-flex items-center gap-1 text-slate-400">
                      <Terminal class="w-3 h-3" />
                      <span>快捷指令：</span>
                    </span>
                    <button
                      v-for="item in FOLLOWUP_SLASH_COMMANDS"
                      :key="item.cmd"
                      type="button"
                      class="font-mono text-[#1476ff] hover:underline"
                      :title="item.description"
                      @click="applySlashCommandTemplate(item.cmd)"
                    >
                      {{ item.cmd }}
                    </button>
                  </div>
                </div>

                <!-- Filter Bar -->
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="inline-flex items-center rounded-md bg-slate-100 dark:bg-[#111318] p-0.5 border border-slate-200/80 dark:border-[#2a2f3c] text-[11.5px]">
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        noteTypeFilter === 'all'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="noteTypeFilter = 'all'"
                    >
                      全部 ({{ followupNotes.length }})
                    </button>
                    <button
                      v-for="opt in FOLLOWUP_NOTE_OPTIONS"
                      :key="opt.value"
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        noteTypeFilter === opt.value
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="noteTypeFilter = opt.value"
                    >
                      {{ opt.label }}
                    </button>
                  </div>
                  <span class="text-[11px] text-slate-400">按最新记录优先展示</span>
                </div>

                <!-- Follow-up Cards -->
                <div v-if="filteredFollowupNotes.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                  暂无跟进说明。你可以在上方补充人工排查记录，或触发 AI 研判 / Swarm 会诊 / SOAR 剧本自动写回结果。
                </div>

                <div v-else class="space-y-3">
                  <article
                    v-for="ev in filteredFollowupNotes"
                    :key="ev.id"
                    class="rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-white dark:bg-[#1a1e28] p-3.5 space-y-2.5"
                  >
                    <div class="flex flex-wrap items-center justify-between gap-2">
                      <div class="flex flex-wrap items-center gap-2 min-w-0">
                        <span
                          :class="[
                            'px-2 py-0.5 rounded border text-[11px] font-medium whitespace-nowrap',
                            followupNoteBadgeClass(getFollowupNoteType(ev)),
                          ]"
                        >
                          {{ FOLLOWUP_NOTE_TYPE_LABEL[getFollowupNoteType(ev)] }}
                        </span>
                        <span
                          class="inline-flex items-center gap-1 text-[11.5px] font-medium text-slate-700 dark:text-slate-200"
                        >
                          <Bot
                            v-if="ev.actor_type === 'agent'"
                            class="w-3.5 h-3.5 text-[#1476ff] shrink-0"
                          />
                          <Workflow
                            v-else-if="ev.actor_type === 'playbook'"
                            class="w-3.5 h-3.5 text-emerald-500 shrink-0"
                          />
                          <User
                            v-else
                            class="w-3.5 h-3.5 text-slate-400 shrink-0"
                          />
                          <span>
                            {{
                              ev.actor_type === 'agent'
                                ? `智能体 · ${ev.actor_id}`
                                : ev.actor_type === 'playbook'
                                  ? `剧本 · ${ev.actor_id}`
                                  : `人工 · ${ev.actor_id}`
                            }}
                          </span>
                        </span>
                        <span class="font-mono tabular-nums text-[11px] text-slate-400">
                          #{{ ev.seq }}
                        </span>
                      </div>
                      <span class="font-mono tabular-nums text-[11px] text-slate-400 shrink-0">
                        {{ formatTime(ev.created_at) }}
                      </span>
                    </div>

                    <div
                      v-if="getNoteTitle(ev)"
                      class="text-[12.5px] font-semibold text-slate-900 dark:text-slate-100"
                    >
                      {{ getNoteTitle(ev) }}
                    </div>

                    <div class="text-[12.5px] text-slate-700 dark:text-slate-200 leading-relaxed whitespace-pre-wrap break-words">
                      {{ getNoteFullContent(ev) }}
                    </div>

                    <div
                      v-if="
                        Number(ev.detail?.extracted_iocs_added || 0) > 0 ||
                        getNoteSourceRef(ev) ||
                        getVerdictCandidate(ev)
                      "
                      class="pt-2 border-t border-slate-100 dark:border-[#242a38] flex flex-wrap items-center justify-between gap-2 text-[11.5px]"
                    >
                      <div class="flex flex-wrap items-center gap-3">
                        <span
                          v-if="Number(ev.detail?.extracted_iocs_added || 0) > 0"
                          class="text-emerald-600 dark:text-emerald-400 font-medium"
                        >
                          自动提取 {{ ev.detail.extracted_iocs_added }} 项 IOC
                        </span>
                        <button
                          v-if="getNoteSourceRef(ev)"
                          type="button"
                          class="inline-flex items-center gap-1 text-[#1476ff] hover:underline"
                          @click="openNoteSource(getNoteSourceRef(ev)!)"
                        >
                          <span>{{ getNoteSourceRef(ev)!.label }}</span>
                          <ExternalLink class="w-3 h-3" />
                        </button>
                      </div>

                      <button
                        v-if="getVerdictCandidate(ev)"
                        type="button"
                        :disabled="adoptingNoteId === ev.id"
                        class="h-6 px-2.5 rounded border border-[#1476ff]/40 text-[#1476ff] dark:text-[#6ea8ff] hover:bg-blue-50 dark:hover:bg-blue-950/40 text-[11px] font-medium inline-flex items-center gap-1 disabled:opacity-50"
                        @click="adoptNoteVerdict(ev)"
                      >
                        <Loader2 v-if="adoptingNoteId === ev.id" class="w-3 h-3 animate-spin" />
                        <Sparkles v-else class="w-3 h-3" />
                        <span>采纳为最新研判结论</span>
                      </button>
                    </div>
                  </article>
                </div>
              </div>

              <!-- SUB-TAB: Audit Timeline -->
              <div v-else-if="detailSubTab === 'timeline'" class="px-5 py-4 space-y-3.5">
                <!-- Timeline Filter Bar -->
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="inline-flex items-center rounded-md bg-slate-100 dark:bg-[#111318] p-0.5 border border-slate-200/80 dark:border-[#2a2f3c] text-[11.5px]">
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        timelineFilter === 'all'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="timelineFilter = 'all'"
                    >
                      全部 ({{ detail.timeline.length }})
                    </button>
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        timelineFilter === 'comment'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="timelineFilter = 'comment'"
                    >
                      跟进与人工
                    </button>
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        timelineFilter === 'automation'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="timelineFilter = 'automation'"
                    >
                      智能体与剧本
                    </button>
                    <button
                      type="button"
                      :class="[
                        'px-2.5 py-1 rounded transition-colors',
                        timelineFilter === 'governance'
                          ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium'
                          : 'text-slate-500 dark:text-slate-400',
                      ]"
                      @click="timelineFilter = 'governance'"
                    >
                      状态与审批
                    </button>
                  </div>
                  <button
                    type="button"
                    class="text-[11.5px] text-[#1476ff] hover:underline"
                    @click="focusFollowupComposer('manual_note')"
                  >
                    + 添加跟进说明
                  </button>
                </div>

                <div v-if="filteredTimeline.length === 0" class="py-6 text-center text-[12px] text-slate-400">
                  当前分类下暂无时间线记录。
                </div>

                <div v-else class="divide-y divide-slate-100 dark:divide-[#232836]">
                  <div
                    v-for="ev in filteredTimeline"
                    :key="ev.id"
                    class="py-2.5 flex items-start justify-between gap-4 text-[12px]"
                  >
                    <div class="flex items-start gap-3 min-w-0">
                      <span class="font-mono tabular-nums text-[11px] text-slate-400 shrink-0 w-7">
                        #{{ ev.seq }}
                      </span>
                      <div class="space-y-0.5 min-w-0">
                        <div class="text-slate-800 dark:text-slate-100 break-words leading-relaxed">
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

              <!-- SUB-TAB: Links -->
              <div v-else class="divide-y divide-slate-100 dark:divide-[#232836]">
                <div v-if="detail.links.length === 0" class="py-8 text-center text-[12px] text-slate-400">
                  暂无关联对象，可使用上方工具栏发起对话、AI 研判、Swarm 会诊、SOAR 剧本或知识库归档。
                </div>
                <button
                  v-for="lk in detail.links"
                  :key="lk.id"
                  type="button"
                  class="w-full px-5 py-3 text-left hover:bg-slate-50 dark:hover:bg-[#1e2330] flex items-center justify-between gap-3 transition-colors"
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
            </section>
          </div>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.drawer-fade-enter-active,
.drawer-fade-leave-active {
  transition: opacity 180ms cubic-bezier(0.16, 1, 0.3, 1);
}
.drawer-fade-enter-active aside,
.drawer-fade-leave-active aside {
  transition: transform 200ms cubic-bezier(0.16, 1, 0.3, 1);
}
.drawer-fade-enter-from,
.drawer-fade-leave-to {
  opacity: 0;
}
.drawer-fade-enter-from aside,
.drawer-fade-leave-to aside {
  transform: translateX(100%);
}
</style>
