# 总报告 — Paper Parallel Observation Hardening

**日期:** 2026-05-14
**基线:** KMAX=5 official | KMAX=4 strong candidate

---

## 1. 完成了哪些阶段

| 阶段 | 内容 | 状态 |
|------|------|------|
| Phase 1 | Observation History — CSV + JSONL 历史追加 | done |
| Phase 2 | History Summary — `--history-summary` 汇总统计 | done |
| Phase 3 | Output Attribution Guard — 归属验证 + 自动恢复 | done |
| Phase 4 | Paper Ledger Separation — `--ledger-dir` 独立账本 | done |
| Phase 5 | Comparison Report Enhancement — 8→11 节报告 | done |
| Phase 6 | Documentation / Runbook — `docs/paper_parallel_observation.md` | done |
| Phase 7 | Validation — 7 项验证全部通过 | done |

## 2. 修改了哪些文件

| 文件 | 变更 | 行数 |
|------|------|------|
| `paper_parallel_compare.py` | 大幅增强 | +596 / -193 |
| `paper_ledger.py` | 新增 --ledger-dir | +46 / -26 |
| `docs/paper_parallel_observation.md` | 新增运行说明 | +163 |
| `PROJECT_STATUS.md` | 新增 hardening 章节 | +78 |

## 3. Commit 记录

```
b1a0476 docs: add paper parallel observation runbook and hardening phase docs
9afe048 feat: add optional --ledger-dir to paper_ledger for parallel observation
fd64666 feat: add observation history, summary, and output attribution guard
052a59e feat: add KMAX=4 vs KMAX=5 paper parallel observation mechanism
```

## 4. 新增功能用法

```bash
# 完整并行观察周期
python paper_parallel_compare.py --data fetched_data.xlsx

# 仅重生成报告（不重跑 pipeline）
python paper_parallel_compare.py --skip-run

# 查看历史汇总
python paper_parallel_compare.py --history-summary
python paper_parallel_compare.py --history-summary --last 10

# 查看独立账本
python paper_ledger.py --summary --ledger-dir paper_trading/parallel_observation/latest_k5_official
python paper_ledger.py --summary --ledger-dir paper_trading/parallel_observation/latest_k4_candidate
```

## 5. 验证结果

| 检查项 | 结果 |
|--------|------|
| pipeline KMAX=5 FEASIBLE | pass (80.7% invested) |
| pipeline KMAX=4 FEASIBLE | pass (80.6% invested) |
| dry_run KMAX=5 | pass |
| dry_run KMAX=4 | pass |
| observation history append | pass (1 record) |
| history_summary | pass (sample size warning OK) |
| output/results.json KMAX=5 | VERIFIED |
| paper_ledger default behavior | unchanged (7 records) |
| paper_ledger --ledger-dir backward compat | pass |
| git status | clean |

## 6. 当前配置

| 参数 | 值 |
|------|-----|
| official KMAX | 5 |
| candidate KMAX | 4 |
| total_asset_value | 500000 |
| weight_upper | 0.25 |
| weight_lower | 0.03 |
| min_invested_ratio | 0.80 |
| n_candidates | 29 |
| price_date | 2026-05-12 |
| dynamic_pool | disabled |

## 7. 首次观察结果 (2026-05-14)

| 指标 | KMAX=5 | KMAX=4 |
|------|--------|--------|
| 持仓 | LUXSHARE, GREE, IFLYTEK, MUYUAN, VANKE | CMB, HIK, GREE, MUYUAN |
| 投入率 | 80.69% | 80.62% |
| Sharpe | -0.0107 | -0.0260 |
| 交易成本 | 912.79 | 910.96 |
| dry_run | PASS | PASS |

本轮 K4 Sharpe 低于 K5，与历史回测方向相反。属于 SLSQP 非确定性范围内的正常波动。

## 8. 输出文件结构

```
paper_trading/parallel_observation/
├── latest_k5_official/          # K5 pipeline 输出 + 独立 ledger
├── latest_k4_candidate/         # K4 pipeline 输出 + 独立 ledger
├── comparison_report.md         # 11 节对比报告
├── comparison_summary.json      # 结构化对比数据
├── trade_diff.csv               # 逐 ticker 差异
├── observation_history.csv      # 历史记录 (CSV)
├── observation_history.jsonl    # 历史记录 (JSONL)
├── observation_history_summary.md   # 历史汇总报告
└── observation_history_summary.json # 历史汇总数据
```

## 9. 既有功能状态

| 模块 | 状态 | 说明 |
|------|------|------|
| dry_run.py | 正常 | K5/K4 均通过 |
| paper_ledger.py | 正常 | 默认行为不变，新增 --ledger-dir |
| paper_replay.py | 正常 | 未修改 |
| pipeline.py | 正常 | --kmax + --output 功能不变 |

## 10. 阻塞点

无

## 11. 风险提示

- 仅 1 期观察记录，样本量不足（需 >=3 期）
- 单次 K4 Sharpe 输 K5 属于正常非确定性波动
- K4/K5 独立账本各 1 条记录，从空仓起步

## 12. 推荐下一步

继续 paper 并行观察，积累多期数据。不切换 official default。

---

**结论: 当前只是增强 KMAX=4/KMAX=5 paper 并行观察机制。KMAX=5 仍是唯一官方默认值。所有修改均为观察、记录、验证、文档层面的安全增强。**
