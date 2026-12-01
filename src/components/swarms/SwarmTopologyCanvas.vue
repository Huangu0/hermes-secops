<script setup lang="ts">
import {
  computed,
  nextTick,
  onMounted,
  onUnmounted,
   reactive,
  ref,
  watch,
} from 'vue';
import * as d3 from 'd3';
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
  Move,
  Plus,
  RotateCcw,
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

export type NodeVisualState =
  | 'pending'
  | 'running'
  | 'completed'
  | 'retrying'
  | 'blocked';

export type EdgeVisualState =
  | 'pending'
  | 'flowing'
  | 'completed'
  | 'retrying'
  | 'blocked';

interface PositionedNode {
  node: SwarmNodeItem;
  stageIndex: number;
  x: number;
  y: number;
  width: number;
  height: number;
  visualState: NodeVisualState;
  attemptCount: number;
  isHistoricalSynthesizer: boolean;
  historicalIndex: number;
}

interface ComputedD3Edge {
  id: string;
  sourceId: string;
  targetId: string;
  relation: 'parent_of' | 'blocks' | 'retry_of';
  state: EdgeVisualState;
  path: string;
  labelX: number;
  labelY: number;
  labelText: string;
  sourceX: number;
  sourceY: number;
  targetX: number;
  targetY: number;
  isHighlighted: boolean;
}

const NODE_WIDTH = 216;
const NODE_HEIGHT = 124;
const STAGE_X: Record<number, number> = {
  0: 36,
  1: 312,
  2: 588,
  3: 864,
};
const STAGE_HEADERS = [
  { index: 0, x: STAGE_X[0], title: '01 · 任务黑板分派 (Root)' },
  { index: 1, x: STAGE_X[1], title: '02 · 并行查证 (Workers)' },
  { index: 2, x: STAGE_X[2], title: '03 · 交叉核验汇聚 (Verifier)' },
  { index: 3, x: STAGE_X[3], title: '04 · 最终汇总与演进 (Synthesizer)' },
];

const svgViewportRef = ref<SVGSVGElement | null>(null);
const zoomGroupRef = ref<SVGGElement | null>(null);

const zoomTransform = ref<{ x: number; y: number; k: number }>({
  x: 0,
  y: 0,
  k: 1,
});
const highlightPathOnly = ref<boolean>(false);
const hoveredNodeId = ref<string>('');
const nowTick = ref<number>(Date.now());

// User drag overrides keyed by task_id
const manualPositions = reactive<Record<string, { x: number; y: number }>>({});
const hasCustomDragPositions = computed(
  () => Object.keys(manualPositions).length > 0
);

let d3ZoomBehavior: d3.ZoomBehavior<SVGSVGElement, unknown> | null = null;
let tickTimer: number | null = null;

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
  // Historical synthesizer attempts ordered before current active synthesizer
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

/**
 * Resolve each node's semantic visual state:
 * - 'retrying': node is actively retrying / recovering (multiple runs while active, consecutive_failures > 0 while active, or newly spawned retry synthesizer)
 * - 'running': actively executing first attempt
 * - 'completed': finished ('done') and passed validation
 * - 'blocked': blocked, historical invalid synthesizer, or failed current synthesizer validation
 * - 'pending': waiting in queue ('todo' | 'ready' | 'review')
 */
function resolveNodeVisualState(
  node: SwarmNodeItem,
  totalSynthesizers: number
): NodeVisualState {
  if (node.role === 'synthesizer' && !node.is_current_synthesizer) {
    return 'blocked';
  }
  if (
    node.role === 'synthesizer' &&
    node.is_current_synthesizer &&
    props.invalidSynthesizerDone
  ) {
    return 'blocked';
  }
  if (node.status === 'blocked') {
    return 'blocked';
  }
  const runCount = node.runs?.length || 0;
  const isRetryingAttempt =
    runCount > 1 ||
    node.consecutive_failures > 0 ||
    (node.role === 'synthesizer' &&
      node.is_current_synthesizer &&
      totalSynthesizers > 1);

  if (
    isRetryingAttempt &&
    (node.status === 'running' ||
      node.status === 'ready' ||
      node.status === 'review')
  ) {
    return 'retrying';
  }
  if (node.status === 'running') {
    return 'running';
  }
  if (node.status === 'done') {
    return 'completed';
  }
  if (isRetryingAttempt && node.status === 'todo') {
    return 'retrying';
  }
  return 'pending';
}

const canvasLogicalHeight = computed(() => {
  const maxColumnCount = Math.max(
    1,
    stageGroups.value.root.length,
    stageGroups.value.workers.length,
    stageGroups.value.verifiers.length,
    stageGroups.value.synthesizers.length
  );
  return Math.max(430, 88 + maxColumnCount * (NODE_HEIGHT + 34));
});

const canvasLogicalWidth = 1120;

const positionedNodes = computed<PositionedNode[]>(() => {
  const { root, workers, verifiers, synthesizers } = stageGroups.value;
  const totalH = canvasLogicalHeight.value;
  const topOffset = 58;
  const usableH = totalH - topOffset - 24;

  const placeColumn = (
    list: SwarmNodeItem[],
    stageIdx: number
  ): PositionedNode[] => {
    const count = list.length || 1;
    const totalNodesH = count * NODE_HEIGHT + Math.max(0, count - 1) * 32;
    const startY =
      topOffset + Math.max(12, Math.round((usableH - totalNodesH) / 2));

    return list.map((node, idx) => {
      const defaultX = STAGE_X[stageIdx];
      const defaultY = startY + idx * (NODE_HEIGHT + 32);
      const override = manualPositions[node.task_id];
      const visualState = resolveNodeVisualState(node, synthesizers.length);
      const attemptCount = Math.max(
        node.runs?.length || 0,
        node.status === 'done' ? 1 : 0,
        node.role === 'synthesizer' &&
          node.is_current_synthesizer &&
          synthesizers.length > 1
          ? synthesizers.length
          : 0
      );

      return {
        node,
        stageIndex: stageIdx,
        x: override ? override.x : defaultX,
        y: override ? override.y : defaultY,
        width: NODE_WIDTH,
        height: NODE_HEIGHT,
        visualState,
        attemptCount,
        isHistoricalSynthesizer:
          node.role === 'synthesizer' && !node.is_current_synthesizer,
        historicalIndex: idx + 1,
      };
    });
  };

  return [
    ...placeColumn(root, 0),
    ...placeColumn(workers, 1),
    ...placeColumn(verifiers, 2),
    ...placeColumn(synthesizers, 3),
  ];
});

const positionedById = computed(() => {
  const map = new Map<string, PositionedNode>();
  for (const p of positionedNodes.value) {
    map.set(p.node.task_id, p);
  }
  return map;
});

const logicalLinks = computed(() => {
  const nodeMap = positionedById.value;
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
    if (!nodeMap.has(sourceId) || !nodeMap.has(targetId)) return;
    const key = `${sourceId}->${targetId}`;
    if (seen.has(key)) return;
    seen.add(key);
    edges.push({ sourceId, targetId, relation });
  };

  for (const l of props.links || []) {
    const rel = l.link_type === 'parent_of' ? 'parent_of' : 'blocks';
    addEdge(l.from_task_id, l.to_task_id, rel);
  }

  // Fallback stage topology links if board snapshot links are sparse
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

  // Retry evolution lineage between sequential synthesizer attempts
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

const activeFocusNodeId = computed(
  () => hoveredNodeId.value || props.selectedNodeId
);

const connectedNodeIds = computed(() => {
  const focusId = activeFocusNodeId.value;
  const set = new Set<string>();
  if (!focusId) return set;
  set.add(focusId);

  let changed = true;
  const upstream = new Set<string>([focusId]);
  const downstream = new Set<string>([focusId]);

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
  source: PositionedNode,
  target: PositionedNode,
  relation: 'parent_of' | 'blocks' | 'retry_of'
): EdgeVisualState {
  if (relation === 'retry_of') {
    return target.visualState === 'running' || target.visualState === 'retrying'
      ? 'retrying'
      : 'completed';
  }
  if (target.visualState === 'retrying') {
    return 'retrying';
  }
  if (
    source.visualState === 'blocked' ||
    target.visualState === 'blocked' ||
    source.isHistoricalSynthesizer ||
    target.isHistoricalSynthesizer
  ) {
    return 'blocked';
  }
  if (target.visualState === 'running') {
    return 'flowing';
  }
  if (source.visualState === 'running' && relation === 'parent_of') {
    return 'flowing';
  }
  if (
    source.visualState === 'completed' &&
    target.visualState === 'completed'
  ) {
    return 'completed';
  }
  if (
    source.visualState === 'completed' &&
    (target.node.status === 'ready' || target.node.status === 'review')
  ) {
    return 'flowing';
  }
  return 'pending';
}

function edgeRelationLabel(
  relation: 'parent_of' | 'blocks' | 'retry_of',
  state: EdgeVisualState
): string {
  if (relation === 'retry_of') {
    return state === 'retrying' ? '重试演进中' : '已演进重试';
  }
  if (relation === 'parent_of') {
    if (state === 'completed') return '已分派';
    if (state === 'retrying') return '重试分派';
    if (state === 'flowing') return '分派流转';
    return '待分派';
  }
  if (state === 'completed') return '已汇聚';
  if (state === 'retrying') return '重试流转';
  if (state === 'flowing') return '流转中';
  if (state === 'blocked') return '已阻塞';
  return '前置依赖';
}

// D3 horizontal & vertical cubic link generators
const horizontalLinkGen = d3.linkHorizontal<
  { source: [number, number]; target: [number, number] },
  [number, number]
>()
  .x((d) => d[0])
  .y((d) => d[1]);

const verticalLinkGen = d3.linkVertical<
  { source: [number, number]; target: [number, number] },
  [number, number]
>()
  .x((d) => d[0])
  .y((d) => d[1]);

const renderedEdges = computed<ComputedD3Edge[]>(() => {
  const map = positionedById.value;
  const focusId = activeFocusNodeId.value;
  const result: ComputedD3Edge[] = [];

  for (const link of logicalLinks.value) {
    const src = map.get(link.sourceId);
    const dst = map.get(link.targetId);
    if (!src || !dst) continue;

    const state = deriveEdgeState(src, dst, link.relation);
    const isHighlighted =
      focusId === link.sourceId ||
      focusId === link.targetId ||
      (connectedNodeIds.value.has(link.sourceId) &&
        connectedNodeIds.value.has(link.targetId));

    if (link.relation === 'retry_of') {
      const sx = src.x + src.width / 2;
      const sy = src.y + src.height;
      const tx = dst.x + dst.width / 2;
      const ty = dst.y;
      const path =
        verticalLinkGen({
          source: [sx, sy],
          target: [tx, ty],
        }) || `M ${sx} ${sy} L ${tx} ${ty}`;

      result.push({
        id: `${link.sourceId}->${link.targetId}`,
        sourceId: link.sourceId,
        targetId: link.targetId,
        relation: link.relation,
        state,
        path,
        labelX: (sx + tx) / 2 + 44,
        labelY: (sy + ty) / 2 + 3,
        labelText: edgeRelationLabel(link.relation, state),
        sourceX: sx,
        sourceY: sy,
        targetX: tx,
        targetY: ty,
        isHighlighted,
      });
    } else {
      const sx = src.x + src.width;
      const sy = src.y + src.height / 2;
      const tx = dst.x;
      const ty = dst.y + dst.height / 2;
      const path =
        horizontalLinkGen({
          source: [sx, sy],
          target: [tx, ty],
        }) || `M ${sx} ${sy} L ${tx} ${ty}`;

      result.push({
        id: `${link.sourceId}->${link.targetId}`,
        sourceId: link.sourceId,
        targetId: link.targetId,
        relation: link.relation,
        state,
        path,
        labelX: (sx + tx) / 2,
        labelY: (sy + ty) / 2 - 8,
        labelText: edgeRelationLabel(link.relation, state),
        sourceX: sx,
        sourceY: sy,
        targetX: tx,
        targetY: ty,
        isHighlighted,
      });
    }
  }

  return result;
});

const statusCounts = computed(() => {
  const counts = {
    completed: 0,
    running: 0,
    retrying: 0,
    pending: 0,
    blocked: 0,
  };
  for (const item of positionedNodes.value) {
    counts[item.visualState] += 1;
  }
  return counts;
});

function setupD3ZoomAndDrag() {
  const svgEl = svgViewportRef.value;
  if (!svgEl) return;

  const svgSelection = d3.select(svgEl);

  d3ZoomBehavior = d3.zoom<SVGSVGElement, unknown>()
    .scaleExtent([0.55, 1.65])
    .filter((event: any) => {
      // Prevent zoom start when dragging a node card
      const target = event.target as HTMLElement | null;
      if (target && target.closest('[data-dag-node="true"]')) {
        return event.type === 'wheel';
      }
      return !event.button;
    })
    .on('zoom', (event: d3.D3ZoomEvent<SVGSVGElement, unknown>) => {
      zoomTransform.value = {
        x: event.transform.x,
        y: event.transform.y,
        k: event.transform.k,
      };
    });

  svgSelection.call(d3ZoomBehavior).on('dblclick.zoom', null);
  bindD3NodeDrag();
}

function bindD3NodeDrag() {
  const svgEl = svgViewportRef.value;
  if (!svgEl) return;

  const nodeElements = d3.select(svgEl)
    .selectAll<SVGGElement, unknown>('g[data-dag-node="true"]');

  let dragMoved = false;
  let startX = 0;
  let startY = 0;

  const dragBehavior = d3.drag<SVGGElement, unknown>()
    .on('start', function (event: any) {
      event.sourceEvent?.stopPropagation?.();
      dragMoved = false;
      const taskId = this.getAttribute('data-task-id') || '';
      const current = positionedById.value.get(taskId);
      startX = current ? current.x : 0;
      startY = current ? current.y : 0;
    })
    .on('drag', function (event: any) {
      const taskId = this.getAttribute('data-task-id') || '';
      if (!taskId) return;
      if (Math.abs(event.dx) > 1 || Math.abs(event.dy) > 1) {
        dragMoved = true;
      }
      startX = Math.max(12, Math.min(canvasLogicalWidth - NODE_WIDTH - 12, startX + event.dx));
      startY = Math.max(24, Math.min(canvasLogicalHeight.value - NODE_HEIGHT - 12, startY + event.dy));
      manualPositions[taskId] = {
        x: Math.round(startX),
        y: Math.round(startY),
      };
    })
    .on('end', function () {
      const taskId = this.getAttribute('data-task-id') || '';
      if (!dragMoved && taskId) {
        const found = positionedById.value.get(taskId);
        if (found) {
          emit('select-node', found.node);
        }
      }
    });

  nodeElements.call(dragBehavior);
}

function fitToViewport() {
  const svgEl = svgViewportRef.value;
  if (!svgEl || !d3ZoomBehavior) return;
  const rect = svgEl.getBoundingClientRect();
  if (!rect.width || !rect.height) return;

  const scaleX = (rect.width - 28) / canvasLogicalWidth;
  const scaleY = (rect.height - 28) / canvasLogicalHeight.value;
  const k = Math.max(0.62, Math.min(1.05, Number(Math.min(scaleX, scaleY).toFixed(2))));
  const tx = Math.max(8, Math.round((rect.width - canvasLogicalWidth * k) / 2));
  const ty = Math.max(8, Math.round((rect.height - canvasLogicalHeight.value * k) / 2));

  d3.select(svgEl)
    .transition()
    .duration(220)
    .call(
      d3ZoomBehavior.transform,
      d3.zoomIdentity.translate(tx, ty).scale(k)
    );
}

function adjustZoom(delta: number) {
  const svgEl = svgViewportRef.value;
  if (!svgEl || !d3ZoomBehavior) return;
  const factor = delta > 0 ? 1.15 : 0.87;
  d3.select(svgEl).transition().duration(160).call(d3ZoomBehavior.scaleBy, factor);
}

function resetLayoutAndZoom() {
  for (const key of Object.keys(manualPositions)) {
    delete manualPositions[key];
  }
  highlightPathOnly.value = false;
  fitToViewport();
}

function visualStateLabel(item: PositionedNode): string {
  if (item.isHistoricalSynthesizer) {
    return `历史尝试 #${item.historicalIndex}`;
  }
  if (
    item.node.role === 'synthesizer' &&
    item.node.is_current_synthesizer &&
    props.invalidSynthesizerDone
  ) {
    return '校验未通过';
  }
  const map: Record<NodeVisualState, string> = {
    pending: item.node.status === 'ready' ? '待派发' : '待处理',
    running: '运行中',
    completed: '已完成',
    retrying: `重试中 (#${Math.max(2, item.attemptCount)})`,
    blocked: '已阻塞',
  };
  return map[item.visualState];
}

function nodeAccentBarClass(state: NodeVisualState): string {
  switch (state) {
    case 'completed':
      return 'bg-emerald-500';
    case 'running':
      return 'bg-[#1476ff]';
    case 'retrying':
      return 'bg-amber-500';
    case 'blocked':
      return 'bg-rose-500';
    default:
      return 'bg-slate-300 dark:bg-slate-600';
  }
}

function nodeStatusTextClass(state: NodeVisualState): string {
  switch (state) {
    case 'completed':
      return 'text-emerald-600 dark:text-emerald-400';
    case 'running':
      return 'text-[#1476ff] dark:text-[#6ea8ff]';
    case 'retrying':
      return 'text-amber-600 dark:text-amber-400';
    case 'blocked':
      return 'text-rose-600 dark:text-rose-400';
    default:
      return 'text-slate-500 dark:text-slate-400';
  }
}

function nodeCardBorderClass(item: PositionedNode): string {
  const isSelected = props.selectedNodeId === item.node.task_id;
  if (item.isHistoricalSynthesizer) {
    return isSelected
      ? 'border-[#1476ff] ring-2 ring-[#1476ff]/25 bg-rose-50/40 dark:bg-[#191722]'
      : 'border-dashed border-rose-300 dark:border-rose-800/70 bg-slate-50/90 dark:bg-[#151821]';
  }
  if (isSelected) {
    return 'border-[#1476ff] ring-2 ring-[#1476ff]/25 bg-white dark:bg-[#181b22] shadow-md';
  }
  if (item.visualState === 'running') {
    return 'border-[#1476ff]/70 dark:border-[#3b8bff]/70 bg-white dark:bg-[#181b22] shadow-xs';
  }
  if (item.visualState === 'retrying') {
    return 'border-amber-400/80 dark:border-amber-500/70 bg-amber-50/20 dark:bg-[#1c1a17] shadow-xs';
  }
  if (item.visualState === 'blocked') {
    return 'border-rose-300 dark:border-rose-800/70 bg-white dark:bg-[#181b22]';
  }
  return 'border-slate-200/95 dark:border-[#2c3242] hover:border-slate-300 dark:hover:border-[#3e475e] bg-white dark:bg-[#181b22]';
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

function profileSummaryMeta(item: PositionedNode): string {
  const perm = profileMap.value.get(item.node.assignee);
  const parts: string[] = [];
  if (perm) {
    parts.push(`工具 ${perm.enabled_toolsets.length}`);
    parts.push(`知识库 ${perm.bound_kb_ids.length}`);
  }
  parts.push(`尝试 #${item.attemptCount}`);
  const clues = commentCountByTask.value.get(item.node.task_id) || 0;
  if (clues > 0) {
    parts.push(`线索 ${clues}`);
  }
  return parts.join(' · ');
}

function isNodeDimmed(item: PositionedNode): boolean {
  if (!highlightPathOnly.value || !activeFocusNodeId.value) return false;
  return !connectedNodeIds.value.has(item.node.task_id);
}

function isEdgeDimmed(edge: ComputedD3Edge): boolean {
  if (!highlightPathOnly.value || !activeFocusNodeId.value) return false;
  return !edge.isHighlighted;
}

function edgeStrokeColor(edge: ComputedD3Edge): string {
  switch (edge.state) {
    case 'completed':
      return '#10b981';
    case 'flowing':
      return '#1476ff';
    case 'retrying':
      return '#f59e0b';
    case 'blocked':
      return '#f43f5e';
    default:
      return '#94a3b8';
  }
}

watch(
  () => props.nodes.map((n) => n.task_id).join(','),
  () => {
    nextTick(() => {
      bindD3NodeDrag();
    });
  }
);

onMounted(() => {
  setupD3ZoomAndDrag();
  nextTick(() => {
    fitToViewport();
  });
  tickTimer = window.setInterval(() => {
    nowTick.value = Date.now();
  }, 1000);
});

onUnmounted(() => {
  if (tickTimer !== null) {
    window.clearInterval(tickTimer);
    tickTimer = null;
  }
});
</script>

<template>
  <div
    class="rounded-lg bg-white dark:bg-[#181b22] border border-slate-200 dark:border-[#2a2f3c] flex flex-col overflow-hidden"
  >
    <!-- Top D3 DAG Toolbar -->
    <div
      class="px-4 py-2.5 border-b border-slate-200 dark:border-[#2a2f3c] bg-slate-50/70 dark:bg-[#14171f] flex flex-wrap items-center justify-between gap-3"
    >
      <div class="flex items-center gap-2.5">
        <div class="flex items-center gap-1.5 text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">
          <GitBranch class="w-3.5 h-3.5 text-[#1476ff]" />
          <span>多智能体协作 D3 DAG 拓扑画布</span>
        </div>
        <span class="text-slate-300 dark:text-slate-600">·</span>
        <span class="text-[11.5px] text-slate-500 dark:text-slate-400 tabular-nums">
          {{ nodes.length }} 节点 · {{ renderedEdges.length }} 动态连线
        </span>
      </div>

      <div class="flex flex-wrap items-center gap-3">
        <!-- 4+1 State Legend with Live Counters -->
        <div class="hidden xl:flex items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-slate-400" />
            <span>待处理 ({{ statusCounts.pending }})</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-[#1476ff] animate-pulse" />
            <span>运行中 ({{ statusCounts.running }})</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-amber-500 animate-pulse" />
            <span>重试中 ({{ statusCounts.retrying }})</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-emerald-500" />
            <span>已完成 ({{ statusCounts.completed }})</span>
          </span>
          <span v-if="statusCounts.blocked > 0" class="inline-flex items-center gap-1">
            <span class="w-2 h-2 rounded-full bg-rose-500" />
            <span>阻塞/历史 ({{ statusCounts.blocked }})</span>
          </span>
        </div>

        <!-- Path Highlight Filter Toggle -->
        <div class="flex items-center gap-1 p-0.5 rounded-md bg-slate-200/70 dark:bg-[#222734]">
          <button
            type="button"
            :class="[
              'h-6 px-2 rounded text-[11px] font-medium transition-colors inline-flex items-center gap-1',
              !highlightPathOnly
                ? 'bg-white dark:bg-[#181b22] text-slate-900 dark:text-slate-100 shadow-2xs'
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
                ? 'bg-white dark:bg-[#181b22] text-[#1476ff] dark:text-[#6ea8ff] shadow-2xs'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900',
            ]"
            @click="highlightPathOnly = true"
          >
            <Filter class="w-3 h-3" />
            <span>仅看关联链路</span>
          </button>
        </div>

        <!-- D3 Zoom & Reset Controls -->
        <div
          class="flex items-center rounded-md border border-slate-200 dark:border-[#2e3445] bg-white dark:bg-[#181b22]"
        >
          <button
            type="button"
            class="w-6 h-6 flex items-center justify-center text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
            title="缩小画布"
            @click="adjustZoom(-0.1)"
          >
            <Minus class="w-3 h-3" />
          </button>
          <span
            class="px-1.5 text-[11px] font-mono tabular-nums text-slate-600 dark:text-slate-300 select-none"
          >
            {{ Math.round(zoomTransform.k * 100) }}%
          </span>
          <button
            type="button"
            class="w-6 h-6 flex items-center justify-center text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
            title="放大画布"
            @click="adjustZoom(0.1)"
          >
            <Plus class="w-3 h-3" />
          </button>
          <button
            type="button"
            class="w-6 h-6 border-l border-slate-200 dark:border-[#2e3445] flex items-center justify-center text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
            title="自适应居中视图"
            @click="fitToViewport"
          >
            <Maximize2 class="w-3 h-3" />
          </button>
          <button
            v-if="hasCustomDragPositions"
            type="button"
            class="h-6 px-1.5 border-l border-slate-200 dark:border-[#2e3445] flex items-center gap-1 text-[10.5px] text-[#1476ff] hover:bg-slate-50 dark:hover:bg-[#222733]"
            title="重置拖拽节点位置"
            @click="resetLayoutAndZoom"
          >
            <RotateCcw class="w-2.5 h-2.5" />
            <span>重置布局</span>
          </button>
        </div>
      </div>
    </div>

    <!-- Interactive D3 SVG Canvas -->
    <div
      class="relative flex-1 min-h-[450px] bg-[#f8fafd] dark:bg-[#12151c] overflow-hidden select-none"
      style="
        background-image: radial-gradient(rgba(148, 163, 184, 0.22) 1px, transparent 1px);
        background-size: 18px 18px;
      "
    >
      <svg
        ref="svgViewportRef"
        class="w-full h-[460px] cursor-grab active:cursor-grabbing"
      >
        <defs>
          <marker
            id="d3-dag-arrow-completed"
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
            id="d3-dag-arrow-flowing"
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
            id="d3-dag-arrow-retrying"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#f59e0b" />
          </marker>
          <marker
            id="d3-dag-arrow-blocked"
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
            id="d3-dag-arrow-pending"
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

        <!-- D3 Zoom & Pan Transform Group -->
        <g
          ref="zoomGroupRef"
          :transform="`translate(${zoomTransform.x}, ${zoomTransform.y}) scale(${zoomTransform.k})`"
        >
          <!-- Stage Column Header Lanes -->
          <g v-for="col in STAGE_HEADERS" :key="col.index">
            <rect
              :x="col.x - 10"
              y="14"
              :width="NODE_WIDTH + 20"
              :height="canvasLogicalHeight - 28"
              rx="10"
              class="fill-slate-200/25 dark:fill-[#181c26]/55 stroke-slate-200/60 dark:stroke-[#232836]"
              stroke-dasharray="4 4"
            />
            <text
              :x="col.x + 2"
              y="36"
              class="text-[11px] font-semibold fill-slate-500 dark:fill-slate-400"
            >
              {{ col.title }}
            </text>
          </g>

          <!-- D3 Directed Bezier Edges Layer -->
          <g
            v-for="edge in renderedEdges"
            :key="edge.id"
            :class="[
              'transition-opacity duration-200',
              isEdgeDimmed(edge) ? 'opacity-25' : 'opacity-100',
            ]"
          >
            <!-- Soft Halo for Highlighted Edges -->
            <path
              v-if="edge.isHighlighted"
              :d="edge.path"
              fill="none"
              :stroke="edgeStrokeColor(edge)"
              stroke-width="6"
              stroke-opacity="0.14"
            />

            <!-- Primary Directed Curve -->
            <path
              :d="edge.path"
              fill="none"
              :stroke="edgeStrokeColor(edge)"
              :stroke-width="edge.isHighlighted ? 2.4 : 1.75"
              :stroke-dasharray="
                edge.state === 'pending' ||
                edge.state === 'blocked' ||
                edge.state === 'retrying'
                  ? '5 4'
                  : undefined
              "
              :marker-end="`url(#d3-dag-arrow-${edge.state})`"
            />

            <!-- Animated Flowing Stream for Running or Retrying Edges -->
            <path
              v-if="edge.state === 'flowing' || edge.state === 'retrying'"
              :d="edge.path"
              fill="none"
              :stroke="edge.state === 'retrying' ? '#fbbf24' : '#60a5fa'"
              stroke-width="2.6"
              stroke-dasharray="6 8"
              class="dag-edge-flowing"
            />

            <!-- Edge Midpoint Status Text -->
            <text
              :x="edge.labelX"
              :y="edge.labelY"
              text-anchor="middle"
              class="text-[10px] font-mono fill-slate-500 dark:fill-slate-400"
            >
              {{ edge.labelText }}
            </text>
          </g>

          <!-- Draggable & Clickable DAG Node Cards (foreignObject inside D3 <g>) -->
          <g
            v-for="item in positionedNodes"
            :key="item.node.task_id"
            data-dag-node="true"
            :data-task-id="item.node.task_id"
            :transform="`translate(${item.x}, ${item.y})`"
            class="cursor-pointer"
            @mouseenter="hoveredNodeId = item.node.task_id"
            @mouseleave="hoveredNodeId = ''"
            @click.stop="emit('select-node', item.node)"
          >
            <!-- Input Port Circle -->
            <circle
              v-if="item.stageIndex > 0"
              cx="0"
              :cy="item.height / 2"
              r="4.5"
              class="fill-white dark:fill-[#181b22] stroke-slate-400 dark:stroke-slate-500"
              stroke-width="2"
            />

            <!-- Output Port Circle -->
            <circle
              v-if="item.stageIndex < 3"
              :cx="item.width"
              :cy="item.height / 2"
              r="4.5"
              class="fill-white dark:fill-[#181b22] stroke-[#1476ff]"
              stroke-width="2"
            />

            <foreignObject
              x="0"
              y="0"
              :width="item.width"
              :height="item.height"
              class="overflow-visible"
            >
              <div
                :class="[
                  'w-full h-full rounded-lg border transition-all overflow-hidden flex flex-col justify-between',
                  nodeCardBorderClass(item),
                  isNodeDimmed(item) ? 'opacity-35' : 'opacity-100',
                ]"
              >
                <!-- Top 3px Visual State Bar -->
                <div :class="['h-1 w-full shrink-0', nodeAccentBarClass(item.visualState)]" />

                <div class="p-2.5 flex-1 flex flex-col justify-between">
                  <!-- Row 1: Visual State (待处理 / 运行中 / 已完成 / 重试中 / 已阻塞) + Live Duration -->
                  <div class="flex items-center justify-between gap-1.5 text-[11px]">
                    <span
                      :class="[
                        'font-semibold inline-flex items-center gap-1',
                        nodeStatusTextClass(item.visualState),
                      ]"
                    >
                      <Loader2
                        v-if="item.visualState === 'running'"
                        class="w-3 h-3 animate-spin"
                      />
                      <RotateCcw
                        v-else-if="item.visualState === 'retrying'"
                        class="w-3 h-3 animate-spin"
                      />
                      <CheckCircle2
                        v-else-if="item.visualState === 'completed'"
                        class="w-3 h-3"
                      />
                      <AlertCircle
                        v-else-if="item.visualState === 'blocked'"
                        class="w-3 h-3"
                      />
                      <Clock v-else class="w-3 h-3" />
                      <span>{{ visualStateLabel(item) }}</span>
                    </span>

                    <span class="font-mono tabular-nums text-[10.5px] text-slate-400">
                      {{ formatNodeDuration(item.node) }}
                    </span>
                  </div>

                  <!-- Row 2: Task Title -->
                  <div
                    class="text-[12px] font-semibold text-slate-900 dark:text-slate-100 line-clamp-2 leading-snug"
                    :title="item.node.title"
                  >
                    {{ item.node.title }}
                  </div>

                  <!-- Row 3: Assigned Agent Profile -->
                  <div class="text-[11px] text-slate-600 dark:text-slate-300 truncate">
                    <span>{{ profileDisplayName(item.node.assignee) }}</span>
                    <span class="text-slate-400 font-mono ml-1">@{{ item.node.assignee }}</span>
                  </div>

                  <!-- Row 4: Quiet Metadata (Toolsets · KBs · Attempts · Clues) -->
                  <div
                    class="pt-1 border-t border-slate-100 dark:border-[#232836] text-[10px] text-slate-500 dark:text-slate-400 tabular-nums truncate"
                  >
                    {{
                      item.isHistoricalSynthesizer
                        ? '格式未通过 · 已演进至新汇总节点'
                        : profileSummaryMeta(item)
                    }}
                  </div>
                </div>
              </div>
            </foreignObject>
          </g>
        </g>
      </svg>

      <!-- Bottom Interactive Hint Overlay -->
      <div
        class="pointer-events-none absolute bottom-2.5 left-3.5 px-2.5 py-1 rounded bg-white/85 dark:bg-[#181b22]/85 border border-slate-200/80 dark:border-[#2a2f3c] text-[10.5px] text-slate-500 dark:text-slate-400 inline-flex items-center gap-1.5"
      >
        <Move class="w-3 h-3 text-[#1476ff]" />
        <span>支持滚轮缩放、画布平移、拖拽节点调整位置；点击任意节点在右侧查看详情</span>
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
  animation: dagDashFlow 0.85s linear infinite;
}
</style>
