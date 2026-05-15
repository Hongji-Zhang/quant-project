# YearReplay Daily Equity Tracking -- Implementation Notes (Agent B Audit)

Audit date: 2026-05-14
Audit scope: `paper_year_replay.py` output format + existing snapshot compatibility

---

## 1. Current Snapshot Schema (all existing fields)

The snapshot JSON is built at `_save_outputs()` line 1280-1319. Every existing field is listed below with its access pattern in `print_summary()`:

| Field | Type | Access in summary | Safe on old snapshots? |
|-------|------|-------------------|----------------------|
| `valuation_mode` | str | `.get('valuation_mode', 'raw')` | YES |
| `execution_price` | str | `.get('execution_price', 'close')` | YES (missing in w1_99 snapshot, falls back) |
| `single_stop_loss` | float\|null | NOT accessed | YES (ignored) |
| `portfolio_stop_loss` | float\|null | NOT accessed | YES (ignored) |
| `winsorize_returns` | list\|null | NOT accessed | YES |
| `corporate_actions_applied` | int | `.get('corporate_actions_applied', 0)` | YES |
| `simulation_period` | obj | `snap['simulation_period']['start']` | **NO -- direct access** |
| `initial_capital` | float | `snap['initial_capital']` | **NO** |
| `final_equity` | float | `snap['final_equity']` | **NO** |
| `total_return` | float | `snap['total_return']` | **NO** |
| `cagr` | float | `snap['cagr']` | **NO** |
| `max_drawdown` | float | `snap['max_drawdown']` | **NO** (monthly) |
| `monthly_volatility` | float | NOT accessed | YES |
| `annualized_volatility` | float | `snap['annualized_volatility']` | **NO** |
| `annualized_return` | float | NOT accessed | YES |
| `sharpe_ratio` | float | `snap['sharpe_ratio']` | **NO** |
| `total_trades` | int | `snap['total_trades']` | **NO** |
| `total_cost` | float | `snap['total_cost']` | **NO** |
| `avg_invested_ratio` | float | `snap['avg_invested_ratio']` | **NO** |
| `max_single_weight` | float | `snap['max_single_weight']` | **NO** |
| `n_rebalances` | int | `snap['n_rebalances']` | **NO** |
| `n_feasible` | int | `snap['n_feasible']` | **NO** |
| `n_infeasible` | int | `snap['n_infeasible']` | **NO** |
| `negative_cash_events` | int | `snap['negative_cash_events']` | **NO** |
| `negative_holdings_events` | int | `snap['negative_holdings_events']` | **NO** |
| `non_integer_lot_events` | int | `snap['non_integer_lot_events']` | **NO** |
| `constraint_violations` | int | `snap['constraint_violations']` | **NO** |
| `stop_loss_events` | list | NOT accessed | YES |
| `stop_loss_trigger_count` | int | NOT accessed | YES |
| `final_holdings` | list | `.get('final_holdings', [])` | YES |
| `final_cash` | float | `snap['final_cash']` | **NO** |
| `monthly_returns` | list | NOT accessed | YES |
| `equity_series` | list | NOT accessed | YES |
| `bugs_found` | list | `.get('bugs_found')` | YES |
| `lookahead_risks` | list | `.get('lookahead_risks')` | YES |
| `valuation_comparison` | list | `.get('valuation_comparison')` | YES (only in "both" mode) |

Note: "**NO**" means a missing field would cause `KeyError`, but all existing snapshots have these fields (they are always written by `_save_outputs()`). The risk only arises if someone reads an OLD snapshot that was generated before a field was added to `_save_outputs()`.

---

## 2. New Fields to Add

```json
{
  "daily_max_drawdown": 0.2850,
  "daily_nav_points": 1207
}
```

- `daily_max_drawdown` (float): peak-to-trough drawdown computed from the daily equity series (daily mark-to-market). Will ALWAYS be >= `max_drawdown` (monthly sampled, lower bound).
- `daily_nav_points` (int): number of daily equity records tracked.

### New file: `*_daily_nav.csv`

Columns: `[date, equity, cash, market_value, drawdown]`

Naming follows `_build_output_basename()`:
```
paper_trading/year_replay_{start}_{end}_{mode}_{wr}_{exec}_{sl}_k{kmax}_daily_nav.csv
```

---

## 3. Backward Compatibility Assessment

### 3.1 Adding `daily_max_drawdown` and `daily_nav_points` to snapshot -- SAFE

- `print_summary()` does NOT currently read either field. It will silently ignore them.
- `run_audit()` uses `.get()` for all fields it reads. It will silently ignore them.
- Adding these fields to `_save_outputs()` will NOT break any existing reader.
- New runs will write both fields; old snapshots lack them.

### 3.2 Reading old snapshots that lack these fields -- SAFE (currently)

- Since no reader currently accesses `daily_max_drawdown`, old snapshots are handled fine.
- **CRITICAL**: If `print_summary()` is updated to display `daily_max_drawdown`, it MUST use:
  ```python
  daily_mdd = snap.get('daily_max_drawdown')
  if daily_mdd is not None:
      print(f"  最大回撤(日频): {daily_mdd*100:.2f}%")
  else:
      print(f"  最大回撤(日频): N/A")
  ```
  Do NOT use `snap['daily_max_drawdown']` (direct access) -- old snapshots lack this key and will raise `KeyError`.

### 3.3 `max_drawdown` (monthly) unchanged -- CONFIRMED

- The existing `max_drawdown` field at line 1295 of `_save_outputs()` is computed from `equity_series` (monthly rebalance dates only).
- `print_summary()` line 1413: `{snap['max_drawdown']*100:.2f}%` -- this stays untouched.
- The new `daily_max_drawdown` is a separate, parallel field.

### 3.4 `equity_series` (monthly) unchanged -- CONFIRMED

- Line 1317: `"equity_series": [round(e, 2) for e in equity_series]` -- this is the monthly series.
- The daily series goes ONLY into the new `*_daily_nav.csv` file.
- No conflict.

### 3.5 Trade records unchanged -- CONFIRMED

- `all_trades` is written to `*_trades.csv` (line 1221-1225). No change.

### 3.6 Replay index compatibility -- SAFE

- Index entries (lines 1352-1366) store a subset of snapshot fields.
- Adding `daily_max_drawdown` to the index entry is optional. If added, old index entries will lack it -- readers should use `.get()`.
- `print_summary()` reads the index ONLY to find the latest basename (lines 1376-1386), not to display stats. No risk.

### 3.7 Old snapshot with missing fields (w1_99 example) -- PRECEDENT

The oldest snapshot (`year_replay_2023-01-01_2026-01-01_adjusted_w1_99_k5_snapshot.json`) lacks these fields that later snapshots have:
- `execution_price`
- `single_stop_loss`
- `portfolio_stop_loss`

The `print_summary()` code handles these gracefully with `.get()`. This is the correct pattern to follow for `daily_max_drawdown`.

---

## 4. Field Interpretation Guide

| Metric | Sampling | What it measures | Caveat |
|--------|----------|-----------------|--------|
| `max_drawdown` | Monthly (rebalance dates only) | Peak-to-trough using end-of-rebalance equity | Underestimates true path drawdown. Only captures equity on ~12-57 points per run. |
| `daily_max_drawdown` | Daily (every trading day) | Peak-to-trough using daily mark-to-market | Closer to true maximum drawdown experienced by the portfolio. Should always satisfy: `daily_max_drawdown >= max_drawdown`. |
| `equity_series` | Monthly | Equity at each rebalance date | Used for existing Sharpe/vol calculation. |
| `*_daily_nav.csv` | Daily | Equity, cash, market_value, drawdown at each trading day | Used for detailed path analysis and true drawdown calculation. |

Example of the underestimation problem:
- If a portfolio drops 15% intra-month and recovers by month-end, the monthly `max_drawdown` may only register 3%, while `daily_max_drawdown` correctly records 15%.

---

## 5. `--summary` Display (Recommendation for Agent A)

Current display (line 1413):
```
最大回撤: 27.83%
```

Recommended new display (handles old snapshots gracefully):
```
最大回撤(月频): 27.83%
最大回撤(日频): 28.50%    (or "N/A" for old snapshots)
```

This makes the distinction explicit and never crashes.

Implementation sketch:
```python
# In print_summary(), after the existing max_drawdown line:
daily_mdd = snap.get('daily_max_drawdown')
if daily_mdd is not None:
    print(f"  最大回撤(日频): {daily_mdd*100:.2f}%")
else:
    print(f"  最大回撤(日频): N/A")
```

---

## 6. `run_audit()` Compatibility -- SAFE

`run_audit()` (lines 1455-1544) uses `.get(key, default)` for ALL fields it reads:
- `snap.get("negative_cash_events", 0)` -- safe
- `snap.get("negative_holdings_events", 0)` -- safe
- `snap.get("non_integer_lot_events", 0)` -- safe
- `snap.get("n_rebalances", 1)` -- safe
- `snap.get("n_feasible", 0)` -- safe
- `snap.get("constraint_violations", 0)` -- safe
- `snap.get("final_equity", 0)` -- safe

No changes needed. Adding `daily_max_drawdown` to audit is optional (would go as a separate check, e.g., verify `daily_max_drawdown >= max_drawdown`).

---

## 7. Summary of Verification

| Check | Status |
|-------|--------|
| `--summary` works on current snapshots | PASS (tested on k5 snapshot) |
| `--summary` won't crash with new fields | PASS (fields are silently ignored) |
| `--summary` won't crash on OLD snapshots missing new fields | PASS (as long as new fields are accessed via `.get()`) |
| `max_drawdown` (monthly) preserved | PASS |
| `equity_series` (monthly) preserved | PASS |
| All trade records preserved | PASS |
| New CSV file won't conflict | PASS (new filename suffix) |
| Replay index format compatible | PASS |
| `run_audit()` compatible | PASS (uses `.get()` everywhere) |

**Bottom line**: Adding `daily_max_drawdown`, `daily_nav_points`, and `*_daily_nav.csv` is fully backward-compatible. The only risk is if `print_summary()` is updated to display the new fields and uses direct key access instead of `.get()` -- that would crash when reading old snapshots. Use `.get()` and show "N/A" for missing values.
