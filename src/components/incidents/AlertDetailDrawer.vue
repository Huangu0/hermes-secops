<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue';
import {
  ArrowUpRight,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  GitMerge,
  Shield,
  ShieldOff,
  X,
} from 'lucide-vue-next';
import type { AlertItem } from '../../types';
import {
  ALERT_STATUS_LABEL,
  SEVERITY_LABEL,
  defangIocValue,
  formatTime,
  severityTextClass,
} from './incidentHelpers';

const props = defineProps<{
  open: boolean;
  alert: AlertItem | null;
  currentIndex: number;
  totalCount: number;
  actionBusy: string | null;
  modalOpen?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'navigate', direction: 'prev' | 'next'): void;
  (e: 'promote', alert: AlertItem): void;
  (e: 'merge', alert: AlertItem): void;
  (e: 'toggle-suppress', alert: AlertItem): void;
  (e: 'jump-incident', incidentId: string): void;
  (e: 'toast', msg: string, type?: 'info' | 'success' | 'warn'): void;
}>();

const copiedKey = ref('');

function handleKeydown(e: KeyboardEvent) {
  if (!props.open || props.modalOpen) return;
  if (e.key === 'Escape') {
    emit('close');
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown);
});

async function copyText(text: string, key: string, toastLabel?: string) {
  try {
    await navigator.clipboard.writeText(text);
    copiedKey.value = key;
    if (toastLabel) emit('toast', toastLabel, 'info');
    window.setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = '';
    }, 1600);
  } catch {
    emit('toast', '复制失败，请手动选中复制', 'warn');
  }
}
</script>

<template>
  <Teleport to="body">
    <Transition name="alert-drawer-fade">
      <div
        v-if="open && alert"
        class="fixed inset-0 z-40 flex justify-end bg-slate-950/35"
        @click.self="emit('close')"
      >
        <aside
          class="h-full w-[640px] max-w-[92vw] bg-white dark:bg-[#181b22] border-l border-slate-200 dark:border-[#2a2f3c] shadow-2xl flex flex-col min-w-0"
        >
          <!-- Sticky Header -->
          <header class="shrink-0 px-5 py-3.5 border-b border-slate-200 dark:border-[#2a2f3c] space-y-2">
            <div class="flex items-center justify-between gap-3">
              <div class="flex items-center gap-2 min-w-0">
                <button
                  type="button"
                  class="inline-flex items-center gap-1.5 text-[12px] font-mono text-slate-600 dark:text-slate-300 hover:text-[#1476ff] truncate"
                  title="点击复制告警 ID"
                  @click="copyText(alert.id, 'alert-id', `已复制告警 ID: ${alert.id}`)"
                >
                  <span>{{ alert.id }}</span>
                  <Check v-if="copiedKey === 'alert-id'" class="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                  <Copy v-else class="w-3 h-3 opacity-60 shrink-0" />
                </button>

                <span v-if="totalCount > 1 && currentIndex >= 0" class="text-slate-300 dark:text-slate-600">·</span>

                <div
                  v-if="totalCount > 1 && currentIndex >= 0"
                  class="inline-flex items-center gap-1 text-[11.5px] text-slate-500 dark:text-slate-400 shrink-0"
                >
                  <button
                    type="button"
                    :disabled="currentIndex <= 0"
                    class="w-6 h-6 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] flex items-center justify-center disabled:opacity-35"
                    title="上一条告警"
                    @click="emit('navigate', 'prev')"
                  >
                    <ChevronLeft class="w-3.5 h-3.5" />
                  </button>
                  <span class="font-mono tabular-nums px-1">{{ currentIndex + 1 }} / {{ totalCount }}</span>
                  <button
                    type="button"
                    :disabled="currentIndex >= totalCount - 1"
                    class="w-6 h-6 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] flex items-center justify-center disabled:opacity-35"
                    title="下一条告警"
                    @click="emit('navigate', 'next')"
                  >
                    <ChevronRight class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <button
                type="button"
                class="w-7 h-7 rounded border border-slate-200 dark:border-[#323846] hover:bg-slate-50 dark:hover:bg-[#222733] text-slate-500 dark:text-slate-400 flex items-center justify-center"
                title="关闭抽屉 (Esc)"
                @click="emit('close')"
              >
                <X class="w-4 h-4" />
              </button>
            </div>

            <div class="space-y-1">
              <h2 class="text-[15.5px] font-semibold text-slate-900 dark:text-slate-100 leading-snug">
                {{ alert.title }}
              </h2>
              <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11.5px] text-slate-500 dark:text-slate-400">
                <span :class="severityTextClass(alert.severity)">
                  {{ SEVERITY_LABEL[alert.severity] || alert.severity }}
                </span>
                <span aria-hidden="true">·</span>
                <span
                  :class="
                    alert.status === 'promoted'
                      ? 'text-emerald-600 dark:text-emerald-400 font-medium'
                      : alert.status === 'suppressed'
                        ? 'text-slate-400'
                        : 'text-[#1476ff] dark:text-[#6ea8ff] font-medium'
                  "
                >
                  {{ ALERT_STATUS_LABEL[alert.status] || alert.status }}
                </span>
                <span aria-hidden="true">·</span>
                <span class="font-mono uppercase">{{ alert.source }}</span>
                <span aria-hidden="true">·</span>
                <span class="font-mono tabular-nums">指纹命中 {{ alert.hit_count }} 次</span>
              </div>
            </div>
          </header>

          <!-- Body -->
          <div class="flex-1 min-h-0 overflow-y-auto divide-y divide-slate-200 dark:divide-[#2a2f3c]">
            <!-- Structured Attributes -->
            <section class="px-5 py-4 space-y-2.5 text-[12px]">
              <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                告警属性与折叠信息
              </h3>
              <dl class="grid grid-cols-2 gap-x-4 gap-y-2">
                <div>
                  <dt class="text-[11px] text-slate-400">规则标识</dt>
                  <dd class="font-mono text-slate-700 dark:text-slate-200 break-all">
                    {{ alert.rule_id || '—' }}
                    <span v-if="alert.rule_name" class="font-sans text-slate-500"> · {{ alert.rule_name }}</span>
                  </dd>
                </div>
                <div>
                  <dt class="text-[11px] text-slate-400">MITRE ATT&amp;CK</dt>
                  <dd class="font-mono text-slate-700 dark:text-slate-200">
                    {{ alert.mitre_technique || '—' }}
                    <span v-if="alert.mitre_tactic" class="font-sans text-slate-500"> · {{ alert.mitre_tactic }}</span>
                  </dd>
                </div>
                <div>
                  <dt class="text-[11px] text-slate-400">受影响资产</dt>
                  <dd class="font-mono text-slate-700 dark:text-slate-200 break-all">
                    {{ alert.asset || '—' }}
                  </dd>
                </div>
                <div>
                  <dt class="text-[11px] text-slate-400">通信流向 (源 → 目的)</dt>
                  <dd class="font-mono text-slate-700 dark:text-slate-200">
                    {{ alert.src_ip || '—' }} → {{ alert.dst_ip || '—' }}
                  </dd>
                </div>
                <div>
                  <dt class="text-[11px] text-slate-400">首次命中</dt>
                  <dd class="font-mono tabular-nums text-slate-600 dark:text-slate-300">
                    {{ formatTime(alert.first_seen_at) }}
                  </dd>
                </div>
                <div>
                  <dt class="text-[11px] text-slate-400">末次命中</dt>
                  <dd class="font-mono tabular-nums text-slate-600 dark:text-slate-300">
                    {{ formatTime(alert.last_seen_at) }}
                  </dd>
                </div>
              </dl>
              <div class="text-[11px] font-mono text-slate-400 truncate" :title="alert.fingerprint">
                折叠指纹：{{ alert.fingerprint }}
              </div>
            </section>

            <!-- Description -->
            <section class="px-5 py-4 space-y-2">
              <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                告警详情描述
              </h3>
              <p class="text-[12.5px] text-slate-600 dark:text-slate-300 leading-relaxed whitespace-pre-wrap break-words">
                {{ alert.description || '该告警未附带文本描述。' }}
              </p>
            </section>

            <!-- Extracted IOCs Preview -->
            <section class="px-5 py-4 space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                  自动提取 IOC 预览 ({{ alert.extracted_iocs.length }})
                </h3>
                <span class="text-[11px] text-slate-400">升级或归并后将自动写入事件证据库</span>
              </div>

              <div v-if="alert.extracted_iocs.length === 0" class="text-[12px] text-slate-400 py-2">
                未在当前告警文本或字段中识别到 IOC。
              </div>

              <div v-else class="divide-y divide-slate-100 dark:divide-[#232836]">
                <div
                  v-for="(ioc, idx) in alert.extracted_iocs"
                  :key="`${ioc.artifact_type}-${ioc.value}-${idx}`"
                  class="py-2 flex items-center justify-between gap-3 text-[12px] group"
                >
                  <div class="flex items-center gap-2.5 min-w-0">
                    <span class="font-mono text-[11px] text-slate-400 w-16 shrink-0">
                      {{ ioc.artifact_type }}
                    </span>
                    <span class="font-mono text-slate-800 dark:text-slate-100 break-all">
                      {{ ioc.value }}
                    </span>
                  </div>
                  <div class="flex items-center gap-2 shrink-0 text-[11px] text-slate-400">
                    <span>{{ ioc.is_internal ? '内网' : '外网' }}</span>
                    <button
                      type="button"
                      class="text-slate-400 hover:text-[#1476ff]"
                      title="复制原值"
                      @click="copyText(ioc.value, `al-ioc-${idx}`, `已复制 ${ioc.value}`)"
                    >
                      <Check v-if="copiedKey === `al-ioc-${idx}`" class="w-3.5 h-3.5 text-emerald-500" />
                      <Copy v-else class="w-3.5 h-3.5" />
                    </button>
                    <button
                      v-if="['ipv4', 'domain', 'url', 'hostname', 'email'].includes(ioc.artifact_type)"
                      type="button"
                      class="text-slate-400 hover:text-amber-500"
                      title="复制防误触 (Defang) 格式"
                      @click="copyText(defangIocValue(ioc.artifact_type, ioc.value), `al-defang-${idx}`, '已复制 Defang 安全格式')"
                    >
                      <Shield class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            </section>

            <!-- Raw Payload JSON -->
            <section class="px-5 py-4 space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <h3 class="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
                  原始日志载荷 (Raw Payload)
                </h3>
                <button
                  type="button"
                  class="text-[11.5px] text-[#1476ff] hover:underline inline-flex items-center gap-1"
                  @click="copyText(JSON.stringify(alert.raw_payload, null, 2), 'raw-json', '已复制原始 JSON')"
                >
                  <Check v-if="copiedKey === 'raw-json'" class="w-3 h-3 text-emerald-500" />
                  <Copy v-else class="w-3 h-3" />
                  <span>复制 JSON</span>
                </button>
              </div>
              <pre
                class="p-3 rounded-md bg-slate-50 dark:bg-[#111318] border border-slate-200 dark:border-[#2a2f3c] text-[11px] font-mono text-slate-700 dark:text-slate-300 overflow-x-auto max-h-[300px]"
              >{{ JSON.stringify(alert.raw_payload, null, 2) }}</pre>
            </section>
          </div>

          <!-- Sticky Bottom Triage Footer -->
          <footer
            class="shrink-0 px-5 py-3 border-t border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] flex flex-wrap items-center justify-between gap-2"
          >
            <template v-if="alert.incident_id">
              <span class="text-[12px] text-slate-500 dark:text-slate-400">
                已关联事件 <span class="font-mono text-slate-800 dark:text-slate-200">{{ alert.incident_id }}</span>
              </span>
              <button
                type="button"
                class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
                @click="emit('jump-incident', alert.incident_id)"
              >
                <span>打开关联事件详情</span>
                <ArrowUpRight class="w-3.5 h-3.5" />
              </button>
            </template>

            <template v-else>
              <button
                type="button"
                :disabled="actionBusy === `suppress-${alert.id}`"
                class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-600 dark:text-slate-300 inline-flex items-center gap-1.5 whitespace-nowrap disabled:opacity-50"
                @click="emit('toggle-suppress', alert)"
              >
                <ShieldOff class="w-3.5 h-3.5" />
                <span>{{ alert.status === 'suppressed' ? '重新激活告警' : '抑制该告警' }}</span>
              </button>

              <div class="flex items-center gap-2">
                <button
                  type="button"
                  class="h-8 px-3 rounded-md border border-slate-200 dark:border-[#323846] bg-white dark:bg-[#181b22] hover:bg-slate-50 dark:hover:bg-[#222733] text-[12px] text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 whitespace-nowrap"
                  @click="emit('merge', alert)"
                >
                  <GitMerge class="w-3.5 h-3.5" />
                  <span>归并至已有事件</span>
                </button>
                <button
                  type="button"
                  :disabled="actionBusy === `promote-${alert.id}`"
                  class="h-8 px-3.5 rounded-md bg-[#1476ff] hover:bg-[#0f64de] text-white text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap disabled:opacity-50"
                  @click="emit('promote', alert)"
                >
                  <ArrowUpRight class="w-3.5 h-3.5" />
                  <span>升级为新事件</span>
                </button>
              </div>
            </template>
          </footer>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.alert-drawer-fade-enter-active,
.alert-drawer-fade-leave-active {
  transition: opacity 180ms cubic-bezier(0.16, 1, 0.3, 1);
}
.alert-drawer-fade-enter-active aside,
.alert-drawer-fade-leave-active aside {
  transition: transform 200ms cubic-bezier(0.16, 1, 0.3, 1);
}
.alert-drawer-fade-enter-from,
.alert-drawer-fade-leave-to {
  opacity: 0;
}
.alert-drawer-fade-enter-from aside,
.alert-drawer-fade-leave-to aside {
  transform: translateX(100%);
}
</style>
