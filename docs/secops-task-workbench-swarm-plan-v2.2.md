# Hermes SecOps Studio — 协作任务中心（Hermes Kanban Swarm）实施文档 v2.2

> **文档状态**：实施前最终评审定稿（仅设计文档，尚未改动业务代码）  
> **适用基线**：Hermes SecOps Studio v1.2（Node.js `24.*` / Python `3.14` / `hermes-agent 0.23.1` / `openviking 0.5.6.2`）  
> **v2.2 收口项**：  
> 1. 显式关闭 Gateway 内置 dispatcher（`kanban.dispatch_in_gateway: false` + `HERMES_KANBAN_DISPATCH_IN_GATEWAY=0`），确保单块 Board 仅由 Bridge 统一触发调度；  
> 2. 反转取消时序（先锁 `cancelled_at` 截断派发，再停进程并 `reclaim`/`block`）并明确「`done` 但 Schema 无效」Synthesizer 的原生新卡重试路径（`create` + `link`）；  
> 3. 补齐原生 Worker 的 MCP 接入（`config.yaml` 写入 `mcp_servers` + `${VAR}` 引用 `0600` `.env` 凭据），并在 Step 0 补齐真实只读查询与 ACP 防重注册校验。

---

## 1. 架构决策：Hermes 原生 Dispatcher + 按需 `--idle-exit` Gateway（方案 C-Native）

### 1.1 可行性与红线核实
1. **`AGENTS.md` 无禁用 Gateway 的红线**：仓库红线聚焦「单轨 Agent（1 Agent = 1 Hermes Profile）」「ACP 启动参数顺序 `hermes --yolo acp`」与端口/容器拓扑，未禁止 Kanban 原生调度拉起按需退出的 Gateway。
2. **源码与本地隔离实测已验证**：
   - `AF_UNIX` 套接字绑定可用（`AF_UNIX_BIND: OK`）。
   - 设置 `HERMES_HOME=${BRIDGE_DATA_DIR}`、`HERMES_KANBAN_HOME=${BRIDGE_DATA_DIR}` 后，原生 `resolve_profile_env()` 直接命中既有 `${BRIDGE_DATA_DIR}/profiles/{incident-triage,sec-product-ops,biz-consult}`。
   - 实跑 `boards create` → `swarm --json` → `dispatch` 成功自动领取并拉起 `kanban_worker_client`（~82 MB）与按需自启、闲置自动退出的 `--idle-exit` Gateway（~280 MB/Profile）。

### 1.2 单一调度入口与回退边界
- **主路线（方案 C-Native，首版采用）**：
  - **Gateway 只负责执行会话，不负责调度**：在 Profile `config.yaml` 显式配置 `kanban:\n  dispatch_in_gateway: false`，且 Bridge 拉起子进程时同步注入 `HERMES_KANBAN_DISPATCH_IN_GATEWAY=0`（双保险覆盖 `gateway/kanban_watchers.py:223,231` 默认 `True` 行为）。
  - **Bridge 作为每块 Board 的唯一调度触发入口**：后台每 3s 对活跃且未取消的 Board 触发一次 `hermes kanban --board <slug> dispatch`，领取、心跳、租约、崩溃回收、失败熔断与卡片归属校验全部复用 Hermes 原生内核。
- **回退路线（方案 C-Fallback，仅当目标环境禁 `AF_UNIX` 或内存硬受限时启用）**：
  - 改为 Bridge 调既有 ACP 池跑固定 4 阶段拓扑；此时**严禁在共享 ACP Profile 开启原生 `kanban` 工具集**，由 Bridge 独占状态写回与运行锁，绝不混搭两套调度运行时。

---

## 2. 产品定位与首版 MVP 边界

### 2.1 产品定位：「协作任务中心」
- 现有 **「对话」**（`ChatWorkspace.vue`）与 **「任务调试」**（`TaskDebugView.vue`，`/api/v1/tasks`）继续承接单 Agent 研判与 SOAR 单次结构化任务，零破坏改动。
- 新增一级页面 **「协作任务」**（`SwarmCenterView.vue`）**仅管理多 Agent Kanban Swarm 协作任务**。
- **首版业务口径**：**从告警发起（复用 `ALERT_API_URL` 预填）→ 2 个只读 Profile 并行查证 → Verifier 复核 → Synthesizer 输出带证据引用的逐项验收结论 → 结果页一键回链原告警/事件**（暂不做外部工单/事件系统写回）。

### 2.2 首版保留 vs 明确后置

| 首版必做（MVP） | 明确后置（Phase 2） |
| :--- | :--- |
| **1 个「事件研判」模板**：2 只读 Worker（`incident-triage` + `sec-product-ops`）→ Verifier（`biz-consult`）→ Synthesizer（`incident-triage`），固定拓扑 | 产品故障 / 漏洞影响模板铺开、多来源预填（漏洞/工单/故障）、结论写回外部事件 API |
| 告警预填 + 手动创建（共用右侧新建抽屉）、任务列表（6 列 + 当前/已归档）、详情三页签（概览 / 执行 / 结果）、证据引用与回链原告警 | 原生附件上传增删链路、Google Drive 报告导出、一键沉淀结论至 OpenViking |
| **详情 3s 定时轮询刷新状态**，展示已保存的节点摘要、历史尝试（`task_runs`）与持久化 worker 日志回看 | 混合 Kanban 事件与 ACP 文本流的实时 WS、全量 `after_seq` 补帧与工具流回放 |
| 可验证的**取消**（防重派）、失败/超时原因查看、**重试**（含无效 `done` Synthesizer 新卡重试，保留历史 `task_runs`）、**基于此任务继续调查**、**终态归档与还原** | 运行中暂停并在线改范围/验收项、Verifier 多轮自动打回、节点换人/单节点控制、强制归档、跨 Swarm 依赖阻断与永久删除 |

---

## 3. 总体架构与核心契约对齐（`hermes-agent v0.23.1`）

```text
Vue 3「协作任务中心」(SwarmCenterView / SwarmCreateDrawer / SwarmDetailView)
   │  6 个 REST 接口 (/api/v1/swarms/*) + 详情页 3s 定时轮询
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
                 固定环境变量：HERMES_HOME=${BRIDGE_DATA_DIR}
                             HERMES_KANBAN_HOME=${BRIDGE_DATA_DIR}
                             HERMES_KANBAN_DISPATCH_IN_GATEWAY=0
         • 调度触发：仅对活跃且 `cancelled_at IS NULL` 的 Board 每 3s 触发一次 `dispatch`
         • 只读查询：直读 `${BRIDGE_DATA_DIR}/kanban/boards/<slug>/kanban.db` + worker log
         • 索引元表：`bridge.db` 中 1 张极薄 `swarm_index` 表
   ▼
Hermes 原生 Kanban Dispatcher + 按需 `--idle-exit` Gateway（dispatch_in_gateway=false）
   • 按 Profile `config.yaml` 加载：
       - `platform_toolsets.cli`（与 `acp` 对齐的只读白名单）+ `agent.disabled_toolsets`
       - `mcp_servers`（内置 `openviking_kb` + Profile 外接只读 HTTP/SSE MCP，凭据经 `${VAR}` 读 `0600` `.env`）
       - `kanban.dispatch_in_gateway: false`
   • 原生自动注入 HERMES_KANBAN_TASK / RUN_ID / CLAIM_LOCK / DB，强制卡片与 Board 归属隔离
```

### 3.1 源码对齐的 5 项硬约束
1. **目录路径对齐**：`HERMES_KANBAN_HOME=${BRIDGE_DATA_DIR}`（不加 `/kanban` 后缀），CLI 写入与 Bridge 只读路径统一为 `${BRIDGE_DATA_DIR}/kanban/boards/<board_slug>/kanban.db`，日志统一为 `${BRIDGE_DATA_DIR}/kanban/boards/<board_slug>/logs/<task_id>.log`。
2. **卡片状态枚举对齐**：统一使用原生状态 `triage / todo / scheduled / ready / running / blocked / review / done / archived`（`running` 而非 `in_progress`）。
3. **只读工具与 MCP 统一收口到 Profile `config.yaml`**：
   - `bridge/storage.py` 生成 Profile `config.yaml` 时同步写入：
     - `platform_toolsets.cli`：与 `platform_toolsets.acp` 保持一致的只读白名单（匹配 `gateway/session_kanban.py:61` 的 `platform='cli'`）；
     - `agent.disabled_toolsets`：持续封禁 `terminal`、`file`、`code_execution`；
     - `kanban:\n  dispatch_in_gateway: false`：禁止 Gateway 抢跑调度；
     - `mcp_servers:`：写入内置 `openviking_kb`（stdio）及 Profile 已配置的外接只读 HTTP/SSE MCP。
   - **零明文凭据红线**：`OPENVIKING_API_KEY` 与外接 MCP Secret 仅写入 `0600` 权限的 Profile `.env`（已被排除在 Git 快照之外），`config.yaml` 仅使用 Hermes `tools/mcp_tool_config.py` 原生支持的 `${VAR_NAME}` 插值引用。
   - **防 ACP 双重注册**：在 Step 0 核实 `acp_adapter` 是否同时读取 `config.yaml` 的 `mcp_servers` 与 `session/new` 的 `mcpServers`；若会重复注册，则 `bridge/main.py` 在 `session/new` 不再重复传递已在 `config.yaml` 定义的同名 MCP，统一单源维护。
   - **审计口径清晰划分**：对话/单次任务工具审计看 `permission_logs`；协作任务执行轨迹、尝试历史与工具记录看原生 `kanban.db`（`task_runs` / `task_events`）与 worker log。
4. **取消防重派与无效 `done` 汇总卡重试**：
   - **可验证取消（严格时序）**：
     1. **先写 `swarm_index.cancelled_at`**（立即切断 Bridge 3s `dispatch` 循环对该 Board 的一切派发，叠加 `dispatch_in_gateway=false` 确保零并发重派窗口）；
     2. 再对所有 `running` 卡片终止关联 `worker_pid` 并执行 `hermes kanban reclaim` + `block`；
     3. 轮询确认无存活 worker 进程后返回已取消（原生 `run_id` + `claim_lock` 阻断任何迟到回写）。
   - **重试路径区分两种场景**：
     - 场景 A（卡片为 `blocked` / 失败 / 超时 / 取消）：清空 `swarm_index.cancelled_at` 并对非 `done` 卡片执行 `hermes kanban unblock`，保留历史 `task_runs`；
     - 场景 B（**Synthesizer 原生为 `done` 但输出未通过结构化 Schema 校验**）：因原生 `unblock`/`promote` 拒绝 `done` 卡片，改为调用原生 `hermes kanban --board <id> create` 新建一张重试汇总卡 + `hermes kanban --board <id> link <verifier_id> <new_synth_id>`（正文附上次校验失败原因），并更新 `swarm_index.synthesizer_task_id` 指向新卡，既 100% 走原生命令，又完整保留旧失败卡与 `task_runs` 审计记录。
5. **结案校验与终态归档语义**：
   - **禁止纯文本兜底 `complete`**：仅当 `swarm_index.synthesizer_task_id` 对应卡片为 `done` **且**输出通过 JSON Schema 校验时，任务才显示「已完成」；有效标注 `insufficient_evidence` 与数据缺口可正常交付；无有效回执一律显示「中断 / 待重试」。
   - **归档不篡改历史卡片**：归档仅写 `swarm_index.archived_at`（仅允许终态归档），原生 `kanban.db` 卡片保持历史终态不变；还原清空 `archived_at` 即可无损恢复。
   - **补充信息透明说明**：运行中「补充信息」调用 `hermes kanban comment <root_id>`，界面明确提示该线索将在后续阶段节点或重试尝试中被读取。

---

## 4. 数据存储与状态派生

### 4.1 `bridge.db` 唯一新增表：`swarm_index`
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT PK` | Swarm ID，同时作为 `board_slug`（`msn-<short_id>`，测试用 `vrf-msn-*`） |
| `title` | `TEXT NOT NULL` | 任务名称（支持重命名，不改 Root 原文） |
| `root_task_id` | `TEXT NOT NULL` | Root 黑板卡 ID |
| `verifier_task_id` | `TEXT NOT NULL` | Verifier 卡 ID（用于无效 Synthesizer 重试挂父依赖） |
| `synthesizer_task_id` | `TEXT NOT NULL` | 当前生效的 Synthesizer 卡 ID（重试新建汇总卡时更新） |
| `mission_type` | `TEXT NOT NULL` | 首版固定 `incident_triage` |
| `source_type` / `source_id` / `source_url` | `TEXT` | 来源类型（`manual`/`alert`）、告警编号、回链地址 |
| `related_objects_json` | `TEXT` | 关联对象标签（主机、账号、IP 等） |
| `original_goal` | `TEXT NOT NULL` | 创建时的一句话目标（永久只读留档） |
| `scope_json` | `TEXT NOT NULL` | 调查范围（租户、对象、取证时间窗、操作约束提示） |
| `criteria_spec_json` | `TEXT NOT NULL` | 可编辑验收标准清单（`[{ id, title }]`） |
| `parent_swarm_ids_json` | `TEXT` | 「基于此任务继续调查」来源 Swarm ID（上限 8 个，只读引用） |
| `creator_id` | `TEXT NOT NULL` | 创建人 `user_id` |
| `cancelled_at` / `archived_at` | `TEXT` | 取消标记 / 终态归档标记 |
| `created_at` / `updated_at` | `TEXT` | 时间戳 |

### 4.2 Synthesizer 结构化结果 Schema（结案硬校验）
```json
{
  "verdict": "compromised | benign | suspicious | inconclusive",
  "summary": "综合研判结论摘要",
  "criteria_results": [
    {
      "id": "c1",
      "title": "核对身份系统中的登录与 MFA 记录",
      "status": "satisfied | unsatisfied | insufficient_evidence",
      "evidence_refs": ["kb:viking://resources/kb-soc-runbooks/...", "tool:siem_query#1"],
      "gap_note": "若为 insufficient_evidence/unsatisfied，说明缺少哪一段数据"
    }
  ],
  "unresolved_items": ["尚待人工确认的事项"]
}
```

### 4.3 展示状态派生矩阵
| 展示状态 | 判定条件 | 允许操作 |
| :--- | :--- | :--- |
| **`archived`（已归档）** | `archived_at IS NOT NULL` | 还原至原终态列表 |
| **`cancelled`（已取消）** | `cancelled_at IS NOT NULL` 且无存活 `worker_pid` | 查看已有结果、基于此任务继续调查、归档 |
| **`completed`（已完成）** | 当前 `synthesizer_task_id` 为 `done` 且结果通过 Schema 校验 | 查看结果与逐项验收、回链告警、基于此任务继续调查、归档 |
| **`failed`（中断 / 失败 / 超时）** | 存在熔断/超时/`blocked` 卡片，或当前 Synthesizer 为 `done` 但未通过 Schema 校验 | 查看原因与部分结果、**重试**（保留历史 `task_runs`）、基于此任务继续调查、归档 |
| **`running`（运行中）** | 未取消且存在 `running` 或已有部分完成并仍有 `ready`/`todo` 待执行卡片 | 查看分工与节点日志、**补充信息**（写 Root 评论）、**取消** |
| **`queued`（排队中）** | 未取消且全部 Worker 尚未开始执行（等待并发槽位） | 查看排队原因、**取消** |

---

## 5. 极简 API 契约（6 个核心 REST 接口 + 1 个节点日志接口，无首版 WS）

所有接口由 `backend/main.py` 校验 RBAC 与跨 Profile 权限后转发至 `bridge/`：

| 接口 | 权限 | 用途 |
| :--- | :--- | :--- |
| `GET /api/v1/swarms/prefill` | `readonly+` | 返回「事件研判」模板与默认 3 条验收标准；支持 `?source_type=alert&source_id=xxx` 或 `?parent_swarm_id=xxx` 预填 |
| `GET /api/v1/swarms` | `readonly+` | 列表查询（`view=active\|archived`、`q`、`status`、`page`、`page_size`），聚合派生状态与验收进度 |
| `POST /api/v1/swarms` | `agent_admin+` | 校验所有参与 Profile 启用且已授权 + `parent_swarm_ids <= 8` → `boards create` + `swarm --json` → 写 `swarm_index` 并触发首次 `dispatch`（支持 `idempotency_key`） |
| `GET /api/v1/swarms/{id}` | `readonly+` | 聚合作业详情三页签全量数据：元数据、原始目标、范围与 Profile 实际可用工具清单、验收清单及核对状态、4 阶段节点卡片（含 `task_runs`）、黑板评论与最终结构化结果 |
| `GET /api/v1/swarms/{id}/nodes/{task_id}/log` | `readonly+` | 校验 `task_id` 归属该 Board 且调用者有读权限，读取持久化 worker 日志用于历史尝试回看 |
| `POST /api/v1/swarms/{id}/comments` | `agent_admin+` | 补充信息：调用 `hermes kanban --board <id> comment <root_id>` 写 Root 黑板评论 |
| `POST /api/v1/swarms/{id}/control` | `agent_admin+` | 统一控制：`rename` / `cancel`（先写 `cancelled_at` 再停进程并确认退出）/ `retry`（区分 `unblock` 与无效 `done` Synthesizer 建新卡）/ `archive`（仅终态写 `archived_at`）/ `restore`（清 `archived_at`） |

---

## 6. 前端页面设计（3 个核心组件）

1. **导航与双入口**：
   - `src/App.vue` 在「对话」后新增一级导航 **「协作任务」**（`ViewId = 'swarms'`，`readonly` 可只读浏览）；
   - 支持 URL 深链 `?view=swarms&action=create&source_type=alert&source_id=ALT-xxx` 与 `ChatWorkspace.vue` 告警会话一键转入，均打开同一张新建抽屉。
2. **3 个组件（`src/components/swarms/`）**：
   - **`SwarmCenterView.vue`**：列表与容器。顶部「当前任务 / 已归档」切换 + 状态筛选 + 关键词搜索（任务名/告警编号/关联对象）；表格 6 列：**任务名称、关联对象、类型、状态、验收进度、最近活动**；进入详情后返回保留当前查询条件。
   - **`SwarmCreateDrawer.vue`**：右侧新建抽屉。字段顺序：① 任务名称与类型（事件研判模板）② 背景和资料（自动带入告警摘要/关联对象/来源任务，可增删）③ 一句话任务目标 ④ 可编辑验收标准清单（预填 3 条）⑤ **范围与权限分离区**（上方编辑租户/对象/取证时间窗/操作约束提示，下方只读列出参与 Profile 实际可用工具与禁止项）⑥ 2 Workers + Verifier + Synthesizer 角色分工与超时设置 ⑦ 主按钮 **「创建并运行」**。
   - **`SwarmDetailView.vue`**：详情顶栏（重命名、状态、取消/重试/归档/还原/基于此任务继续调查）+ **3s 定时轮询** + 严格 **3 页签**：
     - **概览**：原始目标留档、范围 vs 工具实际权限、验收清单与阻塞/失败原因；
     - **执行**：四阶段节点看板（Root 黑板 → 2 并行 Workers → Verifier → Synthesizer），点节点展开摘要、`task_runs` 历史尝试与持久化 worker 日志；底部「补充信息」输入框（注明供后续节点或重试读取）；
     - **结果**：最终研判结论、**逐项验收核对表**（`满足 / 未满足 / 证据不足` + 证据引用 + 数据缺口说明）、未解决项、「跳回关联告警/事件」与「基于此任务继续调查」。

---

## 7. 实施门槛（Step 0 PoC）与分阶段路线

### Step 0：实施前硬门槛（先跑通并留存验收记录，再写完整页面）
在目标环境中用锁定的 `hermes-agent v0.23.1` 跑通以下 4 项实测并留档：
1. **双 Worker 自动查证与推进**：从一条历史告警创建 Swarm Board，验证 `dispatch_in_gateway=false` 下仅 Bridge 触发调度，2 个只读 Profile 自动完成并行查证 → Verifier → Synthesizer 产出通过 Schema 校验的逐项验收结论（含有效 `insufficient_evidence` 场景）。
2. **原生 Worker MCP 与只读边界**：验证原生 Worker 通过 `config.yaml` 的 `mcp_servers` 成功执行一次真实只读知识库查询，确认 `terminal`/`file`/`code_execution` 未启用，且同步核验 ACP 会话无重复 MCP 注册。
3. **取消不复活**：对运行中 Swarm 执行「先写 `cancelled_at` → 停进程 + `reclaim`/`block` → 确认退出」，验证后续 `dispatch` 不再重派且迟到输出无法污染状态。
4. **两类重试闭环**：验证「失败/取消卡 `unblock` 重试」与「`done` 但 Schema 无效的 Synthesizer 建新卡重试」均能正常收口且保留历史 `task_runs`。

### Step 1：后端适配与验证门禁
- `bridge/storage.py`：新增 `swarm_index` 表；Profile `config.yaml` 同步写 `platform_toolsets.cli`、`kanban.dispatch_in_gateway: false` 与 `mcp_servers`（凭据走 `0600` `.env`）。
- `bridge/swarm_service.py` + `bridge/main.py` + `backend/main.py`：落地 6+1 个 REST 接口、3s 活跃 Board 调度触发与 RBAC/Profile 权限校验。
- `.verification/` 同步新增 `swarms` 域、`L4` 边界测试（路径对齐、只读 `cli` 工具集守卫、单调度入口、取消防重派、无效 `done` 新卡重试、终态归档不改历史卡片）与 `vrf-msn-*` 清理规则。

### Step 2：协作任务中心 3 组件与 E2E 闭环
- 落地 `SwarmCenterView.vue`、`SwarmCreateDrawer.vue`、`SwarmDetailView.vue` 与告警深链/对话页入口。
- 补齐 `L1` E2E 用例并完成目标容器真实 OpenViking + 真实上游 LLM 全链路验收。
