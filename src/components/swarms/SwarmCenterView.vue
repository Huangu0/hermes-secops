<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import {
  AlertTriangle,
  Archive,
  ChevronLeft,
  ChevronRight,
  Code2,
  FileText,
  Loader2,
  Network,
  Plus,
  RefreshCw,
  Search,
} from 'lucide-vue-next';
import { platformApi } from '../../api/endpoints';
import type {
  PendingSwarmLaunch,
  ProfileItem,
  SwarmDetail,
  SwarmListItem,
  SwarmStatus,
  SwarmTemplateItem,
} from '../../types';
import SwarmCreateDrawer from './SwarmCreateDrawer.vue';
import SwarmDetailView from './SwarmDetailView.vue';
import SwarmTemplateManagerModal from './SwarmTemplateManagerModal.vue';
import TaskApiGuideModal from '../tasks/TaskApiGuideModal.vue';

const props = defineProps<{
  canManage: boolean;
  pendingLaunch?: PendingSwarmLaunch | null;
}>();

const emit = defineEmits<{
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
  (e: 'consumed-launch'): void;
}>();

// Preserved list state when switching between list and detail
const viewTab = ref<'active' | 'archived'>('active');
const statusFilter = ref<string>('');
const searchQuery = ref<string>('');
const page = ref<number>(1);
const pageSize = 20;

const items = ref<SwarmListItem[]>([]);
const total = ref<number>(0);
const loading = ref<boolean>(true);
const loadError = ref<string>('');

const profiles = ref<ProfileItem[]>([]);
const templates = ref<SwarmTemplateItem[]>([]);
const activeSwarmId = ref<string | null>(null);
const drawerOpen = ref<boolean>(false);
const drawerLaunch = ref<PendingSwarmLaunch | null>(null);
const templateModalOpen = ref<boolean>(false);
const templateModalInitialId = ref<string | null>(null);
const apiModalOpen = ref<boolean>(false);

let searchDebounce: number | null = null;
let listPollTimer: number | null = null;

function statusLabel(item: SwarmListItem): string {
  switch (item.status) {
    case 'queued':
      return '排队中';
    case 'running':
      return item.running_workers > 0
        ? `运行中 · ${item.running_workers} 节点`
        : '运行中';
    case 'completed':
      return '已完成';
    case 'failed':
      return '执行失败';
    case 'cancelled':
      return '已取消';
    case 'archived':
      return '已归档';
    default:
      return item.status;
  }
}

function statusDotClass(status: SwarmStatus): string {
  switch (status) {
    case 'completed':
      return 'bg-emerald-500';
    case 'running':
      return 'bg-[#1476ff]';
    case 'queued':
      return 'bg-amber-500';
    case 'failed':
      return 'bg-rose-500';
    default:
      return 'bg-slate-400';
  }
}

function formatShortTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

async function loadProfilesIfAllowed() {
  try {
    const res = await platformApi.listProfiles();
    profiles.value = res.items;
  } catch {
    // Fallback to enabled agents list if profiles endpoint is restricted
    try {
      const ag = await platformApi.listEnabledAgents();
      profiles.value = ag.items.map((a) => ({
        name: a.name,
        display_name: a.display_name,
        description: a.description,
        enabled: true,
        tier: a.tier,
        task_concurrency_limit: 3,
        model: a.model,
        provider_id: '',
        reasoning_effort: 'Medium',
        agents_md: '',
        soul_md: '',
        enabled_toolsets: [],
        shared_skills: [],
        synced_shared_skills: [],
        last_skill_sync_at: null,
        profile_skills: [],
        bound_kb_ids: a.bound_kb_ids,
        mcp_servers: [],
        runtime: {
          status: a.runtime_status,
          pid: null,
          active_sessions: 0,
          active_tasks: 0,
          memory_rss_mb: 0,
          last_active_at: '',
          pending_config_change: false,
        },
      }));
    } catch {
      profiles.value = [];
    }
  }
}

async function loadTemplates() {
  try {
    const res = await platformApi.listSwarmTemplates();
    templates.value = res.items;
  } catch {
    templates.value = [];
  }
}

function missionTypeLabel(missionType: string): string {
  const matched = templates.value.find((t) => t.mission_type === missionType);
  if (matched) return matched.category || matched.label;
  switch (missionType) {
    case 'incident_triage':
      return '事件研判';
    case 'policy_tuning':
      return '策略核查';
    case 'compliance_review':
      return '合规联审';
    case 'threat_hunting':
      return '威胁狩猎';
    default:
      return '事件研判';
  }
}

function openTemplateManager(initialId?: string) {
  templateModalInitialId.value = initialId || null;
  templateModalOpen.value = true;
}

function handleUseTemplateFromModal(tpl: SwarmTemplateItem) {
  templateModalOpen.value = false;
  openCreateDrawer({
    action: 'create',
    templateId: tpl.id,
  });
}

async function fetchList(silent = false) {
  if (!silent) {
    loading.value = true;
    loadError.value = '';
  }
  try {
    const res = await platformApi.listSwarms({
      view: viewTab.value,
      q: searchQuery.value.trim() || undefined,
      status: viewTab.value === 'active' ? statusFilter.value || undefined : undefined,
      page: page.value,
      page_size: pageSize,
    });
    items.value = res.items;
    total.value = res.total;
  } catch (err) {
    if (!silent) {
      loadError.value =
        err instanceof Error ? err.message : '加载协作任务列表失败';
    }
  } finally {
    if (!silent) loading.value = false;
  }
}

function handleTabChange(nextTab: 'active' | 'archived') {
  if (viewTab.value === nextTab) return;
  viewTab.value = nextTab;
  statusFilter.value = '';
  page.value = 1;
  fetchList();
}

function openCreateDrawer(launch?: PendingSwarmLaunch | null) {
  drawerLaunch.value = launch || null;
  drawerOpen.value = true;
}

function handleSwarmCreated(created: SwarmDetail) {
  drawerOpen.value = false;
  drawerLaunch.value = null;
  activeSwarmId.value = created.id;
  fetchList(true);
}

function handleContinueSwarm(parent: SwarmDetail) {
  openCreateDrawer({
    action: 'create',
    parentSwarmId: parent.id,
    sourceType: parent.source_type,
    sourceId: parent.source_id || undefined,
    sourceUrl: parent.source_url || undefined,
  });
}

function consumePendingLaunch(launch: PendingSwarmLaunch | null | undefined) {
  if (!launch) return;
  if (launch.action === 'detail' && launch.swarmId) {
    activeSwarmId.value = launch.swarmId;
  } else if (launch.action === 'create') {
    drawerLaunch.value = launch;
    drawerOpen.value = true;
  }
  emit('consumed-launch');
}

watch(
  () => props.pendingLaunch,
  (val) => {
    consumePendingLaunch(val);
  },
  { immediate: true }
);

watch(searchQuery, () => {
  if (searchDebounce !== null) window.clearTimeout(searchDebounce);
  searchDebounce = window.setTimeout(() => {
    page.value = 1;
    fetchList();
  }, 260);
});

watch(statusFilter, () => {
  page.value = 1;
  fetchList();
});

onMounted(() => {
  loadProfilesIfAllowed();
  loadTemplates();
  fetchList();
  listPollTimer = window.setInterval(() => {
    if (
      !activeSwarmId.value &&
      items.value.some((i) => i.status === 'queued' || i.status === 'running')
    ) {
      fetchList(true);
    }
  }, 5000);
});

onUnmounted(() => {
  if (searchDebounce !== null) window.clearTimeout(searchDebounce);
  if (listPollTimer !== null) window.clearInterval(listPollTimer);
});
</script>

<template>
  <div class="flex-1 min-w-0 min-h-0 flex flex-col bg-[#f5f7fb] dark:bg-[#111318]">
    <!-- Detail View -->
    <SwarmDetailView
      v-if="activeSwarmId"
      :swarm-id="activeSwarmId"
      :can-manage="canManage"
      @back="
        activeSwarmId = null;
        fetchList(true);
      "
      @open-swarm="(id) => (activeSwarmId = id)"
      @continue-swarm="handleContinueSwarm"
      @toast="(msg, type) => emit('toast', msg, type)"
    />

    <!-- List View -->
    <template v-else>
      <!-- Top Header -->
      <div
        class="shrink-0 px-6 py-4 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-3"
      >
        <div>
          <h1 class="text-[16px] font-semibold text-slate-900 dark:text-slate-100">
            协作任务中心
          </h1>
          <p class="text-[12px] text-slate-500 dark:text-slate-400 mt-0.5">
            面向复杂告警的多智能体协作研判工作台 · 并行查证、交叉核验与逐条证据验收
          </p>
        </div>

        <div class="flex items-center gap-2">
          <button
            type="button"
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-600 dark:text-slate-300 inline-flex items-center gap-1 whitespace-nowrap"
            @click="fetchList(false)"
          >
            <RefreshCw class="w-3.5 h-3.5" />
            <span>刷新</span>
          </button>
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 whitespace-nowrap"
            @click="apiModalOpen = true"
          >
            <Code2 class="w-3.5 h-3.5 text-[#1476ff]" />
            <span>API 调用</span>
          </button>
          <button
            v-if="canManage"
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 whitespace-nowrap"
            @click="openTemplateManager()"
          >
            <FileText class="w-3.5 h-3.5 text-[#1476ff]" />
            <span>任务模板</span>
            <span class="text-[11px] text-slate-400 font-mono tabular-nums">
              {{ templates.length }}
            </span>
          </button>
          <button
            v-if="canManage"
            type="button"
            class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64db] text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 transition-colors whitespace-nowrap"
            @click="openCreateDrawer()"
          >
            <Plus class="w-4 h-4" />
            <span>新建协作任务</span>
          </button>
        </div>
      </div>

      <!-- Filter Bar -->
      <div
        class="shrink-0 px-6 py-3 bg-white/70 dark:bg-[#151820] border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-3"
      >
        <div class="flex items-center gap-1 p-0.5 rounded-md bg-slate-100 dark:bg-[#20242e]">
          <button
            type="button"
            :class="[
              'h-7 px-3 rounded text-[12px] font-medium transition-colors',
              viewTab === 'active'
                ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-xs'
                : 'text-slate-500 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="handleTabChange('active')"
          >
            当前任务
          </button>
          <button
            type="button"
            :class="[
              'h-7 px-3 rounded text-[12px] font-medium inline-flex items-center gap-1 transition-colors',
              viewTab === 'archived'
                ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-xs'
                : 'text-slate-500 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="handleTabChange('archived')"
          >
            <Archive class="w-3.5 h-3.5" />
            <span>已归档</span>
          </button>
        </div>

        <div class="flex items-center gap-2.5 flex-1 sm:flex-initial justify-end">
          <select
            v-if="viewTab === 'active'"
            v-model="statusFilter"
            class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12px] text-slate-700 dark:text-slate-200"
          >
            <option value="">全部状态</option>
            <option value="queued">排队中</option>
            <option value="running">运行中</option>
            <option value="completed">已完成</option>
            <option value="failed">执行失败</option>
            <option value="cancelled">已取消</option>
          </select>

          <div class="relative w-full sm:w-64">
            <Search
              class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
            />
            <input
              v-model="searchQuery"
              type="text"
              placeholder="搜索任务名、目标或告警/IP..."
              class="w-full h-8 pl-8 pr-3 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#12151c] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
            />
          </div>
        </div>
      </div>

      <!-- Table Content -->
      <div class="flex-1 min-h-0 overflow-y-auto px-6 py-4">
        <div
          v-if="loadError"
          class="mb-4 p-3.5 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/60 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-center justify-between gap-3"
        >
          <span class="inline-flex items-center gap-2">
            <AlertTriangle class="w-4 h-4 shrink-0" />
            <span>{{ loadError }}</span>
          </span>
          <button
            type="button"
            class="text-[12px] font-medium underline"
            @click="fetchList(false)"
          >
            重试
          </button>
        </div>

        <div
          class="rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] overflow-hidden"
        >
          <div
            v-if="loading && items.length === 0"
            class="py-16 flex items-center justify-center gap-2 text-[13px] text-slate-500"
          >
            <Loader2 class="w-4 h-4 animate-spin text-[#1476ff]" />
            <span>正在加载协作任务列表...</span>
          </div>

          <div
            v-else-if="items.length === 0"
            class="py-16 px-6 text-center space-y-2.5"
          >
            <Network class="w-8 h-8 text-slate-300 dark:text-slate-600 mx-auto" />
            <div class="text-[14px] font-medium text-slate-700 dark:text-slate-200">
              {{ viewTab === 'archived' ? '暂无已归档协作任务' : '暂无协作任务' }}
            </div>
            <p class="text-[12.5px] text-slate-500 max-w-md mx-auto">
              {{
                viewTab === 'archived'
                  ? '已完成、失败或取消的任务归档后会出现在此处，历史执行记录始终完整保留。'
                  : '当单智能体对话难以覆盖跨日志源核查时，可发起多智能体协作任务并行查证与交叉核验。'
              }}
            </p>
            <button
              v-if="viewTab === 'active' && canManage"
              type="button"
              class="mt-1 h-8 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64db] text-white text-[12.5px] font-medium inline-flex items-center gap-1.5"
              @click="openCreateDrawer()"
            >
              <Plus class="w-4 h-4" />
              <span>新建协作任务</span>
            </button>
          </div>

          <div v-else class="overflow-x-auto">
            <table class="w-full text-left border-collapse">
              <thead>
                <tr
                  class="border-b border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] text-[11.5px] text-slate-500"
                >
                  <th class="py-2.5 px-4 font-medium">任务名称</th>
                  <th class="py-2.5 px-4 font-medium">关联对象</th>
                  <th class="py-2.5 px-4 font-medium w-24">类型</th>
                  <th class="py-2.5 px-4 font-medium w-36">状态</th>
                  <th class="py-2.5 px-4 font-medium w-36">验收进度</th>
                  <th class="py-2.5 px-4 font-medium w-36 text-right">最近活动</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-100 dark:divide-[#242936] text-[12.5px]">
                <tr
                  v-for="item in items"
                  :key="item.id"
                  class="hover:bg-slate-50/90 dark:hover:bg-[#1e222d] cursor-pointer transition-colors"
                  @click="activeSwarmId = item.id"
                >
                  <td class="py-3 px-4 max-w-[320px]">
                    <div class="font-medium text-slate-900 dark:text-slate-100 truncate">
                      {{ item.title }}
                    </div>
                    <div class="text-[11px] text-slate-400 font-mono truncate mt-0.5">
                      {{ item.id }}
                    </div>
                  </td>
                  <td class="py-3 px-4 font-mono text-[11.5px] text-slate-600 dark:text-slate-300">
                    <span v-if="item.related_objects.length === 0" class="text-slate-400">—</span>
                    <span v-else>
                      {{ item.related_objects.slice(0, 2).join(' · ') }}
                      <span
                        v-if="item.related_objects.length > 2"
                        class="text-slate-400"
                      >
                        +{{ item.related_objects.length - 2 }}
                      </span>
                    </span>
                  </td>
                  <td class="py-3 px-4 text-slate-600 dark:text-slate-300">
                    {{ missionTypeLabel(item.mission_type) }}
                  </td>
                  <td class="py-3 px-4">
                    <span class="inline-flex items-center gap-1.5 text-slate-700 dark:text-slate-200">
                      <span
                        :class="['w-1.5 h-1.5 rounded-full shrink-0', statusDotClass(item.status)]"
                      />
                      <span>{{ statusLabel(item) }}</span>
                    </span>
                  </td>
                  <td class="py-3 px-4 tabular-nums text-slate-700 dark:text-slate-200">
                    <span>
                      {{ item.criteria_progress.satisfied }} / {{ item.criteria_progress.total }}
                    </span>
                    <span
                      v-if="item.criteria_progress.insufficient > 0"
                      class="text-[11px] text-amber-600 dark:text-amber-400 ml-1"
                    >
                      ({{ item.criteria_progress.insufficient }} 缺口)
                    </span>
                  </td>
                  <td class="py-3 px-4 text-right text-[12px] text-slate-500 tabular-nums">
                    {{ formatShortTime(item.last_activity_at) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- Pagination -->
          <div
            v-if="total > pageSize"
            class="px-4 py-2.5 border-t border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between text-[12px] text-slate-500"
          >
            <span class="tabular-nums">共 {{ total }} 条</span>
            <div class="flex items-center gap-1.5">
              <button
                type="button"
                :disabled="page <= 1"
                class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] disabled:opacity-40"
                @click="
                  page -= 1;
                  fetchList();
                "
              >
                <ChevronLeft class="w-3.5 h-3.5" />
              </button>
              <span class="px-2 tabular-nums">第 {{ page }} 页</span>
              <button
                type="button"
                :disabled="page * pageSize >= total"
                class="h-7 px-2 rounded border border-slate-200 dark:border-[#323846] disabled:opacity-40"
                @click="
                  page += 1;
                  fetchList();
                "
              >
                <ChevronRight class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- Create Drawer -->
    <SwarmCreateDrawer
      :open="drawerOpen"
      :launch="drawerLaunch"
      :profiles="profiles"
      :templates="templates"
      @close="
        drawerOpen = false;
        drawerLaunch = null;
      "
      @created="handleSwarmCreated"
      @open-templates="(tplId) => openTemplateManager(tplId)"
      @templates-updated="(items) => (templates = items)"
      @toast="(msg, type) => emit('toast', msg, type)"
    />

    <!-- Template Manager Modal -->
    <SwarmTemplateManagerModal
      :open="templateModalOpen"
      :templates="templates"
      :profiles="profiles"
      :initial-template-id="templateModalInitialId"
      @close="templateModalOpen = false"
      @updated="(items) => (templates = items)"
      @use-template="handleUseTemplateFromModal"
      @toast="(msg, type) => emit('toast', msg, type)"
    />

    <!-- Sync API Guide Modal -->
    <TaskApiGuideModal
      :open="apiModalOpen"
      mode="swarm"
      :swarm-templates="templates"
      @close="apiModalOpen = false"
      @executed="fetchList(true)"
      @toast="(msg, type) => emit('toast', msg, type)"
    />
  </div>
</template>
