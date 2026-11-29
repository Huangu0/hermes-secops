# Hermes SecOps v1.2 全链路验证测试报告

## 1. 测试概述与环境拓扑

本报告记录对 **Hermes SecOps v1.2** 工程开展的完整端到端（E2E）功能验证、Preview 兼容性与 400 问题排查修复，以及扩展后的全量回归测试结果。

- **自动化用例脚本**：`tests/test_v12_e2e.py`（共 9 大模块、**34 条端到端用例**）
- **运行方式**：无容器全链路真实进程联调（零外部模型费用）
- **验证链路拓扑**：
  1. **前端 SPA 与代理入口**：`http://127.0.0.1:3000`（Vue 3.5 + TinyRobot + Express Proxy + Vite 8 Middleware）
  2. **平台后端（超薄鉴权与透传层）**：`http://127.0.0.1:18080`（`backend.main:app`，`BRIDGE_MODE=remote`）
  3. **独立 Runtime Agent-Bridge**：`http://127.0.0.1:19000`（`bridge.main:app`，`X-Bridge-Token` 服务间鉴权 + SQLite + Git 快照）
  4. **真实 Hermes ACP 子进程**：`/tmp/hermes-venv/bin/hermes --yolo acp`（精简版 `NousResearch/hermes-agent`，55 MB / Python 3.14 / `agent-client-protocol==0.9.0`）
  5. **本地零费用 OpenAI 兼容端点**：`http://127.0.0.1:18999/v1`（`bridge.fake_openai_server:app`）

### 三轮验证验收总览

| 轮次 | 执行用例数 | 通过数 | 失败数 | 通过率 | 说明 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Round 1（初测）** | 28 | 26 | 2 | 92.9% | 暴露 `TC-G2`（真实 Hermes 结构化 JSON 任务校验失败）与 `TC-I1`（SPA 挂载点校验不一致） |
| **Round 2（核心缺陷修复回归）** | 28 | 28 | 0 | 100.0% | 修复结构化 Schema 注入校验与 SPA 入口校验后全量通过 |
| **Round 3（Preview/400 加固与扩展回归）** | **34** | **34** | **0** | **100.0%** | 新增任务超时/UI 预设、Preview Host、190 个 Vite 模块巡检、`/@vite/client` WS 防护、反代逐跳头剥离与 7 页面零 400 巡检，全部通过 |

---

## 2. 最新完整回归明细（34/34 PASSED）

| 用例编号 | 所属模块 | 测试场景 | 状态 | 耗时 | 关键验证结果摘要 |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **TC-A1** | 系统健康与鉴权 | 健康检查与远端 Bridge/Hermes 连通性 | **PASS** | 98 ms | `bridge_mode=remote`, `acp_mode=hermes` |
| **TC-A2** | 系统健康与鉴权 | 当前用户身份与上传配额查询 | **PASS** | 10 ms | `user=analyst-zhang`, `role=platform_admin` |
| **TC-A3** | 系统健康与鉴权 | RBAC 角色与 Profile 越权拦截 | **PASS** | 309 ms | `readonly=403`, `agent_admin` 跨 Profile `403`, 授权 Profile `200` |
| **TC-A4** | 系统健康与鉴权 | Bridge 服务间令牌鉴权拦截 | **PASS** | 57 ms | 缺失或错误 `X-Bridge-Token` 均返回 `401` |
| **TC-B1** | Profile 生命周期 | 初始三大固化 Profile 与无轻量智能体验证 | **PASS** | 60 ms | 固化 `incident-triage` / `sec-product-ops` / `biz-consult` |
| **TC-B2** | Profile 生命周期 | 新建 Profile 与路径穿越 Slug 防护 | **PASS** | 184 ms | 路径穿越 Slug 返回 `400`；新建临时 Profile 落盘 `AGENTS.md` & `config.yaml` |
| **TC-B3** | Profile 生命周期 | `AGENTS.md` / `SOUL.md` 在线编辑落盘 | **PASS** | 113 ms | 编辑内容实时持久化到对应 Profile 目录 |
| **TC-B4** | Profile 生命周期 | 高危工具授予触发高危管理审计 | **PASS** | 178 ms | 授予 `terminal` 自动记录 `high_risk` 管理审计 |
| **TC-B5** | Profile 生命周期 | Profile 立即重启生效与删除清理 | **PASS** | 2202 ms | 重启拉起新子进程并完整清理临时 Profile |
| **TC-C1** | 对话与 WS 透传 | 告警深链创建会话并预填上下文 | **PASS** | 127 ms | 深链建会话并预填告警消息（`seq=1`） |
| **TC-C2** | 对话与 WS 透传 | 真实 Hermes ACP 1:1 WS 流式对话与落盘 | **PASS** | 3138 ms | 流式接收 7 个分片（186 字符），落盘 `last_seq=11` |
| **TC-C3** | 对话与 WS 透传 | 断线重连 `after_seq` 游标精准补帧 | **PASS** | 16 ms | 仅精准补发 `seq > 1` 增量消息（`[10]`） |
| **TC-C4** | 对话与 WS 透传 | 按需 Profile 冷启动 `agent_starting` 与拉起 | **PASS** | 4636 ms | 收到 `agent_starting=True`，`sec-product-ops` 真实拉起（RSS ~200 MB） |
| **TC-C5** | 对话与 WS 透传 | 会话归档与活跃列表过滤 | **PASS** | 233 ms | 归档会话从活跃列表隐藏，指定 `include_archived=true` 可见 |
| **TC-D1** | 技能库与同步 | 共享技能增改删与 Profile 镜像同步落盘 | **PASS** | 879 ms | 共享技能增改删及 `skills/shared-*.md` 镜像同步与清理一致 |
| **TC-E1** | 工具与 MCP | 全局内置工具风险等级与默认标记维护 | **PASS** | 197 ms | 6 个内置工具风险元数据读取及默认开关更新生效 |
| **TC-E2** | 工具与 MCP | Profile 级 MCP 新增(只写脱敏)、测试与跨 Profile 复制 | **PASS** | 549 ms | 凭据脱敏不回传明文、连通测试通过、跨 Profile 复制并清理 |
| **TC-F1** | 知识库与记忆 | OpenViking 知识库流式上传、重索引与召回 | **PASS** | 304 ms | 流式上传、重索引、关键词召回命中并清理 |
| **TC-F2** | 知识库与记忆 | 每智能体 OpenViking 长期记忆隔离读取 | **PASS** | 53 ms | 隔离读取 `viking://user/incident-triage/memories/` |
| **TC-G1** | 单次任务调试台 | 单次任务幂等去重(`202->200`)与真实 Hermes 执行 | **PASS** | 1908 ms | 重复 `idempotency_key` 命中去重并返回真实结果 |
| **TC-G2** | 单次任务调试台 | 带 `output_schema` 结构化 JSON 任务执行校验 | **PASS** | 4683 ms | 成功输出并校验 `['verdict', 'confidence', 'summary']` JSON |
| **TC-G3** | 单次任务调试台 | 非法结构化输出准确触发 `SCHEMA_PARSE_FAILED` | **PASS** | 1858 ms | `[sim:bad_json]` 准确触发 `SCHEMA_PARSE_FAILED` |
| **TC-G4** | 单次任务调试台 | 单次任务主动取消接口校验 | **PASS** | 134 ms | `/cancel` 立即中止任务并置为 `cancelled` |
| **TC-G5** | 单次任务调试台 | 调试台默认 4 字段 Schema 与失败预设校验 | **PASS** | 3900 ms | 默认 4 字段（`verdict/confidence/iocs/suggested_action`）通过；`[simulate_schema_error]` 准确触发 `SCHEMA_PARSE_FAILED` |
| **TC-G6** | 单次任务调试台 | 任务超时自动触发 `EXECUTION_TIMEOUT` 与取消 | **PASS** | 5765 ms | `[simulate_timeout]` + `timeout_sec=5` 准确触发 `EXECUTION_TIMEOUT` |
| **TC-H1** | 运行时运维中心 | 模型提供商只写凭据、`0600` 权限与 Git 忽略 | **PASS** | 246 ms | 响应无明文密钥、`.env` 权限 `0600` 且排除在 Git 追踪外 |
| **TC-H2** | 运行时运维中心 | ACP 进程池实时 PID 与内存 RSS 监控 | **PASS** | 62 ms | 实时读取 OS PID 与 `/proc/<pid>/status` VmRSS（~204 MB） |
| **TC-H3** | 运行时运维中心 | Git 配置快照生成与一键回滚还原 | **PASS** | 4089 ms | 修改 Profile 描述后执行快照回滚，磁盘与接口完整还原 |
| **TC-H4** | 运行时运维中心 | YOLO 权限日志与管理变更审计可读 | **PASS** | 138 ms | 权限放行日志与管理审计日志完整可查 |
| **TC-I1** | 前端与预览网关 | 前端首页路由与 SPA 挂载点可用性 | **PASS** | 829 ms | 验证 `GET /`（`#root` + 标题）、`/src/main.ts`（200）与 SPA 回退 `/agents` |
| **TC-I2** | 前端与预览网关 | Preview 域名 Host 放行与全量 Vite 模块无报错加载 | **PASS** | 6238 ms | `ais-dev-*` / `ais-pre-*` 域名放行；遍历全部 190 个 HTML/JS/CSS 模块 0 报错 |
| **TC-I3** | 前端与预览网关 | `/@vite/client` 无死链 HMR WebSocket 建连校验 | **PASS** | 25 ms | 已屏蔽对 24678 端口的死链 WS 建连，保留 `updateStyle`/`createHotContext` 导出 |
| **TC-I4** | 前端与预览网关 | 反代逐跳头剥离与非 `/ws/` 升级 404 防挂起 | **PASS** | 22 ms | 剥离 `Connection`/`TE` 等逐跳头返回 200；未知 WS 升级立即返回 404 并断开 |
| **TC-I5** | 前端与预览网关 | 全部 7 个页面只读接口零 400 全量巡检 | **PASS** | 1299 ms | 模拟 Preview 请求头巡检全部 21 个页面只读接口，0 个 4xx/5xx |

---

## 3. 累计修复的问题清单

1. **真实 Hermes 模式下结构化 JSON 任务校验失败（`TC-G2`、`TC-G5`、`TC-G6`）**：在 `bridge/main.py` 中注入 `[STRUCTURED_OUTPUT_SCHEMA]` 提示词、剥离 Markdown 代码围栏并严格校验 `type` 与 `required` 字段；完善 `bridge/fake_openai_server.py` 与 `TaskDebugView.vue` 的标准 Schema 及 `[simulate_schema_error]` / `[simulate_timeout]` 预设闭环。
2. **Preview 域名 Host 校验拦截与 `/@vite/client:234:39` 未捕获 WS 异常（`TC-I2`、`TC-I3`）**：在 `vite.config.ts` 与 `server.ts` 中开启 `allowedHosts: true`、`ws: false`、`hmr: false` 并移除 `/@vite/client` 的 `transport.connect` 调用，彻底消除 403 Host 拦截与 24678 端口 WS 建连崩溃。
3. **全局 HTTP 客户端与代理层 400 隐患加固（`TC-I4`、`TC-I5`）**：修复 `src/api/http.ts` 不再对 `GET` 和无体请求附带 `Content-Type: application/json`；在 `server.ts` 代理层剥离逐跳请求头、对未知 WS 升级返回 `404`；在 `AgentsView.vue` / `SkillsLibrary.vue` 增加前端 Slug 格式校验。

---

## 4. 复现命令

```bash
PYTHONPATH=/app/applet/.pydeps:. python3 tests/test_v12_e2e.py
```
