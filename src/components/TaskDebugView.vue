<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Copy,
  Loader2,
  Play,
  RefreshCw,
  Square,
  Terminal,
} from 'lucide-vue-next';
import { platformApi } from '../api/endpoints';
import type { TaskRunItem, WorkbenchAgentItem } from '../types';

const emit = defineEmits<{
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const agents = ref<WorkbenchAgentItem[]>([]);
const tasks = ref<TaskRunItem[]>([]);
const selectedTaskId = ref<string>('');
const submitting = ref(false);

const form = ref({
  agent: 'incident-triage',
  input:
    '研判主机 prod-app-07 外连 185.220.101.42:443 的高危 PowerShell 告警，返回结构化研判结论与建议动作（不执行阻断）',
  outputSchemaText: JSON.stringify(
    {
      type: 'object',
      required: ['verdict', 'confidence', 'iocs', 'suggested_action'],
      properties: {
        verdict: { type: 'string', description: 'malicious | benign | suspicious' },
        confidence: { type: 'number', description: '0-1' },
        iocs: { type: 'array', items: { type: 'string' } },
        suggested_action: { type: 'string' },
      },
    },
    null,
    2
  ),
  idempotency_key: `debug-${Date.now().toString().slice(-6)}`,
  timeout_sec: 600,
});

let pollTimer: ReturnType<typeof setInterval> | null = null;

async function loadAll() {
  try {
    const [agRes, tRes] = await Promise.all([
      platformApi.listEnabledAgents(),
      platformApi.listTasks(),
    ]);
    agents.value = agRes.items;
    tasks.value = tRes.items;
    if (!selectedTaskId.value && tasks.value.length > 0) {
      selectedTaskId.value = tasks.value[0].task_id;
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载任务列表失败', 'warn');
  }
}

async function pollActiveTasks() {
  const active = tasks.value.filter(
    (t) => t.status === 'queued' || t.status === 'running'
  );
  if (active.length === 0) return;
  for (const t of active) {
    try {
      const { task } = await platformApi.getTask(t.task_id);
      tasks.value = tasks.value.map((x) =>
        x.task_id === task.task_id ? task : x
      );
    } catch {
      // ignore single poll failure
    }
  }
}

async function handleSubmit() {
  if (!form.value.input.trim()) {
    emit('toast', '请填写任务输入内容', 'warn');
    return;
  }
  let parsedSchema: Record<string, unknown> = {};
  try {
    parsedSchema = form.value.outputSchemaText.trim()
      ? JSON.parse(form.value.outputSchemaText)
      : {};
  } catch {
    emit('toast', '输出 Schema 需为合法 JSON 格式', 'warn');
    return;
  }

  submitting.value = true;
  try {
    const { task } = await platformApi.submitTask({
      agent: form.value.agent,
      input: form.value.input.trim(),
      output_schema: parsedSchema,
      idempotency_key: form.value.idempotency_key.trim() || undefined,
      timeout_sec: form.value.timeout_sec,
    });
    const exists = tasks.value.some((x) => x.task_id === task.task_id);
    if (exists) {
      tasks.value = tasks.value.map((x) =>
        x.task_id === task.task_id ? task : x
      );
    } else {
      tasks.value = [task, ...tasks.value];
    }
    selectedTaskId.value = task.task_id;
    if (task.deduplicated) {
      emit(
        'toast',
        `命中幂等键 [${task.idempotency_key}]，直接返回既有任务 ${task.task_id}（未重复执行）`,
        'info'
      );
    } else {
      emit(
        'toast',
        task.status === 'queued'
          ? `任务已进入排队（第 ${task.queue_position} 位）`
          : `任务 ${task.task_id} 已提交执行`,
        'success'
      );
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '提交任务失败', 'warn');
  } finally {
    submitting.value = false;
  }
}

async function handleCancel(taskId: string) {
  try {
    const { task } = await platformApi.cancelTask(taskId);
    tasks.value = tasks.value.map((x) =>
      x.task_id === task.task_id ? task : x
    );
    emit('toast', `已取消任务 ${taskId}（映射 ACP session/cancel）`, 'info');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '取消失败', 'warn');
  }
}

function regenerateKey() {
  form.value.idempotency_key = `debug-${Date.now().toString().slice(-6)}`;
}

function applyPreset(kind: 'normal' | 'schema_err' | 'timeout') {
  regenerateKey();
  if (kind === 'normal') {
    form.value.timeout_sec = 600;
    form.value.input =
      '研判主机 prod-app-07 外连 185.220.101.42:443 的高危 PowerShell 告警，输出 verdict/confidence/iocs/suggested_action。';
  } else if (kind === 'schema_err') {
    form.value.timeout_sec = 600;
    form.value.input =
      '[simulate_schema_error] 测试结构化输出不符合约定 output_schema 时的 SCHEMA_PARSE_FAILED 错误回传';
  } else {
    form.value.timeout_sec = 5;
    form.value.input =
      '[simulate_timeout] 测试超过任务总超时阈值并自动 cancel 时的 EXECUTION_TIMEOUT 错误回传';
  }
}

onMounted(() => {
  loadAll();
  pollTimer = setInterval(pollActiveTasks, 1000);
});

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer);
});
</script>

<template>
  <div class="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden bg-[#f5f7fb] dark:bg-[#111318]">
    <div
      class="px-6 py-4 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-3 shrink-0"
    >
      <div>
        <h1 class="text-[16px] font-semibold">
          单次任务调试入口（v1.2 阶段 4 · 剧本调用前验）
        </h1>
        <p class="text-[12.5px] text-slate-500 dark:text-slate-400 mt-0.5">
          复用目标 Profile 的 ACP 进程开一次性临时会话，验证幂等键防重、单 Agent 并发排队、取消与结构化 JSON Schema 回传（不进入用户会话列表）。
        </p>
      </div>
      <button
        type="button"
        class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] inline-flex items-center gap-1"
        @click="loadAll"
      >
        <RefreshCw class="w-3.5 h-3.5" />
        刷新记录
      </button>
    </div>

    <div class="flex-1 min-h-0 flex flex-col lg:flex-row overflow-hidden">
      <!-- Left: Submit Task Form -->
      <div
        class="w-full lg:w-[440px] shrink-0 bg-white dark:bg-[#181b22] border-r border-slate-200 dark:border-[#2a2f3c] p-5 overflow-y-auto space-y-4 text-[13px]"
      >
        <div class="flex items-center gap-1.5 flex-wrap">
          <span class="text-[12px] text-slate-500">快捷验证场景：</span>
          <button
            type="button"
            class="px-2 py-0.5 rounded text-[11.5px] bg-slate-100 dark:bg-[#232836] hover:bg-slate-200"
            @click="applyPreset('normal')"
          >
            标准告警研判
          </button>
          <button
            type="button"
            class="px-2 py-0.5 rounded text-[11.5px] bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
            @click="applyPreset('schema_err')"
          >
            模拟 Schema 失败
          </button>
          <button
            type="button"
            class="px-2 py-0.5 rounded text-[11.5px] bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300"
            @click="applyPreset('timeout')"
          >
            模拟超时
          </button>
        </div>

        <div>
          <label class="block text-[12px] font-medium mb-1">目标 Agent（Profile）</label>
          <select
            v-model="form.agent"
            class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
          >
            <option v-for="ag in agents" :key="ag.name" :value="ag.name">
              {{ ag.display_name }} ({{ ag.name }})
            </option>
          </select>
        </div>

        <div>
          <label class="block text-[12px] font-medium mb-1">任务输入文本</label>
          <textarea
            v-model="form.input"
            rows="4"
            class="w-full p-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] text-[12.5px]"
          />
        </div>

        <div>
          <label class="block text-[12px] font-medium mb-1">结构化输出 Schema（JSON）</label>
          <textarea
            v-model="form.outputSchemaText"
            rows="5"
            class="w-full p-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] font-mono text-[12px]"
          />
        </div>

        <div class="grid grid-cols-3 gap-2.5">
          <div class="col-span-2">
            <label class="block text-[12px] font-medium mb-1">
              幂等键（同键不重复执行）
            </label>
            <div class="flex gap-1.5">
              <input
                v-model="form.idempotency_key"
                type="text"
                class="flex-1 min-w-0 h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] font-mono text-[12px]"
              />
              <button
                type="button"
                class="h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] text-[11.5px] hover:bg-slate-50 dark:hover:bg-[#232836]"
                title="生成新幂等键"
                @click="regenerateKey"
              >
                <Copy class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
          <div>
            <label class="block text-[12px] font-medium mb-1">总超时(秒)</label>
            <input
              v-model.number="form.timeout_sec"
              type="number"
              min="10"
              max="1800"
              class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
            />
          </div>
        </div>

        <button
          type="button"
          :disabled="submitting"
          class="w-full h-10 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[13px] font-medium inline-flex items-center justify-center gap-1.5 disabled:opacity-60"
          @click="handleSubmit"
        >
          <Play class="w-4 h-4" />
          {{ submitting ? '正在提交...' : '提交单次任务（POST /api/v1/tasks）' }}
        </button>
      </div>

      <!-- Right: Task Execution List & Structured Result -->
      <div class="flex-1 min-w-0 p-5 overflow-y-auto space-y-3">
        <div
          v-for="t in tasks"
          :key="t.task_id"
          :class="[
            'rounded-xl bg-white dark:bg-[#181b22] border p-4 space-y-3 cursor-pointer transition-colors',
            selectedTaskId === t.task_id
              ? 'border-[#1476ff] ring-1 ring-[#1476ff]/20'
              : 'border-slate-200 dark:border-[#2a2f3c]',
          ]"
          @click="selectedTaskId = t.task_id"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <Terminal class="w-4 h-4 text-[#1476ff]" />
              <span class="font-mono font-semibold text-[13px]">{{ t.task_id }}</span>
              <span class="px-2 py-0.5 rounded bg-slate-100 dark:bg-[#232836] text-[11.5px] font-mono">
                {{ t.agent }}
              </span>
              <span class="text-[11.5px] font-mono text-slate-400">
                idem: {{ t.idempotency_key }}
              </span>
            </div>

            <div class="flex items-center gap-2">
              <span
                :class="[
                  'inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11.5px] font-medium',
                  t.status === 'succeeded'
                    ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
                    : t.status === 'running' || t.status === 'queued'
                      ? 'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
                      : 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300',
                ]"
              >
                <CheckCircle2 v-if="t.status === 'succeeded'" class="w-3.5 h-3.5" />
                <Loader2
                  v-else-if="t.status === 'running'"
                  class="w-3.5 h-3.5 animate-spin"
                />
                <Clock v-else-if="t.status === 'queued'" class="w-3.5 h-3.5" />
                <AlertTriangle v-else class="w-3.5 h-3.5" />
                <span>
                  {{
                    t.status === 'queued'
                      ? `排队中（第 ${t.queue_position} 位）`
                      : t.status
                  }}
                </span>
              </span>

              <button
                v-if="t.status === 'queued' || t.status === 'running'"
                type="button"
                class="h-7 px-2.5 rounded border border-rose-300 text-rose-600 text-[11.5px] inline-flex items-center gap-1 hover:bg-rose-50"
                @click.stop="handleCancel(t.task_id)"
              >
                <Square class="w-3 h-3 fill-current" />
                取消
              </button>
            </div>
          </div>

          <p class="text-[12.5px] text-slate-600 dark:text-slate-300">
            {{ t.input }}
          </p>

          <div
            v-if="t.error_code"
            class="px-3 py-2 rounded-md bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/50 text-[12px] text-rose-700 dark:text-rose-300"
          >
            <strong>[{{ t.error_code }}]</strong> {{ t.error_message }}
          </div>

          <div v-if="t.result_json" class="space-y-1.5">
            <div class="text-[12px] text-slate-500">{{ t.result_text }}</div>
            <pre
              class="p-3 rounded-lg bg-slate-50 dark:bg-[#12151c] border border-slate-200 dark:border-[#2a2f3c] font-mono text-[12px] overflow-x-auto text-slate-800 dark:text-slate-200"
            >{{ JSON.stringify(t.result_json, null, 2) }}</pre>
          </div>

          <div class="text-[11px] text-slate-400 flex items-center justify-between">
            <span>创建：{{ t.created_at }}</span>
            <span v-if="t.finished_at">完成：{{ t.finished_at }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
