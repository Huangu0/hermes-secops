<script setup lang="ts">
import { computed, h, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import {
  TrBubble,
  TrHistory,
  TrPrompts,
  TrSender,
  type HistoryGroup,
  type HistoryItem,
  type PromptProps,
} from '@opentiny/tiny-robot';
import {
  AlertTriangle,
  Archive,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  FileJson,
  Link2,
  Loader2,
  MessageSquare,
  Network,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  Square,
  User,
  Wrench,
} from 'lucide-vue-next';
import { platformApi } from '../api/endpoints';
import { PlatformHttpError } from '../api/http';
import { ConversationWsClient } from '../api/wsClient';
import type {
  ConversationItem,
  MessageItem,
  PendingSwarmLaunch,
  WorkbenchAgentItem,
  WsDownstreamEvent,
} from '../types';
import RichText from './RichText.vue';

const props = defineProps<{
  initialProfile?: string | null;
}>();

const emit = defineEmits<{
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
  (e: 'open-audit'): void;
  (e: 'consumed-initial-profile'): void;
  (e: 'promote-swarm', launch: PendingSwarmLaunch): void;
}>();

const agents = ref<WorkbenchAgentItem[]>([]);
const conversations = ref<ConversationItem[]>([]);
const activeConvId = ref<string>('');
const selectedNewAgent = ref<string>('incident-triage');
const messages = ref<MessageItem[]>([]);
const loadingList = ref(true);
const loadingMessages = ref(false);

const sessionSearch = ref('');
const inputValue = ref('');
const wsState = ref<'connecting' | 'open' | 'reconnecting' | 'closed'>('closed');
const runtimeNotice = ref<string | null>(null);
const wsErrorBanner = ref<{ code: string; message: string } | null>(null);
const isStreaming = ref(false);
const syncingHistory = ref(false);

const expandedTools = ref<Record<string, boolean>>({});
const fullToolOutputs = ref<Record<string, string>>({});
const loadingToolOutput = ref<Record<string, boolean>>({});
const bubbleListRef = ref<HTMLDivElement | null>(null);

let wsClient: ConversationWsClient | null = null;
let lastKnownSeq = 0;
let openRequestSeq = 0;
let wasWsDisconnected = false;

const activeConversation = computed(
  () =>
    conversations.value.find((c) => c.id === activeConvId.value) ||
    conversations.value[0]
);

const activeAgent = computed(() =>
  agents.value.find((a) => a.name === activeConversation.value?.profile)
);

interface SecOpsHistoryItem extends HistoryItem {
  id: string;
  title: string;
  sourceType: ConversationItem['source_type'];
  agentLabel: string;
}

const groupedHistoryData = computed<HistoryGroup<SecOpsHistoryItem>[]>(() => {
  const q = sessionSearch.value.trim().toLowerCase();
  const filtered = conversations.value.filter(
    (c) =>
      !c.archived &&
      (c.title.toLowerCase().includes(q) ||
        (c.source_id || '').toLowerCase().includes(q))
  );
  const groups = new Map<string, SecOpsHistoryItem[]>();
  for (const c of filtered) {
    const ag = agents.value.find((a) => a.name === c.profile);
    const groupLabel =
      c.source_type === 'alert'
        ? '告警深链研判'
        : c.source_type === 'ticket'
          ? '工单深链协助'
          : '日常运营对话';
    const list = groups.get(groupLabel) || [];
    list.push({
      id: c.id,
      title: c.title,
      sourceType: c.source_type,
      agentLabel: ag?.display_name || c.profile,
    });
    groups.set(groupLabel, list);
  }
  return Array.from(groups.entries()).map(([group, items]) => ({
    group,
    items,
  }));
});

const starterPrompts: PromptProps[] = [
  {
    id: 'p1',
    label: '核查高危外联告警',
    description: '结合 SIEM 与威胁情报库研判主机异常 PowerShell 外联',
  },
  {
    id: 'p2',
    label: 'WAF 误报规则排查',
    description: '核查业务结算接口触发 CRS 942100 的最小粒度加白建议',
  },
  {
    id: 'p3',
    label: '查询新业务安全合规基线',
    description: '检索 OpenViking 业务文档获取对外 API 上线评审要求',
  },
];

const userAvatarNode = h(
  'div',
  {
    class:
      'w-7 h-7 rounded-full bg-slate-200 dark:bg-[#2a3142] text-slate-700 dark:text-slate-200 flex items-center justify-center',
  },
  [h(User, { class: 'w-4 h-4' })]
);

const botAvatarNode = h(
  'div',
  {
    class:
      'w-7 h-7 rounded-full bg-[#1476ff] text-white flex items-center justify-center',
  },
  [h(Bot, { class: 'w-4 h-4' })]
);

function scrollToBottom() {
  nextTick(() => {
    if (bubbleListRef.value) {
      bubbleListRef.value.scrollTop = bubbleListRef.value.scrollHeight;
    }
  });
}

async function refreshAgents() {
  const res = await platformApi.listEnabledAgents();
  agents.value = res.items;
  if (
    agents.value.length > 0 &&
    !agents.value.some((a) => a.name === selectedNewAgent.value)
  ) {
    selectedNewAgent.value = agents.value[0].name;
  }
}

async function loadInitial() {
  loadingList.value = true;
  try {
    const [agRes, convRes] = await Promise.all([
      platformApi.listEnabledAgents(),
      platformApi.listConversations(false),
    ]);
    agents.value = agRes.items;
    conversations.value = convRes.items;
    if (agents.value.length > 0) {
      selectedNewAgent.value = agents.value[0].name;
    }

    // Check URL deep-link query: ?agent=<profile>&source_type=alert|ticket&source_id=<id>
    const params = new URLSearchParams(window.location.search);
    const dlAgent = params.get('agent');
    const dlType = params.get('source_type') as 'alert' | 'ticket' | null;
    const dlId = params.get('source_id');
    if (dlType && dlId && (dlType === 'alert' || dlType === 'ticket')) {
      const targetProfile =
        dlAgent && agents.value.some((a) => a.name === dlAgent)
          ? dlAgent
          : agents.value[0]?.name || 'incident-triage';
      await handleCreateConversation(targetProfile, dlType, dlId);
      // Clear query so page refresh doesn't duplicate deep-link session
      window.history.replaceState({}, '', window.location.pathname);
    } else if (
      props.initialProfile &&
      agents.value.some((a) => a.name === props.initialProfile)
    ) {
      selectedNewAgent.value = props.initialProfile;
      const target = props.initialProfile;
      emit('consumed-initial-profile');
      await handleCreateConversation(target);
    } else if (conversations.value.length > 0) {
      activeConvId.value = conversations.value[0].id;
    }
  } catch (err) {
    emit(
      'toast',
      err instanceof Error ? err.message : '加载工作台会话失败',
      'warn'
    );
  } finally {
    loadingList.value = false;
  }
}

function disconnectWs() {
  if (wsClient) {
    wsClient.close();
    wsClient = null;
  }
  wasWsDisconnected = false;
  syncingHistory.value = false;
  wsState.value = 'closed';
  isStreaming.value = false;
  runtimeNotice.value = null;
}

function mergeHistoryMessages(
  existing: MessageItem[],
  incoming: MessageItem[],
  incomingLastSeq: number
): MessageItem[] {
  const byId = new Map<string, MessageItem>();
  for (const item of incoming) {
    byId.set(item.id, item);
  }
  for (const item of existing) {
    if (byId.has(item.id)) continue;
    const isOptimistic = item.id.startsWith('local-');
    if (isOptimistic && item.seq <= incomingLastSeq) continue;
    if (item.seq > incomingLastSeq) {
      byId.set(item.id, item);
    }
  }
  return Array.from(byId.values()).sort((a, b) => a.seq - b.seq);
}

function handleWsEvent(event: WsDownstreamEvent, convId: string) {
  if (activeConvId.value !== convId) return;
  if (event.type === 'pong') return;
  if (typeof event.seq === 'number' && event.seq > 0) {
    if (event.seq <= lastKnownSeq) return;
    lastKnownSeq = event.seq;
  }

  if (event.type === 'status') {
    if (event.state === 'agent_starting') {
      runtimeNotice.value = event.message;
    } else if (event.state === 'interrupted') {
      runtimeNotice.value = event.message;
      isStreaming.value = false;
    } else {
      runtimeNotice.value = null;
    }
    refreshAgents().catch(() => {});
    return;
  }

  if (event.type === 'error') {
    isStreaming.value = false;
    runtimeNotice.value = null;
    wsErrorBanner.value = { code: event.code, message: event.message };
    emit('toast', `[${event.code}] ${event.message}`, 'warn');
    return;
  }

  if (event.type === 'tool_call_start') {
    const exists = messages.value.find((m) => m.id === event.message_id);
    if (!exists) {
      messages.value = [
        ...messages.value,
        {
          id: event.message_id,
          conversation_id: convId,
          seq: event.seq,
          role: 'assistant',
          event_type: 'tool_call',
          call_id: event.call_id,
          tool_name: event.tool_name,
          args_summary: event.args_summary,
          status: 'running',
          result_summary: '工具执行中（YOLO 自动放行并留痕）...',
          has_full_output: false,
        },
      ];
      scrollToBottom();
    }
    return;
  }

  if (event.type === 'tool_call_end') {
    const idx = messages.value.findIndex((m) => m.id === event.message_id);
    const updated: MessageItem = {
      id: event.message_id,
      conversation_id: convId,
      seq: event.seq,
      role: 'assistant',
      event_type: 'tool_call',
      call_id: event.call_id,
      tool_name: event.tool_name || messages.value[idx]?.tool_name || 'tool',
      args_summary: event.args_summary || messages.value[idx]?.args_summary || '',
      status: event.status,
      result_summary: event.result_summary,
      has_full_output: event.has_full_output,
    };
    if (idx >= 0) {
      messages.value = messages.value.map((m, i) => (i === idx ? updated : m));
    } else {
      messages.value = [...messages.value, updated];
    }
    scrollToBottom();
    return;
  }

  if (event.type === 'text_delta') {
    const idx = messages.value.findIndex((m) => m.id === event.message_id);
    if (idx >= 0) {
      messages.value = messages.value.map((m, i) =>
        i === idx
          ? { ...m, seq: event.seq, content: (m.content || '') + event.delta }
          : m
      );
    } else {
      messages.value = [
        ...messages.value,
        {
          id: event.message_id,
          conversation_id: convId,
          seq: event.seq,
          role: 'assistant',
          event_type: 'text',
          content: event.delta,
        },
      ];
    }
    scrollToBottom();
    return;
  }

  if (event.type === 'turn_end') {
    isStreaming.value = false;
    runtimeNotice.value = null;
    refreshAgents().catch(() => {});
  }
}

async function handleWsStateChange(
  st: 'connecting' | 'open' | 'reconnecting' | 'closed',
  convId: string,
  reqSeq: number
) {
  if (reqSeq !== openRequestSeq || activeConvId.value !== convId) return;
  wsState.value = st;
  if (st === 'reconnecting') {
    wasWsDisconnected = true;
    syncingHistory.value = false;
    isStreaming.value = false;
    runtimeNotice.value = '连接已断开，正在尝试重连...';
    return;
  }
  if (st === 'open' && wasWsDisconnected) {
    wasWsDisconnected = false;
    isStreaming.value = false;
    syncingHistory.value = true;
    runtimeNotice.value = '连接已恢复，正在同步历史消息...';
    try {
      const res = await platformApi.getMessages(convId, 0);
      if (reqSeq !== openRequestSeq || activeConvId.value !== convId) return;
      messages.value = mergeHistoryMessages(
        messages.value,
        res.items,
        res.last_seq
      );
      lastKnownSeq = Math.max(lastKnownSeq, res.last_seq);
      wsClient?.updateLastSeq(lastKnownSeq);
      scrollToBottom();
      runtimeNotice.value =
        '连接已恢复并同步已保存的历史消息；若上一轮未完成，请手动重新发送。';
    } catch {
      if (reqSeq !== openRequestSeq || activeConvId.value !== convId) return;
      runtimeNotice.value = '连接已恢复，请点击右下角「重新同步历史」刷新消息。';
    } finally {
      if (reqSeq === openRequestSeq && activeConvId.value === convId) {
        syncingHistory.value = false;
      }
    }
  }
}

async function openConversation(convId: string) {
  const reqSeq = ++openRequestSeq;
  disconnectWs();
  wsErrorBanner.value = null;
  messages.value = [];
  lastKnownSeq = 0;
  if (!convId) {
    loadingMessages.value = false;
    return;
  }
  loadingMessages.value = true;
  try {
    const res = await platformApi.getMessages(convId, 0);
    if (reqSeq !== openRequestSeq || activeConvId.value !== convId) return;
    messages.value = res.items;
    lastKnownSeq = res.last_seq;
    scrollToBottom();

    wsClient = new ConversationWsClient(convId, lastKnownSeq, {
      onEvent: (ev) => {
        if (reqSeq !== openRequestSeq || activeConvId.value !== convId) return;
        handleWsEvent(ev, convId);
      },
      onConnectionState: (st) => {
        handleWsStateChange(st, convId, reqSeq);
      },
    });
    wsClient.connect();
  } catch (err) {
    if (reqSeq !== openRequestSeq || activeConvId.value !== convId) return;
    emit(
      'toast',
      err instanceof Error ? err.message : '加载历史消息失败',
      'warn'
    );
  } finally {
    if (reqSeq === openRequestSeq) {
      loadingMessages.value = false;
    }
  }
}

watch(
  activeConvId,
  (id) => {
    openConversation(id);
  },
  { immediate: false }
);

watch(
  () => props.initialProfile,
  (profileName) => {
    if (
      profileName &&
      !loadingList.value &&
      agents.value.some((a) => a.name === profileName)
    ) {
      selectedNewAgent.value = profileName;
      emit('consumed-initial-profile');
      handleCreateConversation(profileName);
    }
  }
);

async function handleCreateConversation(
  profileName?: string,
  sourceType: 'manual' | 'alert' | 'ticket' = 'manual',
  sourceId?: string
) {
  const target = profileName || selectedNewAgent.value || agents.value[0]?.name;
  if (!target) return;
  try {
    const { conversation } = await platformApi.createConversation({
      profile: target,
      source_type: sourceType,
      source_id: sourceId,
    });
    conversations.value = [conversation, ...conversations.value];
    activeConvId.value = conversation.id;
    emit(
      'toast',
      sourceId
        ? `已通过深链（${sourceType}:${sourceId}）创建会话并预填上下文`
        : `已新建会话`,
      'success'
    );
  } catch (err) {
    if (err instanceof PlatformHttpError) {
      wsErrorBanner.value = { code: err.code, message: err.message };
    }
    emit('toast', err instanceof Error ? err.message : '新建会话失败', 'warn');
  }
}

async function handleArchiveActive() {
  const conv = activeConversation.value;
  if (!conv) return;
  try {
    await platformApi.archiveConversation(conv.id);
    conversations.value = conversations.value.filter((c) => c.id !== conv.id);
    activeConvId.value = conversations.value[0]?.id || '';
    emit('toast', `已归档会话「${conv.title}」`, 'info');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '归档失败', 'warn');
  }
}

function handleSend(val?: string) {
  const text = (typeof val === 'string' ? val : inputValue.value).trim();
  if (!text) return;
  if (!activeConvId.value) {
    handleCreateConversation().then(() => {
      setTimeout(() => handleSend(text), 250);
    });
    return;
  }
  if (syncingHistory.value || loadingMessages.value) {
    emit('toast', '正在同步历史消息，请稍候发送...', 'warn');
    return;
  }
  if (!wsClient || wsState.value !== 'open') {
    emit('toast', 'WebSocket 尚未就绪，正在重连...', 'warn');
    return;
  }

  wsErrorBanner.value = null;
  runtimeNotice.value = null;
  const optimisticId = `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  messages.value = [
    ...messages.value,
    {
      id: optimisticId,
      conversation_id: activeConvId.value,
      seq: lastKnownSeq + 1,
      role: 'user',
      event_type: 'text',
      content: text,
    },
  ];
  isStreaming.value = true;
  inputValue.value = '';
  wsClient.sendMessage(text);
  scrollToBottom();
}

function handleCancelTurn() {
  wsClient?.cancelTurn();
  isStreaming.value = false;
  emit('toast', '已发送中断信号（ACP session/cancel）', 'info');
}

async function toggleToolFullOutput(msgId: string) {
  expandedTools.value[msgId] = !expandedTools.value[msgId];
  if (expandedTools.value[msgId] && !fullToolOutputs.value[msgId]) {
    loadingToolOutput.value[msgId] = true;
    try {
      const res = await platformApi.getToolFullOutput(msgId);
      fullToolOutputs.value[msgId] = res.output;
    } catch {
      fullToolOutputs.value[msgId] = '暂未获取到完整工具输出。';
    } finally {
      loadingToolOutput.value[msgId] = false;
    }
  }
}

onMounted(() => {
  loadInitial();
});

onUnmounted(() => {
  disconnectWs();
});
</script>

<template>
  <div class="flex-1 flex min-w-0 min-h-0 overflow-hidden">
    <!-- Left Column: Session History (TinyRobot TrHistory) -->
    <aside
      class="w-[272px] shrink-0 bg-white dark:bg-[#181b22] border-r border-slate-200 dark:border-[#2a2f3c] flex flex-col min-h-0"
    >
      <div class="p-3 border-b border-slate-200 dark:border-[#2a2f3c] space-y-2.5">
        <div class="flex items-center gap-1.5">
          <select
            v-model="selectedNewAgent"
            class="flex-1 min-w-0 h-8 px-2 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12.5px] focus:outline-none focus:border-[#1476ff]"
          >
            <option
              v-for="ag in agents"
              :key="ag.name"
              :value="ag.name"
            >
              {{ ag.display_name }}
              ({{ ag.runtime_status === 'running' ? '运行中' : '按需' }})
            </option>
          </select>
          <button
            type="button"
            class="h-8 px-2.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12.5px] font-medium inline-flex items-center gap-1 shrink-0"
            @click="handleCreateConversation()"
          >
            <Plus class="w-3.5 h-3.5" />
            新建
          </button>
        </div>

        <div class="relative">
          <Search
            class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2"
          />
          <input
            v-model="sessionSearch"
            type="text"
            placeholder="检索会话标题 / 告警或工单 ID..."
            class="w-full h-8 pl-8 pr-2.5 rounded-md border border-slate-200 dark:border-[#323846] bg-slate-50 dark:bg-[#14171d] text-[12px] focus:outline-none focus:border-[#1476ff]"
          />
        </div>

        <!-- Deep-link Quick Entry Demo -->
        <div class="flex items-center gap-1.5 pt-0.5">
          <button
            type="button"
            class="flex-1 h-7 px-2 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[11px] text-slate-600 dark:text-slate-300 inline-flex items-center justify-center gap-1"
            title="模拟从告警中心深链跳转并预填上下文"
            @click="
              handleCreateConversation(
                'incident-triage',
                'alert',
                'ALERT-20261128-099'
              )
            "
          >
            <Link2 class="w-3 h-3 text-amber-500" />
            告警深链
          </button>
          <button
            type="button"
            class="flex-1 h-7 px-2 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-[11px] text-slate-600 dark:text-slate-300 inline-flex items-center justify-center gap-1"
            title="模拟从工单系统深链跳转并预填上下文"
            @click="
              handleCreateConversation(
                'sec-product-ops',
                'ticket',
                'TKT-2026-904'
              )
            "
          >
            <Link2 class="w-3 h-3 text-[#1476ff]" />
            工单深链
          </button>
        </div>
      </div>

      <div class="flex-1 min-h-0 overflow-y-auto px-2 py-2">
        <div
          v-if="loadingList"
          class="py-8 text-center text-[12px] text-slate-400"
        >
          正在加载会话列表...
        </div>
        <div
          v-else-if="groupedHistoryData.length === 0"
          class="py-8 text-center text-[12px] text-slate-400"
        >
          暂无活跃会话，请点击上方「新建」
        </div>
        <TrHistory
          v-else
          :data="groupedHistoryData"
          :selected="activeConvId"
          @item-click="(item: SecOpsHistoryItem) => (activeConvId = item.id)"
        >
          <template #item-prefix="{ item }">
            <MessageSquare class="w-3.5 h-3.5 text-slate-400 shrink-0" />
          </template>
          <template #item-title="{ item }">
            <div class="min-w-0 flex-1">
              <div class="text-[12.5px] font-medium truncate">
                {{ item.title }}
              </div>
              <div class="text-[11px] text-slate-400 truncate">
                {{ item.agentLabel }}
              </div>
            </div>
          </template>
        </TrHistory>
      </div>
    </aside>

    <!-- Main Conversation Stage -->
    <section class="flex-1 flex flex-col min-w-0 min-h-0 bg-[#f5f7fb] dark:bg-[#111318]">
      <!-- Conversation Top Header -->
      <div
        class="h-12 shrink-0 px-5 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-3"
      >
        <div class="flex items-center gap-2.5 min-w-0">
          <span class="font-semibold text-[14px] truncate">
            {{ activeConversation?.title || '安全运营多 Agent 工作台' }}
          </span>
          <span
            v-if="activeAgent"
            class="px-2 py-0.5 rounded text-[11.5px] font-medium bg-[#1476ff]/10 text-[#1476ff] dark:bg-[#3b8bff]/15 dark:text-[#7ab2ff] shrink-0"
          >
            {{ activeAgent.display_name }} · {{ activeAgent.name }}
          </span>
          <span
            v-if="activeAgent"
            :class="[
              'px-2 py-0.5 rounded text-[11px] shrink-0',
              activeAgent.runtime_status === 'running'
                ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
                : activeAgent.runtime_status === 'pending_recycle'
                  ? 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300'
                  : 'bg-slate-100 text-slate-600 dark:bg-[#232836] dark:text-slate-300',
            ]"
          >
            {{
              activeAgent.runtime_status === 'running'
                ? 'ACP 运行中'
                : activeAgent.runtime_status === 'pending_recycle'
                  ? '配置待排空生效'
                  : 'ACP 未启动（按需拉起）'
            }}
          </span>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <button
            type="button"
            class="inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11.5px] bg-amber-50 dark:bg-amber-950/30 text-amber-700 dark:text-amber-300 border border-amber-200/70 dark:border-amber-800/40 hover:bg-amber-100/70"
            title="当前为 v1.2 YOLO 模式：无审批拦截，全部工具调用记入 permission_log"
            @click="emit('open-audit')"
          >
            <ShieldAlert class="w-3.5 h-3.5" />
            <span>YOLO 自动放行 · 全量审计</span>
          </button>

          <button
            v-if="activeConversation"
            type="button"
            class="h-7 px-2.5 rounded border border-slate-200 dark:border-[#323846] text-[12px] text-[#1476ff] dark:text-[#6ea8ff] hover:bg-[#1476ff]/8 inline-flex items-center gap-1"
            title="以当前会话或告警为上下文发起多智能体协作任务"
            @click="
              emit('promote-swarm', {
                action: 'create',
                sourceType: activeConversation.source_type,
                sourceId: activeConversation.source_id || undefined,
                title: `协作研判 · ${activeConversation.title}`,
                background: messages
                  .filter((m) => m.event_type === 'text' && m.content)
                  .slice(-4)
                  .map((m) => `[${m.role}] ${(m.content || '').slice(0, 300)}`)
                  .join('\n'),
              })
            "
          >
            <Network class="w-3.5 h-3.5" />
            <span>转协作任务</span>
          </button>

          <button
            v-if="activeConversation"
            type="button"
            class="h-7 px-2.5 rounded border border-slate-200 dark:border-[#323846] text-[12px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-[#222733] inline-flex items-center gap-1"
            @click="handleArchiveActive"
          >
            <Archive class="w-3.5 h-3.5" />
            归档
          </button>
        </div>
      </div>

      <!-- Cold-Start / Error Banners -->
      <div
        v-if="runtimeNotice"
        class="px-5 py-2 bg-blue-50 dark:bg-blue-950/30 border-b border-blue-200/70 dark:border-blue-800/40 text-[12.5px] text-blue-700 dark:text-blue-300 flex items-center gap-2 shrink-0"
      >
        <Loader2 class="w-3.5 h-3.5 animate-spin shrink-0" />
        <span>{{ runtimeNotice }}</span>
      </div>
      <div
        v-if="wsErrorBanner"
        class="px-5 py-2.5 bg-rose-50 dark:bg-rose-950/30 border-b border-rose-200/70 dark:border-rose-800/40 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-center justify-between gap-2 shrink-0"
      >
        <div class="flex items-center gap-2">
          <AlertTriangle class="w-4 h-4 shrink-0" />
          <span>
            <strong>[{{ wsErrorBanner.code }}]</strong> {{ wsErrorBanner.message }}
          </span>
        </div>
        <button
          type="button"
          class="text-[12px] underline"
          @click="wsErrorBanner = null"
        >
          关闭
        </button>
      </div>

      <!-- Message Stream -->
      <div
        ref="bubbleListRef"
        class="flex-1 min-h-0 overflow-y-auto px-6 py-5"
      >
        <div class="max-w-4xl mx-auto space-y-4">
          <div
            v-if="loadingMessages"
            class="py-12 text-center text-[13px] text-slate-400"
          >
            正在从桥接层本地库回放历史消息...
          </div>

          <div
            v-else-if="messages.length === 0"
            class="py-10 flex flex-col items-center text-center gap-5"
          >
            <div class="space-y-1.5">
              <h3 class="text-[16px] font-semibold">
                {{ activeAgent?.display_name || '安全运营智能体' }} 已就绪
              </h3>
              <p class="text-[13px] text-slate-500 dark:text-slate-400 max-w-lg">
                {{ activeAgent?.description || '支持基于 OpenViking 知识库与最小化只读工具集开展流式安全分析。' }}
              </p>
            </div>
            <TrPrompts
              :items="starterPrompts"
              wrap
              @item-click="(_ev: MouseEvent, item: PromptProps) => handleSend(String(item.description || item.label || ''))"
            />
          </div>

          <template v-else>
            <div
              v-for="msg in messages"
              :key="msg.id"
              class="space-y-2"
            >
              <!-- Tool Call Card (collapsed summary by default; full output fetched on demand) -->
              <div
                v-if="msg.event_type === 'tool_call'"
                class="ml-10 rounded-lg bg-white dark:bg-[#1a1e28] border border-slate-200 dark:border-[#2e3545] overflow-hidden"
              >
                <div
                  class="px-3.5 py-2.5 flex items-center justify-between gap-2 text-[12.5px]"
                >
                  <div class="flex items-center gap-2 min-w-0">
                    <Wrench class="w-3.5 h-3.5 text-[#1476ff] shrink-0" />
                    <span class="font-mono font-semibold text-slate-800 dark:text-slate-100">
                      {{ msg.tool_name }}
                    </span>
                    <span
                      v-if="msg.status === 'running'"
                      class="inline-flex items-center gap-1 text-[11.5px] text-blue-600 dark:text-blue-400"
                    >
                      <Loader2 class="w-3 h-3 animate-spin" />
                      执行中
                    </span>
                    <span
                      v-else
                      class="inline-flex items-center gap-1 text-[11.5px] text-emerald-600 dark:text-emerald-400"
                    >
                      <CheckCircle2 class="w-3 h-3" />
                      已放行完成
                    </span>
                    <span class="text-[11.5px] text-slate-400 truncate hidden sm:inline">
                      {{ msg.args_summary }}
                    </span>
                  </div>

                  <button
                    v-if="msg.has_full_output"
                    type="button"
                    class="inline-flex items-center gap-1 text-[11.5px] text-[#1476ff] hover:underline shrink-0"
                    @click="toggleToolFullOutput(msg.id)"
                  >
                    <FileJson class="w-3.5 h-3.5" />
                    <span>{{ expandedTools[msg.id] ? '收起全文' : '按需查看全文' }}</span>
                    <ChevronDown v-if="expandedTools[msg.id]" class="w-3.5 h-3.5" />
                    <ChevronRight v-else class="w-3.5 h-3.5" />
                  </button>
                </div>

                <div
                  class="px-3.5 pb-2.5 text-[12px] text-slate-600 dark:text-slate-300"
                >
                  {{ msg.result_summary }}
                </div>

                <div
                  v-if="expandedTools[msg.id]"
                  class="px-3.5 py-2.5 border-t border-slate-200 dark:border-[#2e3545] bg-slate-50 dark:bg-[#13161e]"
                >
                  <div
                    v-if="loadingToolOutput[msg.id]"
                    class="text-[12px] text-slate-400"
                  >
                    正在按需拉取工具完整输出...
                  </div>
                  <pre
                    v-else
                    class="text-[11.5px] font-mono whitespace-pre-wrap break-all text-slate-700 dark:text-slate-200 max-h-60 overflow-y-auto"
                  >{{ fullToolOutputs[msg.id] }}</pre>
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
                <div class="text-[13.5px] leading-6">
                  <RichText :text="msg.content || ''" />
                </div>
              </TrBubble>
            </div>
          </template>
        </div>
      </div>

      <!-- Minimal Composer (TinyRobot TrSender; no attachments/voice/extensions/context-usage) -->
      <div
        class="shrink-0 px-6 pb-4 pt-2 bg-[#f5f7fb] dark:bg-[#111318]"
      >
        <div class="max-w-4xl mx-auto">
          <div
            v-if="isStreaming"
            class="mb-2 flex items-center justify-center"
          >
            <button
              type="button"
              class="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-md bg-white dark:bg-[#1d212c] border border-slate-300 dark:border-[#394152] text-[12.5px] font-medium text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/30 shadow-xs"
              @click="handleCancelTurn"
            >
              <Square class="w-3 h-3 fill-current" />
              停止生成（中断当前回合）
            </button>
          </div>

          <TrSender
            v-model="inputValue"
            mode="multiple"
            :auto-size="{ minRows: 2, maxRows: 5 }"
            :loading="isStreaming"
            :disabled="syncingHistory || loadingMessages"
            placeholder="输入安全告警、资产主机或运维咨询问题，按 Enter 发送（通过平台 WS 1:1 透传至 ACP 进程）..."
            @submit="handleSend"
          >
            <template #footer>
              <div
                class="flex items-center justify-between text-[11.5px] text-slate-400 pt-1"
              >
                <div class="flex items-center gap-2">
                  <Clock class="w-3 h-3" />
                  <span>
                    WS 通道：{{
                      syncingHistory
                        ? '正在同步历史消息...'
                        : wsState === 'open'
                          ? '已连接（seq 游标防丢帧）'
                          : wsState === 'reconnecting'
                            ? '断线重连中...'
                            : '准备中'
                    }}
                  </span>
                </div>
                <button
                  v-if="activeConvId"
                  type="button"
                  class="inline-flex items-center gap-1 hover:text-[#1476ff]"
                  @click="openConversation(activeConvId)"
                >
                  <RefreshCw class="w-3 h-3" />
                  重新同步历史
                </button>
              </div>
            </template>
          </TrSender>
        </div>
      </div>
    </section>
  </div>
</template>
