"""
Returns noise diagnostics — analyze extreme values in daily returns.

Reports per-ticker min/max/P1/P99/P2.5/P97.5, counts obs clipped at each
winsorization threshold, and identifies stocks with most extreme returns.

Usage:
  python returns_noise_diagnostics.py
  python returns_noise_diagnostics.py --start 2023-01-01 --end 2026-01-01
"""

import argparse
import os

import numpy as np
import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RETURNS_PATH = os.path.join(SCRIPT_DIR, "fetched_data.xlsx")
CORP_ACTIONS_YAML = os.path.join(SCRIPT_DIR, "corporate_actions.yaml")


def load_returns(data_path, start=None, end=None):
    """Load daily returns from fetched_data.xlsx."""
    from src.data_reader import read_data, peek_data_tickers
    tickers = peek_data_tickers(data_path)
    data = read_data(data_path, tickers)
    dates = pd.to_datetime(data["dates"])
    returns_arr = data["returns"]
    stock_names = data["stock_names"]
    df = pd.DataFrame(returns_arr, columns=stock_names, index=dates)
    if start:
        df = df[df.index >= pd.Timestamp(start)]
    if end:
        df = df[df.index <= pd.Timestamp(end)]
    return df


def main():
    parser = argparse.ArgumentParser(description="Returns noise diagnostics")
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="2026-01-01")
    args = parser.parse_args()

    if not os.path.exists(RETURNS_PATH):
        print(f"ERROR: {RETURNS_PATH} not found")
        return

    returns = load_returns(RETURNS_PATH, args.start, args.end)
    tickers = returns.columns.tolist()
    n_days = len(returns)
    print(f"Returns matrix: {n_days} days x {len(tickers)} stocks")
    print(f"Date range: {returns.index[0].strftime('%Y-%m-%d')} ~ {returns.index[-1].strftime('%Y-%m-%d')}")
    print()

    # Global stats
    vals = returns.values.flatten()
    vals = vals[~np.isnan(vals)]
    print("=== Global Returns Distribution ===")
    pcts = [0, 0.5, 1.0, 2.5, 5.0, 95.0, 97.5, 99.0, 99.5, 100]
    for p in pcts:
        print(f"  P{p:5.1f}: {np.percentile(vals, p):+8.4f}")
    print()

    # Per-ticker diagnostics
    print("=== Per-Ticker Diagnostics ===")
    print(f"{'Ticker':10s} {'Min':>8s} {'P1':>8s} {'P2.5':>8s} {'P97.5':>8s} {'P99':>8s} {'Max':>8s} {'N_1_99':>8s} {'N_2.5_97.5':>8s}")
    print("-" * 88)

    extreme_tickers = []
    for ticker in tickers:
        col = returns[ticker].dropna().values
        if len(col) < 50:
            continue
        p01 = np.percentile(col, 1.0)
        p99 = np.percentile(col, 99.0)
        p025 = np.percentile(col, 2.5)
        p975 = np.percentile(col, 97.5)
        n_clipped_1_99 = np.sum((col < p01) | (col > p99))
        n_clipped_2_5 = np.sum((col < p025) | (col > p975))
        n_extreme = n_clipped_1_99

        print(f"{ticker:10s} {col.min():+8.4f} {p01:+8.4f} {p025:+8.4f} {p975:+8.4f} {p99:+8.4f} {col.max():+8.4f} {n_clipped_1_99:8d} {n_clipped_2_5:8d}")

        if n_extreme > n_days * 0.03:
            extreme_tickers.append((ticker, n_extreme))

    print()
    if extreme_tickers:
        print("=== Tickers with >3% extreme observations (1-99%) ===")
        for t, n in sorted(extreme_tickers, key=lambda x: -x[1]):
            print(f"  {t}: {n} obs ({100*n/n_days:.1f}%)")
    else:
        print("All tickers within normal range (≤3% extreme at 1-99%)")

    # Check for corporate-action-related spikes
    print()
    print("=== Corporate-Action-Era Extreme Check ===")
    # Load corp actions to check if known events correlate with extreme returns
    if os.path.exists(CORP_ACTIONS_YAML):
        import yaml
        with open(CORP_ACTIONS_YAML, encoding="utf-8") as f:
            ca = yaml.safe_load(f)
        events = ca.get("events", []) if ca else []

        for ticker in tickers:
            ticker_events = [e for e in events if e["ticker"] == ticker]
            if not ticker_events:
                continue
            col = returns[ticker].dropna()
            for ev in ticker_events:
                ex_date = pd.Timestamp(ev["ex_date"])
                # Check returns around ex_date
                window = col[col.index >= ex_date - pd.Timedelta(days=5)]
                window = window[window.index <= ex_date + pd.Timedelta(days=5)]
                if len(window) > 0:
                    abs_max = window.abs().max()
                    max_date = window.abs().idxmax()
                    if abs_max > 0.05:
                        print(f"  {ticker} {ev['ex_date']}: max |r|={abs_max:.4f} on {max_date.strftime('%Y-%m-%d')} (mult={ev['share_multiplier']}, cash={ev['cash_dividend_per_share']})")
    else:
        print("  (corporate_actions.yaml not found)")

    print()
    print("=== Winsorize Impact Projection ===")
    vals = returns.values.flatten()
    vals = vals[~np.isnan(vals)]
    for lo, hi in [(1.0, 99.0), (2.5, 97.5)]:
        lo_val = np.percentile(vals, lo)
        hi_val = np.percentile(vals, hi)
        n_clipped = np.sum((vals < lo_val) | (vals > hi_val))
        pct_clipped = 100 * n_clipped / len(vals)
        print(f"  Winsorize [{lo}%, {hi}%]: clip {n_clipped} obs ({pct_clipped:.2f}%), "
              f"range [{lo_val:+.5f}, {hi_val:+.5f}]")


if __name__ == "__main__":
    main()
