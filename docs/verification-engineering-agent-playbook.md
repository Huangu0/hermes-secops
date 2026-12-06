# 验证工程实施指令书（Agent Executable Playbook v2）

> **用途**：本文件是面向 Coding Agent（代码执行智能体）的**零歧义可执行规范**。将其直接附给任意 Coding Agent（或放入目标仓库作为实施指令），Agent 可自主判定项目形态与当前阶段，完成**“模式 A：从 0 到 1 搭建验证工程”**或**“模式 B：代码改动后增量更新与防漂移对齐”**，并通过强制二元自验门禁后输出结构化交付报告。

---

## 0. 快速启动指令（可直接复制发给 Agent）

- **场景 A：给项目从 0 搭建验证工程**
  > 请完整阅读 `verification-engineering-agent-playbook.md`，按 **模式 A（0→1 搭建）** 为当前仓库构建验证工程，完成 Phase 3 全部强制自验与二元检查表后输出交付报告。未获授权不要修改业务源码；如发现业务缺陷，保留复现用例并记录到报告中。

- **场景 B：代码改动后更新验证工程**
  > 请完整阅读 `verification-engineering-agent-playbook.md`，按 **模式 B（增量更新与对齐）** 扫描近期改动（或指定文件/提交范围），同步功能地图、映射规则、分层用例、`doctor`/`cleanup` 与 `AGENTS.md` 门禁，完成自验与清理后输出交付报告。

---

## 1. 不可违背的硬约束（Hard Redlines）

Agent 在执行全过程中**必须严格遵守**以下红线，违反任一条即视为任务失败：

1. **禁止只写不跑 / 口头通过**：任何“已通过”“无问题”的结论必须基于实际执行的命令与真实退出码。
2. **禁止掩盖缺陷**：严禁通过放宽断言、删除失败用例、调大不合理超时或把业务源码目录加入忽略白名单来“洗绿”测试或消除 `Map Drift`。
3. **禁止破坏基线与业务数据**：
   - 所有测试创建的实体（账号、配置、记录、文件、目录、缓存键）**必须**统一使用 `vrf-` 前缀。
   - 清理脚本仅允许删除 `vrf-` 前缀对象；若数据以 JSON 数组/聚合对象存储在单行记录中，**必须解析后按前缀过滤写回，严禁 `DELETE` 整行或 `TRUNCATE` 整表**。
   - 必须校验项目默认种子/基线数据完好（若项目无种子数据，见第 2.3 节 N/A 规则）。
4. **禁止泄漏明文凭据**：落盘到 `artifacts/verify/` 的任何日志与 JSON 报告必须经统一脱敏函数过滤（`Authorization: Bearer ...`、`X-*-Token`、`sk-...`、`api_key`、`password` 等），且 `artifacts/verify/` 必须加入 `.gitignore`。
5. **禁止越权改业务代码与私自引入重依赖**：
   - 未明确授权时**不要修改业务源码**；暴露真实 `product_bug` 时保留可复现用例并在交付报告中上报。
   - **运行器零第三方依赖**：`scripts/verify.*` 必须仅使用语言标准库；
   - **测试框架复用优先**：优先复用仓库已有测试框架（`pytest`/`vitest`/`jest`/`go test` 等）；若仓库尚未安装任何测试框架，默认使用语言内置测试库（Python `unittest`、Node `node:test`、`go test`），**严禁未经授权私自修改 `package.json`/`pyproject.toml` 安装新依赖**。
6. **禁止大爆炸式堆砌**：先落最小可运行闭环（`L5 + L0 + L3 + cleanup`），再补 `L4` 高危边界与 `L1` 分域核心用例，确保每一步均可独立跑通。

---

## 2. 执行前盘点、模式判定与项目形态适配（Phase 1 — 只读调研）

在创建或修改任何文件前，Agent **必须**先只读扫描仓库，完成以下盘点：

### 2.1 必查项清单
1. **技术栈与解释器**：检查 `package.json`、`pyproject.toml`、`requirements.txt`、`go.mod`、`Makefile`、`Dockerfile`、`docker-compose*.yml`，确认唯一推荐运行时命令（如 `.venv/bin/python`、`python3`、`node`）、Lint 命令、Build 命令与现有测试框架。
2. **目录与架构边界**：列出顶层及核心源码目录（前端、后端、代理/网关、Worker、CLI、脚本、容器配置），识别核心能力域与对外端口。
3. **存储与基线种子数据**：识别数据库（SQLite/Postgres/Redis 等）、持久化目录、初始化/默认种子记录。
4. **高风险边界**：识别鉴权/RBAC、凭据管理（`.env`/Secret）、路径穿越与输入校验、并发锁/池耗尽、状态机、实时流/游标补帧、多架构/多环境配置一致性。
5. **现有验证与规范资产**：检查 `.verification/`、`scripts/verify.*`、`tests/`、`AGENTS.md`、`CONTRIBUTING.md`、`.gitignore`。

### 2.2 模式判定
- **模式 A（0→1 搭建）**：仓库不存在 `.verification/features.md` 或不存在统一 `scripts/verify.*` CLI → 执行 **第 3 节**。
- **模式 B（增量更新与对齐）**：仓库已存在验证工程骨架 → 执行 **第 4 节**。

### 2.3 多形态项目裁剪规则（N/A 适配表）
无论项目形态如何，**4 个标准 CLI 子命令（`check-diff` / `doctor` / `run` / `cleanup`）均必须保留**，不适用项按规则显式标注 `not_applicable`（严禁造假检查）：

| 项目形态 | `L0`（静态/构建） | `L3`（`doctor`） | `L4`（隔离边界单测） | `L1`（集成契约） | `cleanup`（清理与守卫） |
| --- | --- | --- | --- | --- | --- |
| **全栈 / 多服务** | 前端 lint+build、后端类型/语法检查 | 工具链版本、依赖、端口/健康端点、配置模板 | 权限、状态机、并发、脱敏、容器一致性 | 按 `--group <domain>` 测 API/WS/代理/预览 | 清 `vrf-*` DB/文件，校验默认种子 `true` |
| **纯后端 API / Worker** | 类型检查 + lint | 运行时版本、依赖、端口/DB 连通性 | 权限、SQL 参数化、状态机、幂等与脱敏 | 按 `--group <domain>` 测 REST/RPC/队列契约 | 清 `vrf-*` 记录，校验种子或标记 `not_applicable` |
| **纯前端 SPA** | `tsc`/`vue-tsc` + `vite build` | Node 版本、锁文件、构建配置检查（端口项标 `not_applicable`） | 纯逻辑状态机、格式化、路由/权限守卫、脱敏 | 本地 preview 构建产物烟雾/核心路由契约 | 清 `vrf-*` 临时文件，`seed_checks` 标 `not_applicable` |
| **CLI 工具 / 基础库** | lint + 类型检查 + 打包 | 运行时版本与构建工具检查（服务端口标 `not_applicable`） | 参数解析、异常输入、并发与边界契约 | 子进程运行真实 CLI 黄金路径与错误退出码 | 清 `vrf-*` 临时目录，`seed_checks` 标 `not_applicable` |

---

## 3. 模式 A：从 0 到 1 搭建验证工程（Step-by-Step）

按以下 **5 个交付物** 顺序实施，缺一不可：

### 交付物 1：`.verification/features.md`（功能地图）
- 按**业务能力域（Domain）**划分 4~12 个域（禁止粗暴按“前端/后端”两分）。
- 必须包含一张结构化映射表，字段固定为：
  `Domain ID | 能力说明 | 覆盖源码路径 | 风险等级 (P0/P1/P2) | 必跑验证层 | 临时数据清理目标 (vrf-)`
- 文末附五层契约说明（L0 / L1 / L3 / L4 / L5 对应执行命令与职责）。

### 交付物 2：统一零依赖验证 CLI（`scripts/verify.py` 优先；纯 Node 仓库可用 `scripts/verify.mjs`）

#### 2A. 退出码契约（强约束）
- `0`：全部通过（无漂移 / 全部用例通过 / 清理且种子守卫通过）。
- `1`：执行失败（静态构建失败、`doctor` 失败、测试失败、种子校验失败）。
- `2`：`check-diff` 检测到未映射源码（`map_drift` 非空）或 CLI 参数非法（提供 `--allow-drift` 仅用于人工调试返回 `0`，默认严格返回 `2`）。

#### 2B. 4 个标准子命令契约
1. **`check-diff [--files <paths...>] [--base <git-ref>] [--allow-drift]`（L5 差异映射与防漂移）**
   - `--files` 同时兼容空格多参数与逗号分隔（如 `--files a.py,b.py` 或 `--files a.py b.py`）。
   - 未传 `--files` 时的文件来源优先级：
     1. 若传 `--base <ref>`：取 `git diff --name-only <ref>...HEAD` + 工作区改动；
     2. 默认：取 `git diff --name-only`（含已暂存、未暂存与未跟踪文件）；
     3. 若工作区干净（无改动）：自动回退取 `git diff --name-only HEAD~1..HEAD` 并在输出标注 `source: "last_commit"`；
     4. 若非 Git 仓库或无任何提交：扫描 `SOURCE_ROOTS` 下全部文件或明确提示使用 `--files`。
   - 固定忽略白名单仅限非业务产物目录：`.git/`、`node_modules/`、`.venv/`、`venv/`、`__pycache__/`、`dist/`、`build/`、`artifacts/verify/`、`*.lock`。**严禁忽略任何业务源码目录**。
   - 依据 `DOMAIN_RULES`（与 `.verification/features.md` 一一对应）输出 JSON：`source`、`changed_files`、`affected_domains`、`recommended_commands`、`map_drift`。若 `map_drift` 非空，显著打印 `[Map Drift Notice]` 并以退出码 `2` 结束。

2. **`doctor`（L3 运行时健康体检）**
   - 检查项目实际适用的工具链版本、依赖/虚拟环境完整性、环境变量模板、核心服务端口或健康端点（未启动时标记 `classification: "env_issue"`，禁止抛未捕获异常）。
   - 落盘 `artifacts/verify/latest/doctor.json`，最小 Schema：
     ```json
     {
       "schema_version": 1,
       "passed": true,
       "checks": [
         {"name": "runtime_version", "ok": true, "classification": "ok", "detail": "..."}
       ]
     }
     ```
     其中 `classification` 仅允许 `"ok" | "env_issue" | "config_error" | "not_applicable"`。

3. **`run --layer <L0|L1|L3|L4|all> [--group <domain>]`（分层执行与脱敏留证）**
   - `L0`：执行静态检查与构建。
   - `L3`：调用 `doctor`。
   - `L4`：执行全隔离高风险边界单测（仅用内存/`tempfile`/Mock，**严禁依赖或修改在线进程状态**）。
   - `L1`：执行分域集成与契约测试；支持 `--group <domain>` 定向执行，不传时跑全量 L1。
   - `all`：依次串行执行 `L3 → L0 → L4 → L1`。
   - 每次运行统一经脱敏函数过滤 stdout/stderr 与 JSON 字段后，落盘 `artifacts/verify/latest/summary.json`，最小 Schema：
     ```json
     {
       "schema_version": 1,
       "timestamp": "2026-01-01T00:00:00Z",
       "layer": "L4",
       "group": null,
       "passed": true,
       "exit_code": 0,
       "redacted": true,
       "steps": [
         {
           "name": "l4_boundaries",
           "layer": "L4",
           "command": "...",
           "exit_code": 0,
           "passed": true,
           "duration_ms": 1200,
           "classification": "ok"
         }
       ]
     }
     ```

4. **`cleanup`（测试隔离清理与基线守卫）**
   - 仅精准清理所有 `vrf-` 前缀测试产物，并校验基线/种子数据完好（必须具备**幂等性**：连续执行两次均通过）。
   - 落盘 `artifacts/verify/latest/cleanup.json`，最小 Schema：
     ```json
     {
       "schema_version": 1,
       "passed": true,
       "cleaned": {"records": 0, "files": 0},
       "seed_checks": {"baseline_ok": true}
     }
     ```
     无种子数据的项目写 `"seed_checks": {"seed_data": "not_applicable"}`；任意布尔型种子守卫为 `false` 时，`passed` 必须为 `false` 且退出码为 `1`。

### 交付物 3：首批高价值测试用例（`tests/`）
- **L4-lite（高危边界单测，优先落地）**：覆盖 Phase 1 识别的 P0 风险点，且**必须包含一条脱敏函数自测**（构造假 `Bearer` / `sk-` / `X-*-Token` 字符串，断言脱敏输出不含明文），外加按需覆盖：
  - 鉴权 / RBAC 越权拒绝与输入校验（路径穿越、非法标识、参数化 SQL）；
  - 凭据只写不回显 / 敏感文件权限；
  - 核心状态机、并发上限、超时、取消、游标补帧；
  - 多架构/多环境配置模板一致性校验。
- **L1（分域契约与集成用例）**：
  - 每个核心 Domain 写 1~3 条黄金路径 + 至少 1 条典型错误码契约用例，挂在 `--group <domain>` 下；
  - 所有造数必须带 `vrf-` 前缀；外部付费 API 优先接入轻量本地 Mock。

### 交付物 4：`.verification/SKILL.md` 与 `.verification/README.md`
- `SKILL.md` 写明：5 步验证闭环、7 类代码变更更新矩阵、失败三分类处置表（`env_issue` / `map_drift` / `product_bug`）。
- `README.md` 提供可直接复制运行的命令速查，**命令解释器路径必须与 `AGENTS.md`、`SKILL.md` 完全一致**。

### 交付物 5：`.gitignore` 与工程门禁（`AGENTS.md`）
- 确保 `.gitignore` 包含 `artifacts/verify/`。
- **防膨胀原则**：`AGENTS.md` 只写入精炼的**强制触发门禁 + `.verification/SKILL.md` 索引**（控制在约 15~25 行），不要把整份 SOP 或长用例模板塞进 `AGENTS.md`。
- 若仓库已有 `AGENTS.md`，只做最小增量补强（新增或更新其验证门禁章节）；若无，则新建 `AGENTS.md`（或按项目约定追加至 `CONTRIBUTING.md`）。门禁**必须完整包含以下 5 项条款**（可直接套用下方模板并替换为项目的实际解释器与域名称）：

```markdown
## 风险驱动验证工程规范（完成门禁）

代码改动完成后，必须同步更新受影响的验证资产、按风险分层实跑验证并留存脱敏证据（完整 SOP 见 `.verification/SKILL.md`），**禁止未经实跑口头宣称通过，严禁通过放宽断言或删用例掩盖失败**：

1. **差异映射（L5）**：先执行 `<RUNTIME> scripts/verify.py check-diff`；若出现 `[Map Drift Notice]`，先同步 `.verification/features.md` 与 `scripts/verify.py`（`DOMAIN_RULES`）。
2. **随代码改动同步更新验证工程（严禁“只改功能不补测”）**：
   - 新增能力、接口契约、状态机/安全边界或修复缺陷时，须同步在 L4 或 L1（对应 `--group`）增补回归用例；
   - 变更锁定版本、端口、核心依赖或容器配置时，须同步更新 `doctor` 检查项与配置一致性校验；
   - 新增持久化表、KV 键或本地存储目录时，须同步更新 `features.md` 与 `cleanup`（`vrf-` 清理与种子守卫）；下线功能时同步清理过期映射与僵尸用例。
3. **服务重载防误判**：改动常驻后端、桥接或代理代码后，**须先重启对应服务**再执行在线验证层（`L3` / `L1`），避免测到内存旧进程。
4. **按受影响层执行验证**：按 `check-diff` 推荐执行 `L0` / `L3` / `L4` / `L1 --group <域>`；重大变更或发布前执行 `--layer all`。
5. **隔离清理与脱敏留证**：测试临时资源统一使用 `vrf-` 前缀；验证结束后必跑 `<RUNTIME> scripts/verify.py cleanup` 确认种子守卫通过；脱敏证据落盘于 `artifacts/verify/latest/`（已 `.gitignore`，严禁落盘明文凭据）。
```

---

## 4. 模式 B：增量更新与防漂移对齐（Step-by-Step）

当仓库已有验证工程，需要在代码改动后或例行巡检中更新验证时，按以下顺序执行：

### Step B1：差异扫描与三处一致性审计
1. 运行 `check-diff`（若用户指定了文件或提交范围，传 `--files` 或 `--base`；若工作区干净，确保回退检查最近提交 `HEAD~1..HEAD`）。
2. **双向路径审计**：交叉核对 `.verification/features.md` 与 `scripts/verify.*` 的 `DOMAIN_RULES`：
   - 是否有新增源码文件触发 `[Map Drift Notice]`？
   - 是否有已删除/重命名的历史路径仍残留在映射表或 `DOMAIN_RULES` 中？
3. **门禁与命令一致性审计**：核对 `AGENTS.md`、`.verification/SKILL.md`、`.verification/README.md`：
   - `AGENTS.md` 是否缺少第 3 节交付物 5 中的 5 项门禁条款（尤其是“随改动同步补测”、“更新 `doctor`/`cleanup`”、“服务重载提醒”）？若缺失则最小增量补齐；
   - 三份文档中的 CLI 解释器路径（如 `.venv/bin/python` vs `python3`）与子命令拼写是否完全一致？

### Step B2：按 7 类变更矩阵执行精准更新

| 识别到的代码变更类型 | Agent 必须执行的更新动作 |
| --- | --- |
| **1. 新增文件 / 新模块 / 路径重构** | 同步更新 `.verification/features.md` 与 `DOMAIN_RULES`；若是全新能力域，新增 Domain ID 与 L1 `--group` |
| **2. 新增或修改 API / 页面流 / 协议字段** | 在对应域的 L1 用例中新增或更新契约断言（含关键错误码）；不随意删旧接口用例，除非已下线 |
| **3. 修改状态机、并发、权限、安全边界** | 在 L4-lite 中新增隔离单测，覆盖新增分支、异常与越权路径 |
| **4. Bug 修复** | 优先补一条可复现原 Bug 的回归测试（优先 L4，链路问题放 L1），确认修复后稳定通过 |
| **5. 变更依赖版本、端口、环境变量、容器配置** | 更新 `doctor` 检查项（版本锁定/端口/配置）；更新 L4 配置一致性校验；同步 `.env.example` 检查 |
| **6. 新增持久化表、KV 键、存储目录** | 在 `features.md` 标注 `vrf-` 清理目标；在 `cleanup` 中补齐精准清理与种子守卫 |
| **7. 功能下线 / 大重构拆分** | 删除已下线功能的映射、用例与清理规则（消除僵尸测试）；大重构须按小步骤逐项保持测试绿灯 |

### Step B3：服务状态核对
- 若本次改动涉及常驻后端/代理/容器进程，在跑 L1 之前必须确认运行中进程已重启并加载最新代码；若当前环境无权重启，在报告中归类为 `env_issue` 并给出重启命令，禁止拿旧进程结果当作通过依据。

---

## 5. 强制自验门禁与二元验收表（Phase 3 — 交付前必跑）

完成所有文件写入后，Agent **必须依次实跑** 并逐项满足下方 10 条二元验收标准，任一项不满足（除明确标注 `env_issue` 的外部服务项外）不得结束任务：

### 5.1 必跑命令序列
1. `<RUNTIME> scripts/verify.py check-diff`（确认退出码 `0`，`map_drift` 为空）
2. `<RUNTIME> scripts/verify.py doctor`（记录退出码与检查项）
3. 分层验证：
   - 模式 A：执行 `L0`、`L4`，若在线服务已运行则执行 `L1`（服务未启动时明确标记 `SKIPPED(env_issue)` 并提供启动后复跑命令）；
   - 模式 B：执行 `check-diff` 推荐的全部层级（重大改动跑 `--layer all`）。
4. **幂等清理验证**：连续执行两次 `<RUNTIME> scripts/verify.py cleanup`，确认两次退出码均为 `0` 且种子守卫通过。
5. `git status --short`（确认 `artifacts/verify/` 未被追踪、无残留临时垃圾文件）。

### 5.2 二元交付验收表（10 项全 PASS 方可交付）
- [ ] **1. 零第三方依赖运行器**：`scripts/verify.*` 仅依赖标准库，且未经授权不得修改 `package.json`/`pyproject.toml` 新增依赖
- [ ] **2. 四子命令与退出码完备**：`check-diff` / `doctor` / `run` / `cleanup` 均实现且符合 `0/1/2` 退出码契约
- [ ] **3. 映射零漂移**：`check-diff` 退出码为 `0`，`features.md` 与 `DOMAIN_RULES` 无遗漏、无已删除过期路径
- [ ] **4. 脱敏自测通过**：L4 包含脱敏函数单测且通过，且抽查 `artifacts/verify/latest/` 无明文 Token/Key
- [ ] **5. 隔离与幂等清理通过**：所有测试造数使用 `vrf-` 前缀，连续两次 `cleanup` 均退出 `0` 且种子守卫为 `true`（或明确 `not_applicable`）
- [ ] **6. JSON Schema 达标**：`summary.json`、`doctor.json`、`cleanup.json` 均已落盘且包含最小必需字段
- [ ] **7. 静态与边界层通过**：`L0` 与 `L4` 全部实跑且退出码为 `0`
- [ ] **8. 文档三处对齐**：`AGENTS.md`、`.verification/SKILL.md`、`.verification/README.md` 中的解释器路径与命令拼写一致，且 `AGENTS.md` 保持精炼并含 5 项门禁条款
- [ ] **9. 业务边界洁净**：未越权修改业务源码；如发现 `product_bug`，已保留可复现用例并准备上报
- [ ] **10. Git 工作区洁净**：`artifacts/verify/` 已在 `.gitignore` 且 `git status` 无未预期垃圾文件

### 5.3 失败归因规则
- **`env_issue`**：`doctor` 失败、服务未起、依赖缺失、端口冲突 → 先修复环境并重启服务再复测；若环境权限受限无法启动，如实标注 `env_issue` 上报。
- **`map_drift`**：映射遗漏或路径过期 → 同步 `features.md` 与 `DOMAIN_RULES` 后重跑 `check-diff`。
- **`product_bug`**：环境正常但断言揭示真实业务缺陷 → 保留失败复现用例；未获授权改业务代码时立即停止修改业务并在交付报告中给出根因线索与复现命令。

---

## 6. 标准交付报告格式（Agent Final Output Contract）

任务结束时，Agent **必须**按以下精简结构输出交付报告：

```markdown
## 验证工程实施报告

- **执行模式**：模式 A（0→1 搭建） / 模式 B（增量更新）
- **项目形态与运行时**：<全栈/纯后端/纯前端/CLI> | 运行器 `<RUNTIME> scripts/verify.py` | 测试框架 `<pytest/unittest/vitest/node:test/...>`
- **变更文件**：
  - 新增/修改：`<文件路径列表>`
- **实跑验证结果**：
  | 层级 / 命令 | 退出码 | 结果 | 说明 |
  | --- | --- | --- | --- |
  | `check-diff` | 0 | PASS | 0 个 Map Drift（`source: ...`） |
  | `doctor` (L3) | 0 | PASS | N/N 项通过（不适用项已标 `not_applicable`） |
  | `run --layer L0` | 0 | PASS | lint + build 零报错 |
  | `run --layer L4` | 0 | PASS | N passed（含脱敏自测） |
  | `run --layer L1 --group <...>` | 0 | PASS / SKIPPED(env_issue) | ... |
  | `cleanup` (×2 幂等) | 0 / 0 | PASS | `vrf-*` 已清空，基线种子校验通过 |
- **二元验收自检**：10/10 PASS（如有 `env_issue` 跳过项在此注明）
- **脱敏证据路径**：`artifacts/verify/latest/summary.json`（已确认无明文凭据，已 `.gitignore`）
- **发现的问题与分类**（如无填“无”）：
  - `[env_issue | map_drift | product_bug]` 问题描述 + 复现命令 + 建议下一步
```
