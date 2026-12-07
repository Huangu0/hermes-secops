# Hermes Single-Agent（跨网独立执行节点）

独立可部署的 Hermes 单兵智能体单元，运行在隔离网（外网 `out-net` / `dmz` / `cloud` / `branch`），通过统一 **ACP (`hermes --yolo acp`)** 执行跨网单次任务，并通过原生 **Hermes Dashboard (`hermes serve`)** 提供隔离网内完整的管理 WebUI。

## 目录结构与设计要点

- **完全独立**：`single-agent/` 无主平台代码依赖，可直接复制目录独立构建与部署。
- **双面端口隔离**：
  - **跨网任务面 `:19200`**：仅向企业跨网 HTTP 网关放通短连接接口（`POST /v1/runs`、`GET /v1/runs`、`GET /v1/runs/{id}?after_seq=`、`POST /v1/runs/{id}/cancel`、`GET /v1/sessions`、`GET /v1/tools`、`GET /v1/skills`、`GET|POST /v1/knowledge/*`）。
  - **本地管理面 `:9119`**：原生 `hermes serve` Dashboard WebUI，默认绑定 `127.0.0.1`，仅供隔离网运维或堡垒机管理本地 10+ 个 Profile。
- **单主 Profile 锁定**：本地 `$HERMES_HOME/profiles/` 可存放多个 Profile，但运行时仅预热并锁定 `ACTIVE_PROFILE`（显式指定其他 Profile 跨网调用直接返回 `403 FORBIDDEN`）。
- **知识库双模式**：
  - 默认 `KNOWLEDGE_BACKEND=llm-wiki`：纯本地 Markdown + SQLite FTS5 毫秒级检索 + 异步串行写回队列（零外部容器、零 Embedding 依赖）。
  - 可选 `KNOWLEDGE_BACKEND=openviking`：挂载 `--profile openviking` 容器与 `OPENVIKING_URL=http://openviking:1933`，对外契约完全一致。

## 快速启动

```bash
cd single-agent
cp .env.example .env
# 编辑 .env 设置 SINGLE_AGENT_TOKEN、HERMES_DASHBOARD_SESSION_TOKEN、ACTIVE_PROFILE 与模型凭据

# 默认启动（llm-wiki 知识库）
docker compose --env-file .env -f docker-compose.amd64.yml up -d --build

# 如需启用 OpenViking（可选）
KNOWLEDGE_BACKEND=openviking OPENVIKING_URL=http://openviking:1933 \
  docker compose --env-file .env -f docker-compose.amd64.yml --profile openviking up -d --build
```

## 跨网 HTTP 网关放通清单

跨网网关仅需放通 `single-agent:19200` 的以下短连接 HTTP 路由（单次请求耗时 < 25s，支持幂等重试与可选 HMAC-SHA256 防重放）：

- `GET /healthz`
- `GET /v1/agent/card`
- `POST /v1/runs`（支持 `Idempotency-Key`、`wait_sec` 混合短等待，超时返 `202`）
- `GET /v1/runs`、`GET /v1/runs/{run_id}?after_seq=N`、`POST /v1/runs/{run_id}/cancel`
- `GET /v1/sessions`、`GET /v1/sessions/{session_key}`
- `GET /v1/tools`
- `GET /v1/skills`、`GET /v1/skills/{skill_name}`
- `GET /v1/knowledge/index`、`POST /v1/knowledge/search`、`GET /v1/knowledge/doc`
