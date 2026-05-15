---
name: quant-guardrails
description: A股量化项目长期禁止事项和边界 — 任何开发任务开始前必须调用。确保不破坏稳定基线、不联网、不接入实盘。
---

# Quant Guardrails

## Trigger

任何涉及本项目代码修改、配置修改或脚本运行的任务开始前调用。

## Hard Bans (绝不违反)

1. **不要联网** — 不运行 `--fetch` / `update_data` / AKShare / BaoStock，除非用户明确书面授权
2. **不要接入真实券商** — 不写华泰/QMT/PTrade 接口代码
3. **不要提交敏感数据** — 不提交 API key / token / 交易密码 / output/ / paper_trading/*.csv / paper_trading/*.json
4. **不要修改 `_eval_lots_obj()` 的 k==1 逻辑** — 除非用户明确要求；它是原始设计决定

## Soft Bans (默认禁止，用户可授权)

5. **不要默认启用 greedy_beam** — 保持 `integer_search_method: exhaustive`
6. **不要跑 KMAX=10 + exhaustive** — 组合爆炸，会超时
7. **不要大改 optimizer 核心** — 优先小改动，复用 `_eval_lots_obj()`
8. **不要跑 simulate.py** — 属于独立阶段，除非明确授权
9. **不要做 30-stock** — 需 `--fetch` 或额外本地数据

## Baseline Protection

每个任务完成后必须验证：

```bash
git status --short          # 确认 clean 或只有预期文件
```

如果涉及代码修改，额外验证：

```bash
python pipeline.py --data fetched_data.xlsx --kmax 4
```

要求：FEASIBLE, invested ≥80%, 每只股票 weight ≤22%。

## Agent Rules

- `risk-diagnostics-auditor` — 默认只读，发现问题只汇报
- `test-runner` — 只跑允许的命令，不改文件
- `data-pipeline-engineer` — 不联网
- `optimizer-engineer` — 不改 k==1 逻辑

## Commit Rules

- 每个 commit 只做一件事
- feature commit + docs commit 分开
- 提交信息简洁准确
- 不提交 output/ 和 paper_trading/ 数据文件
