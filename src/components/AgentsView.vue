<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Copy,
  Database,
  FolderSearch,
  Layers,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Settings2,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
} from 'lucide-vue-next';
import { platformApi } from '../api/endpoints';
import type {
  KnowledgeBaseItem,
  NativeDiscoveredProfileItem,
  ProfileCreationMode,
  ProfileCreationSourcesPayload,
  ProfileItem,
  ProfilePresetSourceItem,
  ProviderItem,
  SharedSkillItem,
  ToolsetMetadataItem,
} from '../types';

const emit = defineEmits<{
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
  (e: 'start-chat', profileName: string): void;
  (e: 'jump-memory', profileName: string): void;
}>();

const loading = ref(true);
const profiles = ref<ProfileItem[]>([]);
const toolsetsMeta = ref<ToolsetMetadataItem[]>([]);
const sharedSkills = ref<SharedSkillItem[]>([]);
const knowledgeBases = ref<KnowledgeBaseItem[]>([]);
const providers = ref<ProviderItem[]>([]);

// Create Profile Drawer (strictly 1 Agent = 1 Profile, NO lightweight agents)
const showCreateDrawer = ref(false);
const createDrawerTab = ref<'preset' | 'adopt_native' | 'blank'>('preset');
const presetSourceGroup = ref<'builtin' | 'existing'>('builtin');
const loadingSources = ref(false);
const sourcesError = ref<string | null>(null);
const profileSources = ref<ProfileCreationSourcesPayload>({
  builtin_presets: [],
  existing_profiles: [],
  native_profiles: [],
});
const selectedPresetSource = ref<ProfilePresetSourceItem | null>(null);
const selectedNativeSource = ref<NativeDiscoveredProfileItem | null>(null);
const creatingProfile = ref(false);

const DEFAULT_AGENTS_MD =
  '# 职责规范 (AGENTS.md)\n\n- 严格遵循最小权限只读原则，禁止执行阻断或隔离处置动作。\n';
const DEFAULT_SOUL_MD =
  '# 角色定位 (SOUL.md)\n\n你是安全运营平台专职智能体，结论先行、证据链完整。\n';

const createForm = ref({
  name: '',
  display_name: '',
  description: '',
  tier: 'on_demand' as 'resident' | 'on_demand',
  task_concurrency_limit: 4,
  model: 'qwen3-72b-secops',
  provider_id: 'prov-internal-gateway',
  reasoning_effort: 'Medium' as ProfileItem['reasoning_effort'],
  use_default_tools: true,
  enabled_toolsets: [] as string[],
  shared_skills: [] as string[],
  agents_md: DEFAULT_AGENTS_MD,
  soul_md: DEFAULT_SOUL_MD,
  bound_kb_ids: [] as string[],
});

// Capability Config Drawer
const editingProfileName = ref<string | null>(null);
const configTab = ref<'basic' | 'prompts' | 'tools' | 'skills' | 'kb'>('basic');
const configForm = ref({
  display_name: '',
  description: '',
  tier: 'on_demand' as 'resident' | 'on_demand',
  task_concurrency_limit: 4,
  model: 'qwen3-72b-secops',
  reasoning_effort: 'Medium' as ProfileItem['reasoning_effort'],
  agents_md: '',
  soul_md: '',
  enabled_toolsets: [] as string[],
  shared_skills: [] as string[],
  bound_kb_ids: [] as string[],
});
const savingConfig = ref(false);
const syncingSkills = ref(false);
const pendingRestartBanner = ref<string | null>(null);

// Secondary confirm dialog for immediate restart when active sessions > 0
const restartConfirmTarget = ref<ProfileItem | null>(null);

const editingProfile = computed(
  () => profiles.value.find((p) => p.name === editingProfileName.value) || null
);

const allModels = computed(() =>
  providers.value.flatMap((p) =>
    p.models
      .filter((m) => m.capability === '对话推理' && m.enabled)
      .map((m) => ({ id: m.id, label: `${m.display_name} (${p.name})` }))
  )
);

const hasHighRiskToolSelected = computed(() => {
  const highIds = new Set(
    toolsetsMeta.value.filter((t) => t.risk_level === 'high').map((t) => t.id)
  );
  return configForm.value.enabled_toolsets.some((id) => highIds.has(id));
});

const hasHighRiskCreateToolSelected = computed(() => {
  const highIds = new Set(
    toolsetsMeta.value.filter((t) => t.risk_level === 'high').map((t) => t.id)
  );
  return createForm.value.enabled_toolsets.some((id) => highIds.has(id));
});

const existingProfileNames = computed(
  () => new Set(profiles.value.map((p) => p.name.toLowerCase()))
);

const createSlugConflict = computed(() => {
  const slug = createForm.value.name.trim().toLowerCase();
  if (!slug) return false;
  return existingProfileNames.value.has(slug);
});

const createSlugLocked = computed(
  () =>
    createDrawerTab.value === 'adopt_native' &&
    Boolean(selectedNativeSource.value?.in_place_adopt)
);

const activePresetList = computed(() =>
  presetSourceGroup.value === 'builtin'
    ? profileSources.value.builtin_presets
    : profileSources.value.existing_profiles
);

const unmanagedNativeCount = computed(
  () => profileSources.value.native_profiles.filter((n) => !n.already_managed).length
);

const activeSourceLabel = computed(() => {
  if (createDrawerTab.value === 'preset' && selectedPresetSource.value) {
    return selectedPresetSource.value.source_kind === 'existing_profile'
      ? `克隆已有智能体：${selectedPresetSource.value.display_name} (${selectedPresetSource.value.source_profile})`
      : `内置预设蓝图：${selectedPresetSource.value.display_name}`;
  }
  if (createDrawerTab.value === 'adopt_native' && selectedNativeSource.value) {
    return `原生 Hermes Profile：${selectedNativeSource.value.display_label}`;
  }
  return '';
});

const createSubmitLabel = computed(() => {
  if (creatingProfile.value) return '正在创建...';
  if (createDrawerTab.value === 'adopt_native') return '纳管并创建 Profile';
  if (createDrawerTab.value === 'preset' && selectedPresetSource.value) {
    return selectedPresetSource.value.source_kind === 'existing_profile'
      ? '克隆创建 Profile'
      : '基于预设创建 Profile';
  }
  return '创建空白 Profile';
});

async function loadData() {
  loading.value = true;
  try {
    const [pRes, tRes, sRes, kRes, provRes] = await Promise.all([
      platformApi.listProfiles(),
      platformApi.listToolsetMetadata(),
      platformApi.listSharedSkills(),
      platformApi.listKnowledgeBases(),
      platformApi.listProviders(),
    ]);
    profiles.value = pRes.items;
    toolsetsMeta.value = tRes.items;
    sharedSkills.value = sRes.items;
    knowledgeBases.value = kRes.items;
    providers.value = provRes.items;
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '加载智能体列表失败', 'warn');
  } finally {
    loading.value = false;
  }
}

function openConfigDrawer(p: ProfileItem) {
  editingProfileName.value = p.name;
  configTab.value = 'basic';
  pendingRestartBanner.value = p.runtime.pending_config_change
    ? '该 Profile 存在待生效配置，将在会话排空后生效或点击下方立即重启。'
    : null;
  configForm.value = {
    display_name: p.display_name,
    description: p.description,
    tier: p.tier,
    task_concurrency_limit: p.task_concurrency_limit,
    model: p.model,
    reasoning_effort: p.reasoning_effort,
    agents_md: p.agents_md,
    soul_md: p.soul_md,
    enabled_toolsets: [...p.enabled_toolsets],
    shared_skills: [...p.shared_skills],
    bound_kb_ids: [...p.bound_kb_ids],
  };
}

function toggleArrayItem(arr: string[], val: string) {
  const idx = arr.indexOf(val);
  if (idx >= 0) arr.splice(idx, 1);
  else arr.push(val);
}

function applyDefaultTools() {
  const defaults = toolsetsMeta.value.filter((t) => t.is_default).map((t) => t.id);
  const merged = new Set([...configForm.value.enabled_toolsets, ...defaults]);
  configForm.value.enabled_toolsets = Array.from(merged);
  emit('toast', `已勾选 ${defaults.length} 项平台默认只读工具`, 'info');
}

function defaultToolIds(): string[] {
  return toolsetsMeta.value.filter((t) => t.is_default).map((t) => t.id);
}

function buildNonConflictingSlug(baseSlug: string): string {
  const clean = baseSlug.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'agent-profile';
  if (!existingProfileNames.value.has(clean)) return clean;
  for (let i = 2; i <= 99; i++) {
    const candidate = `${clean}-${i}`;
    if (!existingProfileNames.value.has(candidate)) return candidate;
  }
  return `${clean}-${Date.now().toString().slice(-4)}`;
}

function resetCreateFormToBlank() {
  selectedPresetSource.value = null;
  selectedNativeSource.value = null;
  createForm.value = {
    name: '',
    display_name: '',
    description: '',
    tier: 'on_demand',
    task_concurrency_limit: 4,
    model: allModels.value[0]?.id || 'qwen3-72b-secops',
    provider_id: 'prov-internal-gateway',
    reasoning_effort: 'Medium',
    use_default_tools: true,
    enabled_toolsets: defaultToolIds(),
    shared_skills: [],
    agents_md: DEFAULT_AGENTS_MD,
    soul_md: DEFAULT_SOUL_MD,
    bound_kb_ids: [],
  };
}

function applyPresetSource(src: ProfilePresetSourceItem) {
  selectedPresetSource.value = src;
  selectedNativeSource.value = null;
  const availableModelIds = new Set(allModels.value.map((m) => m.id));
  const resolvedModel =
    availableModelIds.size === 0 || availableModelIds.has(src.model)
      ? src.model
      : allModels.value[0].id;
  const existingSkillNames = new Set(sharedSkills.value.map((s) => s.name));
  const existingKbIds = new Set(knowledgeBases.value.map((k) => k.id));

  createForm.value = {
    name: buildNonConflictingSlug(src.suggested_slug),
    display_name:
      src.source_kind === 'existing_profile'
        ? `${src.display_name}（派生）`
        : src.display_name,
    description: src.description,
    tier: src.tier,
    task_concurrency_limit: src.task_concurrency_limit,
    model: resolvedModel,
    provider_id: src.provider_id || 'prov-internal-gateway',
    reasoning_effort: src.reasoning_effort,
    use_default_tools: false,
    enabled_toolsets: [...src.enabled_toolsets],
    shared_skills: src.shared_skills.filter(
      (s) => existingSkillNames.size === 0 || existingSkillNames.has(s)
    ),
    agents_md: src.agents_md,
    soul_md: src.soul_md,
    bound_kb_ids: src.bound_kb_ids.filter(
      (k) => existingKbIds.size === 0 || existingKbIds.has(k)
    ),
  };
}

function applyNativeSource(item: NativeDiscoveredProfileItem) {
  if (item.already_managed) return;
  selectedNativeSource.value = item;
  selectedPresetSource.value = null;
  const pf = item.prefill;
  const availableModelIds = new Set(allModels.value.map((m) => m.id));
  const resolvedModel =
    availableModelIds.size === 0 || availableModelIds.has(pf.model)
      ? pf.model
      : allModels.value[0].id;

  createForm.value = {
    name: item.in_place_adopt ? item.slug : buildNonConflictingSlug(pf.name || item.slug),
    display_name: pf.display_name,
    description: pf.description,
    tier: pf.tier,
    task_concurrency_limit: pf.task_concurrency_limit,
    model: resolvedModel,
    provider_id: pf.provider_id || 'prov-internal-gateway',
    reasoning_effort: pf.reasoning_effort,
    use_default_tools: false,
    enabled_toolsets: [...pf.enabled_toolsets],
    shared_skills: [...pf.shared_skills],
    agents_md: pf.agents_md,
    soul_md: pf.soul_md,
    bound_kb_ids: [...pf.bound_kb_ids],
  };
}

function resetToSelectedSource() {
  if (createDrawerTab.value === 'preset' && selectedPresetSource.value) {
    applyPresetSource(selectedPresetSource.value);
    emit('toast', '已恢复当前来源的默认预填配置', 'info');
  } else if (createDrawerTab.value === 'adopt_native' && selectedNativeSource.value) {
    applyNativeSource(selectedNativeSource.value);
    emit('toast', '已恢复原生 Profile 解析出的默认配置', 'info');
  }
}

function applyDefaultCreateTools() {
  createForm.value.enabled_toolsets = defaultToolIds();
  emit('toast', `已恢复 ${createForm.value.enabled_toolsets.length} 项平台默认只读工具`, 'info');
}

async function loadProfileCreationSources() {
  loadingSources.value = true;
  sourcesError.value = null;
  try {
    profileSources.value = await platformApi.listProfileCreationSources();
  } catch (err) {
    sourcesError.value =
      err instanceof Error ? err.message : '加载内置预设与原生 Profile 来源失败';
  } finally {
    loadingSources.value = false;
  }
}

async function openCreateDrawer(initialTab: 'preset' | 'adopt_native' | 'blank' = 'preset') {
  createDrawerTab.value = initialTab;
  presetSourceGroup.value = 'builtin';
  resetCreateFormToBlank();
  showCreateDrawer.value = true;
  await loadProfileCreationSources();
}

function switchCreateTab(tab: 'preset' | 'adopt_native' | 'blank') {
  createDrawerTab.value = tab;
  if (tab === 'blank') {
    resetCreateFormToBlank();
  } else if (tab === 'preset') {
    selectedNativeSource.value = null;
  } else if (tab === 'adopt_native') {
    selectedPresetSource.value = null;
  }
}

function jumpToManagedProfile(slug: string) {
  const existing = profiles.value.find((p) => p.name === slug);
  if (!existing) return;
  showCreateDrawer.value = false;
  openConfigDrawer(existing);
}

async function handleCreateProfile() {
  const slug = createForm.value.name.trim().toLowerCase();
  const displayName = createForm.value.display_name.trim();
  if (createDrawerTab.value === 'adopt_native' && !selectedNativeSource.value) {
    emit('toast', '请先在上方选择一个未纳管的原生 Hermes Profile', 'warn');
    return;
  }
  if (!slug || !displayName) {
    emit('toast', '请填写 Profile 标识与智能体显示名称', 'warn');
    return;
  }
  if (!/^[a-z0-9][a-z0-9_-]{0,62}$/.test(slug)) {
    emit('toast', 'Profile 标识仅允许小写字母、数字、中划线或下划线（如 phishing-analyst）', 'warn');
    return;
  }
  if (createSlugConflict.value) {
    emit('toast', `Profile 标识 [${slug}] 已存在，请更换一个新的唯一标识`, 'warn');
    return;
  }

  let creationMode: ProfileCreationMode = 'blank';
  let sourceRef: string | undefined;
  if (createDrawerTab.value === 'adopt_native' && selectedNativeSource.value) {
    creationMode = 'adopt_native';
    sourceRef = selectedNativeSource.value.native_id;
  } else if (createDrawerTab.value === 'preset' && selectedPresetSource.value) {
    creationMode =
      selectedPresetSource.value.source_kind === 'existing_profile' ? 'clone' : 'preset';
    sourceRef = selectedPresetSource.value.preset_id;
  }

  creatingProfile.value = true;
  try {
    const res = await platformApi.createProfile({
      ...createForm.value,
      name: slug,
      display_name: displayName,
      enabled_toolsets: [...createForm.value.enabled_toolsets],
      shared_skills: [...createForm.value.shared_skills],
      bound_kb_ids: [...createForm.value.bound_kb_ids],
      creation_mode: creationMode,
      source_ref: sourceRef,
    });
    profiles.value = [...profiles.value, res.profile];
    showCreateDrawer.value = false;
    resetCreateFormToBlank();
    const modeHint =
      creationMode === 'adopt_native'
        ? '已纳管原生 Profile'
        : creationMode === 'clone'
          ? '已克隆创建 Profile'
          : creationMode === 'preset'
            ? '已基于内置预设创建 Profile'
            : '已新建 Profile';
    emit('toast', `${modeHint} [${res.profile.name}] 并生成 Git 快照`, 'success');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '创建失败', 'warn');
  } finally {
    creatingProfile.value = false;
  }
}

async function handleSaveConfig() {
  if (!editingProfileName.value) return;
  savingConfig.value = true;
  try {
    const { profile } = await platformApi.updateProfile(
      editingProfileName.value,
      configForm.value
    );
    profiles.value = profiles.value.map((p) =>
      p.name === profile.name ? profile : p
    );
    pendingRestartBanner.value =
      '已保存并自动记录 Git 快照与审计；配置将于该 Agent 下次启动/会话排空后生效，或点击“立即重启生效”。';
    emit('toast', `Profile [${profile.name}] 配置已保存`, 'success');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '保存失败', 'warn');
  } finally {
    savingConfig.value = false;
  }
}

async function handleSyncSharedSkills() {
  if (!editingProfileName.value) return;
  syncingSkills.value = true;
  try {
    // Save current checkbox selection first, then trigger mirror sync
    await platformApi.updateProfile(editingProfileName.value, {
      shared_skills: configForm.value.shared_skills,
    });
    const res = await platformApi.syncProfileSkills(editingProfileName.value);
    profiles.value = profiles.value.map((p) =>
      p.name === res.profile.name ? res.profile : p
    );
    pendingRestartBanner.value = `已完成共享技能镜像同步（快照 ${res.snapshot_id}），将于下次重启或排空后生效。`;
    emit('toast', `已同步 ${res.synced_skills.length} 个 OpenViking 共享技能`, 'success');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '同步失败', 'warn');
  } finally {
    syncingSkills.value = false;
  }
}

function requestRestartProfile(p: ProfileItem) {
  if (p.runtime.active_sessions > 0 || p.runtime.active_tasks > 0) {
    restartConfirmTarget.value = p;
  } else {
    executeRestartProfile(p.name);
  }
}

async function executeRestartProfile(name: string) {
  restartConfirmTarget.value = null;
  try {
    const { profile } = await platformApi.restartProfile(name);
    profiles.value = profiles.value.map((p) =>
      p.name === profile.name ? profile : p
    );
    if (editingProfileName.value === name) {
      pendingRestartBanner.value = null;
    }
    emit(
      'toast',
      `Profile [${name}] ACP 进程已重启生效（新 PID ${profile.runtime.pid}）`,
      'success'
    );
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '重启失败', 'warn');
  }
}

async function handleToggleEnabled(p: ProfileItem) {
  try {
    const { profile } = await platformApi.updateProfile(p.name, {
      enabled: !p.enabled,
    });
    profiles.value = profiles.value.map((x) =>
      x.name === profile.name ? profile : x
    );
    emit(
      'toast',
      profile.enabled ? `已启用「${profile.display_name}」` : `已停用「${profile.display_name}」`,
      'info'
    );
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '操作失败', 'warn');
  }
}

async function handleDeleteProfile(p: ProfileItem) {
  try {
    await platformApi.deleteProfile(p.name);
    profiles.value = profiles.value.filter((x) => x.name !== p.name);
    emit('toast', `已删除 Profile [${p.name}]（已自动备份快照）`, 'warn');
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '删除失败', 'warn');
  }
}

onMounted(() => {
  loadData();
});
</script>

<template>
  <div class="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden bg-[#f5f7fb] dark:bg-[#111318]">
    <!-- Top Header -->
    <div
      class="px-6 py-4 bg-white dark:bg-[#181b22] border-b border-slate-200 dark:border-[#2a2f3c] flex flex-wrap items-center justify-between gap-3 shrink-0"
    >
      <div>
        <h1 class="text-[16px] font-semibold">
          智能体管理（1 Agent = 1 Hermes Profile）
        </h1>
        <p class="text-[12.5px] text-slate-500 dark:text-slate-400 mt-0.5">
          配置事实源位于 Hermes Profile（Dashboard API 代理 + Git 快照兜底）；所有变更在会话排空或手动重启 ACP 进程后生效。
        </p>
      </div>
      <div class="flex items-center gap-2">
        <button
          type="button"
          class="h-9 px-3 rounded-md border border-slate-200 dark:border-[#323846] text-[12.5px] text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1.5"
          @click="loadData"
        >
          <RefreshCw class="w-3.5 h-3.5" />
          刷新
        </button>
        <button
          type="button"
          class="h-9 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap shrink-0"
          @click="openCreateDrawer('preset')"
        >
          <Plus class="w-4 h-4" />
          新建 / 纳管 Profile 智能体
        </button>
      </div>
    </div>

    <!-- Cards Grid -->
    <div class="flex-1 overflow-y-auto p-6">
      <div
        v-if="loading"
        class="py-16 text-center text-[13px] text-slate-400"
      >
        正在加载 Hermes Profile 注册表...
      </div>

      <div
        v-else
        class="grid grid-cols-1 lg:grid-cols-2 xl:grid-cols-3 gap-4 max-w-7xl mx-auto"
      >
        <div
          v-for="p in profiles"
          :key="p.name"
          class="rounded-xl bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] p-5 flex flex-col gap-3.5 shadow-2xs"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-start gap-3 min-w-0">
              <div
                class="w-9 h-9 rounded-lg bg-[#1476ff]/12 text-[#1476ff] flex items-center justify-center shrink-0"
              >
                <Bot class="w-5 h-5" />
              </div>
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <h2 class="font-semibold text-[14.5px] truncate">
                    {{ p.display_name }}
                  </h2>
                  <span
                    :class="[
                      'px-1.5 py-0.5 rounded text-[11px] font-medium shrink-0',
                      p.tier === 'resident'
                        ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-950/40 dark:text-indigo-300'
                        : 'bg-slate-100 text-slate-600 dark:bg-[#242a38] dark:text-slate-300',
                    ]"
                  >
                    {{ p.tier === 'resident' ? '常驻档' : '按需档' }}
                  </span>
                </div>
                <div class="text-[11.5px] font-mono text-slate-400">
                  profile: {{ p.name }}
                </div>
              </div>
            </div>

            <button
              type="button"
              :class="[
                'px-2 py-0.5 rounded text-[11px] font-medium border shrink-0',
                p.enabled
                  ? 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-800/50 dark:bg-emerald-950/30 dark:text-emerald-300'
                  : 'border-slate-200 bg-slate-100 text-slate-500 dark:border-[#323846] dark:bg-[#222733]',
              ]"
              @click="handleToggleEnabled(p)"
            >
              {{ p.enabled ? '已启用' : '已停用' }}
            </button>
          </div>

          <p class="text-[12.5px] text-slate-600 dark:text-slate-300 leading-5">
            {{ p.description }}
          </p>

          <!-- Runtime Status Strip -->
          <div
            class="px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#14171d] border border-slate-200/70 dark:border-[#262b38] text-[12px] flex flex-wrap items-center justify-between gap-2"
          >
            <div class="flex items-center gap-1.5">
              <span
                :class="[
                  'w-2 h-2 rounded-full',
                  p.runtime.status === 'running'
                    ? 'bg-emerald-500'
                    : p.runtime.status === 'pending_recycle'
                      ? 'bg-amber-500'
                      : 'bg-slate-400',
                ]"
              />
              <span class="font-medium">
                {{
                  p.runtime.status === 'running'
                    ? `运行中 (PID ${p.runtime.pid})`
                    : p.runtime.status === 'pending_recycle'
                      ? '待排空重启生效'
                      : '未启动（空闲已回收）'
                }}
              </span>
            </div>
            <span class="text-slate-500 dark:text-slate-400">
              活跃会话 {{ p.runtime.active_sessions }} · 任务上限 {{ p.task_concurrency_limit }}
            </span>
          </div>

          <!-- Capability Summary -->
          <div class="grid grid-cols-2 gap-2 text-[12px] text-slate-600 dark:text-slate-300">
            <div class="truncate">模型：<span class="font-mono">{{ p.model }}</span></div>
            <div>内置工具：{{ p.enabled_toolsets.length }} 项</div>
            <div>共享技能：{{ p.shared_skills.length }} 项</div>
            <div>绑定知识库：{{ p.bound_kb_ids.length }} 个</div>
          </div>

          <!-- Pending Restart Alert -->
          <div
            v-if="p.runtime.pending_config_change"
            class="px-3 py-2 rounded-md bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800/50 text-[12px] text-amber-800 dark:text-amber-200 flex items-center justify-between gap-2"
          >
            <span>存在已保存待生效配置</span>
            <button
              type="button"
              class="font-medium underline shrink-0"
              @click="requestRestartProfile(p)"
            >
              立即重启生效
            </button>
          </div>

          <!-- Action Footer -->
          <div
            class="pt-2 border-t border-slate-100 dark:border-[#252a36] flex items-center justify-between gap-2 mt-auto"
          >
            <div class="flex items-center gap-1.5">
              <button
                type="button"
                class="h-8 px-3 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12.5px] font-medium inline-flex items-center gap-1"
                @click="openConfigDrawer(p)"
              >
                <Settings2 class="w-3.5 h-3.5" />
                配置能力
              </button>
              <button
                type="button"
                class="h-8 px-2.5 rounded-md border border-slate-200 dark:border-[#323846] text-[12px] hover:bg-slate-50 dark:hover:bg-[#222733] inline-flex items-center gap-1"
                @click="emit('start-chat', p.name)"
              >
                <Play class="w-3 h-3" />
                对话
              </button>
            </div>

            <div class="flex items-center gap-1">
              <button
                type="button"
                class="h-8 px-2 rounded text-[12px] text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
                title="查看该 Agent 的 OpenViking 长期记忆"
                @click="emit('jump-memory', p.name)"
              >
                <Database class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                class="h-8 px-2 rounded text-[12px] text-slate-500 hover:bg-slate-100 dark:hover:bg-[#222733]"
                title="立即重启 ACP 进程"
                @click="requestRestartProfile(p)"
              >
                <RotateCcw class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                class="h-8 px-2 rounded text-[12px] text-slate-400 hover:text-rose-500 hover:bg-rose-50 dark:hover:bg-rose-950/30"
                title="删除 Profile"
                @click="handleDeleteProfile(p)"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Create / Adopt Profile Drawer -->
    <div
      v-if="showCreateDrawer"
      class="fixed inset-0 z-40 bg-slate-900/45 flex justify-end"
      @click.self="showCreateDrawer = false"
    >
      <div
        class="w-full max-w-2xl bg-white dark:bg-[#181b22] h-full flex flex-col border-l border-slate-200 dark:border-[#2a2f3c] shadow-2xl"
      >
        <!-- Drawer Header -->
        <div
          class="px-5 py-4 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-3 shrink-0"
        >
          <div>
            <h2 class="text-[15px] font-semibold">创建或纳管 Hermes Profile 智能体</h2>
            <p class="text-[12px] text-slate-500 dark:text-slate-400 mt-0.5">
              严格遵循 1 智能体 = 1 独立 Profile；继承工具、技能与知识库，绝不复制密钥且启用独立记忆空间
            </p>
          </div>
          <button
            type="button"
            class="w-8 h-8 rounded hover:bg-slate-100 dark:hover:bg-[#232836] flex items-center justify-center shrink-0"
            @click="showCreateDrawer = false"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <!-- Three-Mode Segmented Switcher -->
        <div
          class="px-5 py-3 border-b border-slate-200 dark:border-[#2a2f3c] bg-[#f8fafd] dark:bg-[#14171d] shrink-0"
        >
          <div
            class="grid grid-cols-3 gap-1 p-1 rounded-lg bg-slate-200/70 dark:bg-[#202532]"
            role="tablist"
            aria-label="智能体创建方式"
          >
            <button
              type="button"
              role="tab"
              :aria-selected="createDrawerTab === 'preset'"
              :class="[
                'h-8 px-2.5 rounded-md text-[12.5px] font-medium transition-colors whitespace-nowrap inline-flex items-center justify-center gap-1.5',
                createDrawerTab === 'preset'
                  ? 'bg-white dark:bg-[#181b22] text-[#1476ff] dark:text-[#6ea8ff] shadow-2xs'
                  : 'text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white',
              ]"
              @click="switchCreateTab('preset')"
            >
              <Layers class="w-3.5 h-3.5 shrink-0" />
              <span>内置预设 / 现有派生</span>
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="createDrawerTab === 'adopt_native'"
              :class="[
                'h-8 px-2.5 rounded-md text-[12.5px] font-medium transition-colors whitespace-nowrap inline-flex items-center justify-center gap-1.5',
                createDrawerTab === 'adopt_native'
                  ? 'bg-white dark:bg-[#181b22] text-[#1476ff] dark:text-[#6ea8ff] shadow-2xs'
                  : 'text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white',
              ]"
              @click="switchCreateTab('adopt_native')"
            >
              <FolderSearch class="w-3.5 h-3.5 shrink-0" />
              <span>纳管原生 Profile</span>
              <span
                v-if="unmanagedNativeCount > 0"
                class="font-mono tabular-nums text-[11px] opacity-80"
              >
                ({{ unmanagedNativeCount }})
              </span>
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="createDrawerTab === 'blank'"
              :class="[
                'h-8 px-2.5 rounded-md text-[12.5px] font-medium transition-colors whitespace-nowrap inline-flex items-center justify-center gap-1.5',
                createDrawerTab === 'blank'
                  ? 'bg-white dark:bg-[#181b22] text-[#1476ff] dark:text-[#6ea8ff] shadow-2xs'
                  : 'text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white',
              ]"
              @click="switchCreateTab('blank')"
            >
              <Plus class="w-3.5 h-3.5 shrink-0" />
              <span>从零新建</span>
            </button>
          </div>
        </div>

        <div class="flex-1 overflow-y-auto p-5 space-y-5 text-[13px]">
          <!-- Mode A: Built-in Presets & Existing Profile Cloning -->
          <section v-if="createDrawerTab === 'preset'" class="space-y-3">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1 p-0.5 rounded-md bg-slate-100 dark:bg-[#202532]">
                <button
                  type="button"
                  :class="[
                    'px-2.5 py-1 rounded text-[12px] font-medium transition-colors whitespace-nowrap',
                    presetSourceGroup === 'builtin'
                      ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-2xs'
                      : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
                  ]"
                  @click="presetSourceGroup = 'builtin'"
                >
                  内置安全预设 ({{ profileSources.builtin_presets.length }})
                </button>
                <button
                  type="button"
                  :class="[
                    'px-2.5 py-1 rounded text-[12px] font-medium transition-colors whitespace-nowrap inline-flex items-center gap-1',
                    presetSourceGroup === 'existing'
                      ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-2xs'
                      : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200',
                  ]"
                  @click="presetSourceGroup = 'existing'"
                >
                  <Copy class="w-3 h-3" />
                  <span>克隆已有智能体 ({{ profileSources.existing_profiles.length }})</span>
                </button>
              </div>
              <button
                type="button"
                class="text-[12px] text-slate-500 hover:text-[#1476ff] inline-flex items-center gap-1 whitespace-nowrap"
                :disabled="loadingSources"
                @click="loadProfileCreationSources"
              >
                <RefreshCw class="w-3 h-3" :class="loadingSources ? 'animate-spin' : ''" />
                刷新来源
              </button>
            </div>

            <div
              v-if="sourcesError"
              class="p-3 rounded-lg border border-rose-200 dark:border-rose-900/50 bg-rose-50/70 dark:bg-rose-950/20 text-[12px] text-rose-700 dark:text-rose-300 flex items-center justify-between gap-2"
            >
              <span>{{ sourcesError }}</span>
              <button
                type="button"
                class="underline font-medium shrink-0"
                @click="loadProfileCreationSources"
              >
                重试
              </button>
            </div>

            <div v-else-if="loadingSources" class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div
                v-for="n in 4"
                :key="n"
                class="h-24 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50 dark:bg-[#14171d] animate-pulse"
              />
            </div>

            <div v-else class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <button
                v-for="src in activePresetList"
                :key="src.preset_id"
                type="button"
                :class="[
                  'text-left p-3 rounded-lg border transition-colors flex flex-col justify-between gap-1.5',
                  selectedPresetSource?.preset_id === src.preset_id
                    ? 'border-[#1476ff] bg-[#1476ff]/6 dark:bg-[#3b8bff]/12'
                    : 'border-slate-200 dark:border-[#2a2f3c] hover:border-slate-300 dark:hover:border-[#3d465c] bg-white dark:bg-[#14171d]',
                ]"
                @click="applyPresetSource(src)"
              >
                <div>
                  <div class="flex items-center justify-between gap-2">
                    <span class="font-semibold text-[13px] text-slate-900 dark:text-slate-100 truncate">
                      {{ src.display_name }}
                    </span>
                    <CheckCircle2
                      v-if="selectedPresetSource?.preset_id === src.preset_id"
                      class="w-4 h-4 text-[#1476ff] shrink-0"
                    />
                  </div>
                  <p class="text-[11.5px] text-slate-500 dark:text-slate-400 line-clamp-2 mt-0.5 leading-relaxed">
                    {{ src.description }}
                  </p>
                </div>
                <div class="text-[11px] text-slate-500 dark:text-slate-400 font-mono tabular-nums truncate">
                  {{ src.category }} · {{ src.tier === 'resident' ? '常驻档' : '按需档' }} · {{ src.enabled_toolsets.length }} 工具 · {{ src.shared_skills.length }} 技能 · {{ src.bound_kb_ids.length }} 知识库
                </div>
              </button>
            </div>
          </section>

          <!-- Mode B: Adopt Native Hermes Profile -->
          <section v-else-if="createDrawerTab === 'adopt_native'" class="space-y-3">
            <div class="flex items-center justify-between gap-2">
              <div class="text-[12px] text-slate-500 dark:text-slate-400">
                仅扫描服务端白名单目录（受控 profiles 目录与 Hermes 原生主目录），安全导入声明式配置
              </div>
              <button
                type="button"
                class="text-[12px] text-slate-500 hover:text-[#1476ff] inline-flex items-center gap-1 whitespace-nowrap shrink-0"
                :disabled="loadingSources"
                @click="loadProfileCreationSources"
              >
                <RefreshCw class="w-3 h-3" :class="loadingSources ? 'animate-spin' : ''" />
                刷新扫描
              </button>
            </div>

            <div
              v-if="sourcesError"
              class="p-3 rounded-lg border border-rose-200 dark:border-rose-900/50 bg-rose-50/70 dark:bg-rose-950/20 text-[12px] text-rose-700 dark:text-rose-300 flex items-center justify-between gap-2"
            >
              <span>{{ sourcesError }}</span>
              <button
                type="button"
                class="underline font-medium shrink-0"
                @click="loadProfileCreationSources"
              >
                重试
              </button>
            </div>

            <div v-else-if="loadingSources" class="space-y-2">
              <div
                v-for="n in 2"
                :key="n"
                class="h-20 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-slate-50 dark:bg-[#14171d] animate-pulse"
              />
            </div>

            <div
              v-else-if="profileSources.native_profiles.length === 0"
              class="p-5 rounded-lg border border-dashed border-slate-300 dark:border-[#323846] text-center space-y-2"
            >
              <div class="text-[13px] font-medium text-slate-700 dark:text-slate-200">
                未发现待纳管的原生 Hermes Profile
              </div>
              <p class="text-[12px] text-slate-500 dark:text-slate-400">
                当运行环境存在 Hermes 默认 Profile（~/.hermes）或在 profiles/ 目录放入未注册的原生 Profile 后，点击「刷新扫描」即可发现并纳管。
              </p>
              <button
                type="button"
                class="mt-1 h-8 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] text-[12px] hover:bg-slate-50 dark:hover:bg-[#222733]"
                @click="switchCreateTab('preset')"
              >
                改用内置安全预设派生
              </button>
            </div>

            <div v-else class="space-y-2">
              <div
                v-for="item in profileSources.native_profiles"
                :key="item.native_id"
                :class="[
                  'p-3 rounded-lg border transition-colors flex items-start justify-between gap-3',
                  item.already_managed
                    ? 'border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171d]/60 opacity-80'
                    : selectedNativeSource?.native_id === item.native_id
                      ? 'border-[#1476ff] bg-[#1476ff]/6 dark:bg-[#3b8bff]/12 cursor-pointer'
                      : 'border-slate-200 dark:border-[#2a2f3c] hover:border-slate-300 dark:hover:border-[#3d465c] bg-white dark:bg-[#14171d] cursor-pointer',
                ]"
                @click="!item.already_managed && applyNativeSource(item)"
              >
                <div class="min-w-0 space-y-1">
                  <div class="flex items-center gap-2">
                    <span class="font-semibold text-[13px] text-slate-900 dark:text-slate-100 truncate">
                      {{ item.display_label }}
                    </span>
                    <span class="text-[11px] font-mono text-slate-400">
                      {{ item.slug }}
                    </span>
                  </div>
                  <p class="text-[11.5px] text-slate-500 dark:text-slate-400">
                    {{ item.description }}
                  </p>
                  <div class="text-[11px] text-slate-500 dark:text-slate-400 font-mono">
                    检测到：{{ item.detected_files.join(' / ') || '基础目录' }}
                    <span v-if="item.local_skills.length"> · {{ item.local_skills.length }} 项本地技能</span>
                    <span v-if="item.has_env_ignored"> · 已自动忽略源 .env 密钥</span>
                  </div>
                </div>
                <div class="shrink-0 flex items-center gap-2">
                  <button
                    v-if="item.already_managed"
                    type="button"
                    class="h-7 px-2.5 rounded border border-slate-300 dark:border-[#343b4d] text-[11.5px] text-slate-600 dark:text-slate-300 hover:text-[#1476ff]"
                    @click.stop="jumpToManagedProfile(item.slug)"
                  >
                    已纳管 · 去配置
                  </button>
                  <CheckCircle2
                    v-else-if="selectedNativeSource?.native_id === item.native_id"
                    class="w-4 h-4 text-[#1476ff]"
                  />
                  <span
                    v-else
                    class="text-[12px] font-medium text-[#1476ff] dark:text-[#6ea8ff]"
                  >
                    选用
                  </span>
                </div>
              </div>
            </div>
          </section>

          <!-- Active Source & Isolation Banner -->
          <div
            v-if="activeSourceLabel"
            class="px-3.5 py-2.5 rounded-lg border border-slate-200 dark:border-[#2a2f3c] bg-[#f8fafd] dark:bg-[#14171d] flex flex-wrap items-center justify-between gap-2 text-[12px]"
          >
            <div class="text-slate-700 dark:text-slate-200">
              <span class="font-medium">{{ activeSourceLabel }}</span>
              <span class="text-slate-500 dark:text-slate-400"> · 已自动预填下方配置，可自由微调后创建</span>
            </div>
            <button
              type="button"
              class="text-[12px] text-[#1476ff] hover:underline whitespace-nowrap shrink-0"
              @click="resetToSelectedSource"
            >
              重置为来源默认
            </button>
          </div>

          <!-- Divider -->
          <div class="border-t border-slate-200 dark:border-[#2a2f3c] pt-4 space-y-4">
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">
                  Profile 标识（英文唯一）*
                </label>
                <input
                  v-model="createForm.name"
                  type="text"
                  :disabled="createSlugLocked"
                  placeholder="如 phishing-analyst"
                  :class="[
                    'w-full h-9 px-3 rounded-md border bg-white dark:bg-[#14171d] font-mono text-[12.5px]',
                    createSlugConflict
                      ? 'border-rose-400 dark:border-rose-500'
                      : 'border-slate-300 dark:border-[#343b4d]',
                    createSlugLocked ? 'opacity-65 cursor-not-allowed' : '',
                  ]"
                />
                <p v-if="createSlugLocked" class="text-[11px] text-slate-500 mt-1">
                  原地纳管受控目录内的原生 Profile 时标识与目录名保持一致。
                </p>
                <p v-else-if="createSlugConflict" class="text-[11px] text-rose-500 mt-1">
                  标识 [{{ createForm.name }}] 已存在，请修改为新的唯一标识。
                </p>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">显示名称 *</label>
                <input
                  v-model="createForm.display_name"
                  type="text"
                  placeholder="如 钓鱼邮件研判专员"
                  class="w-full h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                />
              </div>
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">职责描述</label>
              <input
                v-model="createForm.description"
                type="text"
                placeholder="一句话说明该岗位智能体职责与工具边界"
                class="w-full h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
              />
            </div>

            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">对话模型</label>
                <select
                  v-model="createForm.model"
                  class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                >
                  <option v-for="m in allModels" :key="m.id" :value="m.id">
                    {{ m.label }}
                  </option>
                </select>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">推理强度</label>
                <select
                  v-model="createForm.reasoning_effort"
                  class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                >
                  <option value="Off">Off</option>
                  <option value="Low">Low</option>
                  <option value="Medium">Medium</option>
                  <option value="High">High</option>
                </select>
              </div>
            </div>

            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">ACP 进程档位</label>
                <select
                  v-model="createForm.tier"
                  class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                >
                  <option value="on_demand">按需拉起（空闲自动回收）</option>
                  <option value="resident">常驻档（免冷启动）</option>
                </select>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">单 Agent 任务并发上限</label>
                <input
                  v-model.number="createForm.task_concurrency_limit"
                  type="number"
                  min="1"
                  max="10"
                  class="w-full h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] font-mono tabular-nums"
                />
              </div>
            </div>

            <!-- Toolsets Selection -->
            <div class="space-y-2 pt-1">
              <div class="flex items-center justify-between gap-2">
                <label class="text-[12px] font-medium">
                  启用工具集（已选 <span class="font-mono tabular-nums">{{ createForm.enabled_toolsets.length }}</span> 项）
                </label>
                <button
                  type="button"
                  class="text-[11.5px] text-[#1476ff] hover:underline"
                  @click="applyDefaultCreateTools"
                >
                  恢复默认只读工具
                </button>
              </div>

              <div
                v-if="hasHighRiskCreateToolSelected"
                class="p-2.5 rounded-md border border-rose-200 dark:border-rose-900/60 bg-rose-50/70 dark:bg-rose-950/25 text-[11.5px] text-rose-700 dark:text-rose-300 flex items-start gap-2"
              >
                <ShieldAlert class="w-4 h-4 shrink-0 mt-0.5" />
                <span>当前勾选了高危工具（execute_code 或 terminal），创建操作将记入高风险管理审计日志。</span>
              </div>

              <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <label
                  v-for="tool in toolsetsMeta"
                  :key="tool.id"
                  :class="[
                    'p-2.5 rounded-md border cursor-pointer flex items-start gap-2 transition-colors',
                    createForm.enabled_toolsets.includes(tool.id)
                      ? tool.risk_level === 'high'
                        ? 'border-rose-300 dark:border-rose-800 bg-rose-50/50 dark:bg-rose-950/20'
                        : 'border-[#1476ff]/50 bg-[#1476ff]/4 dark:bg-[#3b8bff]/10'
                      : 'border-slate-200 dark:border-[#2a2f3c] bg-white dark:bg-[#14171d]',
                  ]"
                >
                  <input
                    type="checkbox"
                    class="mt-0.5 rounded border-slate-300"
                    :checked="createForm.enabled_toolsets.includes(tool.id)"
                    @change="toggleArrayItem(createForm.enabled_toolsets, tool.id)"
                  />
                  <div class="min-w-0">
                    <div class="text-[12px] font-medium text-slate-800 dark:text-slate-100 flex items-center gap-1.5">
                      <span class="truncate">{{ tool.name }}</span>
                      <span
                        v-if="tool.risk_level === 'high'"
                        class="text-[10.5px] text-rose-600 dark:text-rose-400 font-medium shrink-0"
                      >
                        高危
                      </span>
                    </div>
                    <div class="text-[11px] font-mono text-slate-400 truncate">{{ tool.id }}</div>
                  </div>
                </label>
              </div>
            </div>

            <!-- Shared Skills & Knowledge Bases -->
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
              <div class="space-y-1.5">
                <label class="block text-[12px] font-medium">
                  订阅共享技能（<span class="font-mono tabular-nums">{{ createForm.shared_skills.length }}</span>）
                </label>
                <div class="max-h-36 overflow-y-auto rounded-md border border-slate-200 dark:border-[#2a2f3c] divide-y divide-slate-100 dark:divide-[#232836]">
                  <label
                    v-for="sk in sharedSkills"
                    :key="sk.name"
                    class="px-2.5 py-2 flex items-start gap-2 cursor-pointer hover:bg-slate-50 dark:hover:bg-[#1d222d]"
                  >
                    <input
                      type="checkbox"
                      class="mt-0.5 rounded border-slate-300"
                      :checked="createForm.shared_skills.includes(sk.name)"
                      @change="toggleArrayItem(createForm.shared_skills, sk.name)"
                    />
                    <div class="min-w-0">
                      <div class="text-[12px] font-medium truncate">{{ sk.title }}</div>
                      <div class="text-[11px] font-mono text-slate-400 truncate">{{ sk.name }}</div>
                    </div>
                  </label>
                  <div v-if="sharedSkills.length === 0" class="p-3 text-[11.5px] text-slate-400">
                    暂无 OpenViking 共享技能
                  </div>
                </div>
              </div>

              <div class="space-y-1.5">
                <label class="block text-[12px] font-medium">
                  绑定知识库（<span class="font-mono tabular-nums">{{ createForm.bound_kb_ids.length }}</span>）
                </label>
                <div class="max-h-36 overflow-y-auto rounded-md border border-slate-200 dark:border-[#2a2f3c] divide-y divide-slate-100 dark:divide-[#232836]">
                  <label
                    v-for="kb in knowledgeBases"
                    :key="kb.id"
                    class="px-2.5 py-2 flex items-start gap-2 cursor-pointer hover:bg-slate-50 dark:hover:bg-[#1d222d]"
                  >
                    <input
                      type="checkbox"
                      class="mt-0.5 rounded border-slate-300"
                      :checked="createForm.bound_kb_ids.includes(kb.id)"
                      @change="toggleArrayItem(createForm.bound_kb_ids, kb.id)"
                    />
                    <div class="min-w-0">
                      <div class="text-[12px] font-medium truncate">{{ kb.name }}</div>
                      <div class="text-[11px] font-mono text-slate-400 truncate">{{ kb.id }}</div>
                    </div>
                  </label>
                  <div v-if="knowledgeBases.length === 0" class="p-3 text-[11.5px] text-slate-400">
                    暂无 OpenViking 知识库
                  </div>
                </div>
              </div>
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">AGENTS.md（职责与行为规范）</label>
              <textarea
                v-model="createForm.agents_md"
                rows="4"
                class="w-full p-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] font-mono text-[12px]"
              />
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">SOUL.md（角色定位与风格）</label>
              <textarea
                v-model="createForm.soul_md"
                rows="3"
                class="w-full p-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] font-mono text-[12px]"
              />
            </div>
          </div>
        </div>

        <div
          class="px-5 py-3.5 border-t border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-3 shrink-0"
        >
          <span class="text-[11.5px] text-slate-500 dark:text-slate-400 truncate">
            安全保障：不拷贝源 .env / MCP 密钥 · 自动分配独立长期记忆空间
          </span>
          <div class="flex items-center gap-2 shrink-0">
            <button
              type="button"
              class="h-9 px-4 rounded-md border border-slate-300 dark:border-[#343b4d] text-[13px] whitespace-nowrap"
              :disabled="creatingProfile"
              @click="showCreateDrawer = false"
            >
              取消
            </button>
            <button
              type="button"
              class="h-9 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64de] disabled:opacity-50 text-white text-[13px] font-medium whitespace-nowrap"
              :disabled="creatingProfile || createSlugConflict"
              @click="handleCreateProfile"
            >
              {{ createSubmitLabel }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Capability Config Drawer -->
    <div
      v-if="editingProfile"
      class="fixed inset-0 z-40 bg-slate-900/45 flex justify-end"
      @click.self="editingProfileName = null"
    >
      <div
        class="w-full max-w-2xl bg-white dark:bg-[#181b22] h-full flex flex-col border-l border-slate-200 dark:border-[#2a2f3c] shadow-2xl"
      >
        <div
          class="px-5 py-4 border-b border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between"
        >
          <div>
            <h2 class="text-[15px] font-semibold">
              配置能力 · {{ editingProfile.display_name }} ({{ editingProfile.name }})
            </h2>
            <p class="text-[12px] text-slate-500">
              变更自动走 Git 快照 + mgmt_audit；保存 ≠ 立即生效，需会话排空或立即重启 ACP 进程
            </p>
          </div>
          <button
            type="button"
            class="w-8 h-8 rounded hover:bg-slate-100 dark:hover:bg-[#232836] flex items-center justify-center"
            @click="editingProfileName = null"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <!-- Effective Banner -->
        <div
          v-if="pendingRestartBanner"
          class="px-5 py-2.5 bg-amber-50 dark:bg-amber-950/30 border-b border-amber-200 dark:border-amber-800/50 flex items-center justify-between gap-2 text-[12.5px] text-amber-800 dark:text-amber-200"
        >
          <span>{{ pendingRestartBanner }}</span>
          <button
            type="button"
            class="px-3 py-1 rounded bg-amber-600 hover:bg-amber-700 text-white text-[12px] font-medium shrink-0"
            @click="requestRestartProfile(editingProfile)"
          >
            立即重启生效
          </button>
        </div>

        <!-- Tabs -->
        <div
          class="px-5 pt-2 border-b border-slate-200 dark:border-[#2a2f3c] flex gap-4 text-[13px]"
        >
          <button
            v-for="tab in [
              { id: 'basic', label: '基础与模型' },
              { id: 'prompts', label: 'AGENTS / SOUL' },
              { id: 'tools', label: '内置工具与 MCP' },
              { id: 'skills', label: '共享技能同步' },
              { id: 'kb', label: 'OpenViking 知识库' },
            ] as const"
            :key="tab.id"
            type="button"
            :class="[
              'pb-2.5 border-b-2 font-medium transition-colors',
              configTab === tab.id
                ? 'border-[#1476ff] text-[#1476ff]'
                : 'border-transparent text-slate-500 hover:text-slate-800 dark:hover:text-slate-200',
            ]"
            @click="configTab = tab.id"
          >
            {{ tab.label }}
          </button>
        </div>

        <!-- Tab Body -->
        <div class="flex-1 overflow-y-auto p-5 space-y-4 text-[13px]">
          <template v-if="configTab === 'basic'">
            <div>
              <label class="block text-[12px] font-medium mb-1">智能体名称</label>
              <input
                v-model="configForm.display_name"
                type="text"
                class="w-full h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
              />
            </div>
            <div>
              <label class="block text-[12px] font-medium mb-1">职责描述</label>
              <textarea
                v-model="configForm.description"
                rows="2"
                class="w-full p-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
              />
            </div>
            <div class="grid grid-cols-2 gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">对话模型</label>
                <select
                  v-model="configForm.model"
                  class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                >
                  <option v-for="m in allModels" :key="m.id" :value="m.id">
                    {{ m.label }}
                  </option>
                </select>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">推理强度</label>
                <select
                  v-model="configForm.reasoning_effort"
                  class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                >
                  <option value="Off">Off</option>
                  <option value="Low">Low</option>
                  <option value="Medium">Medium</option>
                  <option value="High">High</option>
                </select>
              </div>
            </div>
            <div class="grid grid-cols-2 gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">ACP 进程档位</label>
                <select
                  v-model="configForm.tier"
                  class="w-full h-9 px-2.5 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                >
                  <option value="resident">常驻档（高频 Agent 免冷启动）</option>
                  <option value="on_demand">按需档（空闲 15 分钟自动回收）</option>
                </select>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">单 Agent 任务并发上限</label>
                <input
                  v-model.number="configForm.task_concurrency_limit"
                  type="number"
                  min="1"
                  max="10"
                  class="w-full h-9 px-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d]"
                />
              </div>
            </div>
          </template>

          <template v-else-if="configTab === 'prompts'">
            <div>
              <label class="block text-[12px] font-medium mb-1">AGENTS.md（职责规范与安全边界）</label>
              <textarea
                v-model="configForm.agents_md"
                rows="8"
                class="w-full p-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] font-mono text-[12px]"
              />
            </div>
            <div>
              <label class="block text-[12px] font-medium mb-1">SOUL.md（角色定位与表达风格）</label>
              <textarea
                v-model="configForm.soul_md"
                rows="6"
                class="w-full p-3 rounded-md border border-slate-300 dark:border-[#343b4d] bg-white dark:bg-[#14171d] font-mono text-[12px]"
              />
            </div>
          </template>

          <template v-else-if="configTab === 'tools'">
            <div
              v-if="hasHighRiskToolSelected"
              class="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800/50 text-[12.5px] text-rose-700 dark:text-rose-300 flex items-start gap-2"
            >
              <ShieldAlert class="w-4 h-4 shrink-0 mt-0.5" />
              <div>
                <strong>高风险工具警告（YOLO 模式）</strong>：当前勾选了高风险执行工具。由于运行态不做人工审批拦截，该授予将重点标记并写入 <code>mgmt_audit</code>，请确认确为职责必需。
              </div>
            </div>

            <div class="flex items-center justify-between">
              <span class="font-medium">内置工具集（最小化授予）</span>
              <button
                type="button"
                class="text-[12px] text-[#1476ff] hover:underline"
                @click="applyDefaultTools"
              >
                一键勾选平台默认工具
              </button>
            </div>

            <div class="space-y-2">
              <label
                v-for="t in toolsetsMeta"
                :key="t.id"
                class="flex items-start gap-3 p-3 rounded-lg border border-slate-200 dark:border-[#2c3342] hover:bg-slate-50 dark:hover:bg-[#1d222e] cursor-pointer"
              >
                <input
                  type="checkbox"
                  :checked="configForm.enabled_toolsets.includes(t.id)"
                  class="mt-0.5 rounded"
                  @change="toggleArrayItem(configForm.enabled_toolsets, t.id)"
                />
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2">
                    <span class="font-mono font-medium text-[12.5px]">{{ t.name }}</span>
                    <span
                      :class="[
                        'px-1.5 py-0.5 rounded text-[10.5px] font-medium',
                        t.risk_level === 'high'
                          ? 'bg-rose-100 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300'
                          : t.risk_level === 'medium'
                            ? 'bg-amber-100 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300'
                            : 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300',
                      ]"
                    >
                      {{ t.risk_level === 'high' ? '高危' : t.risk_level === 'medium' ? '中危' : '低危只读' }}
                    </span>
                    <span
                      v-if="t.is_default"
                      class="px-1.5 py-0.5 rounded text-[10.5px] bg-blue-50 text-[#1476ff] dark:bg-blue-950/40"
                    >
                      默认工具
                    </span>
                  </div>
                  <p class="text-[12px] text-slate-500 mt-0.5">{{ t.desc }}</p>
                </div>
              </label>
            </div>

            <div class="pt-2 border-t border-slate-200 dark:border-[#2a2f3c]">
              <div class="text-[12.5px] font-medium mb-1.5">
                已配置 MCP Server（{{ editingProfile.mcp_servers.length }} 个，按 Profile 维度在「工具库」维护）
              </div>
              <div
                v-if="editingProfile.mcp_servers.length === 0"
                class="text-[12px] text-slate-400"
              >
                该 Profile 暂未挂载 MCP Server。
              </div>
              <div v-else class="space-y-1.5">
                <div
                  v-for="m in editingProfile.mcp_servers"
                  :key="m.id"
                  class="px-3 py-2 rounded-md bg-slate-50 dark:bg-[#14171d] border border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between text-[12px]"
                >
                  <span class="font-medium">{{ m.name }}</span>
                  <span class="font-mono text-slate-400">{{ m.target }}</span>
                </div>
              </div>
            </div>
          </template>

          <template v-else-if="configTab === 'skills'">
            <div
              class="p-3 rounded-lg bg-blue-50/80 dark:bg-blue-950/30 border border-blue-200/70 dark:border-blue-800/40 text-[12px] text-blue-800 dark:text-blue-200 flex items-center justify-between gap-2"
            >
              <div>
                勾选 OpenViking 共享技能（<code>viking://agent/skills/</code>），点击「镜像同步」会写入/覆盖该 Profile 的 skills 目录并自动打 Git 快照。
              </div>
              <button
                type="button"
                :disabled="syncingSkills"
                class="h-8 px-3 rounded-md bg-[#1476ff] text-white text-[12px] font-medium shrink-0 inline-flex items-center gap-1 disabled:opacity-60"
                @click="handleSyncSharedSkills"
              >
                <Sparkles class="w-3.5 h-3.5" />
                {{ syncingSkills ? '同步中...' : '手动同步' }}
              </button>
            </div>

            <div class="space-y-2">
              <label
                v-for="s in sharedSkills"
                :key="s.name"
                class="flex items-start gap-3 p-3 rounded-lg border border-slate-200 dark:border-[#2c3342] hover:bg-slate-50 dark:hover:bg-[#1d222e] cursor-pointer"
              >
                <input
                  type="checkbox"
                  :checked="configForm.shared_skills.includes(s.name)"
                  class="mt-0.5 rounded"
                  @change="toggleArrayItem(configForm.shared_skills, s.name)"
                />
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2">
                    <span class="font-medium">{{ s.title }}</span>
                    <span class="font-mono text-[11px] text-slate-400">{{ s.name }}</span>
                    <span
                      v-if="editingProfile.synced_shared_skills.includes(s.name)"
                      class="inline-flex items-center gap-0.5 text-[11px] text-emerald-600 dark:text-emerald-400"
                    >
                      <CheckCircle2 class="w-3 h-3" />已镜像
                    </span>
                  </div>
                  <p class="text-[12px] text-slate-500 mt-0.5">{{ s.description }}</p>
                </div>
              </label>
            </div>

            <div class="pt-2 border-t border-slate-200 dark:border-[#2a2f3c] text-[12px] text-slate-500">
              最近一次镜像同步：{{ editingProfile.last_skill_sync_at || '尚未同步' }} · Profile 内置只读技能：{{ editingProfile.profile_skills.join(', ') || '无' }}
            </div>
          </template>

          <template v-else-if="configTab === 'kb'">
            <p class="text-[12px] text-slate-500">
              绑定 OpenViking 共享知识库目录（<code>viking://resources/&lt;库名&gt;/</code>），检索范围受目录 ACL 严格限定。
            </p>
            <div class="space-y-2">
              <label
                v-for="kb in knowledgeBases"
                :key="kb.id"
                class="flex items-start gap-3 p-3 rounded-lg border border-slate-200 dark:border-[#2c3342] hover:bg-slate-50 dark:hover:bg-[#1d222e] cursor-pointer"
              >
                <input
                  type="checkbox"
                  :checked="configForm.bound_kb_ids.includes(kb.id)"
                  class="mt-0.5 rounded"
                  @change="toggleArrayItem(configForm.bound_kb_ids, kb.id)"
                />
                <div class="min-w-0 flex-1">
                  <div class="font-medium">{{ kb.name }}</div>
                  <div class="text-[11.5px] font-mono text-slate-400">{{ kb.viking_uri }}</div>
                  <p class="text-[12px] text-slate-500 mt-0.5">{{ kb.description }}</p>
                </div>
              </label>
            </div>
          </template>
        </div>

        <div
          class="px-5 py-3.5 border-t border-slate-200 dark:border-[#2a2f3c] flex items-center justify-between gap-2"
        >
          <span class="text-[11.5px] text-slate-400">
            所有保存动作自动生成 Git 配置快照
          </span>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="h-9 px-4 rounded-md border border-slate-300 dark:border-[#343b4d] text-[13px]"
              @click="editingProfileName = null"
            >
              关闭
            </button>
            <button
              type="button"
              :disabled="savingConfig"
              class="h-9 px-4 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[13px] font-medium disabled:opacity-60"
              @click="handleSaveConfig"
            >
              {{ savingConfig ? '保存中...' : '保存配置' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Active Session Restart Secondary Confirmation -->
    <div
      v-if="restartConfirmTarget"
      class="fixed inset-0 z-50 bg-slate-950/55 flex items-center justify-center p-4"
      @click.self="restartConfirmTarget = null"
    >
      <div
        class="w-full max-w-md rounded-xl bg-white dark:bg-[#1d212c] border border-slate-200 dark:border-[#343b4d] p-5 space-y-4 shadow-2xl"
      >
        <div class="flex items-start gap-3">
          <AlertTriangle class="w-5 h-5 text-amber-500 shrink-0 mt-0.5" />
          <div>
            <h3 class="text-[15px] font-semibold">确认立即重启 ACP 进程？</h3>
            <p class="text-[13px] text-slate-600 dark:text-slate-300 mt-1.5 leading-5">
              Profile <strong>{{ restartConfirmTarget.display_name }}</strong> 当前仍有
              <strong>{{ restartConfirmTarget.runtime.active_sessions }}</strong> 个活跃会话。立即重启会中断正在进行的回合（历史消息保留在 SQLite），确认继续？
            </p>
          </div>
        </div>
        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="h-9 px-3.5 rounded-md border border-slate-300 dark:border-[#3b4254] text-[13px]"
            @click="restartConfirmTarget = null"
          >
            等待会话排空
          </button>
          <button
            type="button"
            class="h-9 px-4 rounded-md bg-amber-600 hover:bg-amber-700 text-white text-[13px] font-medium"
            @click="executeRestartProfile(restartConfirmTarget.name)"
          >
            确认立即重启
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
