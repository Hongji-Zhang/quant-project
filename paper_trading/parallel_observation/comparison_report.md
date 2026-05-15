# Paper Parallel Observation — KMAX=4 (official) vs KMAX=5 (reference)

**Generated:** 2026-05-14T21:44:02.920618

## 1. Executive Summary

本次并行观察运行 KMAX=4 (official baseline) 与 KMAX=5 (reference) 双管线对比。
KMAX=4 选出 **4** 只股票，投入率 80.6%，夏普目标 -0.0260。
KMAX=5 选出 **5** 只股票，投入率 80.7%，夏普目标 -0.0107。
本轮 KMAX=4 夏普未优于 KMAX=5。两个基线均FEASIBLE。
历史观察记录: **18** 期。

## 2. Official vs Candidate Configuration

| Parameter | KMAX=4 (official) | KMAX=5 (reference) |
|-----------|-------------------|---------------------|
| kmax | 5 | 4 |
| total_asset_value | ¥500,000 | ¥500,000 |
| weight_lower | 3% | 3% |
| weight_upper | 25% | 25% |
| target_return | 0.0000 | 0.0000 |
| n_candidates | 29 | 29 |
| price_source | prices.json | prices.json |
| price_date | 2026-05-12 | 2026-05-12 |

## 3. Portfolio Comparison

| Metric | KMAX=4 (official) | KMAX=5 (reference) | Delta |
|--------|-------------------|---------------------|-------|
| n_stocks | 4 | 5 | -1 |
| expected_return | 0.000184 | 0.000316 | -0.000132 |
| monthly_std_dev | 0.010267 | 0.012625 | -0.002358 |
| sharpe_objective | -0.025987 | -0.010707 | -0.015280 |
| invested_amount | ¥403,076 | ¥403,464 | ¥-388 |
| invested_ratio | 80.62% | 80.69% | -0.07% |
| post_cash | ¥96,013 | ¥95,623 | ¥+390 |
| total_turnover | 80.62% | 80.69% | -0.08% |
| total_trade_cost | ¥910.96 | ¥912.79 | ¥-1.83 |

## 4. Selected Ticker Overlap

**共同持仓 (2):** GREE, MUYUAN

**仅 KMAX=5 (3):** IFLYTEK, LUXSHARE, VANKE

**仅 KMAX=4 (2):** CMB, HIK

### KMAX=5 Holdings

| Ticker | Weight | Lots | Price | Action | Cost |
|--------|--------|------|-------|--------|------|
| LUXSHARE | 19.78% | 13 | ¥76.06 | 新买入 | ¥223.46 |
| GREE | 3.23% | 4 | ¥40.37 | 新买入 | ¥37.46 |
| IFLYTEK | 19.11% | 19 | ¥50.30 | 新买入 | ¥215.99 |
| MUYUAN | 18.61% | 21 | ¥44.32 | 新买入 | ¥210.34 |
| VANKE | 19.96% | 244 | ¥4.09 | 新买入 | ¥225.54 |

### KMAX=4 Holdings

| Ticker | Weight | Lots | Price | Action | Cost |
|--------|--------|------|-------|--------|------|
| CMB | 6.82% | 9 | ¥37.90 | 新买入 | ¥77.09 |
| HIK | 24.75% | 35 | ¥35.36 | 新买入 | ¥279.70 |
| GREE | 24.22% | 30 | ¥40.37 | 新买入 | ¥273.71 |
| MUYUAN | 24.82% | 28 | ¥44.32 | 新买入 | ¥280.46 |

## 5. K4-only / K5-only Analysis

### K5-only tickers (absent from K4)

- **IFLYTEK**: weight=19.11%, 19 lots @ ¥50.30, cost=¥215.99
- **LUXSHARE**: weight=19.78%, 13 lots @ ¥76.06, cost=¥223.46
- **VANKE**: weight=19.96%, 244 lots @ ¥4.09, cost=¥225.54

### K4-only tickers (absent from K5)

- **CMB**: weight=6.82%, 9 lots @ ¥37.90, cost=¥77.09
- **HIK**: weight=24.75%, 35 lots @ ¥35.36, cost=¥279.70

### Common Ticker Weight Comparison

| Ticker | K5 Weight | K4 Weight | Diff |
|--------|-----------|-----------|------|
| GREE | 3.23% | 24.22% | +20.99% |
| MUYUAN | 18.61% | 24.82% | +6.20% |

## 6. Trade Difference Table

Full diff: `trade_diff.csv` (7 tickers)

| Ticker | Category | K5 W | K4 W | ΔW | K5 Lots | K4 Lots | ΔCost |
|--------|----------|------|------|-----|---------|---------|--------|
| CMB | k4_only | 0.00% | 6.82% | +6.82% | 0 | 9 | ¥+77.09 |
| GREE | common | 3.23% | 24.22% | +20.99% | 4 | 30 | ¥+236.25 |
| HIK | k4_only | 0.00% | 24.75% | +24.75% | 0 | 35 | ¥+279.70 |
| IFLYTEK | k5_only | 19.11% | 0.00% | -19.11% | 19 | 0 | ¥-215.99 |
| LUXSHARE | k5_only | 19.78% | 0.00% | -19.78% | 13 | 0 | ¥-223.46 |
| MUYUAN | common | 18.61% | 24.82% | +6.20% | 21 | 28 | ¥+70.12 |
| VANKE | k5_only | 19.96% | 0.00% | -19.96% | 244 | 0 | ¥-225.54 |

## 7. Risk Constraint Audit

### KMAX=5

- [PASS] weight_upper: all ≤ 0.25
- [PASS] min_invested_ratio: 80.69% ≥ 80%
- [PASS] negative_cash: ¥95,623.21
- [PASS] integer_lots: verified by optimizer
- [PASS] concentration: 5 stocks held
- [PASS] trade_cost: ¥912.79
  Violations: 0

### KMAX=4

- [PASS] weight_upper: all ≤ 0.25
- [PASS] min_invested_ratio: 80.62% ≥ 80%
- [PASS] negative_cash: ¥96,013.04
- [PASS] integer_lots: verified by optimizer
- [PASS] concentration: 4 stocks held
- [PASS] trade_cost: ¥910.96
  Violations: 0

## 8. Dry-Run Verification

- KMAX=5 dry_run: **PASS**
- KMAX=4 dry_run: **PASS**

## 9. Output Ownership Verification

- `output/results.json` kmax: **4** (MATCH)
- Expected kmax: 4
- n_candidates: 29
- weight_upper: 0.25
- invested_ratio: 80.62%
- n_stocks: 4

**Attribution: output/results.json → KMAX=4 official baseline CONFIRMED**

- KMAX=5 results dir: `paper_trading/parallel_observation/latest_k5_official/`
- KMAX=4 results dir: `paper_trading/parallel_observation/latest_k4_candidate/`

## 10. Recommendation

- **KMAX=4 is:** official baseline (switched 2026-05-14, 7 rounds of backtest + diagnostics)
- **KMAX=5 is:** historical comparison reference
- **Next action:** Continue parallel observation to validate official baseline stability.

## 11. Limitations

- Single paper observation may differ from historical backtest due to SLSQP non-determinism.
- From empty starting portfolio; real-world results with existing holdings may differ.
- Price snapshot represents one date; does not capture intra-month volatility.
- Comparison does not account for management overhead of more/fewer positions.
