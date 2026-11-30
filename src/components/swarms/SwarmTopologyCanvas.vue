<script setup lang="ts">
import {
  computed,
  nextTick,
  onMounted,
  onUnmounted,
  ref,
  watch,
} from 'vue';
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Crosshair,
  Filter,
  GitBranch,
  Loader2,
  Maximize2,
  Minus,
  Plus,
} from 'lucide-vue-next';
import type {
  SwarmCommentItem,
  SwarmLinkItem,
  SwarmNodeItem,
  SwarmProfilePermissionItem,
} from '../../types';

const props = defineProps<{
  nodes: SwarmNodeItem[];
  links: SwarmLinkItem[];
  profilePermissions: SwarmProfilePermissionItem[];
  comments: SwarmCommentItem[];
  selectedNodeId: string;
  invalidSynthesizerDone?: boolean;
}>();

const emit = defineEmits<{
  (e: 'select-node', node: SwarmNodeItem): void;
}>();

interface ComputedEdge {
  id: string;
  sourceId: string;
  targetId: string;
  relation: 'parent_of' | 'blocks' | 'retry_of';
  state: 'completed' | 'flowing' | 'blocked' | 'pending';
  path: string;
  labelX: number;
  labelY: number;
  labelText: string;
  isHighlighted: boolean;
}

const canvasWrapRef = ref<HTMLElement | null>(null);
const stageSurfaceRef = ref<HTMLElement | null>(null);
const nodeElMap = new Map<string, HTMLElement>();

const zoomLevel = ref<number>(1);
const highlightPathOnly = ref<boolean>(false);
const nowTick = ref<number>(Date.now());
const renderedEdges = ref<ComputedEdge[]>([]);
const svgSize = ref<{ width: number; height: number }>({ width: 920, height: 480 });

let tickTimer: number | null = null;
let resizeObserver: ResizeObserver | null = null;

function setNodeRef(taskId: string, el: Element | null) {
  if (el instanceof HTMLElement) {
    nodeElMap.set(taskId, el);
  } else {
    nodeElMap.delete(taskId);
  }
}

const profileMap = computed(() => {
  const map = new Map<string, SwarmProfilePermissionItem>();
  for (const p of props.profilePermissions || []) {
    map.set(p.name, p);
  }
  return map;
});

const commentCountByTask = computed(() => {
  const map = new Map<string, number>();
  for (const c of props.comments || []) {
    const key = c.task_id || '';
    map.set(key, (map.get(key) || 0) + 1);
  }
  return map;
});

const stageGroups = computed(() => {
  const all = props.nodes || [];
  const root = all.filter((n) => n.role === 'root');
  const workers = all.filter((n) => n.role === 'worker');
  const verifiers = all.filter((n) => n.role === 'verifier');
  const synthesizers = all.filter((n) => n.role === 'synthesizer');
  // Sort synthesizers so historical attempts appear above the current active synthesizer
  const sortedSynthesizers = [...synthesizers].sort((a, b) => {
    if (a.is_current_synthesizer === b.is_current_synthesizer) return 0;
    return a.is_current_synthesizer ? 1 : -1;
  });
  return {
    root,
    workers,
    verifiers,
    synthesizers: sortedSynthesizers,
  };
});

const logicalLinks = computed(() => {
  const nodeById = new Map<string, SwarmNodeItem>();
  for (const n of props.nodes || []) {
    nodeById.set(n.task_id, n);
  }

  const edges: Array<{
    sourceId: string;
    targetId: string;
    relation: 'parent_of' | 'blocks' | 'retry_of';
  }> = [];
  const seen = new Set<string>();

  const addEdge = (
    sourceId: string,
    targetId: string,
    relation: 'parent_of' | 'blocks' | 'retry_of'
  ) => {
    if (!sourceId || !targetId || sourceId === targetId) return;
    if (!nodeById.has(sourceId) || !nodeById.has(targetId)) return;
    const key = `${sourceId}->${targetId}`;
    if (seen.has(key)) return;
    seen.add(key);
    edges.push({ sourceId, targetId, relation });
  };

  for (const l of props.links || []) {
    const rel = l.link_type === 'parent_of' ? 'parent_of' : 'blocks';
    addEdge(l.from_task_id, l.to_task_id, rel);
  }

  // Fallback topology links if board snapshot links are sparse
  const { root, workers, verifiers, synthesizers } = stageGroups.value;
  if (edges.length === 0) {
    for (const r of root) {
      for (const w of workers) {
        addEdge(r.task_id, w.task_id, 'parent_of');
      }
    }
    for (const w of workers) {
      for (const v of verifiers) {
        addEdge(w.task_id, v.task_id, 'blocks');
      }
    }
    for (const v of verifiers) {
      for (const s of synthesizers) {
        addEdge(v.task_id, s.task_id, 'blocks');
      }
    }
  }

  // Add retry evolution lineage between historical synthesizer attempts and current synthesizer
  if (synthesizers.length > 1) {
    for (let i = 0; i < synthesizers.length - 1; i++) {
      addEdge(
        synthesizers[i].task_id,
        synthesizers[i + 1].task_id,
        'retry_of'
      );
    }
  }

  return edges;
});

const connectedNodeIds = computed(() => {
  const activeId = props.selectedNodeId;
  const set = new Set<string>();
  if (!activeId) return set;
  set.add(activeId);

  // Traverse upstream and downstream along logicalLinks
  let changed = true;
  const upstream = new Set<string>([activeId]);
  const downstream = new Set<string>([activeId]);

  while (changed) {
    changed = false;
    for (const e of logicalLinks.value) {
      if (upstream.has(e.targetId) && !upstream.has(e.sourceId)) {
        upstream.add(e.sourceId);
        changed = true;
      }
      if (downstream.has(e.sourceId) && !downstream.has(e.targetId)) {
        downstream.add(e.targetId);
        changed = true;
      }
    }
  }

  for (const id of upstream) set.add(id);
  for (const id of downstream) set.add(id);
  return set;
});

function deriveEdgeState(
  source: SwarmNodeItem,
  target: SwarmNodeItem,
  relation: 'parent_of' | 'blocks' | 'retry_of'
): 'completed' | 'flowing' | 'blocked' | 'pending' {
  if (relation === 'retry_of') {
    return target.status === 'running' ? 'flowing' : 'blocked';
  }
  if (
    source.status === 'blocked' ||
    target.status === 'blocked' ||
    (!source.is_current_synthesizer && source.role === 'synthesizer') ||
    (!target.is_current_synthesizer && target.role === 'synthesizer')
  ) {
    return 'blocked';
  }
  if (
    target.role === 'synthesizer' &&
    target.is_current_synthesizer &&
    props.invalidSynthesizerDone
  ) {
    return 'blocked';
  }
  if (target.status === 'running') {
    return 'flowing';
  }
  if (source.status === 'running' && relation === 'parent_of') {
    return 'flowing';
  }
  if (source.status === 'done' && target.status === 'done') {
    return 'completed';
  }
  if (source.status === 'done' && (target.status === 'ready' || target.status === 'review')) {
    return 'flowing';
  }
  return 'pending';
}

function edgeRelationLabel(
  relation: 'parent_of' | 'blocks' | 'retry_of',
  state: 'completed' | 'flowing' | 'blocked' | 'pending'
): string {
  if (relation === 'retry_of') return '重试演进';
  if (relation === 'parent_of') {
    return state === 'completed' ? '已分派' : state === 'flowing' ? '分派中' : '待分派';
  }
  if (state === 'completed') return '已汇聚';
  if (state === 'flowing') return '流转中';
  if (state === 'blocked') return '已阻塞';
  return '前置依赖';
}

function recomputeSvgEdges() {
  const surface = stageSurfaceRef.value;
  if (!surface) return;

  const surfaceRect = surface.getBoundingClientRect();
  const scale = zoomLevel.value || 1;
  const width = Math.max(surface.scrollWidth, Math.round(surfaceRect.width / scale));
  const height = Math.max(surface.scrollHeight, Math.round(surfaceRect.height / scale));
  svgSize.value = { width, height };

  const nodeById = new Map<string, SwarmNodeItem>();
  for (const n of props.nodes || []) {
    nodeById.set(n.task_id, n);
  }

  const nextEdges: ComputedEdge[] = [];
  for (const link of logicalLinks.value) {
    const srcNode = nodeById.get(link.sourceId);
    const dstNode = nodeById.get(link.targetId);
    const srcEl = nodeElMap.get(link.sourceId);
    const dstEl = nodeElMap.get(link.targetId);
    if (!srcNode || !dstNode || !srcEl || !dstEl) continue;

    const sRect = srcEl.getBoundingClientRect();
    const tRect = dstEl.getBoundingClientRect();

    const state = deriveEdgeState(srcNode, dstNode, link.relation);
    const isHighlighted =
      props.selectedNodeId === link.sourceId ||
      props.selectedNodeId === link.targetId ||
      (connectedNodeIds.value.has(link.sourceId) &&
        connectedNodeIds.value.has(link.targetId));

    if (link.relation === 'retry_of') {
      // Vertical evolution arrow from bottom-center of historical synthesizer to top-center of next synthesizer
      const x1 = (sRect.left - surfaceRect.left + sRect.width / 2) / scale;
      const y1 = (sRect.bottom - surfaceRect.top) / scale;
      const x2 = (tRect.left - surfaceRect.left + tRect.width / 2) / scale;
      const y2 = (tRect.top - surfaceRect.top) / scale;
      const midY = (y1 + y2) / 2;
      const path = `M ${x1} ${y1} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${y2}`;
      nextEdges.push({
        id: `${link.sourceId}->${link.targetId}`,
        sourceId: link.sourceId,
        targetId: link.targetId,
        relation: link.relation,
        state,
        path,
        labelX: (x1 + x2) / 2 + 34,
        labelY: midY,
        labelText: edgeRelationLabel(link.relation, state),
        isHighlighted,
      });
    } else {
      // Horizontal cubic bezier from right-center of source to left-center of target
      const x1 = (sRect.right - surfaceRect.left) / scale;
      const y1 = (sRect.top - surfaceRect.top + sRect.height / 2) / scale;
      const x2 = (tRect.left - surfaceRect.left) / scale;
      const y2 = (tRect.top - surfaceRect.top + tRect.height / 2) / scale;
      const dx = Math.max(36, Math.abs(x2 - x1) * 0.48);
      const path = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      nextEdges.push({
        id: `${link.sourceId}->${link.targetId}`,
        sourceId: link.sourceId,
        targetId: link.targetId,
        relation: link.relation,
        state,
        path,
        labelX: (x1 + x2) / 2,
        labelY: (y1 + y2) / 2 - 7,
        labelText: edgeRelationLabel(link.relation, state),
        isHighlighted,
      });
    }
  }

  renderedEdges.value = nextEdges;
}

function scheduleRecompute() {
  nextTick(() => {
    window.requestAnimationFrame(() => {
      recomputeSvgEdges();
    });
  });
}

function adjustZoom(delta: number) {
  const next = Math.min(1.25, Math.max(0.75, Number((zoomLevel.value + delta).toFixed(2))));
  zoomLevel.value = next;
  scheduleRecompute();
}

function resetZoom() {
  zoomLevel.value = 1;
  highlightPathOnly.value = false;
  scheduleRecompute();
}

function nodeStatusLabel(node: SwarmNodeItem): string {
  if (node.role === 'synthesizer' && !node.is_current_synthesizer) {
    return '历史尝试';
  }
  if (
    node.role === 'synthesizer' &&
    node.is_current_synthesizer &&
    props.invalidSynthesizerDone
  ) {
    return '校验未通过';
  }
  const map: Record<string, string> = {
    todo: '待就绪',
    ready: '待派发',
    running: '执行中',
    done: '已完成',
    blocked: '已阻塞',
    review: '待核验',
    archived: '已归档',
  };
  return map[node.status] || node.status;
}

function nodeAccentBarClass(node: SwarmNodeItem): string {
  if (node.role === 'synthesizer' && !node.is_current_synthesizer) {
    return 'bg-rose-400/70 dark:bg-rose-500/60';
  }
  if (
    node.role === 'synthesizer' &&
    node.is_current_synthesizer &&
    props.invalidSynthesizerDone
  ) {
    return 'bg-rose-500';
  }
  switch (node.status) {
    case 'done':
      return 'bg-emerald-500';
    case 'running':
      return 'bg-[#1476ff]';
    case 'blocked':
      return 'bg-rose-500';
    case 'ready':
    case 'review':
      return 'bg-amber-500';
    default:
      return 'bg-slate-300 dark:bg-slate-600';
  }
}

function nodeStatusTextClass(node: SwarmNodeItem): string {
  if (
    (node.role === 'synthesizer' && !node.is_current_synthesizer) ||
    (node.role === 'synthesizer' &&
      node.is_current_synthesizer &&
      props.invalidSynthesizerDone)
  ) {
    return 'text-rose-600 dark:text-rose-400';
  }
  switch (node.status) {
    case 'done':
      return 'text-emerald-600 dark:text-emerald-400';
    case 'running':
      return 'text-[#1476ff] dark:text-[#6ea8ff]';
    case 'blocked':
      return 'text-rose-600 dark:text-rose-400';
    case 'ready':
    case 'review':
      return 'text-amber-600 dark:text-amber-400';
    default:
      return 'text-slate-500 dark:text-slate-400';
  }
}

function formatNodeDuration(node: SwarmNodeItem): string {
  let startIso = node.started_at;
  let endIso = node.completed_at;
  if (!startIso && node.runs && node.runs.length > 0) {
    const latestRun = node.runs[node.runs.length - 1];
    startIso = latestRun.started_at;
    endIso = latestRun.ended_at || endIso;
  }
  if (!startIso) return '—';
  const startMs = new Date(startIso).getTime();
  if (Number.isNaN(startMs)) return '—';
  const endMs =
    endIso && node.status !== 'running'
      ? new Date(endIso).getTime()
      : nowTick.value;
  if (Number.isNaN(endMs)) return '—';
  const sec = Math.max(0, Math.round((endMs - startMs) / 1000));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${m}m${rem.toString().padStart(2, '0')}s`;
}

function profileDisplayName(slug: string): string {
  return profileMap.value.get(slug)?.display_name || slug;
}

function profileSummaryMeta(node: SwarmNodeItem): string {
  const perm = profileMap.value.get(node.assignee);
  const parts: string[] = [];
  if (perm) {
    parts.push(`工具 ${perm.enabled_toolsets.length}`);
    parts.push(`知识库 ${perm.bound_kb_ids.length}`);
  }
  const attempts = Math.max(node.runs?.length || 0, node.status === 'done' ? 1 : 0);
  parts.push(`尝试 #${attempts}`);
  const clues = commentCountByTask.value.get(node.task_id) || 0;
  if (clues > 0) {
    parts.push(`线索 ${clues}`);
  }
  return parts.join(' · ');
}

function isNodeDimmed(node: SwarmNodeItem): boolean {
  if (!highlightPathOnly.value || !props.selectedNodeId) return false;
  return !connectedNodeIds.value.has(node.task_id);
}

function isEdgeDimmed(edge: ComputedEdge): boolean {
  if (!highlightPathOnly.value || !props.selectedNodeId) return false;
  return !edge.isHighlighted;
}

function edgeStrokeColor(edge: ComputedEdge): string {
  switch (edge.state) {
    case 'completed':
      return '#10b981';
    case 'flowing':
      return '#1476ff';
    case 'blocked':
      return '#f43f5e';
    default:
      return '#94a3b8';
  }
}

watch(
  () => [props.nodes, props.links, props.selectedNodeId, zoomLevel.value],
  () => {
    scheduleRecompute();
  },
  { deep: true }
);

onMounted(() => {
  scheduleRecompute();
  tickTimer = window.setInterval(() => {
    nowTick.value = Date.now();
  }, 1000);
  if (typeof ResizeObserver !== 'undefined' && stageSurfaceRef.value) {
    resizeObserver = new ResizeObserver(() => {
      recomputeSvgEdges();
    });
    resizeObserver.observe(stageSurfaceRef.value);
  }
  window.addEventListener('resize', scheduleRecompute);
});

onUnmounted(() => {
  if (tickTimer !== null) {
    window.clearInterval(tickTimer);
    tickTimer = null;
  }
  if (resizeObserver) {
    resizeObserver.disconnect();
    resizeObserver = null;
  }
  window.removeEventListener('resize', scheduleRecompute);
});
</script>

<template>
  <div
    ref="canvasWrapRef"
    class="rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] flex flex-col overflow-hidden"
  >
    <!-- Top Canvas Control Bar -->
    <div
      class="px-4 py-2.5 border-b border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] flex flex-wrap items-center justify-between gap-3"
    >
      <div class="flex items-center gap-2.5">
        <div class="flex items-center gap-1.5 text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
          <GitBranch class="w-3.5 h-3.5 text-[#1476ff]" />
          <span>多智能体协作 DAG 拓扑</span>
        </div>
        <span class="text-slate-300 dark:text-slate-600">·</span>
        <span class="text-[11.5px] text-slate-500 dark:text-slate-400 tabular-nums">
          {{ nodes.length }} 节点 · {{ renderedEdges.length }} 协作连线
        </span>
      </div>

      <div class="flex flex-wrap items-center gap-3">
        <!-- Legend (Clean Unboxed Text) -->
        <div class="hidden xl:flex items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400">
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-emerald-500" />
            <span>已完成导通</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-[#1476ff] animate-pulse" />
            <span>执行流转中</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-slate-400" />
            <span>待前置就绪</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-rose-500" />
            <span>阻塞/历史重试</span>
          </span>
        </div>

        <!-- Path Highlight Filter Toggle -->
        <div class="flex items-center gap-1 p-0.5 rounded-md bg-slate-200/70 dark:bg-[#222734]">
          <button
            type="button"
            :class="[
              'h-6 px-2 rounded text-[11px] font-medium transition-colors inline-flex items-center gap-1',
              !highlightPathOnly
                ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-xs'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900',
            ]"
            @click="highlightPathOnly = false"
          >
            <Crosshair class="w-3 h-3" />
            <span>全部聚焦</span>
          </button>
          <button
            type="button"
            :class="[
              'h-6 px-2 rounded text-[11px] font-medium transition-colors inline-flex items-center gap-1',
              highlightPathOnly
                ? 'bg-white dark:bg-[#181b22] text-[#1476ff] dark:text-[#6ea8ff] shadow-xs'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900',
            ]"
            @click="highlightPathOnly = true"
          >
            <Filter class="w-3 h-3" />
            <span>仅看关联链路</span>
          </button>
        </div>

        <!-- Zoom Controls -->
        <div
          class="flex items-center rounded-md border border-slate-200 dark:border-[#2e3445] bg-white dark:bg-[#181b22]"
        >
          <button
            type="button"
            class="w-6 h-6 flex items-center justify-center text-slate-500 hover:text-slate-800 dark:hover:text-slate-200 disabled:opacity-40"
            :disabled="zoomLevel <= 0.75"
            title="缩小画布"
            @click="adjustZoom(-0.1)"
          >
            <Minus class="w-3 h-3" />
          </button>
          <span
            class="px-1.5 text-[11px] font-mono tabular-nums text-slate-600 dark:text-slate-300 select-none"
          >
            {{ Math.round(zoomLevel * 100) }}%
          </span>
          <button
            type="button"
            class="w-6 h-6 flex items-center justify-center text-slate-500 hover:text-slate-800 dark:hover:text-slate-200 disabled:opacity-40"
            :disabled="zoomLevel >= 1.25"
            title="放大画布"
            @click="adjustZoom(0.1)"
          >
            <Plus class="w-3 h-3" />
          </button>
          <button
            type="button"
            class="w-6 h-6 border-l border-slate-200 dark:border-[#2e3445] flex items-center justify-center text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
            title="复位视图"
            @click="resetZoom"
          >
            <Maximize2 class="w-3 h-3" />
          </button>
        </div>
      </div>
    </div>

    <!-- Main Interactive DAG Viewport -->
    <div
      class="relative flex-1 min-h-[420px] overflow-auto bg-[#f8fafd] dark:bg-[#12151c] p-5"
      style="
        background-image: radial-gradient(rgba(148, 163, 184, 0.22) 1px, transparent 1px);
        background-size: 18px 18px;
      "
    >
      <div
        ref="stageSurfaceRef"
        class="relative min-w-[780px] transition-transform duration-150 origin-top-left"
        :style="{ transform: `scale(${zoomLevel})` }"
      >
        <!-- SVG Directed Edges Layer -->
        <svg
          class="pointer-events-none absolute inset-0 z-0 overflow-visible"
          :width="svgSize.width"
          :height="svgSize.height"
        >
          <defs>
            <marker
              id="dag-arrow-completed"
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto-start-reverse"
            >
              <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#10b981" />
            </marker>
            <marker
              id="dag-arrow-flowing"
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto-start-reverse"
            >
              <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#1476ff" />
            </marker>
            <marker
              id="dag-arrow-blocked"
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto-start-reverse"
            >
              <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#f43f5e" />
            </marker>
            <marker
              id="dag-arrow-pending"
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto-start-reverse"
            >
              <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#94a3b8" />
            </marker>
          </defs>

          <g
            v-for="edge in renderedEdges"
            :key="edge.id"
            :class="[
              'transition-opacity duration-200',
              isEdgeDimmed(edge) ? 'opacity-25' : 'opacity-100',
            ]"
          >
            <!-- Base Path -->
            <path
              :d="edge.path"
              fill="none"
              :stroke="edgeStrokeColor(edge)"
              :stroke-width="edge.isHighlighted ? 2.4 : 1.75"
              :stroke-dasharray="
                edge.state === 'pending' || edge.state === 'blocked'
                  ? '5 4'
                  : undefined
              "
              :marker-end="`url(#dag-arrow-${edge.state})`"
            />

            <!-- Animated Flow Pulse Overlay for Running / Active Edges -->
            <path
              v-if="edge.state === 'flowing'"
              :d="edge.path"
              fill="none"
              stroke="#60a5fa"
              stroke-width="2.6"
              stroke-dasharray="6 8"
              class="dag-edge-flowing"
            />

            <!-- Edge Relation Label -->
            <text
              :x="edge.labelX"
              :y="edge.labelY"
              text-anchor="middle"
              class="text-[10px] font-mono select-none fill-slate-400 dark:fill-slate-500"
            >
              {{ edge.labelText }}
            </text>
          </g>
        </svg>

        <!-- 4-Stage Layered DAG Grid -->
        <div class="relative z-10 grid grid-cols-4 gap-8 items-center min-h-[370px]">
          <!-- STAGE 1: Root Blackboard -->
          <div class="flex flex-col justify-center space-y-4">
            <div class="text-[11px] font-semibold text-slate-500 dark:text-slate-400 tracking-wide">
              01. 任务黑板分派 (Root)
            </div>

            <button
              v-for="node in stageGroups.root"
              :key="node.task_id"
              :ref="(el) => setNodeRef(node.task_id, el as Element | null)"
              type="button"
              :class="[
                'group relative w-full text-left rounded-lg bg-white dark:bg-[#181b22] border transition-all overflow-hidden',
                selectedNodeId === node.task_id
                  ? 'border-[#1476ff] ring-2 ring-[#1476ff]/20 shadow-sm'
                  : 'border-slate-200/90 dark:border-[#2c3242] hover:border-slate-300 dark:hover:border-[#3e475e]',
                isNodeDimmed(node) ? 'opacity-35' : 'opacity-100',
              ]"
              @click="emit('select-node', node)"
            >
              <div :class="['h-1 w-full', nodeAccentBarClass(node)]" />
              <div class="p-3 space-y-2">
                <div class="flex items-center justify-between gap-2 text-[11px]">
                  <span :class="['font-medium inline-flex items-center gap-1', nodeStatusTextClass(node)]">
                    <Loader2 v-if="node.status === 'running'" class="w-3 h-3 animate-spin" />
                    <CheckCircle2 v-else-if="node.status === 'done'" class="w-3 h-3" />
                    <AlertCircle v-else-if="node.status === 'blocked'" class="w-3 h-3" />
                    <Clock v-else class="w-3 h-3" />
                    <span>{{ nodeStatusLabel(node) }}</span>
                  </span>
                  <span class="font-mono tabular-nums text-slate-400">
                    {{ formatNodeDuration(node) }}
                  </span>
                </div>

                <div class="text-[12.5px] font-semibold text-slate-900 dark:text-slate-100 line-clamp-2 leading-snug">
                  {{ node.title }}
                </div>

                <div class="text-[11px] text-slate-600 dark:text-slate-300 truncate">
                  <span>{{ profileDisplayName(node.assignee) }}</span>
                  <span class="text-slate-400 font-mono ml-1">@{{ node.assignee }}</span>
                </div>

                <div class="pt-1.5 border-t border-slate-100 dark:border-[#232836] text-[10.5px] text-slate-500 dark:text-slate-400 tabular-nums truncate">
                  {{ profileSummaryMeta(node) }}
                </div>
              </div>
              <!-- Right Anchor Dot -->
              <span
                class="absolute right-0 top-1/2 -translate-y-1/2 translate-x-1/2 w-2.5 h-2.5 rounded-full bg-white dark:bg-[#181b22] border-2 border-[#1476ff]"
              />
            </button>
          </div>

          <!-- STAGE 2: Parallel Workers -->
          <div class="flex flex-col justify-center space-y-4">
            <div class="text-[11px] font-semibold text-slate-500 dark:text-slate-400 tracking-wide">
              02. 并行查证 ({{ stageGroups.workers.length }} Workers)
            </div>

            <button
              v-for="node in stageGroups.workers"
              :key="node.task_id"
              :ref="(el) => setNodeRef(node.task_id, el as Element | null)"
              type="button"
              :class="[
                'group relative w-full text-left rounded-lg bg-white dark:bg-[#181b22] border transition-all overflow-hidden',
                selectedNodeId === node.task_id
                  ? 'border-[#1476ff] ring-2 ring-[#1476ff]/20 shadow-sm'
                  : 'border-slate-200/90 dark:border-[#2c3242] hover:border-slate-300 dark:hover:border-[#3e475e]',
                isNodeDimmed(node) ? 'opacity-35' : 'opacity-100',
              ]"
              @click="emit('select-node', node)"
            >
              <div :class="['h-1 w-full', nodeAccentBarClass(node)]" />
              <div class="p-3 space-y-2">
                <div class="flex items-center justify-between gap-2 text-[11px]">
                  <span :class="['font-medium inline-flex items-center gap-1', nodeStatusTextClass(node)]">
                    <Loader2 v-if="node.status === 'running'" class="w-3 h-3 animate-spin" />
                    <CheckCircle2 v-else-if="node.status === 'done'" class="w-3 h-3" />
                    <AlertCircle v-else-if="node.status === 'blocked'" class="w-3 h-3" />
                    <Clock v-else class="w-3 h-3" />
                    <span>{{ nodeStatusLabel(node) }}</span>
                  </span>
                  <span class="font-mono tabular-nums text-slate-400">
                    {{ formatNodeDuration(node) }}
                  </span>
                </div>

                <div class="text-[12.5px] font-semibold text-slate-900 dark:text-slate-100 line-clamp-2 leading-snug">
                  {{ node.title }}
                </div>

                <div class="text-[11px] text-slate-600 dark:text-slate-300 truncate">
                  <span>{{ profileDisplayName(node.assignee) }}</span>
                  <span class="text-slate-400 font-mono ml-1">@{{ node.assignee }}</span>
                </div>

                <div class="pt-1.5 border-t border-slate-100 dark:border-[#232836] text-[10.5px] text-slate-500 dark:text-slate-400 tabular-nums truncate">
                  {{ profileSummaryMeta(node) }}
                </div>
              </div>
              <!-- Left & Right Anchor Dots -->
              <span
                class="absolute left-0 top-1/2 -translate-y-1/2 -translate-x-1/2 w-2.5 h-2.5 rounded-full bg-white dark:bg-[#181b22] border-2 border-slate-400 dark:border-slate-500"
              />
              <span
                class="absolute right-0 top-1/2 -translate-y-1/2 translate-x-1/2 w-2.5 h-2.5 rounded-full bg-white dark:bg-[#181b22] border-2 border-[#1476ff]"
              />
            </button>
          </div>

          <!-- STAGE 3: Cross-Verifier -->
          <div class="flex flex-col justify-center space-y-4">
            <div class="text-[11px] font-semibold text-slate-500 dark:text-slate-400 tracking-wide">
              03. 交叉核验汇聚 (Verifier)
            </div>

            <button
              v-for="node in stageGroups.verifiers"
              :key="node.task_id"
              :ref="(el) => setNodeRef(node.task_id, el as Element | null)"
              type="button"
              :class="[
                'group relative w-full text-left rounded-lg bg-white dark:bg-[#181b22] border transition-all overflow-hidden',
                selectedNodeId === node.task_id
                  ? 'border-[#1476ff] ring-2 ring-[#1476ff]/20 shadow-sm'
                  : 'border-slate-200/90 dark:border-[#2c3242] hover:border-slate-300 dark:hover:border-[#3e475e]',
                isNodeDimmed(node) ? 'opacity-35' : 'opacity-100',
              ]"
              @click="emit('select-node', node)"
            >
              <div :class="['h-1 w-full', nodeAccentBarClass(node)]" />
              <div class="p-3 space-y-2">
                <div class="flex items-center justify-between gap-2 text-[11px]">
                  <span :class="['font-medium inline-flex items-center gap-1', nodeStatusTextClass(node)]">
                    <Loader2 v-if="node.status === 'running'" class="w-3 h-3 animate-spin" />
                    <CheckCircle2 v-else-if="node.status === 'done'" class="w-3 h-3" />
                    <AlertCircle v-else-if="node.status === 'blocked'" class="w-3 h-3" />
                    <Clock v-else class="w-3 h-3" />
                    <span>{{ nodeStatusLabel(node) }}</span>
                  </span>
                  <span class="font-mono tabular-nums text-slate-400">
                    {{ formatNodeDuration(node) }}
                  </span>
                </div>

                <div class="text-[12.5px] font-semibold text-slate-900 dark:text-slate-100 line-clamp-2 leading-snug">
                  {{ node.title }}
                </div>

                <div class="text-[11px] text-slate-600 dark:text-slate-300 truncate">
                  <span>{{ profileDisplayName(node.assignee) }}</span>
                  <span class="text-slate-400 font-mono ml-1">@{{ node.assignee }}</span>
                </div>

                <div class="pt-1.5 border-t border-slate-100 dark:border-[#232836] text-[10.5px] text-slate-500 dark:text-slate-400 tabular-nums truncate">
                  {{ profileSummaryMeta(node) }}
                </div>
              </div>
              <!-- Left & Right Anchor Dots -->
              <span
                class="absolute left-0 top-1/2 -translate-y-1/2 -translate-x-1/2 w-2.5 h-2.5 rounded-full bg-white dark:bg-[#181b22] border-2 border-slate-400 dark:border-slate-500"
              />
              <span
                class="absolute right-0 top-1/2 -translate-y-1/2 translate-x-1/2 w-2.5 h-2.5 rounded-full bg-white dark:bg-[#181b22] border-2 border-[#1476ff]"
              />
            </button>
          </div>

          <!-- STAGE 4: Final Synthesizer & Retry Lineage -->
          <div class="flex flex-col justify-center space-y-5">
            <div class="text-[11px] font-semibold text-slate-500 dark:text-slate-400 tracking-wide">
              04. 最终汇总 ({{ stageGroups.synthesizers.length > 1 ? '含重试演进链' : 'Synthesizer' }})
            </div>

            <button
              v-for="(node, sIdx) in stageGroups.synthesizers"
              :key="node.task_id"
              :ref="(el) => setNodeRef(node.task_id, el as Element | null)"
              type="button"
              :class="[
                'group relative w-full text-left rounded-lg transition-all overflow-hidden',
                !node.is_current_synthesizer
                  ? 'bg-slate-50/90 dark:bg-[#151821] border border-dashed border-rose-300 dark:border-rose-800/70'
                  : 'bg-white dark:bg-[#181b22] border',
                selectedNodeId === node.task_id
                  ? 'border-[#1476ff] ring-2 ring-[#1476ff]/20 shadow-sm'
                  : node.is_current_synthesizer
                    ? 'border-slate-200/90 dark:border-[#2c3242] hover:border-slate-300 dark:hover:border-[#3e475e]'
                    : '',
                isNodeDimmed(node) ? 'opacity-35' : 'opacity-100',
              ]"
              @click="emit('select-node', node)"
            >
              <div :class="['h-1 w-full', nodeAccentBarClass(node)]" />
              <div class="p-3 space-y-2">
                <div class="flex items-center justify-between gap-2 text-[11px]">
                  <span :class="['font-medium inline-flex items-center gap-1', nodeStatusTextClass(node)]">
                    <Loader2 v-if="node.status === 'running'" class="w-3 h-3 animate-spin" />
                    <AlertCircle
                      v-else-if="!node.is_current_synthesizer || invalidSynthesizerDone"
                      class="w-3 h-3"
                    />
                    <CheckCircle2 v-else-if="node.status === 'done'" class="w-3 h-3" />
                    <Clock v-else class="w-3 h-3" />
                    <span>
                      {{
                        !node.is_current_synthesizer
                          ? `历史尝试 #${sIdx + 1}`
                          : nodeStatusLabel(node)
                      }}
                    </span>
                  </span>
                  <span class="font-mono tabular-nums text-slate-400">
                    {{ formatNodeDuration(node) }}
                  </span>
                </div>

                <div class="text-[12.5px] font-semibold text-slate-900 dark:text-slate-100 line-clamp-2 leading-snug">
                  {{ node.title }}
                </div>

                <div class="text-[11px] text-slate-600 dark:text-slate-300 truncate">
                  <span>{{ profileDisplayName(node.assignee) }}</span>
                  <span class="text-slate-400 font-mono ml-1">@{{ node.assignee }}</span>
                </div>

                <div class="pt-1.5 border-t border-slate-100 dark:border-[#232836] text-[10.5px] text-slate-500 dark:text-slate-400 tabular-nums truncate">
                  {{
                    !node.is_current_synthesizer
                      ? `格式未通过 · 已演进至新汇总节点`
                      : stageGroups.synthesizers.length > 1
                        ? `当前生效汇总 · ${profileSummaryMeta(node)}`
                        : profileSummaryMeta(node)
                  }}
                </div>
              </div>
              <!-- Left Anchor Dot -->
              <span
                class="absolute left-0 top-1/2 -translate-y-1/2 -translate-x-1/2 w-2.5 h-2.5 rounded-full bg-white dark:bg-[#181b22] border-2 border-slate-400 dark:border-slate-500"
              />
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
@keyframes dagDashFlow {
  to {
    stroke-dashoffset: -28;
  }
}

.dag-edge-flowing {
  animation: dagDashFlow 0.9s linear infinite;
}
</style>
