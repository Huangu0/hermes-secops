# Hermes SecOps Studio — 安全运营任务中心与多智能体协作（Kanban Swarm）实施文档 v1.0

> **文档状态**：待评审 / 可直接拆分实施  
> **适用基线**：Hermes SecOps Studio v1.2（Node.js `24.*` / Python `3.14` / `hermes-agent 0.23.1` / `openviking 0.5.6.2`）  
> **架构路线**：独立「任务中心」执行工作台 + **方案 C（原生 Hermes Kanban 状态/DAG 层 + Bridge ACP 调度层 + Scoped Kanban MCP）**  
> **产品参考**：结合安全运营执行工作台范式（借鉴 ARTEX `a9d11cb` 的新建抽屉、原始目标留档、执行与结果同页查看、归档/依赖提示机制，裁剪首版非必要重功能）

---

## 1. 背景、定位与范围边界

### 1.1 为什么独立建设「任务中心」

当前平台已有两类入口：
1. **对话页（`ChatWorkspace.vue`，`/api/v1/conversations`）**：面向即时多轮问答与自由探索，缺少任务级目标留档、逐条验收核对、多角色并行编排与结构化结案回写。
2. **任务调试页（`TaskDebugView.vue`，`/api/v1/tasks`）**：面向 SOAR / 外部系统调用的单次结构化 JSON 接口调试，保留既有 API 契约与回归用例不作破坏性变更。

因此，新增独立一级导航 **「任务中心」**（面向安全运营分析师的执行工作台），以统一任务模型承接：
- **单 Agent 执行（默认）**：适合常规告警核查、单产品排障、定向资料核验。
- **多 Agent 协作（Hermes Kanban Swarm，方案 C）**：适合跨领域事件联合研判、产品故障+安全影响交叉定位、高危漏洞综合影响分析，按 `Root 黑板 → 并行 Workers → Verifier → Synthesizer` 自动协作。

### 1.2 首版范围与明确后置项

- **首版必做（P0 主链路）**：
  1. 从告警/事件深链或任务中心手动打开**同一张新建任务抽屉**，清晰定义「任务目标、背景与资料、可编辑验收标准清单、范围与只读权限、单/多 Agent 执行方式」。
  2. 列表页（「当前任务」「已归档」分视图、6 核心列、状态/类型筛选、关键词搜索、返回保留条件）。
  3. 详情页严格三页签（**概览 / 执行 / 结果**），支持实时流式查看单 Agent 会话或多 Agent Swarm DAG/节点执行过程。
  4. 过程干预：**补充信息**（写时间线/黑板）与**暂停后调整范围/验收标准**严格分离；已结束任务通过**「基于此任务继续调查」**派生关联任务。
  5. 结案与闭环：每条验收标准明确给出 `满足 / 未满足 / 证据不足` 及证据引用/数据缺口，并提供跳回关联事件/工单与一键导出报告能力。
- **明确后置（Phase 2/3）**：
  - 分类拖拽排序、复杂自定义模型链编辑器、冷归档压缩包、全量自由探索图谱、`hermes kanban decompose` 全自动动态拆图、批量改分类与复杂统计报表。

---

## 2. 总体技术架构（方案 C）

### 2.1 架构红线对齐（严格遵守 `AGENTS.md`）

| 既有架构约束 | 本方案落地方式 |
| :--- | :--- |
| **单轨 Agent（1 Agent = 1 Hermes Profile，仅跑 `hermes --yolo acp`）** | **严禁启动 `hermes gateway` 守护进程**；Swarm 中每个 Worker/Verifier/Synthesizer 全部复用现有 `bridge/process_pool.py` 的 `AcpProcessPool`。 |
| **禁止将 `hermes-agent` 放入工作区 + `PYTHONPATH` 隔离** | `bridge`（`.venv`）不直接 `import hermes_cli`，而是通过 `bridge/kanban_adapter.py` 以剥离 `PYTHONPATH` 的受控子进程调用 `/tmp/hermes-venv/bin/hermes`（容器内 `/opt/hermes-venv/bin/hermes`）执行写操作，读操作只读直查 `kanban.db`。 |
| **常驻 ACP 进程多会话复用隔离** | 不依赖进程级环境变量 `HERMES_KANBAN_TASK` 区分卡片；复用 `openviking_mcp.py` 模式新增 **`bridge/kanban_mcp.py`**，按 `task_id` + `assignee == current_profile` + `board_slug` 强制服务端鉴权与审计。 |
| **固定端口布局与三容器拓扑** | 不新增任何外部端口或容器；所有调度与 Kanban 状态管理收敛在 `agent-bridge`（`19000`）内部，平台鉴权与告警联动收敛在 `backend`（`18080`）。 |
| **WebSocket 1:1 透传与 `seq`/`after_seq` 补帧** | 新增 `/ws/v1/missions/{mission_id}?after_seq=N`，复用 `server.ts` 现有 `/ws/` 透传规则与单调递增 `seq` 持久化事件表。 |

### 2.2 端到端数据流拓扑

```text
Vue 3 任务中心 (MissionCenterView.vue / MissionCreateDrawer.vue / MissionDetailView.vue)
   │  REST (/api/v1/missions/*) + WS (/ws/v1/missions/{id}?after_seq=N)
   ▼
Express 代理 (3000) ──► FastAPI 平台后端 (18080)
   │                    • RBAC（readonly / agent_admin / platform_admin）
   │                    • 跨 Profile 权限与启用状态校验
   │                    • 告警/事件/工单来源解析（复用 ALERT_API_URL）
   │  X-Bridge-Token
   ▼
Agent-Bridge (19000)
   ├── MissionService（mission 主表、验收清单、时间线、归档/派生关系、bridge.db）
   ├── KanbanCliAdapter（剥离 PYTHONPATH 调用 hermes kanban ... --json 写入）
   │       └── ${BRIDGE_DATA_DIR}/kanban/boards/<board_slug>/kanban.db（WAL 单一事实源）
   ├── MissionDispatcher（后台协程：排队调度 + 单/多 Agent 路由 + 并发配额 + 熔断/恢复）
   │       │  复用 process_pool.ensure_started(profile) + acquire_activity(profile, "task")
   │       ▼
   ├── AcpProcessPool (MAX_ACP_PROCESSES=6，保留交互槽位)
   │       └── hermes --yolo acp（每 Profile 独立 HERMES_HOME + 只读 toolsets 白名单）
   │              ├── openviking-mcp（只读知识库 L0/L1/L2 检索）
   │              └── kanban-mcp（Scoped 卡片读取、黑板发帖、状态收口、验收打回）
   └── MissionEventHub（写入 mission_events 单调 seq + 广播 WS 实时事件）
```

---

## 3. 存储与数据模型设计

采用 **「双库职责清晰边界」** 原则：
- **`${BRIDGE_DATA_DIR}/kanban/boards/<board_slug>/kanban.db`**（Hermes 原生 SQLite WAL）：存储多智能体 Swarm 的 DAG 节点、父子依赖边、原子 `claim_lock`、卡片 runs 尝试历史、黑板评论（`[swarm:blackboard]`）。
- **`${BRIDGE_DATA_DIR}/bridge.db`**（现有 Bridge SQLite）：新增 4 张业务表，存储安全运营任务元数据、逐条验收标准、关联来源、实时事件游标与时间线。

### 3.1 `bridge.db` 新增表结构

#### 1) `missions`（安全运营任务主表）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT PK` | UUID，前缀 `msn-`（测试用 `vrf-msn-`） |
| `title` | `TEXT NOT NULL` | 任务名称（来源自动生成，允许重命名） |
| `mission_type` | `TEXT NOT NULL` | `incident_triage` \| `product_fault` \| `vuln_impact` |
| `execution_mode` | `TEXT NOT NULL` | `single_agent` \| `multi_agent_swarm` |
| `status` | `TEXT NOT NULL` | `queued` \| `running` \| `paused` \| `completed` \| `failed` \| `timeout` \| `cancelled` \| `archived` |
| `previous_status` | `TEXT` | 归档前状态（用于从已归档精确还原） |
| `source_type` | `TEXT` | `manual` \| `alert` \| `incident` \| `vuln` \| `fault` \| `conversation` |
| `source_id` | `TEXT` | 来源编号（如 `ALT-2026-0891`、`CVE-2026-1234`） |
| `source_url` | `TEXT` | 跳回关联事件/工单的外链或平台内链接 |
| `related_objects_json` | `TEXT` | 关联对象列表（主机、账号、IP、资产、CVE 等） |
| `background_md` | `TEXT` | 背景与资料正文（原始带入 + 人工增删后的留档） |
| `attachments_json` | `TEXT` | 补充资料/证据引用数组（只读元数据，含移除标记） |
| `parent_mission_ids_json` | `TEXT` | 「基于此任务继续调查」关联的来源任务 ID（上限 8 个，只读引用） |
| `original_goal` | `TEXT NOT NULL` | 创建时填写的原始任务目标（**永久只读留档，不被覆盖**） |
| `current_goal` | `TEXT NOT NULL` | 当前生效目标（暂停后经人工确认可微调） |
| `scope_json` | `TEXT NOT NULL` | 调查范围：`{ tenant, targets[], time_window: { start, end }, constraints_note }` |
| `agent_plan_json` | `TEXT NOT NULL` | 单 Agent：`{ profile, skills[] }`；多 Agent：`{ board_slug, workers[], verifier, synthesizer, max_review_rounds }` |
| `kanban_board_slug` | `TEXT` | 多 Agent 模式绑定的 Kanban Board（默认按 `mission_id` 隔离为 `msn-<short_id>`） |
| `kanban_root_task_id` | `TEXT` | Hermes `create_swarm` 返回的 Root 黑板卡片 ID |
| `single_acp_session_id` | `TEXT` | 单 Agent 模式当前 ACP Session ID |
| `timeout_sec` | `INTEGER NOT NULL` | 任务级超时（默认 900s，可配置） |
| `queue_reason` | `TEXT` | 处于 `queued` 时的明确排队原因（如 `并发槽位已满，排第 2 位`） |
| `block_reason` | `TEXT` | 处于 `paused` / 阻塞时的原因说明 |
| `final_summary_json` | `TEXT` | 结构化结论：`{ verdict, confidence, summary_md, evidence_refs[], unresolved_items[], next_actions[] }` |
| `creator_id` | `TEXT NOT NULL` | 创建人 `user_id` |
| `tenant` | `TEXT NOT NULL` | 所属租户 |
| `created_at` / `updated_at` / `last_activity_at` / `started_at` / `finished_at` / `archived_at` | `TEXT` | 时间戳 |
| `idempotency_key` | `TEXT UNIQUE` | 幂等键（如告警一键发起防重复创建） |

#### 2) `mission_criteria`（逐条验收标准清单）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT PK` | 验收项 ID |
| `mission_id` | `TEXT NOT NULL` | 外键关联 `missions.id` |
| `sort_order` | `INTEGER NOT NULL` | 展示顺序 |
| `title` | `TEXT NOT NULL` | 验收条目描述（如“核对身份系统中的登录与 MFA 记录”） |
| `status` | `TEXT NOT NULL` | `pending` \| `satisfied` \| `unsatisfied` \| `insufficient_evidence` |
| `evidence_refs_json` | `TEXT` | 支撑该条目的原始证据链接/工具输出 ID/知识库 URI |
| `gap_note` | `TEXT` | 未满足或证据不足时明确说明缺少哪一段数据 |
| `verified_by` | `TEXT` | 给出判定结论的 Profile 或人工操作者 |
| `updated_at` | `TEXT NOT NULL` | 更新时间 |

#### 3) `mission_timeline`（人工补充线索、变更审计与控制记录）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT PK` | 记录 ID |
| `mission_id` | `TEXT NOT NULL` | 外键 |
| `entry_type` | `TEXT NOT NULL` | `clue_supplement`（补充信息）\| `scope_revision`（暂停后改范围/验收项）\| `status_transition` \| `blackboard_note` \| `human_review` |
| `author_type` | `TEXT NOT NULL` | `user` \| `agent` \| `system` |
| `author_id` | `TEXT NOT NULL` | `user_id` 或 `profile_name` |
| `target_task_id` | `TEXT` | 指向特定 Swarm 子卡片（可空） |
| `content_md` | `TEXT NOT NULL` | 内容正文 |
| `metadata_json` | `TEXT` | 变更前后 diff 或关联附件 |
| `created_at` | `TEXT NOT NULL` | 时间戳 |

#### 4) `mission_events`（WS 实时补帧事件流）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `mission_id` | `TEXT NOT NULL` | 任务 ID |
| `seq` | `INTEGER NOT NULL` | 按 `mission_id` 严格单调递增序号（复合主键 `(mission_id, seq)`） |
| `node_id` | `TEXT` | 单 Agent 为 `main`，多 Agent 为 Kanban `task_id` |
| `profile` | `TEXT` | 产出该事件的 Profile |
| `event_type` | `TEXT NOT NULL` | `mission_status` \| `node_status` \| `text_delta` \| `tool_call_start` \| `tool_call_end` \| `criteria_updated` \| `blackboard_comment` \| `timeline_entry` \| `error` |
| `payload_json` | `TEXT NOT NULL` | 事件负载 |
| `created_at` | `TEXT NOT NULL` | 时间戳 |

### 3.2 与 OpenViking 长期记忆的分工

- **执行过程中**：Swarm 跨智能体共享事实走 Kanban `root` 黑板评论 + `mission_timeline`，**不自动写入 OpenViking**，防止中间假设或错误推演污染长期记忆。
- **任务完成后**：仅提供显式动作（或管理员在结果页勾选）「沉淀结论至知识库/记忆」，将经核验的最终报告与证据摘要调用既有 `openviking_client.commit_memory` 写入。

---

## 4. 状态机、操作约束与权限边界

### 4.1 明确区分「给 Agent 的要求」与「工具侧实际权限」

借鉴 ARTEX 调研中指出的高发误区，数据模型与前端界面**强制分离两套概念**：

| 维度 | 来源与存储位置 | 生效方式 | 界面呈现 |
| :--- | :--- | :--- | :--- |
| **给 Agent 的要求**（任务目标、验收标准、操作约束说明、取证时间窗与对象范围） | `missions.current_goal` / `scope_json` / `mission_criteria` | 作为系统提示与任务上下文注入单 Agent / Swarm 规划与执行阶段 | 可在新建抽屉编辑；运行中需**先暂停**再调整并显式继续 |
| **工具侧实际权限**（实际可用的 Toolsets、绑定知识库、外部只读 MCP） | Profile 的 `platform_toolsets.acp` 与 `agent.disabled_toolsets`（硬边界） | 由 Hermes ACP 与 `kanban_mcp.py` 强制执行，**不受 Prompt 文本覆写** | 在抽屉与概览页以只读能力清单展示（如“只读查询 SIEM、EDR、身份日志；禁止终端/文件写入/代码执行”） |

### 4.2 任务状态机与允许操作矩阵

```text
         ┌─────────────────────────┐
         ▼                         │ (重试，保留历史 runs)
[queued] ──► [running] ──► [failed / timeout]
   │           │  ▲                │
   │           ▼  │ (继续)         │
   │        [paused]               │
   │           │                   ▼
   ├───────────┴──► [cancelled] ──► [archived] ──► (永久删除，仅在归档区)
   │                                    ▲  │
   └───────────► [completed] ───────────┘  └──► (还原至 previous_status)
```

| 当前状态 | 允许操作 | 关键业务规则 |
| :--- | :--- | :--- |
| **`queued`（排队中）** | 查看排队原因、取消 | 显示排队原因（ACP 池配额满 / Profile 繁忙）与队位；取消直接进入 `cancelled`。 |
| **`running`（运行中）** | 查看进度、补充信息、暂停、取消 | **补充信息**立即写入 `mission_timeline`（多 Agent 同时写入 Root 黑板）并在下一轮/当前节点可见；**禁止直接改目标/范围/验收项**，界面引导先点击「暂停」。 |
| **`paused`（已暂停）** | 补齐资料、调整范围或验收项、继续、取消、归档 | 暂停会中止正在运行的 ACP turn（保留已有产出与已完成的 Swarm 卡片）；修改范围/验收项记录一条 `scope_revision` 审计；点击「继续」后以新上下文恢复未完成节点。 |
| **`failed` / `timeout`** | 查看原因与部分结果、重试、发起关联任务、归档 | 重试**保留此前所有执行尝试（runs）与部分产出**；多 Agent 仅重跑失败/未完成节点，不重复跑已 `done` 的 Worker。 |
| **`completed` / `cancelled`** | 查看结果、跳回来源事件、导出报告、基于此任务继续调查、归档 | 原始目标、结论与验收结果只读锁定；有新调查方向时通过「基于此任务继续调查」创建新任务并自动将本任务写入 `parent_mission_ids`（最多 8 个）。 |
| **`archived`（已归档）** | 还原、永久删除 | **归档前置检查**：若存在未归档的直接子任务（其他未归档任务的 `parent_mission_ids` 引用了本任务），弹窗提示具体依赖任务名称与 ID，阻止误归档或要求确认。<br>**永久删除**：仅在「已归档」列表可用；弹窗明示影响范围（永久删除执行记录、Swarm Board 与事件流，**不删除**平台关联事件/原始外部证据）；返回逐项清理回执（`mission_deleted`、`kanban_board_cleaned`、`warnings[]`）。 |

---

## 5. 调度执行引擎与 Scoped Kanban MCP 设计

### 5.1 进程池并发配额与防饿死机制

现有 `bridge/config.py` 中 `MAX_ACP_PROCESSES` 默认为 `6`，同时服务交互对话与任务中心。新增环境变量（同步写入 `.env.example` / `.env.docker.example`）：

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `MISSION_MAX_CONCURRENT_RUNNERS` | `3` | 任务中心同时执行的 ACP 节点总数上限（至少为交互对话保留 `MAX_ACP_PROCESSES - 3` 个槽位） |
| `MISSION_MAX_PER_PROFILE` | `1` | 单 Profile 同时执行的任务节点上限（防止同一只读 Profile 过载） |
| `MISSION_DEFAULT_TIMEOUT_SEC` | `900` | 任务默认总超时（秒） |
| `SWARM_MAX_REVIEW_ROUNDS` | `2` | Verifier 打回 Worker 的最大轮次，超限自动转 `paused`（原因：`复核轮次达上限，需人工裁决`） |

**防误熔断规则**：当 `process_pool.ensure_started(profile)` 抛出 `503 POOL_EXHAUSTED` 时，调度器**不消耗卡片失败重试计数**，不将任务置为 `failed`，而是释放 `claim` 回到 `queued` / `ready` 并更新 `queue_reason`，等待槽位释放后自动拉起。

### 5.2 单 Agent 与多 Agent（Kanban Swarm）执行路径

#### 路径 A：单 Agent 执行（`execution_mode = single_agent`）
1. `MissionDispatcher` 获取槽位后调用 `process_pool.ensure_started(profile)` + `acquire_activity(profile, "task")`。
2. 装配结构化系统上下文：原始/当前目标 + 背景资料 + 来源关联任务只读摘要 + 范围与约束 + 逐条验收标准清单 + 输出协议（要求结束时给出 JSON 结论块与逐条验收状态/证据引用/缺口）。
3. 通过现有 ACP Session 流式执行，事件实时写入 `mission_events`（`node_id = "main"`）并推给 WS。
4. 若期间用户点击「补充信息」，立即追加一条新消息到当前任务会话（若 turn 进行中则排队至本 turn 完成后续发，并实时在时间线标记已送达）。
5. 完成后解析结构化结论与逐条验收结果更新 `mission_criteria` 与 `missions.final_summary_json`；若未严格产出结构化验收块，则保留全文结论并将未确认条目显式标为 `insufficient_evidence`（绝不伪造“全部满足”）。

#### 路径 B：多 Agent 协作（`execution_mode = multi_agent_swarm`）
1. **原子建图**：任务启动时，`bridge/kanban_adapter.py` 通过剥离 `PYTHONPATH` 的子进程调用：
   ```bash
   HERMES_KANBAN_HOME=<BRIDGE_DATA_DIR>/kanban \
   /opt/hermes-venv/bin/hermes kanban --board msn-<short_id> init
   HERMES_KANBAN_HOME=<BRIDGE_DATA_DIR>/kanban \
   /opt/hermes-venv/bin/hermes kanban --board msn-<short_id> swarm "<goal>" \
     --worker <profile>:<title>[:<skills>] ... \
     --verifier <verifier_profile> \
     --synthesizer <synthesizer_profile> \
     --idempotency-key <mission_id> --json
   ```
   返回 `root_id`、`worker_ids[]`、`verifier_id`、`synthesizer_id`，写入 `missions.kanban_root_task_id` 与 `agent_plan_json`。
2. **异步调度循环（每 2s Tick + 事件唤醒）**：
   - 查询当前运行中多 Agent 任务的 `kanban.db`（只读）找出所有 `status = 'ready'` 卡片；
   - 按 `MISSION_MAX_CONCURRENT_RUNNERS` 与 `MISSION_MAX_PER_PROFILE` 选取可派发卡片；
   - 调用 `hermes kanban --board <slug> claim <task_id>` 原子抢占，获取 `claim_lock` 与 `run_id`；
   - 调用 `process_pool.ensure_started(card.assignee)` + `acquire_activity(card.assignee, "task")`；
   - 通过 `hermes kanban --board <slug> context <task_id>` 读取卡片输入、父依赖产出与 Root 黑板评论，叠加上层 `missions` 的最新 `mission_criteria` 与 `clue_supplement` 线索，创建独立 ACP Session 发起 turn。
3. **节点角色职责**：
   - **Workers（并行）**：各自使用本 Profile 的只读知识库与工具核查负责维度，发现关键线索通过 `kanban-mcp` 发至 Root 黑板，完成时调用 `swarm_complete_task` 提交结构化证据与关联验收项初步核查结果。
   - **Verifier（验收官）**：所有 Workers 完成后自动就绪，对照 `mission_criteria` 逐条交叉核验：
     - 若发现关键证据遗漏且可补充，调用 `swarm_request_changes(target_worker_task_id, feedback)` 将对应 Worker 打回重查（受 `SWARM_MAX_REVIEW_ROUNDS=2` 上限约束）；
     - 若验证通过或确认外部数据确实缺失，调用 `swarm_complete_task` 给出逐条 `satisfied / unsatisfied / insufficient_evidence` 判定与缺口说明。
   - **Synthesizer（综合汇报）**：Verifier 完成后自动就绪，整合全部证据与逐条验收结果生成最终运维处置报告，写回 `missions.final_summary_json` 并驱动任务进入 `completed`。
4. **兜底收口与重启恢复**：
   - 若某节点 ACP turn 正常结束但模型未显式调用 `swarm_complete_task` / `swarm_block_task`，调度器根据末轮输出自动代调 `complete`（标记 `auto_completed=true`）或 `block`，杜绝节点永久卡在 `in_progress`。
   - Bridge 进程重启时执行一次 `reconcile_interrupted_missions()`：将无活跃执行句柄的 `running` 任务及其孤儿 `in_progress` 卡片统一恢复为 `paused`（并注明 `服务重启中断，可点击继续恢复`），避免无人值守自动重跑或永久僵尸状态。

### 5.3 Scoped Kanban MCP（`bridge/kanban_mcp.py`）设计

参照现有 `bridge/openviking_mcp.py` 自动注入到启用协作的 Profile `config.yaml`（`mcp_servers.kanban`），暴露 5 个受控工具：

| 工具名 | 参数 | 服务端强制校验 |
| :--- | :--- | :--- |
| `swarm_read_context` | `board_slug, task_id` | 校验 `task_id` 属于当前 Profile 可见任务；仅返回本卡、父卡与 Root 黑板 |
| `swarm_post_blackboard` | `board_slug, task_id, summary, findings_json` | 校验 `task_id` 状态为 `in_progress` 且 `assignee == current_profile`；自动附加 `[swarm:blackboard]` 与署名 |
| `swarm_complete_task` | `board_slug, task_id, summary, artifacts_json, criteria_updates` | 校验归属与 `claim_lock`；原子写 `kanban.db` 并同步更新 `mission_criteria` |
| `swarm_block_task` | `board_slug, task_id, reason` | 校验归属；将卡片置 `blocked` 并触发任务阻塞提醒 |
| `swarm_request_changes` | `board_slug, task_id, target_worker_task_id, feedback` | **仅允许当前卡为 Verifier 角色**且当前轮次 `< SWARM_MAX_REVIEW_ROUNDS` |

> 所有工具调用统一经 `storage.record_permission_log()` 写入 `permission_logs`，前端「模型运维 → 审计日志」可见完整调用链路。

---

## 6. 任务类型预设模板（首批 3 类）

在 `bridge/mission_templates.py` 内置首批 3 类安全运营模板，前端新建抽屉切换类型时自动预填，并允许用户按需编辑：

| 任务类型 | 默认单 Agent | 多 Agent 协作默认编排 | 默认预填验收标准清单 |
| :--- | :--- | :--- | :--- |
| **事件研判 (`incident_triage`)** | `incident-triage` | Workers: `incident-triage`（身份与告警时间线） + `sec-product-ops`（终端/VPN/安全策略核查）<br>Verifier: `biz-consult`（影响面与合规复核）<br>Synthesizer: `incident-triage` | 1. 核对身份系统中的登录与 MFA 记录<br>2. 对照终端或 VPN 记录确认涉及的设备与账号<br>3. 给出研判结论、原始证据引用与未确认事项 |
| **产品故障诊断 (`product_fault`)** | `sec-product-ops` | Workers: `sec-product-ops`（配置变更与组件日志排查） + `incident-triage`（排查是否由安全攻击或阻断策略触发）<br>Verifier: `biz-consult`（业务影响范围与 SLA 核验）<br>Synthesizer: `sec-product-ops` | 1. 定位故障起始时间点与最近变更记录<br>2. 确认受影响业务/模块范围与错误特征证据<br>3. 给出根因判断、止损建议与待验证缺口 |
| **漏洞影响分析 (`vuln_impact`)** | `sec-product-ops` | Workers: `sec-product-ops`（受影响资产、版本与防护规则核查） + `biz-consult`（合规暴露面与修复优先级评估）<br>Verifier: `incident-triage`（验证是否存在在野利用或异常告警）<br>Synthesizer: `biz-consult` | 1. 核对受影响资产清单及组件版本范围<br>2. 核查现有 WAF/IPS/EDR 是否具备有效缓解措施及利用迹象<br>3. 输出暴露面结论、分级处置建议与未覆盖资产说明 |

---

## 7. 后端与桥接层 API / WS 契约

所有接口遵循现有 `/api/v1/*` 风格与 `backend.errors.ErrorCode` 错误码体系（新增 `MISSION_CONFLICT` 表示状态不允许该操作，其余复用 `BAD_REQUEST` / `FORBIDDEN` / `NOT_FOUND` / `POOL_EXHAUSTED`）。

### 7.1 REST 接口清单

| 路径 | 方法 | 角色权限 | 功能与关键校验 |
| :--- | :--- | :--- | :--- |
| `/api/v1/missions/templates` | `GET` | `readonly+` | 返回 3 类任务预设模板（含默认验收项与推荐编排） |
| `/api/v1/missions/prefill` | `GET` | `agent_admin+` | 接收 `?source_type=alert&source_id=xxx` 或 `?parent_mission_id=xxx`，调用既有 `ALERT_API_URL` / 来源任务返回预填字段 |
| `/api/v1/missions` | `GET` | `readonly+` | 分页查询列表；参数：`view=active\|archived`、`q`（任务名/来源编号/对象/CVE）、`status`、`mission_type`、`page`、`page_size`；`readonly` 仅可见授权 Profile 关联任务 |
| `/api/v1/missions` | `POST` | `agent_admin+` | 创建并自动启动任务；校验所有参与 Profile 存在、启用且在 `allowed_profiles` 内；校验 `parent_mission_ids <= 8`；支持 `idempotency_key` 去重 |
| `/api/v1/missions/{id}` | `GET` | `readonly+` | 返回任务全量详情：元数据、原始/当前目标、范围、工具实际权限快照、验收清单、Swarm DAG 节点与边、时间线、最终结果、依赖任务列表 |
| `/api/v1/missions/{id}` | `PATCH` | `agent_admin+` | 重命名任务；或在 `paused` 状态下修改 `current_goal`、`scope`、`background_md`、`criteria`（**若任务处于 `running` 返回 `409 MISSION_CONFLICT`，提示先暂停**） |
| `/api/v1/missions/{id}/clues` | `POST` | `agent_admin+` | 运行中/暂停中**补充信息**（文字线索或关联证据引用），写入 `mission_timeline` 并下发给执行中的 Agent / Swarm 黑板 |
| `/api/v1/missions/{id}/pause` | `POST` | `agent_admin+` | 暂停运行中的任务并中止当前 ACP turn |
| `/api/v1/missions/{id}/resume` | `POST` | `agent_admin+` | 恢复 `paused` 任务，将修改后的范围/验收标准注入后续执行 |
| `/api/v1/missions/{id}/retry` | `POST` | `agent_admin+` | 重试 `failed` / `timeout` 任务，保留历史 runs，仅重跑未完成节点 |
| `/api/v1/missions/{id}/cancel` | `POST` | `agent_admin+` | 取消 `queued` / `running` / `paused` 任务 |
| `/api/v1/missions/{id}/archive` | `POST` | `agent_admin+` | 归档 `paused` / `completed` / `failed` / `timeout` / `cancelled` 任务；若存在未归档直接派生子任务，默认返回 `409` 并附带 `blocking_children[]` 列表（确认后可传 `force=true`） |
| `/api/v1/missions/{id}/restore` | `POST` | `agent_admin+` | 从 `archived` 还原至 `previous_status` |
| `/api/v1/missions/{id}` | `DELETE` | `agent_admin+` | **仅允许删除 `archived` 状态任务**；永久移除执行记录、事件流与对应 Kanban Board 目录，返回逐项清理结果明细 |
| `/api/v1/missions/{id}/nodes/{node_id}` | `GET` | `readonly+` | 查看指定节点（单 Agent `main` 或 Swarm 子卡片）的上下文、历史尝试 `runs[]` 与消息/工具记录 |
| `/api/v1/missions/{id}/nodes/{node_id}/action` | `POST` | `agent_admin+` | 多 Agent 节点级干预：`unblock` / `retry_node` / `reassign_profile` |
| `/api/v1/missions/{id}/criteria/{criterion_id}` | `PATCH` | `agent_admin+` | 人工复核/修正单条验收标准状态与缺口备注（写入审计时间线） |
| `/api/v1/missions/{id}/commit-memory` | `POST` | `agent_admin+` | 将已完成任务的最终结论与证据摘要显式沉淀到 OpenViking |

### 7.2 WebSocket 契约（`/ws/v1/missions/{mission_id}?after_seq=N`）

- **建连/重连同步**：
  - 客户端携带已知最大 `after_seq` 建连；
  - 服务端先补发 `mission_events` 中 `seq > after_seq` 的全部事件，随后切换实时推送；
  - 前端在历史补帧未完成前暂停「补充信息」提交，按 `seq` 幂等合并且严格校验 `mission_id` 归属（沿用 `ChatWorkspace.vue` 已验证的抗重连竞态模式）。
- **心跳**：复用现有 `ping/pong`（每 25s）。

---

## 8. 前端页面与组件设计（Vue 3 + TypeScript + TinyRobot + Tailwind CSS）

### 8.1 导航与入口设计

1. **`src/types.ts`**：`ViewId` 新增 `'missions'`，补充 `MissionItem`、`MissionDetail`、`MissionCriterion`、`SwarmNodeItem`、`MissionTimelineEntry`、`MissionWsEvent` 类型定义。
2. **`src/App.vue`**：
   - 一级导航在「对话」之后新增 **「任务中心」**（`id: 'missions'`，图标 `ClipboardCheck` 或 `Workflow`），`readonly` 角色可见（只读模式，隐藏新建/控制按钮）。
   - URL 深链支持：`?view=missions&action=create&source_type=alert&source_id=ALT-xxx` 自动切到任务中心并打开预填好的新建任务抽屉；`?view=missions&mission_id=msn-xxx` 直接打开详情。
3. **`src/components/ChatWorkspace.vue`**：
   - 在告警会话或复杂会话顶部增加「转任务中心调查」按钮，携带当前会话 `source_id` 与近轮摘要打开新建任务抽屉。

### 8.2 组件拆分（保持高内聚、零冗余 CSS）

在 `src/components/missions/` 下按职责拆分为 6 个模块组件：

| 组件文件 | 核心职责 |
| :--- | :--- |
| `MissionCenterView.vue` | 任务中心容器：管理列表/详情切换、保留列表筛选状态（状态、类型、搜索词、分页、当前/已归档 Tab）、全局新建抽屉触发与 Toast 通知 |
| `MissionListTable.vue` | 列表视图：严格 6 列（**任务名称、关联对象、类型、状态、验收进度如 `2/3 满足 · 1 缺口`、最近活动**）；支持快速重命名、暂停/继续、归档/还原、已归档区永久删除确认弹窗（展示清理明细与依赖提示） |
| `MissionCreateDrawer.vue` | **右侧新建任务抽屉**（单表单双入口）：<br>1. 任务名称 + 类型选择（3 类模板自动预填）<br>2. 背景和资料卡片（展示自动带入的事件/告警/关联任务，支持补充背景、移除误带入项、关联最多 8 个已有任务只读引用）<br>3. 一句话任务目标<br>4. **可编辑验收标准清单**（增/删/改条目）<br>5. **范围与权限区**：上半区可编辑租户/对象/取证时间窗与操作约束提示；下半区只读展示所选 Profile 实际可用工具与只读边界<br>6. 执行方式切换（默认单 Agent / 切换多 Agent 协作展开 Workers + Verifier + Synthesizer 角色选择，高级设置放任务超时）<br>7. 主按钮明确为 **「创建并运行」** |
| `MissionDetailView.vue` | 任务详情顶栏（名称、状态徽章、排队原因、暂停/继续/重试/取消/归档/基于此任务继续调查按钮） + **严格三页签容器**（`overview` / `execution` / `result`） + 实时 WS 订阅管理 |
| `MissionExecutionTab.vue` | **「执行」页签**：<br>- 单 Agent 模式：复用 TinyRobot 气泡/工具调用折叠面板展示实时会话流；<br>- 多 Agent 模式：渲染四阶段协作画布（`Root 黑板 → 并行 Workers → Verifier → Synthesizer`），节点卡片显示 Profile、状态、耗时、重试轮次，点击节点在右侧/下方展开该节点的子任务上下文、历史 runs 与实时输出；<br>- 底部固定「补充信息」输入框（写时间线/黑板）与独立「暂停以修改范围/验收项」入口，视觉清晰分离 |
| `MissionResultTab.vue` | **「结果」页签**：最终结论摘要卡片 + **逐项验收核对表**（明确标出 `满足 / 未满足 / 证据不足`、可点击证据引用、数据缺口高亮说明） + 未解决项清单 + 「跳回关联事件/工单」按钮 + 「基于此任务继续调查」按钮 + 导出报告（复用 `PlanExportModal.vue`） |

---

## 9. 代码改动清单与实施阶段

### 9.1 新增与修改文件清单

| 层级 | 新增文件 | 修改文件 |
| :--- | :--- | :--- |
| **Bridge 层** | `bridge/mission_templates.py`<br>`bridge/kanban_adapter.py`<br>`bridge/kanban_mcp.py`<br>`bridge/mission_dispatcher.py` | `bridge/config.py`（新增并发配额与超时配置）<br>`bridge/storage.py`（新增 4 张表与 CRUD + Profile `config.yaml` 注入 `kanban-mcp`）<br>`bridge/main.py`（挂载 `/api/v1/missions/*`、`/ws/v1/missions/{id}` 与 dispatcher 生命周期） |
| **Backend 平台层** | — | `backend/errors.py`（新增 `MISSION_CONFLICT`）<br>`backend/remote_bridge.py` / `backend/mock_bridge.py`（代理方法）<br>`backend/main.py`（RBAC/跨 Profile 鉴权、`/api/v1/missions/*` 路由与 prefill 告警联动） |
| **前端层** | `src/components/missions/MissionCenterView.vue`<br>`src/components/missions/MissionListTable.vue`<br>`src/components/missions/MissionCreateDrawer.vue`<br>`src/components/missions/MissionDetailView.vue`<br>`src/components/missions/MissionExecutionTab.vue`<br>`src/components/missions/MissionResultTab.vue` | `src/types.ts`<br>`src/api/endpoints.ts`<br>`src/api/wsClient.ts`（支持 `mission` WS 通道与 `after_seq`）<br>`src/App.vue`（新增一级导航与 URL 深链解析）<br>`src/components/ChatWorkspace.vue`（新增「转任务中心调查」入口） |
| **配置与验证** | — | `.env.example` / `.env.docker.example`<br>`docker-compose.arm64.yml` / `docker-compose.amd64.yml`（同步透传新环境变量，保持 0 额外漂移）<br>`.verification/features.md`、`scripts/verify.py`、`tests/test_high_risk_boundaries.py`、`tests/e2e_verify.py` |

### 9.2 分步实施节奏（推荐 3 个迭代）

- **迭代 1（P0 后端与引擎闭环，先可测）**：
  1. `bridge/storage.py` 建表 + `bridge/mission_templates.py` 3 类模板。
  2. `bridge/kanban_adapter.py` + `bridge/kanban_mcp.py` + `bridge/mission_dispatcher.py`（同时跑通单 Agent 与多 Agent Swarm 两种执行模式，支持排队、暂停、继续、重试、取消、归档、依赖校验、还原、永久删除、WS `after_seq` 补帧）。
  3. `backend/main.py` 完成 RBAC、跨 Profile 校验及告警 prefill 透传。
  4. 补充 L4 边界单测与 L1 API 冒烟用例，确认 Fake LLM + 真实 Hermes ACP 均可通过。
- **迭代 2（P0 前端工作台主链路）**：
  1. 落地 `MissionCenterView`、`MissionListTable`、`MissionCreateDrawer`、`MissionDetailView`、`MissionExecutionTab`、`MissionResultTab`。
  2. 打通「告警深链 → 新建抽屉预填 → 创建并运行 → 执行页签看单 Agent/多 Agent 进度与补充信息 → 结果页签核对逐条验收标准与缺口 → 跳回来源事件 / 派生后续任务」。
  3. 对接 `ChatWorkspace` 一键升级入口与 `PlanExportModal` 报告导出。
- **迭代 3（P1 真实联调与加固）**：
  1. 在真实 OpenViking 容器 + 真实上游 LLM 环境中验收完整 3-Profile Swarm 研判流程（验证只读工具白名单生效、知识库检索证据引用准确、缺失数据时显式标为 `insufficient_evidence`）。
  2. 补充 `ModelsConfig.vue` 运行时面板展示「交互槽位 vs 任务中心槽位」占用统计，以及 `commit-memory` 一键沉淀体验。

---

## 10. 风险控制与验证门禁（对齐 `.verification/`）

### 10.1 关键风险与对策

| 风险 | 对策 |
| :--- | :--- |
| 多 Agent Swarm 并发打满 `MAX_ACP_PROCESSES` 导致人工对话报 `503` | `MISSION_MAX_CONCURRENT_RUNNERS` 硬限制在 `MAX_ACP_PROCESSES` 以下，遇 `POOL_EXHAUSTED` 退回 `queued` 不触发失败熔断 |
| 常驻 ACP 进程复用引发跨卡片越权读写 | 禁用无边界原生 `kanban` 工具，统一经 `kanban_mcp.py` 强校验 `board_slug` + `task_id` + `assignee == current_profile` + `claim_lock` |
| Verifier 与 Worker 互相打回死循环烧 Token | 强制 `SWARM_MAX_REVIEW_ROUNDS=2`，超限自动转 `paused` 交由分析师裁决 |
| 模型结案漏填结构化验收项导致假阳性“研判完成” | 强校验每条 `mission_criteria` 必须有状态与证据引用；未覆盖条目默认标为 `insufficient_evidence` 并高亮缺失数据说明 |
| 归档/删除误伤关联任务或外部事件 | 归档前校验直接子任务依赖并弹窗明示；删除限定在已归档区且明确不删除外部事件/原始证据，返回逐项清理结果 |

### 10.2 验证工程同步扩展计划

在 `scripts/verify.py` 的 `DOMAIN_RULES` 新增 `missions` 域，并新增以下必跑用例（所有临时数据强制使用 `vrf-` 前缀并由 `verify.py cleanup` 完整回收）：

1. **L4 边界测试（新增 `L4-B15` ~ `L4-B19`）**：
   - `L4-B15`：并发槽位防饿死——Swarm 达并发上限后后续任务进入 `queued` 并给出原因，同时 `resident` 交互对话仍正常响应。
   - `L4-B16`：`kanban_mcp` 越权隔离——非归属 Profile/非 Verifier 调用 `swarm_complete_task` / `swarm_request_changes` 被拒并落审计表。
   - `L4-B17`：状态机约束——`running` 态调用 `PATCH` 改范围/验收项返回 `409`；`paused` 态修改后可正常 `resume`；Verifier 打回达上限自动转 `paused`。
   - `L4-B18`：归档依赖与删除边界——存在未归档子任务时归档返回 `409` 及阻塞清单；非 `archived` 状态禁止 `DELETE`；归档删除后清理对应 Kanban Board 目录且不影响 Seed 数据。
   - `L4-B19`：重启恢复与 WS `after_seq` 补帧——模拟 Bridge 重启后孤儿运行任务转 `paused`；WS 重连携带 `after_seq` 无漏无重补帧。
2. **L1 E2E 端到端测试（新增 `--group missions`）**：
   - 告警 prefill → 新建单 Agent 任务 → 补充信息 → 核对验收清单 → 派生关联任务；
   - 新建多 Agent Swarm（3 个默认 Seed Profile）→ 验证 `Workers → Verifier → Synthesizer` 全链路流转、黑板评论与最终报告产出 → 归档 → 还原 → 归档 → 永久删除与清理回执验证；
   - `readonly` 角色越权创建/暂停/删除任务均返回 `403`。
