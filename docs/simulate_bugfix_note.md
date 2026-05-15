# simulate.py Bugfix Note: UnboundLocalError on `date_strs`

## Bug Root Cause

**Variable:** `date_strs`
**Error:** `UnboundLocalError` -- referenced before assignment at line 84 (original numbering).

`date_strs` was used at line 84 as an argument to `_load_ohlcv_for_simulation()`:
```python
ohlcv_data = _load_ohlcv_for_simulation(SCRIPT_DIR, candidates, date_strs)
```

But `date_strs` was first assigned at the original line 100:
```python
date_strs = [str(d)[:10] for d in date_labels]
```

This assignment appeared *after* `date_labels` was already available (line 77), but was placed 16 lines too late -- after the OHLCV loading code that already needed it.

**Code path leading to crash:** The crash happened immediately upon entering `main()`, after loading data and prices. As soon as execution reached the OHLCV cache loading block (line 84), `date_strs` did not exist in the local scope, triggering the `UnboundLocalError`.

## Exact Fix

Two changes to `D:\量化交易\simulate.py`:

1. **Moved** `date_strs = [str(d)[:10] for d in date_labels]` from its original position (was line 100, inside the "定位起始日" section) **up** to line 83, immediately before the OHLCV loading block that references it.

2. **Removed** the duplicate assignment from the original location (line 100), so `date_strs` is assigned exactly once, at the correct position.

Result: `date_strs` is now defined at line 83, before its first use at line 86 (`_load_ohlcv_for_simulation`).
The variable remains identical in semantics -- only its position changed.

## Why the Fix Does Not Change Strategy Logic

- The variable `date_strs` is a pure data transformation (`str(d)[:10] for d in date_labels`), converting date formats for string matching.
- Moving its definition earlier has no effect on any computation downstream -- it is still the same list of strings produced from the same `date_labels` input.
- No trading logic, cost models, execution prices, optimizer parameters, or strategy behavior was altered.
- No new code paths were introduced; no existing code paths were removed.

## Smoke Test Result

```
$ python simulate.py --kmax 4 --trade-days 10

数据: 1233 个交易日 x 29 只股票
区间: 2021-04-07 ~ 2026-05-12
  OHLCV缓存: 15/29 只股票可用 (14 只缺失)
✓ OHLCV缓存已加载: next_open成交 + 涨跌停/流动性检查启用
模拟: 2024-01-02 -> 2024-01-15 (10天)
初始资金: 500,000 | T+1: 启用
...
============================================================
  模拟结果 (10天, 0笔成交, 0笔失败)
============================================================
```

- No `UnboundLocalError`
- OHLCV cache loaded successfully (proving execution passed line 86)
- Simulation completed normally through all phases (NAV, rebalance, output CSV files)
- Output files written to `output/` directory

## Files Changed

- `D:\量化交易\simulate.py` -- 2 lines changed (move + delete of same line)
