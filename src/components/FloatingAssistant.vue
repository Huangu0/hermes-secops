<script setup lang="ts">
import { computed, h, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import {
  TrBubble,
  TrContainer,
  TrPrompts,
  TrSender,
  TrSuggestionPillButton,
  TrSuggestionPills,
  type PromptProps,
} from '@opentiny/tiny-robot';
import {
  AlertTriangle,
  ArrowUpRight,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Eye,
  FileJson,
  FileText,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  ScanText,
  Sparkles,
  Square,
  User,
  Wrench,
} from 'lucide-vue-next';
import { platformApi } from '../api/endpoints';
import {
  captureCurrentPageContext,
  getQuickPromptsForView,
  VIEW_LABELS,
  type CapturedPageContext,
} from '../services/pageContext';
import { useChatSessionStore } from '../stores/chatSessionStore';
import type { PendingPlaybookLaunch, ViewId } from '../types';
import MessageContent from './MessageContent.vue';

const props = defineProps<{
  activeView: ViewId;
  mainElement: HTMLElement | null;
}>();

const emit = defineEmits<{
  (e: 'open-chat-view'): void;
  (e: 'promote-playbook', launch: PendingPlaybookLaunch): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const store = useChatSessionStore();

const isOpen = ref(false);
const isFullscreen = ref(false);
const showNewSessionBar = ref(false);
const showContextPreview = ref(false);
const showQuickPrompts = ref(true);

const attachPageContext = ref(true);
const capturedContext = ref<CapturedPageContext | null>(null);
const pinnedSelection = ref('');
const inputText = ref('');
const streamRef = ref<HTMLDivElement | null>(null);
const senderRef = ref<InstanceType<typeof TrSender> | null>(null);

let captureTimer: ReturnType<typeof setTimeout> | null = null;
let connectionAcquired = false;

const currentViewLabel = computed(
  () => VIEW_LABELS[props.activeView] || props.activeView
);

const activeConversations = computed(() =>
  store.conversations.value.filter((c) => !c.archived)
);

const quickPrompts = computed(() => getQuickPromptsForView(props.activeView));

const starterPromptItems = computed<PromptProps[]>(() =>
  quickPrompts.value.map((item) => ({
    id: item.id,
    label: item.label,
    description: item.prompt,
  }))
);

const contextStatusText = computed(() => {
  if (!attachPageContext.value) {
    return '纯对话模式（不附带当前页内容）';
  }
  const ctx = capturedContext.value;
  if (!ctx) {
    return `待抓取「${currentViewLabel.value}」页面内容`;
  }
  const parts = [`${ctx.viewLabel}`];
  if (ctx.selectedText) {
    parts.push(`划词 ${ctx.selectedText.length} 字`);
  }
  parts.push(`正文 ${ctx.excerpt.length} 字`);
  return parts.join(' · ');
});

const userAvatarNode = h(
  'div',
  {
    class:
      'w-6 h-6 rounded-full bg-slate-200 dark:bg-[#2a3142] text-slate-700 dark:text-slate-200 flex items-center justify-center',
  },
  [h(User, { class: 'w-3.5 h-3.5' })]
);

const botAvatarNode = h(
  'div',
  {
    class:
      'w-6 h-6 rounded-full bg-[#1476ff] text-white flex items-center justify-center',
  },
  [h(Bot, { class: 'w-3.5 h-3.5' })]
);

function scrollToBottom() {
  nextTick(() => {
    if (streamRef.value) {
      streamRef.value.scrollTop = streamRef.value.scrollHeight;
    }
  });
}

function capturePage(preservePinnedSelection = true) {
  const fresh = captureCurrentPageContext(props.activeView, props.mainElement);
  if (fresh.selectedText) {
    pinnedSelection.value = fresh.selectedText;
  } else if (preservePinnedSelection && pinnedSelection.value) {
    fresh.selectedText = pinnedSelection.value;
    fresh.charCount = fresh.excerpt.length + fresh.selectedText.length;
  }
  capturedContext.value = fresh;
  return fresh;
}

function scheduleCapture(delayMs = 200) {
  if (captureTimer) clearTimeout(captureTimer);
  captureTimer = setTimeout(() => {
    nextTick(() => {
      capturePage(true);
    });
  }, delayMs);
}

function handleManualRecapture() {
  pinnedSelection.value = '';
  const ctx = capturePage(false);
  attachPageContext.value = true;
  emit(
    'toast',
    `已抓取「${ctx.viewLabel}」最新页面内容（${ctx.charCount} 字）`,
    'info'
  );
}

function clearPinnedSelection() {
  pinnedSelection.value = '';
  if (capturedContext.value) {
    capturedContext.value = {
      ...capturedContext.value,
      selectedText: '',
      charCount: capturedContext.value.excerpt.length,
    };
  }
}

function openAssistant() {
  isOpen.value = true;
}

function closeAssistant() {
  isOpen.value = false;
}

function toggleAssistant() {
  isOpen.value = !isOpen.value;
}

function handleJumpToMainChat() {
  emit('open-chat-view');
  closeAssistant();
}

async function handleCreateNewSession() {
  const created = await store.createConversation(store.selectedNewAgent.value);
  if (created) {
    showNewSessionBar.value = false;
    scrollToBottom();
  }
}

async function handleSendMessage(customPrompt?: string, forceAttachContext?: boolean) {
  const text = (typeof customPrompt === 'string' ? customPrompt : inputText.value).trim();
  if (!text) return;

  if (/^\/playbook(\s+|$)/i.test(text)) {
    const pbGoal =
      text.replace(/^\/playbook\s*/i, '').trim() ||
      capturedContext.value?.excerpt ||
      '请编排高危告警自动化研判与人工审批封禁剧本';
    try {
      const res = await platformApi.aiAssistPlaybook({
        prompt: pbGoal,
        agent: store.activeAgent.value?.name || 'incident-triage',
        auto_save: false,
      });
      inputText.value = '';
      senderRef.value?.clear();
      emit('promote-playbook', {
        action: 'ai-draft',
        draftName: res.name,
        draftCategory: res.category,
        draftDescription: res.description,
        draftDsl: res.dsl,
      });
      closeAssistant();
    } catch (err) {
      emit('toast', err instanceof Error ? err.message : 'AI 编排剧本失败', 'warn');
    }
    return;
  }

  const shouldAttach =
    typeof forceAttachContext === 'boolean'
      ? forceAttachContext
      : attachPageContext.value;

  let pageCtx: CapturedPageContext | null = null;
  if (shouldAttach) {
    pageCtx = capturePage(true);
  }

  const ok = await store.sendMessage(text, { pageContext: pageCtx });
  if (ok) {
    if (typeof customPrompt !== 'string') {
      inputText.value = '';
      senderRef.value?.clear();
    }
    scrollToBottom();
  }
}

function handleDocumentMouseUp(ev: MouseEvent) {
  if (!isOpen.value) return;
  const target = ev.target as Element | null;
  if (target?.closest('[data-floating-assistant="true"]')) return;
  const sel = window.getSelection()?.toString().replace(/\s+/g, ' ').trim() || '';
  if (sel.length >= 4) {
    pinnedSelection.value = sel.slice(0, 1200);
    capturePage(true);
    attachPageContext.value = true;
  }
}

function handleGlobalKeydown(ev: KeyboardEvent) {
  if (ev.altKey && ev.key.toLowerCase() === 'k') {
    ev.preventDefault();
    toggleAssistant();
    return;
  }
  if (ev.key === 'Escape' && isOpen.value) {
    const activeEl = document.activeElement as Element | null;
    if (activeEl?.closest('[data-floating-assistant="true"]')) {
      closeAssistant();
    }
  }
}

watch(isOpen, async (open) => {
  if (open) {
    attachPageContext.value = props.activeView !== 'chat';
    if (!connectionAcquired) {
      store.acquireConnection();
      connectionAcquired = true;
    }
    await store.ensureInitialized();
    scheduleCapture(80);
    scrollToBottom();
    nextTick(() => {
      senderRef.value?.focus();
    });
  } else {
    showNewSessionBar.value = false;
    showContextPreview.value = false;
    isFullscreen.value = false;
    if (connectionAcquired) {
      store.releaseConnection();
      connectionAcquired = false;
    }
  }
});

watch(
  () => props.activeView,
  (nextView) => {
    pinnedSelection.value = '';
    if (isOpen.value) {
      attachPageContext.value = nextView !== 'chat';
      scheduleCapture(260);
    }
  }
);

watch(
  () => store.messageVersion.value,
  () => {
    if (isOpen.value) {
      scrollToBottom();
    }
  }
);

watch(
  () => store.activeConvId.value,
  () => {
    if (isOpen.value) {
      scrollToBottom();
    }
  }
);

onMounted(() => {
  document.addEventListener('mouseup', handleDocumentMouseUp);
  window.addEventListener('keydown', handleGlobalKeydown);
});

onUnmounted(() => {
  if (captureTimer) clearTimeout(captureTimer);
  document.removeEventListener('mouseup', handleDocumentMouseUp);
  window.removeEventListener('keydown', handleGlobalKeydown);
  if (connectionAcquired) {
    store.releaseConnection();
    connectionAcquired = false;
  }
});
</script>

<template>
  <!-- Collapsed Floating Trigger -->
  <Transition
    enter-active-class="transition duration-200 ease-[cubic-bezier(0.16,1,0.3,1)]"
    enter-from-class="opacity-0 translate-y-2 scale-95"
    enter-to-class="opacity-100 translate-y-0 scale-100"
    leave-active-class="transition duration-150 ease-in"
    leave-from-class="opacity-100 translate-y-0 scale-100"
    leave-to-class="opacity-0 translate-y-2 scale-95"
  >
    <button
      v-if="!isOpen"
      data-floating-assistant="true"
      type="button"
      class="fixed bottom-5 right-5 z-40 h-11 px-4 rounded-xl bg-[#1476ff] hover:bg-[#0f64de] active:scale-[0.98] text-white shadow-lg shadow-[#1476ff]/25 flex items-center gap-2 text-[13px] font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1476ff] focus-visible:ring-offset-2 dark:focus-visible:ring-offset-[#111318] whitespace-nowrap shrink-0"
      title="打开 TinyRobot 悬浮助手（关联当前对话并抓取页面内容，快捷键 Alt+K）"
      aria-label="打开悬浮助手"
      @click="openAssistant"
    >
      <Loader2
        v-if="store.isStreaming.value"
        class="w-4 h-4 animate-spin shrink-0"
      />
      <Bot v-else class="w-4 h-4 shrink-0" />
      <span>{{ store.isStreaming.value ? '助手回复中...' : '悬浮助手' }}</span>
    </button>
  </Transition>

  <!-- TinyRobot TrContainer Floating Assistant + Custom Page Context Capture -->
  <TrContainer
    v-model:show="isOpen"
    v-model:fullscreen="isFullscreen"
    class="secops-tr-container"
    data-floating-assistant="true"
    @close="closeAssistant"
  >
    <template #title>
      <div class="flex items-center gap-2 min-w-0">
        <div
          class="w-6 h-6 rounded-md bg-[#1476ff] text-white flex items-center justify-center shrink-0"
        >
          <Bot class="w-3.5 h-3.5" />
        </div>
        <span class="text-[13.5px] font-semibold truncate">悬浮助手</span>
        <span class="text-slate-300 dark:text-slate-600" aria-hidden="true">·</span>
        <span class="text-[12px] font-normal text-slate-500 dark:text-slate-400 truncate">
          {{ currentViewLabel }}
        </span>
      </div>
    </template>

    <template #operations>
      <button
        type="button"
        class="h-7 px-2 rounded-md text-[11.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#232836] hover:text-[#1476ff] inline-flex items-center gap-1 transition-colors whitespace-nowrap shrink-0"
        title="前往「对话」主工作台继续查看当前关联会话"
        @click="handleJumpToMainChat"
      >
        <span>对话页</span>
        <ArrowUpRight class="w-3.5 h-3.5" />
      </button>
    </template>

    <!-- Main Body inside TrContainer -->
    <div class="flex flex-col h-full min-h-0 overflow-hidden">
      <!-- Linked Conversation Selector Strip -->
      <div
        class="shrink-0 px-3.5 py-2 border-b border-slate-200 dark:border-[#2a2f3c] bg-[#f8fafd] dark:bg-[#14171d] space-y-2"
      >
        <div class="flex items-center gap-1.5">
          <MessageSquare class="w-3.5 h-3.5 text-[#1476ff] shrink-0" />
          <select
            :value="store.activeConvId.value"
            aria-label="选择关联的当前对话"
            class="flex-1 min-w-0 h-7 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] text-[12px] text-slate-800 dark:text-slate-100 focus:outline-none focus:border-[#1476ff]"
            @change="store.selectConversation(($event.target as HTMLSelectElement).value)"
          >
            <option v-if="activeConversations.length === 0" value="">
              暂无活跃对话（发送时自动创建）
            </option>
            <option
              v-for="conv in activeConversations"
              :key="conv.id"
              :value="conv.id"
            >
              {{ conv.title }}
            </option>
          </select>
          <button
            type="button"
            class="h-7 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] hover:bg-slate-50 dark:hover:bg-[#222733] text-[11.5px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1 whitespace-nowrap shrink-0"
            title="在当前对话列表中新建会话"
            @click="showNewSessionBar = !showNewSessionBar"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>新建</span>
          </button>
          <button
            type="button"
            class="w-7 h-7 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-500 dark:text-slate-400 flex items-center justify-center shrink-0"
            title="刷新会话与历史消息"
            aria-label="刷新会话与历史消息"
            @click="store.refreshConversations().then(() => store.resyncActiveConversation())"
          >
            <RefreshCw class="w-3.5 h-3.5" />
          </button>
        </div>

        <!-- Inline New Session Picker -->
        <div
          v-if="showNewSessionBar"
          class="flex items-center gap-1.5 pt-0.5"
        >
          <select
            v-model="store.selectedNewAgent.value"
            aria-label="选择新建会话的智能体"
            class="flex-1 min-w-0 h-7 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] text-[12px] focus:outline-none focus:border-[#1476ff]"
          >
            <option
              v-for="ag in store.agents.value"
              :key="ag.name"
              :value="ag.name"
            >
              {{ ag.display_name }}（{{ ag.runtime_status === 'running' ? '运行中' : '按需' }}）
            </option>
          </select>
          <button
            type="button"
            class="h-7 px-2.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[11.5px] font-medium whitespace-nowrap shrink-0"
            @click="handleCreateNewSession"
          >
            创建并切换
          </button>
        </div>

        <!-- Quiet Sync Metadata Line -->
        <div class="flex items-center justify-between gap-2 text-[11px] text-slate-500 dark:text-slate-400">
          <div class="truncate">
            <span>已同步至「对话」</span>
            <span aria-hidden="true"> · </span>
            <span>{{ store.activeAgent.value?.display_name || store.selectedNewAgent.value }}</span>
          </div>
          <span class="shrink-0 tabular-nums">
            {{
              store.syncingHistory.value
                ? '同步历史中'
                : store.wsState.value === 'open'
                  ? '实时通道就绪'
                  : store.wsState.value === 'reconnecting'
                    ? '重连中'
                    : '待连接'
            }}
          </span>
        </div>
      </div>

      <!-- Custom Page Context Capture Strip -->
      <div
        class="shrink-0 px-3.5 py-2 border-b border-slate-200 dark:border-[#2a2f3c] bg-white dark:bg-[#181b22]"
      >
        <div class="flex items-center justify-between gap-2">
          <button
            type="button"
            :class="[
              'h-7 px-2.5 rounded-md border text-[11.5px] font-medium inline-flex items-center gap-1.5 transition-colors whitespace-nowrap shrink-0',
              attachPageContext
                ? 'border-[#1476ff]/40 bg-[#1476ff]/8 text-[#1476ff] dark:border-[#3b8bff]/40 dark:bg-[#3b8bff]/15 dark:text-[#7ab2ff]'
                : 'border-slate-200 dark:border-[#323846] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733]',
            ]"
            @click="
              attachPageContext = !attachPageContext;
              if (attachPageContext) capturePage(true);
            "
          >
            <ScanText class="w-3.5 h-3.5 shrink-0" />
            <span>{{ attachPageContext ? '附带当前页内容' : '未附带页面内容' }}</span>
          </button>

          <div class="flex items-center gap-1 shrink-0">
            <button
              type="button"
              class="h-7 px-2 rounded-md text-[11.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#232836] inline-flex items-center gap-1 whitespace-nowrap shrink-0"
              title="重新读取当前页面的最新内容与文本"
              @click="handleManualRecapture"
            >
              <RefreshCw class="w-3 h-3" />
              <span>重新抓取</span>
            </button>
            <button
              type="button"
              class="h-7 px-2 rounded-md text-[11.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#232836] inline-flex items-center gap-1 whitespace-nowrap shrink-0"
              @click="
                if (!capturedContext) capturePage(true);
                showContextPreview = !showContextPreview;
              "
            >
              <Eye class="w-3 h-3" />
              <span>{{ showContextPreview ? '收起预览' : '预览' }}</span>
            </button>
          </div>
        </div>

        <div
          class="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-slate-500 dark:text-slate-400"
        >
          <span class="truncate">{{ contextStatusText }}</span>
          <button
            v-if="pinnedSelection"
            type="button"
            class="text-[#1476ff] hover:underline whitespace-nowrap shrink-0"
            @click="clearPinnedSelection"
          >
            清除划词
          </button>
        </div>

        <!-- Expandable Captured Context Preview -->
        <div
          v-if="showContextPreview && capturedContext"
          class="mt-2 rounded-lg border border-slate-200 dark:border-[#2e3545] bg-[#f8fafd] dark:bg-[#13161e] p-2.5 space-y-2 text-[11.5px]"
        >
          <div class="flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
            <span class="font-medium text-slate-700 dark:text-slate-200 truncate">
              {{ capturedContext.viewLabel }} · {{ capturedContext.title }}
            </span>
            <span class="tabular-nums shrink-0">
              {{ capturedContext.capturedAt }} · {{ capturedContext.charCount }} 字
            </span>
          </div>

          <div
            v-if="capturedContext.selectedText"
            class="rounded border border-[#1476ff]/25 bg-[#1476ff]/5 px-2 py-1.5"
          >
            <div class="text-[10.5px] font-medium text-[#1476ff] mb-0.5">
              已捕获页面划词内容
            </div>
            <p class="text-[11px] text-slate-700 dark:text-slate-200 leading-relaxed line-clamp-3">
              {{ capturedContext.selectedText }}
            </p>
          </div>

          <pre
            class="max-h-32 overflow-y-auto font-mono text-[11px] leading-5 whitespace-pre-wrap break-words text-slate-600 dark:text-slate-300"
          >{{ capturedContext.excerpt || '当前主区域暂无可提取文本内容。' }}</pre>
        </div>
      </div>

      <!-- Runtime Notice / Error Banner -->
      <div
        v-if="store.runtimeNotice.value"
        class="px-3.5 py-1.5 bg-blue-50 dark:bg-blue-950/30 border-b border-blue-200/70 dark:border-blue-800/40 text-[11.5px] text-blue-700 dark:text-blue-300 flex items-center gap-1.5 shrink-0"
      >
        <Loader2 class="w-3.5 h-3.5 animate-spin shrink-0" />
        <span class="truncate">{{ store.runtimeNotice.value }}</span>
      </div>
      <div
        v-if="store.wsErrorBanner.value"
        class="px-3.5 py-2 bg-rose-50 dark:bg-rose-950/30 border-b border-rose-200/70 dark:border-rose-800/40 text-[11.5px] text-rose-700 dark:text-rose-300 flex items-center justify-between gap-2 shrink-0"
      >
        <div class="flex items-center gap-1.5 min-w-0">
          <AlertTriangle class="w-3.5 h-3.5 shrink-0" />
          <span class="truncate">
            <strong>[{{ store.wsErrorBanner.value.code }}]</strong>
            {{ store.wsErrorBanner.value.message }}
          </span>
        </div>
        <button
          type="button"
          class="underline shrink-0"
          @click="store.clearErrorBanner()"
        >
          关闭
        </button>
      </div>

      <!-- Message Stream (TinyRobot TrBubble + TrPrompts) -->
      <div
        ref="streamRef"
        class="flex-1 min-h-0 overflow-y-auto px-3.5 py-3.5 bg-[#f5f7fb] dark:bg-[#111318]"
      >
        <div
          :class="[
            'space-y-3',
            isFullscreen ? 'max-w-4xl mx-auto' : '',
          ]"
        >
          <div
            v-if="store.loadingList.value || store.loadingMessages.value"
            class="py-10 text-center text-[12px] text-slate-400"
          >
            正在同步会话记录...
          </div>

          <div
            v-else-if="store.messages.value.length === 0"
            class="py-4 space-y-4"
          >
            <div class="space-y-1 text-center">
              <div class="text-[14px] font-semibold text-slate-900 dark:text-slate-100">
                {{ store.activeAgent.value?.display_name || '安全运营悬浮助手' }}
              </div>
              <p class="text-[12px] text-slate-500 dark:text-slate-400 leading-relaxed">
                基于 TinyRobot 交互容器构建，可直接读取当前「{{ currentViewLabel }}」页面内容开展交互会话，所有消息自动同步至「对话」工作台。
              </p>
            </div>

            <TrPrompts
              :items="starterPromptItems"
              vertical
              @item-click="(_ev: MouseEvent, item: PromptProps) => handleSendMessage(String(item.description || item.label || ''), true)"
            />
          </div>

          <template v-else>
            <div
              v-for="msg in store.messages.value"
              :key="msg.id"
              class="space-y-1.5"
            >
              <!-- Tool Call Card -->
              <div
                v-if="msg.event_type === 'tool_call'"
                class="ml-8 rounded-lg bg-white dark:bg-[#1a1e28] border border-slate-200 dark:border-[#2e3545] overflow-hidden"
              >
                <div class="px-3 py-2 flex items-center justify-between gap-2 text-[12px]">
                  <div class="flex items-center gap-1.5 min-w-0">
                    <Wrench class="w-3.5 h-3.5 text-[#1476ff] shrink-0" />
                    <span class="font-mono font-semibold text-slate-800 dark:text-slate-100 truncate">
                      {{ msg.tool_name }}
                    </span>
                    <span
                      v-if="msg.status === 'running'"
                      class="inline-flex items-center gap-1 text-[11px] text-blue-600 dark:text-blue-400 shrink-0"
                    >
                      <Loader2 class="w-3 h-3 animate-spin" />
                      执行中
                    </span>
                    <span
                      v-else
                      class="inline-flex items-center gap-1 text-[11px] text-emerald-600 dark:text-emerald-400 shrink-0"
                    >
                      <CheckCircle2 class="w-3 h-3" />
                      完成
                    </span>
                  </div>
                  <button
                    v-if="msg.has_full_output"
                    type="button"
                    class="inline-flex items-center gap-0.5 text-[11px] text-[#1476ff] hover:underline shrink-0 whitespace-nowrap"
                    @click="store.toggleToolFullOutput(msg.id)"
                  >
                    <FileJson class="w-3 h-3" />
                    <span>{{ store.expandedTools.value[msg.id] ? '收起' : '全文' }}</span>
                    <ChevronDown v-if="store.expandedTools.value[msg.id]" class="w-3 h-3" />
                    <ChevronRight v-else class="w-3 h-3" />
                  </button>
                </div>
                <div class="px-3 pb-2 text-[11.5px] text-slate-600 dark:text-slate-300">
                  {{ msg.result_summary }}
                </div>
                <div
                  v-if="store.expandedTools.value[msg.id]"
                  class="px-3 py-2 border-t border-slate-200 dark:border-[#2e3545] bg-slate-50 dark:bg-[#13161e]"
                >
                  <div
                    v-if="store.loadingToolOutput.value[msg.id]"
                    class="text-[11px] text-slate-400"
                  >
                    正在拉取完整工具输出...
                  </div>
                  <pre
                    v-else
                    class="text-[11px] font-mono whitespace-pre-wrap break-all text-slate-700 dark:text-slate-200 max-h-44 overflow-y-auto"
                  >{{ store.fullToolOutputs.value[msg.id] }}</pre>
                </div>
              </div>

              <!-- Standard User / Assistant Bubble (TinyRobot TrBubble) -->
              <TrBubble
                v-else
                :role="msg.role"
                :placement="msg.role === 'user' ? 'end' : 'start'"
                :avatar="msg.role === 'user' ? userAvatarNode : botAvatarNode"
                shape="corner"
              >
                <div class="text-[12.5px] leading-6">
                  <MessageContent :text="msg.content || ''" />
                </div>
              </TrBubble>
            </div>
          </template>
        </div>
      </div>

      <!-- Contextual Quick Actions Strip (TinyRobot TrSuggestionPills) -->
      <div
        v-if="store.messages.value.length > 0 && showQuickPrompts"
        class="shrink-0 px-3.5 py-2 border-t border-slate-200 dark:border-[#2a2f3c] bg-[#f8fafd] dark:bg-[#14171d]"
      >
        <div class="flex items-center justify-between gap-2 mb-1.5">
          <span class="text-[11px] text-slate-500 dark:text-slate-400 inline-flex items-center gap-1">
            <Sparkles class="w-3 h-3 text-[#1476ff]" />
            <span>基于「{{ currentViewLabel }}」页面提问</span>
          </span>
          <button
            type="button"
            class="text-[11px] text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            @click="showQuickPrompts = false"
          >
            隐藏
          </button>
        </div>
        <TrSuggestionPills overflow-mode="scroll">
          <TrSuggestionPillButton
            v-for="item in quickPrompts"
            :key="item.id"
            :item="{ text: item.label }"
            :disabled="store.isStreaming.value"
            @click="handleSendMessage(item.prompt, true)"
          />
        </TrSuggestionPills>
      </div>
    </div>

    <!-- Footer Composer (TinyRobot TrSender) -->
    <template #footer>
      <div :class="isFullscreen ? 'max-w-4xl mx-auto space-y-2' : 'space-y-2'">
        <div
          v-if="store.isStreaming.value"
          class="flex items-center justify-center"
        >
          <button
            type="button"
            class="inline-flex items-center gap-1.5 h-7 px-3 rounded-md bg-white dark:bg-[#1d212c] border border-slate-300 dark:border-[#394152] text-[11.5px] font-medium text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/30"
            @click="store.cancelTurn()"
          >
            <Square class="w-3 h-3 fill-current" />
            <span>停止生成</span>
          </button>
        </div>

        <TrSender
          ref="senderRef"
          v-model="inputText"
          size="small"
          mode="multiple"
          :auto-size="{ minRows: 2, maxRows: 4 }"
          :loading="store.isStreaming.value"
          :disabled="store.syncingHistory.value || store.loadingMessages.value"
          :placeholder="
            attachPageContext
              ? `结合当前「${currentViewLabel}」页面内容提问，按 Enter 发送...`
              : '输入问题发送至当前关联对话，按 Enter 发送...'
          "
          @submit="(val: string) => handleSendMessage(val)"
          @cancel="store.cancelTurn()"
        >
          <template #footer>
            <div class="flex items-center justify-between gap-2 text-[11px] text-slate-400 pt-1">
              <div class="flex items-center gap-2 min-w-0">
                <button
                  v-if="store.messages.value.length > 0 && !showQuickPrompts"
                  type="button"
                  class="text-[#1476ff] hover:underline whitespace-nowrap shrink-0"
                  @click="showQuickPrompts = true"
                >
                  快捷提问
                </button>
                <span class="inline-flex items-center gap-1 truncate">
                  <FileText v-if="attachPageContext" class="w-3 h-3 text-[#1476ff] shrink-0" />
                  <span class="truncate">
                    {{
                      attachPageContext
                        ? `将附带「${currentViewLabel}」上下文`
                        : 'Shift+Enter 换行'
                    }}
                  </span>
                </span>
              </div>
              <span class="shrink-0 tabular-nums">Alt+K 开关</span>
            </div>
          </template>
        </TrSender>
      </div>
    </template>
  </TrContainer>
</template>
