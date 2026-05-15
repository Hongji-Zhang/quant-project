"""
Corporate action candidate scanner — detect price discontinuities from raw/qfq cache.

Reads data/normalized/daily_ohlcv_raw.csv and daily_ohlcv_qfq.csv.
For each stock, flags days where raw close changed significantly (> threshold)
but qfq close did not, suggesting a corporate action (split, bonus, transfer).

Output: data/reference/corporate_action_candidates.csv

Usage:
  python corporate_action_scan.py --start 2021-01-01
  python corporate_action_scan.py --start 2021-01-01 --threshold 0.08
"""

import argparse
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd
import yaml

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RAW_PATH = os.path.join(SCRIPT_DIR, "data", "normalized", "daily_ohlcv_raw.csv")
QFQ_PATH = os.path.join(SCRIPT_DIR, "data", "normalized", "daily_ohlcv_qfq.csv")
CORP_ACTIONS_YAML = os.path.join(SCRIPT_DIR, "corporate_actions.yaml")
OUTPUT_PATH = os.path.join(SCRIPT_DIR, "data", "reference", "corporate_action_candidates.csv")

CANDIDATE_COLUMNS = [
    "ticker", "date",
    "raw_before", "raw_after", "raw_change_pct",
    "qfq_before", "qfq_after", "qfq_change_pct",
    "implied_factor",
    "likely_corporate_action",
    "covered_by_yaml",
    "notes",
]


def load_price_data():
    """Load raw and qfq daily data, return dicts ticker->DataFrame."""
    if not os.path.exists(RAW_PATH):
        raise FileNotFoundError(f"Raw cache not found: {RAW_PATH}")
    if not os.path.exists(QFQ_PATH):
        raise FileNotFoundError(f"QFQ cache not found: {QFQ_PATH}")

    print(f"Loading raw cache: {RAW_PATH}")
    raw = pd.read_csv(RAW_PATH, dtype={"code": str})
    print(f"Loading qfq cache: {QFQ_PATH}")
    qfq = pd.read_csv(QFQ_PATH, dtype={"code": str})

    # Ensure code is zero-padded to 6 digits
    for df in [raw, qfq]:
        df["code"] = df["code"].str.zfill(6)
        df["date"] = pd.to_datetime(df["date"])

    return raw, qfq


def load_yaml_coverage():
    """Load covered ex-dates from corporate_actions.yaml."""
    if not os.path.exists(CORP_ACTIONS_YAML):
        return set()

    with open(CORP_ACTIONS_YAML, encoding="utf-8") as f:
        data = yaml.safe_load(f)

    if not data or "events" not in data:
        return set()

    covered = set()
    for ev in data["events"]:
        ticker = ev.get("ticker", "")
        ex_date = ev.get("ex_date", "")
        if ticker and ex_date:
            covered.add((ticker, ex_date))
    return covered


def scan_ticker(raw_t: pd.DataFrame, qfq_t: pd.DataFrame, ticker: str,
                threshold: float, covered: set) -> list[dict]:
    """Scan a single ticker for price discontinuities."""
    # Sort by date
    raw_t = raw_t.sort_values("date").reset_index(drop=True)
    qfq_t = qfq_t.sort_values("date").reset_index(drop=True)

    # Merge on date for alignment
    merged = pd.merge(
        raw_t[["date", "close"]].rename(columns={"close": "raw_close"}),
        qfq_t[["date", "close"]].rename(columns={"close": "qfq_close"}),
        on="date", how="inner"
    )

    if len(merged) < 2:
        return []

    candidates = []
    for i in range(1, len(merged)):
        raw_before = merged.iloc[i - 1]["raw_close"]
        raw_after = merged.iloc[i]["raw_close"]
        qfq_before = merged.iloc[i - 1]["qfq_close"]
        qfq_after = merged.iloc[i]["qfq_close"]
        date_str = merged.iloc[i]["date"].strftime("%Y-%m-%d")

        if raw_before <= 0 or qfq_before <= 0:
            continue

        raw_change = abs(raw_after / raw_before - 1.0)
        qfq_change = abs(qfq_after / qfq_before - 1.0)

        # Condition: raw changed significantly but qfq didn't
        if raw_change > threshold and qfq_change < threshold:
            implied_factor = raw_before / qfq_before
            # Also check using raw price ratio as alternative estimate
            raw_factor = raw_before / raw_after

            covered_key = (ticker, date_str)
            is_covered = covered_key in covered

            # Classify likelihood: if raw_factor deviates far from 1.0 AND qfq is smooth
            combined_factor = raw_before / raw_after  # how many new shares per old share

            candidates.append({
                "ticker": ticker,
                "date": date_str,
                "raw_before": round(raw_before, 4),
                "raw_after": round(raw_after, 4),
                "raw_change_pct": round(raw_change * 100, 2),
                "qfq_before": round(qfq_before, 4),
                "qfq_after": round(qfq_after, 4),
                "qfq_change_pct": round(qfq_change * 100, 2),
                "implied_factor": round(implied_factor, 6),
                "likely_corporate_action": "yes" if combined_factor > 1.03 or combined_factor < 0.97 else "possible",
                "covered_by_yaml": "yes" if is_covered else "no",
                "notes": "",
            })

    return candidates


def main():
    parser = argparse.ArgumentParser(description="Scan raw/qfq for corporate action candidates")
    parser.add_argument("--start", default="2021-01-01", help="Start date filter")
    parser.add_argument("--threshold", type=float, default=0.08,
                        help="Raw price change threshold (default 0.08 = 8%%)")
    args = parser.parse_args()

    raw, qfq = load_price_data()
    start_dt = pd.Timestamp(args.start)

    # Filter by start date
    raw = raw[raw["date"] >= start_dt]
    qfq = qfq[qfq["date"] >= start_dt]

    tickers = sorted(raw["ticker"].unique())
    print(f"Tickers in cache: {len(tickers)}")
    print(f"Threshold: {args.threshold * 100:.0f}% raw change, <{args.threshold * 100:.0f}% qfq change")

    covered = load_yaml_coverage()
    print(f"Covered events in corporate_actions.yaml: {len(covered)}")
    for t, d in sorted(covered):
        print(f"  {t} {d}")

    all_candidates = []
    stats = {"scanned": 0, "with_candidates": 0, "total_candidates": 0}

    for ticker in tickers:
        raw_t = raw[raw["ticker"] == ticker]
        qfq_t = qfq[qfq["ticker"] == ticker]

        if raw_t.empty or qfq_t.empty:
            continue

        stats["scanned"] += 1
        candidates = scan_ticker(raw_t, qfq_t, ticker, args.threshold, covered)

        if candidates:
            stats["with_candidates"] += 1
            stats["total_candidates"] += len(candidates)
            all_candidates.extend(candidates)
            print(f"  {ticker}: {len(candidates)} candidate(s)")
            for c in candidates:
                covered_str = " [COVERED]" if c["covered_by_yaml"] == "yes" else " [UNCOVERED]"
                print(f"    {c['date']} raw {c['raw_before']}→{c['raw_after']} "
                      f"({c['raw_change_pct']:+.1f}%) factor={c['implied_factor']:.4f}{covered_str}")

    # Output
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)

    if all_candidates:
        df = pd.DataFrame(all_candidates, columns=CANDIDATE_COLUMNS)
        df = df.sort_values(["ticker", "date"]).reset_index(drop=True)
    else:
        df = pd.DataFrame(columns=CANDIDATE_COLUMNS)

    df.to_csv(OUTPUT_PATH, index=False, encoding="utf-8-sig")
    print(f"\nOutput: {len(df)} candidates → {OUTPUT_PATH}")

    # Summary
    print(f"\n=== Scan Summary ===")
    print(f"Stocks scanned: {stats['scanned']}")
    print(f"Stocks with candidates: {stats['with_candidates']}")
    print(f"Total candidates: {stats['total_candidates']}")
    uncovered = df[df["covered_by_yaml"] == "no"] if not df.empty else pd.DataFrame()
    print(f"Uncovered by yaml: {len(uncovered)}")
    if not uncovered.empty:
        for _, row in uncovered.iterrows():
            print(f"  {row['ticker']} {row['date']} factor={row['implied_factor']:.4f}")


if __name__ == "__main__":
    main()
