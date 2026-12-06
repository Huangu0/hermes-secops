<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Check, Loader2, Play, Plus, Search, Sparkles, Trash2, X } from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  AlertItem,
  AlertSeverity,
  AutomationRuleAction,
  AutomationRuleCondition,
  AutomationRuleItem,
  AutomationRuleTestResponse,
  IncidentItem,
  LookupTableItem,
  PlaybookItem,
} from '../../types';
import {
  RULE_ACTION_LABEL,
  RULE_EVENT_LABEL,
  RULE_OP_LABEL,
  SEVERITY_LABEL,
  STATUS_LABEL,
  rankMergeIncidents,
  severityTextClass,
  statusTextClass,
} from './incidentHelpers';

const props = defineProps<{
  showCreateIncident: boolean;
  createIncidentPrefill?: { title?: string; summary?: string } | null;
  showCreateAlert: boolean;
  mergeAlertTargets: AlertItem[];
  openIncidents: IncidentItem[];
  showPlaybookModal: boolean;
  playbookIncident: IncidentItem | null;
  playbooks: PlaybookItem[];
  playbookBatchIocs: boolean;
  selectedIocValues: string[];
  showLookupModal?: boolean;
  editingLookupTable?: LookupTableItem | null;
  showRuleModal?: boolean;
  editingRule?: AutomationRuleItem | null;
  lookupTables?: LookupTableItem[];
  testingRule?: AutomationRuleItem | null;
}>();

const emit = defineEmits<{
  (e: 'close-create-incident'): void;
  (e: 'incident-created', incidentId: string): void;
  (e: 'close-create-alert'): void;
  (e: 'alert-created', payload: { incidentId?: string }): void;
  (e: 'close-merge'): void;
  (e: 'alert-merged', incidentId: string): void;
  (e: 'close-playbook'): void;
  (e: 'playbook-started', payload: { incidentId: string; runId: string; playbookName: string }): void;
  (e: 'close-lookup'): void;
  (e: 'lookup-saved'): void;
  (e: 'close-rule'): void;
  (e: 'rule-saved'): void;
  (e: 'close-rule-test'): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const busy = ref<string | null>(null);

// ---- Create Incident Form ----
const createIncForm = ref({
  title: '',
  severity: 'high' as AlertSeverity,
  category: 'intrusion',
  assetsText: '',
  summary: '',
});

watch(
  () => props.showCreateIncident,
  (open) => {
    if (open && props.createIncidentPrefill) {
      if (props.createIncidentPrefill.title) {
        createIncForm.value.title = props.createIncidentPrefill.title;
      }
      if (props.createIncidentPrefill.summary) {
        createIncForm.value.summary = props.createIncidentPrefill.summary;
      }
    }
  }
);

async function submitCreateIncident() {
  if (!createIncForm.value.title.trim()) {
    emit('toast', '请填写事件标题', 'warn');
    return;
  }
  busy.value = 'create-inc';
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
    createIncForm.value = {
      title: '',
      severity: 'high',
      category: 'intrusion',
      assetsText: '',
      summary: '',
    };
    emit('toast', `已创建安全事件 ${res.incident.id}`, 'success');
    emit('incident-created', res.incident.id);
    emit('close-create-incident');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '创建事件失败', 'warn');
  } finally {
    busy.value = null;
  }
}

// ---- Create / Simulate Alert Form ----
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
  busy.value = 'create-alert';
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
    emit('alert-created', { incidentId: res.incident?.id });
    emit('close-create-alert');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '录入告警失败', 'warn');
  } finally {
    busy.value = null;
  }
}

// ---- Smart Merge Alert Modal (Supports Single & Batch Alerts) ----
const mergeSearch = ref('');
const mergeIncidentId = ref('');

function buildCombinedMergeCandidates(targets: AlertItem[]) {
  if (targets.length === 0) return [];
  if (targets.length === 1) {
    return rankMergeIncidents(targets[0], props.openIncidents);
  }
  const agg = new Map<string, { incident: IncidentItem; score: number; reasons: Set<string> }>();
  for (const inc of props.openIncidents) {
    agg.set(inc.id, { incident: inc, score: 0, reasons: new Set<string>() });
  }
  for (const al of targets) {
    for (const item of rankMergeIncidents(al, props.openIncidents)) {
      const entry = agg.get(item.incident.id);
      if (!entry) continue;
      entry.score += item.score;
      for (const r of item.reasons) entry.reasons.add(r);
    }
  }
  return Array.from(agg.values())
    .map((e) => ({
      incident: e.incident,
      score: e.score,
      reasons: Array.from(e.reasons).slice(0, 3),
    }))
    .sort((a, b) => {
      if (b.score !== a.score) return b.score - a.score;
      return (b.incident.updated_at || '').localeCompare(a.incident.updated_at || '');
    });
}

const rankedMergeCandidates = computed(() => {
  const ranked = buildCombinedMergeCandidates(props.mergeAlertTargets);
  const q = mergeSearch.value.trim().toLowerCase();
  if (!q) return ranked;
  return ranked.filter(
    ({ incident }) =>
      incident.id.toLowerCase().includes(q) ||
      incident.title.toLowerCase().includes(q) ||
      incident.affected_assets.some((a) => a.toLowerCase().includes(q))
  );
});

watch(
  () => props.mergeAlertTargets,
  (targets) => {
    mergeSearch.value = '';
    if (!targets || targets.length === 0) {
      mergeIncidentId.value = '';
      return;
    }
    const ranked = buildCombinedMergeCandidates(targets);
    mergeIncidentId.value = ranked[0]?.incident.id || '';
  }
);

async function confirmMergeAlert() {
  if (props.mergeAlertTargets.length === 0 || !mergeIncidentId.value) return;
  busy.value = 'merge-alert';
  try {
    if (props.mergeAlertTargets.length === 1) {
      const res = await platformApi.promoteAlert(props.mergeAlertTargets[0].id, {
        target_incident_id: mergeIncidentId.value,
      });
      emit('toast', `告警已归并至事件 ${res.incident.id}`, 'success');
      emit('alert-merged', res.incident.id);
    } else {
      const res = await platformApi.batchAlerts({
        alert_ids: props.mergeAlertTargets.map((a) => a.id),
        action: 'merge',
        target_incident_id: mergeIncidentId.value,
      });
      const skipNote = res.skipped.length > 0 ? `，跳过 ${res.skipped.length} 条` : '';
      emit(
        'toast',
        `已批量归并 ${res.updated_count} 条告警至事件 ${mergeIncidentId.value}${skipNote}`,
        'success'
      );
      emit('alert-merged', mergeIncidentId.value);
    }
    emit('close-merge');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '归并告警失败', 'warn');
  } finally {
    busy.value = null;
  }
}

// ---- Playbook Modal ----
const selectedPlaybookId = ref('tpl-pb-high-risk-triage');

watch(
  [() => props.showPlaybookModal, () => props.playbookBatchIocs, () => props.playbooks],
  ([open, batchIocs, list]) => {
    if (!open) return;
    if (batchIocs) {
      const batchPb = list.find((p) => p.id === 'tpl-pb-batch-ioc-hunt');
      if (batchPb) {
        selectedPlaybookId.value = batchPb.id;
        return;
      }
    }
    if (list.length > 0 && !list.some((p) => p.id === selectedPlaybookId.value)) {
      selectedPlaybookId.value = list[0].id;
    }
  },
  { immediate: true }
);

async function handleRunPlaybook() {
  if (!props.playbookIncident || !selectedPlaybookId.value) return;
  busy.value = 'playbook';
  try {
    const res = await platformApi.triggerIncidentPlaybook(props.playbookIncident.id, {
      playbook_id: selectedPlaybookId.value,
      selected_iocs: props.playbookBatchIocs ? props.selectedIocValues : undefined,
    });
    const pb = props.playbooks.find((p) => p.id === selectedPlaybookId.value);
    emit('toast', `已启动剧本实例 ${res.run.id}`, 'success');
    emit('playbook-started', {
      incidentId: props.playbookIncident.id,
      runId: res.run.id,
      playbookName: pb?.name || selectedPlaybookId.value,
    });
    emit('close-playbook');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '触发剧本失败', 'warn');
  } finally {
    busy.value = null;
  }
}

// ---- Lookup Table Editor Modal ----
const lookupForm = ref({
  name: '',
  key_type: 'ip_cidr',
  description: '',
  entriesText: '',
});

watch(
  [() => props.showLookupModal, () => props.editingLookupTable],
  ([open, tbl]) => {
    if (!open) return;
    if (tbl) {
      lookupForm.value = {
        name: tbl.name,
        key_type: tbl.key_type || 'mixed',
        description: tbl.description || '',
        entriesText: (tbl.entries || [])
          .map((e) => [e.value, e.note || '', e.tag || ''].filter((x, i) => i === 0 || x).join(' | '))
          .join('\n'),
      };
    } else {
      lookupForm.value = {
        name: '',
        key_type: 'ip_cidr',
        description: '',
        entriesText: '',
      };
    }
  },
  { immediate: true }
);

async function submitLookupTable() {
  if (!lookupForm.value.name.trim()) {
    emit('toast', '请填写查找表名称', 'warn');
    return;
  }
  const entries = lookupForm.value.entriesText
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const parts = line.split('|').map((s) => s.trim());
      return {
        value: parts[0] || '',
        note: parts[1] || '',
        tag: parts[2] || '',
      };
    })
    .filter((e) => e.value);

  busy.value = 'lookup';
  try {
    if (props.editingLookupTable) {
      await platformApi.patchLookupTable(props.editingLookupTable.id, {
        name: lookupForm.value.name.trim(),
        key_type: lookupForm.value.key_type,
        description: lookupForm.value.description.trim(),
        entries,
      });
      emit('toast', '查找表已更新', 'success');
    } else {
      await platformApi.createLookupTable({
        name: lookupForm.value.name.trim(),
        key_type: lookupForm.value.key_type,
        description: lookupForm.value.description.trim(),
        entries,
      });
      emit('toast', '已新建查找表', 'success');
    }
    emit('lookup-saved');
    emit('close-lookup');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '保存查找表失败', 'warn');
  } finally {
    busy.value = null;
  }
}

// ---- Automation Rule Builder Modal ----
const ALERT_RULE_FIELDS = [
  { value: 'src_ip', label: '源 IP (src_ip)' },
  { value: 'dst_ip', label: '目的 IP (dst_ip)' },
  { value: 'asset', label: '资产主机 (asset)' },
  { value: 'source', label: '告警源 (source)' },
  { value: 'severity', label: '告警级别 (severity)' },
  { value: 'rule_id', label: '规则 ID (rule_id)' },
  { value: 'title', label: '告警标题 (title)' },
  { value: 'mitre_technique', label: 'ATT&CK (mitre_technique)' },
];

const INCIDENT_RULE_FIELDS = [
  { value: 'severity', label: '事件级别 (severity)' },
  { value: 'category', label: '事件分类 (category)' },
  { value: 'source_type', label: '来源类型 (source_type)' },
  { value: 'title', label: '事件标题 (title)' },
  { value: 'affected_assets', label: '受影响资产 (affected_assets)' },
  { value: 'mitre_techniques', label: 'ATT&CK (mitre_techniques)' },
  { value: 'tags', label: '事件标签 (tags)' },
];

const ruleForm = ref<{
  name: string;
  description: string;
  event_type: 'alert_ingest' | 'incident_created';
  enabled: boolean;
  priority: number;
  conditions: Array<{ field: string; op: string; value: string }>;
  actions: Array<{ type: string; value: string }>;
}>({
  name: '',
  description: '',
  event_type: 'alert_ingest',
  enabled: true,
  priority: 100,
  conditions: [{ field: 'src_ip', op: 'in_lookup_table', value: 'seed-tbl-known-scanners' }],
  actions: [{ type: 'suppress_alert', value: 'true' }],
});

const availableRuleFields = computed(() =>
  ruleForm.value.event_type === 'incident_created' ? INCIDENT_RULE_FIELDS : ALERT_RULE_FIELDS
);

const availableRuleActions = computed(() =>
  ruleForm.value.event_type === 'incident_created'
    ? ['escalate_severity', 'add_tags', 'trigger_triage', 'trigger_playbook']
    : ['suppress_alert', 'escalate_severity', 'auto_promote']
);

watch(
  [() => props.showRuleModal, () => props.editingRule],
  ([open, rule]) => {
    if (!open) return;
    if (rule) {
      ruleForm.value = {
        name: rule.name,
        description: rule.description || '',
        event_type:
          rule.event_type === 'incident_created' ? 'incident_created' : 'alert_ingest',
        enabled: rule.enabled,
        priority: rule.priority || 100,
        conditions: (rule.conditions || []).map((c: AutomationRuleCondition) => ({
          field: c.field,
          op: c.op,
          value: Array.isArray(c.value) ? c.value.join(', ') : String(c.value ?? ''),
        })),
        actions: (rule.actions || []).map((a: AutomationRuleAction) => ({
          type: a.type,
          value: Array.isArray(a.value) ? a.value.join(', ') : String(a.value ?? ''),
        })),
      };
    } else {
      const defaultTbl = props.lookupTables?.[0]?.id || 'seed-tbl-known-scanners';
      ruleForm.value = {
        name: '',
        description: '',
        event_type: 'alert_ingest',
        enabled: true,
        priority: 100,
        conditions: [{ field: 'src_ip', op: 'in_lookup_table', value: defaultTbl }],
        actions: [{ type: 'suppress_alert', value: 'true' }],
      };
    }
  },
  { immediate: true }
);

function onRuleEventTypeChange() {
  const fields = availableRuleFields.value.map((f) => f.value);
  ruleForm.value.conditions = ruleForm.value.conditions.map((c) => ({
    ...c,
    field: fields.includes(c.field) ? c.field : fields[0],
  }));
  const acts = availableRuleActions.value;
  ruleForm.value.actions = ruleForm.value.actions.map((a) => ({
    ...a,
    type: acts.includes(a.type) ? a.type : acts[0],
  }));
}

function addRuleCondition() {
  ruleForm.value.conditions.push({
    field: availableRuleFields.value[0].value,
    op: 'eq',
    value: '',
  });
}

function addRuleAction() {
  ruleForm.value.actions.push({
    type: availableRuleActions.value[0],
    value: '',
  });
}

async function submitAutomationRule() {
  if (!ruleForm.value.name.trim()) {
    emit('toast', '请填写规则名称', 'warn');
    return;
  }
  const cleanConds = ruleForm.value.conditions
    .filter((c) => c.field && c.op && c.value.trim())
    .map((c) => ({
      field: c.field,
      op: c.op,
      value: c.op === 'in' ? c.value.split(',').map((s) => s.trim()).filter(Boolean) : c.value.trim(),
    }));
  if (cleanConds.length === 0) {
    emit('toast', '请至少保留一条有效条件', 'warn');
    return;
  }
  const cleanActs = ruleForm.value.actions
    .filter((a) => a.type)
    .map((a) => {
      if (a.type === 'suppress_alert' || a.type === 'auto_promote') {
        return { type: a.type, value: true };
      }
      if (a.type === 'add_tags') {
        return {
          type: a.type,
          value: a.value
            .split(/[,，]/)
            .map((s) => s.trim())
            .filter(Boolean),
        };
      }
      return { type: a.type, value: a.value.trim() || undefined };
    });

  busy.value = 'rule';
  try {
    const payload = {
      name: ruleForm.value.name.trim(),
      description: ruleForm.value.description.trim(),
      event_type: ruleForm.value.event_type,
      enabled: ruleForm.value.enabled,
      priority: Number(ruleForm.value.priority || 100),
      conditions: cleanConds,
      actions: cleanActs,
    };
    if (props.editingRule) {
      await platformApi.patchAutomationRule(props.editingRule.id, payload);
      emit('toast', '自动化规则已更新', 'success');
    } else {
      await platformApi.createAutomationRule(payload);
      emit('toast', '已新建自动化规则', 'success');
    }
    emit('rule-saved');
    emit('close-rule');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '保存自动化规则失败', 'warn');
  } finally {
    busy.value = null;
  }
}

// ---- Automation Rule Dry-Run Tester Modal ----
const ruleTestJson = ref('');
const ruleTestResult = ref<AutomationRuleTestResponse | null>(null);

function buildSampleForRule(rule: AutomationRuleItem): Record<string, unknown> {
  if (rule.event_type === 'incident_created') {
    return {
      title: '核心门户异常外联可疑事件',
      category: 'c2',
      severity: 'high',
      source_type: 'alert',
      affected_assets: ['prod-app-07.corp.local'],
      tags: ['EDR'],
    };
  }
  return {
    title: '疑似授权扫描器探测告警',
    source: 'ids',
    severity: 'medium',
    src_ip: '192.0.2.50',
    dst_ip: '10.20.14.88',
    asset: 'prod-app-07.corp.local',
    rule_id: 'IDS-SCAN-01',
  };
}

watch(
  () => props.testingRule,
  (rule) => {
    ruleTestResult.value = null;
    if (!rule) return;
    ruleTestJson.value = JSON.stringify(buildSampleForRule(rule), null, 2);
  }
);

async function runRuleDryTest() {
  if (!props.testingRule) return;
  let parsed: Record<string, unknown>;
  try {
    parsed = JSON.parse(ruleTestJson.value);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('样本必须是 JSON 对象');
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : 'JSON 解析失败', 'warn');
    return;
  }
  busy.value = 'rule-test';
  try {
    ruleTestResult.value = await platformApi.testAutomationRule(props.testingRule.id, parsed);
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '规则试跑失败', 'warn');
  } finally {
    busy.value = null;
  }
}
</script>

<template>
  <Teleport to="body">
    <!-- ==================== MODAL: CREATE INCIDENT ==================== -->
    <div
      v-if="showCreateIncident"
      class="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-4"
      @click.self="emit('close-create-incident')"
    >
      <div
        class="w-full max-w-lg rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">新建安全事件</h3>
          <button
            type="button"
            class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            @click="emit('close-create-incident')"
          >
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
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] focus:outline-none focus:border-[#1476ff]"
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
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono focus:outline-none focus:border-[#1476ff]"
            />
          </div>
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">初始摘要（将自动提取其中 IOC）</label>
            <textarea
              v-model="createIncForm.summary"
              rows="4"
              placeholder="描述告警背景、可疑 IP/域名/Hash 或复现线索..."
              class="w-full p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] focus:outline-none focus:border-[#1476ff]"
            />
          </div>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="emit('close-create-incident')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="busy === 'create-inc'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium disabled:opacity-50"
            @click="submitCreateIncident"
          >
            创建事件
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: SIMULATE / CREATE ALERT ==================== -->
    <div
      v-if="showCreateAlert"
      class="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-4"
      @click.self="emit('close-create-alert')"
    >
      <div
        class="w-full max-w-xl rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">录入 / 模拟 Webhook 告警</h3>
          <div class="flex items-center gap-3">
            <button
              type="button"
              class="text-[11.5px] text-[#1476ff] hover:underline"
              @click="fillSampleAlert"
            >
              填充 EDR 载荷示例
            </button>
            <button
              type="button"
              class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
              @click="emit('close-create-alert')"
            >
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
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] focus:outline-none focus:border-[#1476ff]"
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
              详细描述 / 原始文本（自动还原 defanged IOC 如 hxxp://、[.] 并入库）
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
            @click="emit('close-create-alert')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="busy === 'create-alert'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium disabled:opacity-50"
            @click="submitCreateAlert"
          >
            接入告警
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: SMART MERGE ALERT INTO INCIDENT ==================== -->
    <div
      v-if="mergeAlertTargets.length > 0"
      class="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-4"
      @click.self="emit('close-merge')"
    >
      <div
        class="w-full max-w-lg rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">
            {{ mergeAlertTargets.length > 1 ? `批量归并 ${mergeAlertTargets.length} 条告警至已有事件` : '归并告警至已有事件' }}
          </h3>
          <button
            type="button"
            class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            @click="emit('close-merge')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3 text-[12px]">
          <div
            v-if="mergeAlertTargets.length === 1"
            class="p-2.5 rounded-md bg-slate-50 dark:bg-[#14171d] border border-slate-200/80 dark:border-[#2a2f3c] space-y-0.5"
          >
            <div class="text-[12.5px] font-medium text-slate-800 dark:text-slate-100">
              {{ mergeAlertTargets[0].title }}
            </div>
            <div class="text-[11px] font-mono text-slate-500">
              {{ mergeAlertTargets[0].id }}
              <span v-if="mergeAlertTargets[0].asset"> · 资产 {{ mergeAlertTargets[0].asset }}</span>
              <span v-if="mergeAlertTargets[0].src_ip || mergeAlertTargets[0].dst_ip">
                · {{ mergeAlertTargets[0].src_ip || '—' }} → {{ mergeAlertTargets[0].dst_ip || '—' }}
              </span>
            </div>
          </div>
          <div
            v-else
            class="p-2.5 rounded-md bg-slate-50 dark:bg-[#14171d] border border-slate-200/80 dark:border-[#2a2f3c] space-y-1 max-h-28 overflow-y-auto"
          >
            <div class="text-[11.5px] text-slate-500">
              待批量归并告警（{{ mergeAlertTargets.length }} 条）：
            </div>
            <div
              v-for="al in mergeAlertTargets"
              :key="al.id"
              class="text-[11.5px] text-slate-700 dark:text-slate-200 truncate"
            >
              <span class="font-mono text-slate-400">{{ al.id }}</span> · {{ al.title }}
            </div>
          </div>

          <div class="relative">
            <Search class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              v-model="mergeSearch"
              type="text"
              placeholder="搜索目标未闭环事件 ID、标题或资产..."
              class="w-full h-8 pl-8 pr-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
            />
          </div>

          <div
            v-if="rankedMergeCandidates.length === 0"
            class="py-6 text-center text-slate-400 text-[12px]"
          >
            暂无可归并的未闭环事件
          </div>

          <div
            v-else
            class="max-h-[260px] overflow-y-auto divide-y divide-slate-100 dark:divide-[#232836] border border-slate-200 dark:border-[#2a2f3c] rounded-md"
          >
            <button
              v-for="item in rankedMergeCandidates"
              :key="item.incident.id"
              type="button"
              :class="[
                'w-full text-left px-3 py-2.5 transition-colors flex items-start justify-between gap-2.5',
                mergeIncidentId === item.incident.id
                  ? 'bg-[#1476ff]/8 dark:bg-[#3b8bff]/14'
                  : 'hover:bg-slate-50 dark:hover:bg-[#1e2330]',
              ]"
              @click="mergeIncidentId = item.incident.id"
            >
              <div class="min-w-0 space-y-0.5 flex-1">
                <div class="flex items-center gap-2 text-[11px]">
                  <span class="font-mono text-slate-500">{{ item.incident.id }}</span>
                  <span :class="severityTextClass(item.incident.severity)">
                    {{ SEVERITY_LABEL[item.incident.severity] || item.incident.severity }}
                  </span>
                  <span :class="statusTextClass(item.incident.status)">
                    {{ STATUS_LABEL[item.incident.status] || item.incident.status }}
                  </span>
                </div>
                <div class="text-[12.5px] font-medium text-slate-900 dark:text-slate-100 line-clamp-1">
                  {{ item.incident.title }}
                </div>
                <div
                  v-if="item.reasons.length > 0"
                  class="text-[11px] text-[#1476ff] dark:text-[#6ea8ff] inline-flex items-center gap-1"
                >
                  <Sparkles class="w-3 h-3 shrink-0" />
                  <span>推荐匹配：{{ item.reasons.join(' · ') }}</span>
                </div>
              </div>
              <Check
                v-if="mergeIncidentId === item.incident.id"
                class="w-4 h-4 text-[#1476ff] shrink-0 mt-0.5"
              />
            </button>
          </div>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="emit('close-merge')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="!mergeIncidentId || busy === 'merge-alert'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium disabled:opacity-50"
            @click="confirmMergeAlert"
          >
            确认归并
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: TRIGGER SOAR PLAYBOOK ==================== -->
    <div
      v-if="showPlaybookModal && playbookIncident"
      class="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-4"
      @click.self="emit('close-playbook')"
    >
      <div
        class="w-full max-w-md rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">触发 SOAR 处置剧本</h3>
          <button
            type="button"
            class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            @click="emit('close-playbook')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3 text-[12px]">
          <div class="text-slate-500">
            目标事件：<span class="font-mono text-slate-800 dark:text-slate-200">{{ playbookIncident.id }}</span>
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
          <div v-if="playbookBatchIocs && selectedIocValues.length > 0" class="text-slate-500">
            将携带已选 IOC（{{ selectedIocValues.length }} 条）：
            <div class="mt-1 font-mono text-[11px] text-slate-700 dark:text-slate-300 break-all">
              {{ selectedIocValues.join(', ') }}
            </div>
          </div>
          <p class="text-[11.5px] text-slate-400 leading-relaxed">
            若剧本包含高危动作审批节点，审批单将自动回挂在当前事件抽屉顶部审批区，可直接批准或驳回。
          </p>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="emit('close-playbook')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="!selectedPlaybookId || busy === 'playbook'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium disabled:opacity-50"
            @click="handleRunPlaybook"
          >
            启动剧本
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: LOOKUP TABLE EDITOR ==================== -->
    <div
      v-if="showLookupModal"
      class="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-4"
      @click.self="emit('close-lookup')"
    >
      <div
        class="w-full max-w-lg rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">
            {{ editingLookupTable ? '编辑上下文查找表' : '新建上下文查找表' }}
          </h3>
          <button
            type="button"
            class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            @click="emit('close-lookup')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3 text-[12px]">
          <div class="grid grid-cols-3 gap-2.5">
            <div class="col-span-2">
              <label class="block text-[11.5px] text-slate-500 mb-1">查找表名称 *</label>
              <input
                v-model="lookupForm.name"
                type="text"
                placeholder="例如：已知授权扫描器网段"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] focus:outline-none focus:border-[#1476ff]"
              />
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">指标键类型</label>
              <select
                v-model="lookupForm.key_type"
                class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option value="ip_cidr">IP / CIDR</option>
                <option value="domain">域名</option>
                <option value="asset">资产主机</option>
                <option value="hash">样本哈希</option>
                <option value="mixed">混合指标</option>
              </select>
            </div>
          </div>
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">用途说明</label>
            <input
              v-model="lookupForm.description"
              type="text"
              placeholder="说明该表用于告警降噪、VIP 资产识别或 IOC 富化高亮..."
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
            />
          </div>
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">
              表条目（每行一条，格式：<span class="font-mono">值 | 备注 | 标签</span>，支持 IPv4 CIDR）
            </label>
            <textarea
              v-model="lookupForm.entriesText"
              rows="6"
              placeholder="192.0.2.50 | 内网漏洞扫描器 | scanner&#10;10.20.14.0/24 | 核心支付网段 | critical_subnet"
              class="w-full p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono text-[11.5px] focus:outline-none focus:border-[#1476ff]"
            />
          </div>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="emit('close-lookup')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="busy === 'lookup'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium disabled:opacity-50"
            @click="submitLookupTable"
          >
            保存查找表
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: AUTOMATION RULE BUILDER ==================== -->
    <div
      v-if="showRuleModal"
      class="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-4"
      @click.self="emit('close-rule')"
    >
      <div
        class="w-full max-w-2xl rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">
            {{ editingRule ? '编辑自动化编排规则' : '新建自动化编排规则' }}
          </h3>
          <button
            type="button"
            class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            @click="emit('close-rule')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3.5 text-[12px] max-h-[74vh] overflow-y-auto">
          <div class="grid grid-cols-4 gap-2.5">
            <div class="col-span-2">
              <label class="block text-[11.5px] text-slate-500 mb-1">规则名称 *</label>
              <input
                v-model="ruleForm.name"
                type="text"
                placeholder="例如：命中扫描器白名单自动抑制"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              />
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">触发时机</label>
              <select
                v-model="ruleForm.event_type"
                class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
                @change="onRuleEventTypeChange"
              >
                <option value="alert_ingest">{{ RULE_EVENT_LABEL.alert_ingest }}</option>
                <option value="incident_created">{{ RULE_EVENT_LABEL.incident_created }}</option>
              </select>
            </div>
            <div>
              <label class="block text-[11.5px] text-slate-500 mb-1">优先级 (越小越先)</label>
              <input
                v-model.number="ruleForm.priority"
                type="number"
                min="1"
                max="999"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono tabular-nums"
              />
            </div>
          </div>

          <div class="flex items-center gap-3">
            <input
              v-model="ruleForm.description"
              type="text"
              placeholder="规则说明（可选）..."
              class="flex-1 h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
            />
            <label class="inline-flex items-center gap-1.5 whitespace-nowrap">
              <input v-model="ruleForm.enabled" type="checkbox" class="rounded border-slate-300" />
              <span>立即启用</span>
            </label>
          </div>

          <!-- Conditions -->
          <div class="space-y-2 pt-1 border-t border-slate-100 dark:border-[#232836]">
            <div class="flex items-center justify-between">
              <span class="font-medium text-slate-700 dark:text-slate-200">匹配条件（全部满足触发）</span>
              <button
                type="button"
                class="text-[#1476ff] hover:underline inline-flex items-center gap-1"
                @click="addRuleCondition"
              >
                <Plus class="w-3.5 h-3.5" />
                <span>添加条件</span>
              </button>
            </div>
            <div
              v-for="(cond, idx) in ruleForm.conditions"
              :key="idx"
              class="grid grid-cols-12 gap-2 items-center"
            >
              <select
                v-model="cond.field"
                class="col-span-4 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option v-for="f in availableRuleFields" :key="f.value" :value="f.value">
                  {{ f.label }}
                </option>
              </select>
              <select
                v-model="cond.op"
                class="col-span-3 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option value="eq">{{ RULE_OP_LABEL.eq }}</option>
                <option value="neq">{{ RULE_OP_LABEL.neq }}</option>
                <option value="contains">{{ RULE_OP_LABEL.contains }}</option>
                <option value="in">{{ RULE_OP_LABEL.in }}</option>
                <option value="in_lookup_table">{{ RULE_OP_LABEL.in_lookup_table }}</option>
              </select>
              <select
                v-if="cond.op === 'in_lookup_table'"
                v-model="cond.value"
                class="col-span-4 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option v-for="tbl in lookupTables || []" :key="tbl.id" :value="tbl.id">
                  {{ tbl.name }} ({{ tbl.entry_count }})
                </option>
              </select>
              <input
                v-else
                v-model="cond.value"
                type="text"
                :placeholder="cond.op === 'in' ? '逗号分隔多个值' : '匹配值...'"
                class="col-span-4 h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono"
              />
              <button
                type="button"
                :disabled="ruleForm.conditions.length <= 1"
                class="col-span-1 flex justify-center text-slate-400 hover:text-rose-500 disabled:opacity-30"
                @click="ruleForm.conditions.splice(idx, 1)"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <!-- Actions -->
          <div class="space-y-2 pt-1 border-t border-slate-100 dark:border-[#232836]">
            <div class="flex items-center justify-between">
              <span class="font-medium text-slate-700 dark:text-slate-200">执行动作</span>
              <button
                type="button"
                class="text-[#1476ff] hover:underline inline-flex items-center gap-1"
                @click="addRuleAction"
              >
                <Plus class="w-3.5 h-3.5" />
                <span>添加动作</span>
              </button>
            </div>
            <div
              v-for="(act, idx) in ruleForm.actions"
              :key="idx"
              class="grid grid-cols-12 gap-2 items-center"
            >
              <select
                v-model="act.type"
                class="col-span-5 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
              >
                <option v-for="at in availableRuleActions" :key="at" :value="at">
                  {{ RULE_ACTION_LABEL[at] || at }}
                </option>
              </select>
              <div class="col-span-6">
                <select
                  v-if="act.type === 'escalate_severity'"
                  v-model="act.value"
                  class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
                >
                  <option value="critical">严重 (critical)</option>
                  <option value="high">高危 (high)</option>
                  <option value="medium">中危 (medium)</option>
                </select>
                <select
                  v-else-if="act.type === 'trigger_playbook'"
                  v-model="act.value"
                  class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
                >
                  <option v-for="pb in playbooks" :key="pb.id" :value="pb.id">
                    {{ pb.name }} ({{ pb.id }})
                  </option>
                </select>
                <input
                  v-else-if="act.type === 'add_tags'"
                  v-model="act.value"
                  type="text"
                  placeholder="逗号分隔标签，如：VIP资产, 自动提级"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d]"
                />
                <span v-else class="text-[11.5px] text-slate-400 px-1">
                  {{ act.type === 'trigger_triage' ? '自动发起单智能体结构化研判' : '无需额外参数' }}
                </span>
              </div>
              <button
                type="button"
                :disabled="ruleForm.actions.length <= 1"
                class="col-span-1 flex justify-center text-slate-400 hover:text-rose-500 disabled:opacity-30"
                @click="ruleForm.actions.splice(idx, 1)"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="emit('close-rule')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="busy === 'rule'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium disabled:opacity-50"
            @click="submitAutomationRule"
          >
            保存规则
          </button>
        </div>
      </div>
    </div>

    <!-- ==================== MODAL: RULE DRY-RUN TESTER ==================== -->
    <div
      v-if="testingRule"
      class="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-4"
      @click.self="emit('close-rule-test')"
    >
      <div
        class="w-full max-w-xl rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] shadow-xl overflow-hidden"
      >
        <div class="px-4 py-3 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between">
          <h3 class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">
            规则沙箱试跑 · {{ testingRule.name }}
          </h3>
          <button
            type="button"
            class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            @click="emit('close-rule-test')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>
        <div class="p-4 space-y-3 text-[12px] max-h-[75vh] overflow-y-auto">
          <div>
            <label class="block text-[11.5px] text-slate-500 mb-1">
              输入模拟样本 JSON（只读评估条件命中与计划动作，不会真正修改任何事件或告警）
            </label>
            <textarea
              v-model="ruleTestJson"
              rows="7"
              class="w-full p-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] font-mono text-[11.5px] focus:outline-none focus:border-[#1476ff]"
            />
          </div>

          <div
            v-if="ruleTestResult"
            class="rounded-md border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171d] p-3 space-y-2.5"
          >
            <div class="flex items-center justify-between">
              <span class="font-medium text-slate-800 dark:text-slate-100">评估结果</span>
              <span
                :class="
                  ruleTestResult.matched
                    ? 'text-emerald-600 dark:text-emerald-400 font-semibold'
                    : 'text-slate-500 font-medium'
                "
              >
                {{ ruleTestResult.matched ? '命中规则（将执行动作）' : '未命中条件' }}
              </span>
            </div>
            <div class="divide-y divide-slate-200/70 dark:divide-[#232836] text-[11.5px]">
              <div
                v-for="(cr, i) in ruleTestResult.condition_results"
                :key="i"
                class="py-1.5 flex items-center justify-between gap-2"
              >
                <span class="font-mono text-slate-700 dark:text-slate-200">
                  {{ cr.field }} {{ cr.op }} {{ JSON.stringify(cr.target) }}
                </span>
                <span :class="cr.matched ? 'text-emerald-600 font-medium' : 'text-slate-400'">
                  {{ cr.matched ? '通过' : '未匹配' }}
                </span>
              </div>
            </div>
            <div v-if="ruleTestResult.planned_actions.length > 0" class="text-[11.5px] text-slate-600 dark:text-slate-300">
              计划动作：{{ ruleTestResult.planned_actions.map((a) => RULE_ACTION_LABEL[a.type] || a.type).join('、') }}
            </div>
          </div>
        </div>
        <div class="px-4 py-3 border-t border-slate-200 dark:border-[#2a2f3c] flex justify-end gap-2">
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px]"
            @click="emit('close-rule-test')"
          >
            关闭
          </button>
          <button
            type="button"
            :disabled="busy === 'rule-test'"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 disabled:opacity-50"
            @click="runRuleDryTest"
          >
            <Loader2 v-if="busy === 'rule-test'" class="w-3.5 h-3.5 animate-spin" />
            <Play v-else class="w-3.5 h-3.5" />
            <span>运行测试</span>
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
