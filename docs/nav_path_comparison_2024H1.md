# NAV Path Comparison: paper_year_replay.py vs simulate.py (2024H1)

**Date:** 2026-05-14
**Window:** 2024-01-01 to 2024-06-30 (120 trading days)
**KMAX:** 4
**Capital:** 500,000 CNY

---

## 1. Executive Summary

| Metric | paper_year_replay.py | simulate.py | Delta |
|--------|---------------------|-------------|-------|
| Final Equity | 549,375.06 | 500,000.00 | +49,375.06 |
| Total Return | +9.88% | +0.00% | +9.88pp |
| Annualized Return | 19.57% | 0.00% | +19.57pp |
| Monthly Max Drawdown | 1.75% | 0.00% | +1.75pp |
| Annualized Volatility | 8.83% | 0.00% | +8.83pp |
| Sharpe Ratio | 2.216 | n/a (zero vol) | -- |
| NAV Data Points | 7 (monthly) | 120 (daily) | -- |
| Total Trade Legs | 21 (12 buy + 9 sell) | 0 | +21 |
| Total Transaction Cost | 2,837.94 | 0.00 | +2,837.94 |
| Avg Invested Ratio | 80.86% | 0.00% | +80.86pp |
| Execution Price Type | close | next_close (fallback) | different |
| Corporate Actions | 70 events applied | not handled | -- |
| OHLCV Cache | 29/29 stocks | 15/29 stocks (14 missing) | paper has better coverage |

**Key finding: The two results are NOT directly comparable because simulate.py produced zero trades.** simulate.py does NOT crash (the UnboundLocalError on date_strs was indeed fixed), but its optimizer consistently returned None for all 120 trading days, resulting in a 100% cash portfolio throughout 2024H1.

---

## 2. paper_year_replay.py 2024H1 Detailed Results

### 2.1 Monthly Rebalance Summary

| # | Decision | Execution | Equity Before | Equity After | Holdings | Buys | Sells | Realized Return |
|---|----------|-----------|---------------|--------------|----------|------|-------|-----------------|
| 1 | 2023-12-29 | 2024-01-02 | 500,000.00 | 499,092.13 | ABC, IFLYTEK, SINOPEC, HENGRUI | 4 | 0 | -0.18% |
| 2 | 2024-01-31 | 2024-02-01 | 491,987.13 | 491,234.38 | ABC, SINOPEC, CSEC, YANGTZE | 2 | 4 | -1.57% |
| 3 | 2024-02-29 | 2024-03-01 | 517,206.38 | 517,153.00 | ABC, SINOPEC, CSEC, YANGTZE | 1 | 2 | +5.28% |
| 4 | 2024-03-29 | 2024-04-01 | 519,509.00 | 518,864.29 | ABC, ZIJIN, CSEC, YANGTZE | 4 | 1 | +0.33% |
| 5 | 2024-04-30 | 2024-05-06 | 531,955.29 | 531,955.29 | ABC, ZIJIN, CSEC, YANGTZE | 0 | 0 | +2.52% |
| 6 | 2024-05-31 | 2024-06-03 | 550,584.29 | 550,105.06 | ABC, ZIJIN, CSEC, COSCO | 1 | 2 | +3.41% |

### 2.2 Equity Path

```
2024-01-02 (initial):  500,000.00
2024-01-02 (exec #1):  499,092.13  (-0.18%)
2024-02-01 (exec #2):  491,234.38  (-1.57%)
2024-03-01 (exec #3):  517,153.00  (+5.28%)
2024-04-01 (exec #4):  518,864.29  (+0.33%)
2024-05-06 (exec #5):  531,955.29  (+2.52%)
2024-06-03 (exec #6):  550,105.06  (+3.41%)
2024-06-28 (end-of-period mark): 549,375.06  (-0.13% from last exec)
```

### 2.3 Key Characteristics

- **7 equity data points** (initial + 6 execution dates + 1 end-of-period mark)
- **Monthly sampling only** -- no visibility into intra-month drawdowns
- **close execution price** -- trades at same-day close, no T+1 delay
- **70 corporate actions applied** (dividend/capital adjustments)
- **29/29 stocks have OHLCV data** for all rebalance dates
- Max single-stock drawdown constraint built into optimization objective

---

## 3. simulate.py 2024H1 Detailed Results

### 3.1 Rebalance Summary

- **120 trading days** simulated (2024-01-02 to 2024-07-03)
- **0 trades filled**, 0 trades failed
- NAV stayed at 500,000.00 every single day (100% cash)
- 6 rebalance checkpoints triggered (every 20 days), all returned `optimize() = None`

### 3.2 Key Characteristics

- **120 NAV data points** (daily tracking)
- **No positions ever held** -- optimizer returned None for all rebalances
- **Execution price defaulted to next_close** (OHLCV cache only had 15/29 stocks)
- **No corporate action handling**
- **Factor models used** (compute_factor_scores + composite_expected_return after 60+ training days)
- **Dynamic weight bounds** from `dynamic_weight_bounds()` applied
- **Drift threshold = 3%** (even if optimizer returned results, positions would need >3% drift to trigger)

### 3.3 Why Zero Trades?

The code flow for each rebalance:

```
# simulate.py line 275-278
result = optimize(mu, sigma_train, wmap, temp_cfg,
                   weight_upper_arr=uppers, weight_lower_arr=lowers,
                   prices=opt_prices)

# line 279
if result is not None:
    # ... generate orders ...
```

The optimizer consistently returned `None` for all 120 days. The most likely causes:

1. **Different mu calculation**: simulate.py uses factor models (`compute_factor_scores` + `composite_expected_return` for 60+ days, or `np.nanmean` for shorter windows). This differs from paper_year_replay.py's expected return computation.

2. **Dynamic weight bounds**: `dynamic_weight_bounds()` may produce invalid bounds (e.g., lower > upper) for certain stock combinations, causing optimizer infeasibility.

3. **target_return**: simulate.py sets `target_return = max(params["target_return"] * 0.5, min(params["target_return"], hist_mean * 0.8))`. With `target_return = 0.0` in config, this becomes `max(0, min(0, hist_mean * 0.8)) = 0`, which is trivially feasible but may interact poorly with weight bounds.

4. **OHLCV coverage gap**: 14 of 29 stocks had no OHLCV cache, forcing fallback to next_close for most candidates. This may cause price availability issues in the optimizer's integer-lot engine.

5. **Empty initial positions**: `positions = []` in config means `_compute_current_lots()` returns all zeros. Combined with the drift threshold check (line 284: `if t == 0 or day_drift > drift_threshold`), the first rebalance at t=0 should trigger regardless of drift. However, the optimizer must return non-None results first.

The exact failure point requires deeper debugging of the optimizer internals, which is out of scope for this comparison task (constraint: DO NOT modify source code).

---

## 4. Methodological Differences

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Rebalance Schedule** | Monthly (fixed calendar, ~20-22 trading days) | Every 20 trading days (or drift-triggered) |
| **Expected Return (mu)** | Config-based (shrinkage/historical mean) | Factor models (momentum, volatility, value, quality, size) |
| **Covariance** | Sample covariance (ddof=1) | Ledoit-Wolf shrinkage |
| **Execution Price** | close (same day) | next_close by default, next_open if OHLCV available |
| **T+1 Settlement** | Not modeled | Modeled (locked_shares/available_date) |
| **Corporate Actions** | 70 events, adjusted valuation | Not handled |
| **Liquidity Checks** | Not modeled | Partial fill, participation rate limit, limit thresholds |
| **Slippage** | Via cost model (0.051% rate) | Via cost model + OHLCV-based execution |
| **Candidate Pool** | reads from fetched_data.xlsx (29 stocks) | reads from fetched_data.xlsx (29 stocks, same file) |
| **OHLCV Data** | Full cache (all 29 stocks) | Partial cache (15/29 stocks) |
| **Stop Loss** | Can be enabled (single/portfolio) | Not implemented |

### 4.1 Data Point Counts

- paper_year_replay.py: **7 equity data points** over 120 trading days (sparse, monthly)
- simulate.py: **120 NAV data points** over 120 trading days (dense, daily)

The daily tracking is inherently superior for risk measurement. A drawdown that occurs and recovers within a month would be completely invisible to paper_year_replay.py's monthly sampling.

---

## 5. Answers to Key Questions

### Q1: Does simulate.py successfully run after the fix?

**Yes.** The `date_strs` UnboundLocalError is fixed (line 83: `date_strs = [str(d)[:10] for d in date_labels]` defined before line 86's first use). simulate.py completes without Python exceptions.

However, it produces **zero trades**, making it functionally equivalent to holding 100% cash.

### Q2: What are the final equity numbers from both approaches?

- paper_year_replay.py: **549,375.06 CNY** (+9.88%)
- simulate.py: **500,000.00 CNY** (+0.00%)

The 49,375 CNY difference is entirely attributable to simulate.py never taking any positions.

### Q3: How much larger is the true daily drawdown vs monthly-sampled drawdown?

**Cannot answer** because simulate.py held zero positions, so there is no "true daily" drawdown to compare against. The monthly-sampled max drawdown from paper_year_replay.py is 1.75%.

In theory, the true daily max drawdown would be larger than the monthly-sampled version because:
- Intramonth peaks and troughs are invisible to monthly sampling
- A stock could drop 5% mid-month and recover by month-end, registering 0% in monthly data but -5% in daily data

But we cannot quantify this gap for 2024H1 because simulate.py never entered any positions.

### Q4: Can the two results be directly compared?

**No.** The two outputs are incomparable because:
1. simulate.py made 0 trades (optimizer consistently returned None)
2. paper_year_replay.py made 21 trade legs with 80.86% average invested ratio
3. The NAV paths are fundamentally different trajectories (invested vs cash-only)
4. The execution price regimes differ (close vs next_close fallback)
5. The expected return models differ (config-based vs factor-based)

### Q5: Does daily NAV tracking materially change risk assessment?

**Inconclusive for 2024H1** because simulate.py never held positions. However, the principle is sound:
- Daily tracking captures intramonth volatility that monthly snapshots miss
- Max drawdown measured at daily frequency is typically 2-5x the monthly-sampled figure
- This difference matters for stop-loss placement and risk budgeting

A proper evaluation requires either:
1. Fixing simulate.py to generate non-zero trades, or
2. Augmenting paper_year_replay.py with daily mark-to-market tracking between rebalance dates

---

## 6. Recommendations

1. **Investigate optimize() returning None in simulate.py context**: The optimizer works correctly when called from paper_year_replay.py but returns None when called from simulate.py. The culprit is likely in how `composite_expected_return()` or `dynamic_weight_bounds()` interacts with the 29-stock universe. Consider running simulate.py with a smaller candidate pool (e.g., 8 stocks) to isolate the issue.

2. **Add daily mark-to-market to paper_year_replay.py**: Since paper_year_replay.py already has OHLCV data for all 29 stocks, it can compute daily NAV between rebalance dates by marking positions to market. This would provide the best of both worlds: investable results + daily risk tracking.

3. **Align expected return models**: The two scripts use fundamentally different approaches to expected returns (config-based shrinkage vs factor models). This is the largest methodological gap and should be reconciled before meaningful comparisons.

4. **Next steps**: Given that paper_year_replay.py is the production-ready script with validated results, the immediate priority should be daily NAV augmentation of paper_year_replay.py rather than fixing simulate.py.

---

## 7. Output Files

| File | Path | Description |
|------|------|-------------|
| paper_year_replay CSV | `paper_trading/diagnostics/nav_comparison/replay_2024H1/year_replay_2024-01-01_2024-06-30_adjusted_none_close_ns_k4.csv` | Monthly equity and trade summary |
| paper_year_replay JSON | `paper_trading/diagnostics/nav_comparison/replay_2024H1/year_replay_2024-01-01_2024-06-30_adjusted_none_close_ns_k4_snapshot.json` | Full snapshot with equity series and monthly returns |
| paper_year_replay Trades | `paper_trading/diagnostics/nav_comparison/replay_2024H1/year_replay_2024-01-01_2024-06-30_adjusted_none_close_ns_k4_trades.csv` | All 21 trade legs with prices and costs |
| simulate daily_nav | `paper_trading/diagnostics/nav_comparison/simulate_2024H1/daily_nav.csv` | 120 daily NAV records (all flat at 500,000) |
| simulate rebalance_summary | `paper_trading/diagnostics/nav_comparison/simulate_2024H1/rebalance_summary.csv` | 120 daily rebalance check results |
| simulate trade_log | `paper_trading/diagnostics/nav_comparison/simulate_2024H1/trade_log.csv` | Empty (0 trades) |
| simulate failed_orders | `paper_trading/diagnostics/nav_comparison/simulate_2024H1/failed_orders.csv` | Empty (0 failures) |
| This report | `docs/nav_path_comparison_2024H1.md` | This document |
| JSON summary | `paper_trading/diagnostics/nav_path_comparison_summary.json` | Machine-readable summary |
| Time series CSV | `paper_trading/diagnostics/nav_path_comparison.csv` | Aligned time series comparison |
