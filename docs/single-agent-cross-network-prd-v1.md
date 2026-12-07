# Hermes Single-Agent 跨网单次任务与独立节点规格说明（PRD v1.0）

> **文档状态**：已落地参考实现（Demo 原型 + 生产复刻规格）  
> **适用基线**：Hermes `v0.23.1` / `agent-client-protocol==1.1.0` / Python 3.14 / FastAPI  
> **代码目录**：`single-agent/`（独立部署单元）+ `bridge/mcp_gateway.py` & `bridge/local_mcp_gateway.py`（主平台 MCP Gateway 跨网接入）

---

## 1. 背景与定位

在真实安全运营环境中，主平台（内网 SOC）与外网、DMZ、云上 VPC、分支机构之间存在严格网络隔离，仅允许通过**企业跨网 HTTP 网关**放通受控短连接 HTTP 接口。  
为避免与主平台执行栈分裂并降低长期维护成本，`single-agent` 采用与主平台一致的 **`hermes --yolo acp` + `agent-client-protocol`** 技术栈，实现可独立打包部署、单主 Profile 常驻、零额外 UI 包装（直接复用原生 Hermes Dashboard）的跨网单兵智能体节点。

---

## 2. 核心架构与双面隔离

### 2.1 网络与端口拓扑
- **跨网任务面（`SINGLE_AGENT_PORT=19200`）**：极薄 FastAPI 服务，仅向跨网 HTTP 网关放通。强制 Bearer Token + 可选 HMAC-SHA256（时间戳 + Nonce 防重放）鉴权、请求幂等、出境敏感信息脱敏与响应体大小上限控制（默认 512KB）。
- **本地管理面（`HERMES_DASHBOARD_PORT=9119`）**：原生 `hermes serve` Dashboard WebUI，默认绑定 `127.0.0.1` 仅允许隔离网本机/堡垒机访问，负责本地 10+ 个 Profile 的维护、调试与配置，**禁止跨网暴露**。

### 2.2 单主 Profile 运行与锁定
- 物理目录沿用原生 `$HERMES_HOME/profiles/<name>/`（`default` 支持映射至 `$HERMES_HOME` 根目录）。
- 运行时仅依据 `ACTIVE_PROFILE` 启动并常驻 **1 个** `hermes --yolo acp` 子进程；
- 跨网接口默认严格锁定 `ACTIVE_PROFILE`：若请求体显式指定其他 Profile 名称，直接拒绝返回 `403 FORBIDDEN`。

---

## 3. 跨网 HTTP 接口契约（`:19200`）

| 能力域 | 方法与路径 | 说明 |
|---|---|---|
| **探活与声明** | `GET /healthz`、`GET /v1/agent/card` | 返回节点状态、`active_profile`、`knowledge_backend`、并发水位与工具/技能计数 |
| **任务提交** | `POST /v1/runs` | 支持 `Idempotency-Key` 幂等去重、`session_key` 会话关联、`context`、`output_schema` JSON Schema 校验、`memory_mode`（`read_only`/`read_write`/`none`）与 `wait_sec`（`0..25s` 混合等待，未完即返 `202 Accepted` 避免网关 `504`） |
| **任务查询与控制** | `GET /v1/runs`、`GET /v1/runs/{run_id}?after_seq=N`、`POST /v1/runs/{run_id}/cancel` | 支持 `seq` 单调增量事件游标轮询（纯 HTTP 替代跨网 WS）与 ACP 协作取消（`session/cancel`） |
| **会话管理** | `GET /v1/sessions`、`GET /v1/sessions/{session_key}` | 只读查询跨网会话清单与历史回合执行记录 |
| **工具查询** | `GET /v1/tools` | 读取 `ACTIVE_PROFILE` 内置工具组与本地 `mcp_servers.json`（严格剥离 `.env`、环境变量与 HTTP Header 凭据） |
| **技能查询** | `GET /v1/skills`、`GET /v1/skills/{skill_name}` | 扫描 `ACTIVE_PROFILE/skills/` 下各 `SKILL.md`（带 Slug 与路径穿越防护） |
| **知识库查询** | `GET /v1/knowledge/index`、`POST /v1/knowledge/search`、`GET /v1/knowledge/doc?ref=` | 统一后端无关的知识库导航、检索与全文读取契约 |

---

## 4. 知识库双模式（默认 `llm-wiki` / 可选 `OpenViking`）

通过 `KNOWLEDGE_BACKEND=llm-wiki | openviking` 切换，`KnowledgeAdapter` 对外接口完全一致：

1. **默认模式 `llm-wiki`**：
   - 目录位于 `<profile_dir>/wiki/`（含 `SCHEMA.md`、`index.md`、`log.md`、`raw/`、`entities/`、`runbooks/`、`cases/`）。
   - **读路径**：本地 SQLite FTS5 全文索引（按文件 `mtime_ns` 增量同步），跨网检索毫秒级返回且**零 LLM Token 消耗**。
   - **写路径**：任务执行期间仅做只读检索；仅当 `memory_mode=read_write` 且任务成功时，投递后台单线程异步队列加锁写入 `raw/<run_id>.md` 并追加 `log.md`/`index.md`，消除并发写冲突与延迟抖动。
2. **可选模式 `openviking`**：
   - 启用 `docker-compose.*.yml` 中的 `--profile openviking` 并配置 `OPENVIKING_URL`，通过 `X-OpenViking-User=<ACTIVE_PROFILE>` 调用 `/api/v1/fs/ls`、`/api/v1/search/find` 与 `/api/v1/content/read`。

---

## 5. 主平台 MCP Gateway 跨网接入

主平台与平台智能体不直连跨网节点，统一经由 `MCP Gateway` 调用（命名规范 `out-net/agent/*`）：

- **给平台智能体用（高阶聚合）**：`out-net/agent/run_task`（MCP Gateway 内部执行 `POST /v1/runs` + 短间隔轮询 `GET /v1/runs/{id}`，超时返 `still_running + run_id`）
- **给平台编排/剧本用（原子异步）**：`out-net/agent/submit_task`、`out-net/agent/get_task`、`out-net/agent/list_runs`、`out-net/agent/cancel_task`
- **零推理直查工具**：`out-net/agent/list_tools`、`out-net/agent/list_skills`、`out-net/agent/search_knowledge`、`out-net/agent/get_knowledge_doc`

---

## 6. 生产环境部署改造清单

1. **跨网传输安全**：跨网 HTTP 网关启用 mTLS 双向认证，同时开启 `SINGLE_AGENT_TOKEN` 与 `SINGLE_AGENT_HMAC_SECRET`（60s 防重放窗口）。
2. **工具权限收敛**：在隔离区 Profile `config.yaml` 中明确 `disabled_tools`，高危写操作工具保持显式白名单隔离。
3. **Wiki 版本治理**：对 `<profile_dir>/wiki/` 挂载定时 Git 快照备份，便于人工审计与一键回滚。
4. **可观测接入**：将 `:19200` 审计表 `runs` 与跨网网关 `X-Trace-Id` 接入区域日志采集器，实现跨网调用全链路闭环。
