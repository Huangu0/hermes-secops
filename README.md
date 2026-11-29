# Hermes SecOps Studio (v1.2)

基于 **Vue 3.5 + TinyRobot** 交互范式的安全运营多智能体平台，围绕 **1 Agent = 1 Hermes Profile** 架构，通过独立桥接层驱动真实 `hermes-agent`（ACP JSON-RPC 2.0 over stdio），并集成 **OpenViking** 知识库、长期记忆与共享技能体系。

---

## 核心功能模块

| 模块 | 能力说明 |
| :--- | :--- |
| **对话工作台** | 告警深链建会话、WebSocket 1:1 透传真实 ACP 流式输出、断线 `after_seq` 游标无损补帧、按需 Profile 自动冷启动、研判方案导出（支持 Google Drive） |
| **智能体管理** | 1 Agent = 1 Profile 生命周期管理、在线编辑 `AGENTS.md` / `SOUL.md` 落盘、`resident` / `on_demand` 启动策略、高危工具变更审计与立即重启 |
| **共享技能库** | OpenViking 共享技能在线 CRUD、Profile 级一键镜像同步至 `HERMES_HOME/skills/` |
| **工具与 MCP** | 全局内置工具风险等级与默认策略维护、Profile 级 MCP 新增（只写凭据脱敏）、连通测试与跨 Profile 复制 |
| **知识库与记忆** | OpenViking 知识库流式上传（≤50MB）、重索引与召回调试、按智能体隔离的长期记忆查看 |
| **单次任务调试台** | 幂等去重（`202 -> 200`）、结构化 `output_schema` JSON 校验（失败准确返回 `SCHEMA_PARSE_FAILED`）、超时自动取消（`EXECUTION_TIMEOUT`） |
| **运行时运维中心** | 模型提供商只写凭据（`.env` 0600 权限且排除 Git）、ACP 进程池实时 PID/RSS 监控、Git 配置快照与一键回滚、YOLO 权限与管理变更审计 |

---

## 架构与目录结构

```text
浏览器 ──► secops (:3000 Express/Vue + 127.0.0.1:18080 FastAPI 平台后端)
              │ HTTP / WS 1:1 透传 (X-Bridge-Token)
              ▼
         agent-runtime (:19000 Agent-Bridge + 精简 hermes --yolo acp 子进程池)
              │
              ▼
         openviking (:1933 知识库 / 长期记忆 / 共享技能)
```

```text
.
├── src/                      # Vue 3.5 + TinyRobot + Tailwind CSS 前端
├── server.ts                 # Express 代理与 SPA 宿主（开发挂 Vite，生产托管 dist/）
├── backend/                  # 极简 FastAPI 平台后端（鉴权、RBAC、API/WS 透传）
├── bridge/                   # 独立 Runtime Agent-Bridge（ACP 进程池、Git 快照、SQLite）
├── docker/                   # secops 与 agent-runtime 多架构 Dockerfile 及入口脚本
├── docker-compose.arm64.yml  # ARM64 开发环境三容器编排
├── docker-compose.amd64.yml  # AMD64 生产/服务器三容器编排（与 ARM64 仅平台不同）
├── scripts/                  # fetch_slim_hermes.sh、verify.py 统一验证 CLI
├── tests/                    # 34 个端到端契约用例 + 6 个高风险状态机边界测试
├── .verification/            # 风险驱动精简验证地图与使用说明
├── docs/                     # 架构方案、部署文档与测试报告
└── AGENTS.md                 # 项目级工程与协作规范
```

---

## 快速开始

### 方式一：容器化部署（推荐，支持 ARM64 开发 / AMD64 部署）

```bash
cp .env.docker.example .env.docker

# ARM64 开发环境
docker compose --env-file .env.docker -f docker-compose.arm64.yml up -d --build

# AMD64 部署环境
docker compose --env-file .env.docker -f docker-compose.amd64.yml up -d --build
```

详见完整部署指南：[docs/container-deployment.md](docs/container-deployment.md)。

### 方式二：本地无容器开发运行

```bash
# 1. 拉取并精简真实 hermes-agent 到 /tmp（不污染工作区）
bash scripts/fetch_slim_hermes.sh

# 2. 安装前端依赖并启动统一开发服务（自动拉起后端、Bridge 与本地 Fake LLM）
npm install
npm run dev
```

访问 `http://127.0.0.1:3000`。

---

## 验证工程（风险驱动分层测试）

项目内置统一验证 CLI `scripts/verify.py`，所有脱敏证据落盘至 `artifacts/verify/latest/`：

```bash
python3 scripts/verify.py doctor                         # L3 运行时健康检查
python3 scripts/verify.py check-diff                     # L5 改动映射受影响域与推荐层
python3 scripts/verify.py run --layer L0                 # L0 类型检查与前端构建
python3 scripts/verify.py run --layer L4                 # L4-lite 高风险状态机与边界单测
python3 scripts/verify.py run --layer L1 --group chat    # L1 按域局部回归（不传 --group 跑全量 34 用例）
python3 scripts/verify.py run --layer all                # 全层完整验证
python3 scripts/verify.py cleanup                        # 清理 vrf-* 临时数据并校验 seed 基线
```

---

## 文档索引

- **项目工程规范**：[AGENTS.md](AGENTS.md)
- **容器化与本地部署文档**：[docs/container-deployment.md](docs/container-deployment.md)
- **验证工程地图与指南**：[.verification/features.md](.verification/features.md) / [.verification/README.md](.verification/README.md)
- **架构设计方案 v1.2**：[docs/security-ops-agent-integration-plan-v1.2.md](docs/security-ops-agent-integration-plan-v1.2.md)
- **端到端测试报告**：[docs/test-report-v1.2.md](docs/test-report-v1.2.md)
