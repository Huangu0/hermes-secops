# Hermes SecOps Studio — 多智能体协作任务中心（Hermes Kanban Swarm）实施文档 v2.0

> **文档状态**：精简定稿（仅实施规划，尚未编码）  
> **适用基线**：Hermes SecOps Studio v1.2（Node.js `24.*` / Python `3.14` / `hermes-agent 0.23.1` / `openviking 0.5.6.2`）  
> **核心原则**：**最大化复用 `hermes-agent 0.23.1` 原生 `kanban swarm` 能力，不重复造轮子**；新增独立一级页面「任务中心」**仅管理多 Agent Kanban Swarm 协作任务**（单 Agent 场景继续使用现有「对话」与「任务调试」）。

---

## 1. 设计目标与瘦身边界

### 1.1 明确职责分工（零重复建设）
- **对话（`ChatWorkspace.vue`）**：面向单 Agent 即时交互问答与自由探索（保留现状）。
- **任务调试（`TaskDebugView.vue`，`/api/v1/tasks`）**：面向 SOAR / 外部系统调用的单次结构化 API 任务（保留现状，不破坏既有契约与 40 项 E2E 测试）。
- **任务中心（新增独立一级页面 `SwarmCenterView.vue`）**：**专注多智能体协作（Hermes Kanban Swarm）的安全运营执行工作台**，完整覆盖「建图明确目标与验收清单 → 运行中看分工/补线索 → 结案逐项核对证据与缺口 → 结论回链事件 / 基于原结果继续调查」。

### 1.2 v2.0 相对 v1.0 的核心精简点
1. **去掉单 Agent 双轨**：任务中心只做多 Agent Swarm，砍掉整条单 Agent 调度与分支 UI。
2. **原生 `kanban.db` 即单一事实源**：砍掉自定义 `missions` / `mission_criteria` / `mission_timeline` / `mission_events` 四张大表，**仅在 `bridge.db` 新增 1 张极薄索引表 `swarm_index`** 存平台外链与权限归属；任务图、依赖边、评论、附件、运行记录、事件流全部直用原生 `kanban.db`。
3. **直接启用 Hermes 原生 `kanban` 工具集**：砍掉自研 `kanban_mcp.py`，在 Profile 的 `platform_toolsets.acp` 中启用原生 `kanban`（仍保持 `terminal`/`file`/`code_execution` 禁用）。
4. **状态机零双写**：前端任务状态直接从原生 `kanban.db` 卡片状态派生，不再维护第二套状态机。
5. **接口与组件减半**：REST 压缩至 **8 个薄代理接口** + **1 条 WS**，前端收敛为 **3 个核心组件**。

### 1.3 首版必做与后置项
- **首版必做**：告警/事件深链或手动打开同一张新建抽屉 → 发起 Swarm → 列表 6 列与当前/已归档筛选 → 详情三页签（概览 / 执行 / 结果）→ 补充信息 vs 暂停改范围分离 → 逐条验收核对与缺口展示 → 回链事件与派生后续 Swarm → 归档依赖检查与已归档区永久删除。
- **后置项**：分类拖拽、模型链编辑、冷归档打包、全量探索图谱、`hermes kanban decompose` 自动拆图、跨任务批量改分类。

---

## 2. 总体架构（方案 C 精简版）

严格遵守 `AGENTS.md` 红线：**不启动 `hermes gateway` 守护进程**，不新增容器或端口；所有 Swarm 节点统一复用现有 `bridge/process_pool.py` 的单轨 `hermes --yolo acp` 进程池。

```text
Vue 3「任务中心」(SwarmCenterView / SwarmCreateDrawer / SwarmDetailView)
   │  8 个 REST 接口 (/api/v1/swarms/*) + 1 条 WS (/ws/v1/swarms/{id}?after_seq=<task_events.id>)
   ▼
Express (3000) ──► FastAPI 平台后端 (18080)
   │                • RBAC 校验（readonly / agent_admin / platform_admin）
   │                • 跨 Profile 授权与启用态校验
   │                • 告警预填解析（复用既有 ALERT_API_URL）
   │  X-Bridge-Token
   ▼
Agent-Bridge (19000) —— 仅新增 2 个轻量模块
   ├── bridge/kanban_bridge.py
   │     • 写入：剥离 PYTHONPATH 调用 `<hermes-venv>/bin/hermes kanban --board <slug> ... --json`
   │     • 读取：只读直查 `${BRIDGE_DATA_DIR}/kanban/boards/<slug>/kanban.db`
   │     • 索引：`bridge.db` 中 1 张 `swarm_index` 表（平台来源、外链、创建人、父子关联）
   └── bridge/swarm_dispatcher.py
         • 后台协程（2s Tick + 事件唤醒）：扫描 `ready` 卡片 → `hermes kanban claim`
         • 驱动现有 `AcpProcessPool` 跑 turn（并发配额防饿死 + 超时/兜底收口 + 打回轮次保护）
   ▼
现有 AcpProcessPool (hermes --yolo acp, MAX_ACP_PROCESSES=6)
   • 环境变量注入 `HERMES_KANBAN_HOME=${BRIDGE_DATA_DIR}/kanban`
   • `platform_toolsets.acp` 显式包含原生 `kanban` + 既有 `openviking` MCP
   • `agent.disabled_toolsets` 保持只读安全红线不变（禁 terminal/file/code_execution）
```

> **关于原生 `kanban` 工具集的隔离说明**：经核实 `hermes-agent 0.23.1`（`tools/kanban_tools.py`），在未设置进程级 `HERMES_KANBAN_TASK` 时，原生 `kanban_*` 工具支持显式传入 `board` 与 `task_id` 参数；由于每个 Swarm 独占一个 Board（`msn-<short_id>`）且现有 `AcpSubprocessClient._on_permission_audit` 会自动记录每次工具调用至 `permission_logs`，首版直接复用原生 `kanban` 工具集收益最高，无需自建 MCP 代理层。

---

## 3. 数据存储与原生能力映射

### 3.1 目录与双库分工

- **原生 Kanban 目录**：`${BRIDGE_DATA_DIR}/kanban/boards/<board_slug>/kanban.db`（WAL 模式，每条 Swarm 独立一个 Board，例如 `msn-9f3a1c`，测试使用 `vrf-msn-xxx`）。
- **`bridge.db` 唯一新增表：`swarm_index`（10 列）**

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT PK` | Swarm ID，同时作为 `board_slug`（`msn-<short_id>`） |
| `root_task_id` | `TEXT NOT NULL` | `hermes kanban swarm --json` 返回的 Root 黑板卡片 ID |
| `mission_type` | `TEXT NOT NULL` | `incident_triage` \| `product_fault` \| `vuln_impact` |
| `source_type` | `TEXT` | `manual` \| `alert` \| `incident` \| `vuln` \| `fault` \| `conversation` |
| `source_id` | `TEXT` | 来源编号（如告警 ID、CVE 编号、工单号） |
| `source_url` | `TEXT` | 跳回关联事件/工单的链接 |
| `related_objects_json` | `TEXT` | 关联对象标签（主机、账号、IP、资产、CVE） |
| `parent_swarm_ids_json` | `TEXT` | 「基于此任务继续调查」关联的来源 Swarm ID 列表（上限 8 个，只读引用） |
| `creator_id` | `TEXT NOT NULL` | 创建人 `user_id` |
| `created_at` | `TEXT NOT NULL` | 创建时间 |

### 3.2 运营工作台能力 ↔ Hermes 原生表/命令一一映射

| 工作台需求 | Hermes `0.23.1` 原生落点 | 关键约定 |
| :--- | :--- | :--- |
| **原始目标留档** | Root 卡 `tasks.body` | 创建时写入原始目标、背景、范围与操作约束，**不覆盖原始目标段落** |
| **可编辑验收标准 + 逐项核对** | Root 卡 `body` 内嵌固定 JSON 块 `<!-- criteria_spec -->` + Verifier/Synthesizer 的 `task_runs.metadata` | 每条验收项包含 `{ id, title, status: pending\|satisfied\|unsatisfied\|insufficient_evidence, evidence_refs[], gap_note }`；前端直接解析渲染核对表与列表进度（如 `2/3 满足 · 1 缺口`） |
| **上传资料与证据附件** | 原生 `task_attachments`（`hermes kanban attach` / `attach-rm`） | 挂载到 Root 卡，运行前/暂停时可补充或移除误带入资料 |
| **分工与 DAG 依赖** | 原生 `tasks` + `task_links`（`hermes kanban swarm`） | 自动生成 `Root → 并行 Workers[] → Verifier → Synthesizer` |
| **补充信息（运行中补线索）** | 原生 `task_comments`（`hermes kanban comment <root_id>`） | 写入 Root 黑板时间线，自动成为所有后续/在跑节点可读上下文 |
| **节点尝试历史与日志** | 原生 `task_runs`（`hermes kanban runs`） | 保留每次尝试的 `profile`、`elapsed`、`outcome`、`summary`、`error` |
| **实时事件流与断线补帧** | 原生 `task_events`（`id AUTOINCREMENT`） | 直接以 `task_events.id` 作为 WS `after_seq` 补帧游标；ACP 实时文本 delta 仅做内存广播 |
| **区分「给 Agent 的要求」vs「工具实际权限」** | 前端直接并排展示：上半区读 Root 卡目标/范围/约束，下半区读所选 Profile 既有的 `enabled_toolsets` / `mcp_servers` | 零新增后端字段，清晰呈现只读硬边界 |
| **已结束基于此任务继续调查** | 新建 Swarm 记录 `swarm_index.parent_swarm_ids_json`（≤8），将来源 Synthesizer 结论摘录为只读参考背景写入新 Root 卡 | 保留原 Swarm 记录完全不可篡改 |
| **与 OpenViking 长期记忆分工** | 执行过程只写 Kanban 黑板，不污染 OpenViking；结案后结果页提供显式「沉淀至知识库/记忆」按钮 | 复用既有 `openviking_client.commit_memory` |

---

## 4. 状态派生规则与操作矩阵

不维护额外任务状态字段，Swarm 展示状态由当前 Board 的原生卡片状态实时计算：

| 派生展示状态 | 原生 `kanban.db` 判定条件 | 用户可执行操作 |
| :--- | :--- | :--- |
| **`queued`（排队中）** | 无 `in_progress`/`done` Worker，且调度器因槽位满暂未派发（附内存 `queue_reason`） | 查看排队原因、取消 |
| **`running`（运行中）** | 存在 `ready` / `in_progress` / `review` 卡片且未暂停 | 查看分工进度、**补充信息**（写 comment）、暂停、取消 |
| **`paused`（已暂停）** | 用户触发暂停（活动卡片 `block` 且记录暂停标记）或 Verifier 打回超限自动挂起 | 补齐资料/附件、**调整范围或验收标准**（`kanban edit`）、继续（`kanban unblock`）、取消、归档 |
| **`failed` / `timeout`** | 存在卡片触发 `consecutive_failures` 熔断或超任务总超时 | 查看原因与部分结果、**重试**（仅 `unblock`/重派失败卡，保留历史 `task_runs` 与已完成 Worker）、基于此任务继续调查、归档 |
| **`completed`（已完成）** | Synthesizer 卡片 `status = 'done'` | 查看最终报告与逐项验收表、跳回来源事件、导出报告、**基于此任务继续调查**、归档 |
| **`cancelled`（已取消）** | 用户主动取消（未完成卡置 `blocked` + Root 标记 cancelled） | 查看已有产出、发起关联任务、归档 |
| **`archived`（已归档）** | Root 卡 `status = 'archived'`（调用原生 `hermes kanban archive`） | **还原**到当前列表；**永久删除**（仅在已归档区触发） |

### 关键安全护栏
1. **补充信息 vs 改范围/验收项严格分离**：`running` 状态下调用 `edit_scope` 直接返回 `409 CONFLICT`（提示先暂停）；只有 `paused` 状态允许修改范围、背景或验收清单，修改操作自动追加一条变更审计评论到 Root 卡，随后由用户显式点击「继续」。
2. **归档依赖检查**：归档前检索 `swarm_index.parent_swarm_ids_json`，若存在未归档的直接子 Swarm，返回 `409` 并列出具体依赖任务名与 ID，前端弹窗提示原因（确认后可传 `force=true` 继续）。
3. **永久删除边界**：仅允许删除 `archived` 状态的 Swarm；弹窗明确告知将永久删除执行记录与对应 Kanban Board 目录，**不会删除**平台关联事件或原始外部证据；接口返回清理回执 `{ swarm_index_deleted, kanban_board_removed, warnings[] }`。

---

## 5. 调度执行器设计（`bridge/swarm_dispatcher.py`）

1. **防饿死并发配额**（新增 4 个环境变量，同步写入 `.env.example` / `.env.docker.example`）：
   - `SWARM_MAX_CONCURRENT_RUNNERS=3`（硬限制在 `MAX_ACP_PROCESSES=6` 以下，确保交互对话永不被饿死）
   - `SWARM_MAX_PER_PROFILE=1`（单 Profile 并发上限）
   - `SWARM_DEFAULT_TIMEOUT_SEC=900`（单次 Swarm 默认总超时）
   - `SWARM_MAX_REVIEW_ROUNDS=2`（Verifier 打回最大轮次，超限自动 `block` 转 `paused` 等待人工裁决）
2. **单卡调度流程**：
   - 每 2s Tick（及建图/完成/恢复事件唤醒）只读扫描活跃 Board 中的 `ready` 卡片；
   - 满足配额则通过 `kanban_bridge.claim(board, task_id)` 原子抢占；
   - 调用 `process_pool.ensure_started(assignee)` + `acquire_activity(assignee, "task")`；若遇 `503 POOL_EXHAUSTED`，**释放 claim 回 `ready` 且不计入失败次数**（更新 `queue_reason`），避免误熔断；
   - 通过 `hermes kanban --board <slug> context <task_id>` 拼装本次 Prompt（显式告知 `board`、`task_id`、`root_task_id`、验收标准 JSON 规范与工具收口指令），在对应 Profile 的 ACP 进程内创建独立 Session 执行；
   - 流式 delta 广播给前端 WS；后台定期 `hermes kanban heartbeat`；
   - **兜底收口**：若 ACP turn 正常结束但模型未显式调用 `kanban_complete` / `kanban_block`，调度器自动以末轮产出代调 `complete`（并标记 `auto_completed: true`，未核验的验收条目默认标为 `insufficient_evidence`），防止卡片永久卡死。
3. **Bridge 重启恢复**：启动时扫描所有活跃 Board，清理无存活执行句柄的孤儿 `in_progress` 卡片并将其置为 `paused`（附说明“服务重启中断，可点击继续恢复”）。

---

## 6. 首批 3 类安全运营预设模板

在新建抽屉切换任务类型时，自动预填默认 Swarm 角色编排（基于既有 3 个默认 Seed Profile）与可编辑验收标准清单：

| 任务类型 | 默认 Swarm 编排 | 默认预填验收标准清单 |
| :--- | :--- | :--- |
| **事件研判 (`incident_triage`)** | Workers: `incident-triage`（身份与告警时间线） + `sec-product-ops`（终端/VPN/防护策略）<br>Verifier: `biz-consult`（影响面与合规复核）<br>Synthesizer: `incident-triage` | 1. 核对身份系统中的登录与 MFA 记录<br>2. 对照终端或 VPN 记录确认涉及的设备与账号<br>3. 给出结论、原始证据引用与未确认事项 |
| **产品故障诊断 (`product_fault`)** | Workers: `sec-product-ops`（变更与组件日志） + `incident-triage`（排除攻击/安全策略误杀）<br>Verifier: `biz-consult`（业务影响与 SLA 核验）<br>Synthesizer: `sec-product-ops` | 1. 定位故障起始时间点与最近变更记录<br>2. 确认受影响范围与错误特征证据<br>3. 给出根因判断、止损建议与待验证缺口 |
| **漏洞影响分析 (`vuln_impact`)** | Workers: `sec-product-ops`（受影响资产/版本/缓解规则） + `biz-consult`（合规暴露面与优先级）<br>Verifier: `incident-triage`（核查在野利用与相关告警）<br>Synthesizer: `biz-consult` | 1. 核对受影响资产清单及组件版本范围<br>2. 核查现有防护缓解能力及在野利用迹象<br>3. 输出暴露面结论、分级处置建议与未覆盖说明 |

---

## 7. 极简 API 与 WS 契约（8 REST + 1 WS）

所有接口挂在 `/api/v1/swarms/*`（`backend/main.py` 负责 RBAC、跨 Profile 授权校验与代理转发；复用现有 `ErrorCode`，仅视需要增加 `CONFLICT`）。

| 接口 | 权限 | 用途 |
| :--- | :--- | :--- |
| `GET /api/v1/swarms/prefill` | `readonly+` | 返回 3 类模板；若带 `?source_type=alert&source_id=xxx` 或 `?parent_swarm_id=xxx`，同时返回预填名称、背景、关联对象与证据 |
| `GET /api/v1/swarms` | `readonly+` | 列表查询（`view=active\|archived`、`q`、`status`、`mission_type`、`page`、`page_size`），聚合原生卡片状态与验收进度 |
| `POST /api/v1/swarms` | `agent_admin+` | 校验参与 Profile 权限与启用状态 + `parent_swarm_ids <= 8` → `kanban init` + `kanban swarm` → 创建并立即入队运行（支持 `idempotency_key`） |
| `GET /api/v1/swarms/{id}` | `readonly+` | 一次性返回详情三页签所需的全量只读聚合：元数据、Root 原文、工具实际权限快照、验收清单及核对状态、DAG 卡片（含 `task_runs`）、黑板评论、附件、最终结果 |
| `POST /api/v1/swarms/{id}/comments` | `agent_admin+` | 运行中/暂停中**补充信息**（调 `hermes kanban comment` 写 Root 或指定卡，支持附带线索说明） |
| `POST /api/v1/swarms/{id}/control` | `agent_admin+` | 统一任务控制入口，按 `action` 分发：`rename` / `pause` / `resume` / `retry` / `cancel` / `edit_scope`（仅 `paused` 允许）/ `archive`（含依赖检查与 `force`）/ `restore` / `commit_memory` |
| `POST /api/v1/swarms/{id}/nodes/{task_id}/action` | `agent_admin+` | 单节点控制：`unblock` / `retry_node` / `reassign`（更换执行 Profile） |
| `DELETE /api/v1/swarms/{id}` | `agent_admin+` | **仅允许删除已归档 Swarm**；移除 `boards/<id>/` 与 `swarm_index` 记录，返回逐项清理结果 |

- **WebSocket**：`GET /ws/v1/swarms/{id}?after_seq=<last_event_id>`
  - 建连先补发 `kanban.db` 中 `task_events.id > after_seq` 的全部状态变更/评论事件，随后实时推送节点流式文本 `node_delta`、工具调用与新状态事件；前端重连期间暂停「补充信息」发送并按事件 ID 幂等合并。

---

## 8. 前端页面与组件设计（仅 3 个核心组件）

1. **导航与双入口**：
   - `src/App.vue` 一级导航在「对话」后新增 **「任务中心」**（`ViewId = 'swarms'`，`readonly` 可只读查看）；支持 URL 深链 `?view=swarms&action=create&source_type=alert&source_id=ALT-xxx` 自动打开预填抽屉，以及从 `ChatWorkspace.vue` 一键带入当前告警/会话摘要转入任务中心。
2. **3 个组件（`src/components/swarms/`）**：
   - **`SwarmCenterView.vue`**：容器 + 列表页。顶部「当前任务 / 已归档」切换 + 筛选栏（状态、类型、关键词搜索任务名/事件/资产/CVE）+ 「新建协作任务」按钮；6 列清晰展示：**任务名称、关联对象、类型、状态、验收进度、最近活动**；进入详情后返回保留当前查询条件；内置归档依赖提示与已归档区删除确认弹窗。
   - **`SwarmCreateDrawer.vue`**：右侧新建抽屉（单表单双入口）。依次展示：① 任务名称与类型（3 类模板预填）② 背景和资料（自动带入告警/工单/来源 Swarm，支持增删与关联最多 8 个已有任务）③ 一句话任务目标 ④ 可编辑验收标准清单 ⑤ 范围与权限（上方编辑租户/对象/时间窗/操作约束，下方只读列出参与 Profile 实际可用工具与只读边界）⑥ Swarm 角色分工（Workers / Verifier / Synthesizer + 高级项超时设置）⑦ 主按钮 **「创建并运行」**。
   - **`SwarmDetailView.vue`**：详情顶栏（重命名、状态与排队原因、暂停/继续/重试/取消/归档/基于此任务继续调查）+ **严格 3 页签**：
     - **概览**：原始目标留档、范围与工具实际权限对比、逐条验收清单与当前阻塞原因；`paused` 态开放范围/验收项编辑。
     - **执行**：Swarm 四阶段协作画布（Root 黑板 → 并行 Workers → Verifier → Synthesizer），点任意节点展开该节点的输入上下文、历史尝试（runs）、工具调用与实时流式输出；底部提供「补充信息」输入框与独立的「暂停以修改范围/验收项」入口。
     - **结果**：Synthesizer 最终结论 + **逐项验收核对表**（明确区分 `满足 / 未满足 / 证据不足`、证据引用链接与数据缺口说明）+ 未解决项 + 跳回关联事件/工单入口 + 导出报告（复用 `PlanExportModal.vue`）+ 可选「沉淀至知识库/记忆」。

---

## 9. 最小改动清单与实施节奏

### 9.1 文件清单（高度收敛）
- **新增后端/桥接（2 个）**：`bridge/kanban_bridge.py`、`bridge/swarm_dispatcher.py`
- **修改后端/桥接（4 个）**：`bridge/config.py`、`bridge/storage.py`（加 `swarm_index` 表 + Profile `platform_toolsets.acp` 纳入 `kanban`）、`bridge/main.py`、`backend/main.py`（及 `remote_bridge.py` / `mock_bridge.py`）
- **新增前端（3 个）**：`src/components/swarms/SwarmCenterView.vue`、`SwarmCreateDrawer.vue`、`SwarmDetailView.vue`
- **修改前端（4 个）**：`src/types.ts`、`src/api/endpoints.ts`、`src/App.vue`、`src/components/ChatWorkspace.vue`
- **配置与验证同步**：`.env.example`、`.env.docker.example`、`docker-compose.{arm64,amd64}.yml`（同步透传 4 个 `SWARM_*` 环境变量）、`.verification/features.md`、`scripts/verify.py`、`tests/test_high_risk_boundaries.py`、`tests/e2e_verify.py`

### 9.2 两步落地节奏
- **Step 1（引擎与接口闭环）**：完成 `kanban_bridge.py` + `swarm_dispatcher.py` + `swarm_index` + 8 REST / 1 WS + 补齐 L4 边界单测（并发防饿死、暂停改范围 409、打回上限、归档依赖与删除清理、重启恢复与 `after_seq` 补帧）和 `verify.py cleanup` 清理规则。
- **Step 2（任务中心工作台 UI & 联调）**：完成 3 个 Vue 组件 + 告警深链/对话转入 + L1 E2E 用例（完整跑通 3 个 Seed Profile 的 `Workers → Verifier → Synthesizer` 协作链路、验收缺口展示、归档还原与删除），并在目标环境完成真实 OpenViking + 真实 LLM 验收。
