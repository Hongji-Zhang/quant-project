# Daily NAV Path Reliability: Design for Daily Equity Tracking in paper_year_replay.py

**Date:** 2026-05-14
**Author:** Agent B (Daily NAV Path Reliability Phase)
**Status:** Design only -- no code modifications

---

## 1. Executive Summary

**Decision:** YES, daily equity tracking is needed.

The current `YearReplay.run()` method records portfolio equity ONLY at monthly rebalance dates (first trading day of each month). For a 12-month simulation, this produces ~13 equity data points. This means:

- A stock dropping 15% intra-month and recovering by month-end shows **zero drawdown**.
- The `max_drawdown` reported by `compute_max_drawdown()` is a **lower bound**, not the true path-dependent maximum.
- K4 vs K5 drawdown comparisons are unreliable -- one strategy could have significantly worse intra-month behavior that is invisible at month-end snapshots.

The proposed enhancement adds a **daily equity series** (~250 points/year) computed from close prices on every trading day between rebalances, without modifying any trading logic, optimizer, or existing output.

---

## 2. Current NAV Path (Detailed Trace)

### 2.1 Where equity is recorded

`equity_series` is a list initialized at line 597:

```python
equity_series = [self.initial_capital]
```

It is appended to in exactly **five locations** inside the rebalance loop (lines 600-1063), all at monthly rebalance dates:

| Line | Condition | Variable appended | State changed? |
|------|-----------|-------------------|----------------|
| 643 | Training data < 20 days | `eq` | No (holdings unchanged) |
| 667 | Candidates < 2 in training | `eq` | No |
| 733 (via `continue`) | Execution prices < 2 valid | (no append -- skips entirely) | No |
| 876 | Stop-loss triggered | `new_eq` | **Yes** (holdings cleared) |
| 929 | Optimizer infeasible | `current_equity` | No |
| 1023 | Successful rebalance | `new_equity` | **Yes** (new_holdings, new_cash) |

Note: line 733 does NOT append to equity_series (it exits via `continue` without appending). This is a minor data gap even at monthly frequency.

### 2.2 How equity is calculated

`compute_total_equity()` (lines 290-297):

```python
def compute_total_equity(holdings_shares, prices, cash):
    equity = cash
    for ticker, shares in holdings_shares.items():
        price = prices.get(ticker, 0)
        if not np.isnan(price):
            equity += shares * price
    return equity
```

Formula: `equity = cash + sum(shares_i * close_price_i)` for all holdings.

Key properties:
- Uses close prices (from `get_execution_prices` with mode=`self.execution_price`)
- Does not modify any state (pure function)
- Returns a single float
- Can be called at any time with any date's prices

### 2.3 How drawdown is computed

`compute_max_drawdown()` (lines 307-319):

```python
def compute_max_drawdown(equity_series):
    peak = equity_series[0]
    mdd = 0.0
    for val in equity_series:
        if val > peak:
            peak = val
        dd = (peak - val) / peak
        if dd > mdd:
            mdd = dd
    return mdd
```

Only called once at line 1083: `mdd = compute_max_drawdown(np.array(equity_series))`. The `equity_series` at this point contains only monthly snapshots.

### 2.4 What prices are available

The raw OHLCV cache (`daily_ohlcv_raw.csv`) contains close, open, high, low, volume, amount for **every trading day** for all 27 stocks in the database. `get_trading_days()` (line 106-110) already extracts the full list of trading days (currently used only to find rebalance dates):

```python
trading_days = get_trading_days(raw_df, self.start, self.end)
# Example: ~250 trading days per year
```

This data is already loaded and available throughout `run()`. No new data loading is needed.

### 2.5 The gap: what happens between rebalances

Between two rebalance dates (e.g., Jan 5 and Feb 3):

1. **Holdings and cash do NOT change** (no trades, no dividends in raw mode)
2. **Stock prices change daily** -- the raw OHLCV cache has close prices for every trading day
3. **Portfolio mark-to-market value fluctuates daily** -- but this is never recorded
4. **Any V-shaped crash within the month is completely invisible** to drawdown

Example scenario:
```
Day 1  (Jan 5, rebalance):  NAV = 500,000  [recorded in equity_series]
Day 8  (Jan 14):            NAV = 430,000  [NOT recorded -- 14% drawdown from peak]
Day 22 (Jan 30):            NAV = 505,000  [NOT recorded -- recovery]
Day 23 (Feb 3, rebalance):  NAV = 502,000  [recorded in equity_series]
```

Current code sees: peak=500k, next point=502k, drawdown=0%.
Reality: peak=505k, trough=430k, drawdown=14.9%.

---

## 3. Proposed Minimal Implementation

### 3.1 Design principle

**Post-processing after the rebalance loop, using stored state snapshots.**

The key insight: during each inter-rebalance period, holdings and cash are CONSTANT (in raw valuation mode). We can compute daily equity for every trading day in each period by calling `compute_total_equity()` with that day's close prices.

### 3.2 What changes

#### Change 1: `__init__` -- add two fields (1 line each)

```python
# In YearReplay.__init__ (after line 490):
self.daily_equity = []        # list of {"date": str, "equity": float}
self._period_states = []      # list of (start_date_ts, holdings_dict, cash)
```

#### Change 2: Record initial state in `run()` (1 line, after line 557 area)

```python
# After trading_days is computed, before the rebalance loop:
self._period_states.append(
    (pd.Timestamp(self.first_trading_day), {}, self.initial_capital))
```

#### Change 3: Record state snapshot at each rebalance exit point (6 lines)

At each of the 6 exit points in the rebalance loop, add ONE line before `continue` or at the natural end:

| Location | Line to add |
|----------|------------|
| Before line 644 (`continue`) | `self._period_states.append((exec_date_ts, dict(self.holdings), float(self.cash)))` |
| Before line 668 (`continue`) | same |
| Before line 733 (`continue`) | same |
| Before line 880 (`continue`) | same |
| Before line 930 (`continue`) | same |
| After line 1027 (natural end) | same |

This captures the state (holdings + cash) that is in effect DURING the subsequent inter-rebalance period. For exit points where state was not changed (infeasible, insufficient data), the snapshot equals the previous period's state -- this is harmless and correct.

#### Change 4: Build daily equity after the rebalance loop (helper method + 1 call, ~20 lines)

New method on `YearReplay`:

```python
def _build_daily_equity(self, raw_df, trading_days, candidates):
    """Post-processing: compute daily mark-to-market equity for every trading day.

    Uses stored period_states (holdings + cash per period) and close prices
    from raw_df. Does NOT modify any state or trigger trades.

    For raw valuation mode only. Adjusted mode requires corporate action
    date tracking (deferred to future enhancement).
    """
    for i in range(len(self._period_states)):
        start_ts = self._period_states[i][0]
        holdings = self._period_states[i][1]
        cash = self._period_states[i][2]

        if i + 1 < len(self._period_states):
            end_ts = self._period_states[i + 1][0]
        else:
            end_ts = pd.Timestamp(self.last_trading_day)

        # Trading days in [start_ts, end_ts)
        period_days = [d for d in trading_days
                       if start_ts <= pd.Timestamp(d) < end_ts]

        for day in period_days:
            day_ts = pd.Timestamp(day)
            # Always use close price for daily NAV (mark-to-market),
            # regardless of execution_price mode used for trades.
            prices_arr = get_execution_prices(
                raw_df, day_ts, candidates,
                self.code_to_ticker, mode="close")
            prices_dict = {candidates[j]: prices_arr[j]
                           for j in range(len(candidates))
                           if not np.isnan(prices_arr[j])}
            eq = compute_total_equity(holdings, prices_dict, cash)
            self.daily_equity.append({
                "date": str(day_ts.date()),
                "equity": round(float(eq), 2),
            })
```

Called after the rebalance loop (after line 1063):

```python
# Build daily equity series (post-processing, does not affect results)
self._build_daily_equity(raw_df, trading_days, candidates)
```

#### Change 5: Compute daily-frequency drawdown and save to snapshot (~5 lines)

In `_save_outputs()`, after line 1256:

```python
# Daily-frequency max drawdown
daily_equity_values = [d["equity"] for d in self.daily_equity]
if len(daily_equity_values) > 1:
    daily_mdd = compute_max_drawdown(np.array(daily_equity_values))
else:
    daily_mdd = mdd  # fallback to monthly
```

Add to the `snapshot` dict (after line 1316):

```python
"daily_equity": self.daily_equity,
"daily_max_drawdown": round(daily_mdd, 4),
"daily_equity_count": len(self.daily_equity),
```

### 3.3 Total new code estimate

| Component | Lines |
|-----------|-------|
| `__init__` fields | 2 |
| Initial state recording | 1 |
| Per-exit-point snapshots | 6 |
| `_build_daily_equity` method | 20 |
| Call to `_build_daily_equity` | 1 |
| Daily drawdown computation | 4 |
| Snapshot output fields | 3 |
| **Total** | **~37** |

Slightly above the 30-line target, but the per-exit-point snapshot lines are trivial one-liners and the `_build_daily_equity` method is self-contained.

### 3.4 Output format

The new fields in the snapshot JSON (`_snapshot.json`):

```json
{
  "daily_equity": [
    {"date": "2025-01-02", "equity": 500000.00},
    {"date": "2025-01-03", "equity": 501200.00},
    {"date": "2025-01-06", "equity": 498500.00},
    ...
  ],
  "daily_max_drawdown": 0.0623,
  "daily_equity_count": 242,
  "max_drawdown": 0.0175,
  ...
}
```

Key comparison:
- `max_drawdown`: old monthly-frequency value (preserved for backward compatibility)
- `daily_max_drawdown`: new daily-frequency value (always >= monthly)
- `daily_equity`: complete time series for plotting/analysis
- `equity_series`: unchanged monthly series

### 3.5 Alternative: inline daily recording (rejected)

An alternative approach is to record daily equity inline during the rebalance loop, without the post-processing pass. This was rejected because:

1. It requires adding ~7 lines at each of 6 exit points (42 lines vs 37)
2. It interleaves daily recording with trading logic, making the loop harder to read
3. The post-processing approach keeps a clean separation: rebalance loop handles trades, `_build_daily_equity` handles valuation

---

## 4. What Must NOT Change (Invariants)

| Component | Must NOT change | Why |
|-----------|----------------|-----|
| Optimizer (`src/optimizer.py`) | No changes | Design constraint |
| `KMAX` | No changes | Design constraint |
| `dynamic_pool` | Must remain disabled | Design constraint |
| Trading logic (`execute_trades`) | No changes | Core simulation |
| `equity_series` (monthly) | Same values as before | Backward compatibility |
| `monthly_returns` computation | Same input (`equity_series`) | Backward compatibility |
| `max_drawdown` (monthly) | Same computation path | Backward compatibility |
| Summary CSV columns | No changes | Backward compatibility |
| Trades CSV | No changes | Backward compatibility |
| Index JSON fields | No additions required | Backward compatibility |

The only net-new visible artifact is the `daily_equity` and `daily_max_drawdown` fields in the snapshot JSON. All existing output files are unchanged.

---

## 5. Verification Plan

### 5.1 Automated invariant checks

After implementation, run the following checks:

```
Check 1: Monthly equity_series unchanged
  - Run: python paper_year_replay.py --start 2025-01-01 --end 2025-07-01 --kmax 4
  - Compare: equity_series values in snapshot against pre-change values
  - Expected: identical to 6 decimal places

Check 2: Daily equity at rebalance dates matches monthly
  - Extract: daily_equity entries where date == rebalance execution_date
  - Compare: against equity_series values (offset by 1 for initial capital)
  - Expected: match within 1 CNY (rounding)

Check 3: Daily max drawdown >= monthly max drawdown
  - Assert: daily_max_drawdown >= max_drawdown
  - Expected: always true (daily series sees more troughs)

Check 4: Daily equity count is reasonable
  - For a 6-month window: ~120 entries
  - For a 12-month window: ~242 entries
  - Should not be 0 or equal to monthly count

Check 5: No negative equity
  - Assert: all daily_equity["equity"] > 0
  - Expected: always true

Check 6: Monotonic at non-rebalance days for same holdings
  - Between rebalances: equity should only change due to price movements
  - Can verify: equity changes directionally with known index moves

Check 7: Summary CSV, trades CSV unchanged
  - Diff: pre-change vs post-change output files
  - Expected: identical (except snapshot JSON which has new fields)
```

### 5.2 Manual verification

1. **Plot daily equity vs monthly equity** -- visually confirm daily line passes through monthly dots
2. **Identify max drawdown date** in daily series -- verify it falls in a period of market stress
3. **Run K4 and K5 side-by-side** -- compare daily_max_drawdown values to assess if K4's monthly advantage holds at daily frequency

### 5.3 Regression test script

```bash
# Save baseline
python paper_year_replay.py --start 2025-01-01 --end 2025-07-01 --kmax 4
cp paper_trading/year_replay_2025-01-01_2025-07-01_raw_none_close_ns_k4_snapshot.json baseline_snapshot.json

# [Implement daily tracking]

# Run with daily tracking
python paper_year_replay.py --start 2025-01-01 --end 2025-07-01 --kmax 4

# Verify equity_series unchanged
python -c "
import json
base = json.load(open('baseline_snapshot.json'))
new = json.load(open('paper_trading/year_replay_2025-01-01_2025-07-01_raw_none_close_ns_k4_snapshot.json'))
assert base['equity_series'] == new['equity_series'], 'EQUITY_SERIES CHANGED!'
assert base['max_drawdown'] == new['max_drawdown'], 'MONTHLY MDD CHANGED!'
assert 'daily_equity' in new, 'daily_equity missing'
assert new['daily_max_drawdown'] >= new['max_drawdown'], 'Daily MDD < Monthly MDD'
print('ALL CHECKS PASSED')
"
```

---

## 6. Risk Assessment

| Risk | Severity | Likelihood | Mitigation |
|------|----------|------------|------------|
| State snapshot captures wrong holdings for a period | Medium | Low | Snapshot taken at every exit point; verification check 2 catches mismatches |
| Corporate actions in adjusted mode cause stale holdings in daily NAV | Medium | Medium | Defer adjusted-mode support; document as raw-mode-only for initial release |
| Performance degradation (loop over ~250 days) | Low | Low | `compute_total_equity()` is O(holdings); ~250 calls x ~5 holdings = negligible |
| `continue` without snapshot (missed exit point) | High | Low | Each of 6 exit points explicitly instrumented; verification check 4 detects gaps |
| Daily close price missing for some stocks | Low | Medium | `get_execution_prices` returns NaN for missing; `_get_price_dict` filters NaN; handled gracefully |
| Snapshot JSON file size increase | Low | Low | ~250 entries x ~60 bytes = ~15KB increase; negligible vs existing file size |

### 6.1 Known limitations (deferred)

1. **Adjusted valuation mode**: Corporate actions (dividends, splits) change holdings and cash mid-period. The current design assumes constant holdings between rebalances, which is only correct for `raw` mode. For `adjusted` mode, we would need to integrate the corporate action event timeline into the daily equity builder.

2. **No stop-loss intra-month**: The daily equity series is purely observational (mark-to-market). It does NOT trigger stop-loss checks intra-month. This is intentional to keep the enhancement minimal. Intra-month stop-loss is a separate feature.

3. **No transaction cost accrual**: Daily NAV does not deduct hypothetical transaction costs for marking purposes. This is consistent with industry practice (NAV = mark-to-market, not liquidation value).

---

## 7. Implementation Checklist

When implementation is authorized:

- [ ] Add `self.daily_equity = []` and `self._period_states = []` to `YearReplay.__init__`
- [ ] Add initial state snapshot after `trading_days` is computed
- [ ] Add `self._period_states.append(...)` at each of the 6 rebalance loop exit points
- [ ] Implement `_build_daily_equity()` method
- [ ] Call `_build_daily_equity()` after the rebalance loop
- [ ] Compute `daily_mdd` in `_save_outputs()`
- [ ] Add `daily_equity`, `daily_max_drawdown`, `daily_equity_count` to snapshot dict
- [ ] Run verification checks
- [ ] Run K4 and K5 with daily tracking enabled, compare daily drawdowns
- [ ] Update `PROJECT_STATUS.md` to reflect new capability

---

*Design completed by Agent B, 2026-05-14.*
