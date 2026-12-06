<script setup lang="ts">
import { onMounted, ref } from 'vue';
import {
  AlertTriangle,
  CalendarClock,
  Edit3,
  ExternalLink,
  History,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Trash2,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  PlaybookItem,
  ProfileItem,
  ScheduledTaskItem,
  ScheduleRunItem,
  SingleTaskTemplateItem,
  SwarmTemplateItem,
} from '../../types';
import ScheduledTaskDrawer from './ScheduledTaskDrawer.vue';

const emit = defineEmits<{
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
  (e: 'open-target', targetType: 'single' | 'swarm' | 'playbook', targetId: string): void;
}>();

const schedules = ref<ScheduledTaskItem[]>([]);
const profiles = ref<ProfileItem[]>([]);
const singleTemplates = ref<SingleTaskTemplateItem[]>([]);
const swarmTemplates = ref<SwarmTemplateItem[]>([]);
const playbooks = ref<PlaybookItem[]>([]);
const loading = ref(true);
const loadError = ref('');

const drawerOpen = ref(false);
const editingSchedule = ref<ScheduledTaskItem | null>(null);
const triggeringId = ref<string | null>(null);
const selectedHistorySchedule = ref<ScheduledTaskItem | null>(null);
const scheduleRuns = ref<ScheduleRunItem[]>([]);
const loadingRuns = ref(false);

function targetTypeLabel(t: string): string {
  if (t === 'playbook') return 'SOAR 剧本';
  return t === 'swarm' ? '协作任务' : '单次任务';
}

function sourceModeLabel(item: ScheduledTaskItem): string {
  if (item.target_type === 'playbook') {
    return `剧本绑定 (${item.template_id || '—'})`;
  }
  if (item.source_mode === 'template') {
    return `模板绑定 (${item.template_id || '—'})`;
  }
  return '表单自定义';
}

function runStatusLabel(s: string | null | undefined): string {
  switch (s) {
    case 'triggered':
    case 'dispatched':
      return '已派发执行';
    case 'completed':
      return '已完成';
    case 'failed':
      return '触发失败';
    case 'skipped':
    case 'skipped_overlap':
      return '重入跳过';
    default:
      return s || '待触发';
  }
}

async function loadMeta() {
  try {
    const [profRes, stRes, swRes, pbRes] = await Promise.all([
      platformApi.listProfiles().catch(() => ({ items: [] })),
      platformApi.listSingleTaskTemplates().catch(() => ({ items: [] })),
      platformApi.listSwarmTemplates().catch(() => ({ items: [] })),
      platformApi.listPlaybooks().catch(() => ({ items: [] })),
    ]);
    profiles.value = profRes.items;
    singleTemplates.value = stRes.items;
    swarmTemplates.value = swRes.items;
    playbooks.value = pbRes.items;
  } catch {
    // non-fatal
  }
}

async function fetchSchedules(silent = false) {
  if (!silent) {
    loading.value = true;
    loadError.value = '';
  }
  try {
    const res = await platformApi.listScheduledTasks();
    schedules.value = res.items;
    if (selectedHistorySchedule.value) {
      const updated = res.items.find((x) => x.id === selectedHistorySchedule.value?.id);
      if (updated) selectedHistorySchedule.value = updated;
    }
  } catch (err) {
    if (!silent) {
      loadError.value = err instanceof Error ? err.message : '加载定时任务列表失败';
    }
  } finally {
    if (!silent) loading.value = false;
  }
}

async function openHistory(item: ScheduledTaskItem) {
  selectedHistorySchedule.value = item;
  loadingRuns.value = true;
  try {
    const res = await platformApi.listScheduledTaskRuns(item.id, 30);
    scheduleRuns.value = res.items;
  } catch (err) {
    scheduleRuns.value = [];
    emit('toast', err instanceof Error ? err.message : '加载触发记录失败', 'warn');
  } finally {
    loadingRuns.value = false;
  }
}

async function handleToggleEnabled(item: ScheduledTaskItem) {
  try {
    const res = await platformApi.updateScheduledTask(item.id, {
      enabled: !item.enabled,
    });
    schedules.value = schedules.value.map((s) =>
      s.id === item.id ? res.schedule : s
    );
    emit(
      'toast',
      res.schedule.enabled
        ? `已启用定时任务「${item.name}」`
        : `已暂停定时任务「${item.name}」`,
      'info'
    );
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '更新状态失败', 'warn');
  }
}

async function handleTriggerNow(item: ScheduledTaskItem) {
  triggeringId.value = item.id;
  try {
    const res = await platformApi.triggerScheduledTask(item.id);
    schedules.value = schedules.value.map((s) =>
      s.id === item.id ? res.schedule : s
    );
    emit(
      'toast',
      res.run.status === 'skipped_overlap'
        ? `任务「${item.name}」仍在运行中，按策略跳过本次重入`
        : `已立即触发「${item.name}」`,
      res.run.status === 'failed' ? 'warn' : 'success'
    );
    if (selectedHistorySchedule.value?.id === item.id) {
      await openHistory(res.schedule);
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '立即触发失败', 'warn');
  } finally {
    triggeringId.value = null;
  }
}

async function handleDelete(item: ScheduledTaskItem) {
  try {
    await platformApi.deleteScheduledTask(item.id);
    schedules.value = schedules.value.filter((s) => s.id !== item.id);
    if (selectedHistorySchedule.value?.id === item.id) {
      selectedHistorySchedule.value = null;
      scheduleRuns.value = [];
    }
    emit('toast', `已删除定时任务「${item.name}」`, 'info');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '删除定时任务失败', 'warn');
  }
}

function handleCreateNew() {
  editingSchedule.value = null;
  drawerOpen.value = true;
}

function handleEdit(item: ScheduledTaskItem) {
  editingSchedule.value = item;
  drawerOpen.value = true;
}

function handleSaved(saved: ScheduledTaskItem) {
  drawerOpen.value = false;
  const exists = schedules.value.some((s) => s.id === saved.id);
  schedules.value = exists
    ? schedules.value.map((s) => (s.id === saved.id ? saved : s))
    : [saved, ...schedules.value];
}

onMounted(() => {
  loadMeta();
  fetchSchedules(false);
});
</script>

<template>
  <div class="flex-1 min-w-0 min-h-0 flex flex-col bg-[#f5f7fb] dark:bg-[#111318]">
    <!-- Top Header (No API docs/buttons per requirement) -->
    <div
      class="shrink-0 px-6 py-4 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-3"
    >
      <div>
        <h1 class="text-[16px] font-semibold text-slate-900 dark:text-slate-100">
          定时任务中心
        </h1>
        <p class="text-[12px] text-slate-500 dark:text-slate-400 mt-0.5">
          基于单次任务或协作任务的定时调度编排 · 支持绑定模板变量、时间宏与表单自定义（控制台管理，不对外暴露 API）
        </p>
      </div>

      <div class="flex items-center gap-2">
        <button
          type="button"
          class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-600 dark:text-slate-300 inline-flex items-center gap-1 whitespace-nowrap"
          @click="fetchSchedules(false)"
        >
          <RefreshCw class="w-3.5 h-3.5" />
          <span>刷新</span>
        </button>
        <button
          type="button"
          class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64db] text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 transition-colors whitespace-nowrap"
          @click="handleCreateNew"
        >
          <Plus class="w-4 h-4" />
          <span>新建定时任务</span>
        </button>
      </div>
    </div>

    <!-- Error Banner -->
    <div
      v-if="loadError"
      class="mx-6 mt-4 p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/60 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-center justify-between"
    >
      <span class="inline-flex items-center gap-2">
        <AlertTriangle class="w-4 h-4 shrink-0" />
        <span>{{ loadError }}</span>
      </span>
      <button type="button" class="underline text-[12px]" @click="fetchSchedules(false)">
        重试
      </button>
    </div>

    <!-- Body -->
    <div class="flex-1 min-h-0 px-6 py-4 flex flex-col lg:flex-row gap-4 overflow-hidden">
      <!-- Schedule List Table -->
      <div
        class="flex-1 min-w-0 min-h-0 rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] flex flex-col overflow-hidden"
      >
        <div
          v-if="loading && schedules.length === 0"
          class="py-16 flex items-center justify-center gap-2 text-[13px] text-slate-500"
        >
          <Loader2 class="w-4 h-4 animate-spin text-[#1476ff]" />
          <span>正在加载定时任务列表...</span>
        </div>

        <div
          v-else-if="schedules.length === 0"
          class="py-16 px-6 text-center space-y-2.5"
        >
          <CalendarClock class="w-8 h-8 text-slate-300 dark:text-slate-600 mx-auto" />
          <div class="text-[14px] font-medium text-slate-700 dark:text-slate-200">
            暂无定时任务
          </div>
          <p class="text-[12.5px] text-slate-500 max-w-md mx-auto">
            可将常用的单次策略巡检或定期跨智能体安全核查配置为定时任务，支持时间宏变量与重入防重。
          </p>
          <button
            type="button"
            class="mt-1 h-8 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64db] text-white text-[12.5px] font-medium inline-flex items-center gap-1.5"
            @click="handleCreateNew"
          >
            <Plus class="w-4 h-4" />
            <span>新建定时任务</span>
          </button>
        </div>

        <div v-else class="flex-1 min-h-0 overflow-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr
                class="border-b border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] text-[11.5px] text-slate-500"
              >
                <th class="py-2.5 px-4 font-medium">任务名称</th>
                <th class="py-2.5 px-3 font-medium">目标 / 来源</th>
                <th class="py-2.5 px-3 font-medium">Cron 与下次触发</th>
                <th class="py-2.5 px-3 font-medium">最近触发</th>
                <th class="py-2.5 px-3 font-medium w-20">启用</th>
                <th class="py-2.5 px-4 font-medium text-right w-48">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-100 dark:divide-[#242936] text-[12.5px]">
              <tr
                v-for="item in schedules"
                :key="item.id"
                :class="[
                  'transition-colors',
                  selectedHistorySchedule?.id === item.id
                    ? 'bg-[#1476ff]/5 dark:bg-[#1476ff]/10'
                    : 'hover:bg-slate-50/80 dark:hover:bg-[#1e222d]',
                ]"
              >
                <td class="py-3 px-4 max-w-[240px]">
                  <div class="font-medium text-slate-900 dark:text-slate-100 truncate">
                    {{ item.name }}
                  </div>
                  <div class="text-[11px] text-slate-400 truncate mt-0.5">
                    {{ item.description || item.id }}
                  </div>
                </td>
                <td class="py-3 px-3">
                  <div class="text-slate-800 dark:text-slate-200 font-medium">
                    {{ targetTypeLabel(item.target_type) }} · {{ item.timeout_sec }}s
                  </div>
                  <div class="text-[11px] text-slate-500 font-mono truncate max-w-[200px]">
                    {{ sourceModeLabel(item) }}
                  </div>
                </td>
                <td class="py-3 px-3 tabular-nums">
                  <div class="font-mono text-slate-800 dark:text-slate-200">
                    {{ item.cron_expr }}
                  </div>
                  <div class="text-[11px] text-slate-500 mt-0.5">
                    {{ item.enabled ? (item.next_run_at || '计算中') : '已暂停' }}
                  </div>
                </td>
                <td class="py-3 px-3 tabular-nums">
                  <div class="text-slate-700 dark:text-slate-200">
                    {{ runStatusLabel(item.last_run_status) }}
                  </div>
                  <div class="text-[11px] text-slate-400">
                    {{ item.last_run_at || '尚未触发' }}
                  </div>
                </td>
                <td class="py-3 px-3">
                  <button
                    type="button"
                    :class="[
                      'h-6 px-2 rounded text-[11px] font-medium border transition-colors whitespace-nowrap',
                      item.enabled
                        ? 'border-emerald-300 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300'
                        : 'border-slate-200 dark:border-[#323846] text-slate-500',
                    ]"
                    @click="handleToggleEnabled(item)"
                  >
                    {{ item.enabled ? '已启用' : '已暂停' }}
                  </button>
                </td>
                <td class="py-3 px-4 text-right">
                  <div class="inline-flex items-center justify-end gap-1">
                    <button
                      type="button"
                      :disabled="triggeringId === item.id"
                      class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-100 dark:hover:bg-[#222733] text-[11.5px] text-[#1476ff] inline-flex items-center gap-1 whitespace-nowrap"
                      title="立即触发一次"
                      @click="handleTriggerNow(item)"
                    >
                      <Loader2 v-if="triggeringId === item.id" class="w-3 h-3 animate-spin" />
                      <Play v-else class="w-3 h-3" />
                      <span>立即触发</span>
                    </button>
                    <button
                      type="button"
                      class="w-7 h-7 rounded flex items-center justify-center text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
                      title="触发历史"
                      @click="openHistory(item)"
                    >
                      <History class="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      class="w-7 h-7 rounded flex items-center justify-center text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
                      title="编辑"
                      @click="handleEdit(item)"
                    >
                      <Edit3 class="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      class="w-7 h-7 rounded flex items-center justify-center text-slate-400 hover:text-rose-500"
                      title="删除"
                      @click="handleDelete(item)"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Right Trigger History Panel (shown when selected) -->
      <div
        v-if="selectedHistorySchedule"
        class="w-full lg:w-[340px] shrink-0 rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] flex flex-col min-h-0 overflow-hidden"
      >
        <div
          class="h-11 shrink-0 px-4 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-2"
        >
          <div class="min-w-0">
            <div class="text-[12.5px] font-semibold text-slate-900 dark:text-slate-100 truncate">
              触发历史 · {{ selectedHistorySchedule.name }}
            </div>
          </div>
          <button
            type="button"
            class="text-[11.5px] text-slate-400 hover:text-slate-600 shrink-0"
            @click="selectedHistorySchedule = null"
          >
            收起
          </button>
        </div>

        <div class="flex-1 min-h-0 overflow-y-auto divide-y divide-slate-100 dark:divide-[#242936]">
          <div
            v-if="loadingRuns"
            class="py-10 flex items-center justify-center gap-2 text-[12px] text-slate-500"
          >
            <Loader2 class="w-4 h-4 animate-spin text-[#1476ff]" />
            <span>加载历史记录...</span>
          </div>
          <div
            v-else-if="scheduleRuns.length === 0"
            class="py-10 px-4 text-center text-[12px] text-slate-400"
          >
            暂无触发记录，可点击「立即触发」执行一次验证。
          </div>
          <div
            v-for="run in scheduleRuns"
            :key="run.id"
            class="px-4 py-3 text-[12px] space-y-1"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="font-medium text-slate-800 dark:text-slate-100">
                {{ runStatusLabel(run.status) }}
              </span>
              <span class="text-[11px] font-mono text-slate-400">
                {{ run.trigger_mode === 'manual' ? '手动触发' : 'Cron 自动' }}
              </span>
            </div>
            <div class="text-[11px] text-slate-500 tabular-nums">
              {{ run.triggered_at }}
            </div>
            <div v-if="run.error_message" class="text-[11.5px] text-rose-600 dark:text-rose-400">
              {{ run.error_message }}
            </div>
            <button
              v-if="run.target_id"
              type="button"
              class="inline-flex items-center gap-1 text-[11.5px] font-mono text-[#1476ff] hover:underline mt-0.5"
              @click="
                emit(
                  'open-target',
                  run.target_type === 'playbook'
                    ? 'playbook'
                    : run.target_type === 'swarm'
                      ? 'swarm'
                      : 'single',
                  run.target_id
                )
              "
            >
              <span>查看目标任务 {{ run.target_id }}</span>
              <ExternalLink class="w-3 h-3" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Create/Edit Drawer -->
    <ScheduledTaskDrawer
      :open="drawerOpen"
      :editing-schedule="editingSchedule"
      :profiles="profiles"
      :single-templates="singleTemplates"
      :swarm-templates="swarmTemplates"
      :playbooks="playbooks"
      @close="drawerOpen = false"
      @saved="handleSaved"
      @toast="(msg, type) => emit('toast', msg, type)"
    />
  </div>
</template>
