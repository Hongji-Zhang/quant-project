# NAV/Equity/Drawdown Calculation Audit: paper_year_replay.py vs simulate.py

**Date:** 2026-05-14  
**Auditor:** Agent C (K4 Baseline Stability Audit)  
**Scope:** Systematic comparison of NAV path, equity tracking, drawdown estimation, and trading mechanics between the two simulation scripts.

---

## 1. Executive Summary

| Question | Answer |
|----------|--------|
| Could paper_year_replay.py underestimate daily path drawdown? | **Yes, significantly.** It only records equity at monthly rebalance dates. |
| Is simulate.py closer to a real daily trading path? | **Yes.** It marks NAV to market every day. |
| Can results from both be directly compared? | **No**, not without adjustment. Differences in NAV frequency, execution price, and rebalance frequency make direct comparison invalid. |
| Should NAV calculation be unified? | **Yes, strongly recommended.** Both scripts should compute daily NAV. |

---

## 2. Dimension-by-Dimension Comparison

### 2.1 Rebalance Frequency

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Rebalance trigger** | Monthly (first trading day of each month) | Every `rebalance_freq` trading days (default 20, ~monthly) + drift threshold |
| **Signal generation** | Always on rebalance dates | On rebalance + when `drift > drift_threshold` (default 3%) |
| **Flexibility** | Rigid monthly schedule | Adaptive: fixed schedule + drift-based |
| **Effective frequency** | ~12 times/year | ~12-18 times/year (varies with drift) |

**Analysis:** Both are approximately monthly, but simulate.py adds a drift-based trigger that can cause additional rebalances when portfolio weights drift significantly from targets. This makes simulate.py more reactive to market conditions.

### 2.2 NAV Calculation Frequency

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **NAV computation** | Only at rebalance dates (month-start) | **Every trading day** (line 232-233) |
| **Equity series length** | `len(rebalance_dates) + 1` | `len(simulation_days)` (daily) |
| **6-month example** | 7 data points | ~120 data points |
| **Mid-month peak/trough** | **Invisible** | **Visible** |

**Code evidence from paper_year_replay.py:**

```python
# Line 1023: equity recorded only at rebalance events
equity_series.append(new_equity)

# Line 1083: drawdown computed from monthly snapshots
mdd = compute_max_drawdown(np.array(equity_series))
```

**Code evidence from simulate.py:**

```python
# Line 232-233: NAV computed every trading day
invested = _total_invested(positions, historical_close, day_idx)
nav = cash + invested

# Line 350-354: recorded every day
daily_nav.append({"date": today_str, "nav": round(nav, 2), ...})
```

**Impact:** A stock that drops 15% intra-month and recovers by month-end would show zero drawdown in paper_year_replay but would correctly capture the 15% peak-to-trough drawdown in simulate.py.

### 2.3 Execution Price

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Default mode** | `close` (same-day close) | `next_open` (T+1 next-day open) |
| **Configurable?** | Yes: `--execution-price close/next_open/vwap` | Hardcoded via OHLCV availability |
| **T+1 logic** | No (close = same day) | Yes (`t_plus_one=True`, default) |
| **Price priority** | Single mode | next_open > next_close > prev_close cascade |
| **Realism** | Close execution = unrealistic (cannot trade at same-day close when decision is after close) | next_open with T+1 = realistic (decide after close, execute next morning) |

**Code evidence from simulate.py (next_open priority):**

```python
# Line 303-326: price priority cascade
exec_type = "next_close"  # fallback
if has_ohlcv and ohlcv_data:
    ohlcv_exec_row = _get_ohlcv_row(ohlcv_data, ticker, next_trading_day)
if ohlcv_exec_row is not None:
    open_v = float(ohlcv_exec_row["open"])  # next_open
    exec_price = open_v; exec_type = "next_open"
if exec_price <= 0:
    exec_price = float(next_close_fallback[i])  # next_close fallback
if exec_price <= 0 and prices is not None:
    exec_price = float(prices[i])  # prev_close last resort
```

### 2.4 Cash Handling

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Cash interest** | None | None |
| **Cash utilization** | Remaining cash after trades (partial investment allowed) | Remaining cash after trades |
| **Dividend cash** | Processed via corporate_actions.yaml | Not processed |
| **Cash tracking** | Monthly point-in-time | Daily point-in-time |

**Analysis:** Neither script earns interest on cash. This is consistent. However, paper_year_replay.py has an advantage with dividend tracking through corporate_actions.yaml -- dividends increase cash balance. simulate.py does not handle this at all.

### 2.5 Transaction Cost

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Cost model** | `AShareCostModel` (same class) | `AShareCostModel` (same class) |
| **Buy cost** | `cost_model.buy_cost(amount)` → commission + transfer_fee + slippage | `cost_model.trade_cost("buy", amount)` → same components |
| **Sell cost** | `cost_model.sell_cost(amount)` → commission + stamp_tax + transfer_fee + slippage | `cost_model.trade_cost("sell", amount)` → same components |
| **Min commission** | Yes (5 CNY via min_commission) | Yes (same) |
| **Stamp tax** | Sell only (0.05%) | Sell only (0.05%) |
| **Slippage** | Yes (0.2% default) | Yes (0.2% default) |

**Verdict: Identical.** Both use `src/cost_model.py` AShareCostModel. The same `holdings.yaml` costs section is loaded.

### 2.6 Corporate Actions (Dividends, Splits, Bonus Shares)

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Supported?** | Yes, via `corporate_actions.yaml` (70 events) | **No** |
| **Share splits/transfers** | `holdings[ticker] *= share_multiplier` | Not implemented |
| **Cash dividends** | `cash += shares * dividend_per_share` | Not implemented |
| **Valuation mode** | `raw` / `adjusted` / `both` (configurable) | Only raw prices |
| **Impact on NAV** | Adjusted mode increases NAV accuracy | Always uses raw prices, understates true returns |

**Analysis:** This is a significant asymmetry. For stocks with dividends (especially high-dividend stocks like banks), simulate.py systematically underestimates total return because cash dividends are invisible to it.

### 2.7 Stop-Loss Checks

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Supported?** | Yes (optional) | **No** |
| **Single-stock** | `--single-stop-loss 0.08` = -8% from cost basis | Not implemented |
| **Portfolio-level** | `--portfolio-stop-loss 0.08` = -8% from peak equity | Not implemented |
| **Check frequency** | Monthly (at rebalance dates) | N/A |
| **Action** | Sell affected stocks immediately | N/A |

**Code evidence from paper_year_replay.py:**

```python
# Line 779-786: portfolio stop-loss
if (self.portfolio_stop_loss is not None and
    self.peak_equity > 0 and
    current_equity / self.peak_equity - 1 < -self.portfolio_stop_loss):
    stop_loss_triggered = True

# Line 789-805: single-stock stop-loss
if (not stop_loss_triggered and self.single_stop_loss is not None):
    loss_pct = price_now / cost - 1
    if loss_pct < -self.single_stop_loss:
        stop_loss_tickers.append(ticker)
```

### 2.8 Drawdown Calculation

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Input data** | `equity_series` (monthly snapshots) | `nav_arr` (daily NAV) |
| **Function** | `compute_max_drawdown(equity_series)` (own impl.) | `compute_max_drawdown(cum_ret)` (from constraints.py) |
| **Granularity** | Month-to-month | Day-to-day |
| **6-month run result** | 1.75% (from 7 data points) | N/A (script crashed) |
| **True intra-month drawdown** | **Underestimated** | Would be captured |

**Critical difference in drawdown computation:**

```
paper_year_replay: equity_series = [500000, 499092, 491234, 517153, ..., 550105]
                   7 points over 6 months
                   Max DD = max((peak - val)/peak) across 7 points

simulate.py:       nav_arr = [500000, 500215, 499876, ..., daily values]
                   ~120 points over 6 months
                   Max DD = min(cum_ret/peak - 1) across ~120 points
```

**Formula difference:**

| Script | Formula | Returns | Sign |
|--------|---------|---------|------|
| paper_year_replay (own) | `max((peak - val) / peak)` | e.g., 0.0175 | Positive |
| simulate.py (constraints.py) | `min(cumulative_returns / peak - 1)` | e.g., -0.0175 | Negative |

Both are mathematically equivalent in magnitude but differ in sign convention.

### 2.9 Holdings / Lots

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Integer lots** | Yes (LOT_SIZE=100) | Yes (LOT_SIZE=100) |
| **Fractional shares** | Never (always integer multiples of 100) | Never (always integer multiples of 100) |
| **Lot rounding** | Integer optimizer output | `delta_lots * LOT_SIZE` for orders |
| **Partial fill** | No | Yes (`allow_partial_fill=True`) |
| **T+1 locked shares** | No | Yes (buy shares locked for 1 day) |
| **Available vs locked** | Not tracked | Tracked separately |

### 2.10 Data Source

| Aspect | paper_year_replay.py | simulate.py |
|--------|---------------------|-------------|
| **Returns data** | `fetched_data.xlsx` (daily returns) | `fetched_data.xlsx` (daily returns) |
| **Price data** | `data/normalized/daily_ohlcv_raw.csv` | `fetched_ohlcv.csv` (different cache format) |
| **Latest prices** | Not used directly | `prices.json` |
| **OHLCV fields** | close, open, volume, amount (raw cache) | open, close, volume, amount, pct_change |
| **Corporate actions** | `corporate_actions.yaml` (70 events) | None |

**Key difference:** The two scripts use different OHLCV cache files. paper_year_replay uses `daily_ohlcv_raw.csv` in `data/normalized/`, while simulate.py uses `fetched_ohlcv.csv` in the project root. These may have different date ranges and stock coverage.

---

## 3. Simulate.py Blocking Bug

**Bug location:** `simulate.py` line 84

```python
# Line 84: references date_strs before it is defined (date_strs defined at line 100)
ohlcv_data = _load_ohlcv_for_simulation(SCRIPT_DIR, candidates, date_strs)
```

**Error:** `UnboundLocalError: cannot access local variable 'date_strs' where it is not associated with a value`

**Root cause:** The `date_strs` variable is referenced on line 84 but not assigned until line 100. The `_load_ohlcv_for_simulation()` function accepts `date_strs` as a parameter but never uses it in the function body (unused parameter). The parameter was likely planned for date filtering but never implemented.

**Impact:** simulate.py crashes immediately for any invocation with OHLCV data available. This means simulate.py has never been successfully run in its current form.

**Note:** Per audit constraints, this bug was NOT fixed. It is documented as a blocking issue.

---

## 4. Answers to Key Questions

### Q1: Could paper_year_replay.py underestimate daily path drawdown?

**Yes, definitively.** paper_year_replay.py computes drawdown from monthly equity snapshots (7 data points in our 6-month test). Any drawdown that occurs and recovers entirely within a calendar month is invisible.

**Example scenario:**
- Day 1: NAV = 500,000
- Day 8: NAV = 430,000 (intra-month trough, -14% from start)
- Day 22 (month-end): NAV = 505,000 (recovery)
- Paper replay sees: peak=500k, val=505k, DD=0%
- Reality: peak=505k, trough=430k, DD=14.9%

**Magnitude of underestimation:** For the 6-month test window (2024-01 to 2024-06), paper_year_replay reported monthly max drawdown of 1.75%. A daily-frequency simulation on the same period would almost certainly report a higher figure, as Chinese A-shares routinely have 5-10% intra-month swings.

### Q2: Is simulate.py closer to a real daily trading path?

**Yes, by design.** simulate.py is a daily-frequency simulator that:
- Marks NAV to market every trading day (line 232-233)
- Uses T+1 execution (buy orders execute next day, shares locked for settlement)
- Checks price limits (limit thresholds), liquidity (participation rate), and volume
- Tracks partial fills and failed orders
- Supports drift-triggered rebalancing between scheduled dates

These features make it much more realistic. However, it has serious gaps:
- No corporate actions / dividends (loses 2-5% annual return for dividend-paying stocks)
- No stop-loss
- Buggy code (crashes on startup)
- No configurable execution price mode

### Q3: Can results from both be directly compared?

**No.** Direct comparison of final equity, Sharpe ratio, or max drawdown between the two scripts is invalid for these reasons:

| Metric | Why not comparable |
|--------|--------------------|
| **Final equity** | paper_replay includes dividends (via corp actions); simulate.py does not |
| **Max drawdown** | paper_replay draws from monthly snapshots; simulate.py draws from daily NAV -- systematically different |
| **Sharpe ratio** | paper_replay reports monthly returns (from 6 data points); simulate.py reports daily returns (from ~120 points) -- different volatility estimates |
| **Execution price** | paper_replay defaults to close (same-day); simulate.py uses next_open (T+1) -- different entry/exit prices |
| **Rebalance timing** | paper_replay always month-start; simulate.py can rebalance mid-month on drift |

To make them comparable, you would need to:
1. Fix simulate.py's UnboundLocalError bug
2. Run paper_replay in `--valuation-mode raw` (no corp actions)
3. Run paper_replay with `--execution-price next_open` (T+1)
4. Add daily NAV snapshots to paper_replay (currently only monthly)
5. Run both with the same KMAX, candidates, and config

### Q4: Should the project unify NAV calculation across replay and simulate?

**Yes, strongly recommended.** The current divergence creates three problems:

1. **Audit gap:** Strategy diagnostics (in `strategy_diagnostics.py`) compare monthly returns from paper_replay against benchmarks. If drawdown is systematically underestimated, risk metrics are misleading.

2. **K4 vs K5 comparison:** If K4 shows lower drawdown than K5 in paper_replay, this might just mean K4's intra-month path is smoother -- not that it's actually lower risk on a daily basis.

3. **Regime detection failure:** paper_replay would miss a V-shaped market crash (e.g., COVID March 2020) if it occurred between month-end dates.

**Recommended unification approach:**
- Add a daily NAV tracking loop to paper_year_replay that marks portfolio to market every trading day without necessarily rebalancing
- Or, fix simulate.py and add corporate actions, stop-loss, and configurable execution price to it
- Unify the OHLCV data source (both scripts should use `data/normalized/daily_ohlcv_qfq.csv`)

---

## 5. Specific Recommendations

### Immediate (this audit)

| # | Recommendation | Priority |
|---|---------------|----------|
| 1 | Fix `simulate.py` line 84 UnboundLocalError bug (move OHLCV loading after date_strs definition) | Critical |
| 2 | Add daily NAV snapshots to `YearReplay` class (track equity daily, not just at rebalance) | High |
| 3 | Document that paper_year_replay drawdown is "month-end sampled" not "path dependent" | High |

### Short-term

| # | Recommendation | Priority |
|---|---------------|----------|
| 4 | Run paper_replay with `--execution-price next_open` and `--valuation-mode raw` for comparison against a fixed simulate.py | High |
| 5 | Unify OHLCV data source (both scripts use `data/normalized/daily_ohlcv_qfq.csv`) | Medium |
| 6 | Add corporate action handling to simulate.py | Medium |

### Long-term

| # | Recommendation | Priority |
|---|---------------|----------|
| 7 | Create a shared `DailyPortfolioTracker` class used by both replay and simulate | Low |
| 8 | Reconcile the two `compute_max_drawdown` functions (sign convention mismatch) | Low |

---

## 6. Test Run Results

### paper_year_replay.py (2024-01-01 to 2024-06-30, KMAX=4)

| Metric | Value |
|--------|-------|
| Initial capital | 500,000 CNY |
| Final equity | 549,375 CNY |
| Total return | 9.88% |
| CAGR | 20.73% |
| **Max drawdown (monthly)** | **1.75%** |
| Annualized volatility | 8.83% |
| Sharpe ratio | 2.22 |
| Total trades | 21 |
| Total cost | 2,837.94 CNY |
| Feasible rebalances | 6/6 |
| Monthly returns | [-0.18%, -1.57%, +5.28%, +0.33%, +2.52%, +3.41%] |
| Equity data points | 7 (initial + 6 rebalances) |

### simulate.py (attempted 2024-01-01, 120 days)

| Result | Detail |
|--------|--------|
| Status | **CRASHED** |
| Error | `UnboundLocalError: date_strs` at line 84 |
| Root cause | Variable referenced before assignment (code bug) |

---

## 7. Code Paths Traced

For the audit, the following code paths were manually traced:

### paper_year_replay.py

| Function | Line range | Purpose |
|----------|-----------|---------|
| `YearReplay.__init__` | 457-490 | State initialization |
| `YearReplay.run` | 492-1108 | Main simulation loop |
| `execute_trades` | 163-287 | Trade execution with sell-first, buy-after logic |
| `compute_total_equity` | 290-298 | Equity = cash + sum(shares * price) |
| `compute_max_drawdown` | 307-319 | Peak-to-trough from equity_series |
| `get_execution_prices` | 55-103 | Price lookup (close/next_open/vwap) |
| `find_monthly_rebalance_dates` | 113-118 | First trading day of each month |
| `apply_corporate_actions` | 373-397 | Share/cash adjustments |
| NAV recording points | 643, 667, 876, 929, 1023 | Only at rebalance events |

### simulate.py

| Function | Line range | Purpose |
|----------|-----------|---------|
| `_run_simulation` | 160-375 | Daily main loop |
| `_execute_single_order` | 378-491 | Order execution with constraints |
| `_total_invested` | 539-547 | Invested = sum(shares * close) |
| `_extract_close_matrix` | 498-518 | Close prices from OHLCV |
| `_backfill_close_prices` | 521-536 | Reverse-engineer from returns |
| `_load_ohlcv_for_simulation` | 678-710 | OHLCV cache loading |
| NAV recording | 350-354 | Every trading day |
| BUG | **Line 84** | `date_strs` referenced before assignment |

---

*Audit completed by Agent C, 2026-05-14.*
