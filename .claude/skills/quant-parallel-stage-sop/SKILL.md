---
name: quant-parallel-stage-sop
description: A股量化项目阶段并行执行SOP — 支持 orchestrator + Agent A/B/C/D 模式，拆解任务、并行调度、统一收口
---

# Quant Parallel Stage SOP

## Trigger

当用户要求执行一个多步骤阶段任务（如审计、验证、对比实验）时调用。支持并行 agent 执行。

## Execution Template

```
Phase → orchestrator 拆解 → Agent A/B/C/D 并行 → Agent D 汇总 → 验证 → commit
```

## Agent Roles

| Agent | 角色 | 何时并行 |
|-------|------|---------|
| **Agent A** | 主执行 (代码修改/主实验) | 无依赖时独立运行 |
| **Agent B** | 辅助分析 (只读/设计/审计) | 与 A 并行 |
| **Agent C** | 验证实验 (依赖 A 的输出) | A 完成后启动 |
| **Agent D** | 文档/汇总/最终验证 | A/B/C 全部完成后执行 |

## Rules

1. **Agent A 是唯一可修改核心代码的 agent** — 其他 agent 只读
2. **Agent B/C 可并行读取，但不修改代码**
3. **Agent D 统一收口** — 不让多个 agent 分散 commit
4. **如果多个 agent 需要修改同一文件，由 orchestrator 最后合并**
5. **实验输出必须隔离** — 放入 `paper_trading/diagnostics/<phase_name>/`
6. **每个 agent 完成后报告结果，不自行 commit**

## Orchestrator Checklist

启动前:
- [ ] `git status --short` clean
- [ ] `git log --oneline -3` 确认基线
- [ ] 确认 output/results.json = KMAX=4

进行中:
- [ ] 并行启动独立 agent (A, B)
- [ ] A 完成后启动 C
- [ ] 等待全部完成

完成后:
- [ ] 运行 quant-final-validation-matrix
- [ ] 更新 PROJECT_STATUS.md
- [ ] 单一 commit (或按约定拆分)
- [ ] 确认 git clean

## Common Patterns

### Pattern 1: 三路并行实验

```
Agent A: experiment_variant_1  ─┐
Agent B: experiment_variant_2  ─┼─ 并行 (~5 min each)
Agent C: experiment_variant_3  ─┘
Agent D: compile + report      ← 等 A/B/C
```

### Pattern 2: 修复 + 分析 + 验证

```
Agent A: bug_fix              ─┐ 并行 (A 写代码, B 读代码)
Agent B: code_analysis        ─┘
Agent C: validation_run       ← 等 A 完成
Agent D: docs + commit        ← 等 A/B/C
```

### Pattern 3: 文档标准化

```
Agent A: docs_scan_and_fix    ─┐ 并行 (不同文件)
Agent B: reporting_templates  ─┤
Agent C: light_run            ─┘
Agent D: final_verify         ← 等 A/B/C
```

## Prohibited

- 不让多个 agent 同时修改同一文件
- 不让 agent 自行 commit
- 不让实验输出污染 official output/results.json
- 不跑 `--fetch` 或联网操作
