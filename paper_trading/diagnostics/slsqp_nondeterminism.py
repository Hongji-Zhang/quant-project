#!/usr/bin/env python
"""
SLSQP Non-Determinism Diagnosis Script (K4 Baseline Stability Audit)
====================================================================

Runs pipeline.py --data fetched_data.xlsx --kmax 4 exactly 10 times,
each in a fully isolated output directory, collects key metrics,
and computes variability statistics.

Output files:
  - docs/slsqp_nondeterminism_diagnosis.md   (human-readable report)
  - paper_trading/diagnostics/slsqp_nondeterminism_runs.csv  (one row per run)
  - paper_trading/diagnostics/slsqp_nondeterminism_summary.json (aggregate stats)

DO NOT modify any existing source files. Each run is isolated via --output.
After all runs, restores the official baseline output/results.json.
"""

import json
import os
import subprocess
import sys
import time
import csv
from datetime import datetime

import numpy as np

# ── Paths ─────────────────────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)  # paper_trading/
PROJECT_ROOT = os.path.dirname(PROJECT_ROOT)  # D:\量化交易
SLSQP_RUNS_DIR = os.path.join(SCRIPT_DIR, "slsqp_runs")
N_RUNS = 10

PYTHON_EXE = sys.executable
PIPELINE_SCRIPT = os.path.join(PROJECT_ROOT, "pipeline.py")
DATA_FILE = "fetched_data.xlsx"
KMAX = 4


# ── Helper ────────────────────────────────────────────────────────────

def json_safe(d):
    """Convert numpy types to Python native for JSON serialization."""
    if isinstance(d, dict):
        return {k: json_safe(v) for k, v in d.items()}
    if isinstance(d, list):
        return [json_safe(v) for v in d]
    if isinstance(d, (np.integer,)):
        return int(d)
    if isinstance(d, (np.floating,)):
        return float(d)
    if isinstance(d, np.ndarray):
        return d.tolist()
    return d


# ── Run pipeline ──────────────────────────────────────────────────────

def run_pipeline_once(run_idx):
    """Run pipeline once in an isolated output directory. Returns parsed result dict."""
    run_dir = os.path.join(SLSQP_RUNS_DIR, f"run_{run_idx:02d}")
    output_dir = os.path.join(run_dir, "output")
    os.makedirs(output_dir, exist_ok=True)

    cmd = [
        PYTHON_EXE,
        PIPELINE_SCRIPT,
        "--data", os.path.join(PROJECT_ROOT, DATA_FILE),
        "--kmax", str(KMAX),
        "--output", output_dir,
    ]

    t0 = time.time()
    try:
        result = subprocess.run(
            cmd,
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        return {
            "run": run_idx,
            "error": "timeout",
            "stdout": "",
            "stderr": "pipeline timed out after 300s",
            "elapsed": 300.0,
        }

    elapsed = time.time() - t0

    if result.returncode != 0:
        return {
            "run": run_idx,
            "error": "exit_code={}".format(result.returncode),
            "stdout": result.stdout,
            "stderr": result.stderr,
            "elapsed": elapsed,
        }

    # Read results.json from isolated output
    results_json_path = os.path.join(output_dir, "results.json")
    if not os.path.exists(results_json_path):
        return {
            "run": run_idx,
            "error": "no results.json",
            "stdout": result.stdout,
            "stderr": result.stderr,
            "elapsed": elapsed,
        }

    with open(results_json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    return {
        "run": run_idx,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "elapsed": elapsed,
        "raw": raw,
    }


# ── Extract metrics ───────────────────────────────────────────────────

def extract_metrics(run_result):
    """Extract key metrics from a pipeline run result into a flat dict."""
    metrics = {
        "run": run_result.get("run"),
        "error": run_result.get("error"),
        "elapsed_sec": round(run_result.get("elapsed", 0), 2),
    }

    if run_result.get("error"):
        return metrics

    raw = run_result.get("raw", {})
    opt = raw.get("optimal_portfolio", {})

    metrics["feasible"] = True
    metrics["sharpe_objective"] = opt.get("sharpe_objective")
    metrics["expected_return"] = opt.get("expected_monthly_return")
    metrics["monthly_std_dev"] = opt.get("monthly_std_dev")
    metrics["invested_ratio"] = opt.get("invested_ratio")
    metrics["invested_amount"] = opt.get("invested_amount")
    metrics["post_cash"] = opt.get("post_cash")
    metrics["total_trade_cost"] = opt.get("total_trade_cost")
    metrics["total_turnover"] = opt.get("total_turnover")
    metrics["cash_ratio"] = opt.get("cash_ratio")

    # Selected tickers and their weights/lots
    stocks = opt.get("stocks", [])
    metrics["n_stocks"] = len(stocks)
    tickers = sorted([s["ticker"] for s in stocks])
    metrics["selected_tickers"] = ",".join(tickers)

    for s in stocks:
        tkr = s["ticker"]
        metrics["weight_{}".format(tkr)] = s.get("weight")
        metrics["lots_{}".format(tkr)] = s.get("lots")

    # Constraint violations
    violations = raw.get("constraint_violations", [])
    metrics["constraint_violations"] = len(violations)
    metrics["violation_detail"] = "; ".join(violations) if violations else ""

    # KMAX from params
    params = raw.get("parameters", {})
    metrics["kmax_used"] = params.get("kmax")

    return metrics


# ── Compute statistics ───────────────────────────────────────────────

def compute_stats(all_runs):
    """Compute aggregate statistics across all runs."""
    # Only use successful (feasible) runs for numeric stats
    good = [r for r in all_runs if r.get("feasible")]

    if not good:
        return {"error": "no feasible runs", "n_feasible": 0, "n_total": len(all_runs)}

    numeric_fields = [
        "sharpe_objective", "expected_return", "monthly_std_dev",
        "invested_ratio", "invested_amount", "post_cash",
        "total_trade_cost", "total_turnover", "n_stocks",
    ]

    field_stats = {}
    for field in numeric_fields:
        vals = [r[field] for r in good if r.get(field) is not None]
        if not vals:
            field_stats[field] = {"n": 0, "note": "no data"}
            continue
        arr = np.array(vals, dtype=float)
        mean_val = float(np.mean(arr))
        std_val = float(np.std(arr, ddof=1))
        field_stats[field] = {
            "n": len(arr),
            "mean": mean_val,
            "std": std_val,
            "min": float(np.min(arr)),
            "max": float(np.max(arr)),
            "cv": float(std_val / abs(mean_val)) if abs(mean_val) > 1e-15 else 0.0,
        }

    # Ticker stability
    ticker_sets = []
    for r in good:
        tickers_str = r.get("selected_tickers", "")
        tickers = tickers_str.split(",") if tickers_str else []
        ticker_sets.append(set(tickers))

    all_tickers = set()
    for ts in ticker_sets:
        all_tickers |= ts
    all_tickers = sorted(all_tickers)

    ticker_stability = {}
    for tkr in all_tickers:
        count = sum(1 for ts in ticker_sets if tkr in ts)
        pct = count / len(good) * 100
        # Weight stability
        weights = []
        lots_vals = []
        for r in good:
            w = r.get("weight_{}".format(tkr))
            if w is not None:
                weights.append(float(w))
            l = r.get("lots_{}".format(tkr))
            if l is not None:
                lots_vals.append(int(l))
        ticker_stability[tkr] = {
            "selection_rate": round(pct, 1),
            "appeared_in": "{}/{}".format(count, len(good)),
            "mean_weight": round(float(np.mean(weights)), 6) if weights else None,
            "std_weight": round(float(np.std(weights, ddof=1)), 6) if len(weights) > 1 else 0.0,
            "min_weight": round(float(np.min(weights)), 6) if weights else None,
            "max_weight": round(float(np.max(weights)), 6) if weights else None,
            "mean_lots": round(float(np.mean(lots_vals)), 1) if lots_vals else None,
            "lots_values": sorted(set(lots_vals)) if lots_vals else [],
        }

    # Best/worst runs
    sorted_by_sharpe = sorted(good, key=lambda r: r.get("sharpe_objective", float("-inf")))
    best = sorted_by_sharpe[-1]
    worst = sorted_by_sharpe[0]

    return {
        "n_feasible": len(good),
        "n_total": len(all_runs),
        "n_failed": len(all_runs) - len(good),
        "field_stats": field_stats,
        "ticker_stability": ticker_stability,
        "best_run": {
            "run": best["run"],
            "sharpe_objective": best["sharpe_objective"],
            "selected_tickers": best.get("selected_tickers"),
            "expected_return": best["expected_return"],
            "monthly_std_dev": best["monthly_std_dev"],
        },
        "worst_run": {
            "run": worst["run"],
            "sharpe_objective": worst["sharpe_objective"],
            "selected_tickers": worst.get("selected_tickers"),
            "expected_return": worst["expected_return"],
            "monthly_std_dev": worst["monthly_std_dev"],
        },
        "sharpe_spread": float(best["sharpe_objective"] - worst["sharpe_objective"]),
        "all_feasible_runs": [
            {
                "run": r["run"],
                "sharpe_objective": r["sharpe_objective"],
                "selected_tickers": r.get("selected_tickers"),
            }
            for r in sorted(good, key=lambda x: x["run"])
        ],
    }


# ── Write outputs ────────────────────────────────────────────────────

def write_runs_csv(all_runs, path):
    """Write one-row-per-run CSV."""
    # Collect all column names
    all_keys = set()
    for r in all_runs:
        all_keys |= set(r.keys())
    exclude_first = {"run", "error", "feasible", "kmax_used",
                     "constraint_violations", "violation_detail",
                     "n_stocks", "elapsed_sec", "selected_tickers"}
    ordered = ["run"] + sorted(k for k in all_keys if k not in exclude_first)
    trailing = ["feasible", "selected_tickers", "n_stocks", "kmax_used",
                "constraint_violations", "violation_detail", "elapsed_sec", "error"]
    columns = [k for k in ordered if k not in trailing] + trailing
    columns = [c for c in columns if c in all_keys]

    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for r in all_runs:
            writer.writerow(r)


def write_summary_json(stats, path):
    """Write aggregate statistics to JSON."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(json_safe(stats), f, indent=2, ensure_ascii=False)


def write_markdown_report(stats, all_runs, path):
    """Write human-readable diagnosis report."""
    lines = []
    lines.append("# SLSQP Non-Determinism Diagnosis Report")
    lines.append("")
    lines.append("**Generated:** {}".format(datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    lines.append("**Pipeline:** `python pipeline.py --data fetched_data.xlsx --kmax 4`")
    lines.append("**Run count:** {} total, {} feasible, {} failed".format(
        stats["n_total"], stats["n_feasible"], stats["n_failed"]))
    lines.append("")

    # Errors
    failed_runs = [r for r in all_runs if not r.get("feasible")]
    if failed_runs:
        lines.append("## Failed Runs")
        lines.append("")
        for r in failed_runs:
            lines.append("- Run {}: `{}`".format(r["run"], r.get("error", "unknown")))
        lines.append("")

    # Summary table
    lines.append("## Numeric Field Statistics")
    lines.append("")
    lines.append("| Field | Mean | Std | Min | Max | CV |")
    lines.append("|-------|------|-----|-----|-----|----|")
    field_stats = stats.get("field_stats", {})
    for field, fs in field_stats.items():
        if fs.get("n", 0) == 0:
            continue
        lines.append(
            "| {} | {:.6g} | {:.6g} | {:.6g} | {:.6g} | {:.4f} |".format(
                field, fs["mean"], fs["std"], fs["min"], fs["max"], fs["cv"])
        )
    lines.append("")

    # Sharpe spread
    lines.append("## Sharpe Objective Spread")
    lines.append("")
    lines.append("- **Spread (max - min):** {:.6f}".format(stats.get("sharpe_spread", 0)))
    sh_stats = field_stats.get("sharpe_objective", {})
    if sh_stats:
        lines.append("- **CV (std/mean):** {:.4f}".format(sh_stats.get("cv", 0)))
        lines.append("- **Range:** [{:.6f}, {:.6f}]".format(
            sh_stats.get("min", 0), sh_stats.get("max", 0)))
    lines.append("")

    # Best vs Worst
    best = stats.get("best_run", {})
    worst = stats.get("worst_run", {})
    lines.append("## Best vs Worst Run")
    lines.append("")
    lines.append("| Metric | Best (Run {}) | Worst (Run {}) |".format(
        best.get("run"), worst.get("run")))
    lines.append("|--------|------|------|")
    lines.append("| Sharpe | {:.6f} | {:.6f} |".format(
        best.get("sharpe_objective", 0), worst.get("sharpe_objective", 0)))
    lines.append("| Return | {:.6f} | {:.6f} |".format(
        best.get("expected_return", 0), worst.get("expected_return", 0)))
    lines.append("| Std Dev | {:.6f} | {:.6f} |".format(
        best.get("monthly_std_dev", 0), worst.get("monthly_std_dev", 0)))
    lines.append("| Tickers | {} | {} |".format(
        best.get("selected_tickers", ""), worst.get("selected_tickers", "")))
    lines.append("")

    # Ticker stability
    lines.append("## Ticker Selection Stability")
    lines.append("")
    ticker_stability = stats.get("ticker_stability", {})
    lines.append("| Ticker | Selection Rate | Mean Weight | Weight Std | Weight Range | Lots Range |")
    lines.append("|--------|---------------|-------------|-----------|-------------|------------|")
    for tkr in sorted(ticker_stability.keys()):
        ts = ticker_stability[tkr]
        w_mean = "{:.4f}".format(ts["mean_weight"]) if ts["mean_weight"] is not None else "-"
        w_std = "{:.4f}".format(ts["std_weight"]) if ts["std_weight"] is not None else "-"
        w_min = "{:.4f}".format(ts["min_weight"]) if ts["min_weight"] is not None else "-"
        w_max = "{:.4f}".format(ts["max_weight"]) if ts["max_weight"] is not None else "-"
        w_range = "[{}, {}]".format(w_min, w_max) if ts["min_weight"] is not None else "-"
        lots_range = str(ts.get("lots_values", "-")) if ts.get("lots_values") else "-"
        lines.append("| {} | {}% ({}) | {} | {} | {} | {} |".format(
            tkr, ts["selection_rate"], ts["appeared_in"], w_mean, w_std, w_range, lots_range))
    lines.append("")

    # All feasible runs
    lines.append("## All Feasible Runs (by run index)")
    lines.append("")
    lines.append("| Run | Sharpe | Tickers |")
    lines.append("|-----|--------|---------|")
    for r in stats.get("all_feasible_runs", []):
        lines.append("| {} | {:.6f} | {} |".format(
            r["run"], r["sharpe_objective"], r["selected_tickers"]))
    lines.append("")

    # Analysis
    lines.append("## Analysis")
    lines.append("")

    # Key questions
    lines.append("### 1. Spread of Sharpe objective")
    sharpe_cv = sh_stats.get("cv", 0) if sh_stats else 0
    sharpe_spread = stats.get("sharpe_spread", 0)
    lines.append("The Sharpe objective has a coefficient of variation of **{:.4f}** "
                 "and a spread of **{:.6f}** across {} runs.".format(
                     sharpe_cv, sharpe_spread, stats["n_feasible"]))
    lines.append("")

    lines.append("### 2. Which tickers are always selected? Which vary?")
    always = [tkr for tkr, ts in ticker_stability.items() if ts["selection_rate"] == 100.0]
    vary = [tkr for tkr, ts in ticker_stability.items() if ts["selection_rate"] < 100.0]
    if always:
        lines.append("**Always selected (100%):** {}".format(", ".join(always)))
    if vary:
        rate_parts = []
        for tkr in vary:
            ts_val = ticker_stability[tkr]
            rate_parts.append("{}={}%".format(tkr, ts_val["selection_rate"]))
        lines.append("**Varying selection:** {} (rates: {})".format(
            ", ".join(vary), ", ".join(rate_parts)))
    if not vary:
        lines.append("All tickers were identically selected across all runs -- no variation.")
    lines.append("")

    lines.append("### 3. Could SLSQP non-determinism reverse a K4 vs K5 paper observation conclusion?")
    lines.append("")
    if sharpe_spread < 0.001:
        lines.append("The Sharpe spread is **{:.6f}**, extremely small. ".format(sharpe_spread) +
                     "This cannot reverse any K4 vs K5 conclusion as the cross-K differences "
                     "observed in prior validation are orders of magnitude larger.")
    elif sharpe_spread < 0.01:
        lines.append("The Sharpe spread is **{:.6f}**, a moderate level of noise. ".format(sharpe_spread) +
                     "While visible, this is unlikely to reverse a K4 vs K5 paper conclusion "
                     "unless the observed cross-K Sharpe difference is also in the ~0.01 range.")
    else:
        lines.append("The Sharpe spread is **{:.6f}**, a significant level of noise. ".format(sharpe_spread) +
                     "**WARNING:** This level of non-determinism could potentially obscure or even reverse "
                     "a K4 vs K5 paper observation. Consider fixing random seeds or using "
                     "deterministic solvers for official paper results.")
    lines.append("")

    lines.append("### 4. Is non-determinism small enough for paper observations to be meaningful?")
    lines.append("")
    if sharpe_cv < 0.01:
        verdict = "YES -- non-determinism is negligible. Paper observations based on this pipeline are robust."
    elif sharpe_cv < 0.05:
        verdict = "LARGELY YES -- low variability. Paper observations are still meaningful, but multiple runs per configuration are recommended."
    elif sharpe_cv < 0.20:
        verdict = "CAUTION -- moderate variability. Multiple runs (N>=5) per configuration are recommended for paper-level conclusions."
    else:
        verdict = "WARNING -- high variability. Single-run observations are unreliable. Must run N>=10 times and report confidence intervals."
    lines.append("**Verdict:** {}".format(verdict))
    lines.append("")

    if sharpe_cv < 0.01:
        rec = "A single run suffices for paper observations."
    else:
        rec = "Run each configuration {} times and report mean +/- 2*std.".format(
            max(3, int(np.ceil(sharpe_cv * 100))))
    lines.append("**Recommendation:** " + rec)
    lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## Run Inventory")
    lines.append("")
    lines.append("| Run | Elapsed (s) | Output Dir |")
    lines.append("|-----|------------|------------|")
    for r in all_runs:
        run_dir = os.path.join(SLSQP_RUNS_DIR, "run_{:02d}".format(r["run"]), "output")
        lines.append("| {} | {:.1f} | {} |".format(
            r["run"], r.get("elapsed_sec", 0), run_dir))

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


# ── Main ─────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("  SLSQP Non-Determinism Diagnosis -- K4 Baseline Stability Audit")
    print("=" * 60)
    print("  Project root: {}".format(PROJECT_ROOT))
    print("  Runs dir:     {}".format(SLSQP_RUNS_DIR))
    print("  Iterations:   {}".format(N_RUNS))
    print()

    # Step 1: Run pipeline 10 times
    all_runs = []
    for i in range(N_RUNS):
        print("[{}] Run {}/{} ...".format(
            datetime.now().strftime("%H:%M:%S"), i + 1, N_RUNS), end=" ", flush=True)
        result = run_pipeline_once(i + 1)
        metrics = extract_metrics(result)
        all_runs.append(metrics)
        status = "OK" if metrics.get("feasible") else "FAIL ({})".format(metrics.get("error", "unknown"))
        sharpe = metrics.get("sharpe_objective", "N/A")
        tickers = metrics.get("selected_tickers", "N/A")
        print("{}  sharpe={}  tickers={}".format(status, sharpe, tickers))

    print()

    # Step 2: Compute statistics
    stats = compute_stats(all_runs)
    print("Feasible: {}/{}".format(stats.get("n_feasible", 0), stats.get("n_total", 0)))
    print()

    # Step 3: Write outputs
    runs_csv_path = os.path.join(SCRIPT_DIR, "slsqp_nondeterminism_runs.csv")
    summary_json_path = os.path.join(SCRIPT_DIR, "slsqp_nondeterminism_summary.json")
    md_report_path = os.path.join(PROJECT_ROOT, "docs", "slsqp_nondeterminism_diagnosis.md")

    write_runs_csv(all_runs, runs_csv_path)
    print("Written: {}".format(runs_csv_path))

    write_summary_json(stats, summary_json_path)
    print("Written: {}".format(summary_json_path))

    write_markdown_report(stats, all_runs, md_report_path)
    print("Written: {}".format(md_report_path))

    # Step 4: Restore official baseline
    print()
    print("-" * 60)
    print("Restoring official baseline output/results.json ...")
    restore_cmd = [
        PYTHON_EXE, PIPELINE_SCRIPT,
        "--data", os.path.join(PROJECT_ROOT, DATA_FILE),
        "--kmax", str(KMAX),
    ]
    try:
        restore_result = subprocess.run(
            restore_cmd,
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if restore_result.returncode == 0:
            print("Baseline restored successfully.")
        else:
            print("WARNING: restore failed (exit={})".format(restore_result.returncode))
            print(restore_result.stderr[-500:] if restore_result.stderr else "")
    except subprocess.TimeoutExpired:
        print("WARNING: restore timed out")
    except Exception as e:
        print("WARNING: restore error: {}".format(e))

    print()
    print("=" * 60)
    print("  Diagnosis complete.")
    print("  Report: {}".format(md_report_path))
    print("  Data:   {}".format(runs_csv_path))
    print("  Stats:  {}".format(summary_json_path))
    print("=" * 60)

    # Print key finding to stdout
    field_stats = stats.get("field_stats", {})
    sh = field_stats.get("sharpe_objective", {})
    if sh:
        print("\n  KEY FINDING: Sharpe CV = {:.4f}, spread = {:.6f}".format(
            sh.get("cv", 0), stats.get("sharpe_spread", 0)))
    always_tickers = [tkr for tkr, ts in stats.get("ticker_stability", {}).items()
                      if ts["selection_rate"] == 100.0]
    vary_tickers = [tkr for tkr, ts in stats.get("ticker_stability", {}).items()
                    if ts["selection_rate"] < 100.0]
    if always_tickers:
        print("  Always selected: {}".format(", ".join(always_tickers)))
    if vary_tickers:
        print("  Vary: {}".format(", ".join(vary_tickers)))
    else:
        print("  All tickers stable across runs.")


if __name__ == "__main__":
    main()
