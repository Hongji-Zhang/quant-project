"""
Official vs Dynamic Baseline Comparison v1.0

Runs both the official (holdings.yaml) and dynamic (holdings_dynamic_30st.yaml)
configurations, extracts key metrics from results.json, and appends a comparison
row to paper_trading/comparison_log.csv.

Usage:
    python compare_baselines.py                         # run both modes
    python compare_baselines.py --kmax 4                 # override KMAX
    python compare_baselines.py --summary                # view comparison history

The output log is stored in paper_trading/comparison_log.csv (gitignored).
Holdings.yaml is restored to its original state after the comparison run,
so the official baseline is never accidentally overwritten.
"""

import json
import os
import sys
import csv
import argparse
import subprocess
import shutil
from datetime import datetime

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(SCRIPT_DIR, "paper_trading", "comparison_log.csv")

OFFICIAL_CONFIG = os.path.join(SCRIPT_DIR, "holdings.yaml")
DYNAMIC_CONFIG = os.path.join(SCRIPT_DIR, "holdings_dynamic_30st.yaml")
BACKUP_CONFIG = os.path.join(SCRIPT_DIR, "holdings.yaml.bak")


def run_pipeline(config_path, kmax=4, timeout=180):
    """Run pipeline with given config and return results.json dict."""
    cmd = [
        sys.executable, os.path.join(SCRIPT_DIR, "pipeline.py"),
        "--config", config_path,
        "--data", os.path.join(SCRIPT_DIR, "fetched_data.xlsx"),
        f"--kmax={kmax}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    results_path = os.path.join(SCRIPT_DIR, "output", "results.json")
    if os.path.exists(results_path):
        with open(results_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def extract_metrics(data, mode, config_file, kmax):
    """Extract key metrics from results.json into a flat dict."""
    if data is None:
        return {"mode": mode, "config": config_file, "kmax": kmax,
                "feasible": False, "timestamp": datetime.now().isoformat()[:19]}

    opt = data.get("optimal_portfolio", {})
    stocks = opt.get("stocks", [])
    held = [s for s in stocks if s.get("weight", 0) > 0.001]
    selected = ",".join(s["ticker"] for s in held)
    weights = {s["ticker"]: round(s["weight"] * 100, 2) for s in held}
    meta = data.get("metadata", {})

    return {
        "timestamp": data.get("timestamp", "")[:19],
        "mode": mode,
        "config": config_file,
        "kmax": kmax,
        "feasible": True,
        "candidate_count": meta.get("n_candidates", len(held)),
        "selected_count": len(held),
        "selected_tickers": selected,
        "selected_weights": json.dumps(weights, ensure_ascii=False),
        "invested_ratio": round(opt.get("invested_ratio", 0) * 100, 2),
        "cash_ratio": round(opt.get("cash_ratio", 0) * 100, 2),
        "expected_return_pct": round(opt.get("expected_monthly_return", 0) * 100, 4),
        "risk_pct": round(opt.get("monthly_std_dev", 0) * 100, 4),
        "sharpe_objective": round(opt.get("sharpe_objective", 0), 6),
        "max_drawdown_pct": round(float(
            data.get("max_drawdown", stocks[0].get("max_drawdown", 0))
            if stocks else 0) * 100, 2),
        "price_date": meta.get("price_date", ""),
        "n_prices_available": meta.get("n_prices_available", ""),
        "price_source": meta.get("price_source", ""),
        "notes": "",
    }


def append_log(record):
    """Append comparison record to CSV log."""
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    fields = list(record.keys())
    file_exists = os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if not file_exists:
            w.writeheader()
        w.writerow(record)


def print_summary(rows):
    """Print comparison summary from log."""
    if not rows:
        print("comparison log 为空")
        return
    print(f"Baseline Comparison Log — {len(rows)} records")
    print("-" * 80)
    header = f"  {'Time':<16} {'Mode':<10} {'Cand':>5} {'Sel':>3} {'Inv%':>6} {'Cash%':>6} {'Ret%':>8} {'Risk%':>8} {'Sharpe':>8}"
    print(header)
    print("  " + "-" * 78)
    for r in rows:
        print(f"  {r.get('timestamp', '')[:16]:<16} "
              f"{r.get('mode', ''):<10} "
              f"{r.get('candidate_count', ''):>5} "
              f"{r.get('selected_count', ''):>3} "
              f"{r.get('invested_ratio', ''):>6} "
              f"{r.get('cash_ratio', ''):>6} "
              f"{r.get('expected_return_pct', ''):>8} "
              f"{r.get('risk_pct', ''):>8} "
              f"{r.get('sharpe_objective', ''):>8}")
    # Show latest pair comparison
    if len(rows) >= 2:
        last_two = rows[-2:]
        if last_two[0]["mode"] != last_two[1]["mode"]:
            print(f"\n  Latest comparison ({last_two[0]['timestamp'][:10]}):")
            for r in last_two:
                print(f"    {r['mode']}: {r['selected_tickers']}")
                print(f"      invested={r['invested_ratio']}%, sharpe={r['sharpe_objective']}, "
                      f"ret={r['expected_return_pct']}%, risk={r['risk_pct']}%")


def main():
    parser = argparse.ArgumentParser(description="Official vs Dynamic Baseline Comparison")
    parser.add_argument("--kmax", type=int, default=4, help="KMAX for both modes")
    parser.add_argument("--timeout", type=int, default=240, help="timeout per pipeline run (s)")
    parser.add_argument("--summary", action="store_true", help="print comparison history")
    args = parser.parse_args()

    if args.summary:
        rows = []
        if os.path.exists(LOG_PATH):
            with open(LOG_PATH, "r", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
        print_summary(rows)
        return

    # Backup original holdings.yaml
    shutil.copy(OFFICIAL_CONFIG, BACKUP_CONFIG)

    try:
        # ── 1. Official baseline ──────────────────────────────
        print("=" * 56)
        print("  Official Baseline (holdings.yaml, 29 candidates)")
        print("=" * 56)
        try:
            official_data = run_pipeline(OFFICIAL_CONFIG, kmax=args.kmax, timeout=args.timeout)
        except Exception as e:
            print(f"  Official pipeline failed: {e}")
            official_data = None
        official_record = extract_metrics(official_data, "official", "holdings.yaml", args.kmax)
        append_log(official_record)
        if official_record["feasible"]:
            print(f"  FEASIBLE: {official_record['selected_tickers']}")
            print(f"  invested={official_record['invested_ratio']}%, "
                  f"sharpe={official_record['sharpe_objective']}")
        else:
            print("  INFEASIBLE")

        # ── 2. Dynamic prototype ──────────────────────────────
        print(f"\n{'=' * 56}")
        print(f"  Dynamic Pool (holdings_dynamic_30st.yaml, {official_record['candidate_count']}→20 candidates)")
        print("=" * 56)
        try:
            dynamic_data = run_pipeline(DYNAMIC_CONFIG, kmax=args.kmax, timeout=args.timeout)
        except Exception as e:
            print(f"  Dynamic pipeline failed: {e}")
            dynamic_data = None
        dynamic_record = extract_metrics(dynamic_data, "dynamic", "holdings_dynamic_30st.yaml", args.kmax)
        append_log(dynamic_record)
        if dynamic_record["feasible"]:
            print(f"  FEASIBLE: {dynamic_record['selected_tickers']}")
            print(f"  invested={dynamic_record['invested_ratio']}%, "
                  f"sharpe={dynamic_record['sharpe_objective']}")
        else:
            print("  INFEASIBLE")

        # ── 3. Comparison summary ─────────────────────────────
        print(f"\n{'=' * 56}")
        print("  Comparison")
        print("=" * 56)
        print(f"  {'':<20} {'Official':>15} {'Dynamic':>15}")
        print(f"  {'Candidates':<20} {official_record['candidate_count']:>15} {dynamic_record['candidate_count']:>15}")
        print(f"  {'Selected':<20} {official_record['selected_count']:>15} {dynamic_record['selected_count']:>15}")
        print(f"  {'Invested %':<20} {official_record['invested_ratio']:>14.1f}% {dynamic_record['invested_ratio']:>14.1f}%")
        print(f"  {'Cash %':<20} {official_record['cash_ratio']:>14.1f}% {dynamic_record['cash_ratio']:>14.1f}%")
        print(f"  {'Return %':<20} {official_record['expected_return_pct']:>14.4f}% {dynamic_record['expected_return_pct']:>14.4f}%")
        print(f"  {'Risk %':<20} {official_record['risk_pct']:>14.4f}% {dynamic_record['risk_pct']:>14.4f}%")
        print(f"  {'Sharpe':<20} {official_record['sharpe_objective']:>15.6f} {dynamic_record['sharpe_objective']:>15.6f}")
        print(f"\n  Log: {LOG_PATH}")

    finally:
        # Restore holdings.yaml to official baseline
        if os.path.exists(BACKUP_CONFIG):
            shutil.move(BACKUP_CONFIG, OFFICIAL_CONFIG)
            # Re-run official pipeline so output/results.json reflects official baseline
            print(f"\n{'=' * 56}")
            print("  Restoring official baseline output...")
            print("=" * 56)
            try:
                run_pipeline(OFFICIAL_CONFIG, kmax=args.kmax, timeout=args.timeout)
            except Exception as e:
                print(f"  Restore pipeline failed: {e}")


if __name__ == "__main__":
    main()
