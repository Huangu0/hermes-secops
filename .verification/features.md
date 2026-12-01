# Hermes SecOps v1.2 功能验证地图（Feature Map）

> 风险驱动的可持续验证地图：按代码变更精准定位受影响域与必跑层，并保证功能路径、边界测试与容器基线持续对齐。完整执行规范见 [`.verification/SKILL.md`](.verification/SKILL.md)。

## 1. 核心能力域与映射表（9 大域）

| 域 ID (`--group`) | 核心能力 | 关联源码路径 | 风险等级 | 必跑层级 | 清理对象（`vrf-` 前缀） |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `preview` | 前端入口、Vite 代理、Preview Host 放行、全页面零 400 与样式基线 | `server.ts`, `vite.config.ts`, `index.html`, `package.json`, `.nvmrc`, `src/main.ts`, `src/App.vue`, `src/types.ts`, `src/env.d.ts`, `src/index.css`, `src/api/`, `src/components/RichText.vue` | 中高 | `L0, L1, L3` | 无持久化数据 |
| `auth` | 身份信息、RBAC 越权拦截（`platform_admin`/`agent_admin`/`readonly`）与 Bridge 令牌鉴权 | `backend/main.py`, `backend/platform_deps.py`, `backend/errors.py`, `backend/config.py`, `backend/remote_bridge.py`, `backend/mock_bridge.py`, `bridge/main.py` | 高 | `L1, L3` | 无持久化数据 |
| `profile` | Agent=Profile 生命周期、内置预设模板派生/已有克隆与原生 Hermes Profile 扫描纳管（`GET /api/v1/profiles/sources`、不复制密钥、独立记忆空间）、停用拦截、ACP 进程池、模型只写 `.env` 凭据、Runtime 状态与 Git 快照回滚 | `backend/main.py`, `backend/mock_bridge.py`, `bridge/main.py`, `bridge/process_pool.py`, `bridge/storage.py`, `bridge/config.py`, `src/components/AgentsView.vue`, `src/components/ModelsConfig.vue` | 高 | `L0, L1, L3, L4-lite` | `vrf-prof-*` 临时 Profile、临时变更 |
| `chat` | 对话创建与深链、WS 1:1 透传真实 ACP、`after_seq` 补帧、多轮上下文裁剪、工具全量输出与方案导出 | `backend/main.py`, `backend/mock_bridge.py`, `bridge/main.py`, `bridge/acp_client.py`, `bridge/storage.py`, `bridge/openviking_client.py`, `bridge/openviking_mcp.py`, `src/components/ChatWorkspace.vue`, `src/components/PlanExportModal.vue`, `src/services/googleDrive.ts`, `src/data/integrationPlanV12.ts` | 高 | `L0, L1, L3, L4-lite` | `vrf-*` 临时会话（归档或清理） |
| `floating-assistant` | TinyRobot 悬浮助手（`TrContainer`/`TrBubble`/`TrPrompts`/`TrSuggestionPills`/`TrSender`）、关联当前「对话」双向同步、自研页面正文/表单/划词上下文抓取与折叠展示 | `src/components/FloatingAssistant.vue`, `src/components/MessageContent.vue`, `src/stores/chatSessionStore.ts`, `src/services/pageContext.ts` | 中高 | `L0, L1, L4-lite` | `vrf-*` 临时会话（归档或清理） |
| `swarms` | 多智能体协作任务中心（Hermes 原生 `kanban dispatch` + 按需 Gateway）、协作任务模板（内置/自定义模板 CRUD、新建抽屉套用/另存、对话工作台顶部按钮与 `/` 斜杠指令按模板发起）、交互式多智能体 DAG 拓扑画布（四阶段分层锚点、`parent_of`/`blocks`/`retry_of` 动态流向贝塞尔连线、汇总节点重试演进链、关联链路高亮与右侧四标签联动节点详情面板）、全用户一致调用已有 Profile、`platform_toolsets.cli` 与 MCP 继承、严格取消/双路径重试、结构化验收、父任务延续与终态归档还原 | `backend/main.py`, `backend/mock_bridge.py`, `bridge/main.py`, `bridge/swarm_service.py`, `bridge/storage.py`, `bridge/config.py`, `bridge/fake_openai_server.py`, `src/api/endpoints.ts`, `src/components/swarms/` | 高 | `L0, L1, L3, L4-lite` | `vrf-msn-*` 临时看板目录、`swarm_index` 记录与 `vrf-tpl-*` 自定义任务模板 |
| `task` | 单次任务幂等去重、结构化 Schema 校验、超时取消、任务列表查询与停用拒绝 | `backend/main.py`, `backend/mock_bridge.py`, `bridge/main.py`, `bridge/fake_openai_server.py`, `bridge/fake_acp_server.py`, `src/components/TaskDebugView.vue` | 高 | `L0, L1, L4-lite` | `vrf-idem-*` / `vrf-ui-*` 临时任务记录 |
| `kb-skill` | OpenViking `trusted` 模式网关 `X-API-Key` + 按 Profile 身份隔离（不写入 Profile `.env`）、默认种子文档与 `viking://agent/skills` 启动同步、跨容器上传与 L0/L1/L2 渐进式 MCP 检索、跨 KB 越权隔离、长期记忆 Hook/删除及 Per-Profile MCP | `backend/main.py`, `backend/mock_bridge.py`, `bridge/main.py`, `bridge/storage.py`, `bridge/openviking_client.py`, `bridge/openviking_mcp.py`, `src/components/KnowledgeMemory.vue`, `src/components/SkillsLibrary.vue`, `src/components/ToolsMcpView.vue` | 中高 | `L0, L1, L4-lite` | `vrf-skill-*`、`vrf-kb-*`、`vrf-*` 临时文档（严禁破坏 3 个默认 seed KB/Profile） |
| `deploy` | 三容器拓扑（`secops`/`agent-runtime`/`openviking` 内网 `expose`）、官方 `hermes-agent:v0.23.1` 容器基座与本地精简 Dev 红线、AMD64/ARM64 Compose 严格同步、`Makefile` 与环境变量模板 | `Makefile`, `docker-compose.amd64.yml`, `docker-compose.arm64.yml`, `docker/`, `backend/requirements.txt`, `.env.example`, `.env.docker.example`, `.dockerignore`, `scripts/fetch_slim_hermes.sh` | 高 | `L3, L4-lite` | 无持久化数据 |

---

## 2. 风险分层验证契约

| 层级 | 目标 | 触发条件 | 执行命令 | 证据形式 | 失败归类 | 清理要求 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **L0 静态与构建** | 拦截 TS/Vue 类型错误与打包回归 | 任意前端/代理代码改动 | `.venv/bin/python scripts/verify.py run --layer L0` | `l0_lint.log`, `l0_build.log` | `product_bug` | 无 |
| **L1 集成与契约** | 验证 API/WS/RBAC/Profile 内置预设派生与原生纳管/真实 ACP/OpenViking/原生 Kanban Swarm（含任务模板与交互式 DAG 拓扑画布）/悬浮助手端到端契约（支持按 `--group` 局部重跑） | 后端、Bridge、前端 API 或页面改动 | `.venv/bin/python scripts/verify.py run --layer L1 [--group <域>]` | `l1_e2e.json`（48 用例或子集） | `product_bug` / `env_issue` | 结束后执行 `cleanup` 清除 `vrf-*` 残留 |
| **L3 运行时证据** | 校验 4 端口健康、在线 `Python 3.14` / `Hermes 0.23.1` / `OpenViking 0.5.6.2` 版本、真实 `hermes-venv`、`.pydeps` 0 软链、ACP PID/RSS 与 OpenViking 状态 | 启动后、环境变动或合并前 | `.venv/bin/python scripts/verify.py doctor` | `doctor.json`（已脱敏） | `env_issue` / `product_bug` | 无 |
| **L4-lite 高风险边界** | 21 项轻量状态机与边界单测（ACP 进程池驱逐/`503`/`pending_recycle`、Schema 解析、`seq` 补帧、OpenViking 远端协议/严格模式/降级、外接 MCP Bearer 与多轮裁剪、种子/秘钥隔离、双平台 Compose 与四版本锁定基线、Hermes ACP 只读工具集、生产网关鉴权与工具全文归属、真实告警深链 API 解析、Swarm 原生 CLI Profile 权限继承/MCP 与单入口调度、Synthesizer Schema 校验与路径/URL 防护、终态归档还原守卫、Swarm 幂等/派发锁/父任务预填与 503/409/404 守卫、TinyRobot 悬浮助手契约与页面上下文 DOM/划词提取/往返解析边界、Swarm 协作任务模板存储守卫与交互式 DAG 拓扑画布/四标签联动详情面板契约、Profile 内置预设/原生目录发现与路径隔离/零密钥复制/本地技能安全导入边界） | 修改 `process_pool.py` / `storage.py` / `swarm_service.py` / `openviking_*` / `acp_client.py` / `platform_deps.py` / `AgentsView.vue` / `FloatingAssistant.vue` / `pageContext.ts` / `chatSessionStore.ts` / `src/components/swarms/` / 容器与版本配置 | `.venv/bin/python scripts/verify.py run --layer L4` | `l4_boundaries.json`（含验证假设） | `product_bug` | 纯内存与临时目录自动销毁 |
| **L5 维护回归** | 根据 `git diff` 或 `--files` 识别受影响域、推荐重跑层级与地图漂移提醒 | 每次代码提交/修改后 | `.venv/bin/python scripts/verify.py check-diff` | `diff_plan.json` + 终端摘要 | `map_drift` | 无 |
