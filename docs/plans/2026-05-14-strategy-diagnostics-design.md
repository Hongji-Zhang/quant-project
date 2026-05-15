# Strategy Diagnostics Platform — Design

**Date:** 2026-05-14
**Path:** A (comprehensive diagnosis)

## Architecture

```
paper_year_replay.py (enhanced: +3 output fields)
    │
    ▼
paper_trading/replay_diagnostics/
    ├── per_window_diagnostic.csv    (from replay)
    └── benchmark_csi300.csv         (one-time akshare fetch)
    │
    ▼
strategy_diagnostics.py (new: 4 diagnostic modules)
    │
    ▼
docs/strategy_diagnostic_report.md + .json
```

## paper_year_replay.py Changes

Minimal: 3 new fields per rebalance window:
- `predicted_monthly_return`: optimizer μ at rebalance decision
- `realized_monthly_return`: actual next-month portfolio return (post-hoc from OHLCV)
- `benchmark_equal_weight_return`: equal-weight candidate pool return same period

Backward compatible. Does not change optimization logic.

## strategy_diagnostics.py (New)

### Module 1: μ Predictive Power Audit
- Regression: realized ~ predicted (scatter + R²)
- Information Coefficient (IC): rank correlation per period
- Mean/median IC, IC t-statistic, IC hit rate
- Prediction bias: mean(realized - predicted)

### Module 2: Statistical Significance
- Deflated Sharpe Ratio (Harvey & Liu 2015)
- Probabilistic Sharpe Ratio: P(Sharpe > 0)
- Haircut factor for multiple testing (K=4,5,6,7 tried)
- Required Sharpe for significance at 95% confidence

### Module 3: Backtest Bias Audit
- Survivorship bias: check if current 29 candidates existed in 2021
- Look-ahead scan: corporate actions applied correctly
- Factor crowding: position overlap concentration

### Module 4: Benchmark Comparison
- vs Equal-weight (internal): does optimization beat random?
- vs CSI 300 (external): does strategy beat market?
- Rolling outperformance: which periods win/lose

## Benchmark Data

One-time akshare fetch: CSI 300 daily close (000300.SH), stored in `data/benchmark/`, gitignored. User authorized one-time network access.

## Boundaries

No changes to: holdings.yaml, optimizer, pipeline core, corporate_actions.yaml, output/results.json ownership.
