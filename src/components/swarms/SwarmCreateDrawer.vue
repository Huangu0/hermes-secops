<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  AlertTriangle,
  Link2,
  Loader2,
  Plus,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  PendingSwarmLaunch,
  ProfileItem,
  SwarmDetail,
  SwarmPrefillPayload,
} from '../../types';

const props = defineProps<{
  open: boolean;
  launch?: PendingSwarmLaunch | null;
  profiles: ProfileItem[];
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'created', swarm: SwarmDetail): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const loadingPrefill = ref(false);
const submitting = ref(false);
const formError = ref('');

const title = ref('');
const missionType = ref('incident_triage');
const goal = ref('');
const background = ref('');
const sourceType = ref('manual');
const sourceId = ref('');
const sourceUrl = ref('');
const parentSwarmIds = ref<string[]>([]);

const tenant = ref('default');
const targetsInput = ref('');
const timeWindow = ref('近 24 小时');
const constraintsNote = ref('');

const criteria = ref<Array<{ id: string; title: string }>>([
  { id: 'c1', title: '核对身份系统中的登录与 MFA 记录' },
  { id: 'c2', title: '对照终端或 VPN 记录确认涉及的设备与账号' },
  { id: 'c3', title: '给出结论、原始证据引用与未确认事项' },
]);

const workers = ref<Array<{ profile: string; title: string }>>([
  { profile: 'incident-triage', title: '身份与告警时间线核查' },
  { profile: 'sec-product-ops', title: '终端与安全策略核查' },
]);
const verifier = ref('biz-consult');
const synthesizer = ref('incident-triage');
const timeoutSec = ref(900);

const enabledProfiles = computed(() =>
  props.profiles.filter((p) => p.enabled)
);

const selectedProfileSet = computed(() => {
  const names = new Set<string>();
  for (const w of workers.value) {
    if (w.profile) names.add(w.profile);
  }
  if (verifier.value) names.add(verifier.value);
  if (synthesizer.value) names.add(synthesizer.value);
  return props.profiles.filter((p) => names.has(p.name));
});

function hasWriteToolset(p: ProfileItem): boolean {
  return p.enabled_toolsets.some((t) =>
    ['terminal', 'execute_code'].includes(t)
  );
}

function applyPrefill(data: SwarmPrefillPayload) {
  title.value = data.title || '';
  missionType.value = data.template?.mission_type || 'incident_triage';
  goal.value = data.goal || '';
  background.value = data.background || '';
  sourceType.value = data.source_type || 'manual';
  sourceId.value = data.source_id || '';
  sourceUrl.value = data.source_url || '';
  parentSwarmIds.value = [...(data.parent_swarm_ids || [])];

  tenant.value = data.scope?.tenant || 'default';
  targetsInput.value = (
    data.scope?.targets?.length ? data.scope.targets : data.related_objects || []
  ).join(', ');
  timeWindow.value = data.scope?.time_window || '近 24 小时';
  constraintsNote.value = data.scope?.constraints_note || '';

  criteria.value =
    data.criteria && data.criteria.length > 0
      ? data.criteria.map((c, idx) => ({
          id: c.id || `c${idx + 1}`,
          title: c.title || '',
        }))
      : [
          { id: 'c1', title: '核对身份系统中的登录与 MFA 记录' },
          { id: 'c2', title: '对照终端或 VPN 记录确认涉及的设备与账号' },
          { id: 'c3', title: '给出结论、原始证据引用与未确认事项' },
        ];

  const tpl = data.template;
  if (tpl?.default_workers?.length) {
    workers.value = tpl.default_workers.map((w) => ({
      profile: w.profile,
      title: w.title,
    }));
  }
  if (tpl?.default_verifier) verifier.value = tpl.default_verifier;
  if (tpl?.default_synthesizer) synthesizer.value = tpl.default_synthesizer;
  if (tpl?.default_timeout_sec) timeoutSec.value = tpl.default_timeout_sec;

  // Apply explicit client-side launch overrides (e.g. from ChatWorkspace handoff)
  if (props.launch?.title && !title.value) {
    title.value = props.launch.title;
  }
  if (props.launch?.background && !background.value) {
    background.value = props.launch.background;
  }
}

async function initDrawer() {
  formError.value = '';
  loadingPrefill.value = true;
  try {
    const prefill = await platformApi.getSwarmPrefill({
      source_type: props.launch?.sourceType,
      source_id: props.launch?.sourceId,
      source_url: props.launch?.sourceUrl,
      parent_swarm_id: props.launch?.parentSwarmId,
    });
    applyPrefill(prefill);
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : '加载任务模板预填失败';
  } finally {
    loadingPrefill.value = false;
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      initDrawer();
    }
  }
);

function clearSourceReference() {
  sourceType.value = 'manual';
  sourceId.value = '';
  sourceUrl.value = '';
  parentSwarmIds.value = [];
}

function addCriterion() {
  const nextIdx = criteria.value.length + 1;
  criteria.value.push({ id: `c${nextIdx}`, title: '' });
}

function removeCriterion(index: number) {
  if (criteria.value.length <= 1) return;
  criteria.value.splice(index, 1);
}

function addWorker() {
  if (workers.value.length >= 4) return;
  const fallback =
    enabledProfiles.value[workers.value.length % Math.max(enabledProfiles.value.length, 1)]
      ?.name || 'incident-triage';
  workers.value.push({
    profile: fallback,
    title: `并行核查子任务 ${workers.value.length + 1}`,
  });
}

function removeWorker(index: number) {
  if (workers.value.length <= 1) return;
  workers.value.splice(index, 1);
}

async function handleSubmit() {
  formError.value = '';
  const trimmedGoal = goal.value.trim();
  if (!trimmedGoal) {
    formError.value = '请填写一句话目标，明确本次协作任务需要回答的核心问题。';
    return;
  }

  const cleanedCriteria = criteria.value
    .map((c, idx) => ({
      id: (c.id || `c${idx + 1}`).trim(),
      title: c.title.trim(),
    }))
    .filter((c) => c.title.length > 0);
  if (cleanedCriteria.length === 0) {
    formError.value = '请至少保留一条有效的验收标准。';
    return;
  }

  const cleanedWorkers = workers.value
    .map((w, idx) => ({
      profile: w.profile.trim(),
      title: w.title.trim() || `并行核查子任务 ${idx + 1}`,
    }))
    .filter((w) => w.profile.length > 0);
  if (cleanedWorkers.length === 0) {
    formError.value = '请至少配置一个并行 Worker 智能体。';
    return;
  }

  const parsedTargets = targetsInput.value
    .split(/[,，\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);

  submitting.value = true;
  try {
    const res = await platformApi.createSwarm({
      title: title.value.trim(),
      mission_type: missionType.value,
      goal: trimmedGoal,
      background: background.value.trim(),
      source_type: sourceType.value || 'manual',
      source_id: sourceId.value.trim() || null,
      source_url: sourceUrl.value.trim() || null,
      related_objects: parsedTargets,
      parent_swarm_ids: parentSwarmIds.value,
      scope: {
        tenant: tenant.value.trim() || 'default',
        targets: parsedTargets,
        time_window: timeWindow.value.trim() || '近 24 小时',
        constraints_note: constraintsNote.value.trim(),
      },
      criteria: cleanedCriteria,
      workers: cleanedWorkers,
      verifier: verifier.value,
      synthesizer: synthesizer.value,
      timeout_sec: Math.max(60, Math.min(3600, Number(timeoutSec.value) || 900)),
      idempotency_key: `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    });
    emit('toast', '协作任务已创建并进入原生看板调度', 'success');
    emit('created', res.swarm);
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : '创建协作任务失败，请稍后重试';
  } finally {
    submitting.value = false;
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
        class="w-full max-w-[620px] h-full bg-white dark:bg-[#181b22] border-l border-slate-200 dark:border-[#2a2f3c] flex flex-col shadow-xl"
      >
        <!-- Drawer Header -->
        <div
          class="h-14 shrink-0 px-5 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-3"
        >
          <div class="min-w-0">
            <h2 class="text-[15px] font-semibold text-slate-900 dark:text-slate-100 truncate">
              新建多智能体协作任务
            </h2>
            <p class="text-[11.5px] text-slate-500 dark:text-slate-400">
              Hermes 原生 Kanban Swarm · 并行查证 → 交叉核验 → 结构化汇总
            </p>
          </div>
          <button
            type="button"
            class="w-8 h-8 rounded-md flex items-center justify-center text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
            aria-label="关闭抽屉"
            @click="emit('close')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <!-- Drawer Body -->
        <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-5">
          <div
            v-if="loadingPrefill"
            class="py-12 flex items-center justify-center gap-2 text-[13px] text-slate-500"
          >
            <Loader2 class="w-4 h-4 animate-spin text-[#1476ff]" />
            <span>正在加载任务模板与关联上下文...</span>
          </div>

          <template v-else>
            <div
              v-if="formError"
              class="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/60 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-start gap-2"
            >
              <AlertTriangle class="w-4 h-4 shrink-0 mt-0.5" />
              <span>{{ formError }}</span>
            </div>

            <!-- 1. Name & Type -->
            <section class="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div class="sm:col-span-2">
                <label
                  class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1"
                >
                  任务名称（选填，留空将按目标自动生成）
                </label>
                <input
                  v-model="title"
                  type="text"
                  maxlength="100"
                  placeholder="例如：高危外联告警多维度研判"
                  class="w-full h-9 px-3 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[13px] focus:outline-none focus:border-[#1476ff]"
                />
              </div>
              <div>
                <label
                  class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1"
                >
                  任务类型
                </label>
                <div
                  class="h-9 px-3 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171f] text-[13px] text-slate-700 dark:text-slate-300 flex items-center justify-between"
                >
                  <span>事件研判</span>
                  <span class="text-[11px] font-mono text-slate-400">v2.2</span>
                </div>
              </div>
            </section>

            <!-- 2. Background & Source Info -->
            <section class="space-y-2">
              <div class="flex items-center justify-between">
                <label
                  class="text-[12px] font-medium text-slate-700 dark:text-slate-300"
                >
                  背景与来源信息
                </label>
                <button
                  v-if="sourceId || parentSwarmIds.length > 0"
                  type="button"
                  class="text-[11.5px] text-slate-500 hover:text-rose-600 dark:hover:text-rose-400"
                  @click="clearSourceReference"
                >
                  移除关联来源
                </button>
              </div>
              <div
                v-if="sourceId || parentSwarmIds.length > 0"
                class="px-3 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171f] text-[12px] text-slate-600 dark:text-slate-300 flex flex-wrap items-center gap-x-2 gap-y-1"
              >
                <Link2 class="w-3.5 h-3.5 text-[#1476ff] shrink-0" />
                <span v-if="sourceId" class="font-mono">
                  来源：{{ sourceType }} / {{ sourceId }}
                </span>
                <span v-if="parentSwarmIds.length > 0" class="font-mono">
                  继承任务：{{ parentSwarmIds.join(', ') }}
                </span>
              </div>
              <textarea
                v-model="background"
                rows="3"
                placeholder="补充告警摘要、已知 IOC、相关工单或前序调查线索..."
                class="w-full px-3 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] leading-relaxed focus:outline-none focus:border-[#1476ff]"
              />
            </section>

            <!-- 3. One-line Goal -->
            <section>
              <label
                class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1"
              >
                一句话目标 <span class="text-rose-500">*</span>
              </label>
              <textarea
                v-model="goal"
                rows="2"
                placeholder="明确本次多智能体协作要回答的核心问题（例如：研判告警是否涉及真实失陷并确认受影响账号与主机）"
                class="w-full px-3 py-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[13px] leading-relaxed focus:outline-none focus:border-[#1476ff]"
              />
            </section>

            <!-- 4. Editable Criteria List -->
            <section class="space-y-2">
              <div class="flex items-center justify-between">
                <label
                  class="text-[12px] font-medium text-slate-700 dark:text-slate-300"
                >
                  验收标准清单（汇总节点将逐条评估满足度与证据缺口）
                </label>
                <button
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
                  v-for="(item, idx) in criteria"
                  :key="item.id"
                  class="flex items-center gap-2"
                >
                  <span
                    class="w-7 text-right text-[11.5px] font-mono text-slate-400 shrink-0 tabular-nums"
                  >
                    {{ item.id }}
                  </span>
                  <input
                    v-model="item.title"
                    type="text"
                    placeholder="填写可核验的具体验收项..."
                    class="flex-1 h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                  />
                  <button
                    type="button"
                    :disabled="criteria.length <= 1"
                    class="w-7 h-7 rounded flex items-center justify-center text-slate-400 hover:text-rose-500 disabled:opacity-30"
                    title="删除此项"
                    @click="removeCriterion(idx)"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </section>

            <!-- 5. Scope & Constraints vs Actual Profile Tool Permissions -->
            <section class="space-y-3 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
              <div>
                <div class="text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-2">
                  范围与操作要求（写入 Agent 执行指令）
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5 mb-2.5">
                  <div>
                    <label class="block text-[11px] text-slate-500 mb-1">
                      核查对象（逗号分隔主机 / IP / 账号 / 告警号）
                    </label>
                    <input
                      v-model="targetsInput"
                      type="text"
                      placeholder="10.20.4.18, host-fin-03, alice"
                      class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                    />
                  </div>
                  <div class="grid grid-cols-2 gap-2">
                    <div>
                      <label class="block text-[11px] text-slate-500 mb-1">
                        时间窗
                      </label>
                      <input
                        v-model="timeWindow"
                        type="text"
                        placeholder="近 24 小时"
                        class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                      />
                    </div>
                    <div>
                      <label class="block text-[11px] text-slate-500 mb-1">
                        租户 / 环境
                      </label>
                      <input
                        v-model="tenant"
                        type="text"
                        placeholder="default"
                        class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                      />
                    </div>
                  </div>
                </div>
                <input
                  v-model="constraintsNote"
                  type="text"
                  placeholder="可选：补充本次任务备注约束（默认直接沿用所选 Profile 已配置权限）"
                  class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                />
              </div>

              <!-- Inherited Profile tool permissions -->
              <div
                class="p-3 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] space-y-2"
              >
                <div class="flex items-center justify-between gap-2">
                  <span
                    class="inline-flex items-center gap-1.5 text-[12px] font-medium text-slate-700 dark:text-slate-200"
                  >
                    <ShieldCheck class="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" />
                    参与 Profile 已确认权限（直接沿用 Profile 配置）
                  </span>
                  <span class="text-[11px] text-slate-400">同步 Profile</span>
                </div>
                <div
                  v-if="selectedProfileSet.length === 0"
                  class="text-[11.5px] text-slate-500"
                >
                  协作节点将直接使用对应 Profile 中已配置的工具与知识库权限。
                </div>
                <div v-else class="divide-y divide-slate-200/70 dark:divide-[#262b38]">
                  <div
                    v-for="p in selectedProfileSet"
                    :key="p.name"
                    class="py-1.5 first:pt-0 last:pb-0 flex items-center justify-between gap-3 text-[11.5px]"
                  >
                    <div class="min-w-0">
                      <span class="font-medium text-slate-800 dark:text-slate-200">
                        {{ p.display_name }}
                      </span>
                      <span class="text-slate-400 font-mono ml-1.5">
                        {{ p.name }}
                      </span>
                      <div class="text-[11px] text-slate-500 truncate mt-0.5">
                        工具集：{{ p.enabled_toolsets.join(' · ') || '沿用 Profile 默认配置' }}
                        <span v-if="p.bound_kb_ids.length">
                          · 知识库 {{ p.bound_kb_ids.length }} 个
                        </span>
                      </div>
                    </div>
                    <span
                      :class="[
                        'text-[11px] font-medium shrink-0',
                        hasWriteToolset(p)
                          ? 'text-[#1476ff] dark:text-[#6ea8ff]'
                          : 'text-emerald-600 dark:text-emerald-400',
                      ]"
                    >
                      沿用 Profile 权限
                    </span>
                  </div>
                </div>
              </div>
            </section>

            <!-- 6. Role Assignment & Timeout -->
            <section class="space-y-3 pt-1 border-t border-slate-200 dark:border-[#2a2f3c]">
              <div class="flex items-center justify-between">
                <span class="text-[12px] font-medium text-slate-700 dark:text-slate-300">
                  协作分工（并行 Worker → 核验 → 汇总）
                </span>
                <button
                  v-if="workers.length < 4"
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
                  v-for="(w, idx) in workers"
                  :key="idx"
                  class="grid grid-cols-12 gap-2 items-center"
                >
                  <select
                    v-model="w.profile"
                    class="col-span-5 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px]"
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
                    placeholder="该 Worker 负责查证的方向"
                    class="col-span-6 h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px]"
                  />
                  <button
                    type="button"
                    :disabled="workers.length <= 1"
                    class="col-span-1 h-8 flex items-center justify-center text-slate-400 hover:text-rose-500 disabled:opacity-30"
                    title="移除该 Worker"
                    @click="removeWorker(idx)"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-1">
                <div>
                  <label class="block text-[11px] text-slate-500 mb-1">
                    核验节点 (Verifier)
                  </label>
                  <select
                    v-model="verifier"
                    class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px]"
                  >
                    <option
                      v-for="p in enabledProfiles"
                      :key="p.name"
                      :value="p.name"
                    >
                      {{ p.display_name }}
                    </option>
                    <option
                      v-if="!enabledProfiles.some((p) => p.name === verifier)"
                      :value="verifier"
                    >
                      {{ verifier }}
                    </option>
                  </select>
                </div>
                <div>
                  <label class="block text-[11px] text-slate-500 mb-1">
                    汇总节点 (Synthesizer)
                  </label>
                  <select
                    v-model="synthesizer"
                    class="w-full h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px]"
                  >
                    <option
                      v-for="p in enabledProfiles"
                      :key="p.name"
                      :value="p.name"
                    >
                      {{ p.display_name }}
                    </option>
                    <option
                      v-if="!enabledProfiles.some((p) => p.name === synthesizer)"
                      :value="synthesizer"
                    >
                      {{ synthesizer }}
                    </option>
                  </select>
                </div>
                <div>
                  <label class="block text-[11px] text-slate-500 mb-1">
                    超时时间（秒）
                  </label>
                  <input
                    v-model.number="timeoutSec"
                    type="number"
                    min="60"
                    max="3600"
                    step="60"
                    class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] tabular-nums"
                  />
                </div>
              </div>
            </section>
          </template>
        </div>

        <!-- Drawer Footer -->
        <div
          class="h-14 shrink-0 px-5 border-t border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] flex items-center justify-between gap-3"
        >
          <span class="text-[11.5px] text-slate-500">
            提交后将在独立 Kanban 看板中自动派发执行
          </span>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#222733]"
              @click="emit('close')"
            >
              取消
            </button>
            <button
              type="button"
              :disabled="loadingPrefill || submitting"
              class="h-8 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64db] disabled:opacity-50 text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 transition-colors"
              @click="handleSubmit"
            >
              <Loader2 v-if="submitting" class="w-3.5 h-3.5 animate-spin" />
              <span>{{ submitting ? '正在创建...' : '创建并运行' }}</span>
            </button>
          </div>
        </div>
      </aside>
    </div>
  </Teleport>
</template>
