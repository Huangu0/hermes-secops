# 安全运营平台多 Agent 前后端与运行时整合实施方案

- **版本**：v1.2（实施定版，仅方案不含代码）
- **日期**：2026-11-28
- **基线依据**：《安全运营平台多 Agent 架构方案 v1.6》 + 既有原型（Vue 3.5 + TinyRobot + `backend/` FastAPI）
- **版本修订记录**：
  - **v1.2**：补齐评审发现的 3 个前置阻塞项与 4 个设计缺口——正式拍板 WS 一期采用 **1:1 透传**；补全 WS `seq` 重连游标、大文件流式上传、统一错误码体系；明确工具库（MCP/内置 Tools）与模型提供商作用域；定义平台后端认证/深链两项抽象接口；明确容器化后门排障规范与进程池/任务排队拥塞策略；将阶段 0 POC 拆为两批并行推进并预留 OpenViking Hook。
  - **v1.1**：取消轻量智能体；明确当前仓库 `backend/` 为极简平台后端（FastAPI）；明确 Runtime 容器（`agent-bridge` + `hermes-agent 0.23.1`）与 OpenViking 独立容器的部署拓扑及容器化规范。

---

## 1. 总体架构与容器部署拓扑

### 1.1 系统分层与调用链

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ 前端（本仓库 src/：Vue 3.5 + TinyRobot，工作台 + 管理页 + 单次任务调试）    │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ HTTPS REST + WebSocket（携带用户登录态）
┌───────────────────────────────▼─────────────────────────────────────────┐
│ 平台后端（本仓库 backend/：极简 FastAPI，平台侧服务/容器）                 │
│  · 认证抽象 get_current_user (AUTH_MODE=dev|platform)                   │
│  · 深链抽象 resolve_deeplink_context（查平台 MySQL 告警/工单）             │
│  · REST 透明代理（流式文件透传，注入服务凭据 + X-User-Id/Role）            │
│  · WS 1:1 透明透传（不解析事件内容） · 开发期内置 BRIDGE_MODE=mock 开关    │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ 仅内网可达（唯一 Runtime 入口）
┌───────────────────────────────▼─────────────────────────────────────────┐
│ Runtime 容器（独立镜像与服务，PID 1：s6-overlay / supervisord + tini）     │
│                                                                         │
│  ┌───────────────────────────────────────────────────────────────────┐  │
│  │ agent-bridge（独立 FastAPI 服务，对外暴露唯一内网端口，如 :18080）   │  │
│  │  · ACP 进程池 · 会话路由 · 事件翻译与落库(SQLite WAL) · YOLO 放行   │  │
│  │  · 单次任务执行器 · Dashboard 适配代理(Git快照/审计) · OV 客户端     │  │
│  └──────────┬─────────────────────────────┬───────────────┬──────────┘  │
│        stdio│JSON-RPC            127.0.0.1│:9119          │             │
│  ┌──────────▼──────────┐    ┌─────────────▼─────────┐     │             │
│  │ Hermes 0.23.1 ACP   │    │ Hermes Dashboard 后端 │     │             │
│  │ 进程池(按需拉起/回收)│    │ (仅绑 127.0.0.1)      │     │             │
│  └──────────┬──────────┘    └───────────────────────┘     │             │
│             │ 本地块存储卷（严禁 NFS）：profiles / snapshots / sqlite      │
└─────────────┼─────────────────────────────────────────────┼─────────────┘
              │ 内网 HTTP / MCP                              │ 内网 HTTP
┌─────────────▼─────────────────────────────────────────────▼─────────────┐
│ OpenViking 容器（独立部署，版本锁定 + 独立数据卷）                         │
│  · 共享知识库 viking://resources/<库名>/                                 │
│  · 共享技能库 viking://agent/skills/<技能名>/                            │
│  · Agent 长期记忆 viking://user/<profile>/memories/（全局单 account）     │
└─────────────────────────────────────────────────────────────────────────┘
```

### 1.2 职责与数据归属红线（严格不双写）

| 组件 | 归属 | 职责边界 | 数据归属 |
| :--- | :--- | :--- | :--- |
| **前端（`src/`）** | 本仓库 | 工作台对话、Agent/技能/工具/知识库/记忆/模型运维管理、单次任务调试 | 仅前端态，全量走平台后端 API/WS |
| **平台后端（`backend/`）** | 本仓库 | 鉴权、三级 RBAC、深链上下文读取、REST/WS 透传、Mock 切换 | 仅读平台 MySQL（用户/RBAC/告警/工单），**不存 Agent/会话/消息副本** |
| **Runtime 容器（`agent-bridge` + Hermes）** | 独立服务/镜像 | ACP 进程池、YOLO 放行与审计、会话/任务落库、Dashboard 代理与 Git 快照、共享技能镜像同步、重启对账 | 本地 SQLite（WAL）存 `agent_registry / conversation / message / task_run / permission_log / mgmt_audit / config_snapshot / tool_metadata`；Hermes `profiles` 目录为配置事实源 |
| **OpenViking 容器** | 独立服务 | 非结构化知识库解析/索引/检索、per-agent 长期记忆、共享技能存储 | OpenViking 独立存储卷（定期备份） |

---

## 2. 容器化、安全与运维规范

1. **PID 1 进程托管与僵尸回收**：Runtime 容器以 `s6-overlay` 或 `supervisord + tini` 作为 PID 1，常驻托管 `agent-bridge` 与 `hermes-dashboard`（仅监听 `127.0.0.1:9119`），保证异常自拉起、`SIGTERM` 优雅退出，以及回收退出的 `hermes acp` 子进程防止僵尸进程堆积。
2. **持久化卷边界（必须本地块存储，严禁 NFS）**：
   - `/data/hermes/profiles`：Profile 配置、`.env`（权限 600）、原生会话；
   - `/data/hermes/snapshots`：独立 Git 快照仓库（保留 ≥ 30 天）；
   - `/data/bridge/db`：`agent-bridge` 的 SQLite 文件及 `-wal/-shm`（NFS 会破坏 WAL 文件锁）。
3. **内存限额与进程上限联动**：POC（E1/E2）实测单 ACP 峰值 RSS 后，按 `Memory Limit ≥ 常驻开销 + 进程上限(默认6) × 单ACP峰值RSS × 1.3` 配置容器 cgroup 限额，防止 OOMKill 拖垮桥接层。
4. **管理员后门排障规范（§6.3 容器化落地）**：`9119` 端口**严禁暴露到容器外部**；仅在排障时通过 `kubectl port-forward pod/<runtime> 9119:9119`（K8s 审计）或运维跳板机隧道临时访问。通过后门修改完毕后，**必须回到平台前端点击该 Profile 的“立即重启生效”**以完成配置生效、快照与审计闭环。
5. **重启对账口径（v1.6 §4.8，不恢复执行、只恢复数据）**：`agent-bridge` 启动时清理遗留孤儿 ACP 进程；`task_run` 残留 `running/queued` 置 `failed(bridge_restart)`；清除会话活跃标记，历史全量从 SQLite 回放，下次发消息按需拉起并 `session/load` 续接。
6. **Hermes 与安全硬约束（v1.6 §4.7 / §11.2 / §12）**：
   - Hermes 锁定 `0.23.1`，每 profile 显式配置：`terminal.home_mode: profile`、关闭原生 `MEMORY.md`、关闭自动 skill 生成、开启 YOLO、启用 OpenViking 插件、`gateway.multiplex_profiles: false`；
   - ACP 握手收紧客户端 fs/terminal 能力；
   - 所有模型/MCP 凭据落 profile `.env`（600），**平台后端与前端永不接触/回显明文**，日志脱敏纳入验收必查项。

---

## 3. 北向接口契约与工程硬规则（前端 ↔ 平台后端 ↔ 桥接层）

> **核心原则**：平台后端与 `agent-bridge` 保持**同构路径与 Schema**（`/api/v1/...`、`/ws/v1/...`）；彻底废除原型期全量 `/api/bootstrap`，改为按页按需请求。

### 3.1 平台后端薄集成抽象与服务间透传

1. **两项薄依赖抽象（实现本地独立开发、合入平台即插即用）**：
   - `get_current_user()`：受 `AUTH_MODE=dev | platform` 控制。`dev` 模式支持固定模拟管理员或自定义测试头；`platform` 模式对接既有平台 Cookie / JWT / 网关鉴权头，统一产出 `user_id`、`role`（`platform_admin` | `agent_admin` | `readonly`）与 `allowed_profiles`。
   - `resolve_deeplink_context(source_type, source_id)`：统一前端深链 URL 规范 `?agent=<profile>&source_type=alert|ticket&source_id=<id>`；`platform` 模式查既有 MySQL 拼装脱敏 Markdown 摘要注入新会话首条上下文，`dev` 模式返回内置模拟上下文。
2. **服务间透传 Header（仅平台后端注入，桥接层强校验）**：`X-Bridge-Token`、`X-User-Id`、`X-User-Role`、`X-Allowed-Profiles`。
3. **双模式切换开关**：`BRIDGE_MODE=mock` 路由到平台后端内置轻量 Mock（供前端无 Runtime 独立开发）；`BRIDGE_MODE=remote` 透明转发至 `BRIDGE_BASE_URL`。
4. **大文件流式透传规范**：文档上传接口（`multipart/form-data`）在平台后端必须采用 `httpx` 流式转发（透传 `request.stream()` 与原始 `Content-Type`，禁止 `await request.body()` 整包读入内存），单文件默认限制 `50MB`（可配置）。

### 3.2 REST 接口分组与作用域约定

| 模块 | 核心接口 | 作用域与底层去向 | 说明 |
| :--- | :--- | :--- | :--- |
| **工作台会话** | `GET /api/v1/agents?enabled=true`<br>`GET/POST /api/v1/conversations`<br>`PATCH /api/v1/conversations/{id}/archive`<br>`GET /api/v1/conversations/{id}/messages?after_seq=0`<br>`GET /api/v1/messages/{id}/tool-output` | SQLite + 进程池状态 | 新建会话接收 `source_type / source_id / initial_context`；工具大结果全文按需拉取 |
| **智能体与 Profile** | `GET/POST /api/v1/profiles`<br>`GET/PATCH/DELETE /api/v1/profiles/{name}`<br>`GET/PUT /api/v1/profiles/{name}/prompts`<br>`POST /api/v1/profiles/{name}/restart` | Dashboard API + SQLite `agent_registry` + 进程池 | 合并视图：配置事实源来自 Dashboard，常驻档位/并发上限/知识库绑定/`shared_skills`/进程在线态（`stopped`/`running`/`pending_recycle`）来自桥接层；写操作统一走 **Git快照 → 写Dashboard → 写审计 → 标记待回收**（非刚需如 `clone` 视 POC B1 决定是否一期提供） |
| **技能库** | `GET /api/v1/skills/shared` & `POST/PUT/DELETE /api/v1/skills/shared/{name}`<br>`GET /api/v1/skills/machine` & `GET/POST/DELETE /api/v1/profiles/{name}/skills`<br>`POST /api/v1/profiles/{name}/skills/sync` | OpenViking (`viking://agent/skills/`) + Dashboard API | 共享技能（OpenViking 标准 frontmatter 在线编辑）与 Profile/机器级技能（Dashboard）分源展示；`sync` 镜像覆盖至 profile 并自动快照+审计 |
| **工具库（MCP & 内置 Tools）** | `GET/POST/PUT/DELETE /api/v1/profiles/{name}/mcp-servers`<br>`POST /api/v1/profiles/{name}/mcp-servers/{id}/test`<br>`POST /api/v1/profiles/{name}/mcp-servers/copy`<br>`GET /api/v1/toolsets/metadata` & `PATCH /api/v1/toolsets/metadata`<br>`GET/PATCH /api/v1/profiles/{name}/toolsets` | **MCP 按 Profile 维度**（Dashboard）；**内置 Tools 元数据全局**（SQLite `tool_metadata`）+ **启停按 Profile** | 不自建全局 MCP 分发状态机，支持快捷复制到其他 Profile；凭据只写不回显；启用高危内置工具时强提示并重点审计（`tools/list` 发现视 POC B1 支持度接入） |
| **知识库与记忆** | `GET/POST/DELETE /api/v1/knowledge-bases`<br>`GET/POST/DELETE /api/v1/knowledge-bases/{kb}/documents`<br>`POST /api/v1/knowledge-bases/{kb}/reindex`<br>`POST /api/v1/knowledge-bases/recall`<br>`GET/DELETE /api/v1/profiles/{name}/memories` | OpenViking 客户端 | 文档上传走流式透传；记忆接口严格按 `user = profile` 查看与清理 OpenViking 长期记忆，**无 `MEMORY.md` 接口** |
| **模型与凭据** | `GET/PUT /api/v1/profiles/{name}/model`<br>`GET /api/v1/providers` & `POST /api/v1/providers/apply` | Dashboard API（按 POC B1 适配） | 若 Hermes 0.23.1 支持全局凭据则全局读写；若按 Profile `.env` 存放，由 `apply` 接收凭据与勾选的目标 `profiles[]` 批量写入 `.env` + 快照；查询只回 `configured` 与脱敏掩码 |
| **单次任务** | `POST /api/v1/tasks`<br>`GET /api/v1/tasks` & `GET /api/v1/tasks/{task_id}`<br>`POST /api/v1/tasks/{task_id}/cancel` | 任务执行器 + SQLite `task_run` | 入参含 `agent`/`input`/`output_schema`/`idempotency_key`/`timeout_sec`；幂等防重，超并发返 `202 + queued + queue_position` |
| **运维、快照与审计** | `GET /api/v1/runtime/processes`<br>`GET /api/v1/snapshots` & `POST /api/v1/snapshots/{id}/rollback`<br>`GET /api/v1/audit/permissions`<br>`GET /api/v1/audit/management` | 进程池 + Git 快照仓库 + SQLite | 支撑 YOLO 模式下全量可追溯审计与一键配置回滚 |

### 3.3 工作台 WebSocket 协议（一期定版：1:1 透传 + `seq` 防丢帧游标）

- **传输形态拍板**：一期采用 **1:1 WS 透传**（前端 `wss://<platform>/ws/v1/conversations/{id}?after_seq=<N>` → 平台后端鉴权与归属校验 → 1:1 双向转发至 `ws://<bridge>/ws/v1/conversations/{id}?after_seq=<N>`），前端协议恒定，未来高并发时仅需替换平台后端与桥接层之间的内部连接为多路复用。
- **断线重连防重/防漏机制**：桥接层为每个 `conversation` 维护单调递增 `seq`（与 SQLite 事件/消息序号一致），每条下行帧必带 `seq`。前端断线重连携带 `?after_seq=<本地最新seq>`，桥接层先按序补发库中 `seq > after_seq` 的已落库事件，再无缝切入当前活跃回合的实时流。
- **上行帧（前端 → 桥接层）**：
  - `{"type": "send_message", "text": "..."}`
  - `{"type": "cancel"}`（映射 ACP `session/cancel`）
  - `{"type": "ping"}`
- **下行帧（桥接层 → 前端，按 §5.2 基础集）**：
  - `{"seq": 101, "type": "status", "state": "agent_starting" | "ready" | "interrupted", "message": "..."}`
  - `{"seq": 102, "type": "text_delta", "message_id": "...", "delta": "..."}`
  - `{"seq": 103, "type": "tool_call_start", "message_id": "...", "call_id": "...", "tool_name": "...", "args_summary": "..."}`
  - `{"seq": 104, "type": "tool_call_end", "message_id": "...", "call_id": "...", "status": "ok" | "error", "result_summary": "...", "has_full_output": true}`
  - `{"seq": 105, "type": "turn_end", "message_id": "..."}`
  - `{"seq": 106, "type": "error", "code": "...", "message": "..."}`
  - *注：ACP 的 `thought / plan / diff` 全量落 SQLite 默认不推；`request_permission` 由 YOLO 静默放行并写 `permission_log`，永不下发前端。*

### 3.4 统一错误码与拥塞降级策略

- **统一 REST 错误结构**：`{"code": "<ERROR_ENUM>", "message": "<人类可读说明>", "detail": {}}`
- **6 个锁定核心错误码**：
  1. `AGENT_UNAVAILABLE`（ACP 进程拉起失败或 Profile 停用）
  2. `COLD_START_TIMEOUT`（进程拉起 + initialize 握手超过 30s）
  3. `EXECUTION_TIMEOUT`（对话或单次任务超过总超时，含排队时间）
  4. `EXECUTION_FAILED`（运行时异常或工具执行致命错误）
  5. `SCHEMA_PARSE_FAILED`（单次任务最终输出不符合约定 `output_schema`）
  6. `POOL_EXHAUSTED`（进程池满载且无空闲进程可 LRU 淘汰）
- **拥塞降级约定**：
  - **工作台遇进程池满载（6 个全活跃）**：桥接层快速失败返回 `503 POOL_EXHAUSTED`（附当前在线 Agent 列表），前端明确提示“当前活跃智能体已达上限，请稍后再试”，不无限挂起。
  - **单次任务遇单 Agent 并发上限（4 个）**：返回 `202 Accepted` + `status: queued` + `queue_position`，调试页显示排队位次并自动轮询；**排队耗时计入总超时**，超时直接标记 `timeout` 移出队列。

---

## 4. 前端逐页裁剪与改造清单（基于现有 Vue 3.5 + TinyRobot）

| 页面/模块 | 保留内容 | 裁剪项（删除） | 新增/改造项 |
| :--- | :--- | :--- | :--- |
| **通信层 (`src/api/`)** | TypeScript 类型体系 | 删除全量 `/api/bootstrap` 与审批 API | 拆分为按域 REST 模块 + 新增 `wsClient.ts`（带 `after_seq` 重连回放与续订、统一错误码提示） |
| **对话工作台 (`ChatWorkspace.vue`)** | TinyRobot (`TrHistory`/`TrBubble`/`TrSender`/`TrPrompts`)、极简输入区、工具折叠卡 | **删除高危审批卡片**；移除轻量智能体/多实例标识 | 接 WS 基础事件流；工具卡按需拉全文；冷启动“agent 启动中”态自动续发；新增**停止生成**、**会话归档**、URL Query **告警/工单深链进入**、`POOL_EXHAUSTED` 友好提示 |
| **智能体页 (`AgentsView.vue`)** | 卡片管理、配置能力抽屉、`AGENTS.md`/`SOUL.md`、默认工具勾选 | **彻底移除“轻量智能体”创建与编辑**；移除多实例选择 | 收口为 `1 Agent = 1 Profile`；展示 **ACP 在线态、常驻/按需档位、任务并发上限**；共享技能复选框 + **手动同步**；保存后提示“会话排空生效”并提供**“立即重启生效”**（活跃会话二次确认）；高危工具勾选强警告 |
| **技能库 (`SkillsLibrary.vue`)** | 列表(默认)/卡片切换、分类分组、点击弹详情抽屉 | 移除“平台本地自建”旧口径 | 明确区分 **共享技能（OpenViking，标准 frontmatter 在线编辑）** 与 **Profile/机器级技能（Dashboard）**；标注“同步即覆盖 Profile 本地修改”纪律 |
| **工具库 (`ToolsMcpView.vue`)** | 列表/卡片、分类分组、默认工具标签 | 移除静态 Mock | 顶部增加 **Profile 切换器**管理该 Profile 的 MCP（增删改、只写不回显凭据、连通性测试、**复制到其他 Profile**）；内置 Tools 全局维护**风险分级与默认工具标签** |
| **知识库与记忆 (`KnowledgeMemory.vue`)** | OpenViking 知识库文档管理、检索召回调试、按 Agent 切换 | **删除 Hermes 原生 `MEMORY.md` 编辑**；`AGENTS.md`/`SOUL.md` 归入智能体页 | 知识库对接真实流式上传（≤50MB）/解析索引状态/删除/重索引；记忆 Tab 改为 **OpenViking per-agent 长期记忆查看与清理**（注明岗位共享语义） |
| **模型与运维 (`ModelsConfig.vue`)** | 提供商与模型管理 | 移除“多 Hermes 实例配置” | 凭据只写不回显（支持勾选目标 Profiles 批量下发）；“实例”Tab 升级为 **Runtime 运维中心**（ACP 进程池实时状态、Git 快照列表与一键回滚、`permission_log` + `mgmt_audit` 审计查询） |
| **单次任务调试（新增轻量入口）** | — | — | 选 Agent、填任务文本/Schema/幂等键/超时 → 提交 → 轮询（含 `queued` 排队位次）→ 取消/查看结构化 JSON 与错误码分类 |

---

## 5. 分阶段实施计划与验收门禁

### 阶段 0：分批 POC 验证与契约骨架对齐（1–2 周，准入门槛）
- **Runtime 侧分两批跑 §14 必过项（★）**：
  - **第 1 周（锁接口）**：跑通 **A1–A4、A7（ACP 握手/事件/YOLO/多进程池/并发）** + **B1（Dashboard 逐项对位表）**。B1 缺口项坚持“仅自写补齐强刚需，非刚需一期裁剪”。
  - **第 2 周（锁知识与资源）**：跑通 **C1–C4、C6（OpenViking 自动召回/隔离/中文检索/内网模型/`SKILL.md` 保真）** + **D1–D2（单次任务）** + **A5、E1–E3（冷启动/内存峰值/SQLite WAL 并发）**。
- **平台侧并行启动（零阻塞）**：将当前 `backend/` 重构为极简平台后端骨架（含 `AUTH_MODE=dev|platform`、`BRIDGE_MODE=mock|remote`、按域路由与 WS 1:1 透传）；前端先按第 4 节裁剪轻量智能体与审批交互、拆掉 `/api/bootstrap` 并按新契约跑通 Mock 联调。

### 阶段 1：Runtime 容器骨架 + 工作台 WS 全链路打通（3–4 周）
- **Runtime 容器**：完成容器镜像（PID 1 托管 + 3 个本地块存储卷 + 按 E1/E2 设定 cgroup 内存限额）；落地 `agent-bridge` 的 SQLite（SQLAlchemy）、ACP 进程池、会话路由、事件落库与 `seq` 翻译、YOLO 放行、启动对账（§4.8），并在**回合前后预留 OpenViking 异步 Hook**（C1 不通过时零返工切 §7.5 预案）。
- **平台后端 + 前端**：切 `BRIDGE_MODE=remote`，完成 `ChatWorkspace.vue` WS 流式对接、`after_seq` 断线回放、停止生成、工具全文按需拉取、深链进入与满载降级提示。
- **验收**：上线首批 3 个定版 Agent（事件研判助手[常驻]、安全产品维护助手[按需]、业务咨询助手[按需]）；多分析师并发无串话；`permission_log` 与 `message` 全量可查；重启 Runtime 容器验证“不恢复执行、只恢复数据”。

### 阶段 2：配置管理闭环与运维治理（约 2 周）
- **桥接层**：落地 `DashboardProxy`（含 B1 刚需缺口补齐）、Git 快照与一键回滚、写 `mgmt_audit`、变更后通知进程池待回收、工具风险元数据表。
- **前端**：将 `AgentsView`、`SkillsLibrary`（Dashboard 部分）、`ToolsMcpView`、`ModelsConfig`（凭据下发 + Runtime 运维/快照/审计）全部切换真实接口。
- **验收**：全量覆盖 §6.1 刚需操作；API Key / MCP 凭据写入后页面与接口零明文回显；完整演练一次“改配置 → 自动快照 → 立即重启生效 → 快照回滚”。

### 阶段 3：知识库、共享技能镜像与记忆运营（约 1–2 周）
- **OpenViking 独立容器 + 桥接层**：落地 `OpenVikingClient`（知识库文档管线、检索测试、per-agent 记忆查看清理、`viking://agent/skills/` 镜像同步到 profile）；若阶段 0 C1 触发降级，在此阶段填入预留 Hook。
- **平台后端 + 前端**：联调流式大文件上传、`KnowledgeMemory.vue` 与 `SkillsLibrary.vue`（共享技能在线编辑 + 手动同步）。
- **验收**：非开发人员独立完成文档上传→索引→检索测试；共享技能修改并同步至 Profile 生效；验证两 Agent 记忆隔离与同 Agent 跨分析师共享。

### 阶段 4：单次任务执行器与调试入口打通（2–3 天）
- **桥接层**：完成 `TaskExecutor`（临时 ACP 会话、幂等防重、并发上限 4 + `queue_position`、总超时含排队、结构化 JSON 解析与 6 类错误码落库）。
- **前端**：上线轻量“单次任务调试”入口。
- **验收**：以“事件研判助手”验证提交→结构化 JSON 回传、同幂等键防重、排队状态、超时与取消各一次通过；将 §14 契约项固化为自动化回归测试集作为后续升级门禁。
