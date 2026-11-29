# Hermes SecOps Studio — 协作任务中心（Hermes Kanban Swarm）实施文档 v2.1

> **文档状态**：评审修订定稿（仅设计规划，尚未修改业务代码）  
> **适用基线**：Hermes SecOps Studio v1.2（Node.js `24.*` / Python `3.14` / `hermes-agent 0.23.1` / `openviking 0.5.6.2`）  
> **修订说明**：吸收技术评审结论，修正与 `hermes-agent v0.23.1` 源码的三处契约偏差、实测确认原生 `kanban dispatch + --idle-exit gateway` 可行性，并将首版严格收敛为「单模板 + 固定拓扑 + 轮询展示 + 可验证取消/重试」的最小可交付闭环。

---

## 1. 关键核实结论：优先使用 Hermes 原生 Dispatcher + `--idle-exit` Gateway

### 1.1 仓库红线与本地实测核实
1. **`AGENTS.md` 并无禁用 `hermes gateway` 的红线**：`AGENTS.md` 约束的是「单轨 Agent（1 Agent = 1 Hermes Profile，不引入自研轻量智能体）」「ACP 启动参数顺序 `hermes --yolo acp`」与端口/容器拓扑，未禁止 Kanban 原生调度拉起按需退出的 Gateway。
2. **隔离环境实跑验证通过（`hermes-agent v0.23.1`）**：
   - `AF_UNIX` 套接字绑定可用（`AF_UNIX_BIND: OK`）。
   - 设置 `HERMES_HOME=${BRIDGE_DATA_DIR}`、`HERMES_KANBAN_HOME=${BRIDGE_DATA_DIR}` 后，原生 `resolve_profile_env()` 直接命中现有 `${BRIDGE_DATA_DIR}/profiles/{incident-triage,sec-product-ops,biz-consult}`，无需搬迁 Profile 目录。
   - 实跑 `hermes kanban boards create <slug>` → `swarm --json` → `dispatch`，原生自动完成原子 `claim`、拉起 `kanban_worker_client`（~82 MB RSS）并按需启动 `--idle-exit` Gateway（~280 MB RSS，闲置自动退出）执行真实会话。

### 1.2 为什么优先原生 Dispatcher（以及唯一回退条件）

| 维度 | 方案 C-Native（**首版推荐**：原生 `kanban dispatch` + 按需 `--idle-exit` Gateway） | 方案 C-Fallback（仅目标环境禁 `AF_UNIX` 或内存硬受限时启用：Bridge 调 ACP 池） |
| :--- | :--- | :--- |
| **调度/租约/恢复** | **完全复用原生**（领取、心跳续租、崩溃回收、失败熔断、`claim_lock` 防迟到覆盖均由 Hermes 内核承担） | Bridge 自行承担领取、取消、超时回收与结果回写（固定拓扑，不造通用运行时） |
| **工具归属与 Board 隔离** | **原生强制校验**：`gateway/session_kanban.py` 自动注入 `HERMES_KANBAN_TASK` / `RUN_ID` / `CLAIM_LOCK` / `DB`，Worker 只能操作自己当前领取的这张卡 | 共享 ACP 进程**不开启原生 `kanban` 工具**，全部由 Bridge 代写卡片与状态，Agent 仅返回结构化 JSON |
| **安全边界配套** | Profile `config.yaml` 必须同步写 **`platform_toolsets.cli`**（与 `acp` 同份只读清单）+ 既有 `agent.disabled_toolsets` | 直接沿用既有 `platform_toolsets.acp` + `agent.disabled_toolsets` |
| **资源控制** | 限制并发 `max_in_progress=2`、`max_in_progress_per_profile=1`，峰值额外内存约 ~700 MB，闲置自动退出 | 复用 `MAX_ACP_PROCESSES=6`，需预留交互对话槽位 |
| **Bridge 代码量** | 极薄业务适配（~200 行，仅封装建图、定时 trigger `dispatch`、查询聚合与校验） | 中等（~400 行，含执行编排与取消态锁） |

> **决策**：首版按 **方案 C-Native** 落地；若部署目标环境明确禁用 `AF_UNIX` 或单容器内存无法承载额外 ~700 MB，再切 **方案 C-Fallback**，**绝不混搭两套调度运行时**。

---

## 2. 产品定位与首版收敛范围

### 2.1 明确产品定位：「协作任务中心」
- **对话（`ChatWorkspace.vue`）** 与 **任务调试（`TaskDebugView.vue`，`/api/v1/tasks`）**：继续承接普通单 Agent 研判与 SOAR 单次结构化调用，不做改动。
- **协作任务中心（新增独立一级页面 `SwarmCenterView.vue`）**：**只管理多智能体协作（Hermes Kanban Swarm）任务**。
- **首版业务闭环口径**：**从告警发起（复用 `ALERT_API_URL` 预填）→ 2 个只读 Profile 并行查证 → Verifier 复核 → Synthesizer 输出带证据引用的逐项验收结论 → 结果页一键回链原告警/事件**（外部系统写回动作后置）。

### 2.2 首版保留 vs 明确后置（严控复杂度）

| 首版必做（MVP） | 明确后置（Phase 2） |
| :--- | :--- |
| **1 个「事件研判」模板**：2 个只读 Worker（`incident-triage` + `sec-product-ops`）→ Verifier（`biz-consult`）→ Synthesizer（`incident-triage`），固定拓扑 | 产品故障诊断 / 漏洞影响分析模板铺开、多来源预填（漏洞/工单/故障）、结论写回外部事件 API |
| 告警预填 + 手动创建（共用右侧新建抽屉）、任务列表（6 列 + 当前/已归档）、详情三页签（概览 / 执行 / 结果）、证据引用与回链原告警 | 原生附件上传增删链路、Google Drive 报告导出、一键沉淀结论至 OpenViking |
| **详情定时轮询刷新状态**（如每 3s），展示已保存的节点摘要、历史尝试（`task_runs`）与 worker 日志回看 | 混合 Kanban 事件与 ACP 文本流的实时 WS、全量 `after_seq` 补帧与工具流回放 |
| 可验证的**取消**、失败/超时原因查看、**重试**（保留历史 `task_runs`）、**基于此任务继续调查**（只读引用原结论）、**终态归档与还原** | 运行中暂停并在线修改范围/验收项、Verifier 多轮自动打回、节点换人/单节点控制、强制归档与跨 Swarm 依赖阻断、永久删除 |

---

## 3. 架构与关键契约对齐（已修正 v2.0 全部三处问题）

### 3.1 总体架构（方案 C-Native）

```text
Vue 3「协作任务中心」(SwarmCenterView / SwarmCreateDrawer / SwarmDetailView)
   │  6 个 REST 接口 (/api/v1/swarms/*) + 详情页定时轮询 (3s)
   ▼
Express (3000) ──► FastAPI 平台后端 (18080)
   │                • RBAC 校验（readonly / agent_admin / platform_admin）
   │                • 跨 Profile 授权与启用状态校验
   │                • 告警预填解析（复用既有 ALERT_API_URL）
   │  X-Bridge-Token
   ▼
Agent-Bridge (19000) —— 极薄适配层
   └── bridge/swarm_service.py
         • 写入：剥离 PYTHONPATH 调用 `<hermes-venv>/bin/hermes kanban --board <slug> ...`
                 环境变量固定 HERMES_HOME=${BRIDGE_DATA_DIR}, HERMES_KANBAN_HOME=${BRIDGE_DATA_DIR}
         • 调度触发：后台定时（每 3s）对活跃 Board 调用一次 `hermes kanban --board <slug> dispatch`
         • 只读查询：直读 `${BRIDGE_DATA_DIR}/kanban/boards/<slug>/kanban.db` + worker log
         • 索引元表：`bridge.db` 中 1 张极薄 `swarm_index` 表（来源、外链、归档标记、创建人、父 Swarm）
   ▼
Hermes 原生 Kanban Dispatcher + 按需 `--idle-exit` Gateway
   • 严格按 `${BRIDGE_DATA_DIR}/profiles/<name>/config.yaml` 的 `platform_toolsets.cli` + `agent.disabled_toolsets` 限权
   • 自动注入 HERMES_KANBAN_TASK / RUN_ID / CLAIM_LOCK / DB，强制卡片与 Board 归属校验
   • 采集证据统一走既有只读工具与 OpenViking MCP
```

### 3.2 对齐 `hermes-agent v0.23.1` 源码的 4 项硬校正
1. **目录路径对齐**：
   - `HERMES_KANBAN_HOME` 指向根路径 `${BRIDGE_DATA_DIR}`（**不是** `${BRIDGE_DATA_DIR}/kanban`），因为 `kanban_db.boards_root()` 会自动追加 `kanban/boards`。
   - 写入（CLI）与只读查询（SQLite `mode=ro`）统一落在：**`${BRIDGE_DATA_DIR}/kanban/boards/<board_slug>/kanban.db`**，worker 日志位于 **`${BRIDGE_DATA_DIR}/kanban/boards/<board_slug>/logs/<task_id>.log`**。
2. **原生卡片状态枚举对齐**：
   - 使用 `hermes_cli/kanban_workflow.py` 真实状态：`triage`、`todo`、`scheduled`、`ready`、`running`（**非 `in_progress`**）、`blocked`、`review`、`done`、`archived`。
3. **只读工具权限与审计边界明确**：
   - `bridge/storage.py` 生成 Profile `config.yaml` 时，将与 `platform_toolsets.acp` 完全一致的只读工具白名单同步写入 **`platform_toolsets.cli`**（因 `gateway/session_kanban.py` 以 `platform='cli'` 运行看板任务），配合 `agent.disabled_toolsets` 持续封禁 `terminal`、`file`、`code_execution`。
   - **审计口径清晰区分**：交互对话与单次任务的工具审计查 `permission_logs`；协作任务的执行轨迹、尝试历史与输出查原生 `kanban.db`（`task_runs`、`task_events`）与 `<board_dir>/logs/<task_id>.log`，列表/详情/结果读取共用同一套 RBAC 与 Profile 归属校验。
4. **状态语义严格收紧（不误导分析师）**：
   - **可验证的取消**：取消操作依次执行 `hermes kanban reclaim` / 终止关联 `worker_pid` → 轮询确认无活跃 worker 进程 → 在 `swarm_index` 标记 `cancelled_at` 并阻止后续 `dispatch` 继续派发；原生 `claim_lock` + `run_id` 确保迟到输出无法覆盖后续重试。
   - **禁止末轮纯文本兜底 `complete`**：严禁在缺少有效结构化回执时把 Synthesizer 判为「已完成」。任务展示为「已完成」必须同时满足：① Synthesizer 卡片原生状态为 `done`；② 其结果通过结构化 JSON Schema 校验（包含 `verdict`、`summary`、`criteria_results[]` 与 `evidence_refs[]`）。允许某条验收项有效标为 `insufficient_evidence`（并注明数据缺口）后正常交付；若无有效结构化回执或进程异常中断，任务状态统一展示为 **「中断 / 待重试」**。
   - **归档不改动原生历史卡片状态**：归档仅写入 `swarm_index.archived_at`（且仅允许终态任务归档）；原生 `kanban.db` 中所有卡片保留真实历史状态（`done` / `blocked` / `failed`），还原只需清空 `archived_at` 即可无损恢复，且完整保留历史 `task_runs` 与日志回看。
   - **补充信息生效边界透明**：运行中通过「补充信息」调用 `hermes kanban --board <slug> comment <root_id>` 写入 Root 黑板评论，明确告知用户该线索会由**后续新建/下一阶段节点（或重试尝试）**读取，不宣称能热注入已在进行中的单次 LLM turn。

---

## 4. 数据存储设计（1 张极薄索引表 + 原生 `kanban.db`）

### 4.1 `bridge.db` 唯一新增表：`swarm_index`
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT PK` | Swarm ID，同时作为 `board_slug`（`msn-<short_id>`，测试用 `vrf-msn-*`） |
| `title` | `TEXT NOT NULL` | 任务名称（支持重命名，不覆盖 Root 原文） |
| `root_task_id` | `TEXT NOT NULL` | `hermes kanban swarm --json` 返回的 Root 卡 ID |
| `synthesizer_task_id` | `TEXT NOT NULL` | Synthesizer 卡 ID（用于结果校验与终态判断） |
| `mission_type` | `TEXT NOT NULL` | 首版固定 `incident_triage`（预留扩展） |
| `source_type` | `TEXT` | `manual` \| `alert` |
| `source_id` | `TEXT` | 告警编号（如 `ALT-2026-0891`） |
| `source_url` | `TEXT` | 跳回关联告警/事件的链接 |
| `related_objects_json` | `TEXT` | 关联对象列表（主机、账号、IP 等） |
| `original_goal` | `TEXT NOT NULL` | 创建时填写的一句话目标（永久只读留档） |
| `scope_json` | `TEXT NOT NULL` | 调查范围（租户、对象、取证时间窗、操作约束提示） |
| `criteria_spec_json` | `TEXT NOT NULL` | 创建时确定的可编辑验收标准清单（`[{ id, title }]`） |
| `parent_swarm_ids_json` | `TEXT` | 「基于此任务继续调查」关联的来源 Swarm ID（上限 8 个，只读引用） |
| `creator_id` | `TEXT NOT NULL` | 创建人 `user_id` |
| `cancelled_at` | `TEXT` | 经确认停止后写入的取消时间戳（非空则调度器跳过该 Board） |
| `archived_at` | `TEXT` | 终态归档时间戳（非空则归入「已归档」列表，清空即还原） |
| `created_at` / `updated_at` | `TEXT` | 时间戳 |

### 4.2 最终结构化输出校验契约（Synthesizer 必返）
```json
{
  "verdict": "compromised | benign | suspicious | inconclusive",
  "summary": "综合研判结论摘要",
  "criteria_results": [
    {
      "id": "c1",
      "title": "核对身份系统中的登录与 MFA 记录",
      "status": "satisfied | unsatisfied | insufficient_evidence",
      "evidence_refs": ["tool:siem_query#1", "kb:viking://resources/kb-soc-runbooks/..."],
      "gap_note": "若为 insufficient_evidence/unsatisfied，说明缺少哪一段数据"
    }
  ],
  "unresolved_items": ["尚待人工确认的事项"]
}
```
- **验收进度计算**：列表与详情均按校验通过后的 `criteria_results` 展示（例如 `2/3 满足 · 1 证据不足`）；运行中未结案时显示 `0/3 待核验`。

### 4.3 展示状态派生规则（单一口径，无冲突）
| 展示状态 | 精确判定条件 | 允许操作 |
| :--- | :--- | :--- |
| **`archived`（已归档）** | `swarm_index.archived_at IS NOT NULL` | 还原至原终态列表 |
| **`cancelled`（已取消）** | `swarm_index.cancelled_at IS NOT NULL` 且无存活 `worker_pid` | 查看已有结果、基于此任务继续调查、归档 |
| **`completed`（已完成）** | Synthesizer 卡 `status == 'done'` **且**其最终结果通过结构化 Schema 校验 | 查看结果与逐项验收、回链告警、基于此任务继续调查、归档 |
| **`failed`（中断 / 失败 / 超时）** | 存在卡片熔断/超时/`blocked`，或 Synthesizer `done` 但缺少有效结构化回执 | 查看原因与部分结果、**重试**（保留历史 `task_runs`）、基于此任务继续调查、归档 |
| **`running`（运行中）** | 存在 `running` 或已完成部分 Worker 且仍有 `ready`/`todo` 卡片待执行 | 查看分工与节点日志、**补充信息**（写 Root 黑板评论）、**取消** |
| **`queued`（排队中）** | 全部 Worker 尚未启动（全 `ready`/`todo` 等待全局并发槽位） | 查看排队原因、**取消** |

---

## 5. 极简 API 契约（6 个 REST 接口，无首版 WS）

全部挂在 `/api/v1/swarms/*`，由 `backend/main.py` 统一校验 RBAC 与跨 Profile 授权后转发至 `bridge/`：

| 接口 | 权限 | 用途 |
| :--- | :--- | :--- |
| `GET /api/v1/swarms/prefill` | `readonly+` | 返回「事件研判」默认模板与验收项；带 `?source_type=alert&source_id=xxx` 或 `?parent_swarm_id=xxx` 时自动返回预填标题、关联对象、背景摘要与来源链接 |
| `GET /api/v1/swarms` | `readonly+` | 列表查询（`view=active\|archived`、`q`、`status`、`page`、`page_size`），聚合派生状态、验收进度与最近活动时间 |
| `POST /api/v1/swarms` | `agent_admin+` | 校验所有参与 Profile 启用且已授权 + `parent_swarm_ids <= 8` → `boards create` + `swarm --json` → 写 `swarm_index` 并立即触发首次 `dispatch`（支持 `idempotency_key`） |
| `GET /api/v1/swarms/{id}` | `readonly+` | 聚合详情三页签全量数据：元数据、原始目标、范围与 Profile 实际可用工具清单、验收清单与核对状态、4 阶段节点卡片（含 `task_runs` 与节点日志片段）、黑板评论与最终结构化结果 |
| `POST /api/v1/swarms/{id}/comments` | `agent_admin+` | **补充信息**：向 Root 卡写入评论（`hermes kanban --board <id> comment <root_id>`），供后续节点/重试读取 |
| `POST /api/v1/swarms/{id}/control` | `agent_admin+` | 统一控制动作：`rename` / `cancel`（可验证终止 worker 后写 `cancelled_at`）/ `retry`（清理 `cancelled_at` 并对失败/阻塞卡执行 `unblock`，保留历史 `task_runs`）/ `archive`（仅终态，写 `archived_at`）/ `restore`（清 `archived_at`） |

> 节点历史日志按需拉取可复用详情接口或附带 `GET /api/v1/swarms/{id}/nodes/{task_id}/log`（直读 `<board_dir>/logs/<task_id>.log` 并校验 `task_id` 属于该 Board，防止路径穿越）。

---

## 6. 前端页面设计（仅 3 个核心组件）

1. **导航与双入口**：
   - `src/App.vue` 一级导航在「对话」之后新增 **「协作任务」**（`ViewId = 'swarms'`，`readonly` 可只读查看）。
   - 支持 URL 深链 `?view=swarms&action=create&source_type=alert&source_id=ALT-xxx` 与 `ChatWorkspace.vue` 告警会话一键转入，均打开同一张新建任务抽屉。
2. **3 个核心组件（`src/components/swarms/`）**：
   - **`SwarmCenterView.vue`**：列表与容器。顶部分「当前任务」「已归档」；支持状态筛选与关键词搜索（任务名/告警编号/关联对象）；表格 6 列：**任务名称、关联对象、类型、状态、验收进度、最近活动**；进入详情返回时保留当前查询条件。
   - **`SwarmCreateDrawer.vue`**：右侧新建抽屉（单表单双入口）。字段按顺序清晰呈现：
     1. 任务名称（来源自动生成，可改）+ 类型（「事件研判」首版模板）；
     2. 背景和资料（展示带入的告警摘要/关联对象/来源任务，可补充或移除误带入项）；
     3. 一句话任务目标；
     4. 可编辑验收标准清单（默认预填事件研判 3 条：身份登录与 MFA / 终端或 VPN 关联 / 结论+证据引用+未确认事项）；
     5. **范围与权限分离展示**：上方编辑租户、对象、取证时间窗与操作约束提示；下方只读展示参与 Profile 实际可用的工具边界（如「只读知识库与授权工具；禁止终端/文件写入/代码执行」）；
     6. 角色分工预览（2 Workers + Verifier + Synthesizer，支持勾选可用 Profile，高级选项放任务超时）；主按钮 **「创建并运行」**。
   - **`SwarmDetailView.vue`**：详情顶栏（重命名、状态徽章、取消/重试/归档/还原/基于此任务继续调查）+ **3s 定时轮询** + 严格 **3 页签**：
     - **概览**：原始目标（只读留档）、调查范围 vs 工具实际权限、逐条验收清单、失败/阻塞原因。
     - **执行**：四阶段节点看板（Root 黑板 → 2 并行 Workers → Verifier → Synthesizer），点击节点查看子任务摘要、历史尝试（`task_runs`）与持久化 worker 日志；底部提供「补充信息」输入框（注明将注入后续节点或下次重试）。
     - **结果**：最终研判结论、**逐项验收核对表**（明确标出 `满足 / 未满足 / 证据不足`、证据引用与数据缺口说明）、未解决事项、「跳回关联告警/事件」入口与「基于此任务继续调查」按钮。

---

## 7. 实施门槛（Go / No-Go Gate）与分步路线

### Step 0：实施前唯一硬门槛（先跑通再写页面）
在编写任何前端页面或完整路由前，先用仓库锁定的 `hermes-agent v0.23.1` 在真实环境中完成以下最小端到端脚本验证：
1. **完整协作闭环**：从一条历史告警数据创建 Swarm Board → 2 个只读 Profile（同步写入 `platform_toolsets.cli`）并行查证 → Verifier 复核 → Synthesizer 输出**通过 Schema 校验**且带证据引用的逐项验收结论（含有效 `insufficient_evidence` 场景）。
2. **只读工具核验**：确认 worker 日志中实际启用的工具集合不含 `terminal`、`file`、`code_execution`。
3. **取消与重试闭环**：对运行中 Swarm 执行取消，确认 worker 进程退出、迟到输出不会覆盖后续尝试；随后执行重试，确认历史 `task_runs` 完整保留且新尝试成功收口。

### Step 1：后端极薄适配 + 验证门禁
- `bridge/storage.py`：新增 `swarm_index` 表；Profile `config.yaml` 同步写 `platform_toolsets.cli`。
- `bridge/swarm_service.py` + `bridge/main.py` + `backend/main.py`：落地 6 个 REST 接口、定时 `dispatch` 触发与 RBAC/Profile 权限校验。
- `.verification/` 同步新增 `swarms` 域、`L4` 边界用例（路径对齐、只读 `cli` 工具集守卫、无有效结构化回执不判完成、可验证取消防迟到覆盖、终态归档不改历史卡片状态）及 `vrf-msn-*` 清理规则。

### Step 2：前端协作任务中心 3 组件 + E2E 闭环
- 落地 `SwarmCenterView.vue`、`SwarmCreateDrawer.vue`、`SwarmDetailView.vue` 与告警深链/对话页入口。
- 补齐 `L1` E2E 用例覆盖「告警预填 → 建图执行 → 补充信息 → 核对验收与回链 → 取消/重试 → 归档/还原 → 派生后续调查」，全量通过后交付。
