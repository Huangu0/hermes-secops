# Hermes SecOps v1.2 精简功能验证地图（Feature Map）

> 风险驱动的最小验证地图：不追求所有模块全层覆盖，而是按代码变更范围精准选择受影响的验证层。

## 1. 核心能力域与映射表

| 域 ID (`--group`) | 核心能力 | 关联源码路径 | 风险等级 | 必跑层级 | 清理对象（`vrf-` 前缀） |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `preview` | 前端入口、Vite 代理与 Preview 零 400 | `server.ts`, `vite.config.ts`, `index.html`, `src/main.ts`, `src/App.vue`, `src/api/` | 中高 | `L0, L1, L3` | 无持久化数据 |
| `auth` | 身份信息、RBAC 越权拦截与 Bridge 令牌鉴权 | `backend/main.py`, `backend/auth.py`, `backend/errors.py`, `bridge/main.py` | 高 | `L1, L3` | 无持久化数据 |
| `profile` | Agent=Profile 生命周期、ACP 进程池、密钥与 Git 快照 | `bridge/process_pool.py`, `bridge/storage.py`, `src/components/AgentsView.vue`, `src/components/OpsCenterView.vue` | 高 | `L0, L1, L3, L4-lite` | `vrf-prof-*` 临时 Profile、临时 MCP/变更 |
| `chat` | 对话创建、WS 1:1 透传真实 ACP 与 `after_seq` 补帧 | `bridge/main.py`, `bridge/acp_client.py`, `src/components/ChatWorkspace.vue` | 高 | `L0, L1, L3, L4-lite` | `vrf-*` 临时会话（归档或清理） |
| `task` | 单次任务幂等去重、结构化 Schema 校验、超时与取消 | `bridge/main.py`, `bridge/fake_openai_server.py`, `bridge/fake_acp_server.py`, `src/components/TaskDebugView.vue` | 高 | `L0, L1, L4-lite` | `vrf-idem-*` 临时任务记录 |
| `kb-skill` | OpenViking 知识库上传/召回、长期记忆、共享技能同步与 MCP | `bridge/storage.py`, `src/components/KnowledgeView.vue`, `src/components/SkillsLibrary.vue`, `src/components/ToolsView.vue` | 中 | `L0, L1` | `vrf-skill-*`、临时文档（严禁破坏 3 个默认 seed KB） |

---

## 2. 风险分层验证契约（精简版）

| 层级 | 目标 | 触发条件 | 执行命令 | 证据形式 | 失败归类 | 清理要求 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **L0 静态与构建** | 拦截 TS/Vue 类型错误与打包回归 | 任意前端/代理代码改动 | `python3 scripts/verify.py run --layer L0` | `lint.log`, `build.log` | `product_bug` | 无 |
| **L1 集成与契约** | 验证 API/WS/RBAC/真实 ACP 端到端契约（支持按 `--group` 局部重跑） | 后端、Bridge、前端 API 或页面改动 | `python3 scripts/verify.py run --layer L1 [--group <域>]` | `l1_e2e.json`（34 用例或子集） | `product_bug` / `env_issue` | 结束后执行 `cleanup` 清除 `vrf-*` 残留 |
| **L3 运行时证据** | 校验 4 端口健康、真实 `hermes-venv`、`.pydeps` 0 软链、ACP PID/RSS | 启动后、环境变动或合并前 | `python3 scripts/verify.py doctor` | `doctor.json`（已脱敏） | `env_issue` / `product_bug` | 无 |
| **L4-lite 高风险边界** | 轻量状态机与边界单测（ACP 进程池驱逐/`503`/`pending_recycle`、Schema 解析、`seq` 补帧） | 修改 `process_pool.py` / `storage.py` / 任务或 WS 逻辑 | `python3 scripts/verify.py run --layer L4` | `l4_boundaries.json`（含验证假设） | `product_bug` | 纯内存与临时目录自动销毁 |
| **L5 维护回归** | 根据 `git diff` 识别受影响域、推荐重跑层级与地图同步提醒 | 每次代码提交/修改后 | `python3 scripts/verify.py check-diff` | `diff_plan.json` + 终端摘要 | `map_drift` | 无 |
