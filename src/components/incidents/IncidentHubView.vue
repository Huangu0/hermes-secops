<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  AlertTriangle,
  ArrowUpRight,
  BarChart3,
  MessageSquare,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  Trash2,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  AlertItem,
  AlertSummaryStats,
  AutomationRuleItem,
  IncidentDetailPayload,
  IncidentItem,
  IncidentMetricsPayload,
  IncidentSummaryStats,
  LookupTableItem,
  PendingIncidentLaunch,
  PlaybookItem,
} from '../../types';
import IncidentDetailDrawer, {
  type ActiveExecutionTracker,
} from './IncidentDetailDrawer.vue';
import AlertDetailDrawer from './AlertDetailDrawer.vue';
import IncidentModals from './IncidentModals.vue';
import {
  ALERT_STATUS_LABEL,
  CATEGORY_LABEL,
  LOOKUP_KEY_TYPE_LABEL,
  RULE_ACTION_LABEL,
  RULE_EVENT_LABEL,
  RULE_OP_LABEL,
  SEVERITY_LABEL,
  SEVERITY_WEIGHT,
  STATUS_LABEL,
  VERDICT_LABEL,
  formatOpenDuration,
  formatRelativeTime,
  severityTextClass,
  statusTextClass,
  verdictTextClass,
} from './incidentHelpers';

type CasePreset = 'open_all' | 'pending_approval' | 'critical_high' | 'all';
type CaseSortKey = 'updated_desc' | 'priority_desc' | 'alerts_desc';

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
const activeTab = ref<'cases' | 'alerts' | 'automation' | 'metrics'>('cases');
const loadingIncidents = ref(false);
const loadingDetail = ref(false);
const loadingAlerts = ref(false);
const loadingAutomation = ref(false);
const loadingMetrics = ref(false);
const actionBusy = ref<string | null>(null);

// ---- Data stores ----
const incidents = ref<IncidentItem[]>([]);
const incidentSummary = ref<IncidentSummaryStats>({
  total_open: 0,
  critical_high: 0,
  pending_approvals: 0,
  new_alerts: 0,
});

const alerts = ref<AlertItem[]>([]);
const alertSummary = ref<AlertSummaryStats>({
  total: 0,
  new: 0,
  acknowledged: 0,
  promoted: 0,
  suppressed: 0,
});

const playbooks = ref<PlaybookItem[]>([]);
const lookupTables = ref<LookupTableItem[]>([]);
const automationRules = ref<AutomationRuleItem[]>([]);
const incidentMetrics = ref<IncidentMetricsPayload | null>(null);

// ---- Incident Drawer State (default closed — list first) ----
const incidentDrawerOpen = ref(false);
const selectedIncidentId = ref('');
const detail = ref<IncidentDetailPayload | null>(null);
const activeExecution = ref<ActiveExecutionTracker | null>(null);

// ---- Alert Drawer State ----
const alertDrawerOpen = ref(false);
const selectedAlertId = ref('');

// ---- Filters & Sorting ----
const casePreset = ref<CasePreset>('open_all');
const incFilterStatus = ref('');
const incFilterSeverity = ref('');
const incSearch = ref('');
const incSort = ref<CaseSortKey>('updated_desc');

const alertFilterStatus = ref('');
const alertFilterSeverity = ref('');
const alertFilterSource = ref('');
const alertSearch = ref('');

// ---- Modals State ----
const showCreateIncidentModal = ref(false);
const createIncidentPrefill = ref<{ title?: string; summary?: string } | null>(null);
const showCreateAlertModal = ref(false);
const mergeAlertTargets = ref<AlertItem[]>([]);
const showPlaybookModal = ref(false);
const playbookBatchIocs = ref(false);
const playbookSelectedIocs = ref<string[]>([]);
const showLookupModal = ref(false);
const editingLookupTable = ref<LookupTableItem | null>(null);
const showRuleModal = ref(false);
const editingRule = ref<AutomationRuleItem | null>(null);
const testingRule = ref<AutomationRuleItem | null>(null);

// ---- P1: Batch Selection State ----
const selectedIncidentIds = ref<string[]>([]);
const selectedAlertIds = ref<string[]>([]);
const batchBusy = ref(false);

const anyModalOpen = computed(
  () =>
    showCreateIncidentModal.value ||
    showCreateAlertModal.value ||
    mergeAlertTargets.value.length > 0 ||
    showPlaybookModal.value ||
    showLookupModal.value ||
    showRuleModal.value ||
    Boolean(testingRule.value)
);

// ---- Derived Lists ----
const openIncidentsForMerge = computed(() =>
  incidents.value.filter((i) => !['closed', 'false_positive'].includes(i.status))
);

const displayedIncidents = computed(() => {
  let list = [...incidents.value];

  if (casePreset.value === 'open_all') {
    list = list.filter((i) => !['closed', 'false_positive'].includes(i.status));
  } else if (casePreset.value === 'pending_approval') {
    list = list.filter((i) => (i.pending_approval_count || 0) > 0);
  } else if (casePreset.value === 'critical_high') {
    list = list.filter(
      (i) =>
        ['critical', 'high'].includes(i.severity) &&
        !['closed', 'false_positive'].includes(i.status)
    );
  }

  if (incFilterStatus.value) {
    list = list.filter((i) => i.status === incFilterStatus.value);
  }
  if (incFilterSeverity.value) {
    list = list.filter((i) => i.severity === incFilterSeverity.value);
  }

  const q = incSearch.value.trim().toLowerCase();
  if (q) {
    list = list.filter(
      (i) =>
        i.id.toLowerCase().includes(q) ||
        i.title.toLowerCase().includes(q) ||
        i.summary.toLowerCase().includes(q) ||
        i.affected_assets.some((a) => a.toLowerCase().includes(q)) ||
        i.mitre_techniques.some((m) => m.toLowerCase().includes(q))
    );
  }

  list.sort((a, b) => {
    if (incSort.value === 'priority_desc') {
      const diff = (SEVERITY_WEIGHT[b.severity] || 0) - (SEVERITY_WEIGHT[a.severity] || 0);
      if (diff !== 0) return diff;
    } else if (incSort.value === 'alerts_desc') {
      const diff = (b.alert_count || 0) - (a.alert_count || 0);
      if (diff !== 0) return diff;
    }
    return (b.updated_at || '').localeCompare(a.updated_at || '');
  });

  return list;
});

const hasCustomCaseFilter = computed(
  () =>
    casePreset.value !== 'open_all' ||
    Boolean(incFilterStatus.value) ||
    Boolean(incFilterSeverity.value) ||
    Boolean(incSearch.value.trim()) ||
    incSort.value !== 'updated_desc'
);

const displayedAlerts = computed(() => {
  let list = [...alerts.value];
  const q = alertSearch.value.trim().toLowerCase();
  if (q) {
    list = list.filter(
      (a) =>
        a.id.toLowerCase().includes(q) ||
        a.title.toLowerCase().includes(q) ||
        a.rule_id.toLowerCase().includes(q) ||
        a.asset.toLowerCase().includes(q) ||
        a.src_ip.toLowerCase().includes(q) ||
        a.dst_ip.toLowerCase().includes(q)
    );
  }
  return list;
});

const selectedIncidentIndex = computed(() =>
  displayedIncidents.value.findIndex((i) => i.id === selectedIncidentId.value)
);

const selectedAlert = computed(
  () => alerts.value.find((a) => a.id === selectedAlertId.value) || null
);

const selectedAlertIndex = computed(() =>
  displayedAlerts.value.findIndex((a) => a.id === selectedAlertId.value)
);

const allDisplayedIncidentsSelected = computed(
  () =>
    displayedIncidents.value.length > 0 &&
    displayedIncidents.value.every((i) => selectedIncidentIds.value.includes(i.id))
);

const eligibleDisplayedAlerts = computed(() =>
  displayedAlerts.value.filter((a) => !a.incident_id)
);

const allEligibleAlertsSelected = computed(
  () =>
    eligibleDisplayedAlerts.value.length > 0 &&
    eligibleDisplayedAlerts.value.every((a) => selectedAlertIds.value.includes(a.id))
);

function toggleIncidentSelection(incId: string) {
  if (selectedIncidentIds.value.includes(incId)) {
    selectedIncidentIds.value = selectedIncidentIds.value.filter((id) => id !== incId);
  } else {
    selectedIncidentIds.value = [...selectedIncidentIds.value, incId];
  }
}

function toggleSelectAllIncidents() {
  if (allDisplayedIncidentsSelected.value) {
    const displayedSet = new Set(displayedIncidents.value.map((i) => i.id));
    selectedIncidentIds.value = selectedIncidentIds.value.filter((id) => !displayedSet.has(id));
  } else {
    selectedIncidentIds.value = Array.from(
      new Set([...selectedIncidentIds.value, ...displayedIncidents.value.map((i) => i.id)])
    );
  }
}

function toggleAlertSelection(alertId: string) {
  if (selectedAlertIds.value.includes(alertId)) {
    selectedAlertIds.value = selectedAlertIds.value.filter((id) => id !== alertId);
  } else {
    selectedAlertIds.value = [...selectedAlertIds.value, alertId];
  }
}

function toggleSelectAllAlerts() {
  if (allEligibleAlertsSelected.value) {
    const eligibleSet = new Set(eligibleDisplayedAlerts.value.map((a) => a.id));
    selectedAlertIds.value = selectedAlertIds.value.filter((id) => !eligibleSet.has(id));
  } else {
    selectedAlertIds.value = Array.from(
      new Set([...selectedAlertIds.value, ...eligibleDisplayedAlerts.value.map((a) => a.id)])
    );
  }
}

async function handleBatchIncidents(action: 'close' | 'false_positive' | 'reopen') {
  if (selectedIncidentIds.value.length === 0) return;
  batchBusy.value = true;
  try {
    const res = await platformApi.batchIncidents({
      incident_ids: selectedIncidentIds.value,
      action,
    });
    const labelMap: Record<string, string> = {
      close: '关闭',
      false_positive: '标记误报',
      reopen: '重新打开研判',
    };
    const skipNote = res.skipped.length > 0 ? `，跳过 ${res.skipped.length} 起（状态不允许或已一致）` : '';
    emit(
      'toast',
      `已批量${labelMap[action]} ${res.updated_count} 起事件${skipNote}`,
      res.updated_count > 0 ? 'success' : 'info'
    );
    selectedIncidentIds.value = [];
    await refreshAll();
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '批量处理事件失败', 'warn');
  } finally {
    batchBusy.value = false;
  }
}

async function handleBatchAlertsAction(action: 'suppress' | 'activate' | 'promote_new') {
  if (selectedAlertIds.value.length === 0) return;
  batchBusy.value = true;
  try {
    const res = await platformApi.batchAlerts({
      alert_ids: selectedAlertIds.value,
      action,
    });
    const skipNote = res.skipped.length > 0 ? `，跳过 ${res.skipped.length} 条` : '';
    if (action === 'promote_new' && res.incident) {
      emit(
        'toast',
        `已合并 ${res.updated_count} 条告警升级为新事件 ${res.incident.id}${skipNote}`,
        'success'
      );
      selectedAlertIds.value = [];
      alertDrawerOpen.value = false;
      activeTab.value = 'cases';
      await Promise.all([loadAlerts(), loadIncidents()]);
      await openIncidentDrawer(res.incident.id);
      return;
    }
    const labelMap: Record<string, string> = {
      suppress: '抑制',
      activate: '重新激活',
      promote_new: '升级',
    };
    emit(
      'toast',
      `已批量${labelMap[action]} ${res.updated_count} 条告警${skipNote}`,
      res.updated_count > 0 ? 'success' : 'info'
    );
    selectedAlertIds.value = [];
    await Promise.all([loadAlerts(), loadIncidents()]);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '批量分诊告警失败', 'warn');
  } finally {
    batchBusy.value = false;
  }
}

function openBatchMergeModal() {
  const targets = alerts.value.filter(
    (a) => selectedAlertIds.value.includes(a.id) && !a.incident_id
  );
  if (targets.length === 0) {
    emit('toast', '所选告警均已归属事件，无可归并项', 'info');
    return;
  }
  mergeAlertTargets.value = targets;
}

// ---- URL sync for Incident Drawer ----
function syncDrawerUrl(incidentId: string | null) {
  try {
    const url = new URL(window.location.href);
    if (incidentId) {
      url.searchParams.set('view', 'incidents');
      url.searchParams.set('incident_id', incidentId);
    } else {
      url.searchParams.delete('incident_id');
      if (url.searchParams.get('view') === 'incidents') {
        url.searchParams.delete('view');
      }
    }
    const next = `${url.pathname}${url.search}`;
    window.history.replaceState({}, '', next);
  } catch {
    // ignore history errors in sandboxed iframes
  }
}

// ---- Data loaders ----
async function loadIncidents() {
  loadingIncidents.value = true;
  try {
    const res = await platformApi.listIncidents({ limit: 100 });
    incidents.value = res.items;
    incidentSummary.value = res.summary;
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载安全事件失败', 'warn');
  } finally {
    loadingIncidents.value = false;
  }
}

async function fetchIncidentDetail(incidentId: string, silent = false) {
  if (!silent) loadingDetail.value = true;
  try {
    const res = await platformApi.getIncidentDetail(incidentId);
    detail.value = res;

    // Auto-detect completion of tracked AI/Swarm/Playbook execution during background polling
    if (silent && activeExecution.value && selectedIncidentId.value === incidentId) {
      const tracker = activeExecution.value;
      const newPendingCount = (res.approvals || []).filter((a) => a.status === 'pending').length;
      const verdictChanged = res.incident.verdict !== tracker.baselineVerdict;
      const approvalAppeared = newPendingCount > tracker.baselineApprovalCount;
      const timelineAdvanced = res.incident.last_timeline_seq > tracker.baselineTimelineSeq;

      if (verdictChanged || approvalAppeared) {
        activeExecution.value = null;
        emit(
          'toast',
          approvalAppeared
            ? '剧本已进入高危审批节点，请直接在抽屉顶部审批'
            : `研判结果已写回：${VERDICT_LABEL[res.incident.verdict] || res.incident.verdict}`,
          'success'
        );
        await loadIncidents();
      } else if (timelineAdvanced) {
        await loadIncidents();
      }
    }
  } catch (err) {
    if (!silent) {
      emit('toast', err instanceof Error ? err.message : '加载事件详情失败', 'warn');
    }
  } finally {
    if (!silent) loadingDetail.value = false;
  }
}

async function openIncidentDrawer(incidentId: string) {
  alertDrawerOpen.value = false;
  if (selectedIncidentId.value !== incidentId) {
    activeExecution.value = null;
    detail.value = null;
  }
  selectedIncidentId.value = incidentId;
  incidentDrawerOpen.value = true;
  syncDrawerUrl(incidentId);
  await fetchIncidentDetail(incidentId);
}

function closeIncidentDrawer() {
  incidentDrawerOpen.value = false;
  activeExecution.value = null;
  syncDrawerUrl(null);
}

function handleNavigateIncident(direction: 'prev' | 'next') {
  const idx = selectedIncidentIndex.value;
  if (idx < 0) return;
  const nextIdx = direction === 'prev' ? idx - 1 : idx + 1;
  const target = displayedIncidents.value[nextIdx];
  if (target) {
    openIncidentDrawer(target.id);
  }
}

async function loadAlerts() {
  loadingAlerts.value = true;
  try {
    const res = await platformApi.listAlerts({
      status: alertFilterStatus.value || undefined,
      severity: alertFilterSeverity.value || undefined,
      source: alertFilterSource.value || undefined,
      limit: 100,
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
  } catch {
    playbooks.value = [];
  }
}

async function loadAutomationData() {
  loadingAutomation.value = true;
  try {
    const [tblRes, ruleRes] = await Promise.all([
      platformApi.listLookupTables(),
      platformApi.listAutomationRules(),
    ]);
    lookupTables.value = tblRes.items;
    automationRules.value = ruleRes.items;
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载查找表与规则失败', 'warn');
  } finally {
    loadingAutomation.value = false;
  }
}

async function loadMetricsData() {
  loadingMetrics.value = true;
  try {
    incidentMetrics.value = await platformApi.getIncidentMetrics();
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载运营指标失败', 'warn');
  } finally {
    loadingMetrics.value = false;
  }
}

function openCreateLookupModal() {
  editingLookupTable.value = null;
  showLookupModal.value = true;
}

function openEditLookupModal(tbl: LookupTableItem) {
  editingLookupTable.value = tbl;
  showLookupModal.value = true;
}

async function handleDeleteLookupTable(tbl: LookupTableItem) {
  actionBusy.value = `del-tbl-${tbl.id}`;
  try {
    await platformApi.deleteLookupTable(tbl.id);
    emit('toast', `已删除查找表「${tbl.name}」`, 'info');
    await loadAutomationData();
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '删除查找表失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

function openCreateRuleModal() {
  editingRule.value = null;
  showRuleModal.value = true;
}

function openEditRuleModal(rule: AutomationRuleItem) {
  editingRule.value = rule;
  showRuleModal.value = true;
}

async function handleToggleRuleEnabled(rule: AutomationRuleItem) {
  actionBusy.value = `toggle-rule-${rule.id}`;
  try {
    await platformApi.patchAutomationRule(rule.id, { enabled: !rule.enabled });
    emit('toast', !rule.enabled ? `已启用规则「${rule.name}」` : `已停用规则「${rule.name}」`, 'info');
    await loadAutomationData();
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '切换规则状态失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleDeleteRule(rule: AutomationRuleItem) {
  actionBusy.value = `del-rule-${rule.id}`;
  try {
    await platformApi.deleteAutomationRule(rule.id);
    emit('toast', `已删除自动化规则「${rule.name}」`, 'info');
    await loadAutomationData();
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '删除自动化规则失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function refreshAll() {
  const jobs: Promise<unknown>[] = [loadIncidents(), loadAlerts()];
  if (activeTab.value === 'automation') jobs.push(loadAutomationData());
  if (activeTab.value === 'metrics') jobs.push(loadMetricsData());
  if (incidentDrawerOpen.value && selectedIncidentId.value) {
    jobs.push(fetchIncidentDetail(selectedIncidentId.value));
  }
  await Promise.all(jobs);
}

async function handleDrawerMutated(incidentId: string) {
  await Promise.all([loadIncidents(), fetchIncidentDetail(incidentId), loadAlerts()]);
}

// ---- Interactive KPI & Preset Click Handlers ----
function selectKpi(kpi: 'open' | 'critical_high' | 'pending_approval' | 'new_alerts') {
  if (kpi === 'new_alerts') {
    activeTab.value = 'alerts';
    alertFilterStatus.value = 'new';
    alertFilterSeverity.value = '';
    alertFilterSource.value = '';
    return;
  }
  activeTab.value = 'cases';
  incFilterStatus.value = '';
  incFilterSeverity.value = '';
  if (kpi === 'open') casePreset.value = 'open_all';
  else if (kpi === 'critical_high') casePreset.value = 'critical_high';
  else if (kpi === 'pending_approval') casePreset.value = 'pending_approval';
}

function setCasePreset(preset: CasePreset) {
  casePreset.value = preset;
  if (preset !== 'all') {
    incFilterStatus.value = '';
  }
}

function resetCaseFilters() {
  casePreset.value = 'open_all';
  incFilterStatus.value = '';
  incFilterSeverity.value = '';
  incSearch.value = '';
  incSort.value = 'updated_desc';
}

// ---- Alert Drawer & Row Actions ----
function openAlertDrawer(alert: AlertItem) {
  incidentDrawerOpen.value = false;
  selectedAlertId.value = alert.id;
  alertDrawerOpen.value = true;
}

function handleNavigateAlert(direction: 'prev' | 'next') {
  const idx = selectedAlertIndex.value;
  if (idx < 0) return;
  const nextIdx = direction === 'prev' ? idx - 1 : idx + 1;
  const target = displayedAlerts.value[nextIdx];
  if (target) {
    selectedAlertId.value = target.id;
  }
}

async function handlePromoteAlertNew(alert: AlertItem) {
  actionBusy.value = `promote-${alert.id}`;
  try {
    const res = await platformApi.promoteAlert(alert.id, {});
    emit('toast', `告警已升级为安全事件 ${res.incident.id}`, 'success');
    alertDrawerOpen.value = false;
    activeTab.value = 'cases';
    await Promise.all([loadAlerts(), loadIncidents()]);
    await openIncidentDrawer(res.incident.id);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '升级事件失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function handleToggleSuppressAlert(alert: AlertItem) {
  const nextStatus = alert.status === 'suppressed' ? 'new' : 'suppressed';
  actionBusy.value = `suppress-${alert.id}`;
  try {
    await platformApi.patchAlert(alert.id, { status: nextStatus });
    emit('toast', nextStatus === 'suppressed' ? '告警已标记抑制' : '告警已重新激活', 'info');
    await Promise.all([loadAlerts(), loadIncidents()]);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '更新告警状态失败', 'warn');
  } finally {
    actionBusy.value = null;
  }
}

async function jumpToIncident(incidentId: string) {
  alertDrawerOpen.value = false;
  activeTab.value = 'cases';
  if (!incidents.value.some((i) => i.id === incidentId)) {
    await loadIncidents();
  }
  const target = incidents.value.find((i) => i.id === incidentId);
  if (target && ['closed', 'false_positive'].includes(target.status)) {
    casePreset.value = 'all';
  }
  await openIncidentDrawer(incidentId);
}

// ---- Modal Callbacks ----
async function handleIncidentCreated(incidentId: string) {
  activeTab.value = 'cases';
  await loadIncidents();
  await openIncidentDrawer(incidentId);
}

async function handleAlertCreated(payload: { incidentId?: string }) {
  await Promise.all([loadAlerts(), loadIncidents()]);
  if (payload.incidentId) {
    activeTab.value = 'cases';
    await openIncidentDrawer(payload.incidentId);
  }
}

async function handleAlertMerged(incidentId: string) {
  alertDrawerOpen.value = false;
  selectedAlertIds.value = [];
  activeTab.value = 'cases';
  await Promise.all([loadAlerts(), loadIncidents()]);
  await openIncidentDrawer(incidentId);
}

function handleOpenPlaybookModal(payload: { batchIocs: boolean; selectedIocs: string[] }) {
  playbookBatchIocs.value = payload.batchIocs;
  playbookSelectedIocs.value = payload.selectedIocs;
  showPlaybookModal.value = true;
}

async function handlePlaybookStarted(payload: {
  incidentId: string;
  runId: string;
  playbookName: string;
}) {
  const inc = detail.value?.incident;
  const curPending = (detail.value?.approvals || []).filter((a) => a.status === 'pending').length;
  activeExecution.value = {
    kind: 'playbook',
    targetId: payload.runId,
    label: `SOAR 剧本 · ${payload.playbookName}`,
    startedAt: Date.now(),
    baselineVerdict: inc?.verdict || 'pending',
    baselineApprovalCount: curPending,
    baselineTimelineSeq: inc?.last_timeline_seq || 0,
  };
  await handleDrawerMutated(payload.incidentId);
}

// ---- Watchers & Lifecycle ----
watch(
  () => props.pendingLaunch,
  async (launch) => {
    if (!launch) return;
    if (launch.action === 'open' && launch.incidentId) {
      await jumpToIncident(launch.incidentId);
    } else if (launch.action === 'create') {
      createIncidentPrefill.value = {
        title: launch.title,
        summary: launch.summary,
      };
      showCreateIncidentModal.value = true;
    }
    emit('consumed-launch');
  },
  { immediate: true }
);

watch([alertFilterStatus, alertFilterSeverity, alertFilterSource], () => {
  loadAlerts();
});

watch(incFilterStatus, (val) => {
  if (val && ['closed', 'false_positive'].includes(val) && casePreset.value === 'open_all') {
    casePreset.value = 'all';
  }
});

watch(activeTab, (tab) => {
  if (tab === 'automation' && lookupTables.value.length === 0 && automationRules.value.length === 0) {
    loadAutomationData();
  } else if (tab === 'metrics') {
    loadMetricsData();
  }
});

onMounted(async () => {
  await Promise.all([loadIncidents(), loadAlerts(), loadPlaybooks(), loadAutomationData()]);
  if (props.pendingLaunch?.action === 'open' && props.pendingLaunch.incidentId) {
    await jumpToIncident(props.pendingLaunch.incidentId);
  }
});

onBeforeUnmount(() => {
  syncDrawerUrl(null);
});
</script>

<template>
  <div class="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden bg-[#f5f7fb] dark:bg-[#111318]">
    <!-- Top Workspace Header + Interactive 4-KPI Strip -->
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

          <!-- Segmented Primary View Tabs -->
          <div
            class="inline-flex items-center rounded-md bg-slate-100 dark:bg-[#111318] p-0.5 border border-slate-200/80 dark:border-[#2a2f3c]"
          >
            <button
              type="button"
              :class="[
                'px-3 py-1 rounded text-[12px] font-medium transition-colors inline-flex items-center gap-1.5 whitespace-nowrap',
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
                'px-3 py-1 rounded text-[12px] font-medium transition-colors inline-flex items-center gap-1.5 whitespace-nowrap',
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
            <button
              type="button"
              :class="[
                'px-3 py-1 rounded text-[12px] font-medium transition-colors inline-flex items-center gap-1.5 whitespace-nowrap',
                activeTab === 'automation'
                  ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
              ]"
              @click="activeTab = 'automation'"
            >
              <SlidersHorizontal class="w-3.5 h-3.5" />
              <span>查找表与规则</span>
              <span class="font-mono text-[11px] tabular-nums text-slate-400">
                {{ automationRules.length }}
              </span>
            </button>
            <button
              type="button"
              :class="[
                'px-3 py-1 rounded text-[12px] font-medium transition-colors inline-flex items-center gap-1.5 whitespace-nowrap',
                activeTab === 'metrics'
                  ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
              ]"
              @click="activeTab = 'metrics'"
            >
              <BarChart3 class="w-3.5 h-3.5" />
              <span>运营指标</span>
            </button>
          </div>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <button
            type="button"
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1.5 whitespace-nowrap"
            @click="refreshAll"
          >
            <RefreshCw
              :class="[
                'w-3.5 h-3.5',
                loadingIncidents || loadingAlerts || loadingAutomation || loadingMetrics ? 'animate-spin' : '',
              ]"
            />
            <span>刷新</span>
          </button>
          <button
            v-if="activeTab === 'cases'"
            type="button"
            class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
            @click="
              createIncidentPrefill = null;
              showCreateIncidentModal = true;
            "
          >
            <Plus class="w-3.5 h-3.5" />
            <span>新建事件</span>
          </button>
          <button
            v-else-if="activeTab === 'alerts'"
            type="button"
            class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
            @click="showCreateAlertModal = true"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>模拟告警接入</span>
          </button>
          <template v-else-if="activeTab === 'automation'">
            <button
              type="button"
              class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1.5 whitespace-nowrap"
              @click="openCreateLookupModal"
            >
              <Plus class="w-3.5 h-3.5" />
              <span>新建查找表</span>
            </button>
            <button
              type="button"
              class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
              @click="openCreateRuleModal"
            >
              <Plus class="w-3.5 h-3.5" />
              <span>新建自动化规则</span>
            </button>
          </template>
        </div>
      </div>

      <!-- Interactive 4-KPI Strip (All 4 cells filter directly) -->
      <div class="grid grid-cols-2 sm:grid-cols-4 divide-x divide-slate-200 dark:divide-[#2a2f3c]">
        <button
          type="button"
          :class="[
            'px-5 py-2.5 flex items-baseline justify-between gap-2 text-left transition-colors border-b-2',
            activeTab === 'cases' && casePreset === 'open_all' && !incFilterStatus && !incFilterSeverity
              ? 'border-[#1476ff] bg-[#1476ff]/4 dark:bg-[#3b8bff]/8'
              : 'border-transparent hover:bg-slate-50 dark:hover:bg-[#1e2330]',
          ]"
          @click="selectKpi('open')"
        >
          <span class="text-[12px] text-slate-500 dark:text-slate-400 whitespace-nowrap">未闭环事件</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">
            {{ incidentSummary.total_open }}
          </span>
        </button>

        <button
          type="button"
          :class="[
            'px-5 py-2.5 flex items-baseline justify-between gap-2 text-left transition-colors border-b-2',
            activeTab === 'cases' && casePreset === 'critical_high'
              ? 'border-rose-500 bg-rose-50/50 dark:bg-rose-950/20'
              : 'border-transparent hover:bg-slate-50 dark:hover:bg-[#1e2330]',
          ]"
          @click="selectKpi('critical_high')"
        >
          <span class="text-[12px] text-slate-500 dark:text-slate-400 whitespace-nowrap">严重 / 高危</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-rose-600 dark:text-rose-400">
            {{ incidentSummary.critical_high }}
          </span>
        </button>

        <button
          type="button"
          :class="[
            'px-5 py-2.5 flex items-baseline justify-between gap-2 text-left transition-colors border-b-2',
            activeTab === 'cases' && casePreset === 'pending_approval'
              ? 'border-amber-500 bg-amber-50/60 dark:bg-amber-950/20'
              : 'border-transparent hover:bg-slate-50 dark:hover:bg-[#1e2330]',
          ]"
          @click="selectKpi('pending_approval')"
        >
          <span class="text-[12px] text-slate-500 dark:text-slate-400 whitespace-nowrap">待审批处置</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-amber-600 dark:text-amber-400">
            {{ incidentSummary.pending_approvals }}
          </span>
        </button>

        <button
          type="button"
          :class="[
            'px-5 py-2.5 flex items-baseline justify-between gap-2 text-left transition-colors border-b-2',
            activeTab === 'alerts' && alertFilterStatus === 'new'
              ? 'border-[#1476ff] bg-[#1476ff]/4 dark:bg-[#3b8bff]/8'
              : 'border-transparent hover:bg-slate-50 dark:hover:bg-[#1e2330]',
          ]"
          @click="selectKpi('new_alerts')"
        >
          <span class="text-[12px] text-slate-500 dark:text-slate-400 whitespace-nowrap">待分诊新告警</span>
          <span class="text-[18px] font-semibold font-mono tabular-nums text-[#1476ff] dark:text-[#6ea8ff]">
            {{ incidentSummary.new_alerts }}
          </span>
        </button>
      </div>
    </div>

    <!-- ==================== TAB 1: INCIDENTS FULL-WIDTH LIST ==================== -->
    <div v-if="activeTab === 'cases'" class="flex-1 flex flex-col min-h-0 overflow-hidden p-5 gap-3.5">
      <!-- Filter & Quick Presets Toolbar -->
      <div
        class="shrink-0 bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg px-4 py-2.5 flex flex-wrap items-center justify-between gap-2.5"
      >
        <!-- Quick View Presets -->
        <div
          class="inline-flex items-center rounded-md bg-slate-100 dark:bg-[#111318] p-0.5 border border-slate-200/80 dark:border-[#2a2f3c] text-[12px]"
        >
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
              casePreset === 'open_all'
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="setCasePreset('open_all')"
          >
            全部未闭环
          </button>
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap inline-flex items-center gap-1',
              casePreset === 'pending_approval'
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="setCasePreset('pending_approval')"
          >
            <span>待审批</span>
            <span
              v-if="incidentSummary.pending_approvals > 0"
              class="font-mono text-[11px] tabular-nums text-amber-600 dark:text-amber-400"
            >
              {{ incidentSummary.pending_approvals }}
            </span>
          </button>
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
              casePreset === 'critical_high'
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="setCasePreset('critical_high')"
          >
            严重 / 高危
          </button>
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
              casePreset === 'all'
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="setCasePreset('all')"
          >
            全部事件
          </button>
        </div>

        <!-- Search + Dropdowns + Sort -->
        <div class="flex flex-wrap items-center gap-2 flex-1 justify-end min-w-[280px]">
          <div class="relative flex-1 min-w-[200px] max-w-[320px]">
            <Search class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              v-model="incSearch"
              type="text"
              placeholder="检索事件 ID、标题、资产、ATT&CK..."
              class="w-full h-8 pl-8 pr-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
            />
          </div>

          <select
            v-model="incFilterStatus"
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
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
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
          >
            <option value="">全部级别</option>
            <option value="critical">严重 (P0)</option>
            <option value="high">高危 (P1)</option>
            <option value="medium">中危 (P2)</option>
            <option value="low">低危 (P3)</option>
          </select>

          <select
            v-model="incSort"
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px]"
          >
            <option value="updated_desc">按最近更新</option>
            <option value="priority_desc">按优先级最高</option>
            <option value="alerts_desc">按告警数最多</option>
          </select>

          <button
            v-if="hasCustomCaseFilter"
            type="button"
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-500 inline-flex items-center gap-1 whitespace-nowrap"
            title="重置为默认视图"
            @click="resetCaseFilters"
          >
            <RotateCcw class="w-3.5 h-3.5" />
            <span>重置</span>
          </button>
        </div>
      </div>

      <!-- P1: Contextual Batch Action Bar for Incidents -->
      <div
        v-if="selectedIncidentIds.length > 0"
        class="shrink-0 px-4 py-2 rounded-lg bg-[#1476ff]/8 dark:bg-[#3b8bff]/14 border border-[#1476ff]/25 dark:border-[#3b8bff]/35 flex flex-wrap items-center justify-between gap-2 text-[12px]"
      >
        <div class="flex items-center gap-2 text-slate-800 dark:text-slate-100 font-medium">
          <span>已选择</span>
          <span class="font-mono tabular-nums text-[#1476ff] dark:text-[#6ea8ff]">
            {{ selectedIncidentIds.length }}
          </span>
          <span>起安全事件</span>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            :disabled="batchBusy"
            class="h-7 px-2.5 rounded-md bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-700 dark:text-slate-200 font-medium whitespace-nowrap disabled:opacity-50"
            @click="handleBatchIncidents('close')"
          >
            批量关闭
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            class="h-7 px-2.5 rounded-md bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-700 dark:text-slate-200 whitespace-nowrap disabled:opacity-50"
            @click="handleBatchIncidents('false_positive')"
          >
            批量标记误报
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            class="h-7 px-2.5 rounded-md bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-700 dark:text-slate-200 whitespace-nowrap disabled:opacity-50"
            @click="handleBatchIncidents('reopen')"
          >
            批量重新研判
          </button>
          <button
            type="button"
            class="h-7 px-2 text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200 whitespace-nowrap"
            @click="selectedIncidentIds = []"
          >
            取消选择
          </button>
        </div>
      </div>

      <!-- Full-Width High-Density Incident Table -->
      <div
        class="flex-1 min-h-0 overflow-auto bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg"
      >
        <!-- Skeleton Loading State -->
        <div v-if="loadingIncidents && incidents.length === 0" class="divide-y divide-slate-100 dark:divide-[#232836]">
          <div v-for="n in 5" :key="n" class="px-5 py-4 flex items-center gap-4">
            <div class="h-4 w-14 rounded bg-slate-100 dark:bg-[#232836]" />
            <div class="flex-1 space-y-2">
              <div class="h-4 w-2/5 rounded bg-slate-100 dark:bg-[#232836]" />
              <div class="h-3 w-1/4 rounded bg-slate-100 dark:bg-[#232836]" />
            </div>
            <div class="h-4 w-24 rounded bg-slate-100 dark:bg-[#232836]" />
            <div class="h-4 w-24 rounded bg-slate-100 dark:bg-[#232836]" />
          </div>
        </div>

        <!-- Empty State -->
        <div
          v-else-if="displayedIncidents.length === 0"
          class="py-16 px-6 flex flex-col items-center justify-center text-center gap-3"
        >
          <ShieldAlert class="w-8 h-8 text-slate-300 dark:text-slate-600" />
          <div class="space-y-1">
            <p class="text-[13.5px] font-medium text-slate-700 dark:text-slate-200">
              当前视图下暂无匹配的安全事件
            </p>
            <p class="text-[12px] text-slate-400">
              可切换查看「全部事件」、重置筛选条件，或点击右上角手动新建安全事件。
            </p>
          </div>
          <div class="flex items-center gap-2 pt-1">
            <button
              v-if="hasCustomCaseFilter"
              type="button"
              class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-[#222733]"
              @click="resetCaseFilters"
            >
              重置筛选
            </button>
            <button
              type="button"
              class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium"
              @click="
                createIncidentPrefill = null;
                showCreateIncidentModal = true;
              "
            >
              新建安全事件
            </button>
          </div>
        </div>

        <table v-else class="w-full text-left border-collapse text-[12px]">
          <thead
            class="sticky top-0 z-10 bg-slate-50 dark:bg-[#14171f] border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-500"
          >
            <tr>
              <th class="py-2.5 pl-4 pr-2 w-9">
                <input
                  type="checkbox"
                  :checked="allDisplayedIncidentsSelected"
                  class="rounded border-slate-300"
                  title="全选当前视图事件"
                  @change="toggleSelectAllIncidents"
                />
              </th>
              <th class="py-2.5 px-2 w-20">级别</th>
              <th class="py-2.5 px-3">事件标题 / 分类</th>
              <th class="py-2.5 px-3 w-28">处置状态</th>
              <th class="py-2.5 px-3 w-32">AI 定性</th>
              <th class="py-2.5 px-3 w-44">受影响资产</th>
              <th class="py-2.5 px-3 w-36">证据与审批</th>
              <th class="py-2.5 px-3 w-32 text-right">更新 / 持续</th>
              <th class="py-2.5 pl-3 pr-4 w-32 text-right">快捷操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
            <tr
              v-for="inc in displayedIncidents"
              :key="inc.id"
              :class="[
                'group cursor-pointer transition-colors',
                incidentDrawerOpen && selectedIncidentId === inc.id
                  ? 'bg-[#1476ff]/7 dark:bg-[#3b8bff]/12'
                  : 'hover:bg-slate-50/90 dark:hover:bg-[#1e2330]',
              ]"
              @click="openIncidentDrawer(inc.id)"
            >
              <!-- Batch Checkbox -->
              <td class="py-3 pl-4 pr-2 align-top" @click.stop>
                <input
                  type="checkbox"
                  :checked="selectedIncidentIds.includes(inc.id)"
                  class="rounded border-slate-300 mt-0.5"
                  @change="toggleIncidentSelection(inc.id)"
                />
              </td>

              <!-- Severity / Priority -->
              <td class="py-3 px-2 align-top whitespace-nowrap">
                <div :class="['text-[12.5px]', severityTextClass(inc.severity)]">
                  {{ SEVERITY_LABEL[inc.severity] || inc.severity }}
                </div>
                <div class="font-mono text-[11px] tabular-nums text-slate-400">
                  {{ inc.priority }}
                </div>
              </td>

              <!-- Title + Unboxed Metadata -->
              <td class="py-3 px-3 align-top max-w-[420px]">
                <div
                  class="text-[13px] font-medium text-slate-900 dark:text-slate-100 group-hover:text-[#1476ff] transition-colors line-clamp-1"
                >
                  {{ inc.title }}
                </div>
                <div class="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[11px] text-slate-400">
                  <span class="font-mono">{{ inc.id }}</span>
                  <span aria-hidden="true">·</span>
                  <span>{{ CATEGORY_LABEL[inc.category] || inc.category }}</span>
                  <template v-if="inc.mitre_techniques.length > 0">
                    <span aria-hidden="true">·</span>
                    <span class="font-mono">{{ inc.mitre_techniques.slice(0, 2).join(', ') }}</span>
                  </template>
                </div>
              </td>

              <!-- Lifecycle Status -->
              <td class="py-3 px-3 align-top whitespace-nowrap">
                <span :class="statusTextClass(inc.status)">
                  {{ STATUS_LABEL[inc.status] || inc.status }}
                </span>
              </td>

              <!-- Agent Verdict + Confidence -->
              <td class="py-3 px-3 align-top whitespace-nowrap">
                <div :class="verdictTextClass(inc.verdict)">
                  {{ VERDICT_LABEL[inc.verdict] || inc.verdict }}
                </div>
                <div
                  v-if="inc.verdict_confidence !== null && inc.verdict_confidence !== undefined"
                  class="font-mono tabular-nums text-[11px] text-slate-400"
                >
                  置信度 {{ Math.round(inc.verdict_confidence * 100) }}%
                </div>
              </td>

              <!-- Affected Assets -->
              <td class="py-3 px-3 align-top">
                <div
                  v-if="inc.affected_assets.length > 0"
                  class="font-mono text-[11.5px] text-slate-700 dark:text-slate-200 truncate max-w-[170px]"
                  :title="inc.affected_assets.join(', ')"
                >
                  {{ inc.affected_assets[0] }}
                </div>
                <div v-else class="text-slate-400">—</div>
                <div
                  v-if="inc.affected_assets.length > 1"
                  class="text-[11px] font-mono tabular-nums text-slate-400"
                >
                  +{{ inc.affected_assets.length - 1 }} 项资产
                </div>
              </td>

              <!-- Alerts / IOCs / Pending Approvals -->
              <td class="py-3 px-3 align-top whitespace-nowrap">
                <div class="font-mono tabular-nums text-[11.5px] text-slate-600 dark:text-slate-300">
                  {{ inc.alert_count }} 告警 · {{ inc.ioc_count }} IOC
                </div>
                <div
                  v-if="(inc.pending_approval_count || 0) > 0"
                  class="mt-0.5 text-[11px] text-amber-600 dark:text-amber-400 font-medium inline-flex items-center gap-1"
                >
                  <AlertTriangle class="w-3 h-3 shrink-0" />
                  <span>{{ inc.pending_approval_count }} 项待审批</span>
                </div>
              </td>

              <!-- Updated / Open Duration -->
              <td class="py-3 px-3 align-top text-right whitespace-nowrap">
                <div class="font-mono tabular-nums text-[11.5px] text-slate-700 dark:text-slate-200">
                  {{ formatRelativeTime(inc.updated_at) }}
                </div>
                <div class="font-mono tabular-nums text-[11px] text-slate-400">
                  持续 {{ formatOpenDuration(inc.created_at, inc.closed_at) }}
                </div>
              </td>

              <!-- Quick Row Actions -->
              <td class="py-3 pl-3 pr-4 align-top text-right whitespace-nowrap" @click.stop>
                <div class="inline-flex items-center gap-2">
                  <button
                    type="button"
                    class="text-[#1476ff] hover:underline font-medium inline-flex items-center gap-1"
                    title="带入事件上下文发起对话深挖"
                    @click="emit('start-incident-chat', inc.id)"
                  >
                    <MessageSquare class="w-3.5 h-3.5" />
                    <span>深挖</span>
                  </button>
                  <button
                    type="button"
                    class="text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100 inline-flex items-center gap-0.5"
                    @click="openIncidentDrawer(inc.id)"
                  >
                    <span>详情</span>
                    <ArrowUpRight class="w-3.5 h-3.5" />
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ==================== TAB 2: ALERTS QUEUE ==================== -->
    <div v-else-if="activeTab === 'alerts'" class="flex-1 flex flex-col min-h-0 overflow-hidden p-5 gap-3.5">
      <!-- Alert Filter Bar -->
      <div
        class="shrink-0 bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg px-4 py-2.5 flex flex-wrap items-center justify-between gap-2.5"
      >
        <!-- Quick Alert Status Presets -->
        <div
          class="inline-flex items-center rounded-md bg-slate-100 dark:bg-[#111318] p-0.5 border border-slate-200/80 dark:border-[#2a2f3c] text-[12px]"
        >
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
              alertFilterStatus === ''
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="alertFilterStatus = ''"
          >
            全部 ({{ alertSummary.total }})
          </button>
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
              alertFilterStatus === 'new'
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="alertFilterStatus = 'new'"
          >
            待分诊 ({{ alertSummary.new }})
          </button>
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
              alertFilterStatus === 'promoted'
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="alertFilterStatus = 'promoted'"
          >
            已升级 ({{ alertSummary.promoted }})
          </button>
          <button
            type="button"
            :class="[
              'px-2.5 py-1 rounded transition-colors whitespace-nowrap',
              alertFilterStatus === 'suppressed'
                ? 'bg-white dark:bg-[#232836] text-slate-900 dark:text-slate-100 font-medium shadow-xs'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="alertFilterStatus = 'suppressed'"
          >
            已抑制 ({{ alertSummary.suppressed }})
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-2 flex-1 justify-end min-w-[260px]">
          <div class="relative flex-1 min-w-[200px] max-w-[320px]">
            <Search class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              v-model="alertSearch"
              type="text"
              placeholder="检索告警标题、规则 ID、资产或 IP..."
              class="w-full h-8 pl-8 pr-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
            />
          </div>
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
        </div>
      </div>

      <!-- P1: Contextual Batch Action Bar for Alerts -->
      <div
        v-if="selectedAlertIds.length > 0"
        class="shrink-0 px-4 py-2 rounded-lg bg-[#1476ff]/8 dark:bg-[#3b8bff]/14 border border-[#1476ff]/25 dark:border-[#3b8bff]/35 flex flex-wrap items-center justify-between gap-2 text-[12px]"
      >
        <div class="flex items-center gap-2 text-slate-800 dark:text-slate-100 font-medium">
          <span>已选择</span>
          <span class="font-mono tabular-nums text-[#1476ff] dark:text-[#6ea8ff]">
            {{ selectedAlertIds.length }}
          </span>
          <span>条待分诊告警</span>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            :disabled="batchBusy"
            class="h-7 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white font-medium whitespace-nowrap disabled:opacity-50"
            @click="handleBatchAlertsAction('promote_new')"
          >
            合并升级为新事件
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            class="h-7 px-2.5 rounded-md bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-700 dark:text-slate-200 font-medium whitespace-nowrap disabled:opacity-50"
            @click="openBatchMergeModal"
          >
            批量归并至已有事件
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            class="h-7 px-2.5 rounded-md bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-700 dark:text-slate-200 whitespace-nowrap disabled:opacity-50"
            @click="handleBatchAlertsAction('suppress')"
          >
            批量抑制
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            class="h-7 px-2.5 rounded-md bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-700 dark:text-slate-200 whitespace-nowrap disabled:opacity-50"
            @click="handleBatchAlertsAction('activate')"
          >
            批量激活
          </button>
          <button
            type="button"
            class="h-7 px-2 text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200 whitespace-nowrap"
            @click="selectedAlertIds = []"
          >
            取消选择
          </button>
        </div>
      </div>

      <!-- High-Density Alerts Table (Click Row -> AlertDetailDrawer) -->
      <div
        class="flex-1 min-h-0 overflow-auto bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg"
      >
        <div v-if="loadingAlerts && alerts.length === 0" class="py-12 text-center text-[12.5px] text-slate-400">
          正在加载告警队列...
        </div>
        <div v-else-if="displayedAlerts.length === 0" class="py-12 text-center text-[12.5px] text-slate-400">
          暂无符合条件的告警记录
        </div>
        <table v-else class="w-full text-left border-collapse text-[12px]">
          <thead
            class="sticky top-0 z-10 bg-slate-50 dark:bg-[#14171f] border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-500"
          >
            <tr>
              <th class="py-2.5 pl-4 pr-2 w-9">
                <input
                  type="checkbox"
                  :checked="allEligibleAlertsSelected"
                  :disabled="eligibleDisplayedAlerts.length === 0"
                  class="rounded border-slate-300 disabled:opacity-40"
                  title="全选未升级告警"
                  @change="toggleSelectAllAlerts"
                />
              </th>
              <th class="py-2.5 px-2 w-16">级别</th>
              <th class="py-2.5 px-3">告警标题 / 规则（点击行查看详情与原始 JSON）</th>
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
              v-for="al in displayedAlerts"
              :key="al.id"
              :class="[
                'group cursor-pointer transition-colors',
                alertDrawerOpen && selectedAlertId === al.id
                  ? 'bg-[#1476ff]/7 dark:bg-[#3b8bff]/12'
                  : 'hover:bg-slate-50/90 dark:hover:bg-[#1e2330]',
              ]"
              @click="openAlertDrawer(al)"
            >
              <td class="py-3 pl-4 pr-2 align-top" @click.stop>
                <input
                  type="checkbox"
                  :disabled="Boolean(al.incident_id)"
                  :checked="selectedAlertIds.includes(al.id)"
                  class="rounded border-slate-300 mt-0.5 disabled:opacity-35"
                  :title="al.incident_id ? '已关联事件，无需批量分诊' : '勾选参与批量分诊'"
                  @change="toggleAlertSelection(al.id)"
                />
              </td>
              <td class="py-3 px-2 align-top whitespace-nowrap">
                <span :class="severityTextClass(al.severity)">
                  {{ SEVERITY_LABEL[al.severity] || al.severity }}
                </span>
              </td>
              <td class="py-3 px-3 align-top space-y-0.5">
                <div class="font-medium text-slate-900 dark:text-slate-100 group-hover:text-[#1476ff] transition-colors">
                  {{ al.title }}
                </div>
                <div class="text-[11px] font-mono text-slate-400">
                  {{ al.id }}
                  <span v-if="al.rule_id"> · {{ al.rule_id }}</span>
                  <span v-if="al.mitre_technique"> · {{ al.mitre_technique }}</span>
                </div>
              </td>
              <td class="py-3 px-3 align-top font-mono text-slate-600 dark:text-slate-300 uppercase">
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
              <td class="py-3 px-3 align-top text-[11.5px] whitespace-nowrap">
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
              <td class="py-3 px-4 align-top text-right whitespace-nowrap space-x-2.5" @click.stop>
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
                    @click="mergeAlertTargets = [al]"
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

    <!-- ==================== TAB 3: LOOKUP TABLES & AUTOMATION RULES ==================== -->
    <div
      v-else-if="activeTab === 'automation'"
      class="flex-1 min-h-0 overflow-auto p-5 space-y-5"
    >
      <!-- Section 1: Context Lookup Tables -->
      <section
        class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg overflow-hidden"
      >
        <div
          class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-2"
        >
          <div>
            <h2 class="text-[13.5px] font-semibold text-slate-900 dark:text-slate-100">
              上下文查找表 (Lookup Tables)
            </h2>
            <p class="text-[11.5px] text-slate-500 dark:text-slate-400">
              供自动化规则（in_lookup_table）与 IOC 威胁富化自动交叉比对，支持 IPv4 CIDR 网段与精确域名/资产匹配
            </p>
          </div>
          <button
            type="button"
            class="h-7 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1"
            @click="openCreateLookupModal"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>新增查找表</span>
          </button>
        </div>

        <div v-if="loadingAutomation && lookupTables.length === 0" class="py-10 text-center text-[12px] text-slate-400">
          正在加载查找表...
        </div>
        <div v-else-if="lookupTables.length === 0" class="py-10 text-center text-[12px] text-slate-400">
          暂无查找表，点击右上角创建。
        </div>
        <table v-else class="w-full text-left border-collapse text-[12px]">
          <thead class="bg-slate-50 dark:bg-[#14171f] border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-500">
            <tr>
              <th class="py-2.5 px-4">表名称 / 说明</th>
              <th class="py-2.5 px-3 w-24">键类型</th>
              <th class="py-2.5 px-3 w-20 text-right">条目数</th>
              <th class="py-2.5 px-3">指标示例预览</th>
              <th class="py-2.5 px-4 w-36 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
            <tr
              v-for="tbl in lookupTables"
              :key="tbl.id"
              class="hover:bg-slate-50/70 dark:hover:bg-[#1e2330]"
            >
              <td class="py-3 px-4 align-top space-y-0.5">
                <div class="font-medium text-slate-900 dark:text-slate-100">
                  {{ tbl.name }}
                </div>
                <div class="text-[11px] text-slate-400">
                  <span class="font-mono">{{ tbl.id }}</span>
                  <span v-if="tbl.description"> · {{ tbl.description }}</span>
                </div>
              </td>
              <td class="py-3 px-3 align-top text-slate-600 dark:text-slate-300 whitespace-nowrap">
                {{ LOOKUP_KEY_TYPE_LABEL[tbl.key_type] || tbl.key_type }}
              </td>
              <td class="py-3 px-3 align-top text-right font-mono tabular-nums text-slate-700 dark:text-slate-200">
                {{ tbl.entry_count }}
              </td>
              <td class="py-3 px-3 align-top font-mono text-[11.5px] text-slate-600 dark:text-slate-300">
                {{ tbl.entries.slice(0, 3).map((e) => e.value).join(' · ') || '—' }}
              </td>
              <td class="py-3 px-4 align-top text-right whitespace-nowrap space-x-2.5">
                <button
                  type="button"
                  class="text-[#1476ff] hover:underline"
                  @click="openEditLookupModal(tbl)"
                >
                  编辑
                </button>
                <button
                  v-if="!tbl.is_seed"
                  type="button"
                  :disabled="actionBusy === `del-tbl-${tbl.id}`"
                  class="text-rose-600 dark:text-rose-400 hover:underline disabled:opacity-40"
                  @click="handleDeleteLookupTable(tbl)"
                >
                  删除
                </button>
                <span v-else class="text-[11px] text-slate-400">基线保护</span>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- Section 2: Automation Rules -->
      <section
        class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg overflow-hidden"
      >
        <div
          class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-2"
        >
          <div>
            <h2 class="text-[13.5px] font-semibold text-slate-900 dark:text-slate-100">
              事件与告警自动化编排规则
            </h2>
            <p class="text-[11.5px] text-slate-500 dark:text-slate-400">
              告警接入或事件创建时按优先级执行，支持白名单降噪抑制、VIP 资产提级及自动派发 AI 研判/剧本
            </p>
          </div>
          <button
            type="button"
            class="h-7 px-2.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1"
            @click="openCreateRuleModal"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>新增规则</span>
          </button>
        </div>

        <div v-if="loadingAutomation && automationRules.length === 0" class="py-10 text-center text-[12px] text-slate-400">
          正在加载自动化规则...
        </div>
        <div v-else-if="automationRules.length === 0" class="py-10 text-center text-[12px] text-slate-400">
          暂无自动化编排规则。
        </div>
        <table v-else class="w-full text-left border-collapse text-[12px]">
          <thead class="bg-slate-50 dark:bg-[#14171f] border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-500">
            <tr>
              <th class="py-2.5 px-4 w-16">优先级</th>
              <th class="py-2.5 px-3">规则名称 / 触发时机</th>
              <th class="py-2.5 px-3">匹配条件与动作</th>
              <th class="py-2.5 px-3 w-20 text-right">命中次数</th>
              <th class="py-2.5 px-3 w-24">状态</th>
              <th class="py-2.5 px-4 w-48 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
            <tr
              v-for="rule in automationRules"
              :key="rule.id"
              class="hover:bg-slate-50/70 dark:hover:bg-[#1e2330]"
            >
              <td class="py-3 px-4 align-top font-mono tabular-nums text-slate-500">
                #{{ rule.priority }}
              </td>
              <td class="py-3 px-3 align-top space-y-0.5">
                <div class="font-medium text-slate-900 dark:text-slate-100">
                  {{ rule.name }}
                </div>
                <div class="text-[11px] text-slate-400">
                  <span>{{ RULE_EVENT_LABEL[rule.event_type] || rule.event_type }}</span>
                  <span aria-hidden="true"> · </span>
                  <span class="font-mono">{{ rule.id }}</span>
                </div>
              </td>
              <td class="py-3 px-3 align-top space-y-1 text-[11.5px]">
                <div class="font-mono text-slate-600 dark:text-slate-300">
                  {{
                    rule.conditions
                      .map((c) => `${c.field} ${RULE_OP_LABEL[c.op] || c.op} ${String(c.value)}`)
                      .join(' AND ')
                  }}
                </div>
                <div class="text-slate-500 dark:text-slate-400">
                  动作：{{
                    rule.actions
                      .map((a) =>
                        a.value !== undefined && a.value !== true
                          ? `${RULE_ACTION_LABEL[a.type] || a.type}(${Array.isArray(a.value) ? a.value.join(',') : String(a.value)})`
                          : RULE_ACTION_LABEL[a.type] || a.type
                      )
                      .join('、')
                  }}
                </div>
              </td>
              <td class="py-3 px-3 align-top text-right font-mono tabular-nums text-slate-700 dark:text-slate-200">
                {{ rule.hit_count }}
              </td>
              <td class="py-3 px-3 align-top whitespace-nowrap">
                <button
                  type="button"
                  :disabled="actionBusy === `toggle-rule-${rule.id}`"
                  :class="
                    rule.enabled
                      ? 'text-emerald-600 dark:text-emerald-400 font-medium hover:underline'
                      : 'text-slate-400 hover:underline'
                  "
                  @click="handleToggleRuleEnabled(rule)"
                >
                  {{ rule.enabled ? '已启用' : '已停用' }}
                </button>
              </td>
              <td class="py-3 px-4 align-top text-right whitespace-nowrap space-x-2.5">
                <button
                  type="button"
                  class="text-[#1476ff] hover:underline inline-flex items-center gap-0.5"
                  @click="testingRule = rule"
                >
                  <Play class="w-3 h-3" />
                  <span>试跑</span>
                </button>
                <button
                  type="button"
                  class="text-slate-600 dark:text-slate-300 hover:underline"
                  @click="openEditRuleModal(rule)"
                >
                  编辑
                </button>
                <button
                  v-if="!rule.is_seed"
                  type="button"
                  :disabled="actionBusy === `del-rule-${rule.id}`"
                  class="text-rose-600 dark:text-rose-400 hover:underline"
                  @click="handleDeleteRule(rule)"
                >
                  删除
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>

    <!-- ==================== TAB 4: SOC METRICS & SLA ==================== -->
    <div
      v-else-if="activeTab === 'metrics'"
      class="flex-1 min-h-0 overflow-auto p-5 space-y-5"
    >
      <div v-if="loadingMetrics && !incidentMetrics" class="py-12 text-center text-[12.5px] text-slate-400">
        正在计算 SOC 运营与 SLA 指标...
      </div>

      <template v-else-if="incidentMetrics">
        <!-- 6-KPI Flat Grid -->
        <section
          class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 divide-y md:divide-y-0 md:divide-x divide-slate-200 dark:divide-[#2a2f3c]"
        >
          <div class="p-4 space-y-1">
            <div class="text-[11.5px] text-slate-500 dark:text-slate-400">MTTD 平均分诊耗时</div>
            <div class="text-[20px] font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">
              {{ incidentMetrics.summary.mttd_minutes }}m
            </div>
            <div class="text-[11px] text-slate-400">告警入库至事件升级</div>
          </div>
          <div class="p-4 space-y-1">
            <div class="text-[11.5px] text-slate-500 dark:text-slate-400">MTTR 平均闭环耗时</div>
            <div class="text-[20px] font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">
              {{ incidentMetrics.summary.mttr_minutes }}m
            </div>
            <div class="text-[11px] text-slate-400">
              已解决 {{ incidentMetrics.summary.resolved_incidents }} / {{ incidentMetrics.summary.total_incidents }} 起
            </div>
          </div>
          <div class="p-4 space-y-1">
            <div class="text-[11.5px] text-slate-500 dark:text-slate-400">告警自动抑制率</div>
            <div class="text-[20px] font-semibold font-mono tabular-nums text-[#1476ff] dark:text-[#6ea8ff]">
              {{ incidentMetrics.summary.suppression_rate }}%
            </div>
            <div class="text-[11px] text-slate-400">
              已抑制 {{ incidentMetrics.summary.suppressed_alerts }} / {{ incidentMetrics.summary.total_alerts }} 条
            </div>
          </div>
          <div class="p-4 space-y-1">
            <div class="text-[11.5px] text-slate-500 dark:text-slate-400">事件误报率 (FP)</div>
            <div class="text-[20px] font-semibold font-mono tabular-nums text-amber-600 dark:text-amber-400">
              {{ incidentMetrics.summary.false_positive_rate }}%
            </div>
            <div class="text-[11px] text-slate-400">未闭环 {{ incidentMetrics.summary.open_incidents }} 起</div>
          </div>
          <div class="p-4 space-y-1">
            <div class="text-[11.5px] text-slate-500 dark:text-slate-400">处置清单完成率</div>
            <div class="text-[20px] font-semibold font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
              {{ incidentMetrics.summary.task_completion_rate }}%
            </div>
            <div class="text-[11px] text-slate-400">
              {{ incidentMetrics.summary.done_tasks }} / {{ incidentMetrics.summary.total_tasks }} 核查项
            </div>
          </div>
          <div class="p-4 space-y-1">
            <div class="text-[11.5px] text-slate-500 dark:text-slate-400">高危审批通过率</div>
            <div class="text-[20px] font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">
              {{ incidentMetrics.approval_stats.approval_rate }}%
            </div>
            <div class="text-[11px] text-slate-400">
              待审 {{ incidentMetrics.approval_stats.pending }} · 已批 {{ incidentMetrics.approval_stats.approved }}
            </div>
          </div>
        </section>

        <!-- Two-Column Breakdown: Alert Sources + Rule Hits -->
        <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <section class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg overflow-hidden">
            <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c]">
              <h3 class="text-[13px] font-semibold text-slate-900 dark:text-slate-100">告警源质量与降噪表现</h3>
            </div>
            <table class="w-full text-left border-collapse text-[12px]">
              <thead class="bg-slate-50 dark:bg-[#14171f] border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-500">
                <tr>
                  <th class="py-2 px-4">告警来源</th>
                  <th class="py-2 px-3 text-right">总数</th>
                  <th class="py-2 px-3 text-right">已升级</th>
                  <th class="py-2 px-3 text-right">已抑制</th>
                  <th class="py-2 px-4 text-right">抑制率</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
                <tr v-for="src in incidentMetrics.source_stats" :key="src.source">
                  <td class="py-2.5 px-4 font-mono uppercase text-slate-800 dark:text-slate-100">{{ src.source }}</td>
                  <td class="py-2.5 px-3 text-right font-mono tabular-nums">{{ src.total }}</td>
                  <td class="py-2.5 px-3 text-right font-mono tabular-nums text-emerald-600 dark:text-emerald-400">{{ src.promoted }}</td>
                  <td class="py-2.5 px-3 text-right font-mono tabular-nums text-slate-500">{{ src.suppressed }}</td>
                  <td class="py-2.5 px-4 text-right font-mono tabular-nums">{{ src.suppression_rate }}%</td>
                </tr>
              </tbody>
            </table>
          </section>

          <section class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg overflow-hidden">
            <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c]">
              <h3 class="text-[13px] font-semibold text-slate-900 dark:text-slate-100">自动化规则命中排行</h3>
            </div>
            <table class="w-full text-left border-collapse text-[12px]">
              <thead class="bg-slate-50 dark:bg-[#14171f] border-b border-slate-200 dark:border-[#2a2f3c] text-[11px] text-slate-500">
                <tr>
                  <th class="py-2 px-4">规则名称</th>
                  <th class="py-2 px-3">时机</th>
                  <th class="py-2 px-3 text-right">命中次数</th>
                  <th class="py-2 px-4 text-right">状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-100 dark:divide-[#232836]">
                <tr v-for="rs in incidentMetrics.rule_stats" :key="rs.id">
                  <td class="py-2.5 px-4 text-slate-800 dark:text-slate-100">{{ rs.name }}</td>
                  <td class="py-2.5 px-3 text-slate-500">{{ RULE_EVENT_LABEL[rs.event_type] || rs.event_type }}</td>
                  <td class="py-2.5 px-3 text-right font-mono tabular-nums font-medium">{{ rs.hit_count }}</td>
                  <td class="py-2.5 px-4 text-right">
                    <span :class="rs.enabled ? 'text-emerald-600 dark:text-emerald-400' : 'text-slate-400'">
                      {{ rs.enabled ? '启用' : '停用' }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </section>
        </div>

        <!-- Incident Verdict & Severity Breakdown -->
        <section class="bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded-lg p-4 grid grid-cols-1 md:grid-cols-2 gap-6 text-[12px]">
          <div class="space-y-2">
            <h3 class="text-[13px] font-semibold text-slate-900 dark:text-slate-100">事件定性结论分布</h3>
            <div class="divide-y divide-slate-100 dark:divide-[#232836]">
              <div
                v-for="(cnt, key) in incidentMetrics.verdict_breakdown"
                :key="key"
                class="py-1.5 flex items-center justify-between"
              >
                <span :class="verdictTextClass(String(key))">{{ VERDICT_LABEL[String(key)] || key }}</span>
                <span class="font-mono tabular-nums font-medium">{{ cnt }}</span>
              </div>
            </div>
          </div>
          <div class="space-y-2">
            <h3 class="text-[13px] font-semibold text-slate-900 dark:text-slate-100">事件严重级别分布</h3>
            <div class="divide-y divide-slate-100 dark:divide-[#232836]">
              <div
                v-for="(cnt, key) in incidentMetrics.severity_breakdown"
                :key="key"
                class="py-1.5 flex items-center justify-between"
              >
                <span :class="severityTextClass(String(key))">{{ SEVERITY_LABEL[String(key)] || key }}</span>
                <span class="font-mono tabular-nums font-medium">{{ cnt }}</span>
              </div>
            </div>
          </div>
        </section>
      </template>
    </div>

    <!-- ==================== RIGHT-SIDE INCIDENT DETAIL DRAWER ==================== -->
    <IncidentDetailDrawer
      :open="incidentDrawerOpen"
      :incident-id="selectedIncidentId"
      :detail="detail"
      :loading="loadingDetail"
      :current-index="selectedIncidentIndex"
      :total-count="displayedIncidents.length"
      :modal-open="anyModalOpen"
      :active-execution="activeExecution"
      @close="closeIncidentDrawer"
      @navigate="handleNavigateIncident"
      @refresh="(id, silent) => fetchIncidentDetail(id, silent)"
      @mutated="handleDrawerMutated"
      @toast="(msg, type) => emit('toast', msg, type)"
      @start-incident-chat="(id) => emit('start-incident-chat', id)"
      @open-conversation="(id) => emit('open-conversation', id)"
      @open-swarm="(id) => emit('open-swarm', id)"
      @open-task="(id) => emit('open-task', id)"
      @open-playbook-run="(id) => emit('open-playbook-run', id)"
      @open-kb="(id) => emit('open-kb', id)"
      @jump-incident="jumpToIncident"
      @open-playbook-modal="handleOpenPlaybookModal"
      @execution-started="(t) => (activeExecution = t)"
      @execution-dismissed="activeExecution = null"
    />

    <!-- ==================== RIGHT-SIDE ALERT DETAIL DRAWER ==================== -->
    <AlertDetailDrawer
      :open="alertDrawerOpen"
      :alert="selectedAlert"
      :current-index="selectedAlertIndex"
      :total-count="displayedAlerts.length"
      :action-busy="actionBusy"
      :modal-open="anyModalOpen"
      @close="alertDrawerOpen = false"
      @navigate="handleNavigateAlert"
      @promote="handlePromoteAlertNew"
      @merge="(al) => (mergeAlertTargets = [al])"
      @toggle-suppress="handleToggleSuppressAlert"
      @jump-incident="jumpToIncident"
      @toast="(msg, type) => emit('toast', msg, type)"
    />

    <!-- ==================== MODALS ==================== -->
    <IncidentModals
      :show-create-incident="showCreateIncidentModal"
      :create-incident-prefill="createIncidentPrefill"
      :show-create-alert="showCreateAlertModal"
      :merge-alert-targets="mergeAlertTargets"
      :open-incidents="openIncidentsForMerge"
      :show-playbook-modal="showPlaybookModal"
      :playbook-incident="detail?.incident || null"
      :playbooks="playbooks"
      :playbook-batch-iocs="playbookBatchIocs"
      :selected-ioc-values="playbookSelectedIocs"
      :show-lookup-modal="showLookupModal"
      :editing-lookup-table="editingLookupTable"
      :show-rule-modal="showRuleModal"
      :editing-rule="editingRule"
      :lookup-tables="lookupTables"
      :testing-rule="testingRule"
      @close-create-incident="showCreateIncidentModal = false"
      @incident-created="handleIncidentCreated"
      @close-create-alert="showCreateAlertModal = false"
      @alert-created="handleAlertCreated"
      @close-merge="mergeAlertTargets = []"
      @alert-merged="handleAlertMerged"
      @close-playbook="showPlaybookModal = false"
      @playbook-started="handlePlaybookStarted"
      @close-lookup="showLookupModal = false"
      @lookup-saved="loadAutomationData"
      @close-rule="showRuleModal = false"
      @rule-saved="loadAutomationData"
      @close-rule-test="testingRule = null"
      @toast="(msg, type) => emit('toast', msg, type)"
    />
  </div>
</template>
