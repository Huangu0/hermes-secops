<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import {
  BookOpen,
  Database,
  FileText,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  X,
} from 'lucide-vue-next';
import { platformApi } from '../api/endpoints';
import type {
  KnowledgeBaseItem,
  OpenVikingMemoryItem,
  ProfileItem,
  RecallHitItem,
} from '../types';

const props = defineProps<{
  initialTab?: 'kb' | 'memory';
  initialProfile?: string;
}>();

const emit = defineEmits<{
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const activeTab = ref<'kb' | 'memory'>(props.initialTab || 'kb');
const loading = ref(true);

const knowledgeBases = ref<KnowledgeBaseItem[]>([]);
const selectedKbId = ref<string>('');
const profiles = ref<ProfileItem[]>([]);
const selectedMemoryProfile = ref<string>(props.initialProfile || 'incident-triage');
const memories = ref<OpenVikingMemoryItem[]>([]);
const memoryVikingUri = ref('');
const loadingMemories = ref(false);

// Recall debugger & L1/L2 progressive drill-down
const recallQuery = ref('PowerShell 异常外联 处置手册');
const recallProfileFilter = ref<string>('incident-triage');
const recallHits = ref<RecallHitItem[]>([]);
const recalling = ref(false);
const drillLoading = ref(false);
const drillPreview = ref<{
  uri: string;
  layer: 'L1_overview' | 'L2_detail';
  title: string;
  body: string;
  source: string;
} | null>(null);

// Upload state
const fileInputRef = ref<HTMLInputElement | null>(null);
const uploading = ref(false);

// Create KB Modal
const showCreateKb = ref(false);
const kbForm = ref({ name: '', description: '' });

const activeKb = computed(
  () =>
    knowledgeBases.value.find((k) => k.id === selectedKbId.value) ||
    knowledgeBases.value[0]
);

async function loadInitial() {
  loading.value = true;
  try {
    const [kRes, pRes] = await Promise.all([
      platformApi.listKnowledgeBases(),
      platformApi.listProfiles(),
    ]);
    knowledgeBases.value = kRes.items;
    profiles.value = pRes.items;
    if (knowledgeBases.value.length > 0 && !selectedKbId.value) {
      selectedKbId.value = knowledgeBases.value[0].id;
    }
    if (props.initialProfile) {
      selectedMemoryProfile.value = props.initialProfile;
    } else if (
      profiles.value.length > 0 &&
      !profiles.value.some((p) => p.name === selectedMemoryProfile.value)
    ) {
      selectedMemoryProfile.value = profiles.value[0].name;
    }
    await loadMemories();
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载知识库失败', 'warn');
  } finally {
    loading.value = false;
  }
}

async function loadMemories() {
  if (!selectedMemoryProfile.value) return;
  loadingMemories.value = true;
  try {
    const res = await platformApi.listProfileMemories(
      selectedMemoryProfile.value
    );
    memories.value = res.items;
    memoryVikingUri.value = res.viking_uri;
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载记忆失败', 'warn');
  } finally {
    loadingMemories.value = false;
  }
}

watch(
  () => props.initialTab,
  (val) => {
    if (val) activeTab.value = val;
  }
);

watch(
  () => props.initialProfile,
  (val) => {
    if (val) selectedMemoryProfile.value = val;
  }
);

watch(selectedMemoryProfile, () => {
  loadMemories();
});

async function handleCreateKb() {
  if (!kbForm.value.name.trim()) {
    emit('toast', '请填写知识库名称', 'warn');
    return;
  }
  try {
    const { knowledge_base } = await platformApi.createKnowledgeBase({
      name: kbForm.value.name.trim(),
      description: kbForm.value.description.trim(),
    });
    knowledgeBases.value = [knowledge_base, ...knowledgeBases.value];
    selectedKbId.value = knowledge_base.id;
    showCreateKb.value = false;
    kbForm.value = { name: '', description: '' };
    emit('toast', `已在 OpenViking 创建知识库「${knowledge_base.name}」`, 'success');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '建库失败', 'warn');
  }
}

async function handleFileSelected(evt: Event) {
  const input = evt.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !activeKb.value) return;
  if (file.size > 50 * 1024 * 1024) {
    emit('toast', '单文件超过平台上限（50 MB）', 'warn');
    input.value = '';
    return;
  }
  uploading.value = true;
  try {
    const { document } = await platformApi.uploadKbDocument(
      activeKb.value.id,
      file
    );
    knowledgeBases.value = knowledgeBases.value.map((k) =>
      k.id === activeKb.value!.id
        ? { ...k, documents: [document, ...k.documents] }
        : k
    );
    emit(
      'toast',
      `文档「${document.filename}」已流式上传至 OpenViking 并完成切片索引（${document.chunks} 片段）`,
      'success'
    );
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '上传失败', 'warn');
  } finally {
    uploading.value = false;
    input.value = '';
  }
}

async function handleDeleteDoc(docId: string) {
  if (!activeKb.value) return;
  try {
    await platformApi.deleteKbDocument(activeKb.value.id, docId);
    knowledgeBases.value = knowledgeBases.value.map((k) =>
      k.id === activeKb.value!.id
        ? { ...k, documents: k.documents.filter((d) => d.id !== docId) }
        : k
    );
    emit('toast', '已从 OpenViking 删除该文档', 'warn');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '删除失败', 'warn');
  }
}

async function handleReindex() {
  if (!activeKb.value) return;
  try {
    const res = await platformApi.reindexKb(activeKb.value.id);
    emit('toast', res.message, 'info');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '重索引失败', 'warn');
  }
}

async function handleRecall() {
  if (!recallQuery.value.trim()) return;
  recalling.value = true;
  try {
    const res = await platformApi.recallKb({
      query: recallQuery.value.trim(),
      profile: recallProfileFilter.value || undefined,
    });
    recallHits.value = res.hits;
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '检索失败', 'warn');
  } finally {
    recalling.value = false;
  }
}

async function handleInspectLayer(
  uri: string,
  layer: 'L1' | 'L2',
  profile?: string
) {
  drillLoading.value = true;
  try {
    if (layer === 'L1') {
      const res = await platformApi.overviewKbDoc({ uri, profile });
      drillPreview.value = {
        uri: res.uri,
        layer: res.layer,
        title: `L1 概览 · ${res.filename}`,
        body: res.overview,
        source: res.source,
      };
    } else {
      const res = await platformApi.readKbDoc({ uri, profile });
      drillPreview.value = {
        uri: res.uri,
        layer: res.layer,
        title: `L2 原文 · ${res.filename}${res.truncated ? '（已截断）' : ''}`,
        body: res.content,
        source: res.source,
      };
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '读取 L1/L2 内容失败', 'warn');
  } finally {
    drillLoading.value = false;
  }
}

async function handleDeleteMemory(memoryId: string) {
  try {
    await platformApi.deleteProfileMemory(
      selectedMemoryProfile.value,
      memoryId
    );
    memories.value = memories.value.filter((m) => m.id !== memoryId);
    emit('toast', '已清理该条 OpenViking 长期记忆', 'warn');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '清理失败', 'warn');
  }
}

onMounted(() => {
  loadInitial();
});
</script>

<template>
  <div class="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden bg-[#f5f7fb] dark:bg-[#111318]">
    <!-- Header -->
    <div
      class="px-6 py-4 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-3 shrink-0"
    >
      <div>
        <h1 class="text-[16px] font-semibold">
          知识库与长期记忆（OpenViking 独立服务）
        </h1>
        <p class="text-[12.5px] text-slate-500 dark:text-slate-400 mt-0.5">
          OpenViking 统一承载非结构化文档与 per-agent 长期记忆（已关闭 Hermes 原生 MEMORY.md 防双写漂移）；结构化 IOC/资产表仍保留在平台 MySQL。
        </p>
      </div>
      <div class="flex items-center gap-2">
        <button
          v-if="activeTab === 'kb'"
          type="button"
          class="h-9 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[13px] font-medium inline-flex items-center gap-1.5"
          @click="showCreateKb = true"
        >
          <Plus class="w-4 h-4" />
          新建知识库
        </button>
      </div>
    </div>

    <!-- Tabs -->
    <div
      class="px-6 pt-2 bg-white dark:bg-[#161920] border-b border-slate-200 dark:border-[#2a2f3c] flex gap-5 text-[13px] shrink-0"
    >
      <button
        type="button"
        :class="[
          'pb-2.5 border-b-2 font-medium inline-flex items-center gap-1.5',
          activeTab === 'kb'
            ? 'border-[#1476ff] text-[#1476ff]'
            : 'border-transparent text-slate-500',
        ]"
        @click="activeTab = 'kb'"
      >
        <BookOpen class="w-4 h-4" />
        共享知识库（viking://resources/）
      </button>
      <button
        type="button"
        :class="[
          'pb-2.5 border-b-2 font-medium inline-flex items-center gap-1.5',
          activeTab === 'memory'
            ? 'border-[#1476ff] text-[#1476ff]'
            : 'border-transparent text-slate-500',
        ]"
        @click="activeTab = 'memory'"
      >
        <Database class="w-4 h-4" />
        Agent 长期记忆（viking://user/&lt;profile&gt;/memories/）
      </button>
    </div>

    <!-- Tab 1: Knowledge Base -->
    <div
      v-if="activeTab === 'kb'"
      class="flex-1 min-h-0 flex flex-col lg:flex-row overflow-hidden"
    >
      <!-- Left KB List -->
      <aside
        class="w-full lg:w-[290px] shrink-0 bg-white dark:bg-[#181b22] border-r border-slate-200 dark:border-[#2a2f3c] p-3 overflow-y-auto space-y-2"
      >
        <div
          v-for="kb in knowledgeBases"
          :key="kb.id"
          :class="[
            'p-3 rounded-lg border cursor-pointer transition-colors',
            activeKb?.id === kb.id
              ? 'border-[#1476ff] bg-[#1476ff]/6'
              : 'border-slate-200 dark:border-[#2a2f3c] hover:bg-slate-50 dark:hover:bg-[#1f2430]',
          ]"
          @click="selectedKbId = kb.id"
        >
          <div class="font-medium text-[13.5px]">{{ kb.name }}</div>
          <div class="font-mono text-[11px] text-slate-400 truncate mt-0.5">
            {{ kb.viking_uri }}
          </div>
          <div class="text-[11.5px] text-slate-500 mt-1">
            {{ kb.documents.length }} 篇文档 · {{ kb.status === 'ready' ? '已就绪' : '索引中' }}
          </div>
        </div>
      </aside>

      <!-- Right Docs & Recall Tester -->
      <div class="flex-1 min-w-0 overflow-y-auto p-6 space-y-6">
        <div
          v-if="activeKb"
          class="rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] p-5 space-y-4"
        >
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 class="text-[15px] font-semibold">{{ activeKb.name }}</h2>
              <p class="text-[12px] text-slate-500 mt-0.5">
                {{ activeKb.description }} · <code>{{ activeKb.viking_uri }}</code>
              </p>
            </div>
            <div class="flex items-center gap-2">
              <input
                ref="fileInputRef"
                type="file"
                accept=".pdf,.md,.txt,.docx,.json"
                class="hidden"
                @change="handleFileSelected"
              />
              <button
                type="button"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] inline-flex items-center gap-1"
                @click="handleReindex"
              >
                <RefreshCw class="w-3.5 h-3.5" />
                重索引
              </button>
              <button
                type="button"
                :disabled="uploading"
                class="h-8 px-3.5 rounded-md bg-[#1476ff] text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 disabled:opacity-60"
                @click="fileInputRef?.click()"
              >
                <Upload class="w-3.5 h-3.5" />
                {{ uploading ? '流式上传中...' : '上传文档（≤50MB）' }}
              </button>
            </div>
          </div>

          <div
            v-if="activeKb.documents.length === 0"
            class="py-8 text-center text-[12.5px] text-slate-400"
          >
            暂无文档，点击右上角上传安全处置手册或产品文档。
          </div>

          <div v-else class="divide-y divide-slate-100 dark:divide-[#252a36]">
            <div
              v-for="doc in activeKb.documents"
              :key="doc.id"
              class="py-3 flex items-center justify-between gap-3 text-[13px]"
            >
              <div class="flex items-center gap-2.5 min-w-0">
                <FileText class="w-4 h-4 text-[#1476ff] shrink-0" />
                <div class="min-w-0">
                  <div class="font-medium truncate">{{ doc.filename }}</div>
                  <div class="text-[11.5px] text-slate-400">
                    {{ doc.size_kb }} KB · {{ doc.chunks }} 个切分片段 · 更新于 {{ doc.updated_at }}
                  </div>
                </div>
              </div>
              <div class="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  :disabled="drillLoading"
                  class="px-2 py-0.5 rounded border border-slate-200 dark:border-[#323846] text-[11px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#232836]"
                  @click="
                    handleInspectLayer(
                      `viking://resources/${activeKb.id}/${doc.filename}`,
                      'L1'
                    )
                  "
                >
                  L1 概览
                </button>
                <button
                  type="button"
                  :disabled="drillLoading"
                  class="px-2 py-0.5 rounded border border-slate-200 dark:border-[#323846] text-[11px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#232836]"
                  @click="
                    handleInspectLayer(
                      `viking://resources/${activeKb.id}/${doc.filename}`,
                      'L2'
                    )
                  "
                >
                  L2 原文
                </button>
                <span class="px-2 py-0.5 rounded text-[11px] bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300">
                  {{ doc.status === 'indexed' ? '已索引' : '解析中' }}
                </span>
                <button
                  type="button"
                  class="p-1.5 text-slate-400 hover:text-rose-500"
                  @click="handleDeleteDoc(doc.id)"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Recall Debugger -->
        <div
          class="rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] p-5 space-y-3"
        >
          <div class="font-semibold text-[14px]">OpenViking 检索召回测试</div>
          <div class="flex flex-wrap gap-2">
            <select
              v-model="recallProfileFilter"
              class="h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] text-[12.5px]"
            >
              <option value="">不限定 Profile（全库检索）</option>
              <option v-for="p in profiles" :key="p.name" :value="p.name">
                限定 {{ p.display_name }} 绑定目录
              </option>
            </select>
            <input
              v-model="recallQuery"
              type="text"
              placeholder="输入安全问题测试命中片段与相似度..."
              class="flex-1 min-w-[200px] h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] text-[13px]"
              @keyup.enter="handleRecall"
            />
            <button
              type="button"
              :disabled="recalling"
              class="h-9 px-4 rounded-md bg-[#1476ff] text-white text-[13px] font-medium inline-flex items-center gap-1.5"
              @click="handleRecall"
            >
              <Search class="w-3.5 h-3.5" />
              {{ recalling ? '检索中...' : '测试召回' }}
            </button>
          </div>

          <div v-if="recallHits.length > 0" class="space-y-2 pt-2">
            <div
              v-for="(hit, idx) in recallHits"
              :key="idx"
              class="p-3 rounded-lg bg-slate-50 dark:bg-[#14171d] border border-slate-200 dark:border-[#2a2f3c] text-[12.5px] space-y-1.5"
            >
              <div class="flex items-center justify-between gap-2 flex-wrap">
                <span class="font-medium text-slate-800 dark:text-slate-100">
                  {{ hit.kb_name }} / {{ hit.filename }}
                </span>
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    :disabled="drillLoading"
                    class="px-2 py-0.5 rounded border border-slate-200 dark:border-[#323846] text-[11px] hover:bg-white dark:hover:bg-[#1e232e]"
                    @click="handleInspectLayer(hit.viking_uri, 'L1', recallProfileFilter || undefined)"
                  >
                    L1 概览
                  </button>
                  <button
                    type="button"
                    :disabled="drillLoading"
                    class="px-2 py-0.5 rounded border border-slate-200 dark:border-[#323846] text-[11px] hover:bg-white dark:hover:bg-[#1e232e]"
                    @click="handleInspectLayer(hit.viking_uri, 'L2', recallProfileFilter || undefined)"
                  >
                    L2 原文
                  </button>
                  <span class="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300 font-mono text-[11px]">
                    score {{ hit.score }}
                  </span>
                </div>
              </div>
              <div class="font-mono text-[11px] text-slate-400">{{ hit.viking_uri }}</div>
              <p class="text-slate-600 dark:text-slate-300">{{ hit.snippet }}</p>
            </div>
          </div>

          <!-- Progressive L1 / L2 Preview -->
          <div
            v-if="drillPreview"
            class="mt-3 rounded-lg border border-[#1476ff]/40 bg-[#1476ff]/4 dark:bg-[#14171d] p-4 space-y-2"
          >
            <div class="flex items-center justify-between gap-2">
              <div>
                <div class="text-[13px] font-semibold text-slate-800 dark:text-slate-100">
                  {{ drillPreview.title }}
                </div>
                <div class="font-mono text-[11px] text-slate-400">
                  {{ drillPreview.uri }} · {{ drillPreview.source }}
                </div>
              </div>
              <button
                type="button"
                class="p-1 text-slate-400 hover:text-slate-600"
                @click="drillPreview = null"
              >
                <X class="w-4 h-4" />
              </button>
            </div>
            <pre
              class="text-[12px] leading-5 whitespace-pre-wrap break-words font-mono bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] rounded p-3 max-h-64 overflow-y-auto text-slate-700 dark:text-slate-200"
            >{{ drillPreview.body }}</pre>
          </div>
        </div>
      </div>
    </div>

    <!-- Tab 2: OpenViking Per-Agent Memories -->
    <div v-else class="flex-1 overflow-y-auto p-6">
      <div class="max-w-5xl mx-auto space-y-4">
        <div
          class="p-3.5 rounded-lg bg-blue-50/80 dark:bg-blue-950/30 border border-blue-200/70 dark:border-blue-800/40 text-[12.5px] text-blue-800 dark:text-blue-200"
        >
          <strong>岗位共享记忆语义（v1.2 §7.2）</strong>：OpenViking 全局单 Account，<code>user = profile 名</code>，不做分析师个人层记忆。同一 Agent 跨分析师共享沉淀经验；请定期巡检清理可能造成跨事件污染的个案条目。
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex items-center gap-2.5">
            <span class="text-[13px] font-medium">选择 Agent（Profile）：</span>
            <select
              v-model="selectedMemoryProfile"
              class="h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#181b22] text-[13px]"
            >
              <option v-for="p in profiles" :key="p.name" :value="p.name">
                {{ p.display_name }} ({{ p.name }})
              </option>
            </select>
            <span class="font-mono text-[12px] text-slate-400">
              {{ memoryVikingUri }}
            </span>
          </div>
          <button
            type="button"
            class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] inline-flex items-center gap-1"
            @click="loadMemories"
          >
            <RefreshCw class="w-3.5 h-3.5" />
            刷新记忆
          </button>
        </div>

        <div v-if="loadingMemories" class="py-12 text-center text-[13px] text-slate-400">
          正在从 OpenViking 读取长期记忆...
        </div>

        <div
          v-else-if="memories.length === 0"
          class="rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] p-10 text-center text-[13px] text-slate-400"
        >
          该 Agent 暂未沉淀长期记忆条目。
        </div>

        <div v-else class="space-y-3">
          <div
            v-for="m in memories"
            :key="m.id"
            class="rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] p-4 flex items-start justify-between gap-4"
          >
            <div class="space-y-1.5 min-w-0 flex-1">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="px-2 py-0.5 rounded bg-indigo-50 text-indigo-700 dark:bg-indigo-950/40 dark:text-indigo-300 text-[11px] font-medium">
                  {{ m.category }}
                </span>
                <span class="font-mono text-[11px] text-slate-400">{{ m.viking_uri }}</span>
                <span class="text-[11px] text-slate-400">
                  来源会话：{{ m.source_conversation_id }} · {{ m.committed_at }}
                </span>
              </div>
              <p class="text-[13px] text-slate-700 dark:text-slate-200 leading-5">
                {{ m.summary }}
              </p>
            </div>

            <button
              type="button"
              class="h-8 px-2.5 rounded border border-rose-200 dark:border-rose-900/50 text-rose-600 text-[12px] hover:bg-rose-50 dark:hover:bg-rose-950/30 inline-flex items-center gap-1 shrink-0"
              @click="handleDeleteMemory(m.id)"
            >
              <Trash2 class="w-3.5 h-3.5" />
              清理
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Create KB Modal -->
    <div
      v-if="showCreateKb"
      class="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4"
      @click.self="showCreateKb = false"
    >
      <div
        class="w-full max-w-md rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] p-5 space-y-4 shadow-2xl text-[13px]"
      >
        <div class="flex items-center justify-between">
          <h3 class="text-[15px] font-semibold">新建 OpenViking 共享知识库</h3>
          <button type="button" @click="showCreateKb = false">
            <X class="w-4 h-4" />
          </button>
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">知识库名称 *</label>
          <input
            v-model="kbForm.name"
            type="text"
            placeholder="如 应急响应演练复盘库"
            class="w-full h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
          />
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">简介</label>
          <textarea
            v-model="kbForm.description"
            rows="3"
            class="w-full p-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
          />
        </div>
        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="h-9 px-4 rounded-md border border-slate-300 dark:border-[#343b4d]"
            @click="showCreateKb = false"
          >
            取消
          </button>
          <button
            type="button"
            class="h-9 px-4 rounded-md bg-[#1476ff] text-white font-medium"
            @click="handleCreateKb"
          >
            创建
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
