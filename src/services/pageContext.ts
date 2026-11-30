import type { ViewId } from '../types';

export interface CapturedPageContext {
  viewId: ViewId;
  viewLabel: string;
  title: string;
  urlPath: string;
  capturedAt: string;
  headings: string[];
  selectedText: string;
  excerpt: string;
  charCount: number;
  truncated: boolean;
}

export interface ParsedMessageContext {
  header: string;
  body: string;
  userText: string;
}

export interface ViewQuickPrompt {
  id: string;
  label: string;
  prompt: string;
}

export const VIEW_LABELS: Record<ViewId, string> = {
  chat: '对话',
  swarms: '协作任务',
  agents: '智能体',
  skills: '技能库',
  tools: '工具库',
  knowledge: '知识库',
  tasks: '任务调试',
  models: '模型运维',
};

const MAX_EXCERPT_CHARS = 3200;
const MAX_SELECTION_CHARS = 1200;

const CONTEXT_OPEN_PREFIX = '[页面上下文 | ';
const CONTEXT_CLOSE_TAG = '[/页面上下文]';

function formatNowTime(): string {
  const d = new Date();
  return d.toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}

function isHiddenElement(el: Element): boolean {
  if (el.getAttribute('aria-hidden') === 'true') return true;
  if (el.getAttribute('data-floating-assistant') === 'true') return true;
  const htmlEl = el as HTMLElement;
  if (htmlEl.hidden) return true;
  const style = window.getComputedStyle(el);
  return style.display === 'none' || style.visibility === 'hidden';
}

function getSafePageSelection(): string {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed) return '';
  const anchor = sel.anchorNode;
  if (anchor) {
    const anchorEl =
      anchor.nodeType === Node.ELEMENT_NODE
        ? (anchor as Element)
        : anchor.parentElement;
    if (anchorEl?.closest('[data-floating-assistant="true"]')) {
      return '';
    }
  }
  const text = sel.toString().replace(/\s+/g, ' ').trim();
  if (!text) return '';
  return text.length > MAX_SELECTION_CHARS
    ? `${text.slice(0, MAX_SELECTION_CHARS)}…`
    : text;
}

function extractHeadings(root: HTMLElement): string[] {
  const seen = new Set<string>();
  const headings: string[] = [];
  const nodes = root.querySelectorAll('h1, h2, h3, [data-page-title]');
  for (const node of Array.from(nodes)) {
    if (isHiddenElement(node)) continue;
    const txt = (node.textContent || '').replace(/\s+/g, ' ').trim();
    if (!txt || txt.length > 100 || seen.has(txt)) continue;
    seen.add(txt);
    headings.push(txt);
    if (headings.length >= 6) break;
  }
  return headings;
}

function extractFormContext(root: HTMLElement): string[] {
  const hints: string[] = [];
  const selects = root.querySelectorAll('select');
  for (const sel of Array.from(selects)) {
    if (isHiddenElement(sel)) continue;
    const option = sel.selectedOptions?.[0];
    const label = option?.textContent?.replace(/\s+/g, ' ').trim();
    if (label && label.length <= 60) {
      hints.push(`当前选项：${label}`);
    }
    if (hints.length >= 4) break;
  }

  const inputs = root.querySelectorAll('input[type="text"], input[type="search"], textarea');
  for (const input of Array.from(inputs)) {
    if (isHiddenElement(input)) continue;
    const val = (input as HTMLInputElement | HTMLTextAreaElement).value?.trim();
    if (val && val.length >= 2) {
      const placeholder = input.getAttribute('placeholder') || '输入项';
      const snippet = val.length > 160 ? `${val.slice(0, 160)}…` : val;
      hints.push(`${placeholder}：${snippet}`);
    }
    if (hints.length >= 6) break;
  }
  return hints;
}

function extractStructuredText(root: HTMLElement): string {
  const lines: string[] = [];
  const blockTags = new Set([
    'DIV',
    'SECTION',
    'ARTICLE',
    'MAIN',
    'ASIDE',
    'HEADER',
    'FOOTER',
    'P',
    'H1',
    'H2',
    'H3',
    'H4',
    'H5',
    'H6',
    'LI',
    'UL',
    'OL',
    'PRE',
    'BLOCKQUOTE',
    'DT',
    'DD',
  ]);
  const skipTags = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'TEMPLATE']);

  let currentBuffer = '';

  function flushLine() {
    const cleaned = currentBuffer.replace(/[ \t]+/g, ' ').trim();
    if (cleaned) {
      lines.push(cleaned);
    }
    currentBuffer = '';
  }

  function walk(node: Node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = (node.textContent || '').replace(/\s+/g, ' ');
      if (text.trim()) {
        currentBuffer += (currentBuffer ? ' ' : '') + text.trim();
      }
      return;
    }

    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const el = node as Element;
    const tag = el.tagName.toUpperCase();

    if (skipTags.has(tag) || isHiddenElement(el)) return;

    if (tag === 'TR') {
      flushLine();
      const cells = Array.from(el.querySelectorAll(':scope > th, :scope > td'))
        .filter((cell) => !isHiddenElement(cell))
        .map((cell) => (cell.textContent || '').replace(/\s+/g, ' ').trim())
        .filter(Boolean);
      if (cells.length > 0) {
        lines.push(cells.join(' | '));
      }
      return;
    }

    if (tag === 'PRE') {
      flushLine();
      const preText = (el.textContent || '').trim();
      if (preText) {
        const clipped = preText.length > 900 ? `${preText.slice(0, 900)}\n…(已截断)` : preText;
        lines.push(clipped);
      }
      return;
    }

    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
      return;
    }

    const isBlock = blockTags.has(tag);
    if (isBlock) flushLine();

    for (const child of Array.from(el.childNodes)) {
      walk(child);
    }

    if (isBlock) flushLine();
  }

  walk(root);
  flushLine();

  const deduped: string[] = [];
  for (const line of lines) {
    if (deduped.length > 0 && deduped[deduped.length - 1] === line) continue;
    deduped.push(line);
  }

  return deduped.join('\n');
}

export function captureCurrentPageContext(
  viewId: ViewId,
  mainEl: HTMLElement | null
): CapturedPageContext {
  const viewLabel = VIEW_LABELS[viewId] || viewId;
  const selectedText = getSafePageSelection();
  const capturedAt = formatNowTime();
  const urlPath = `${window.location.pathname}${window.location.search}`;

  if (!mainEl) {
    return {
      viewId,
      viewLabel,
      title: viewLabel,
      urlPath,
      capturedAt,
      headings: [],
      selectedText,
      excerpt: '',
      charCount: selectedText.length,
      truncated: false,
    };
  }

  const headings = extractHeadings(mainEl);
  const formHints = extractFormContext(mainEl);
  const rawBody = extractStructuredText(mainEl);

  const combinedParts: string[] = [];
  if (formHints.length > 0) {
    combinedParts.push(`【页面状态】\n${formHints.join('\n')}`);
  }
  if (rawBody) {
    combinedParts.push(rawBody);
  }
  const fullText = combinedParts.join('\n\n').trim();
  const truncated = fullText.length > MAX_EXCERPT_CHARS;
  const excerpt = truncated ? `${fullText.slice(0, MAX_EXCERPT_CHARS)}…` : fullText;

  return {
    viewId,
    viewLabel,
    title: headings[0] || viewLabel,
    urlPath,
    capturedAt,
    headings,
    selectedText,
    excerpt,
    charCount: excerpt.length + selectedText.length,
    truncated,
  };
}

export function formatMessageWithPageContext(
  userText: string,
  ctx: CapturedPageContext
): string {
  const headerLabel =
    ctx.title && ctx.title !== ctx.viewLabel
      ? `${ctx.viewLabel} · ${ctx.title}`
      : ctx.viewLabel;

  const lines: string[] = [
    `${CONTEXT_OPEN_PREFIX}${headerLabel}]`,
    `当前页面：${ctx.viewLabel}（${ctx.viewId}）`,
    `抓取时间：${ctx.capturedAt}`,
  ];

  if (ctx.headings.length > 0) {
    lines.push(`关键标题：${ctx.headings.slice(0, 4).join(' / ')}`);
  }

  if (ctx.selectedText) {
    lines.push(`用户划选片段：\n${ctx.selectedText}`);
  }

  if (ctx.excerpt) {
    lines.push(`页面内容摘要：\n${ctx.excerpt}`);
  }

  lines.push(CONTEXT_CLOSE_TAG);

  return `${lines.join('\n')}\n\n${userText.trim()}`;
}

export function parseMessageWithPageContext(
  rawText: string
): ParsedMessageContext | null {
  if (!rawText || !rawText.startsWith(CONTEXT_OPEN_PREFIX)) {
    return null;
  }
  const closeIdx = rawText.indexOf(CONTEXT_CLOSE_TAG);
  if (closeIdx === -1) return null;

  const firstNewlineIdx = rawText.indexOf('\n');
  if (firstNewlineIdx === -1 || firstNewlineIdx > closeIdx) return null;

  const headerLine = rawText.slice(0, firstNewlineIdx).trim();
  if (!headerLine.endsWith(']')) return null;

  const header = headerLine.slice(CONTEXT_OPEN_PREFIX.length, -1).trim();
  const body = rawText.slice(firstNewlineIdx + 1, closeIdx).trim();
  const userText = rawText.slice(closeIdx + CONTEXT_CLOSE_TAG.length).trim();

  return {
    header: header || '当前页面',
    body,
    userText: userText || rawText,
  };
}

export function getQuickPromptsForView(viewId: ViewId): ViewQuickPrompt[] {
  switch (viewId) {
    case 'swarms':
      return [
        {
          id: 'swarm-summary',
          label: '总结协作任务进展与风险',
          prompt: '请基于当前协作任务页面的内容，总结任务整体进展、关键风险点及当前瓶颈。',
        },
        {
          id: 'swarm-gaps',
          label: '排查未满足验收项',
          prompt: '请分析当前页面中未满足或证据不足的验收项，给出具体排查与补证建议。',
        },
        {
          id: 'swarm-next',
          label: '提炼下一步处置建议',
          prompt: '请结合当前协作任务的证据与状态，列出按优先级排序的下一步安全运营动作。',
        },
      ];
    case 'agents':
      return [
        {
          id: 'agent-risk',
          label: '评估智能体权限与风险',
          prompt: '请审查当前智能体页面展示的 Profile 配置、工具集与运行层级，指出潜在权限风险。',
        },
        {
          id: 'agent-compare',
          label: '对比各智能体分工边界',
          prompt: '请梳理当前页面中各个智能体的职责、绑定知识库与模型配置，分析是否存在重叠或盲区。',
        },
        {
          id: 'agent-opt',
          label: '给出配置优化建议',
          prompt: '请针对当前页面中的智能体配置，给出并发、工具最小权限和知识库绑定的优化建议。',
        },
      ];
    case 'skills':
      return [
        {
          id: 'skill-review',
          label: '解读当前技能流程',
          prompt: '请总结当前技能库页面展示的技能职责、适用场景与核心执行步骤。',
        },
        {
          id: 'skill-sec',
          label: '核查最小权限合规',
          prompt: '请检查当前技能声明的工具权限与内容描述是否遵循只读研判和最小权限原则。',
        },
        {
          id: 'skill-case',
          label: '生成演练测试场景',
          prompt: '请基于当前页面中的技能内容，设计 2 个可用于验证该技能效果的安全运营测试场景。',
        },
      ];
    case 'tools':
      return [
        {
          id: 'tool-risk',
          label: '梳理高风险工具与 MCP',
          prompt: '请分析当前工具库页面中的工具集风险等级与 MCP 连接状态，指出需要重点审计的项。',
        },
        {
          id: 'tool-troubleshoot',
          label: 'MCP 排障建议',
          prompt: '请结合当前页面的 MCP 配置与状态，给出连通性排查和安全凭据管理建议。',
        },
        {
          id: 'tool-min',
          label: '推荐只读研判组合',
          prompt: '请结合当前工具库，为告警研判场景推荐一套最小化的只读工具集组合。',
        },
      ];
    case 'knowledge':
      return [
        {
          id: 'kb-summary',
          label: '提炼知识库/记忆要点',
          prompt: '请结合当前知识库或长期记忆页面展示的内容，提炼核心规则与关键结论。',
        },
        {
          id: 'kb-checklist',
          label: '生成安全核查清单',
          prompt: '请依据当前页面中的知识库文档或检索命中片段，整理一份可执行的安全核查清单。',
        },
        {
          id: 'kb-gap',
          label: '识别知识覆盖盲区',
          prompt: '请根据当前知识库文档列表与召回内容，评估还有哪些安全运营场景需要补充知识文档。',
        },
      ];
    case 'tasks':
      return [
        {
          id: 'task-diagnose',
          label: '分析任务结果与异常',
          prompt: '请解读当前任务调试页面中的执行状态、输出结果或错误信息，定位根因并给出修复建议。',
        },
        {
          id: 'task-schema',
          label: '校验输出 Schema 合规',
          prompt: '请核对当前任务的结构化输出与预期 Schema，指出字段缺失或格式风险。',
        },
        {
          id: 'task-retry',
          label: '优化输入提示词',
          prompt: '请基于当前任务的输入和执行表现，给出更稳定的提示词或超时参数优化建议。',
        },
      ];
    case 'models':
      return [
        {
          id: 'model-audit',
          label: '分析运行态与审计日志',
          prompt: '请总结当前模型运维页面中的运行态进程、提供商延迟或审计日志要点，标出异常项。',
        },
        {
          id: 'model-provider',
          label: '排查模型连通性风险',
          prompt: '请结合当前页面的提供商配置与延迟信息，分析潜在的可用性或限流风险。',
        },
        {
          id: 'model-snapshot',
          label: '梳理配置变更与回滚策略',
          prompt: '请根据当前页面的配置快照或变更记录，评估近期高风险变更并说明回滚注意事项。',
        },
      ];
    case 'chat':
    default:
      return [
        {
          id: 'chat-summary',
          label: '总结当前对话核心结论',
          prompt: '请基于当前对话上下文，用简洁要点总结核心研判结论、已获取证据和待确认项。',
        },
        {
          id: 'chat-actions',
          label: '整理待跟进安全动作',
          prompt: '请基于当前对话内容，列出安全运营人员接下来需要复核与执行的动作清单。',
        },
        {
          id: 'chat-brief',
          label: '生成事件汇报摘要',
          prompt: '请把当前对话中的排查过程与结论整理为一段适合向上级汇报的简明事件摘要。',
        },
      ];
  }
}
