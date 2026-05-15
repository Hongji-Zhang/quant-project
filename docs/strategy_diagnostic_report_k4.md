# Strategy Diagnostic Report — KMAX=4

**Generated:** 2026-05-14T17:38:30.018402
**Data:** 57 windows, 55 feasible

## 1. μ Predictive Power Audit

| Metric | Value |
|--------|-------|
| Windows | 55 |
| R² (realized ~ predicted) | 0.025103 |
| Slope | 4.430141 |
| Intercept | -0.006305 |
| Information Coefficient | 0.165801 |
| IC t-statistic | 1.2240 |
| Hit Rate (sign match) | 58.18% |
| Mean Bias (realized - predicted) | 0.000874 |
| MAE | 0.030616 |
| RMSE | 0.040660 |

**Verdict:** μ predictive power weak or negative

## 2. Statistical Significance

| Metric | Value |
|--------|-------|
| Annualized Sharpe | 0.2492 |
| Sharpe SE | 0.474298 |
| P(SR > 0) | 70.04% |
| Deflated Sharpe Ratio | -0.5405 |
| Haircut Factor | 1.6651 |
| Trials Penalized | 4 |
| Required SR (95%) | 1.3147 |
| N months / years | 55 / 4.6 |

**Verdict:** not significant (DSR=-0.541 < 1.315)

## 3. Backtest Bias Audit

| Metric | Value |
|--------|-------|
| Total windows | 57 |
| Feasible windows | 55 |
| Feasibility rate | 96.5% |
| Negative return rate | 41.8% |
| Avg turnover | 29.1% |
| Cost/trade ratio | 1.000000 |

**Top 5 Selected Tickers:**
- ABC: 38/55 windows (69%)
- CSEC: 28/55 windows (51%)
- NAURA: 25/55 windows (45%)
- YANGTZE: 19/55 windows (35%)
- COSCO: 18/55 windows (33%)

**Verdict:** clean

## 4. Benchmark Comparison

### vs Equal-Weight (Candidate Pool)

| Metric | Value |
|--------|-------|
| Strategy cumulative | 10.99% |
| EW cumulative | -7.75% |
| Excess return | 18.74% |
| Monthly alpha | 0.002749 |
| Alpha t-stat | 0.2683 |
| Win rate vs EW | 0.0% |

**Verdict:** strategy beats EW

### vs CSI 300

| Metric | Value |
|--------|-------|
| Strategy cumulative | 10.99% |
| CSI300 cumulative | 0.35% |
| Excess return | 10.64% |
| Monthly alpha | 0.002728 |

**Verdict:** strategy beats CSI300

## 5. Overall Assessment

- **μ predictive power:** GOOD
- **P(SR > 0):** GOOD
- **Backtest bias:** CLEAN
- **vs Equal-Weight:** BEATS
- **vs CSI300:** BEATS
