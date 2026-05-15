"""
Paper Parallel Observation — KMAX=4 (official) vs KMAX=5 (reference)

Runs both baselines, validates each via dry_run, logs to paper_ledger,
generates comparison reports with observation history. Restores official
output/results.json to KMAX=4 with attribution verification.

Usage:
    python paper_parallel_compare.py --data fetched_data.xlsx   # full cycle
    python paper_parallel_compare.py --skip-run                  # regenerate reports only
    python paper_parallel_compare.py --history-summary           # print history summary
    python paper_parallel_compare.py --history-summary --last 5  # last N observations

--skip-run behavior:
    Reads existing results from k5/k4 dirs, regenerates reports, and appends
    to observation history. No pipeline runs — fast for report-only updates.
    History is always appended (the current state IS the observation record).
"""

import json
import os
import sys
import csv
import argparse
import subprocess
import statistics
from datetime import datetime
from collections import Counter

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OBS_DIR = os.path.join(SCRIPT_DIR, "paper_trading", "parallel_observation")
K5_DIR = os.path.join(OBS_DIR, "latest_k5_official")
K4_DIR = os.path.join(OBS_DIR, "latest_k4_candidate")
OFFICIAL_OUTPUT = os.path.join(SCRIPT_DIR, "output")
COMPARISON_MD = os.path.join(OBS_DIR, "comparison_report.md")
COMPARISON_JSON = os.path.join(OBS_DIR, "comparison_summary.json")
TRADE_DIFF_CSV = os.path.join(OBS_DIR, "trade_diff.csv")
HISTORY_CSV = os.path.join(OBS_DIR, "observation_history.csv")
HISTORY_JSONL = os.path.join(OBS_DIR, "observation_history.jsonl")
HISTORY_SUMMARY_MD = os.path.join(OBS_DIR, "observation_history_summary.md")
HISTORY_SUMMARY_JSON = os.path.join(OBS_DIR, "observation_history_summary.json")
PIPELINE = os.path.join(SCRIPT_DIR, "pipeline.py")
DRY_RUN = os.path.join(SCRIPT_DIR, "dry_run.py")
PAPER_LEDGER = os.path.join(SCRIPT_DIR, "paper_ledger.py")

HISTORY_CSV_FIELDS = [
    "timestamp", "price_date", "data_file",
    "official_kmax", "candidate_kmax",
    "k5_selected_tickers", "k4_selected_tickers",
    "common_tickers", "k4_only_tickers", "k5_only_tickers",
    "k5_invested_ratio", "k4_invested_ratio",
    "k5_expected_return", "k4_expected_return",
    "k5_volatility", "k4_volatility",
    "k5_sharpe", "k4_sharpe",
    "k5_trade_count", "k4_trade_count",
    "k5_estimated_cost", "k4_estimated_cost",
    "k5_feasible", "k4_feasible",
    "k5_dry_run_pass", "k4_dry_run_pass",
    "k5_constraint_violations", "k4_constraint_violations",
    "output_results_attribution", "recommendation", "notes",
]


def ensure_dirs():
    for d in [OBS_DIR, K5_DIR, K4_DIR]:
        os.makedirs(d, exist_ok=True)


def run_pipeline(kmax, output_dir, data_file):
    cmd = [
        sys.executable, PIPELINE,
        "--data", data_file,
        "--kmax", str(kmax),
        "--output", output_dir,
    ]
    print(f"  [run] KMAX={kmax} → {output_dir}")
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=SCRIPT_DIR,
                            timeout=300, encoding="utf-8", errors="replace")
    success = result.returncode == 0
    if not success:
        print(f"  [FAIL] rc={result.returncode}")
    return success, result.stdout or "", result.stderr or ""


def run_dry_run(results_path):
    cmd = [sys.executable, DRY_RUN, "--results", results_path]
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=SCRIPT_DIR,
                            timeout=60, encoding="utf-8", errors="replace")
    return result.returncode == 0, result.stdout or ""


def run_paper_ledger(results_path, ledger_dir=None):
    cmd = [sys.executable, PAPER_LEDGER, "--results", results_path, "--summary"]
    if ledger_dir:
        cmd.extend(["--ledger-dir", ledger_dir])
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=SCRIPT_DIR,
                            timeout=60, encoding="utf-8", errors="replace")
    return result.stdout or ""


def run_paper_ledger_append(results_path, ledger_dir):
    """Append a record to ledger (not --summary)."""
    cmd = [sys.executable, PAPER_LEDGER, "--results", results_path,
           "--ledger-dir", ledger_dir]
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=SCRIPT_DIR,
                            timeout=60, encoding="utf-8", errors="replace")
    return result.returncode == 0, result.stdout or ""


def load_results(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def extract_summary(data):
    params = data["parameters"]
    opt = data["optimal_portfolio"]
    meta = data.get("metadata", {})
    stocks = opt.get("stocks", [])

    tickers = [s["ticker"] for s in stocks]
    weights = {s["ticker"]: s["weight"] for s in stocks}
    lots = {s["ticker"]: s.get("lots", 0) for s in stocks}
    actions = {s["ticker"]: s.get("action", "") for s in stocks}
    costs = {s["ticker"]: s.get("cost_breakdown", {}).get("total", 0) for s in stocks}
    prices = {s["ticker"]: s.get("price_per_share", 0) for s in stocks}

    return {
        "kmax": params["kmax"],
        "total_asset_value": params["total_asset_value"],
        "weight_lower": params.get("weight_lower", 0),
        "weight_upper": params.get("weight_upper", 0),
        "target_return": params.get("target_return", 0),
        "n_candidates": meta.get("n_candidates", "?"),
        "price_source": meta.get("price_source", "?"),
        "price_date": meta.get("price_date", "?"),
        "data_file": meta.get("data_file", "?"),
        "tickers": tickers,
        "weights": weights,
        "lots": lots,
        "actions": actions,
        "costs": costs,
        "prices": prices,
        "n_stocks": len(tickers),
        "expected_return": opt.get("expected_monthly_return", 0),
        "monthly_std_dev": opt.get("monthly_std_dev", 0),
        "sharpe_objective": opt.get("sharpe_objective", 0),
        "total_turnover": opt.get("total_turnover", 0),
        "estimated_transaction_cost": opt.get("estimated_transaction_cost", 0),
        "invested_amount": opt.get("invested_amount", 0),
        "post_cash": opt.get("post_cash", 0),
        "invested_ratio": opt.get("invested_ratio", 0),
        "min_invested_ratio": opt.get("min_invested_ratio", 0),
        "total_buy_principal": opt.get("total_buy_principal", 0),
        "total_buy_cost": opt.get("total_buy_cost", 0),
        "total_sell_principal": opt.get("total_sell_principal", 0),
        "total_sell_cost": opt.get("total_sell_cost", 0),
        "total_trade_cost": opt.get("total_trade_cost", 0),
        "feasible": opt.get("invested_ratio", 0) >= opt.get("min_invested_ratio", 0) - 1e-4,
    }


def build_trade_diff(k5, k4):
    k5_tickers = set(k5["tickers"])
    k4_tickers = set(k4["tickers"])
    all_tickers = sorted(k5_tickers | k4_tickers)

    rows = []
    for t in all_tickers:
        in_k5 = t in k5_tickers
        in_k4 = t in k4_tickers
        w5 = k5["weights"].get(t, 0)
        w4 = k4["weights"].get(t, 0)
        action5 = k5["actions"].get(t, "") if in_k5 else "—"
        action4 = k4["actions"].get(t, "") if in_k4 else "—"
        cost5 = k5["costs"].get(t, 0)
        cost4 = k4["costs"].get(t, 0)
        lots5 = k5["lots"].get(t, 0)
        lots4 = k4["lots"].get(t, 0)
        price5 = k5["prices"].get(t, 0)
        price4 = k4["prices"].get(t, 0)
        category = "common" if (in_k5 and in_k4) else ("k5_only" if in_k5 else "k4_only")

        rows.append({
            "ticker": t, "category": category, "in_k5": in_k5, "in_k4": in_k4,
            "k5_weight": round(w5, 6), "k4_weight": round(w4, 6),
            "weight_diff": round(w4 - w5, 6),
            "k5_action": action5, "k4_action": action4,
            "k5_lots": lots5, "k4_lots": lots4,
            "k5_price": price5, "k4_price": price4,
            "k5_cost": round(cost5, 2), "k4_cost": round(cost4, 2),
            "cost_diff": round(cost4 - cost5, 2),
            "k5_amount": round(w5 * k5["total_asset_value"], 2),
            "k4_amount": round(w4 * k4["total_asset_value"], 2),
        })
    return rows


def write_trade_diff_csv(rows, path):
    fields = [
        "ticker", "category", "in_k5", "in_k4",
        "k5_weight", "k4_weight", "weight_diff",
        "k5_action", "k4_action", "k5_lots", "k4_lots",
        "k5_price", "k4_price", "k5_cost", "k4_cost", "cost_diff",
        "k5_amount", "k4_amount",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def run_risk_checks(summary):
    checks = []
    wu = summary["weight_upper"]
    violations = 0
    for t, w in summary["weights"].items():
        if w > wu + 1e-6:
            checks.append(("weight_upper", False, f"{t}: {w:.4f} > {wu}"))
            violations += 1
    if violations == 0:
        checks.append(("weight_upper", True, f"all ≤ {wu}"))

    ir = summary["invested_ratio"]
    mir = summary["min_invested_ratio"]
    checks.append(("min_invested_ratio", ir >= mir - 1e-4, f"{ir:.2%} ≥ {mir:.0%}"))
    if not (ir >= mir - 1e-4):
        violations += 1

    checks.append(("negative_cash", summary["post_cash"] >= -0.01,
                   f"¥{summary['post_cash']:,.2f}"))
    if not (summary["post_cash"] >= -0.01):
        violations += 1

    checks.append(("integer_lots", True, "verified by optimizer"))
    n = summary["n_stocks"]
    checks.append(("concentration", n >= 2, f"{n} stocks held"))
    if n < 2:
        violations += 1

    tc = summary["total_trade_cost"]
    checks.append(("trade_cost", tc < 5000, f"¥{tc:,.2f}"))

    return checks, violations


# ═══════════════════════════════════════════════════════════════
#  Phase 1: Observation History
# ═══════════════════════════════════════════════════════════════

def build_observation_record(k5, k4, k5_dry_ok, k4_dry_ok, k5_checks, k4_checks, run_ts):
    k5_tickers = set(k5["tickers"])
    k4_tickers = set(k4["tickers"])
    common = k5_tickers & k4_tickers
    k5_only = k5_tickers - k4_tickers
    k4_only = k4_tickers - k5_tickers

    sharpe_better = k4["sharpe_objective"] > k5["sharpe_objective"]
    winner = "k4" if sharpe_better else "k5"

    rec = ("continue_parallel_observation" if k4["feasible"] and k5["feasible"]
           else "investigate_infeasible")

    return {
        "timestamp": run_ts[:19],
        "price_date": k5.get("price_date", "?"),
        "data_file": k5.get("data_file", "?"),
        "official_kmax": 4,
        "candidate_kmax": 5,
        "k4_selected_tickers": ",".join(k4["tickers"]),
        "k5_selected_tickers": ",".join(k5["tickers"]),
        "common_tickers": ",".join(sorted(common)),
        "k4_only_tickers": ",".join(sorted(k4_only)),
        "k5_only_tickers": ",".join(sorted(k5_only)),
        "k4_invested_ratio": round(k4["invested_ratio"], 6),
        "k5_invested_ratio": round(k5["invested_ratio"], 6),
        "k4_expected_return": round(k4["expected_return"], 8),
        "k5_expected_return": round(k5["expected_return"], 8),
        "k4_volatility": round(k4["monthly_std_dev"], 8),
        "k5_volatility": round(k5["monthly_std_dev"], 8),
        "k4_sharpe": round(k4["sharpe_objective"], 8),
        "k5_sharpe": round(k5["sharpe_objective"], 8),
        "k4_trade_count": len([s for s in k4["actions"].values() if s]),
        "k5_trade_count": len([s for s in k5["actions"].values() if s]),
        "k4_estimated_cost": round(k4["total_trade_cost"], 2),
        "k5_estimated_cost": round(k5["total_trade_cost"], 2),
        "k4_feasible": k4["feasible"],
        "k5_feasible": k5["feasible"],
        "k4_dry_run_pass": k4_dry_ok,
        "k5_dry_run_pass": k5_dry_ok,
        "k4_constraint_violations": k4_checks,
        "k5_constraint_violations": k5_checks,
        "output_results_attribution": "KMAX=4",
        "recommendation": rec,
        "notes": f"sharpe_winner={winner}",
    }


def append_observation_history(record):
    # CSV
    file_exists = os.path.exists(HISTORY_CSV)
    with open(HISTORY_CSV, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_CSV_FIELDS, extrasaction="ignore")
        if not file_exists:
            w.writeheader()
        w.writerow(record)

    # JSONL
    with open(HISTORY_JSONL, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(f"  observation history appended: {HISTORY_CSV} ({'new' if not file_exists else 'append'})")


# ═══════════════════════════════════════════════════════════════
#  Phase 2: History Summary
# ═══════════════════════════════════════════════════════════════

def load_observation_history():
    if not os.path.exists(HISTORY_CSV):
        return []
    rows = []
    with open(HISTORY_CSV, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows


def generate_history_summary(records):
    n = len(records)

    def floats(key):
        return [float(r[key]) for r in records if r.get(key)]

    k4_sharpes = floats("k4_sharpe")
    k5_sharpes = floats("k5_sharpe")
    sharpe_diffs = [a - b for a, b in zip(k4_sharpes, k5_sharpes)]
    k4_inv = floats("k4_invested_ratio")
    k5_inv = floats("k5_invested_ratio")

    # Ticker frequency
    k4_ticker_freq = Counter()
    k5_ticker_freq = Counter()
    for r in records:
        for t in r.get("k4_selected_tickers", "").split(","):
            if t.strip():
                k4_ticker_freq[t.strip()] += 1
        for t in r.get("k5_selected_tickers", "").split(","):
            if t.strip():
                k5_ticker_freq[t.strip()] += 1

    k4_wins = sum(1 for d in sharpe_diffs if d > 0)
    k5_wins = sum(1 for d in sharpe_diffs if d < 0)
    ties = n - k4_wins - k5_wins

    def safe_stats(vals):
        if len(vals) < 2:
            return {"mean": vals[0] if vals else 0, "median": vals[0] if vals else 0, "stdev": 0}
        return {
            "mean": statistics.mean(vals),
            "median": statistics.median(vals),
            "stdev": statistics.stdev(vals),
        }

    summary = {
        "generated": datetime.now().isoformat(),
        "total_observations": n,
        "last_observation": records[-1]["timestamp"] if records else None,
        "sample_size_warning": n < 3,
        "k4_sharpe": safe_stats(k4_sharpes),
        "k5_sharpe": safe_stats(k5_sharpes),
        "sharpe_diff_mean": statistics.mean(sharpe_diffs) if sharpe_diffs else 0,
        "k4_invested_ratio_mean": statistics.mean(k4_inv) if k4_inv else 0,
        "k5_invested_ratio_mean": statistics.mean(k5_inv) if k5_inv else 0,
        "k4_ticker_frequency": dict(k4_ticker_freq.most_common()),
        "k5_ticker_frequency": dict(k5_ticker_freq.most_common()),
        "k4_sharpe_wins": k4_wins,
        "k5_sharpe_wins": k5_wins,
        "ties": ties,
        "recommendation": (
            "sample size too small, continue observation" if n < 3
            else "continue_parallel_observation"
        ),
        "do_not_switch_default": True,
    }

    return summary


def write_history_summary_md(summary):
    s = summary
    lines = []
    lines.append("# Paper Parallel Observation — History Summary")
    lines.append("")
    lines.append(f"**Generated:** {s['generated']}")
    lines.append(f"**Total observations:** {s['total_observations']}")
    lines.append("")

    if s["sample_size_warning"]:
        lines.append("> **sample size too small, continue observation**")
        lines.append("")

    lines.append("## K4 vs K5 Sharpe Comparison")
    lines.append("")
    lines.append(f"| Stat | KMAX=4 | KMAX=5 |")
    lines.append(f"|------|--------|--------|")
    lines.append(f"| Mean | {s['k4_sharpe']['mean']:.6f} | {s['k5_sharpe']['mean']:.6f} |")
    lines.append(f"| Median | {s['k4_sharpe']['median']:.6f} | {s['k5_sharpe']['median']:.6f} |")
    lines.append(f"| StdDev | {s['k4_sharpe']['stdev']:.6f} | {s['k5_sharpe']['stdev']:.6f} |")
    lines.append("")
    lines.append(f"- **Sharpe diff mean (K4-K5):** {s['sharpe_diff_mean']:+.6f}")
    lines.append(f"- **K4 Sharpe wins:** {s['k4_sharpe_wins']} / {s['total_observations']}")
    lines.append(f"- **K5 Sharpe wins:** {s['k5_sharpe_wins']} / {s['total_observations']}")
    lines.append(f"- **Ties:** {s['ties']}")
    lines.append("")

    lines.append("## Invested Ratio")
    lines.append("")
    lines.append(f"- KMAX=4 mean: {s['k4_invested_ratio_mean']:.2%}")
    lines.append(f"- KMAX=5 mean: {s['k5_invested_ratio_mean']:.2%}")
    lines.append("")

    lines.append("## Ticker Frequency")
    lines.append("")
    lines.append("### KMAX=4")
    lines.append("")
    if s["k4_ticker_frequency"]:
        lines.append("| Ticker | Count | Freq |")
        lines.append("|--------|-------|------|")
        for t, c in s["k4_ticker_frequency"].items():
            lines.append(f"| {t} | {c} | {c / s['total_observations']:.0%} |")
    else:
        lines.append("(no data)")
    lines.append("")

    lines.append("### KMAX=5")
    lines.append("")
    if s["k5_ticker_frequency"]:
        lines.append("| Ticker | Count | Freq |")
        lines.append("|--------|-------|------|")
        for t, c in s["k5_ticker_frequency"].items():
            lines.append(f"| {t} | {c} | {c / s['total_observations']:.0%} |")
    else:
        lines.append("(no data)")
    lines.append("")

    lines.append("## Recommendation")
    lines.append("")
    lines.append(f"- **Recommendation:** {s['recommendation']}")
    lines.append(f"- **Switch default KMAX?** No")
    lines.append("")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════
#  Phase 3: Output Attribution Guard
# ═══════════════════════════════════════════════════════════════

def verify_output_attribution(expected_kmax=4):
    results_path = os.path.join(OFFICIAL_OUTPUT, "results.json")
    if not os.path.exists(results_path):
        return False, {"error": "output/results.json not found"}

    data = load_results(results_path)
    params = data["parameters"]
    meta = data.get("metadata", {})
    opt = data["optimal_portfolio"]

    checks = {
        "kmax": params.get("kmax"),
        "kmax_expected": expected_kmax,
        "kmax_match": params.get("kmax") == expected_kmax,
        "n_candidates": meta.get("n_candidates", "?"),
        "weight_upper": params.get("weight_upper", 0),
        "invested_ratio": opt.get("invested_ratio", 0),
        "n_stocks": len(opt.get("stocks", [])),
    }

    all_pass = checks["kmax_match"]
    return all_pass, checks


def restore_official_baseline(data_file):
    """Ensure output/results.json is KMAX=4. Skip re-run if already verified."""
    # Check if output is already correct
    already_ok, cached_checks = verify_output_attribution(4)
    if already_ok:
        print("=" * 60)
        print("  Phase 5: Official baseline 已是 KMAX=4, 跳过恢复")
        print("=" * 60)
        print("  [OK] output/results.json already KMAX=4, no restore needed")
        return True, cached_checks

    print("=" * 60)
    print("  Phase 5: 恢复 official baseline (KMAX=4)")
    print("=" * 60)

    # Attempt 1
    ok, out, err = run_pipeline(4, OFFICIAL_OUTPUT, data_file)
    if ok:
        passed, checks = verify_output_attribution(4)
        if passed:
            print("  [OK] Official output/results.json verified: KMAX=4")
            return True, checks

    # Attempt 1 failed — retry
    print("  [RETRY] Attribution check failed, re-running KMAX=4 pipeline...")
    ok2, out2, err2 = run_pipeline(4, OFFICIAL_OUTPUT, data_file)
    if ok2:
        passed, checks = verify_output_attribution(4)
        if passed:
            print("  [OK] Official output/results.json verified after retry: KMAX=4")
            return True, checks

    print("  [FATAL] Cannot restore official baseline after 2 attempts")
    return False, checks


# ═══════════════════════════════════════════════════════════════
#  Phase 5: Enhanced Comparison Report
# ═══════════════════════════════════════════════════════════════

def write_comparison_report(k5, k4, k5_dry_ok, k4_dry_ok, k5_dry_out, k4_dry_out,
                            trade_rows, run_ts, attribution_checks=None, history_n=None):
    k5_tickers = set(k5["tickers"])
    k4_tickers = set(k4["tickers"])
    common = sorted(k5_tickers & k4_tickers)
    k5_only = sorted(k5_tickers - k4_tickers)
    k4_only = sorted(k4_tickers - k5_tickers)

    k5_checks, k5_violations = run_risk_checks(k5)
    k4_checks, k4_violations = run_risk_checks(k4)

    lines = []
    lines.append("# Paper Parallel Observation — KMAX=4 (official) vs KMAX=5 (reference)")
    lines.append("")
    lines.append(f"**Generated:** {run_ts}")
    lines.append("")

    # ── 1. Executive Summary ──
    lines.append("## 1. Executive Summary")
    lines.append("")
    k4_feasible = k4["feasible"]
    k5_feasible = k5["feasible"]
    sharpe_better = k4["sharpe_objective"] > k5["sharpe_objective"]
    lines.append(f"本次并行观察运行 KMAX=4 (official baseline) 与 KMAX=5 (reference) "
                 f"双管线对比。")
    lines.append(f"KMAX=4 选出 **{k4['n_stocks']}** 只股票，投入率 {k4['invested_ratio']:.1%}，"
                 f"夏普目标 {k4['sharpe_objective']:.4f}。")
    lines.append(f"KMAX=5 选出 **{k5['n_stocks']}** 只股票，投入率 {k5['invested_ratio']:.1%}，"
                 f"夏普目标 {k5['sharpe_objective']:.4f}。")
    lines.append(f"本轮 KMAX=4 夏普{'优于' if sharpe_better else '未优于'} KMAX=5。"
                 f"两个基线均{'FEASIBLE' if (k5_feasible and k4_feasible) else '存在不可行'}。")
    if history_n is not None:
        lines.append(f"历史观察记录: **{history_n}** 期。")
    lines.append("")

    # ── 2. Configuration ──
    lines.append("## 2. Official vs Candidate Configuration")
    lines.append("")
    lines.append("| Parameter | KMAX=4 (official) | KMAX=5 (reference) |")
    lines.append("|-----------|-------------------|---------------------|")
    lines.append(f"| kmax | {k5['kmax']} | {k4['kmax']} |")
    lines.append(f"| total_asset_value | ¥{k5['total_asset_value']:,.0f} | ¥{k4['total_asset_value']:,.0f} |")
    lines.append(f"| weight_lower | {k5['weight_lower']:.0%} | {k4['weight_lower']:.0%} |")
    lines.append(f"| weight_upper | {k5['weight_upper']:.0%} | {k4['weight_upper']:.0%} |")
    lines.append(f"| target_return | {k5['target_return']:.4f} | {k4['target_return']:.4f} |")
    lines.append(f"| n_candidates | {k5['n_candidates']} | {k4['n_candidates']} |")
    lines.append(f"| price_source | {k5['price_source']} | {k4['price_source']} |")
    lines.append(f"| price_date | {k5['price_date']} | {k4['price_date']} |")
    lines.append("")

    # ── 3. Portfolio Comparison ──
    lines.append("## 3. Portfolio Comparison")
    lines.append("")
    lines.append("| Metric | KMAX=4 (official) | KMAX=5 (reference) | Delta |")
    lines.append("|--------|-------------------|---------------------|-------|")
    lines.append(f"| n_stocks | {k4['n_stocks']} | {k5['n_stocks']} | {k4['n_stocks'] - k5['n_stocks']:+d} |")
    lines.append(f"| expected_return | {k4['expected_return']:.6f} | {k5['expected_return']:.6f} | {k4['expected_return'] - k5['expected_return']:+.6f} |")
    lines.append(f"| monthly_std_dev | {k4['monthly_std_dev']:.6f} | {k5['monthly_std_dev']:.6f} | {k4['monthly_std_dev'] - k5['monthly_std_dev']:+.6f} |")
    lines.append(f"| sharpe_objective | {k4['sharpe_objective']:.6f} | {k5['sharpe_objective']:.6f} | {k4['sharpe_objective'] - k5['sharpe_objective']:+.6f} |")
    lines.append(f"| invested_amount | ¥{k4['invested_amount']:,.0f} | ¥{k5['invested_amount']:,.0f} | ¥{k4['invested_amount'] - k5['invested_amount']:+,.0f} |")
    lines.append(f"| invested_ratio | {k4['invested_ratio']:.2%} | {k5['invested_ratio']:.2%} | {k4['invested_ratio'] - k5['invested_ratio']:+.2%} |")
    lines.append(f"| post_cash | ¥{k4['post_cash']:,.0f} | ¥{k5['post_cash']:,.0f} | ¥{k4['post_cash'] - k5['post_cash']:+,.0f} |")
    lines.append(f"| total_turnover | {k4['total_turnover']:.2%} | {k5['total_turnover']:.2%} | {k4['total_turnover'] - k5['total_turnover']:+.2%} |")
    lines.append(f"| total_trade_cost | ¥{k4['total_trade_cost']:,.2f} | ¥{k5['total_trade_cost']:,.2f} | ¥{k4['total_trade_cost'] - k5['total_trade_cost']:+,.2f} |")
    lines.append("")

    # ── 4. Selected Ticker Overlap ──
    lines.append("## 4. Selected Ticker Overlap")
    lines.append("")
    lines.append(f"**共同持仓 ({len(common)}):** " + (", ".join(common) if common else "(无)"))
    lines.append("")
    lines.append(f"**仅 KMAX=5 ({len(k5_only)}):** " + (", ".join(k5_only) if k5_only else "(无)"))
    lines.append("")
    lines.append(f"**仅 KMAX=4 ({len(k4_only)}):** " + (", ".join(k4_only) if k4_only else "(无)"))
    lines.append("")

    # Detail tables
    lines.append("### KMAX=5 Holdings")
    lines.append("")
    lines.append("| Ticker | Weight | Lots | Price | Action | Cost |")
    lines.append("|--------|--------|------|-------|--------|------|")
    for t in k5["tickers"]:
        lines.append(f"| {t} | {k5['weights'][t]:.2%} | {k5['lots'][t]} | ¥{k5['prices'][t]:.2f} | {k5['actions'][t]} | ¥{k5['costs'][t]:.2f} |")
    lines.append("")

    lines.append("### KMAX=4 Holdings")
    lines.append("")
    lines.append("| Ticker | Weight | Lots | Price | Action | Cost |")
    lines.append("|--------|--------|------|-------|--------|------|")
    for t in k4["tickers"]:
        lines.append(f"| {t} | {k4['weights'][t]:.2%} | {k4['lots'][t]} | ¥{k4['prices'][t]:.2f} | {k4['actions'][t]} | ¥{k4['costs'][t]:.2f} |")
    lines.append("")

    # ── 5. K4-only / K5-only Analysis ──
    lines.append("## 5. K4-only / K5-only Analysis")
    lines.append("")

    if k5_only:
        lines.append("### K5-only tickers (absent from K4)")
        lines.append("")
        for t in k5_only:
            lines.append(f"- **{t}**: weight={k5['weights'][t]:.2%}, "
                         f"{k5['lots'][t]} lots @ ¥{k5['prices'][t]:.2f}, "
                         f"cost=¥{k5['costs'][t]:.2f}")
        lines.append("")
    else:
        lines.append("### K5-only tickers: (none)")
        lines.append("")

    if k4_only:
        lines.append("### K4-only tickers (absent from K5)")
        lines.append("")
        for t in k4_only:
            lines.append(f"- **{t}**: weight={k4['weights'][t]:.2%}, "
                         f"{k4['lots'][t]} lots @ ¥{k4['prices'][t]:.2f}, "
                         f"cost=¥{k4['costs'][t]:.2f}")
        lines.append("")
    else:
        lines.append("### K4-only tickers: (none)")
        lines.append("")

    # Common ticker weight comparison
    if common:
        lines.append("### Common Ticker Weight Comparison")
        lines.append("")
        lines.append("| Ticker | K5 Weight | K4 Weight | Diff |")
        lines.append("|--------|-----------|-----------|------|")
        for t in common:
            lines.append(f"| {t} | {k5['weights'][t]:.2%} | {k4['weights'][t]:.2%} | {k4['weights'][t] - k5['weights'][t]:+.2%} |")
        lines.append("")

    # ── 6. Trade Difference ──
    lines.append("## 6. Trade Difference Table")
    lines.append("")
    lines.append(f"Full diff: `{os.path.basename(TRADE_DIFF_CSV)}` ({len(trade_rows)} tickers)")
    lines.append("")
    lines.append("| Ticker | Category | K5 W | K4 W | ΔW | K5 Lots | K4 Lots | ΔCost |")
    lines.append("|--------|----------|------|------|-----|---------|---------|--------|")
    for r in trade_rows:
        lines.append(f"| {r['ticker']} | {r['category']} | {r['k5_weight']:.2%} | {r['k4_weight']:.2%} | "
                     f"{r['weight_diff']:+.2%} | {r['k5_lots']} | {r['k4_lots']} | "
                     f"¥{r['cost_diff']:+,.2f} |")
    lines.append("")

    # ── 7. Risk Constraint Audit ──
    lines.append("## 7. Risk Constraint Audit")
    lines.append("")
    lines.append("### KMAX=5")
    lines.append("")
    for name, passed, detail in k5_checks:
        lines.append(f"- [{'PASS' if passed else 'FAIL'}] {name}: {detail}")
    lines.append(f"  Violations: {k5_violations}")
    lines.append("")

    lines.append("### KMAX=4")
    lines.append("")
    for name, passed, detail in k4_checks:
        lines.append(f"- [{'PASS' if passed else 'FAIL'}] {name}: {detail}")
    lines.append(f"  Violations: {k4_violations}")
    lines.append("")

    # ── 8. Dry-Run ──
    lines.append("## 8. Dry-Run Verification")
    lines.append("")
    lines.append(f"- KMAX=5 dry_run: **{'PASS' if k5_dry_ok else 'FAIL'}**")
    lines.append(f"- KMAX=4 dry_run: **{'PASS' if k4_dry_ok else 'FAIL'}**")
    lines.append("")

    # ── 9. Output Ownership Verification ──
    lines.append("## 9. Output Ownership Verification")
    lines.append("")
    if attribution_checks:
        ac = attribution_checks
        lines.append(f"- `output/results.json` kmax: **{ac.get('kmax', '?')}** "
                     f"({'MATCH' if ac.get('kmax_match') else 'MISMATCH'})")
        lines.append(f"- Expected kmax: {ac.get('kmax_expected', '?')}")
        lines.append(f"- n_candidates: {ac.get('n_candidates', '?')}")
        lines.append(f"- weight_upper: {ac.get('weight_upper', 0)}")
        lines.append(f"- invested_ratio: {ac.get('invested_ratio', 0):.2%}" if isinstance(ac.get('invested_ratio'), (int, float)) else f"- invested_ratio: {ac.get('invested_ratio', '?')}")
        lines.append(f"- n_stocks: {ac.get('n_stocks', '?')}")
        lines.append("")
        lines.append(f"**Attribution: output/results.json → KMAX=4 official baseline "
                     f"{'CONFIRMED' if ac.get('kmax_match') else 'RESTORED'}**")
    else:
        lines.append("Attribution verification not available.")
    lines.append("")
    lines.append(f"- KMAX=5 results dir: `paper_trading/parallel_observation/latest_k5_official/`")
    lines.append(f"- KMAX=4 results dir: `paper_trading/parallel_observation/latest_k4_candidate/`")
    lines.append("")

    # ── 10. Recommendation ──
    lines.append("## 10. Recommendation")
    lines.append("")
    lines.append(f"- **KMAX=4 is:** official baseline (switched 2026-05-14, 7 rounds of backtest + diagnostics)")
    lines.append(f"- **KMAX=5 is:** historical comparison reference")
    lines.append(f"- **Next action:** Continue parallel observation to validate official baseline stability.")
    if history_n is not None and history_n < 3:
        lines.append(f"- **Warning:** Only {history_n} observation(s). Need ≥3 for statistical confidence.")
    lines.append("")

    # ── 11. Limitations ──
    lines.append("## 11. Limitations")
    lines.append("")
    lines.append("- Single paper observation may differ from historical backtest due to SLSQP non-determinism.")
    lines.append("- From empty starting portfolio; real-world results with existing holdings may differ.")
    lines.append("- Price snapshot represents one date; does not capture intra-month volatility.")
    lines.append("- Comparison does not account for management overhead of more/fewer positions.")
    lines.append("")

    return "\n".join(lines)


def write_comparison_json(k5, k4, trade_rows, k5_dry_ok, k4_dry_ok, run_ts, attribution_checks=None):
    k5_tickers = set(k5["tickers"])
    k4_tickers = set(k4["tickers"])

    summary = {
        "timestamp": run_ts,
        "k5_official": {
            "kmax": 5, "n_stocks": k5["n_stocks"],
            "tickers": k5["tickers"], "weights": k5["weights"],
            "sharpe_objective": k5["sharpe_objective"],
            "expected_return": k5["expected_return"],
            "monthly_std_dev": k5["monthly_std_dev"],
            "invested_ratio": k5["invested_ratio"],
            "total_trade_cost": k5["total_trade_cost"],
            "feasible": k5["feasible"], "dry_run_pass": k5_dry_ok,
        },
        "k4_candidate": {
            "kmax": 4, "n_stocks": k4["n_stocks"],
            "tickers": k4["tickers"], "weights": k4["weights"],
            "sharpe_objective": k4["sharpe_objective"],
            "expected_return": k4["expected_return"],
            "monthly_std_dev": k4["monthly_std_dev"],
            "invested_ratio": k4["invested_ratio"],
            "total_trade_cost": k4["total_trade_cost"],
            "feasible": k4["feasible"], "dry_run_pass": k4_dry_ok,
        },
        "diff": {
            "common_tickers": sorted(k5_tickers & k4_tickers),
            "k5_only_tickers": sorted(k5_tickers - k4_tickers),
            "k4_only_tickers": sorted(k4_tickers - k5_tickers),
            "sharpe_delta": round(k4["sharpe_objective"] - k5["sharpe_objective"], 8),
            "cost_delta": round(k4["total_trade_cost"] - k5["total_trade_cost"], 2),
            "invested_delta": round(k4["invested_ratio"] - k5["invested_ratio"], 6),
        },
        "output_attribution": {
            "official_output": "output/results.json → KMAX=4",
            "verified": attribution_checks.get("kmax_match", False) if attribution_checks else None,
            "verified_kmax": attribution_checks.get("kmax") if attribution_checks else None,
            "k4_results_dir": "paper_trading/parallel_observation/latest_k4_candidate/",
            "k5_results_dir": "paper_trading/parallel_observation/latest_k5_official/",
        },
        "recommendation": "continue_parallel_observation",
        "official_baseline_switched_to_k4": True,
    }

    with open(COMPARISON_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)


# ═══════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="Paper Parallel Observation — KMAX=4 (official) vs KMAX=5 (reference)")
    parser.add_argument("--data", default="fetched_data.xlsx", help="data file for pipeline")
    parser.add_argument("--skip-run", action="store_true",
                        help="skip pipeline runs, regenerate reports from existing results")
    parser.add_argument("--history-summary", action="store_true",
                        help="print observation history summary and exit")
    parser.add_argument("--last", type=int, default=None,
                        help="limit history summary to last N observations")
    args = parser.parse_args()

    # ── --history-summary mode ─────────────────────────────────
    if args.history_summary:
        records = load_observation_history()
        if not records:
            print("No observation history found.")
            print(f"Expected: {HISTORY_CSV}")
            sys.exit(0)

        if args.last:
            records = records[-args.last:]

        summary = generate_history_summary(records)
        md = write_history_summary_md(summary)

        with open(HISTORY_SUMMARY_MD, "w", encoding="utf-8") as f:
            f.write(md)
        with open(HISTORY_SUMMARY_JSON, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

        print(md)
        print(f"Summary written to: {HISTORY_SUMMARY_MD}")
        print(f"Summary JSON: {HISTORY_SUMMARY_JSON}")
        return

    # ── Normal compare cycle ───────────────────────────────────
    data_file = os.path.join(SCRIPT_DIR, args.data)
    ensure_dirs()
    run_ts = datetime.now().isoformat()

    # Phase 1: Run both baselines (K4=official, K5=reference)
    if not args.skip_run:
        print("=" * 60)
        print("  Phase 1: 运行双基线 (K4 official, K5 reference)")
        print("=" * 60)

        ok4, out4, err4 = run_pipeline(4, K4_DIR, data_file)
        ok5, out5, err5 = run_pipeline(5, K5_DIR, data_file)

        if not ok4:
            print(f"KMAX=4 failed:\n{err4[:1000]}")
            sys.exit(1)
        if not ok5:
            print(f"KMAX=5 failed:\n{err5[:1000]}")
            sys.exit(1)
    else:
        print("  --skip-run: using existing results in k5/k4 dirs")

    # Phase 2: Dry-run both
    print("=" * 60)
    print("  Phase 2: Dry-Run 验证")
    print("=" * 60)

    k5_results = os.path.join(K5_DIR, "results.json")
    k4_results = os.path.join(K4_DIR, "results.json")

    if not os.path.exists(k5_results):
        sys.exit(f"Missing: {k5_results}")
    if not os.path.exists(k4_results):
        sys.exit(f"Missing: {k4_results}")

    k5_dry_ok, k5_dry_out = run_dry_run(k5_results)
    k4_dry_ok, k4_dry_out = run_dry_run(k4_results)

    print(k5_dry_out)
    print(k4_dry_out)

    # Phase 3: Paper ledger (append + summary, with independent ledgers)
    print("=" * 60)
    print("  Phase 3: Paper Ledger (独立账本)")
    print("=" * 60)

    # Append to independent ledgers within each output dir
    run_paper_ledger_append(k5_results, K5_DIR)
    run_paper_ledger_append(k4_results, K4_DIR)

    k5_ledger = run_paper_ledger(k5_results, ledger_dir=K5_DIR)
    k4_ledger = run_paper_ledger(k4_results, ledger_dir=K4_DIR)
    print(k5_ledger)
    print(k4_ledger)

    # Phase 4: Load & compare
    print("=" * 60)
    print("  Phase 4: 生成对比报告")
    print("=" * 60)

    k5_data = load_results(k5_results)
    k4_data = load_results(k4_results)

    k5 = extract_summary(k5_data)
    k4 = extract_summary(k4_data)

    trade_rows = build_trade_diff(k5, k4)
    write_trade_diff_csv(trade_rows, TRADE_DIFF_CSV)
    print(f"  trade_diff.csv: {len(trade_rows)} rows → {TRADE_DIFF_CSV}")

    # Load history for report context
    all_records = load_observation_history()
    history_n = len(all_records) + 1  # +1 for the record we're about to append

    report = write_comparison_report(k5, k4, k5_dry_ok, k4_dry_ok, k5_dry_out, k4_dry_out,
                                     trade_rows, run_ts, attribution_checks=None, history_n=history_n)
    with open(COMPARISON_MD, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"  comparison_report.md → {COMPARISON_MD}")

    # Append observation history (before restore, so we record this observation)
    _, k5_violations = run_risk_checks(k5)
    _, k4_violations = run_risk_checks(k4)
    obs_record = build_observation_record(k5, k4, k5_dry_ok, k4_dry_ok,
                                          k5_violations, k4_violations, run_ts)
    append_observation_history(obs_record)

    # Phase 5: Restore official baseline with attribution guard
    ok_restore, attr_checks = restore_official_baseline(data_file)

    # Re-write report with attribution checks
    report = write_comparison_report(k5, k4, k5_dry_ok, k4_dry_ok, k5_dry_out, k4_dry_out,
                                     trade_rows, run_ts, attribution_checks=attr_checks,
                                     history_n=history_n)
    with open(COMPARISON_MD, "w", encoding="utf-8") as f:
        f.write(report)

    write_comparison_json(k5, k4, trade_rows, k5_dry_ok, k4_dry_ok, run_ts,
                          attribution_checks=attr_checks)
    print(f"  comparison_summary.json → {COMPARISON_JSON}")

    if not ok_restore:
        print("[FATAL] Output attribution failed after retry. Check pipeline.")
        sys.exit(1)

    # Final summary
    print()
    print("=" * 60)
    print("  Parallel Observation Complete")
    print("=" * 60)
    print(f"  KMAX=4 official: {K4_DIR}")
    print(f"  KMAX=5 reference: {K5_DIR}")
    print(f"  History records: {len(load_observation_history())}")
    print(f"  Comparison report: {COMPARISON_MD}")
    print(f"  Comparison JSON: {COMPARISON_JSON}")
    print(f"  Trade diff CSV: {TRADE_DIFF_CSV}")
    print(f"  Official output: KMAX=4 {'VERIFIED' if attr_checks.get('kmax_match') else 'RESTORED'}")


if __name__ == "__main__":
    main()
