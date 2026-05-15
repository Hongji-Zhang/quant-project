# Quant Portfolio Optimizer — Handoff Summary

## Quick Start

```bash
python pipeline.py --data fetched_data.xlsx --kmax 5
```

## Current Stable Configuration

| Parameter | Value |
|-----------|-------|
| KMAX | 5 |
| weight_lower | 0.03 (3%) |
| weight_upper | 0.22 (22%) |
| target_return | 0.0003 (manual) |
| min_invested_ratio | 0.80 |
| time_budget_seconds | 30 |
| integer_search_method | exhaustive |
| 候选池 | 15 stocks (static) |

## Key Outputs

- `output/results.json` — weights, invested, cash, objective
- `output/results.csv` — per-stock detail
- `output/trade_orders.txt` — 整数手交易指令 (shares, lots, costs)
- `output/constraint_diagnostics.txt` — 约束可行性报告
- `output/expected_return_report.csv` — μ 收缩诊断

## Dry-Run Validation

```bash
python pipeline.py --data fetched_data.xlsx --kmax 5
python dry_run.py
```

## Paper Trading Ledger

```bash
python paper_ledger.py                # append current run to ledger
python paper_ledger.py --summary      # view ledger history
```

Outputs: `paper_trading/ledger.csv` (account history), `paper_trading/orders.csv` (per-order log), `paper_trading/latest_snapshot.json`.

## Multi-day Replay

```bash
python paper_replay.py --windows 2 --method continuous_repair
python paper_replay.py --windows 2 --method exhaustive --time-budget 60
python paper_replay.py --summary
```

Slices historical data into training windows, re-optimizes at each rebalance, tracks equity across periods. Uses qfq-derived historical prices (not actual close). Outputs: `paper_trading/replay_ledger.csv`, `paper_trading/replay_snapshot.json`.

**Limitation**: Prices are derived from current close × cumulative returns (qfq-adjusted). This is NOT actual historical closing prices. Replay is a framework validation, not a strict historical backtest.

## Search Methods

| Method | Status | Config | Best For |
|--------|--------|--------|----------|
| `exhaustive` | ✅ stable default | — | KMAX≤5, N≤20 |
| `continuous_repair` | ✅ recommended | `integer_search_method: continuous_repair` | KMAX≥6, large pools |
| `greedy_beam` | ⚠️ experimental | `integer_search_method: greedy_beam` | not recommended; may return INFEASIBLE with strict constraints |

## Common Failure Diagnostics

1. **No feasible solution**: check `constraint_diagnostics.txt` → weight_math / target / drawdown / invested_ratio rejection breakdown
2. **KMAX×U < min_invested_ratio**: reduce min_invested_ratio or increase weight_upper / KMAX
3. **target_return too high**: use `target_return: auto` or lower manually
4. **Time budget exhausted**: reduce KMAX, use continuous_repair, or increase time_budget_seconds

## Constraints Enforced

- Budget: sum(lots × price) ≤ total_asset
- Cardinality: max KMAX stocks
- Weight: [weight_lower, weight_upper] per stock
- Min return: w'·μ ≥ target_return
- Min invested: invested ≥ min_invested_ratio × A
- Max turnover: Σ|w - wmap| ≤ turnover_max
- Max drawdown: historical portfolio MDD ≤ limit (auto-relax 25%)
- Industry: ≤25% weight per sector, ≤3 stocks per sector
- Integer lots: 1 lot = 100 shares

## Do Not Do

- 不要运行 `--fetch` (网络受限)
- 不要运行 `update_data` (同上)
- 不要跑 KMAX=10 + exhaustive (组合爆炸)
- 不要接入华泰/QMT/PTrade (不在范围内)
- 不要修改 optimizer 核心约束逻辑 (复用 `_eval_lots_obj`)

## Git Workflow

- 每阶段一个 feature commit + 一个 docs commit
- `python pipeline.py --data fetched_data.xlsx --kmax 5` 必须在每个 commit 后仍可行
- 不要提交 output/ 文件
- `.claude/agents/` 为项目级 subagent 定义
