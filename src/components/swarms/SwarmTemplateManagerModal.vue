<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  AlertTriangle,
  Copy,
  FileText,
  Loader2,
  Play,
  Plus,
  Search,
  Trash2,
  X,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  ProfileItem,
  SwarmTemplateItem,
  SwarmTemplatePayload,
  TemplateVariableDef,
} from '../../types';

const props = defineProps<{
  open: boolean;
  templates: SwarmTemplateItem[];
  profiles: ProfileItem[];
  initialTemplateId?: string | null;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'updated', templates: SwarmTemplateItem[], selectedId?: string): void;
  (e: 'use-template', template: SwarmTemplateItem): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const searchQuery = ref('');
const selectedId = ref<string>('');
const isCreatingNew = ref(false);
const saving = ref(false);
const deleting = ref(false);
const formError = ref('');

// Editable form fields
const formId = ref('');
const formName = ref('');
const formCategory = ref('事件研判');
const formMissionType = ref('incident_triage');
const formDescription = ref('');
const formGoal = ref('');
const formBackground = ref('');
const formTenant = ref('default');
const formTimeWindow = ref('近 24 小时');
const formTargetsInput = ref('');
const formConstraintsNote = ref('');
const formCriteria = ref<Array<{ id: string; title: string }>>([
  { id: 'c1', title: '核对身份系统中的登录与 MFA 记录' },
  { id: 'c2', title: '对照终端或 VPN 记录确认涉及的设备与账号' },
  { id: 'c3', title: '给出结论、原始证据引用与未确认事项' },
]);
const formWorkers = ref<Array<{ profile: string; title: string }>>([
  { profile: 'incident-triage', title: '身份与告警时间线核查' },
  { profile: 'sec-product-ops', title: '终端与安全策略核查' },
]);
const formVerifier = ref('biz-consult');
const formSynthesizer = ref('incident-triage');
const formTimeoutSec = ref(1800);
const formVariables = ref<TemplateVariableDef[]>([]);

const enabledProfiles = computed(() =>
  props.profiles.filter((p) => p.enabled)
);

const filteredTemplates = computed(() => {
  const q = searchQuery.value.trim().toLowerCase();
  if (!q) return props.templates;
  return props.templates.filter(
    (t) =>
      t.name.toLowerCase().includes(q) ||
      t.id.toLowerCase().includes(q) ||
      (t.category || '').toLowerCase().includes(q) ||
      (t.description || '').toLowerCase().includes(q)
  );
});

const builtinTemplates = computed(() =>
  filteredTemplates.value.filter((t) => t.is_builtin)
);

const customTemplates = computed(() =>
  filteredTemplates.value.filter((t) => !t.is_builtin)
);

const activeTemplate = computed<SwarmTemplateItem | null>(() => {
  if (isCreatingNew.value) return null;
  return props.templates.find((t) => t.id === selectedId.value) || null;
});

const isReadOnlyBuiltin = computed(
  () => !isCreatingNew.value && Boolean(activeTemplate.value?.is_builtin)
);

const categoryPresets = [
  { label: '事件研判', missionType: 'incident_triage' },
  { label: '策略核查', missionType: 'policy_tuning' },
  { label: '合规联审', missionType: 'compliance_review' },
  { label: '威胁狩猎', missionType: 'threat_hunting' },
];

function populateFormFromTemplate(tpl: SwarmTemplateItem) {
  formError.value = '';
  formId.value = tpl.id;
  formName.value = tpl.name;
  formCategory.value = tpl.category || tpl.label || '事件研判';
  formMissionType.value = tpl.mission_type || 'incident_triage';
  formDescription.value = tpl.description || '';
  formGoal.value = tpl.default_goal || '';
  formBackground.value = tpl.default_background || '';
  formTenant.value = tpl.default_scope?.tenant || 'default';
  formTimeWindow.value = tpl.default_scope?.time_window || '近 24 小时';
  formTargetsInput.value = (tpl.default_scope?.targets || []).join(', ');
  formConstraintsNote.value = tpl.default_scope?.constraints_note || '';
  formCriteria.value =
    tpl.default_criteria?.length > 0
      ? tpl.default_criteria.map((c, idx) => ({
          id: c.id || `c${idx + 1}`,
          title: c.title || '',
        }))
      : [{ id: 'c1', title: '' }];
  formWorkers.value =
    tpl.default_workers?.length > 0
      ? tpl.default_workers.map((w) => ({
          profile: w.profile,
          title: w.title,
        }))
      : [{ profile: 'incident-triage', title: '并行核查子任务 1' }];
  formVerifier.value = tpl.default_verifier || 'biz-consult';
  formSynthesizer.value = tpl.default_synthesizer || 'incident-triage';
  formTimeoutSec.value = tpl.default_timeout_sec || 1800;
  formVariables.value = (tpl.variables || []).map((v) => ({
    key: v.key,
    label: v.label,
    required: Boolean(v.required),
    default_value: v.default_value || '',
    placeholder: v.placeholder || '',
  }));
}

function selectTemplate(tpl: SwarmTemplateItem) {
  isCreatingNew.value = false;
  selectedId.value = tpl.id;
  populateFormFromTemplate(tpl);
}

function startNewTemplate(baseTpl?: SwarmTemplateItem | null) {
  isCreatingNew.value = true;
  formError.value = '';
  const suffix = Math.random().toString(36).slice(2, 6);
  if (baseTpl) {
    populateFormFromTemplate(baseTpl);
    const cleanBaseId = baseTpl.id.replace(/^tpl-/, '');
    formId.value = `tpl-${cleanBaseId}-${suffix}`.slice(0, 48);
    formName.value = `${baseTpl.name}（副本）`;
  } else {
    formId.value = `tpl-custom-${suffix}`;
    formName.value = '';
    formCategory.value = '事件研判';
    formMissionType.value = 'incident_triage';
    formDescription.value = '';
    formGoal.value = '';
    formBackground.value = '';
    formTenant.value = 'default';
    formTimeWindow.value = '近 24 小时';
    formTargetsInput.value = '';
    formConstraintsNote.value = '';
    formCriteria.value = [
      { id: 'c1', title: '核查关键日志源与告警上下文真实性' },
      { id: 'c2', title: '交叉比对资产或策略配置确认影响范围' },
      { id: 'c3', title: '给出明确结论、原始证据引用与未决事项' },
    ];
    formWorkers.value = [
      { profile: 'incident-triage', title: '主线索与告警时间线核查' },
      { profile: 'sec-product-ops', title: '安全策略与防护配置核查' },
    ];
    formVerifier.value = 'biz-consult';
    formSynthesizer.value = 'incident-triage';
    formTimeoutSec.value = 1800;
    formVariables.value = [];
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) return;
    searchQuery.value = '';
    formError.value = '';
    const target =
      props.templates.find((t) => t.id === props.initialTemplateId) ||
      props.templates[0];
    if (target) {
      selectTemplate(target);
    } else {
      startNewTemplate(null);
    }
  },
  { immediate: true }
);

function handleCategoryPresetChange(preset: {
  label: string;
  missionType: string;
}) {
  if (isReadOnlyBuiltin.value) return;
  formCategory.value = preset.label;
  formMissionType.value = preset.missionType;
}

function addCriterion() {
  if (isReadOnlyBuiltin.value) return;
  const nextIdx = formCriteria.value.length + 1;
  formCriteria.value.push({ id: `c${nextIdx}`, title: '' });
}

function removeCriterion(idx: number) {
  if (isReadOnlyBuiltin.value || formCriteria.value.length <= 1) return;
  formCriteria.value.splice(idx, 1);
}

function addWorker() {
  if (isReadOnlyBuiltin.value || formWorkers.value.length >= 4) return;
  const fallback =
    enabledProfiles.value[
      formWorkers.value.length % Math.max(enabledProfiles.value.length, 1)
    ]?.name || 'incident-triage';
  formWorkers.value.push({
    profile: fallback,
    title: `并行核查子任务 ${formWorkers.value.length + 1}`,
  });
}

function removeWorker(idx: number) {
  if (isReadOnlyBuiltin.value || formWorkers.value.length <= 1) return;
  formWorkers.value.splice(idx, 1);
}

function addTemplateVar() {
  if (isReadOnlyBuiltin.value) return;
  formVariables.value.push({
    key: `var_${formVariables.value.length + 1}`,
    label: `变量 ${formVariables.value.length + 1}`,
    required: true,
    default_value: '',
    placeholder: '',
  });
}

function removeTemplateVar(idx: number) {
  if (isReadOnlyBuiltin.value) return;
  formVariables.value.splice(idx, 1);
}

async function refreshTemplatesAndEmit(nextSelectId?: string) {
  const res = await platformApi.listSwarmTemplates();
  emit('updated', res.items, nextSelectId);
  if (nextSelectId) {
    const found = res.items.find((t) => t.id === nextSelectId);
    if (found) {
      isCreatingNew.value = false;
      selectedId.value = found.id;
      populateFormFromTemplate(found);
    }
  }
}

async function handleSave() {
  if (isReadOnlyBuiltin.value) return;
  formError.value = '';

  const trimmedName = formName.value.trim();
  if (!trimmedName) {
    formError.value = '请填写任务模板名称。';
    return;
  }

  const trimmedId = formId.value.trim().toLowerCase();
  if (!trimmedId || !/^[a-z0-9][a-z0-9_-]{0,62}$/.test(trimmedId)) {
    formError.value =
      '模板标识仅允许小写字母、数字、中划线或下划线，且需以字母或数字开头。';
    return;
  }

  const cleanedCriteria = formCriteria.value
    .map((c, idx) => ({
      id: (c.id || `c${idx + 1}`).trim(),
      title: c.title.trim(),
    }))
    .filter((c) => c.title.length > 0);
  if (cleanedCriteria.length === 0) {
    formError.value = '请至少配置 1 条有效的验收标准。';
    return;
  }

  const cleanedWorkers = formWorkers.value
    .map((w, idx) => ({
      profile: w.profile.trim(),
      title: w.title.trim() || `并行核查子任务 ${idx + 1}`,
    }))
    .filter((w) => w.profile.length > 0);
  if (cleanedWorkers.length === 0) {
    formError.value = '请至少配置 1 个并行 Worker 智能体。';
    return;
  }

  const parsedTargets = formTargetsInput.value
    .split(/[,，\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);

  const payload: SwarmTemplatePayload = {
    id: trimmedId,
    name: trimmedName,
    category: formCategory.value.trim() || '事件研判',
    mission_type: formMissionType.value.trim() || 'incident_triage',
    description: formDescription.value.trim(),
    default_goal: formGoal.value.trim(),
    default_background: formBackground.value.trim(),
    default_scope: {
      tenant: formTenant.value.trim() || 'default',
      targets: parsedTargets,
      time_window: formTimeWindow.value.trim() || '近 24 小时',
      constraints_note: formConstraintsNote.value.trim(),
    },
    default_criteria: cleanedCriteria,
    default_workers: cleanedWorkers,
    default_verifier: formVerifier.value,
    default_synthesizer: formSynthesizer.value,
    default_timeout_sec: Math.max(
      60,
      Math.min(3600, Number(formTimeoutSec.value) || 1800)
    ),
    variables: formVariables.value
      .map((v) => ({
        key: v.key.trim(),
        label: (v.label || v.key).trim(),
        required: Boolean(v.required),
        default_value: (v.default_value || '').trim(),
        placeholder: (v.placeholder || '').trim(),
      }))
      .filter((v) => /^[a-zA-Z_][a-zA-Z0-9_]{0,47}$/.test(v.key)),
  };

  saving.value = true;
  try {
    if (isCreatingNew.value) {
      const created = await platformApi.createSwarmTemplate(payload);
      emit('toast', `已创建协作任务模板「${created.template.name}」`, 'success');
      await refreshTemplatesAndEmit(created.template.id);
    } else {
      const updated = await platformApi.updateSwarmTemplate(
        selectedId.value,
        payload
      );
      emit('toast', `已更新协作任务模板「${updated.template.name}」`, 'success');
      await refreshTemplatesAndEmit(updated.template.id);
    }
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : '保存任务模板失败，请检查输入项';
  } finally {
    saving.value = false;
  }
}

async function handleDelete() {
  if (!activeTemplate.value || activeTemplate.value.is_builtin) return;
  const targetId = activeTemplate.value.id;
  const targetName = activeTemplate.value.name;
  deleting.value = true;
  formError.value = '';
  try {
    await platformApi.deleteSwarmTemplate(targetId);
    emit('toast', `已删除自定义模板「${targetName}」`, 'info');
    await refreshTemplatesAndEmit('tpl-incident-triage');
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : '删除任务模板失败';
  } finally {
    deleting.value = false;
  }
}

function handleUseCurrentTemplate() {
  if (activeTemplate.value) {
    emit('use-template', activeTemplate.value);
  }
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 backdrop-blur-[1px] p-4"
      @click.self="emit('close')"
    >
      <div
        class="w-full max-w-[940px] h-[84vh] max-h-[780px] rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] flex flex-col overflow-hidden"
      >
        <!-- Modal Top Header -->
        <div
          class="h-14 shrink-0 px-5 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-4"
        >
          <div class="min-w-0">
            <h2 class="text-[15px] font-semibold text-slate-900 dark:text-slate-100 truncate">
              协作任务模板管理
            </h2>
            <p class="text-[12px] text-slate-500 dark:text-slate-400 truncate">
              固化多智能体并行查证分工、逐条验收标准与默认范围 · 支持在新建任务抽屉与对话工作台一键唤醒
            </p>
          </div>
          <button
            type="button"
            class="w-8 h-8 rounded-md flex items-center justify-center text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
            aria-label="关闭模板管理"
            @click="emit('close')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <!-- Dual-Pane Body -->
        <div class="flex-1 min-h-0 flex overflow-hidden">
          <!-- Left Sidebar: Template Catalog -->
          <aside
            class="w-[276px] shrink-0 border-r border-slate-200 dark:border-[#2a2f3c] bg-slate-50/60 dark:bg-[#14171f] flex flex-col min-h-0"
          >
            <div class="p-3 border-b border-slate-200 dark:border-[#2a2f3c] space-y-2">
              <button
                type="button"
                class="w-full h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64db] text-white text-[12.5px] font-medium inline-flex items-center justify-center gap-1.5 transition-colors whitespace-nowrap"
                @click="startNewTemplate(null)"
              >
                <Plus class="w-3.5 h-3.5" />
                <span>新建自定义模板</span>
              </button>
              <div class="relative">
                <Search
                  class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
                />
                <input
                  v-model="searchQuery"
                  type="text"
                  placeholder="检索模板名称 / 分类 / 标识..."
                  class="w-full h-8 pl-8 pr-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px] focus:outline-none focus:border-[#1476ff]"
                />
              </div>
            </div>

            <div class="flex-1 min-h-0 overflow-y-auto p-2.5 space-y-4">
              <!-- Built-in Templates -->
              <div v-if="builtinTemplates.length > 0" class="space-y-1">
                <div class="px-2 py-1 text-[11px] font-medium text-slate-400">
                  内置基准模板 ({{ builtinTemplates.length }})
                </div>
                <button
                  v-for="tpl in builtinTemplates"
                  :key="tpl.id"
                  type="button"
                  :class="[
                    'w-full text-left px-3 py-2.5 rounded-lg border transition-colors',
                    !isCreatingNew && selectedId === tpl.id
                      ? 'bg-white dark:bg-[#1d222e] border-[#1476ff] text-slate-900 dark:text-slate-100'
                      : 'border-transparent hover:bg-white/80 dark:hover:bg-[#1b1f2a] text-slate-700 dark:text-slate-300',
                  ]"
                  @click="selectTemplate(tpl)"
                >
                  <div class="text-[13px] font-medium truncate">
                    {{ tpl.name }}
                  </div>
                  <div class="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 tabular-nums truncate">
                    {{ tpl.category }} · {{ tpl.default_workers.length }} Worker · {{ tpl.default_criteria.length }} 项标准 · 内置
                  </div>
                </button>
              </div>

              <!-- Custom Templates -->
              <div class="space-y-1">
                <div class="px-2 py-1 text-[11px] font-medium text-slate-400">
                  自定义模板 ({{ customTemplates.length }})
                </div>
                <div
                  v-if="customTemplates.length === 0"
                  class="px-2.5 py-4 text-[12px] text-slate-400 leading-relaxed"
                >
                  暂无自定义模板。可点击上方「新建自定义模板」，或选中内置模板后点击「复制衍生」。
                </div>
                <button
                  v-for="tpl in customTemplates"
                  :key="tpl.id"
                  type="button"
                  :class="[
                    'w-full text-left px-3 py-2.5 rounded-lg border transition-colors',
                    !isCreatingNew && selectedId === tpl.id
                      ? 'bg-white dark:bg-[#1d222e] border-[#1476ff] text-slate-900 dark:text-slate-100'
                      : 'border-transparent hover:bg-white/80 dark:hover:bg-[#1b1f2a] text-slate-700 dark:text-slate-300',
                  ]"
                  @click="selectTemplate(tpl)"
                >
                  <div class="text-[13px] font-medium truncate">
                    {{ tpl.name }}
                  </div>
                  <div class="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 tabular-nums truncate">
                    {{ tpl.category }} · {{ tpl.default_workers.length }} Worker · {{ tpl.default_criteria.length }} 项标准
                  </div>
                </button>
              </div>
            </div>
          </aside>

          <!-- Right Detail & Editor Form -->
          <div class="flex-1 min-w-0 flex flex-col min-h-0">
            <!-- Editor Subheader -->
            <div
              class="px-5 py-3 border-b border-slate-200 dark:border-[#2a2f3c] bg-white dark:bg-[#181b22] flex flex-wrap items-center justify-between gap-3 shrink-0"
            >
              <div class="min-w-0">
                <div class="text-[13.5px] font-semibold text-slate-900 dark:text-slate-100 truncate">
                  {{
                    isCreatingNew
                      ? '新建自定义任务模板'
                      : activeTemplate?.name || '模板配置详情'
                  }}
                </div>
                <div class="text-[11.5px] text-slate-500 font-mono truncate">
                  {{
                    isCreatingNew
                      ? '可基于安全研判 SOP 自定义并行智能体与逐条验收标准'
                      : `${activeTemplate?.id || ''} · ${
                          isReadOnlyBuiltin ? '系统内置基准（只读，可一键复制修改）' : '自定义模板（可直接编辑保存）'
                        }`
                  }}
                </div>
              </div>

              <div class="flex items-center gap-2 shrink-0">
                <button
                  v-if="!isCreatingNew && activeTemplate"
                  type="button"
                  class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 whitespace-nowrap"
                  @click="startNewTemplate(activeTemplate)"
                >
                  <Copy class="w-3.5 h-3.5" />
                  <span>基于此模板复制</span>
                </button>
                <button
                  v-if="!isCreatingNew && activeTemplate"
                  type="button"
                  class="h-8 px-3 rounded-md bg-[#1476ff]/10 hover:bg-[#1476ff]/18 text-[#1476ff] dark:bg-[#3b8bff]/18 dark:text-[#6ea8ff] text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
                  @click="handleUseCurrentTemplate"
                >
                  <Play class="w-3.5 h-3.5" />
                  <span>以此模板新建任务</span>
                </button>
              </div>
            </div>

            <!-- Scrollable Form Content -->
            <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-5">
              <div
                v-if="formError"
                class="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/60 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-start gap-2"
              >
                <AlertTriangle class="w-4 h-4 shrink-0 mt-0.5" />
                <span>{{ formError }}</span>
              </div>

              <div
                v-if="isReadOnlyBuiltin"
                class="p-3 rounded-lg bg-slate-50 dark:bg-[#14171f] border border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-3 text-[12px] text-slate-600 dark:text-slate-300"
              >
                <span class="inline-flex items-center gap-2">
                  <FileText class="w-4 h-4 text-[#1476ff] shrink-0" />
                  <span>当前为平台内置基准模板，参数处于只读保护状态。如需定制请点击右侧衍生副本。</span>
                </span>
                <button
                  type="button"
                  class="h-7 px-2.5 rounded-md bg-[#1476ff] hover:bg-[#0f64db] text-white text-[12px] font-medium shrink-0 whitespace-nowrap"
                  @click="startNewTemplate(activeTemplate)"
                >
                  复制为自定义模板
                </button>
              </div>

              <!-- 1. Template Name, Slug & Category -->
              <section class="grid grid-cols-1 sm:grid-cols-12 gap-3">
                <div class="sm:col-span-5">
                  <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                    模板名称 <span class="text-rose-500">*</span>
                  </label>
                  <input
                    v-model="formName"
                    type="text"
                    :disabled="isReadOnlyBuiltin"
                    maxlength="80"
                    placeholder="例如：勒索病毒横向移动排查"
                    class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                  />
                </div>
                <div class="sm:col-span-4">
                  <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                    模板标识 (Slug) <span class="text-rose-500">*</span>
                  </label>
                  <input
                    v-model="formId"
                    type="text"
                    :disabled="!isCreatingNew"
                    maxlength="60"
                    placeholder="tpl-ransomware-hunt"
                    class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px] font-mono focus:outline-none focus:border-[#1476ff]"
                  />
                </div>
                <div class="sm:col-span-3">
                  <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                    场景分类
                  </label>
                  <input
                    v-model="formCategory"
                    type="text"
                    :disabled="isReadOnlyBuiltin"
                    maxlength="24"
                    placeholder="事件研判"
                    class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                  />
                </div>
              </section>

              <!-- Quick Category Buttons + Description -->
              <section class="space-y-2">
                <div v-if="!isReadOnlyBuiltin" class="flex flex-wrap items-center gap-1.5 text-[11.5px]">
                  <span class="text-slate-400">快捷分类：</span>
                  <button
                    v-for="preset in categoryPresets"
                    :key="preset.label"
                    type="button"
                    :class="[
                      'h-6 px-2 rounded border transition-colors whitespace-nowrap',
                      formCategory === preset.label
                        ? 'border-[#1476ff] text-[#1476ff] bg-[#1476ff]/8'
                        : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733]',
                    ]"
                    @click="handleCategoryPresetChange(preset)"
                  >
                    {{ preset.label }}
                  </button>
                </div>

                <div>
                  <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                    适用场景说明（展示在新建抽屉与对话 `/` 快捷菜单中）
                  </label>
                  <input
                    v-model="formDescription"
                    type="text"
                    :disabled="isReadOnlyBuiltin"
                    maxlength="240"
                    placeholder="简要说明该模板适用的告警类型、排查思路与产出目标..."
                    class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                  />
                </div>
              </section>

              <!-- 2. Default Goal & Default Background Prompt -->
              <section class="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
                <div>
                  <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                    预设一句话目标 (Default Goal)
                  </label>
                  <textarea
                    v-model="formGoal"
                    rows="3"
                    :disabled="isReadOnlyBuiltin"
                    placeholder="套用模板时自动填入的一句话核心目标..."
                    class="w-full px-2.5 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px] leading-relaxed focus:outline-none focus:border-[#1476ff]"
                  />
                </div>
                <div>
                  <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                    预设背景引导 / 核查提示 (Default Background)
                  </label>
                  <textarea
                    v-model="formBackground"
                    rows="3"
                    :disabled="isReadOnlyBuiltin"
                    placeholder="套用模板时自动填入或拼接在会话上下文下方的背景填写引导..."
                    class="w-full px-2.5 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px] leading-relaxed focus:outline-none focus:border-[#1476ff]"
                  />
                </div>
              </section>

              <!-- 3. Default Criteria Checklist -->
              <section class="space-y-2 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
                <div class="flex items-center justify-between">
                  <label class="text-[12px] font-medium text-slate-700 dark:text-slate-300">
                    预设验收标准清单（汇总节点将逐条评估满足度与证据缺口）
                  </label>
                  <button
                    v-if="!isReadOnlyBuiltin"
                    type="button"
                    class="inline-flex items-center gap-1 text-[12px] text-[#1476ff] hover:underline"
                    @click="addCriterion"
                  >
                    <Plus class="w-3.5 h-3.5" />
                    新增标准
                  </button>
                </div>
                <div class="space-y-1.5">
                  <div
                    v-for="(item, idx) in formCriteria"
                    :key="idx"
                    class="flex items-center gap-2"
                  >
                    <span class="w-7 text-right text-[11.5px] font-mono text-slate-400 shrink-0 tabular-nums">
                      {{ item.id || `c${idx + 1}` }}
                    </span>
                    <input
                      v-model="item.title"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="填写可核验的具体验收标准..."
                      class="flex-1 h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                    />
                    <button
                      v-if="!isReadOnlyBuiltin"
                      type="button"
                      :disabled="formCriteria.length <= 1"
                      class="w-7 h-7 rounded flex items-center justify-center text-slate-400 hover:text-rose-500 disabled:opacity-30"
                      @click="removeCriterion(idx)"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </section>

              <!-- 4. Default Scope & Constraints -->
              <section class="space-y-2.5 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
                <div class="text-[12px] font-medium text-slate-700 dark:text-slate-300">
                  预设调查范围与操作约束
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  <div>
                    <label class="block text-[11px] text-slate-500 mb-1">
                      默认时间窗
                    </label>
                    <input
                      v-model="formTimeWindow"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="近 24 小时"
                      class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px]"
                    />
                  </div>
                  <div>
                    <label class="block text-[11px] text-slate-500 mb-1">
                      默认租户 / 环境
                    </label>
                    <input
                      v-model="formTenant"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="default"
                      class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px]"
                    />
                  </div>
                  <div>
                    <label class="block text-[11px] text-slate-500 mb-1">
                      默认核查对象（选填，逗号分隔）
                    </label>
                    <input
                      v-model="formTargetsInput"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="留空则从告警或会话提取"
                      class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px]"
                    />
                  </div>
                </div>
                <div>
                  <label class="block text-[11px] text-slate-500 mb-1">
                    默认操作约束备注（写入 Agent 执行指令）
                  </label>
                  <input
                    v-model="formConstraintsNote"
                    type="text"
                    :disabled="isReadOnlyBuiltin"
                    placeholder="可选：补充该模板场景下的默认操作边界要求"
                    class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px]"
                  />
                </div>
              </section>

              <!-- 5. Default Multi-Agent Role Assignment -->
              <section class="space-y-3 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
                <div class="flex items-center justify-between">
                  <span class="text-[12px] font-medium text-slate-700 dark:text-slate-300">
                    预设智能体协作分工（并行 Worker → 核验 → 汇总）
                  </span>
                  <button
                    v-if="!isReadOnlyBuiltin && formWorkers.length < 4"
                    type="button"
                    class="inline-flex items-center gap-1 text-[12px] text-[#1476ff] hover:underline"
                    @click="addWorker"
                  >
                    <Plus class="w-3.5 h-3.5" />
                    增加并行 Worker
                  </button>
                </div>

                <div class="space-y-2">
                  <div
                    v-for="(w, idx) in formWorkers"
                    :key="idx"
                    class="grid grid-cols-12 gap-2 items-center"
                  >
                    <select
                      v-model="w.profile"
                      :disabled="isReadOnlyBuiltin"
                      class="col-span-5 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px]"
                    >
                      <option
                        v-for="p in enabledProfiles"
                        :key="p.name"
                        :value="p.name"
                      >
                        {{ p.display_name }} ({{ p.name }})
                      </option>
                      <option
                        v-if="!enabledProfiles.some((p) => p.name === w.profile)"
                        :value="w.profile"
                      >
                        {{ w.profile }}
                      </option>
                    </select>
                    <input
                      v-model="w.title"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="该 Worker 负责查证的子任务方向"
                      :class="[
                        isReadOnlyBuiltin ? 'col-span-7' : 'col-span-6',
                        'h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px]',
                      ]"
                    />
                    <button
                      v-if="!isReadOnlyBuiltin"
                      type="button"
                      :disabled="formWorkers.length <= 1"
                      class="col-span-1 h-8 flex items-center justify-center text-slate-400 hover:text-rose-500 disabled:opacity-30"
                      @click="removeWorker(idx)"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-1">
                  <div>
                    <label class="block text-[11px] text-slate-500 mb-1">
                      默认核验节点 (Verifier)
                    </label>
                    <select
                      v-model="formVerifier"
                      :disabled="isReadOnlyBuiltin"
                      class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px]"
                    >
                      <option
                        v-for="p in enabledProfiles"
                        :key="p.name"
                        :value="p.name"
                      >
                        {{ p.display_name }}
                      </option>
                      <option
                        v-if="!enabledProfiles.some((p) => p.name === formVerifier)"
                        :value="formVerifier"
                      >
                        {{ formVerifier }}
                      </option>
                    </select>
                  </div>
                  <div>
                    <label class="block text-[11px] text-slate-500 mb-1">
                      默认汇总节点 (Synthesizer)
                    </label>
                    <select
                      v-model="formSynthesizer"
                      :disabled="isReadOnlyBuiltin"
                      class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px]"
                    >
                      <option
                        v-for="p in enabledProfiles"
                        :key="p.name"
                        :value="p.name"
                      >
                        {{ p.display_name }}
                      </option>
                      <option
                        v-if="!enabledProfiles.some((p) => p.name === formSynthesizer)"
                        :value="formSynthesizer"
                      >
                        {{ formSynthesizer }}
                      </option>
                    </select>
                  </div>
                  <div>
                    <label class="block text-[11px] text-slate-500 mb-1">
                      默认超时时间（秒）
                    </label>
                    <input
                      v-model.number="formTimeoutSec"
                      type="number"
                      :disabled="isReadOnlyBuiltin"
                      min="60"
                      max="3600"
                      step="60"
                      class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12.5px] tabular-nums"
                    />
                  </div>
                </div>
              </section>

              <!-- 6. Template Variables -->
              <section class="space-y-2 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
                <div class="flex items-center justify-between">
                  <span class="text-[12px] font-medium text-slate-700 dark:text-slate-300">
                    预设占位变量 (<code v-pre class="font-mono">{{var}}</code>，供同步 API 与定时调度传参)
                  </span>
                  <button
                    v-if="!isReadOnlyBuiltin"
                    type="button"
                    class="inline-flex items-center gap-1 text-[12px] text-[#1476ff] hover:underline"
                    @click="addTemplateVar"
                  >
                    <Plus class="w-3.5 h-3.5" />
                    新增变量
                  </button>
                </div>
                <div v-if="formVariables.length === 0" class="text-[12px] text-slate-400">
                  暂无预设变量（可在目标或背景描述中使用 <code v-pre class="font-mono">{{var_name}}</code> 并在此声明）。
                </div>
                <div v-else class="space-y-1.5">
                  <div
                    v-for="(v, idx) in formVariables"
                    :key="idx"
                    class="grid grid-cols-12 gap-2 items-center"
                  >
                    <input
                      v-model="v.key"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="key"
                      class="col-span-3 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px] font-mono"
                    />
                    <input
                      v-model="v.label"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="变量标签"
                      class="col-span-3 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px]"
                    />
                    <input
                      v-model="v.default_value"
                      type="text"
                      :disabled="isReadOnlyBuiltin"
                      placeholder="默认值（选填）"
                      class="col-span-3 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] disabled:bg-slate-50 dark:disabled:bg-[#151821] text-[12px]"
                    />
                    <label class="col-span-2 inline-flex items-center gap-1 text-[11.5px] text-slate-600 dark:text-slate-300">
                      <input v-model="v.required" type="checkbox" :disabled="isReadOnlyBuiltin" />
                      <span>必填</span>
                    </label>
                    <button
                      v-if="!isReadOnlyBuiltin"
                      type="button"
                      class="col-span-1 h-8 flex items-center justify-center text-slate-400 hover:text-rose-500"
                      @click="removeTemplateVar(idx)"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </section>
            </div>

            <!-- Editor Footer -->
            <div
              class="h-14 shrink-0 px-5 border-t border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] flex items-center justify-between gap-3"
            >
              <div>
                <button
                  v-if="!isCreatingNew && activeTemplate && !activeTemplate.is_builtin"
                  type="button"
                  :disabled="deleting || saving"
                  class="h-8 px-3 rounded-md border border-rose-200 dark:border-rose-900/60 text-[12px] text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/30 inline-flex items-center gap-1.5"
                  @click="handleDelete"
                >
                  <Loader2 v-if="deleting" class="w-3.5 h-3.5 animate-spin" />
                  <Trash2 v-else class="w-3.5 h-3.5" />
                  <span>删除此模板</span>
                </button>
              </div>

              <div class="flex items-center gap-2">
                <button
                  type="button"
                  class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#222733]"
                  @click="emit('close')"
                >
                  关闭
                </button>
                <button
                  v-if="!isReadOnlyBuiltin"
                  type="button"
                  :disabled="saving"
                  class="h-8 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64db] disabled:opacity-50 text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 transition-colors"
                  @click="handleSave"
                >
                  <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" />
                  <span>{{ isCreatingNew ? '创建模板' : '保存模板修改' }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
