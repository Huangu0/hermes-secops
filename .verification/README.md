# 精简验证工程使用指南

本目录与 `scripts/verify.py` 构成 Hermes SecOps v1.2 的最小可行验证工程。核心原则：**先查受影响域 → 按风险分层执行 → 以落盘证据为准（不口头宣称通过）→ 清理测试残留**。

## 常用命令

```bash
# 1. 运行时健康检查（L3：4 端口 + hermes-venv + .pydeps 0 软链 + ACP 进程池）
python3 scripts/verify.py doctor

# 2. 根据当前代码改动，推荐需要重跑的层级与域（L5 轻量维护）
python3 scripts/verify.py check-diff

# 3. 按层执行验证（可选 L0 | L1 | L3 | L4 | all）
python3 scripts/verify.py run --layer L0
python3 scripts/verify.py run --layer L1 --group chat,task
python3 scripts/verify.py run --layer L4
python3 scripts/verify.py run --layer all

# 4. 清理测试产生的 vrf-* 临时数据，并核对 3 个默认 seed 知识库与 Profile 完好
python3 scripts/verify.py cleanup
```

## 证据输出

- 每次执行会自动落盘至 `artifacts/verify/latest/`（已加入 `.gitignore`，不污染仓库与构建产物）。
- 日志与 JSON 证据均经过脱敏处理，不会写入 `X-Bridge-Token` 或明文凭据。
- 所有自动化创建的临时资源统一使用 `vrf-` 前缀，确保 `cleanup` 可安全回收且不误伤默认 seed 数据。
