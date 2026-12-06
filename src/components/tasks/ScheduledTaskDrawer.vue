<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  AlertTriangle,
  CalendarClock,
  Loader2,
  X,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  PlaybookItem,
  ProfileItem,
  ScheduledTaskItem,
  SingleTaskTemplateItem,
  SwarmTemplateItem,
  TemplateVariableDef,
} from '../../types';

const props = defineProps<{
  open: boolean;
  editingSchedule?: ScheduledTaskItem | null;
  profiles: ProfileItem[];
  singleTemplates: SingleTaskTemplateItem[];
  swarmTemplates: SwarmTemplateItem[];
  playbooks?: PlaybookItem[];
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'saved', schedule: ScheduledTaskItem): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const name = ref('');
const description = ref('');
const enabled = ref(true);
const targetType = ref<'single' | 'swarm' | 'playbook'>('single');
const sourceMode = ref<'template' | 'custom'>('template');
const templateId = ref('');
const varValues = ref<Record<string, string>>({});

// Custom single/swarm payload fields
const customAgent = ref('incident-triage');
const customTitle = ref('');
const customGoal = ref('');
const customBoundaries = ref('');
const customCriteriaText = ref('');
const customWorkersText = ref('incident-triage:身份与日志核查\nsec-product-ops:策略与终端核查');
const customVerifier = ref('biz-consult');
const customSynthesizer = ref('incident-triage');

const cronExpr = ref('0 9 * * *');
const timezone = ref('Asia/Shanghai');
const overlapPolicy = ref<'skip' | 'allow'>('skip');
const timeoutSec = ref(600);

const nextRuns = ref<string[]>([]);
const previewError = ref('');
const saving = ref(false);
const formError = ref('');

let cronDebounce: number | null = null;

const cronPresets = [
  { label: '每小时整点', expr: '0 * * * *' },
  { label: '每天 09:00', expr: '0 9 * * *' },
  { label: '工作日 08:30', expr: '30 8 * * 1-5' },
  { label: '每周一 09:00', expr: '0 9 * * 1' },
];

const timeMacroChips = [
  { token: '{{today}}', label: '今日日期' },
  { token: '{{yesterday}}', label: '昨日日期' },
  { token: '{{run_time}}', label: '触发时刻' },
  { token: '{{week_start}}', label: '本周一' },
];

const enabledProfiles = computed(() => props.profiles.filter((p) => p.enabled));

const activeTemplates = computed<Array<SingleTaskTemplateItem | SwarmTemplateItem | PlaybookItem>>(() => {
  if (targetType.value === 'playbook') return props.playbooks || [];
  return targetType.value === 'single' ? props.singleTemplates : props.swarmTemplates;
});

const activeTemplateObj = computed(() =>
  activeTemplates.value.find((t) => t.id === templateId.value) ||
  activeTemplates.value[0] ||
  null
);

const templateVars = computed<TemplateVariableDef[]>(() => {
  const obj = activeTemplateObj.value;
  if (!obj) return [];
  if ('dsl' in obj && obj.dsl?.variables) {
    return obj.dsl.variables.map((v) => ({
      key: v.key,
      label: v.label,
      required: v.required,
      default_value: typeof v.default_value === 'string' ? v.default_value : JSON.stringify(v.default_value ?? ''),
      placeholder: v.description || `请输入 ${v.key}`,
    }));
  }
  return (obj as SingleTaskTemplateItem | SwarmTemplateItem).variables || [];
});

async function refreshCronPreview() {
  previewError.value = '';
  if (!cronExpr.value.trim()) {
    nextRuns.value = [];
    return;
  }
  try {
    const res = await platformApi.previewCron({
      cron_expr: cronExpr.value.trim(),
      timezone: timezone.value || 'Asia/Shanghai',
      count: 3,
    });
    nextRuns.value = res.next_runs;
  } catch (err) {
    nextRuns.value = [];
    previewError.value = err instanceof Error ? err.message : 'Cron 表达式无效';
  }
}

function initVarsFromTemplate(
  tpl: SingleTaskTemplateItem | SwarmTemplateItem | PlaybookItem | null,
  existing?: Record<string, unknown>
) {
  if (!tpl) {
    const fallback: Record<string, string> = {};
    for (const [k, v] of Object.entries(existing || {})) {
      fallback[k] = typeof v === 'string' ? v : JSON.stringify(v ?? '');
    }
    varValues.value = fallback;
    return;
  }
  const varsList: TemplateVariableDef[] =
    'dsl' in tpl && tpl.dsl?.variables
      ? tpl.dsl.variables.map((v) => ({
          key: v.key,
          label: v.label,
          required: v.required,
          default_value: typeof v.default_value === 'string' ? v.default_value : JSON.stringify(v.default_value ?? ''),
        }))
      : (tpl as SingleTaskTemplateItem | SwarmTemplateItem).variables || [];
  const next: Record<string, string> = {};
  for (const v of varsList) {
    if (existing && existing[v.key] !== undefined) {
      const raw = existing[v.key];
      next[v.key] = typeof raw === 'string' ? raw : JSON.stringify(raw ?? '');
    } else if (v.key === 'event_name' && !v.default_value) {
      next[v.key] = '{{today}} 每日安全巡检研判';
    } else if (v.key === 'event_id' && !v.default_value) {
      next[v.key] = 'DAILY-{{today}}';
    } else {
      next[v.key] = v.default_value || '';
    }
  }
  varValues.value = next;
}

watch(
  () => [props.open, props.editingSchedule],
  () => {
    if (!props.open) return;
    formError.value = '';
    const ed = props.editingSchedule;
    if (ed) {
      name.value = ed.name;
      description.value = ed.description || '';
      enabled.value = Boolean(ed.enabled);
      targetType.value =
        ed.target_type === 'playbook'
          ? 'playbook'
          : ed.target_type === 'swarm'
            ? 'swarm'
            : 'single';
      sourceMode.value =
        targetType.value === 'playbook'
          ? 'template'
          : ed.source_mode === 'custom'
            ? 'custom'
            : 'template';
      cronExpr.value = ed.cron_expr || '0 9 * * *';
      timezone.value = ed.timezone || 'Asia/Shanghai';
      overlapPolicy.value = ed.overlap_policy === 'allow' ? 'allow' : 'skip';
      timeoutSec.value = ed.timeout_sec || (targetType.value === 'single' ? 600 : 1800);

      if (sourceMode.value === 'template') {
        const tId = ed.template_id || activeTemplates.value[0]?.id || '';
        templateId.value = tId;
        const matched = activeTemplates.value.find((t) => t.id === tId) || activeTemplates.value[0] || null;
        initVarsFromTemplate(matched, ed.variables || {});
      } else {
        const cp = ed.custom_payload || {};
        customAgent.value = String(cp.agent || 'incident-triage');
        customTitle.value = String(cp.title || '');
        customGoal.value = String(cp.goal || '');
        customBoundaries.value = String(cp.boundaries || cp.background || '');
        const crList = Array.isArray(cp.acceptance_criteria)
          ? cp.acceptance_criteria
          : Array.isArray(cp.criteria)
            ? cp.criteria
            : [];
        customCriteriaText.value = crList
          .map((c: { title?: string }) => c?.title || '')
          .filter(Boolean)
          .join('\n');
        if (Array.isArray(cp.workers) && cp.workers.length > 0) {
          customWorkersText.value = cp.workers
            .map((w: { profile?: string; title?: string }) => `${w.profile || ''}:${w.title || ''}`)
            .join('\n');
        }
        customVerifier.value = String(cp.verifier || 'biz-consult');
        customSynthesizer.value = String(cp.synthesizer || 'incident-triage');
      }
    } else {
      name.value = '';
      description.value = '';
      enabled.value = true;
      targetType.value = 'single';
      sourceMode.value = 'template';
      cronExpr.value = '0 9 * * *';
      timezone.value = 'Asia/Shanghai';
      overlapPolicy.value = 'skip';
      timeoutSec.value = 600;
      customAgent.value = enabledProfiles.value[0]?.name || 'incident-triage';
      customTitle.value = '';
      customGoal.value = '';
      customBoundaries.value = '';
      customCriteriaText.value = '';
      const firstTpl = props.singleTemplates[0] || null;
      templateId.value = firstTpl?.id || '';
      initVarsFromTemplate(firstTpl);
    }
    refreshCronPreview();
  },
  { immediate: true }
);

function handleTargetTypeChange(nextType: 'single' | 'swarm' | 'playbook') {
  if (targetType.value === nextType) return;
  targetType.value = nextType;
  if (nextType === 'playbook') {
    sourceMode.value = 'template';
  }
  timeoutSec.value = nextType === 'single' ? 600 : 1800;
  const list =
    nextType === 'playbook'
      ? props.playbooks || []
      : nextType === 'single'
        ? props.singleTemplates
        : props.swarmTemplates;
  const first = list[0] || null;
  templateId.value = first?.id || '';
  initVarsFromTemplate(first);
}

function handleTemplateChange(nextId: string) {
  templateId.value = nextId;
  const matched = activeTemplates.value.find((t) => t.id === nextId) || null;
  initVarsFromTemplate(matched);
}

function appendMacroToGoal(token: string) {
  customGoal.value = customGoal.value ? `${customGoal.value} ${token}` : token;
}

function appendMacroToVar(key: string, token: string) {
  const cur = varValues.value[key] || '';
  varValues.value[key] = cur ? `${cur} ${token}` : token;
}

watch(cronExpr, () => {
  if (cronDebounce !== null) window.clearTimeout(cronDebounce);
  cronDebounce = window.setTimeout(refreshCronPreview, 250);
});

async function handleSave() {
  formError.value = '';
  if (!name.value.trim()) {
    formError.value = '请填写定时任务名称。';
    return;
  }
  if (!cronExpr.value.trim()) {
    formError.value = '请填写 Cron 调度表达式。';
    return;
  }

  let customPayload: Record<string, unknown> = {};
  const cleanedVars: Record<string, string> = {};

  if (sourceMode.value === 'template') {
    if (!templateId.value) {
      formError.value = '请选择绑定的任务模板。';
      return;
    }
    for (const [k, v] of Object.entries(varValues.value)) {
      if ((v || '').trim()) cleanedVars[k] = v.trim();
    }
    if (
      templateId.value === 'tpl-single-incident-triage' ||
      templateId.value === 'tpl-incident-triage'
    ) {
      if (!cleanedVars.event_name && !cleanedVars.event_id) {
        formError.value = '「事件研判」模板至少需要填写事件名称或事件编号变量之一。';
        return;
      }
    }
  } else {
    if (!customGoal.value.trim()) {
      formError.value = '自定义模式下必须填写任务目标。';
      return;
    }
    const parsedCriteria = customCriteriaText.value
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean)
      .map((line, i) => ({ id: `c${i + 1}`, title: line }));

    if (targetType.value === 'single') {
      if (!customAgent.value.trim()) {
        formError.value = '请选择单次任务执行智能体。';
        return;
      }
      customPayload = {
        agent: customAgent.value.trim(),
        title: customTitle.value.trim(),
        goal: customGoal.value.trim(),
        boundaries: customBoundaries.value.trim(),
        acceptance_criteria: parsedCriteria,
      };
    } else {
      const parsedWorkers = customWorkersText.value
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean)
        .map((line, idx) => {
          const [prof, ...rest] = line.split(':');
          return {
            profile: (prof || 'incident-triage').trim(),
            title: rest.join(':').trim() || `并行核查子任务 ${idx + 1}`,
          };
        });
      customPayload = {
        title: customTitle.value.trim(),
        goal: customGoal.value.trim(),
        background: customBoundaries.value.trim(),
        criteria:
          parsedCriteria.length > 0
            ? parsedCriteria
            : [{ id: 'c1', title: '输出明确结论与证据依据' }],
        workers:
          parsedWorkers.length > 0
            ? parsedWorkers
            : [{ profile: 'incident-triage', title: '主线索核查' }],
        verifier: customVerifier.value || 'biz-consult',
        synthesizer: customSynthesizer.value || 'incident-triage',
      };
    }
  }

  const defaultTimeout = targetType.value === 'single' ? 600 : 1800;
  const resolvedTimeout = Math.max(5, Math.min(3600, Number(timeoutSec.value) || defaultTimeout));

  saving.value = true;
  try {
    const payload = {
      name: name.value.trim(),
      description: description.value.trim(),
      enabled: enabled.value,
      target_type: targetType.value,
      source_mode: sourceMode.value,
      template_id: sourceMode.value === 'template' ? templateId.value : null,
      variables: sourceMode.value === 'template' ? cleanedVars : {},
      custom_payload: sourceMode.value === 'custom' ? customPayload : {},
      cron_expr: cronExpr.value.trim(),
      timezone: timezone.value || 'Asia/Shanghai',
      overlap_policy: overlapPolicy.value,
      timeout_sec: resolvedTimeout,
    };

    const res = props.editingSchedule
      ? await platformApi.updateScheduledTask(props.editingSchedule.id, payload)
      : await platformApi.createScheduledTask(payload);
    emit(
      'toast',
      props.editingSchedule
        ? `已更新定时任务「${res.schedule.name}」`
        : `已创建定时任务「${res.schedule.name}」`,
      'success'
    );
    emit('saved', res.schedule);
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '保存定时任务失败';
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-40 flex justify-end bg-slate-950/35 backdrop-blur-[1px]"
      @click.self="emit('close')"
    >
      <aside
        class="w-full max-w-[640px] h-full bg-white dark:bg-[#181b22] border-l border-slate-200 dark:border-[#2a2f3c] flex flex-col shadow-xl"
      >
        <div
          class="h-14 shrink-0 px-5 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-3"
        >
          <div class="min-w-0">
            <h2 class="text-[15px] font-semibold text-slate-900 dark:text-slate-100 truncate">
              {{ editingSchedule ? '编辑定时任务' : '新建定时任务' }}
            </h2>
            <p class="text-[11.5px] text-slate-500 dark:text-slate-400">
              按 Cron 周期自动触发单次任务（默认 600s）或协作任务（默认 1800s）
            </p>
          </div>
          <button
            type="button"
            class="w-8 h-8 rounded-md flex items-center justify-center text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
            @click="emit('close')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-5">
          <div
            v-if="formError"
            class="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/60 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-start gap-2"
          >
            <AlertTriangle class="w-4 h-4 shrink-0 mt-0.5" />
            <span>{{ formError }}</span>
          </div>

          <!-- Basic info -->
          <section class="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div class="sm:col-span-2">
              <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                定时任务名称 <span class="text-rose-500">*</span>
              </label>
              <input
                v-model="name"
                type="text"
                placeholder="例如：每日凌晨重点资产策略巡检"
                class="w-full h-9 px-3 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[13px]"
              />
            </div>
            <div class="flex items-end pb-1.5">
              <label class="inline-flex items-center gap-2 text-[12.5px] text-slate-700 dark:text-slate-200 cursor-pointer">
                <input v-model="enabled" type="checkbox" />
                <span>创建后立即启用</span>
              </label>
            </div>
          </section>

          <div>
            <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
              说明（选填）
            </label>
            <input
              v-model="description"
              type="text"
              placeholder="简要描述定时巡检频率与目标..."
              class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
            />
          </div>

          <!-- Target type & Source mode -->
          <section class="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
            <div>
              <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                触发目标类型
              </label>
              <div class="grid grid-cols-3 gap-2">
                <button
                  type="button"
                  :class="[
                    'h-9 px-2 rounded-md border text-[12px] font-medium transition-colors',
                    targetType === 'single'
                      ? 'border-[#1476ff] bg-[#1476ff]/8 text-[#1476ff]'
                      : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300',
                  ]"
                  @click="handleTargetTypeChange('single')"
                >
                  单次任务
                </button>
                <button
                  type="button"
                  :class="[
                    'h-9 px-2 rounded-md border text-[12px] font-medium transition-colors',
                    targetType === 'swarm'
                      ? 'border-[#1476ff] bg-[#1476ff]/8 text-[#1476ff]'
                      : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300',
                  ]"
                  @click="handleTargetTypeChange('swarm')"
                >
                  协作任务
                </button>
                <button
                  type="button"
                  data-testid="schedule-target-playbook-btn"
                  :class="[
                    'h-9 px-2 rounded-md border text-[12px] font-medium transition-colors',
                    targetType === 'playbook'
                      ? 'border-[#1476ff] bg-[#1476ff]/8 text-[#1476ff]'
                      : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300',
                  ]"
                  @click="handleTargetTypeChange('playbook')"
                >
                  SOAR 剧本
                </button>
              </div>
            </div>

            <div>
              <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                任务内容来源
              </label>
              <div class="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  :class="[
                    'h-9 px-3 rounded-md border text-[12.5px] font-medium transition-colors',
                    sourceMode === 'template'
                      ? 'border-[#1476ff] bg-[#1476ff]/8 text-[#1476ff]'
                      : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300',
                  ]"
                  @click="sourceMode = 'template'"
                >
                  {{ targetType === 'playbook' ? '绑定已发布剧本' : '绑定任务模板' }}
                </button>
                <button
                  type="button"
                  :disabled="targetType === 'playbook'"
                  :class="[
                    'h-9 px-3 rounded-md border text-[12.5px] font-medium transition-colors disabled:opacity-40',
                    sourceMode === 'custom'
                      ? 'border-[#1476ff] bg-[#1476ff]/8 text-[#1476ff]'
                      : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300',
                  ]"
                  @click="sourceMode = 'custom'"
                >
                  表单自定义
                </button>
              </div>
            </div>
          </section>

          <!-- Source Mode: Template -->
          <section
            v-if="sourceMode === 'template'"
            class="p-3.5 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] space-y-3"
          >
            <div>
              <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                选择{{ targetType === 'single' ? '单次' : '协作' }}任务模板
              </label>
              <select
                :value="templateId"
                class="w-full h-9 px-3 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
                @change="handleTemplateChange(($event.target as HTMLSelectElement).value)"
              >
                <option
                  v-for="tpl in activeTemplates"
                  :key="tpl.id"
                  :value="tpl.id"
                >
                  {{ tpl.name }} ({{ tpl.id }})
                </option>
              </select>
            </div>

            <div v-if="templateVars.length > 0" class="space-y-2.5">
              <div class="text-[11.5px] text-slate-500">
                填写模板变量（点击宏标签可直接插入动态时间宏）：
              </div>
              <div
                v-for="v in templateVars"
                :key="v.key"
                class="space-y-1"
              >
                <div class="flex items-center justify-between gap-2">
                  <label class="text-[11.5px] text-slate-700 dark:text-slate-300">
                    {{ v.label }} <span class="font-mono text-slate-400">{{ v.key }}</span>
                    <span v-if="v.required" class="text-rose-500 ml-0.5">*</span>
                  </label>
                  <div class="flex items-center gap-1">
                    <button
                      v-for="chip in timeMacroChips"
                      :key="chip.token"
                      type="button"
                      class="px-1.5 py-0.5 rounded border border-slate-200 dark:border-[#323846] text-[10.5px] font-mono text-slate-500 hover:text-[#1476ff]"
                      :title="`插入${chip.label}`"
                      @click="appendMacroToVar(v.key, chip.token)"
                    >
                      {{ chip.token }}
                    </button>
                  </div>
                </div>
                <input
                  v-model="varValues[v.key]"
                  type="text"
                  :placeholder="v.placeholder || `请输入 ${v.key}`"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
                />
              </div>
            </div>
          </section>

          <!-- Source Mode: Custom -->
          <section
            v-else
            class="p-3.5 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] space-y-3"
          >
            <div v-if="targetType === 'single'" class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label class="block text-[11.5px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                  执行智能体 <span class="text-rose-500">*</span>
                </label>
                <select
                  v-model="customAgent"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
                >
                  <option v-for="p in enabledProfiles" :key="p.name" :value="p.name">
                    {{ p.display_name }} ({{ p.name }})
                  </option>
                </select>
              </div>
              <div>
                <label class="block text-[11.5px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                  任务标题（支持时间宏）
                </label>
                <input
                  v-model="customTitle"
                  type="text"
                  placeholder="例如：每日巡检 · {{today}}"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
                />
              </div>
            </div>

            <div v-else>
              <label class="block text-[11.5px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                协作任务标题（支持时间宏）
              </label>
              <input
                v-model="customTitle"
                type="text"
                placeholder="例如：每日跨端安全巡检协作 · {{today}}"
                class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
              />
            </div>

            <div>
              <div class="flex items-center justify-between gap-2 mb-1">
                <label class="text-[11.5px] font-medium text-slate-700 dark:text-slate-300">
                  任务目标 <span class="text-rose-500">*</span>
                </label>
                <div class="flex items-center gap-1">
                  <button
                    v-for="chip in timeMacroChips"
                    :key="chip.token"
                    type="button"
                    class="px-1.5 py-0.5 rounded border border-slate-200 dark:border-[#323846] text-[10.5px] font-mono text-slate-500 hover:text-[#1476ff]"
                    @click="appendMacroToGoal(chip.token)"
                  >
                    {{ chip.token }}
                  </button>
                </div>
              </div>
              <textarea
                v-model="customGoal"
                rows="3"
                placeholder="填写任务目标（可插入 {{today}} / {{yesterday}} 等时间宏）..."
                class="w-full px-2.5 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
              />
            </div>

            <div>
              <label class="block text-[11.5px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                {{ targetType === 'single' ? '执行边界（选填）' : '背景与约束（选填）' }}
              </label>
              <textarea
                v-model="customBoundaries"
                rows="2"
                placeholder="例如：仅只读巡检，不变更线上策略..."
                class="w-full px-2.5 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
              />
            </div>

            <div>
              <label class="block text-[11.5px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                验收条件（每行一条，选填）
              </label>
              <textarea
                v-model="customCriteriaText"
                rows="2"
                placeholder="核对高危策略变更日志&#10;输出异常清单与整改建议"
                class="w-full px-2.5 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px]"
              />
            </div>

            <div v-if="targetType === 'swarm'" class="space-y-2">
              <label class="block text-[11.5px] font-medium text-slate-700 dark:text-slate-300">
                Worker 分工（每行格式：<code class="font-mono">profile:子任务标题</code>）
              </label>
              <textarea
                v-model="customWorkersText"
                rows="2"
                class="w-full px-2.5 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px] font-mono"
              />
            </div>
          </section>

          <!-- Cron Schedule & Policy -->
          <section class="space-y-3 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <label class="text-[12px] font-medium text-slate-700 dark:text-slate-300">
                Cron 调度计划 <span class="text-rose-500">*</span>
              </label>
              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  v-for="p in cronPresets"
                  :key="p.expr"
                  type="button"
                  :class="[
                    'h-6 px-2 rounded border text-[11px] transition-colors',
                    cronExpr.trim() === p.expr
                      ? 'border-[#1476ff] text-[#1476ff] bg-[#1476ff]/8'
                      : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300',
                  ]"
                  @click="cronExpr = p.expr"
                >
                  {{ p.label }}
                </button>
              </div>
            </div>

            <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label class="block text-[11px] text-slate-500 mb-1">
                  5 段 Cron 表达式 (分 时 日 月 周)
                </label>
                <input
                  v-model="cronExpr"
                  type="text"
                  placeholder="0 9 * * *"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] font-mono"
                />
              </div>
              <div>
                <label class="block text-[11px] text-slate-500 mb-1">
                  重入防重策略
                </label>
                <select
                  v-model="overlapPolicy"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px]"
                >
                  <option value="skip">上次未完成时跳过 (skip)</option>
                  <option value="allow">允许并行触发 (allow)</option>
                </select>
              </div>
              <div>
                <label class="block text-[11px] text-slate-500 mb-1">
                  单次超时（秒）
                </label>
                <input
                  v-model.number="timeoutSec"
                  type="number"
                  min="5"
                  max="3600"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] tabular-nums"
                />
              </div>
            </div>

            <!-- Live Next 3 Runs Preview -->
            <div class="p-3 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] text-[12px]">
              <div class="flex items-center gap-1.5 text-slate-600 dark:text-slate-300 font-medium mb-1">
                <CalendarClock class="w-3.5 h-3.5 text-[#1476ff]" />
                <span>近 3 次预计触发时间（{{ timezone }}）</span>
              </div>
              <div v-if="previewError" class="text-rose-600 dark:text-rose-400">
                {{ previewError }}
              </div>
              <div v-else-if="nextRuns.length === 0" class="text-slate-400">
                输入有效 Cron 表达式后显示预览...
              </div>
              <div v-else class="flex flex-wrap gap-x-4 gap-y-1 font-mono text-slate-700 dark:text-slate-200 tabular-nums">
                <span v-for="(ts, idx) in nextRuns" :key="ts">
                  #{{ idx + 1 }} {{ ts }}
                </span>
              </div>
            </div>
          </section>
        </div>

        <!-- Footer -->
        <div
          class="h-14 shrink-0 px-5 border-t border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] flex items-center justify-end gap-2"
        >
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#222733]"
            @click="emit('close')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="saving"
            class="h-8 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64db] disabled:opacity-50 text-white text-[12.5px] font-medium inline-flex items-center gap-1.5"
            @click="handleSave"
          >
            <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" />
            <span>{{ editingSchedule ? '保存修改' : '创建定时任务' }}</span>
          </button>
        </div>
      </aside>
    </div>
  </Teleport>
</template>
