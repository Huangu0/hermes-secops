# Bridge ACP 层渐进式优化方案 v3（基于 `agent-client-protocol==1.1.0`）

> **文档状态**：评审定稿（仅方案，未实施）  
> **适用基线**：Hermes SecOps Studio（Hermes `v0.23.1` / `agent-client-protocol==1.1.0` / Python 3.14 / Node 24 / Vue 3.5）  
> **拆分原则**：**单一问题、最小改动面、向后兼容、独立可验证、随时可止损**，避免大爆炸式重构导致无法逐步验证。

---

## 1. 基线校准与核心事实依据

### 1.1 现网代码库与 SDK 1.1.0 核验结论

基于当前仓库源码与 `.venv` 中 `agent-client-protocol==1.1.0` 实测，以下事实作为本方案约束基线：

| # | 核验事实 | 来源 / 影响 |
|---|---|---|
| F1 | `backend/requirements.txt` 已锁定 `agent-client-protocol==1.1.0`；`bridge/acp_client.py` 已是 388 行基于 `acp.Client` + `ClientSideConnection` 的实现（含 `limit=4 MiB` 与 50 行 `stderr` 缓冲） | 本次演进在现有 SDK 实现上增量加固，无需改动依赖与 Dockerfile |
| F2 | `bridge/acp_runner.py`（699 行）已承担 `/api/v1/runs` 与 `/api/v1/tasks`，其 `AcpSession` 直接依赖 `AcpSubprocessClient` 接口并内置 `_normalize_acp_update()` | 调整 `acp_client.py` 必须与 `acp_runner.py` 统一演进，避免击穿单次任务与 SSE 流 |
| F3 | Hermes `v0.23.1` 服务端使用 `agent-client-protocol==0.9.0`，将对话会话持久化至 `$HERMES_HOME/state.db`；`initialize` 声明支持 `loadSession`、`prompt.image`、`session.{fork,list,resume}` | 支持进程回收后恢复会话与末尾分叉（`cursor_id` 会被 0.23.1 忽略） |
| F4 | `session/load` 在返回响应前会重放历史 `session/update`，找不到会话时返回 JSON-RPC `result: null`；但 **SDK 1.1.0 的 `conn.load_session()` 内部经 `ensure_dict(None) -> {}` 会把 `null` 静默转成空 `LoadSessionResponse()`** | **必须**通过原始 `send_request("session/load", ...)` 先判 `raw is None`，再决定是否回退 `session/new` |
| F5 | Hermes `v0.23.1` 通过 `session/set_model` 切换模型（保留当前 endpoint，忙态拒绝，非法模型返回 `-32602`）；而 **SDK 1.1.0 已移除 `session/set_model` 及响应中的 `models` 字段** | 需在 `AcpSubprocessClient` 保留 1 个集中式薄垫片（不继承 `ClientSideConnection`，因 `spawn_agent_process` 硬编码了连接类） |
| F6 | SDK 1.1.0 的 `Connection._process_message` 对每条 `session/update` 都会并发 `create_task`，`_SessionUpdateTracker` 仅负责 `wait()` 不串行化 | 若业务回调内有 `await`（WS 推送/SQLite 写入），存在 chunk 乱序风险；需在订阅层以 per-session `asyncio.Queue` 串行消费 |
| F7 | SDK 1.1.0 的 `Agent` 协议与 `MessageRouter` 已移除 `session/set_model`，且 `ext_method` 仅拦截 `_` 开头的方法；同时不存在 `acp.helpers` 模块 | `bridge/fake_acp_server.py` 不能强套 `acp.run_agent`，应采用“精简 JSON-RPC 分发 + 复用 `acp.schema` Pydantic 模型”以完整测试垫片 |
| F8 | `bridge/storage.py` 的 `_ALWAYS_DISABLED_HERMES_TOOLS` 当前包含 `"todo"`；而 Hermes 的 `plan`（`AgentPlanUpdate`）由 `todo` 工具结果转换而来 | 若不放开 `"todo"`，真实 Hermes 永不触发 `plan`；因此将 `plan` 拆为独立可选优化项（OPT-5） |
| F9 | `src/components/FloatingAssistant.vue` 与 `ChatWorkspace.vue` 共用 `useChatSessionStore()`，且当前仅分支判断 `event_type === 'tool_call'`；`bridge/main.py` WS 补帧 L546–570 也未按 `event_type` 区分 `thought`/`plan` | 引入新事件类型时，必须同步改造 WS 补帧与 `FloatingAssistant.vue`，防止误渲染为普通助手回复气泡 |
| F10 | `backend/errors.py` 与 `src/types.ts` 已存在 `ErrorCode.CONFLICT`；`storage.py` `get_recent_conversation_messages()` 已过滤 `event_type = 'text'`；`bridge/main.py` L904 尚无同会话并发回合锁 | 复用既有错误码与查询过滤；补充 per-conversation 忙态锁，消除会话复用后的并发竞态 |

---

## 2. 全面使用 ACP SDK 的核心优化点与收益

| 维度 | 具体优化点 | 核心收益 |
|---|---|---|
| **1. 协议与传输健壮性** | ① `acp.spawn_stdio_transport(limit=16 MiB, shutdown_timeout=3s)` 统一子进程管道与优雅退出（关 stdin → wait → terminate → kill）；<br>② 强类型 `SessionUpdate` / `ToolCallUpdate` / `RequestError` 替代手写 dict 拼装与 camelCase/snake_case 双写嗅探；<br>③ SDK `_SessionUpdateTracker.wait()` + per-session `asyncio.Queue` 串行消费。 | • 杜绝大工具输出（如 SIEM/WAF 大段 JSON 日志）撑爆单行读缓冲导致断连；<br>• 消除流式分片乱序及尾部丢字就先发 `turn_end` 的竞态；<br>• 协议字段变更在边界层即时暴露，降低维护成本。 |
| **2. 会话连续性与延迟/Token 收益** | 从“每轮 `new_session` + 手工拼接最近 6 条文本 `<conversation_history>`”升级为“同进程 `live` 直接复用 + 进程回收后 `session/load` 从 `$HERMES_HOME/state.db` 无损恢复 + 仅 `origin=='new'` 历史兜底”。 | • 多轮推理完整保留工具调用上下文，研判准确率显著提升；<br>• 同进程追问省去 `new_session` 初始化与重复历史前缀，首字延迟与 Token 消耗下降；<br>• Profile 配置热更新排空重启后，分析师可无感续聊。 |
| **3. 统一双执行路径（WS + Runs）** | `TurnTranslator`、`open_session`、`subscribe`、`AcpRpcError` 同时服务 `bridge/main.py`（WS）与 `bridge/acp_runner.py`（REST/SSE），并配合活会话 LRU 回收。 | • WS 对话与单次任务协议翻译收口为一处，消除行为漂移；<br>• 常驻进程（`incident-triage`）对话会话 LRU 淘汰 + 单次任务 `close_session`，长跑内存可控。 |
| **4. 面向 SecOps 的高价值产品能力** | 基于 SDK 标准原语低成本解锁：<br>① `AgentThoughtChunk`（思考过程折叠展示与耗时留存）；<br>② `AgentPlanUpdate`（多步任务进度卡片）；<br>③ `session/fork`（研判对话分叉）；<br>④ 按会话切换同 Provider 模型（快模型/推理模型按需切换）。 | • 推理过程与正式结论视觉分离，满足审计可解释性同时防误读；<br>• 复杂告警排查支持随时分叉多线推演与按需切换推理深度，提升 SOC 分析效率。 |
| **5. 运维可观测与平滑升级路径** | ① `initialize` 能力协商驱动功能开关；<br>② 进程崩溃检测（`crashed` / `last_error`）与 `UsageUpdate` 接入 `/api/v1/runtime/processes`（与工作台 UI 严格隔离，契合 `AGENTS.md` §4）；<br>③ 历史兼容逻辑仅收敛为 2 个带移除条件的薄垫片。 | • 运维侧可即时定位子进程崩溃原因，且不向分析师界面泄漏调试日志；<br>• 未来 Hermes 升级支持 `configOptions` 切模型、`cursor_id` 中间分叉、`prompt.image` 截图研判时，删掉垫片即可直接启用原生能力。 |

---

## 3. 渐进式拆分总览（7 个独立可验证项）

```text
[阶段 A：底层稳健与复用（纯后端，零前端改动）]
  OPT-1 传输/保序/崩溃加固 ──► OPT-2 强类型翻译层统一双路径 ──► OPT-3 会话持久化复用 + 并发锁

[阶段 B：模型输出增强（可拆开独立上线）]
  OPT-2 ──► OPT-4 thought 思考过程全链路（零工具权限变更）
  OPT-2 + OPT-4 ──► OPT-5 plan 任务计划卡片（独立可选，受 todo 工具策略门控）

[阶段 C：会话进阶能力（互相解耦，按需排期）]
  OPT-3 ──► OPT-6 对话分叉（POST /api/v1/conversations/{id}/fork）
  OPT-3 ──► OPT-7 按会话切换模型（GET .../models & PUT .../model）
```

> **止损点设计**：
> - 完成 **OPT-1 ~ OPT-3** 即拿到全部稳定性、多轮上下文、延迟与内存可控收益，且零前端改动；
> - **OPT-4 ~ OPT-7** 均为独立增量包，可按业务优先级逐个交付、逐个验收、独立回滚。

---

## 4. 逐项详细设计与验收门禁

### OPT-1：ACP 传输缓冲、通知保序与崩溃诊断加固

- **目标**：在不改变对外方法签名的前提下，提升子进程 I/O 上限、通知串行顺序与异常退出可观测性。
- **最小改动范围（纯后端）**：
  - `bridge/acp_client.py`：
    - 使用 `AsyncExitStack` 托管 `acp.spawn_stdio_transport(..., limit=16*1024*1024, shutdown_timeout=3.0)` + `ClientSideConnection`；
    - 保留 `cwd=str(os.getcwd())`、`build_hermes_subprocess_env(...)`、`bridge.fake_acp_server` 的 `PYTHONPATH` 透传以及 `env.pop("PYTHONPATH", None)` 原文（兼容 L4-B11）；
    - `_BridgeClient.session_update` 改为向 per-session `asyncio.Queue` 执行 `put_nowait(update)`，单消费者协程串行分发，防止 SDK 并发 `create_task` 引发 chunk 乱序；
    - 保留 50 行 `stderr` 环形缓冲并新增进程退出监听回调 `on_exit(profile_name, returncode, stderr_tail)`；
    - 统一将 `acp.exceptions.RequestError` 映射为 `AcpRpcError(code, message, data)`；
    - 对 `acp.connection` 收到未知 `session/update` 时的校验异常做日志降级/过滤，避免向 `stderr` 刷非致命 Traceback（契合 `AGENTS.md` §2.5）。
  - `bridge/process_pool.py` & `bridge/main.py`：
    - 槽位记录 `crashed`、`last_error`、`agent_version`、`capabilities`、`context_usage`；
    - **契约隔离（契合 `AGENTS.md` §4）**：`get_runtime_info()`（供 `/api/v1/agents` 与 `/api/v1/profiles` 使用）不返回内部诊断遥测，工作台状态保持 `running | stopped | pending_recycle`（`crashed` 折叠为 `stopped` 并允许自动冷启恢复）；新增 `get_ops_diagnostics()` 仅在 `/api/v1/runtime/processes` 运维接口聚合输出；
    - `_on_permission_audit` 改读类型化 `ToolCallUpdate.title` / `raw_input`。
- **向后兼容约束**：保留 `AcpSubprocessClient` 类名、`pid`、`is_alive`、`memory_rss_mb`、`start`、`stop` 及既有 `new_session`/`prompt`/`close_session` 签名，确保 `acp_runner.py` 与现有 L4-B1~B23 零破坏。
- **独立验收与门禁**：
  - 执行 `L3 doctor` + `L1 --group chat --group task`；
  - 新增 **`L4-B24`**：验证 >64 KiB 大帧正常收发、并发通知严格保序、子进程崩溃后仅运维接口可见 `crashed`/`last_error` 且下次请求可自动冷启恢复。

---

### OPT-2：抽离强类型 `TurnTranslator`，统一 WS 与 Single-Shot Runs

- **目标**：消除 `bridge/main.py`（WS）与 `bridge/acp_runner.py`（`/api/v1/runs`、`/api/v1/tasks`）两套重复的事件字典解析代码。
- **最小改动范围（纯内部重构，零前端改动）**：
  - 新增 `bridge/acp_events.py`：实现 `TurnTranslator`，以 `match` 消费 SDK 强类型 `SessionUpdate`（`AgentMessageChunk`、`AgentThoughtChunk`、`ToolCallStart`、`ToolCallProgress`、`AgentPlanUpdate`、`UsageUpdate`、`SessionInfoUpdate`），彻底移除 camelCase/snake_case 双写嗅探。
  - `bridge/main.py` & `bridge/acp_runner.py`：双路径统一调用 `TurnTranslator`；单次任务 `outputSchema` 规范写入 `_meta.secops.outputSchema`（`prompt(..., secops={"outputSchema": ...})`）；`UsageUpdate` 仅写入进程池诊断缓存；`SessionInfoUpdate` 仅在标题仍为默认 `与「` 前缀时更新对话标题。
  - `bridge/fake_acp_server.py`：兼容解析 `_meta.secops.outputSchema`。
- **独立验收与门禁**：
  - 执行 `L1 --group chat --group task`；
  - 新增 **`L4-B25`**：`TurnTranslator` 覆盖全部 `SessionUpdate` 类型及未知类型的单元测试，回归验证 WS 与 `/api/v1/runs`（含 SSE、结构化 JSON 校验）行为一致。

---

### OPT-3：会话持久化复用（`live → load → new`）+ 单会话并发锁 + 活会话 LRU

- **目标**：多轮对话真正复用 Hermes 持久化会话，消除每轮重建会话与重复历史注入开销，并补齐同会话并发写保护与常驻进程活会话内存控制。
- **前置依赖**：OPT-1。
- **最小改动范围（纯后端，零前端改动）**：
  - `bridge/acp_client.py`：
    - 新增 `open_session(cwd, mcp_servers, resume_id=None) -> SessionHandle(id, origin: "live"|"loaded"|"new", modes)`：
      1. `resume_id` 在 `_live_sessions` 中 → `origin="live"` 直接复用；
      2. 否则若 Agent 支持 `loadSession` 且有 `resume_id` → 调 `_load_session_raw()`（走 `self._conn._conn.send_request("session/load", ...)` 先判 `raw is None`，非空再用 `LoadSessionResponse.model_validate(raw)` 解析）；成功则 `origin="loaded"`；
      3. 其余情况 → 调 `conn.new_session(...)`，`origin="new"`；
      4. 仅当模式列表含 `dont_ask` 且当前非 `dont_ask` 时调用 `set_session_mode`。
    - 暴露 `subscribe(session_id)` async context manager，确保**在 `open_session` 返回后才注册订阅者**，天然丢弃 `session/load` 重放的历史通知。
    - `_live_sessions` 使用 `OrderedDict` 设置默认上限 `64`，超限时对最久未用且无活跃订阅的会话调 `close_session()` 释放 Hermes 内存。
  - `bridge/main.py`：
    - `run_turn` 改用 `open_session(resume_id=conv.get("acp_session_id"))`；**仅在 `origin == "new"` 时注入 `<conversation_history>`**（OpenViking 记忆预取保持不变）；
    - 新增 per-conversation 忙态锁 `_conv_busy`，修复 L904 并发 `send_message` 覆盖 `active_turn` 的竞态（忙态直接向 WS 返回 `CONFLICT` 帧）。
  - `bridge/fake_acp_server.py`：声明 `loadSession`，将会话持久化到 `$HERMES_HOME/.fake_acp_sessions/`，找不到时返回真实 JSON-RPC `result: null`。
- **独立验收与门禁**：
  - 执行 `L1 --group chat --group profile`；
  - 新增 **`L4-B26`**：验证同进程复用跳过历史注入、进程回收后 `session/load` 恢复原会话且重放内容不污染 WS、`result=null` 回退 `session/new`、并发 `send_message` 返 `CONFLICT`、LRU 超限自动 `close_session`；
  - 可选执行 `scripts/fetch_slim_hermes.sh` 后，对真实 `hermes --yolo acp` 跑一次握手 + `load` 冒烟（拉取失败则如实记录）。

---

### OPT-4：推理过程 `thought` 全链路打通（后端落库/补帧 + 双前端折叠展示）

- **目标**：支持推理模型（如 `biz-consult` 的 `deepseek-r1-secops`）输出可追溯、默认折叠的思考过程，同时修复 WS 补帧未按 `event_type` 分流的缺陷。
- **前置依赖**：OPT-2（**零工具权限变更**，不涉及 `todo` 策略讨论）。
- **最小改动范围**：
  - `bridge/storage.py`：`messages` 表幂等迁移新增 `meta_json TEXT NULL`（存储 `duration_ms`）与 `updated_seq INTEGER NULL`；`get_messages(conv_id, after_seq)` 改为按 `COALESCE(updated_seq, seq) > after_seq ORDER BY seq ASC` 查询。
  - `bridge/main.py`：
    - 流式推送 `thought_delta` 帧；首块出现时预占锚定 `seq`，思考结束/回合结束时合并落库回写该锚定 `seq` 及 `meta_json`（耗时）与 `updated_seq`，保证刷新后严格保持 `thought → tool_call → text` 展示顺序；
    - 修复 WS 断线补帧（L546–570），显式按 `event_type`（`tool_call` / `thought` / `plan` / `text`）分流；
    - OpenViking 记忆写入保持仅取正式回复 `text`。
  - `bridge/fake_acp_server.py`：收到特定关键词时发出 `AgentThoughtChunk`。
  - 前端：
    - `src/types.ts`：`MessageItem.event_type` 扩展 `'thought'`，补齐 `meta_json` / `duration_ms` 与 WS `thought_delta` 类型；
    - `src/stores/chatSessionStore.ts`：处理 `thought_delta` 流式拼接与耗时计算；
    - 新增 `src/components/ThoughtBlock.vue`（流式显示“思考中…”，完成后默认折叠为“思考过程 · N 秒”，点击以等宽灰色小字展开，历史消息同样可展开）；
    - `src/components/ChatWorkspace.vue` 与 **`src/components/FloatingAssistant.vue`** 同步接入 `ThoughtBlock.vue`（杜绝悬浮助手误渲染为普通助手气泡）。
- **独立验收与门禁**：
  - 执行 `L0`（`npm run lint` + `npm run build`）+ `L1 --group preview --group chat`；
  - 断言：流式与刷新重排顺序一致、历史耗时可回显、WS 补帧不错发 `text_delta`、`FloatingAssistant.vue` 正确渲染、OpenViking 记忆不含 `thought`。

---

### OPT-5：任务计划 `plan` 卡片（可选独立项，受 `todo` 工具策略门控）

- **目标**：可视化展示多步安全研判/核查任务的实时步骤进度（`x/y`），每回合仅保留一张卡片并原地刷新。
- **前置依赖**：OPT-2 + OPT-4。
- **两条可选路线**：
  - **路线 B1（完整启用）**：将 `"todo"` 移出 `bridge/storage.py` 的 `_ALWAYS_DISABLED_HERMES_TOOLS` 并加入 `platform_toolsets.acp`（`todo` 仅操作会话内待办清单，无文件/网络/命令副作用），同步更新 `config.yaml` 迁移检查与 `L4-B12` 断言。
  - **路线 B2（暂不放开 `todo`）**：直接跳过本项前端 UI，仅保留 OPT-2 中 `TurnTranslator` 对 `AgentPlanUpdate` 的安全忽略，避免交付真实 Hermes 永远不会触发的 UI。
- **最小改动范围（路线 B1）**：
  - `bridge/storage.py`：放开 `todo` 工具并补齐 `config.yaml` 迁移。
  - `bridge/main.py` & `bridge/fake_acp_server.py`：同回合首次 `AgentPlanUpdate` 分配锚定 `seq` 落库，后续每次完整清单原地更新 `content` 与 `updated_seq`（WS 推送 `plan_update` 帧使用新的单调 `seq`）；fake 按关键词触发 `AgentPlanUpdate`。
  - 前端：`src/types.ts`、`src/stores/chatSessionStore.ts`（更新已有 `plan` 的 `content` 时**不覆盖该消息在列表中的排序 `seq`**，防止 live 阶段与刷新/重连后卡片跳到底部）、新增 `src/components/PlanCard.vue`、同步接入 `ChatWorkspace.vue` 与 `FloatingAssistant.vue`。
- **独立验收与门禁**：
  - 执行 `L0` + `L1 --group preview --group chat` + 更新后的 **`L4-B12`**（确认 `file`/`terminal`/`code_execution` 仍严格禁用）；
  - 验证多步刷新及页面重载 / WS 重连后 `PlanCard` 原地更新且顺序稳定。

---

### OPT-6：对话分叉 `POST /api/v1/conversations/{id}/fork`

- **目标**：支持从当前会话末尾一键分叉出独立新对话，并行探索不同研判假设或处置建议（Hermes `v0.23.1` 暂不支持 `cursor_id` 中间分叉，故 UI 仅提供会话级末尾分叉入口）。
- **前置依赖**：OPT-3（`open_session` + 忙态锁）。
- **最小改动范围**：
  - `bridge/acp_client.py`：封装 `fork_session(session_id, cwd, mcp_servers)`。
  - `bridge/storage.py`：新增单事务 `fork_conversation(src_id, user_id)`，创建“原标题（分叉）”新会话，按序复制 `text`/`tool_call`/`thought`/`plan` 消息（含 `meta_json`，重新从 1 编号 `seq` 与 `updated_seq`）、复制 `tool_outputs`，并继承源对话的 `model_override`。
  - `bridge/main.py`：新增 `POST /api/v1/conversations/{id}/fork`：
    1. 校验归属与非忙态（忙态返 `409 CONFLICT`）；
    2. 提交 SQLite 事务创建分叉会话；
    3. 若源对话存在 `acp_session_id` 且 Agent 支持 `fork`，在 `process_pool.acquire_activity` / `release_activity` 保护下 **best-effort** 执行 `ensure_started -> open_session(resume_id) -> fork_session()` 写回新 `acp_session_id`；若遇 `POOL_EXHAUSTED` / 超时 / RPC 异常，记录 WARNING 并降级保留 `acp_session_id=NULL` 正常返回（首回合历史注入兜底，不留孤儿数据、不返 5xx）。
  - `bridge/fake_acp_server.py`、`backend/main.py`、`backend/mock_bridge.py`：补齐 `session/fork`、RBAC 透传路由（与新建对话一致：`readonly` 仅可分叉本人会话）及对等 Mock。
  - 前端：`src/api/endpoints.ts`、`src/stores/chatSessionStore.ts`（新增 `forkConversation()`）、`src/components/ChatWorkspace.vue`（顶栏新增“分叉对话”按钮，成功后插入会话列表并直接切换 `activeConvId`）。
- **独立验收与门禁**：
  - 执行 `L0` + `L1 --group preview --group chat`；
  - 新增 **`L4-B27`**：验证事务复制与 `seq`/`updated_seq` 连续、忙态返回 `409 CONFLICT`、下游不可用 best-effort 降级、跨用户 `403 FORBIDDEN` 拦截。

---

### OPT-7：按会话切换模型（`GET .../models` & `PUT .../model`）

- **目标**：支持分析师在单个对话内按需切换当前 Profile 所属 Provider 下的其他对话模型（如从常规模型切到推理模型深挖），不影响 Profile 全局配置、单次任务与 Swarm。
- **前置依赖**：OPT-3（`open_session` + 忙态锁）。
- **范围边界**：**严格限定在 Profile 当前 `provider_id` 下切换**（与 Hermes `session/set_model` 保留当前 endpoint 的机制一致）；跨 Provider 切换涉及凭据与 endpoint 变更，不纳入本项。
- **最小改动范围**：
  - `bridge/acp_client.py`：在 `AcpSubprocessClient` 内集中添加约 15 行 `set_model(session_id, model_id)` 兼容垫片（调用 `self._conn._conn.send_request("session/set_model", ...)`，注释标明原因与移除条件）。
  - `bridge/storage.py`：`conversations` 表幂等迁移新增 `model_override TEXT NULL`。
  - `bridge/main.py`：
    - `GET /api/v1/conversations/{id}/models`：仅读取 Profile 当前 `provider_id` 对应的 Provider，兼容归一化 `list[str]`（real）与 `list[ProviderModelItem]`（mock）并排除非对话模型（Embedding/VLM），返回 `default_model`、`current_model`、`models[]`；
    - `PUT /api/v1/conversations/{id}/model`（请求体 `{model: string | null}`）：校验归属与非忙态（忙态返 `409 CONFLICT`）；会话在进程内 `live` 时立即调用 `set_model`，**传入 `model: null` 恢复默认时必须显式调用 `set_model(session_id, profile_default_model)`**；Hermes 返回 `-32602` 映射为 `400 BAD_REQUEST`；
    - `run_turn` 在 `origin != "live"` 且 `model_override` 非空时自动重放 `set_model`；若因管理员后续更换了 Profile 的 Provider/模型导致 `-32602`，自动清空失效 `model_override` 回退 Profile 默认模型并推送一条 `status` 提示。
  - `bridge/fake_acp_server.py`、`backend/main.py`、`backend/mock_bridge.py`：fake 实现 `session/set_model`（含忙态与非法模型错误分支），backend 补充透传路由与对等 Mock（注意过滤 `prov-embedding-vlm` 等非当前 Provider 模型）。
  - 前端：`src/types.ts`、`src/api/endpoints.ts`、`src/stores/chatSessionStore.ts`、`src/components/ChatWorkspace.vue`（在 `TrSender` footer 增加紧凑模型下拉框，显示“默认（模型名）”及同 Provider 可选模型）。
- **独立验收与门禁**：
  - 执行 `L0` + `L1 --group preview --group chat`；
  - 新增 **`L4-B28`**：验证仅返回当前 Provider 对话模型、忙态 `409 CONFLICT`、`-32602 -> BAD_REQUEST`、`null` 显式切回默认、进程回收后自动重放以及失效覆盖自动回退。

---

## 5. SDK 1.1.0 与 Hermes `v0.23.1` 兼容性及风险对策

| 风险点 | 根因 | 对策 |
|---|---|---|
| `conn.load_session()` 吞掉 `result: null` | SDK 1.1.0 `ensure_dict(None) -> {}` | OPT-3 使用 `_load_session_raw()` 先判 `raw is None` 再校验，B26 覆盖 |
| `spawn_agent_process()` 无法实例化子类 | SDK 源码硬编码 `ClientSideConnection` | OPT-1 改用 `spawn_stdio_transport` + 垫片作为 `AcpSubprocessClient` 方法，不继承子类 |
| `session/set_model` 在 SDK 1.1.0 被移除 | schema v1.35 迁移至 `configOptions`，Hermes 0.23.1 尚未支持 | OPT-7 单点保留 15 行垫片，fake 保持精简 JSON-RPC 分发，B28 覆盖；待上游支持后移除 |
| 未知 `session/update` 触发 SDK `ERROR` Traceback | `Connection._run_notification` 调 `_logger.exception` | OPT-1 对未知变体校验异常做日志降级，符合 `AGENTS.md` §2.5 |
| SDK 通知并发导致 chunk 乱序 | `Connection._process_message` 对每条通知 `create_task` | OPT-1 在 `_BridgeClient` 引入 per-session `asyncio.Queue` 串行消费，B24 覆盖 |
| `session/load` 重放历史污染 WS | Hermes 在 `session/load` 响应前重放全量 `session/update` | OPT-3 在 `open_session` 返回后才注册订阅者，B26 覆盖 |
| `plan`/`thought` 刷新或重连后展示顺序漂移 | 回合末尾才落库或覆盖初始 `seq` | OPT-4/5 锚定首包 `seq` + `updated_seq` 分离排序与增量补帧，前端更新 `plan` 不改排序 `seq` |
| `FloatingAssistant.vue` 误渲染新消息类型 | 与 `ChatWorkspace.vue` 共用 `chatSessionStore` | OPT-4/5 同步改造双组件 |

---

## 6. 统一验证与收尾规范

每完成**任意一个 OPT 项**，均即时执行以下闭环（遵守 `AGENTS.md` §5）：

1. **变更映射检查**：
   ```bash
   python3 scripts/verify.py check-diff
   ```
   若出现 `[Map Drift Notice]`，当次即同步 `.verification/features.md` 与 `scripts/verify.py`（`DOMAIN_RULES`）。
2. **分层验证**：
   - 前端 / 代理改动：`npm run lint` + `npm run build`（L0）及 `python3 scripts/verify.py run --layer L1 --group preview`；
   - 后端 / Bridge 改动：`L3 doctor` + 对应域 `L1` + `python3 scripts/verify.py run --layer L4`。
3. **测试隔离与清理**：临时数据统一使用 `vrf-` 前缀；完成后执行 `python3 scripts/verify.py cleanup` 确认 `profiles_ok: true` 且 `kbs_ok: true`。
4. **阶段总验收**：全部选定 OPT 项完成后，执行全量 `python3 scripts/verify.py run --layer all`，脱敏证据落盘 `artifacts/verify/latest/`，并同步更新 `docs/container-deployment.md`。

---

## 7. 实施前待确认项

1. **首批落地范围**：先按顺序实施 **OPT-1 → OPT-2 → OPT-3**（纯后端底座，逐项验证），还是继续推进 **OPT-4 ~ OPT-7**？
2. **OPT-5（`plan` / `todo` 工具）**：选择 **路线 B1（放开 `todo` 并上线 `PlanCard`）**，还是 **路线 B2（保持 `todo` 禁用，暂跳过 OPT-5）**？
