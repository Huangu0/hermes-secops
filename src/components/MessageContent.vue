<script setup lang="ts">
import { computed, ref } from 'vue';
import { ChevronDown, ChevronRight, FileText } from 'lucide-vue-next';
import { parseMessageWithPageContext } from '../services/pageContext';
import RichText from './RichText.vue';

const props = withDefaults(
  defineProps<{
    text: string;
    invertCode?: boolean;
  }>(),
  {
    invertCode: false,
  }
);

const contextExpanded = ref(false);
const parsed = computed(() => parseMessageWithPageContext(props.text));
</script>

<template>
  <div v-if="parsed" class="space-y-2">
    <div
      class="rounded-md border border-slate-200/80 dark:border-[#323846] bg-slate-50/90 dark:bg-[#14171d]/90 text-slate-700 dark:text-slate-200 overflow-hidden"
    >
      <button
        type="button"
        class="w-full px-2.5 py-1.5 flex items-center justify-between gap-2 text-left text-[11.5px] hover:bg-slate-100/80 dark:hover:bg-[#1d222e] transition-colors"
        @click="contextExpanded = !contextExpanded"
      >
        <span class="flex items-center gap-1.5 min-w-0 font-medium text-slate-600 dark:text-slate-300">
          <FileText class="w-3.5 h-3.5 text-[#1476ff] shrink-0" />
          <span class="truncate">附带页面上下文 · {{ parsed.header }}</span>
        </span>
        <span class="inline-flex items-center gap-0.5 text-[11px] text-slate-400 shrink-0 whitespace-nowrap">
          <span>{{ contextExpanded ? '收起' : '查看' }}</span>
          <ChevronDown v-if="contextExpanded" class="w-3.5 h-3.5" />
          <ChevronRight v-else class="w-3.5 h-3.5" />
        </span>
      </button>
      <div
        v-if="contextExpanded"
        class="px-2.5 py-2 border-t border-slate-200/80 dark:border-[#323846] max-h-44 overflow-y-auto"
      >
        <pre
          class="text-[11px] font-mono leading-5 whitespace-pre-wrap break-words text-slate-600 dark:text-slate-300"
        >{{ parsed.body }}</pre>
      </div>
    </div>

    <RichText :text="parsed.userText" :invert-code="invertCode" />
  </div>

  <RichText v-else :text="text" :invert-code="invertCode" />
</template>
