<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { TrThemeProvider } from '@opentiny/tiny-robot';
import {
  AlertTriangle,
  BookOpen,
  Bot,
  CheckCircle2,
  CloudUpload,
  Info,
  Layers,
  MessageSquare,
  Moon,
  Network,
  Shield,
  Sliders,
  Sun,
  Terminal,
  Wrench,
} from 'lucide-vue-next';
import { platformApi } from './api/endpoints';
import type {
  PendingSwarmLaunch,
  PlatformMePayload,
  ToastItem,
  ViewId,
} from './types';
import ChatWorkspace from './components/ChatWorkspace.vue';
import SwarmCenterView from './components/swarms/SwarmCenterView.vue';
import AgentsView from './components/AgentsView.vue';
import SkillsLibrary from './components/SkillsLibrary.vue';
import ToolsMcpView from './components/ToolsMcpView.vue';
import KnowledgeMemory from './components/KnowledgeMemory.vue';
import TaskDebugView from './components/TaskDebugView.vue';
import ModelsConfig from './components/ModelsConfig.vue';
import PlanExportModal from './components/PlanExportModal.vue';
import FloatingAssistant from './components/FloatingAssistant.vue';
import { useChatSessionStore } from './stores/chatSessionStore';

const theme = ref<'light' | 'dark'>('light');
const activeView = ref<ViewId>('chat');
const showPlanModal = ref(false);
const me = ref<PlatformMePayload | null>(null);
const toasts = ref<ToastItem[]>([]);
const mainStageRef = ref<HTMLElement | null>(null);

const knowledgeTab = ref<'kb' | 'memory'>('kb');
const knowledgeProfile = ref<string>('incident-triage');
const modelsTab = ref<'providers' | 'runtime' | 'snapshots' | 'audit'>('providers');
const pendingChatProfile = ref<string | null>(null);
const pendingSwarmLaunch = ref<PendingSwarmLaunch | null>(null);

const chatStore = useChatSessionStore();

watch(
  theme,
  (val) => {
    document.documentElement.classList.toggle('dark', val === 'dark');
  },
  { immediate: true }
);

function showToast(
  message: string,
  type: 'info' | 'success' | 'warn' = 'info'
) {
  const id = `toast-${Date.now()}-${Math.random()}`;
  toasts.value = [...toasts.value, { id, message, type }];
  setTimeout(() => {
    toasts.value = toasts.value.filter((t) => t.id !== id);
  }, 3200);
}

async function loadMe() {
  try {
    me.value = await platformApi.getMe();
  } catch (err) {
    showToast(
      err instanceof Error ? err.message : '无法连接平台后端（FastAPI）',
      'warn'
    );
  }
}

onMounted(() => {
  chatStore.setToastHandler(showToast);
  loadMe();
  const params = new URLSearchParams(window.location.search);
  const viewParam = params.get('view');
  if (viewParam === 'swarms') {
    activeView.value = 'swarms';
    const swarmId = params.get('swarm_id');
    const actionParam = params.get('action');
    if (swarmId) {
      pendingSwarmLaunch.value = { action: 'detail', swarmId };
    } else if (actionParam === 'create') {
      pendingSwarmLaunch.value = {
        action: 'create',
        templateId: params.get('template_id') || undefined,
        sourceType: params.get('source_type') || 'manual',
        sourceId: params.get('source_id') || undefined,
        sourceUrl: params.get('source_url') || undefined,
        parentSwarmId: params.get('parent_swarm_id') || undefined,
      };
    }
    window.history.replaceState({}, '', window.location.pathname);
  }
});

const navItems = [
  { id: 'chat' as ViewId, label: '对话', icon: MessageSquare },
  { id: 'swarms' as ViewId, label: '协作任务', icon: Network },
  { id: 'agents' as ViewId, label: '智能体', icon: Bot },
  { id: 'skills' as ViewId, label: '技能库', icon: Layers },
  { id: 'tools' as ViewId, label: '工具库', icon: Wrench },
  { id: 'knowledge' as ViewId, label: '知识库', icon: BookOpen },
  { id: 'tasks' as ViewId, label: '任务调试', icon: Terminal },
  { id: 'models' as ViewId, label: '模型运维', icon: Sliders },
];

const canManageSwarms = computed(() => true);

const visibleNavItems = computed(() => {
  const role = me.value?.user.role;
  if (role === 'readonly') {
    return navItems.filter(
      (item) =>
        item.id === 'chat' ||
        item.id === 'swarms' ||
        item.id === 'knowledge'
    );
  }
  return navItems;
});

function handlePromoteSwarm(launch: PendingSwarmLaunch) {
  pendingSwarmLaunch.value = { ...launch, action: 'create' };
  activeView.value = 'swarms';
}

function handleStartChat(profileName: string) {
  pendingChatProfile.value = profileName;
  activeView.value = 'chat';
}

function handleJumpMemory(profileName: string) {
  knowledgeProfile.value = profileName;
  knowledgeTab.value = 'memory';
  activeView.value = 'knowledge';
}

function handleOpenAudit() {
  if (me.value?.user.role === 'readonly') {
    showToast('当前只读角色无权访问运维审计视图', 'warn');
    return;
  }
  modelsTab.value = 'audit';
  activeView.value = 'models';
}
</script>

<template>
  <TrThemeProvider v-model:color-mode="theme">
    <div
      class="h-screen w-screen flex flex-col overflow-hidden bg-[#f5f7fb] dark:bg-[#111318] text-slate-900 dark:text-slate-100"
    >
      <!-- Top Header -->
      <header
        class="h-[50px] shrink-0 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c] px-4 flex items-center justify-between gap-4 z-20"
      >
        <div class="flex items-center gap-2.5 shrink-0">
          <div
            class="w-7 h-7 rounded-lg bg-[#1476ff] text-white flex items-center justify-center"
          >
            <Shield class="w-4 h-4" />
          </div>
          <span class="font-bold text-[15px] tracking-tight whitespace-nowrap">
            Hermes SecOps 安全运营平台
          </span>
          <span
            class="hidden sm:inline px-2 py-0.5 rounded bg-slate-100 dark:bg-[#232836] text-[11px] font-mono text-slate-600 dark:text-slate-300"
          >
            v1.2 · {{ me?.bridge_mode === 'remote' ? 'Runtime 实机' : 'Bridge Mock' }}
          </span>
        </div>

        <div class="flex items-center gap-3 shrink-0">
          <span
            v-if="me"
            class="hidden lg:inline text-[12px] text-slate-500 dark:text-slate-400"
          >
            {{ me.user.username }} · {{ me.user.role }}
          </span>
          <button
            type="button"
            class="inline-flex items-center gap-1.5 h-8 px-3 rounded-md bg-[#1476ff]/10 hover:bg-[#1476ff]/18 text-[#1476ff] dark:bg-[#3b8bff]/18 dark:text-[#6ea8ff] text-[12.5px] font-medium transition-colors"
            @click="showPlanModal = true"
          >
            <CloudUpload class="w-3.5 h-3.5" />
            <span>v1.2 方案 · Drive</span>
          </button>
          <button
            type="button"
            class="w-8 h-8 rounded-md flex items-center justify-center text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#20242e] transition-colors"
            title="切换亮/暗主题"
            aria-label="切换亮/暗主题"
            @click="theme = theme === 'light' ? 'dark' : 'light'"
          >
            <Moon v-if="theme === 'light'" class="w-4 h-4" />
            <Sun v-else class="w-4 h-4" />
          </button>
        </div>
      </header>

      <!-- Main Body -->
      <div class="flex-1 flex min-h-0 overflow-hidden">
        <!-- Left Navigation Rail -->
        <nav
          aria-label="主功能导航"
          class="w-[72px] shrink-0 bg-[#f8fafd] dark:bg-[#14171d] border-r border-slate-200 dark:border-[#2a2f3c] flex flex-col items-center py-3 px-1.5 gap-1.5 z-10"
        >
          <button
            v-for="item in visibleNavItems"
            :key="item.id"
            type="button"
            :class="[
              'w-[58px] py-2 px-1 rounded-lg flex flex-col items-center gap-1 transition-colors',
              activeView === item.id
                ? 'bg-[#1476ff]/12 text-[#1476ff] dark:bg-[#3b8bff]/18 dark:text-[#5c9eff] font-semibold'
                : 'text-slate-500 dark:text-slate-400 hover:bg-slate-200/60 dark:hover:bg-[#20242e] hover:text-slate-900 dark:hover:text-slate-100',
            ]"
            @click="activeView = item.id"
          >
            <component :is="item.icon" class="w-5 h-5" />
            <span class="text-[11px] whitespace-nowrap">{{ item.label }}</span>
          </button>
        </nav>

        <!-- Lazy Per-Domain View Stage (no monolithic /api/bootstrap) -->
        <main ref="mainStageRef" class="flex-1 min-w-0 min-h-0 flex overflow-hidden">
          <ChatWorkspace
            v-if="activeView === 'chat'"
            :initial-profile="pendingChatProfile"
            @consumed-initial-profile="pendingChatProfile = null"
            @toast="showToast"
            @open-audit="handleOpenAudit"
            @promote-swarm="handlePromoteSwarm"
          />
          <SwarmCenterView
            v-else-if="activeView === 'swarms'"
            :can-manage="canManageSwarms"
            :pending-launch="pendingSwarmLaunch"
            @consumed-launch="pendingSwarmLaunch = null"
            @toast="showToast"
          />
          <AgentsView
            v-else-if="activeView === 'agents'"
            @toast="showToast"
            @start-chat="handleStartChat"
            @jump-memory="handleJumpMemory"
          />
          <SkillsLibrary
            v-else-if="activeView === 'skills'"
            @toast="showToast"
          />
          <ToolsMcpView
            v-else-if="activeView === 'tools'"
            :user-role="me?.user.role"
            @toast="showToast"
          />
          <KnowledgeMemory
            v-else-if="activeView === 'knowledge'"
            :initial-tab="knowledgeTab"
            :initial-profile="knowledgeProfile"
            @toast="showToast"
          />
          <TaskDebugView
            v-else-if="activeView === 'tasks'"
            @toast="showToast"
          />
          <ModelsConfig
            v-else
            :initial-tab="modelsTab"
            @toast="showToast"
          />
        </main>
      </div>

      <!-- Toast Notifications -->
      <div
        class="fixed top-14 right-5 z-50 flex flex-col gap-2 pointer-events-none"
      >
        <div
          v-for="t in toasts"
          :key="t.id"
          class="pointer-events-auto flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-white dark:bg-[#222733] border border-slate-200 dark:border-[#394152] shadow-lg text-[13px] text-slate-800 dark:text-slate-100"
        >
          <CheckCircle2
            v-if="t.type === 'success'"
            class="w-4 h-4 text-emerald-500 shrink-0"
          />
          <AlertTriangle
            v-else-if="t.type === 'warn'"
            class="w-4 h-4 text-amber-500 shrink-0"
          />
          <Info v-else class="w-4 h-4 text-[#1476ff] shrink-0" />
          <span>{{ t.message }}</span>
        </div>
      </div>

      <!-- v1.2 Plan Export & Google Drive Upload Modal -->
      <PlanExportModal
        :open="showPlanModal"
        @close="showPlanModal = false"
        @toast="showToast"
      />

      <!-- Global Floating Assistant (synced with ChatWorkspace + current page context capture) -->
      <FloatingAssistant
        :active-view="activeView"
        :main-element="mainStageRef"
        @open-chat-view="activeView = 'chat'"
        @toast="showToast"
      />
    </div>
  </TrThemeProvider>
</template>
