# Hermes SecOps v1.2 部署文档

本文档涵盖 **三容器标准部署（AMD64 / ARM64）** 与 **本地无容器开发部署** 的完整操作、配置参数、持久化方案与排障说明。

---

## 1. 容器化三服务拓扑

| 容器名 (`container_name`) | 组成内容 | 构建方式 / 镜像 | 端口 | 持久化卷 |
| :--- | :--- | :--- | :--- | :--- |
| **`secops`** | 平台前端（Vue 3.5 + Express）+ 平台后端（FastAPI `127.0.0.1:18080`） | `docker/secops/Dockerfile` | `3000`（对外暴露） | 无状态 |
| **`agent-runtime`** | 独立桥接层（`bridge/`）+ 精简 `hermes-agent`（`--yolo acp`） | `docker/agent-runtime/Dockerfile` | `19000`（仅容器内网） | `agent-runtime-data:/data/bridge` |
| **`openviking`** | 独立 OpenViking 服务（知识库 / 长期记忆 / 共享技能） | `${OPENVIKING_IMAGE}` | `1933` | `openviking-data:/app/.openviking` |

调用链路与安全隔离：
- 外部流量仅访问 **`secops:3000`**；
- **`secops`** 内部 Express 将 `/api/*` 与 `/ws/*` 转发给同容器内的 FastAPI（`127.0.0.1:18080`），完成鉴权与 RBAC 后携带 `X-Bridge-Token` 请求内网 **`agent-runtime:19000`**；
- **`agent-runtime`** 内使用 `tini`（`init: true`）作为 PID 1 托管并回收 `hermes --yolo acp` 子进程，连接独立容器 **`openviking:1933`**（通过 `OPENVIKING_URL` 注入）。

---

## 2. AMD64 与 ARM64 平台配置一致性

| 配置文件 | 目标平台 | 适用场景 | 差异说明 |
| :--- | :--- | :--- | :--- |
| `docker-compose.arm64.yml` | `linux/arm64` | **ARM64 开发环境**（如 Apple Silicon / ARM 开发机） | 除 `platform` 与 `build.platforms` 外，其余配置与 AMD64 完全一致 |
| `docker-compose.amd64.yml` | `linux/amd64` | **AMD64 生产 / 服务器部署**（x86_64） | 除 `platform` 与 `build.platforms` 外，其余配置与 ARM64 完全一致 |

校验两份配置严格一致（仅平台字段不同）：

```bash
diff -u docker-compose.amd64.yml docker-compose.arm64.yml
```

---

## 3. 容器化部署步骤

### 3.1 准备环境变量

```bash
cp .env.docker.example .env.docker
```

核心配置项说明（`.env.docker`）：

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `SECOPS_PORT` | `3000` | 宿主机对外访问端口 |
| `OPENVIKING_PORT` | `1933` | OpenViking 宿主机映射端口 |
| `BRIDGE_SERVICE_TOKEN` | `REPLACE_WITH_INTERNAL_BRIDGE_TOKEN` | `secops` 与 `agent-runtime` 间鉴权令牌，**生产务必替换为高强度随机串** |
| `AUTH_MODE` | `dev` | `dev`（本地开发模拟用户）或 `platform`（接入企业 SSO/JWT 请求头） |
| `MAX_UPLOAD_MB` | `50` | 知识库文档流式上传上限（MB） |
| `ACP_COMMAND` | `/opt/hermes-venv/bin/hermes --yolo acp` | 容器内预装的精简 Hermes ACP 启动命令（参数顺序固定） |
| `MAX_ACP_PROCESSES` | `6` | 最大并发 ACP 子进程数，超限自动 LRU 驱逐空闲 `on_demand` 或返回 `503 POOL_EXHAUSTED` |
| `OPENAI_BASE_URL` | 空 | 上游 OpenAI 兼容模型网关地址；留空且 `ENABLE_FAKE_LLM=true` 时自动启用内置零成本 Fake LLM |
| `OPENAI_API_KEY` | 空 | 上游模型网关凭据（生产配置真实 Key） |
| `ENABLE_FAKE_LLM` | `true` | ARM 开发/离线联调设为 `true`；生产对接真实网关建议设为 `false` |
| `OPENVIKING_IMAGE` | `ghcr.io/volcengine/openviking:latest` | 国内环境可改为 `openviking-cn-beijing.cr.volces.com/volcengine/openviking:latest` |

### 3.2 构建与启动

```bash
# ARM64 开发环境
docker compose --env-file .env.docker -f docker-compose.arm64.yml up -d --build

# AMD64 环境
docker compose --env-file .env.docker -f docker-compose.amd64.yml up -d --build
```

### 3.3 启动后验证与健康检查

```bash
# 查看三容器健康状态（均应为 healthy）
docker compose -f docker-compose.arm64.yml ps

# 1. 平台前后端（secops）
curl -sf http://127.0.0.1:3000/api/health

# 2. OpenViking（openviking）
curl -sf http://127.0.0.1:1933/health

# 3. 桥接层与 Hermes ACP 状态（agent-runtime 仅内网监听）
docker exec agent-runtime curl -sf http://127.0.0.1:19000/bridge/health
```

### 3.4 常用运维命令

```bash
# 查看指定容器日志
docker logs -f secops
docker logs -f agent-runtime
docker logs -f openviking

# 仅重建并平滑更新应用容器（保留 OpenViking 与 Bridge 数据卷）
docker compose --env-file .env.docker -f docker-compose.amd64.yml up -d --build secops agent-runtime

# 停止服务（保留数据卷）
docker compose -f docker-compose.amd64.yml down
```

---

## 4. 数据持久化与备份

- **`agent-runtime-data` (`/data/bridge`)**：包含 SQLite 数据库 `bridge.db`、各 Agent Profile 目录及内部 Git 快照仓库 `/data/bridge/profiles/`（其中 `.env` 凭据文件权限为 `0600` 且已排除在 Git 跟踪外）。
- **`openviking-data` (`/app/.openviking`)**：包含 OpenViking 知识库索引、共享技能与每智能体长期记忆。
- 生产环境建议对上述两个命名卷做定时快照/冷备；误改 Profile 配置时可直接在界面「运行时运维中心」通过 Git 快照一键回滚。

---

## 5. 本地无容器部署（开发 / AI Studio 预览环境）

```bash
# 1. 在 /tmp 构建精简版 hermes-agent（Python 3.14 + uv，约 55MB，不污染仓库）
bash scripts/fetch_slim_hermes.sh

# 2. 安装前端依赖并启动（server.ts 自动拉起 18999 Fake LLM、19000 Bridge、18080 FastAPI 与 3000 前端）
npm install
npm run dev

# 3. 运行全链路健康与回归验证
python3 scripts/verify.py doctor
python3 scripts/verify.py run --layer all
python3 scripts/verify.py cleanup
```

---

## 6. 常见排障

| 现象 | 原因 | 处理方式 |
| :--- | :--- | :--- |
| `openviking` 拉取镜像超时 | GHCR 网络受限 | 在 `.env.docker` 中设置 `OPENVIKING_IMAGE=openviking-cn-beijing.cr.volces.com/volcengine/openviking:latest` |
| `secops` 调用返回 `401` | `BRIDGE_SERVICE_TOKEN` 不一致 | 确认 `.env.docker` 中仅配置一份 token 并通过 `--env-file .env.docker` 启动 |
| 对话/任务返回 `503 POOL_EXHAUSTED` | 活跃常驻与正在执行的 ACP 子进程达 `MAX_ACP_PROCESSES` 上限 | 适当调大 `.env.docker` 中的 `MAX_ACP_PROCESSES` 并重启 `agent-runtime` |
| 无真实模型 Key 无法验证对话 | 未配置 `OPENAI_BASE_URL` 且关闭了 Fake LLM | ARM 开发环境保持 `OPENAI_BASE_URL=` 与 `ENABLE_FAKE_LLM=true` 即可零成本跑通真实 ACP 链路 |
