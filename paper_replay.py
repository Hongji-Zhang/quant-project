"""
Multi-day Paper Trading Replay v1.2

Replay portfolio rebalancing across historical windows with:
- Historical prices: real qfq close from OHLCV cache (primary), derived from returns (fallback)
- Configurable search method (continuous_repair recommended for speed)
- Per-window diagnostics: price source, feasible status, infeasible reason

Usage:
    python paper_replay.py --windows 2                          # default: continuous_repair
    python paper_replay.py --windows 2 --method exhaustive       # slower, global optimum
    python paper_replay.py --windows 2 --price-source derived    # force derived qfq fallback
    python paper_replay.py --summary                             # view replay history

Price sources:
    real_qfq    — actual qfq close prices from data/normalized/daily_ohlcv_qfq.csv
    derived_qfq — current_price / cumprod(1+returns[t+1:end]) (v1.1 behavior, fallback)
"""

import json
import os
import sys
import csv
import argparse
import yaml
import numpy as np
from datetime import datetime

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.data_reader import read_data, compute_covariance, read_latest_prices
from src.optimizer import optimize, build_wmap

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LEDGER_DIR = os.path.join(SCRIPT_DIR, "paper_trading")
REPLAY_CSV = os.path.join(LEDGER_DIR, "replay_ledger.csv")
REPLAY_JSON = os.path.join(LEDGER_DIR, "replay_snapshot.json")
LOT_SIZE = 100


def load_config():
    with open(os.path.join(SCRIPT_DIR, "holdings.yaml"), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def find_rebalance_dates(dates, n_windows, train_days=252):
    if len(dates) <= train_days + 21:
        return [(train_days, len(dates) - 1)]
    step = (len(dates) - train_days) // n_windows
    points = []
    for i in range(n_windows):
        end_idx = min(train_days + (i + 1) * step, len(dates) - 1)
        start_idx = max(0, end_idx - train_days)
        if end_idx - start_idx >= 60:
            points.append((start_idx, end_idx))
    return points


def load_qfq_close_cache(cache_path):
    """Load qfq OHLCV cache into a lookup: dict[code] -> DataFrame indexed by date with 'close'.

    Returns None if cache missing or unreadable.
    """
    import pandas as pd
    if not os.path.exists(cache_path):
        return None
    try:
        df = pd.read_csv(cache_path, encoding="utf-8", dtype={"code": str})
        if df.empty:
            return None
        df["date"] = pd.to_datetime(df["date"])
        result = {}
        for code, grp in df.groupby("code"):
            result[code] = grp.set_index("date").sort_index()[["close"]]
        return result
    except Exception as e:
        print(f"  警告: 加载 qfq 缓存失败 {cache_path} — {e}")
        return None


def get_real_qfq_prices(qfq_cache, target_date, candidates):
    """Extract real qfq close prices for each candidate on target_date.

    Uses nearest available date (≤target_date) if exact date missing.

    Args:
        qfq_cache: dict[code -> DataFrame] from load_qfq_close_cache()
        target_date: str 'YYYY-MM-DD'
        candidates: list of ticker strings

    Returns:
        np.array of length N, with nan for missing stocks.
    """
    from src.fetcher import TICKER_TO_CODE
    import pandas as pd
    target_dt = pd.Timestamp(target_date)
    prices = np.full(len(candidates), np.nan)
    for i, ticker in enumerate(candidates):
        code = TICKER_TO_CODE.get(ticker, None)
        if code is None or code not in qfq_cache:
            continue
        close_s = qfq_cache[code]["close"]
        # nearest date ≤ target
        mask = close_s.index <= target_dt
        if not mask.any():
            continue
        prices[i] = float(close_s[mask].iloc[-1])
    return prices


def compute_historical_prices(returns, date_idx, current_prices):
    """Derive qfq-adjusted prices at date_idx from cumulative returns (fallback).

    price[t] = current_price / cumprod(1 + returns[t+1 : end])
    Used when real qfq cache is unavailable.
    """
    N = returns.shape[1]
    hist_prices = np.full(N, np.nan)
    if date_idx >= returns.shape[0] - 1:
        return current_prices.copy()
    future_rets = returns[date_idx + 1:, :]
    cum_growth = np.cumprod(1.0 + future_rets, axis=0)
    last_growth = cum_growth[-1, :]
    last_growth[last_growth == 0] = 1.0
    hist_prices = current_prices / last_growth
    return hist_prices


def run_replay_window(config, returns, candidates, dates, start_idx, end_idx,
                      prev_holdings=None, total_asset=500000.0, search_method="continuous_repair",
                      time_budget=30, current_prices=None, qfq_cache=None, meta=None):
    """Run optimization on one window, return (record_or_None, diagnostics_dict)."""
    N = len(candidates)
    train_returns = returns[start_idx:end_idx + 1, :]
    date_label = dates[end_idx]

    mu = np.mean(train_returns, axis=0)
    mu = np.nan_to_num(mu, nan=0.0)
    sigma = compute_covariance(train_returns, method="sample")

    # Compute historical prices for this window date
    # Priority: real_qfq (OHLCV cache) > derived_qfq (cumprod fallback) > none
    prices = None
    price_source = "none"

    if qfq_cache is not None:
        prices = get_real_qfq_prices(qfq_cache, date_label, candidates)
        if not np.all(np.isnan(prices)):
            price_source = "real_qfq"
        else:
            prices = None

    if prices is None and current_prices is not None:
        prices = compute_historical_prices(returns, end_idx, current_prices)
        price_source = "derived_qfq"

    # Build config for this window
    if prev_holdings:
        positions = []
        for ticker, shares in prev_holdings.items():
            if ticker in candidates:
                idx = candidates.index(ticker)
                px = float(prices[idx]) if prices is not None and idx < len(prices) and not np.isnan(prices[idx]) else 1.0
                positions.append({
                    "ticker": ticker, "shares": shares,
                    "market_value": float(shares * px),
                })
        config["portfolio"]["positions"] = positions
    else:
        config["portfolio"]["positions"] = []

    config["portfolio"]["total_asset_value"] = total_asset
    config["parameters"]["kmax"] = 5
    config["optimizer"]["integer_search_method"] = search_method
    config["optimizer"]["time_budget_seconds"] = time_budget

    wmap = build_wmap(candidates, config)
    params = config["parameters"]

    # Diagnose reasons for infeasibility
    result = optimize(mu, sigma, wmap, config, prices=prices, return_diagnostics=True)

    diag = {
        "date": str(date_label),
        "train_start": str(dates[start_idx]),
        "train_end": str(dates[end_idx]),
        "search_method": search_method,
        "time_budget": time_budget,
        "price_source": price_source,
        "price_date": str(dates[end_idx]),
        "n_candidates": N,
    }

    if result is None or result.get("status") == "infeasible" or "weights_full" not in result:
        stats = result.get("optimizer_stats", {}) if result else {}
        diag["feasible"] = False
        diag["infeasible_reason"] = ", ".join(
            f"{k}={v}" for k, v in stats.items()
            if k.endswith("_rejected") and v > 0
        ) or "no_solution"
        diag["rejection_stats"] = json.dumps({
            k: v for k, v in stats.items() if k.endswith("_rejected")
        }, ensure_ascii=False)
        return None, diag

    weights = result.get("weights_full", np.zeros(N))
    lots = result.get("lots_full")
    held = [(i, w) for i, w in enumerate(weights) if w > 0.001]
    held.sort(key=lambda x: -x[1])

    invested = result.get("invested_amount", sum(w * total_asset for _, w in held))
    post_cash = result.get("post_cash", result.get("cash_remainder",
        total_asset - invested))

    holdings_after = {}
    selected_tickers = []
    if lots is not None:
        for j, i in enumerate(result.get("indices", [])):
            ticker = candidates[i]
            holdings_after[ticker] = int(lots[i]) * LOT_SIZE
            selected_tickers.append(ticker)
    else:
        for i, w in held:
            ticker = candidates[i]
            shares = int(w * total_asset) // LOT_SIZE * LOT_SIZE
            holdings_after[ticker] = shares
            selected_tickers.append(ticker)

    record = {
        "date": str(date_label),
        "train_start": str(dates[start_idx]),
        "train_end": str(dates[end_idx]),
        "price_source": price_source,
        "price_date": str(dates[end_idx]),
        "search_method": search_method,
        "time_budget": time_budget,
        "feasible": True,
        "infeasible_reason": "",
        "total_asset": total_asset,
        "invested": round(invested, 2),
        "post_cash": round(post_cash, 2),
        "total_equity": round(invested + post_cash, 2),
        "n_stocks_held": len(held),
        "selected_tickers": ",".join(selected_tickers),
        "holdings": json.dumps(holdings_after, ensure_ascii=False),
        "sharpe": round(result.get("objective", 0), 6),
        "expected_return": round(result.get("expected_return", 0), 6),
        "risk": round(result.get("risk", 0), 6),
        "turnover": round(result.get("turnover", 0), 6),
        "optimizer_diag": json.dumps(result.get("optimizer_diag", {}), ensure_ascii=False),
        # Audit trail metadata (same across all windows)
        "meta_data_file": meta.get("data_file", "") if meta else "",
        "meta_pipeline_price_source": meta.get("pipeline_price_source", "") if meta else "",
        "meta_pipeline_price_date": meta.get("pipeline_price_date", "") if meta else "",
        "meta_n_trading_days": meta.get("n_trading_days", "") if meta else "",
        "meta_n_candidates": meta.get("n_candidates", "") if meta else "",
        "meta_n_prices_available": meta.get("n_prices_available", "") if meta else "",
    }
    diag["feasible"] = True
    diag["infeasible_reason"] = ""
    return record, diag


def append_replay(record):
    """Append replay record with schema migration, dedup by (date, price_source, search_method)."""
    os.makedirs(LEDGER_DIR, exist_ok=True)
    new_fields = list(record.keys())
    key_cols = ("date", "price_source", "search_method")
    new_key = tuple(str(record.get(c, "")) for c in key_cols)
    existing = []
    existing_fields = []

    if os.path.exists(REPLAY_CSV):
        with open(REPLAY_CSV, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            existing_fields = reader.fieldnames or []
            for r in reader:
                ek = tuple(str(r.get(c, "")) for c in key_cols)
                if ek != new_key:
                    existing.append(r)

    all_fields = list(dict.fromkeys(existing_fields + new_fields))

    with open(REPLAY_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=all_fields, extrasaction='ignore')
        w.writeheader()
        for r in existing:
            w.writerow(r)
        w.writerow(record)


def write_replay_snapshot(records, meta=None):
    os.makedirs(LEDGER_DIR, exist_ok=True)
    snapshot = {"windows": records}
    if meta:
        snapshot["metadata"] = meta
    with open(REPLAY_JSON, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)


def load_replay():
    if not os.path.exists(REPLAY_CSV):
        return []
    rows = []
    with open(REPLAY_CSV, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows


def print_summary(rows):
    if not rows:
        print("replay ledger 为空")
        return
    print(f"Replay Ledger — {len(rows)} windows")
    print("-" * 60)
    for r in rows:
        feas = "✓" if r.get("feasible") == "True" else "✗"
        print(f"  [{feas}] {r['date']}: {r.get('n_stocks_held',0)} stocks, "
              f"equity=¥{float(r.get('total_equity',0)):,.0f}, "
              f"method={r.get('search_method','?')}, "
              f"price={r.get('price_source','?')}")
    # Show audit trail metadata from latest record
    latest = rows[-1]
    if latest.get("meta_data_file"):
        print(f"  ---")
        print(f"  data_file:   {latest.get('meta_data_file', '')}")
        print(f"  pipeline_src:{latest.get('meta_pipeline_price_source', '')}")
        print(f"  pipeline_dt: {latest.get('meta_pipeline_price_date', '')}")
        print(f"  n_days:      {latest.get('meta_n_trading_days', '')}")
        print(f"  candidates:  {latest.get('meta_n_candidates', '')}")
        print(f"  n_prices:    {latest.get('meta_n_prices_available', '')}")


def main():
    parser = argparse.ArgumentParser(description="Multi-day Paper Trading Replay v1.1")
    parser.add_argument("--windows", type=int, default=2, help="number of rebalance windows")
    parser.add_argument("--train-days", type=int, default=252, help="training days per window")
    parser.add_argument("--method", default="continuous_repair",
                        help="search method: exhaustive | continuous_repair")
    parser.add_argument("--time-budget", type=int, default=30, help="time budget per window (seconds)")
    parser.add_argument("--price-source", default="auto",
                        help="auto (real_qfq if cache available) | real_qfq | derived_qfq")
    parser.add_argument("--summary", action="store_true", help="print replay history")
    args = parser.parse_args()

    if args.summary:
        print_summary(load_replay())
        return

    config = load_config()
    candidates = config["candidates"]
    total_asset = config["portfolio"]["total_asset_value"]
    data = read_data(os.path.join(SCRIPT_DIR, "fetched_data.xlsx"), candidates)

    dates = data["dates"]
    returns = data["returns"]
    n = len(dates)

    # Load current prices for historical price derivation (fallback)
    prices_path = os.path.join(SCRIPT_DIR, "prices.json")
    try:
        current_prices = read_latest_prices(prices_path, candidates)
    except Exception:
        current_prices = None

    # Load real qfq OHLCV cache for historical prices (primary)
    qfq_cache = None
    if args.price_source in ("auto", "real_qfq"):
        qfq_cache_path = os.path.join(
            SCRIPT_DIR, "data", "normalized", "daily_ohlcv_qfq.csv")
        qfq_cache = load_qfq_close_cache(qfq_cache_path)
        if qfq_cache is not None:
            n_codes = len(qfq_cache)
            print(f"  qfq cache loaded: {n_codes} stocks")
        elif args.price_source == "real_qfq":
            print("  ERROR: --price-source real_qfq but cache unavailable")
            return
    if args.price_source == "derived_qfq":
        qfq_cache = None

    windows = find_rebalance_dates(dates, args.windows, args.train_days)
    print(f"Replay v1.2: {args.method}, {args.windows} windows, "
          f"{args.time_budget}s budget/window")
    print(f"  data: {n} days ({dates[0]} → {dates[-1]})")
    price_label = "real_qfq" if qfq_cache else ("derived_qfq" if current_prices is not None else "none")
    print(f"  price source: {price_label}")
    print()

    # Build global metadata for audit trail
    n_prices = 0 if current_prices is None else int((~np.isnan(current_prices)).sum())
    replay_meta = {
        "data_file": "fetched_data.xlsx",
        "pipeline_price_source": "prices.json" if current_prices is not None else "none",
        "pipeline_price_date": str(dates[-1]) if dates else None,
        "n_trading_days": len(dates),
        "n_candidates": len(candidates),
        "n_prices_available": n_prices,
    }

    prev_holdings = None
    records = []
    diags = []
    feasible_count = 0

    for wi, (start_idx, end_idx) in enumerate(windows):
        date_label = dates[end_idx]
        print(f"  Window {wi + 1}: train [{dates[start_idx]} .. {dates[end_idx]}], "
              f"rebalance @ {date_label}")

        record, diag = run_replay_window(
            config, returns, candidates, dates, start_idx, end_idx,
            prev_holdings=prev_holdings, total_asset=total_asset,
            search_method=args.method, time_budget=args.time_budget,
            current_prices=current_prices,
            qfq_cache=qfq_cache,
            meta=replay_meta,
        )
        diags.append(diag)

        if record is None:
            print(f"    -> INFEASIBLE ({diag.get('infeasible_reason', '?')})")
            continue

        feasible_count += 1
        append_replay(record)
        records.append(record)

        prev_holdings = json.loads(record["holdings"])
        total_asset = record["total_equity"]
        print(f"    -> {record['n_stocks_held']} stocks ({record['selected_tickers']}), "
              f"equity=¥{record['total_equity']:,.0f}, "
              f"sharpe={record['sharpe']:.4f}, "
              f"price_src={record['price_source']}")

    if records:
        write_replay_snapshot(records, meta=replay_meta)
        print(f"\nReplay complete: {feasible_count}/{len(windows)} windows feasible")
        print(f"  Ledger: {REPLAY_CSV}")
        print(f"  Snapshot: {REPLAY_JSON}")
    else:
        print("\nReplay: all windows INFEASIBLE")
        print("  Try: --method continuous_repair --time-budget 60")

    # Print diagnostic summary
    print(f"\n── Per-window Diagnostics ──")
    for d in diags:
        feas = "✓" if d.get("feasible") else "✗"
        print(f"  [{feas}] {d['date']}: method={d['search_method']}, "
              f"price_src={d['price_source']}, "
              f"reason={d.get('infeasible_reason', 'feasible')}")


if __name__ == "__main__":
    main()
