# SLSQP Non-Determinism Diagnosis Report

**Generated:** 2026-05-14 19:46:50
**Pipeline:** `python pipeline.py --data fetched_data.xlsx --kmax 4`
**Run count:** 10 total, 10 feasible, 0 failed

## Numeric Field Statistics

| Field | Mean | Std | Min | Max | CV |
|-------|------|-----|-----|-----|----|
| sharpe_objective | -0.025987 | 0 | -0.025987 | -0.025987 | 0.0000 |
| expected_return | 0.000184 | 2.85712e-20 | 0.000184 | 0.000184 | 0.0000 |
| monthly_std_dev | 0.010267 | 0 | 0.010267 | 0.010267 | 0.0000 |
| invested_ratio | 0.8062 | 1.17028e-16 | 0.8062 | 0.8062 | 0.0000 |
| invested_amount | 403076 | 0 | 403076 | 403076 | 0.0000 |
| post_cash | 96013 | 1.53391e-11 | 96013 | 96013 | 0.0000 |
| total_trade_cost | 910.96 | 2.39673e-13 | 910.96 | 910.96 | 0.0000 |
| total_turnover | 0.806152 | 0 | 0.806152 | 0.806152 | 0.0000 |
| n_stocks | 4 | 0 | 4 | 4 | 0.0000 |

## Sharpe Objective Spread

- **Spread (max - min):** 0.000000
- **CV (std/mean):** 0.0000
- **Range:** [-0.025987, -0.025987]

## Best vs Worst Run

| Metric | Best (Run 10) | Worst (Run 1) |
|--------|------|------|
| Sharpe | -0.025987 | -0.025987 |
| Return | 0.000184 | 0.000184 |
| Std Dev | 0.010267 | 0.010267 |
| Tickers | CMB,GREE,HIK,MUYUAN | CMB,GREE,HIK,MUYUAN |

## Ticker Selection Stability

| Ticker | Selection Rate | Mean Weight | Weight Std | Weight Range | Lots Range |
|--------|---------------|-------------|-----------|-------------|------------|
| CMB | 100.0% (10/10) | 0.0682 | 0.0000 | [0.0682, 0.0682] | [9] |
| GREE | 100.0% (10/10) | 0.2422 | 0.0000 | [0.2422, 0.2422] | [30] |
| HIK | 100.0% (10/10) | 0.2475 | 0.0000 | [0.2475, 0.2475] | [35] |
| MUYUAN | 100.0% (10/10) | 0.2482 | 0.0000 | [0.2482, 0.2482] | [28] |

## All Feasible Runs (by run index)

| Run | Sharpe | Tickers |
|-----|--------|---------|
| 1 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 2 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 3 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 4 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 5 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 6 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 7 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 8 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 9 | -0.025987 | CMB,GREE,HIK,MUYUAN |
| 10 | -0.025987 | CMB,GREE,HIK,MUYUAN |

## Analysis

### 1. Spread of Sharpe objective
The Sharpe objective has a coefficient of variation of **0.0000** and a spread of **0.000000** across 10 runs.

### 2. Which tickers are always selected? Which vary?
**Always selected (100%):** CMB, GREE, HIK, MUYUAN
All tickers were identically selected across all runs -- no variation.

### 3. Could SLSQP non-determinism reverse a K4 vs K5 paper observation conclusion?

The Sharpe spread is **0.000000**, extremely small. This cannot reverse any K4 vs K5 conclusion as the cross-K differences observed in prior validation are orders of magnitude larger.

### 4. Is non-determinism small enough for paper observations to be meaningful?

**Verdict:** YES -- non-determinism is negligible. Paper observations based on this pipeline are robust.

**Recommendation:** A single run suffices for paper observations.

---

## Run Inventory

| Run | Elapsed (s) | Output Dir |
|-----|------------|------------|
| 1 | 36.4 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_01\output |
| 2 | 32.9 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_02\output |
| 3 | 34.3 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_03\output |
| 4 | 33.6 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_04\output |
| 5 | 34.6 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_05\output |
| 6 | 37.3 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_06\output |
| 7 | 34.7 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_07\output |
| 8 | 35.8 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_08\output |
| 9 | 37.9 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_09\output |
| 10 | 39.4 | D:\量化交易\paper_trading\diagnostics\slsqp_runs\run_10\output |