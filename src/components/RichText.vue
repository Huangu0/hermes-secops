<script setup lang="ts">
import { computed } from 'vue';

interface TextToken {
  type: 'text' | 'bold' | 'code';
  value: string;
}

const props = withDefaults(
  defineProps<{
    text: string;
    invertCode?: boolean;
  }>(),
  {
    invertCode: false,
  }
);

function parseInline(line: string): TextToken[] {
  const regex = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  const tokens: TextToken[] = [];
  let lastIdx = 0;
  let match: RegExpExecArray | null;

  while ((match = regex.exec(line)) !== null) {
    if (match.index > lastIdx) {
      tokens.push({ type: 'text', value: line.slice(lastIdx, match.index) });
    }
    const raw = match[0];
    if (raw.startsWith('**') && raw.endsWith('**')) {
      tokens.push({ type: 'bold', value: raw.slice(2, -2) });
    } else if (raw.startsWith('`') && raw.endsWith('`')) {
      tokens.push({ type: 'code', value: raw.slice(1, -1) });
    }
    lastIdx = match.index + raw.length;
  }

  if (lastIdx < line.length) {
    tokens.push({ type: 'text', value: line.slice(lastIdx) });
  }
  return tokens;
}

const parsedLines = computed(() =>
  props.text.split('\n').map((line) => ({
    raw: line,
    tokens: parseInline(line),
  }))
);
</script>

<template>
  <div class="space-y-1">
    <p
      v-for="(line, idx) in parsedLines"
      :key="idx"
      :class="line.raw.trim() === '' ? 'h-2' : 'leading-relaxed'"
    >
      <template v-for="(tok, tIdx) in line.tokens" :key="tIdx">
        <strong v-if="tok.type === 'bold'" class="font-semibold">{{ tok.value }}</strong>
        <code
          v-else-if="tok.type === 'code'"
          :class="[
            'font-mono text-[0.9em] px-1.5 py-0.5 rounded',
            invertCode
              ? 'bg-white/20 text-white'
              : 'bg-slate-100 dark:bg-slate-800 text-[#1476ff] dark:text-[#5c9eff]',
          ]"
        >{{ tok.value }}</code>
        <template v-else>{{ tok.value }}</template>
      </template>
    </p>
  </div>
</template>
