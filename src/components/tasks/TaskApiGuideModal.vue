<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  AlertTriangle,
  Check,
  Code2,
  Copy,
  Loader2,
  Play,
  Terminal,
  X,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  SingleTaskTemplateItem,
  SwarmTemplateItem,
  TemplateVariableDef,
} from '../../types';

const props = defineProps<{
  open: boolean;
  mode: 'single' | 'swarm';
  singleTemplates?: SingleTaskTemplateItem[];
  swarmTemplates?: SwarmTemplateItem[];
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'executed'): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const activeTab = ref<'docs' | 'try'>('docs');
const selectedTemplateId = ref<string>('');
const varValues = ref<Record<string, string>>({});
const copiedKey = ref<string>('');

const running = ref(false);
const runError = ref('');
const runElapsedMs = ref<number | null>(null);
const runResultJson = ref<string>('');

const endpointPath = computed(() =>
  props.mode === 'single' ? '/api/v1/single-tasks/execute' : '/api/v1/swarms/execute'
);

const availableTemplates = computed<Array<SingleTaskTemplateItem | SwarmTemplateItem>>(() =>
  props.mode === 'single'
    ? props.singleTemplates || []
    : props.swarmTemplates || []
);

const selectedTemplate = computed(() =>
  availableTemplates.value.find((t) => t.id === selectedTemplateId.value) ||
  availableTemplates.value[0] ||
  null
);

const templateVars = computed<TemplateVariableDef[]>(
  () => selectedTemplate.value?.variables || []
);

function syncVarsFromTemplate(tpl: SingleTaskTemplateItem | SwarmTemplateItem | null) {
  if (!tpl) {
    varValues.value = {};
    return;
  }
  const next: Record<string, string> = {};
  for (const v of tpl.variables || []) {
    if (v.key === 'event_name' && !v.default_value) {
      next[v.key] = '生产主机异常外连可疑 C2 告警';
    } else if (v.key === 'event_id' && !v.default_value) {
      next[v.key] = 'INC-2026-0418';
    } else {
      next[v.key] = v.default_value || '';
    }
  }
  varValues.value = next;
}

watch(
  () => [props.open, props.mode],
  () => {
    if (!props.open) return;
    runError.value = '';
    runResultJson.value = '';
    runElapsedMs.value = null;
    const preferred =
      props.mode === 'single'
        ? availableTemplates.value.find((t) => t.id === 'tpl-single-incident-triage')
        : availableTemplates.value.find((t) => t.id === 'tpl-incident-triage');
    const first = preferred || availableTemplates.value[0] || null;
    selectedTemplateId.value = first?.id || '';
    syncVarsFromTemplate(first);
  },
  { immediate: true }
);

function handleSelectTemplate(id: string) {
  selectedTemplateId.value = id;
  const tpl = availableTemplates.value.find((t) => t.id === id) || null;
  syncVarsFromTemplate(tpl);
}

const templateRequestExample = computed(() => {
  const tplId =
    selectedTemplate.value?.id ||
    (props.mode === 'single' ? 'tpl-single-incident-triage' : 'tpl-incident-triage');
  const varsPayload: Record<string, string> = {};
  if (templateVars.value.length > 0) {
    for (const v of templateVars.value) {
      const val = (varValues.value[v.key] || v.default_value || '').trim();
      if (val) varsPayload[v.key] = val;
    }
  }
  if (Object.keys(varsPayload).length === 0) {
    varsPayload.event_name = '生产主机异常外连可疑 C2 告警';
    varsPayload.event_id = 'INC-2026-0418';
  }
  return JSON.stringify(
    {
      template_id: tplId,
      variables: varsPayload,
      timeout_sec: props.mode === 'single' ? 600 : 1800,
    },
    null,
    2
  );
});

const directRequestExample = computed(() => {
  if (props.mode === 'single') {
    return JSON.stringify(
      {
        agent: 'incident-triage',
        title: '高危外联单次研判',
        goal: '排查 10.20.4.18 在近 24 小时内的异常外联与关联账号活动',
        boundaries: '仅执行只读日志检索，禁止隔离主机或修改防火墙规则',
        acceptance_criteria: [
          { id: 'c1', title: '确认关联外联目的 IP 与触发进程' },
          { id: 'c2', title: '给出明确威胁定性与处置建议' },
        ],
        timeout_sec: 600,
      },
      null,
      2
    );
  }
  return JSON.stringify(
    {
      title: '多智能体事件研判协作',
      goal: '研判事件 INC-2026-0418 是否涉及真实账号/主机失陷并给出证据链',
      background: '告警触发源：EDR 检测到可疑外联脚本执行',
      criteria: [
        { id: 'c1', title: '核对身份登录与 MFA 记录' },
        { id: 'c2', title: '核查终端进程树与隔离策略' },
      ],
      workers: [
        { profile: 'incident-triage', title: '身份与告警时间线核查' },
        { profile: 'sec-product-ops', title: '终端与安全策略核查' },
      ],
      verifier: 'biz-consult',
      synthesizer: 'incident-triage',
      timeout_sec: 1800,
    },
    null,
    2
  );
});

const curlSnippet = computed(
  () =>
    `curl -sS -X POST "http://<HOST>:3000${endpointPath.value}" \\\n` +
    `  -H "Content-Type: application/json" \\\n` +
    `  -H "Authorization: Bearer <YOUR_TOKEN>" \\\n` +
    `  -d '${templateRequestExample.value.replace(/\n/g, ' ').replace(/\s+/g, ' ')}'`
);

async function copyText(key: string, value: string) {
  try {
    await navigator.clipboard.writeText(value);
    copiedKey.value = key;
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = '';
    }, 1800);
    emit('toast', '已复制到剪贴板', 'success');
  } catch {
    emit('toast', '复制失败，请手动选取内容', 'warn');
  }
}

async function handleRunTry() {
  runError.value = '';
  runResultJson.value = '';
  runElapsedMs.value = null;

  const tpl = selectedTemplate.value;
  if (!tpl) {
    runError.value = '暂无可用模板，请先创建任务模板。';
    return;
  }

  const cleanedVars: Record<string, string> = {};
  for (const [k, v] of Object.entries(varValues.value)) {
    const s = (v || '').trim();
    if (s) cleanedVars[k] = s;
  }

  running.value = true;
  const startedAt = performance.now();
  try {
    if (props.mode === 'single') {
      const res = await platformApi.executeSingleTaskSync({
        template_id: tpl.id,
        variables: cleanedVars,
        timeout_sec: tpl.default_timeout_sec || 600,
      });
      runElapsedMs.value = Math.round(performance.now() - startedAt);
      runResultJson.value = JSON.stringify(res, null, 2);
    } else {
      const res = await platformApi.executeSwarmSync({
        template_id: tpl.id,
        variables: cleanedVars,
        timeout_sec: tpl.default_timeout_sec || 1800,
      });
      runElapsedMs.value = Math.round(performance.now() - startedAt);
      runResultJson.value = JSON.stringify(res, null, 2);
    }
    emit('executed');
    emit('toast', '同步 API 调用已完成', 'success');
  } catch (err) {
    runElapsedMs.value = Math.round(performance.now() - startedAt);
    runError.value = err instanceof Error ? err.message : '同步 API 调用失败';
  } finally {
    running.value = false;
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
        class="w-full max-w-[880px] max-h-[86vh] rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] flex flex-col overflow-hidden"
      >
        <!-- Header -->
        <div
          class="h-14 shrink-0 px-5 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-4"
        >
          <div class="min-w-0">
            <h2 class="text-[15px] font-semibold text-slate-900 dark:text-slate-100 truncate">
              {{ mode === 'single' ? '单次任务同步 API 调用指南' : '协作任务同步 API 调用指南' }}
            </h2>
            <p class="text-[12px] text-slate-500 dark:text-slate-400 truncate">
              同步阻塞返回执行结果 · 默认并发上限 3（超额 FIFO 排队）· 默认超时
              {{ mode === 'single' ? '600s' : '1800s' }}
            </p>
          </div>
          <button
            type="button"
            class="w-8 h-8 rounded-md flex items-center justify-center text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
            aria-label="关闭 API 指南"
            @click="emit('close')"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <!-- Tabs -->
        <div
          class="shrink-0 px-5 py-2.5 border-b border-slate-200 dark:border-[#2a2f3c] bg-slate-50/60 dark:bg-[#14171f] flex items-center justify-between gap-3"
        >
          <div class="flex items-center gap-1 p-0.5 rounded-md bg-slate-100 dark:bg-[#20242e]">
            <button
              type="button"
              :class="[
                'h-7 px-3 rounded text-[12px] font-medium inline-flex items-center gap-1.5 transition-colors whitespace-nowrap',
                activeTab === 'docs'
                  ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-500 hover:text-slate-800 dark:hover:text-slate-200',
              ]"
              @click="activeTab = 'docs'"
            >
              <Code2 class="w-3.5 h-3.5" />
              <span>接口契约与示例</span>
            </button>
            <button
              type="button"
              :class="[
                'h-7 px-3 rounded text-[12px] font-medium inline-flex items-center gap-1.5 transition-colors whitespace-nowrap',
                activeTab === 'try'
                  ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-500 hover:text-slate-800 dark:hover:text-slate-200',
              ]"
              @click="activeTab = 'try'"
            >
              <Terminal class="w-3.5 h-3.5" />
              <span>在线同步试调</span>
            </button>
          </div>

          <div class="text-[12px] font-mono text-slate-600 dark:text-slate-300 truncate">
            POST {{ endpointPath }}
          </div>
        </div>

        <!-- Body -->
        <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
          <template v-if="activeTab === 'docs'">
            <!-- Summary Spec -->
            <div
              class="grid grid-cols-1 sm:grid-cols-3 gap-3 p-3.5 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] text-[12px]"
            >
              <div>
                <div class="text-slate-400 text-[11px]">同步端点</div>
                <div class="font-mono font-medium text-slate-800 dark:text-slate-200 mt-0.5">
                  POST {{ endpointPath }}
                </div>
              </div>
              <div>
                <div class="text-slate-400 text-[11px]">并发与排队</div>
                <div class="text-slate-800 dark:text-slate-200 mt-0.5 tabular-nums">
                  并发上限 3（超额 FIFO 自动排队等待）
                </div>
              </div>
              <div>
                <div class="text-slate-400 text-[11px]">默认超时与变量</div>
                <div class="text-slate-800 dark:text-slate-200 mt-0.5 tabular-nums">
                  默认 {{ mode === 'single' ? '600s' : '1800s' }} · 模板支持只传 variables
                </div>
              </div>
            </div>

            <!-- Template Variable Call Example -->
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <span class="text-[12.5px] font-medium text-slate-800 dark:text-slate-200">
                  方式一：选择任务模板并传递预设变量（推荐，如「事件研判」仅需传 event_name 或 event_id）
                </span>
                <button
                  type="button"
                  class="h-7 px-2.5 rounded border border-slate-200 dark:border-[#323846] text-[11.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1 whitespace-nowrap"
                  @click="copyText('tpl', templateRequestExample)"
                >
                  <Check v-if="copiedKey === 'tpl'" class="w-3 h-3 text-emerald-500" />
                  <Copy v-else class="w-3 h-3" />
                  <span>复制 JSON</span>
                </button>
              </div>
              <pre
                class="p-3 rounded-lg bg-slate-900 dark:bg-[#0d1016] text-slate-100 text-[12px] font-mono overflow-x-auto leading-relaxed"
              >{{ templateRequestExample }}</pre>
            </div>

            <!-- Direct Payload Example -->
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <span class="text-[12.5px] font-medium text-slate-800 dark:text-slate-200">
                  方式二：不绑定模板，直接传入完整任务参数
                </span>
                <button
                  type="button"
                  class="h-7 px-2.5 rounded border border-slate-200 dark:border-[#323846] text-[11.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1 whitespace-nowrap"
                  @click="copyText('direct', directRequestExample)"
                >
                  <Check v-if="copiedKey === 'direct'" class="w-3 h-3 text-emerald-500" />
                  <Copy v-else class="w-3 h-3" />
                  <span>复制 JSON</span>
                </button>
              </div>
              <pre
                class="p-3 rounded-lg bg-slate-900 dark:bg-[#0d1016] text-slate-100 text-[12px] font-mono overflow-x-auto leading-relaxed"
              >{{ directRequestExample }}</pre>
            </div>

            <!-- Curl Snippet -->
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <span class="text-[12.5px] font-medium text-slate-800 dark:text-slate-200">
                  cURL 调用示例
                </span>
                <button
                  type="button"
                  class="h-7 px-2.5 rounded border border-slate-200 dark:border-[#323846] text-[11.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1 whitespace-nowrap"
                  @click="copyText('curl', curlSnippet)"
                >
                  <Check v-if="copiedKey === 'curl'" class="w-3 h-3 text-emerald-500" />
                  <Copy v-else class="w-3 h-3" />
                  <span>复制 cURL</span>
                </button>
              </div>
              <pre
                class="p-3 rounded-lg bg-slate-900 dark:bg-[#0d1016] text-slate-100 text-[12px] font-mono overflow-x-auto leading-relaxed"
              >{{ curlSnippet }}</pre>
            </div>
          </template>

          <!-- Interactive Live Sync Tester -->
          <template v-else>
            <div class="space-y-3">
              <div>
                <label class="block text-[12px] font-medium text-slate-700 dark:text-slate-300 mb-1">
                  选择任务模板
                </label>
                <select
                  :value="selectedTemplateId"
                  class="w-full h-9 px-3 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px]"
                  @change="handleSelectTemplate(($event.target as HTMLSelectElement).value)"
                >
                  <option
                    v-for="tpl in availableTemplates"
                    :key="tpl.id"
                    :value="tpl.id"
                  >
                    {{ tpl.name }} ({{ tpl.id }})
                  </option>
                </select>
              </div>

              <div
                v-if="templateVars.length > 0"
                class="p-3.5 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] space-y-2.5"
              >
                <div class="text-[12px] font-medium text-slate-700 dark:text-slate-200">
                  传入预设变量（{{ selectedTemplate?.id?.includes('incident-triage') ? '事件名称或事件编号至少填一项即可触发完整流程' : '按模板变量填写' }}）
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div v-for="v in templateVars" :key="v.key">
                    <label class="block text-[11.5px] text-slate-600 dark:text-slate-300 mb-1">
                      {{ v.label }}
                      <span class="font-mono text-slate-400 ml-1">{{ v.key }}</span>
                      <span v-if="v.required" class="text-rose-500 ml-0.5">*</span>
                    </label>
                    <input
                      v-model="varValues[v.key]"
                      type="text"
                      :placeholder="v.placeholder || `请输入 ${v.key}`"
                      class="w-full h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
                    />
                  </div>
                </div>
              </div>

              <div class="flex items-center justify-between gap-3">
                <div class="text-[12px] text-slate-500 tabular-nums">
                  调用将同步等待执行完成并直接返回结果 JSON
                  <span v-if="runElapsedMs !== null" class="ml-2 text-slate-700 dark:text-slate-200 font-medium">
                    · 本次耗时 {{ runElapsedMs }} ms
                  </span>
                </div>
                <button
                  type="button"
                  :disabled="running || !selectedTemplate"
                  class="h-8 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64db] disabled:opacity-50 text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
                  @click="handleRunTry"
                >
                  <Loader2 v-if="running" class="w-3.5 h-3.5 animate-spin" />
                  <Play v-else class="w-3.5 h-3.5" />
                  <span>{{ running ? '同步执行等待中...' : '发起同步调用' }}</span>
                </button>
              </div>

              <div
                v-if="runError"
                class="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/60 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-start gap-2"
              >
                <AlertTriangle class="w-4 h-4 shrink-0 mt-0.5" />
                <span>{{ runError }}</span>
              </div>

              <div v-if="runResultJson" class="space-y-1.5">
                <div class="flex items-center justify-between">
                  <span class="text-[12px] font-medium text-emerald-700 dark:text-emerald-400">
                    同步响应结果
                  </span>
                  <button
                    type="button"
                    class="text-[11.5px] text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
                    @click="copyText('res', runResultJson)"
                  >
                    复制响应 JSON
                  </button>
                </div>
                <pre
                  class="max-h-72 p-3 rounded-lg bg-slate-900 dark:bg-[#0d1016] text-slate-100 text-[12px] font-mono overflow-auto leading-relaxed"
                >{{ runResultJson }}</pre>
              </div>
            </div>
          </template>
        </div>

        <!-- Footer -->
        <div
          class="h-12 shrink-0 px-5 border-t border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] flex items-center justify-end"
        >
          <button
            type="button"
            class="h-8 px-3.5 rounded-md border border-slate-200 dark:border-[#323846] text-[12.5px] text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-[#222733]"
            @click="emit('close')"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
