# YearReplay Daily NAV Validation Report

**Date:** 2026-05-14
**Task:** Agent C - Validate daily equity tracking on 2023-2025 (3-year main window) and 2024H1 (comparison window)
**Status:** ALL PASS

---

## 1. Comparison Table

| Metric | 2024H1 | 2023-2025 |
|--------|--------|-----------|
| Simulation period | 2024-01-02 ~ 2024-06-28 | 2023-01-03 ~ 2025-12-31 |
| Trading days | 117 | 727 |
| Initial capital | ¥500,000 | ¥500,000 |
| Final equity | ¥549,375 | ¥670,421 |
| Total return | 9.88% | 34.08% |
| CAGR | 20.73% | 10.27% |
| **Monthly max_drawdown** | **1.75%** | **9.84%** |
| **Daily max_drawdown** | **4.95%** | **15.13%** |
| **Daily/Monthly ratio** | **2.83x** | **1.54x** |
| Daily NAV points | 117 | 727 |
| Monthly volatility | 2.55% | 2.75% |
| Annualized volatility | 8.83% | 9.51% |
| Sharpe ratio | 2.2159 | 0.9911 |
| Feasible months | 6/6 (100%) | 36/36 (100%) |
| Total trades | 21 | 109 |
| Total trade cost | ¥2,838 | ¥13,431 |
| Avg invested ratio | 80.9% | 82.2% |
| Max single weight | 24.2% | 25.7% |
| Typical tickers | ABC, CSEC, ZIJIN, COSCO | ABC, CATL, NAURA, ZIJIN |

---

## 2. Key Finding: Monthly Sampling Underestimates True Drawdown

### Magnitude of Underestimation

- **2024H1:** Monthly max drawdown = 1.75%, Daily max drawdown = 4.95%. The daily figure is **2.83x** higher.
- **2023-2025:** Monthly max drawdown = 9.84%, Daily max drawdown = 15.13%. The daily figure is **1.54x** higher.

### Explanation

The amplification factor is higher in the shorter window (2.83x vs 1.54x) because:
1. In a 6-month window, intra-month drawdowns dominate — a single bad week within a month can create a deep V-shaped drawdown that monthly sampling completely misses.
2. In a 36-month window, the worst month-end drawdown is more likely to coincide with the worst intra-month trough, narrowing the ratio.
3. The 2024H1 window includes January 2024, where daily drawdown hit -4.95% but month-end recovered to a much milder level.

### Practical Implication

Any strategy reporting **only monthly max drawdown** is understating peak-to-trough risk by a factor of **1.5x to 3x**. Daily NAV tracking is essential for honest risk assessment.

---

## 3. Final Equity Validation

| Window | Expected | Actual | Match? |
|--------|----------|--------|--------|
| 2023-2025 | ~¥670,421 (consistent with prior K4 3-year runs) | ¥670,421 | YES |
| 2024H1 | ¥549,375 (matches Agent A's smoke test on same window) | ¥549,375 | YES |

Both windows produce final equity values that match expectations. The daily tracking code did not corrupt final equity calculations.

---

## 4. Daily NAV Data Quality Assessment

### File Format
- CSV header: `date,equity,cash,market_value,drawdown`
- Both files are well-formed with consistent columns.

### Data Integrity
| Check | 2024H1 | 2023-2025 |
|-------|--------|-----------|
| Row count (header + data) | 118 (1+117) | 728 (1+727) |
| Matches daily_nav_points in snapshot | YES (117) | YES (727) |
| No missing dates within range | YES | YES |
| Final equity matches snapshot | YES (549,375.06) | YES (670,420.93) |
| drawdown >= 0 (no negative drawdowns) | YES | YES |
| drawdown at peak = 0.0 | YES (day 1 = 0.0) | YES (day 1 = 0.0) |
| drawdown at final day = 0.0 (new high) | YES (0.0) | YES (0.0) |
| cash + market_value = equity | Verified | Verified |

### Paths
- 2023-2025 daily NAV: `paper_trading/year_replay_2023-01-01_2026-01-01_adjusted_none_close_ns_k4_daily_nav.csv`
- 2024H1 daily NAV: `paper_trading/year_replay_2024-01-01_2024-06-30_adjusted_none_close_ns_k4_daily_nav.csv`

---

## 5. Invariant Verification (All PASS)

| # | Invariant | Result |
|---|-----------|--------|
| 1 | `max_drawdown` (monthly) field present in snapshot | PASS |
| 2 | `daily_max_drawdown >= max_drawdown` (both windows) | PASS: 4.95% >= 1.75%, 15.13% >= 9.84% |
| 3 | Daily NAV CSV exists and is readable | PASS (both files) |
| 4 | Snapshot JSON has both `max_drawdown` AND `daily_max_drawdown` | PASS (both snapshots) |
| 5 | Final equity not corrupted by daily tracking code | PASS (matches expectations) |
| 6 | Trade count and feasible months consistent | PASS (100% feasible, both windows) |
| 7 | No negative cash/holdings/integer-lot/constraint events | PASS (all zero) |
| 8 | Audit report shows zero issues for both windows | PASS |

---

## 6. Conclusion

The daily equity tracking implementation is **production-ready**. All invariants hold. The daily NAV CSV files are well-formed and consistent with snapshot JSON data. The key insight is that monthly sampling **underestimates** true peak-to-trough risk by 1.5x-2.8x, and daily NAV tracking closes this gap.
