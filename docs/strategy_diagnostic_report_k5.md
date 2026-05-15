# Strategy Diagnostic Report — KMAX=5

**Generated:** 2026-05-14T17:38:30.018402
**Data:** 57 windows, 55 feasible

## 1. μ Predictive Power Audit

| Metric | Value |
|--------|-------|
| Windows | 55 |
| R² (realized ~ predicted) | 0.026120 |
| Slope | 5.021361 |
| Intercept | -0.007759 |
| Information Coefficient | 0.173232 |
| IC t-statistic | 1.2805 |
| Hit Rate (sign match) | 58.18% |
| Mean Bias (realized - predicted) | 0.000545 |
| MAE | 0.031885 |
| RMSE | 0.041654 |

**Verdict:** μ predictive power weak or negative

## 2. Statistical Significance

| Metric | Value |
|--------|-------|
| Annualized Sharpe | 0.2141 |
| Sharpe SE | 0.472422 |
| P(SR > 0) | 67.48% |
| Deflated Sharpe Ratio | -0.5725 |
| Haircut Factor | 1.6651 |
| Trials Penalized | 4 |
| Required SR (95%) | 1.3095 |
| N months / years | 55 / 4.6 |

**Verdict:** not significant (DSR=-0.573 < 1.309)

## 3. Backtest Bias Audit

| Metric | Value |
|--------|-------|
| Total windows | 57 |
| Feasible windows | 55 |
| Feasibility rate | 96.5% |
| Negative return rate | 41.8% |
| Avg turnover | 25.3% |
| Cost/trade ratio | 1.000000 |

**Top 5 Selected Tickers:**
- ABC: 38/55 windows (69%)
- CSEC: 31/55 windows (56%)
- NAURA: 25/55 windows (45%)
- COSCO: 22/55 windows (40%)
- SINOPEC: 16/55 windows (29%)

**Verdict:** clean

## 4. Benchmark Comparison

### vs Equal-Weight (Candidate Pool)

| Metric | Value |
|--------|-------|
| Strategy cumulative | 8.57% |
| EW cumulative | -7.75% |
| Excess return | 16.32% |
| Monthly alpha | 0.002381 |
| Alpha t-stat | 0.2240 |
| Win rate vs EW | 0.0% |

**Verdict:** strategy beats EW

### vs CSI 300

| Metric | Value |
|--------|-------|
| Strategy cumulative | 8.57% |
| CSI300 cumulative | 0.35% |
| Excess return | 8.22% |
| Monthly alpha | 0.002360 |

**Verdict:** strategy beats CSI300

## 5. Overall Assessment

- **μ predictive power:** GOOD
- **P(SR > 0):** MARGINAL
- **Backtest bias:** CLEAN
- **vs Equal-Weight:** BEATS
- **vs CSI300:** BEATS
