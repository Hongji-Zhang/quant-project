# Current Handoff Summary

**Date:** 2026-05-14
**Latest commit:** (see git log)

## Baselines

| Role | KMAX | Status |
|------|------|--------|
| Official default | **4** | Active — 2026-05-14 switch |
| Reference | 5 | Comparison only, not active |

**Switch rationale:** K4 outperformed K5 in all 7 backtest rounds (3y/4y/5y), repeat validation (Sharpe +0.048), execution price sensitivity, and 4-module strategy diagnostics (μ IC: 0.37 t=2.30 vs 0.23 t=1.35). Decision policy conditions satisfied.

## Corporate Actions

70 events: 9 share-change + 61 cash-only. 2021-2025 full coverage.

## KMAX=4 Evidence Chain

- 3y replay: Sharpe +0.048, equity +¥17K, 100% ticker stability
- 4y replay: Sharpe +0.132, equity +¥43K, DD -4.5pp
- 5y replay: Sharpe +0.042, equity +¥17K, DD -2.3pp
- Repeat validation: mean Sharpe 0.977 vs 0.930
- Cross exec-price: K4 > K5 in all 3 modes
- μ predictive power: IC=0.37 t=2.30 (statistically significant)
- Strategy beats CSI300 by +26.7%, beats equal-weight by +9.2%

## Runnable Commands

```bash
python pipeline.py --data fetched_data.xlsx --kmax 4     # Official baseline
python dry_run.py                                          # Validate
python project_healthcheck.py --quick                      # Healthcheck
python strategy_diagnostics.py --kmax 4                    # Diagnostics
```

## Current Phase

**K4 official baseline reporting standardization + paper observation continuation.**

KMAX=4 已转正。当前重点：

1. K4 paper observation 持续积累 (当前 15 条记录)
2. daily_max_drawdown ≈ 15.5% 作为主风险指标
3. monthly max_drawdown 降为辅助指标
4. 保持 official output attribution = KMAX=4

### K4 Official Risk Baseline (2023-2025, close execution)

| Metric | Value |
|--------|-------|
| **Primary risk: daily_max_drawdown** | **~15.5%** (range 15.1-15.7%) |
| Secondary: monthly max drawdown | ~10% (range 8.9-11.7%) |
| Final equity (close) | ¥670,421 |
| Sharpe (close) | 0.9911 |
| Feasible | 36/36 |
| Core holdings | ABC, ZIJIN, NAURA, CATL | (KMAX=4)

## Prohibited Actions

- Connect to real brokerage
- Expand stock pool beyond 29
- Major optimizer changes
- Enable dynamic_pool
- Run --fetch without authorization
- Revert KMAX to 5 as official baseline
