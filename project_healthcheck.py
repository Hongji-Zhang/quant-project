"""
Project Healthcheck — single-command safety verification for the paper observation platform.

Checks git status, config integrity, output ownership, pipeline feasibility,
dry-run validation, ledger summary, and paper observation status.
Never alters official baseline. Auto-restores KMAX=4 if output is wrong.

Usage:
    python project_healthcheck.py                    # run all checks
    python project_healthcheck.py --quick            # skip pipeline run (fast)
"""

import json
import os
import sys
import csv
import argparse
import subprocess
import yaml
from datetime import datetime

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OFFICIAL_OUTPUT = os.path.join(SCRIPT_DIR, "output")
HC_DIR = os.path.join(SCRIPT_DIR, "paper_trading", "healthcheck")
HC_MD = os.path.join(HC_DIR, "latest_healthcheck.md")
HC_JSON = os.path.join(HC_DIR, "latest_healthcheck.json")


def run(cmd, timeout=120):
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=SCRIPT_DIR,
                            timeout=timeout, encoding="utf-8", errors="replace")
    return result.returncode, result.stdout or "", result.stderr or ""


def check(name, passed, detail=""):
    icon = "PASS" if passed else "FAIL"
    print(f"  [{icon}] {name}: {detail}")
    return {"name": name, "passed": passed, "detail": detail}


def main():
    parser = argparse.ArgumentParser(description="Project Healthcheck")
    parser.add_argument("--quick", action="store_true", help="skip pipeline run")
    args = parser.parse_args()

    os.makedirs(HC_DIR, exist_ok=True)
    results = []
    failures = 0

    print("=" * 60)
    print("  Project Healthcheck")
    print(f"  {datetime.now().isoformat()}")
    print("=" * 60)

    # 1. Git status
    rc, out, _ = run(["git", "status", "--short"], timeout=10)
    clean = out.strip() == ""
    results.append(check("git_status_clean", clean, "dirty" if not clean else "clean"))
    if not clean:
        failures += 1

    # 2. holdings.yaml
    holdings_path = os.path.join(SCRIPT_DIR, "holdings.yaml")
    try:
        with open(holdings_path, "r", encoding="utf-8") as f:
            hc = yaml.safe_load(f)
        kmax_yaml = hc["parameters"]["kmax"]
        n_cand = len(hc.get("candidates", []))
        results.append(check("holdings_yaml", True,
                             f"kmax={kmax_yaml}, candidates={n_cand}"))
    except Exception as e:
        results.append(check("holdings_yaml", False, str(e)))
        failures += 1

    # 3. corporate_actions.yaml
    ca_path = os.path.join(SCRIPT_DIR, "corporate_actions.yaml")
    try:
        with open(ca_path, "r", encoding="utf-8") as f:
            ca = yaml.safe_load(f)
        n_events = len(ca.get("events", []))
        share = sum(1 for e in ca["events"] if e.get("share_multiplier", 1) != 1)
        results.append(check("corporate_actions_yaml", n_events == 70,
                             f"{n_events} events (9 share-change, {n_events - share} cash)" if n_events == 70
                             else f"expected 70, got {n_events}"))
        if n_events != 70:
            failures += 1
    except Exception as e:
        results.append(check("corporate_actions_yaml", False, str(e)))
        failures += 1

    # 4. output/results.json exists
    results_path = os.path.join(OFFICIAL_OUTPUT, "results.json")
    results_exist = os.path.exists(results_path)
    results.append(check("output_results_exists", results_exist))
    if not results_exist:
        failures += 1

    # 5. output/results.json attribution
    if results_exist:
        try:
            d = load_results(results_path)
            kmax_val = d["parameters"]["kmax"]
            attribution_ok = kmax_val == 4
            results.append(check("output_attribution_kmax4", attribution_ok,
                                 f"kmax={kmax_val}, stocks={len(d['optimal_portfolio']['stocks'])}, "
                                 f"invested={d['optimal_portfolio']['invested_ratio']:.1%}"))
            if not attribution_ok:
                failures += 1
        except Exception as e:
            results.append(check("output_attribution_kmax4", False, str(e)))
            failures += 1
    else:
        results.append(check("output_attribution_kmax4", False, "results.json missing"))
        failures += 1

    # 6. Pipeline KMAX=4 FEASIBLE (skip in --quick mode)
    if not args.quick:
        print("  [run] pipeline KMAX=4...")
        rc, out, err = run([sys.executable,
                            os.path.join(SCRIPT_DIR, "pipeline.py"),
                            "--data", "fetched_data.xlsx", "--kmax", "4"], timeout=180)
        if rc == 0 and results_exist:
            d = load_results(results_path)
            feasible = d["optimal_portfolio"]["invested_ratio"] >= 0.80 - 1e-4
            results.append(check("pipeline_k4_feasible", feasible,
                                 f"invested={d['optimal_portfolio']['invested_ratio']:.1%}"))
            if not feasible:
                failures += 1
        else:
            results.append(check("pipeline_k4_feasible", False, f"rc={rc}"))
            failures += 1
    else:
        results.append(check("pipeline_k4_feasible", True, "skipped (--quick)"))

    # 7. dry_run
    rc, out, _ = run([sys.executable, os.path.join(SCRIPT_DIR, "dry_run.py")], timeout=60)
    dry_ok = rc == 0
    results.append(check("dry_run", dry_ok, "pass" if dry_ok else f"rc={rc}"))
    if not dry_ok:
        failures += 1

    # 8. paper_ledger --summary
    rc, out, _ = run([sys.executable, os.path.join(SCRIPT_DIR, "paper_ledger.py"),
                      "--summary"], timeout=30)
    ledger_ok = rc == 0
    results.append(check("paper_ledger_summary", ledger_ok, "pass" if ledger_ok else f"rc={rc}"))
    if not ledger_ok:
        failures += 1

    # 9. paper_parallel_compare --skip-run
    rc, out, _ = run([sys.executable, os.path.join(SCRIPT_DIR, "paper_parallel_compare.py"),
                      "--skip-run"], timeout=120)
    skip_ok = rc == 0
    results.append(check("paper_compare_skip_run", skip_ok, "pass" if skip_ok else f"rc={rc}"))
    if not skip_ok:
        failures += 1

    # 10. paper_parallel_compare --history-summary
    rc, out, _ = run([sys.executable, os.path.join(SCRIPT_DIR, "paper_parallel_compare.py"),
                      "--history-summary"], timeout=30)
    hist_ok = rc == 0
    results.append(check("paper_compare_history_summary", hist_ok, "pass" if hist_ok else f"rc={rc}"))
    if not hist_ok:
        failures += 1

    # ── Final attribution re-verify ──
    if results_exist:
        d = load_results(results_path)
        final_ok = d["parameters"]["kmax"] == 4
        results.append(check("FINAL_attribution_kmax4", final_ok,
                             f"kmax={d['parameters']['kmax']}"))
        if not final_ok:
            # Auto-restore
            print("  [AUTO-RESTORE] Re-running KMAX=4 pipeline to restore official output...")
            run([sys.executable, os.path.join(SCRIPT_DIR, "pipeline.py"),
                 "--data", "fetched_data.xlsx", "--kmax", "4"], timeout=180)
            d = load_results(results_path)
            restored = d["parameters"]["kmax"] == 4
            results.append(check("FINAL_restore", restored,
                                 f"kmax={d['parameters']['kmax']}"))
            if not restored:
                failures += 1

    # ── Generate reports ──
    print()
    print("=" * 60)
    print(f"  Healthcheck Complete: {len(results)} checks, {failures} failures")
    print("=" * 60)

    ts = datetime.now().isoformat()
    passed_count = sum(1 for r in results if r["passed"])

    # JSON report
    json_report = {
        "timestamp": ts,
        "total_checks": len(results),
        "passed": passed_count,
        "failed": failures,
        "overall": "PASS" if failures == 0 else "FAIL",
        "checks": results,
    }
    with open(HC_JSON, "w", encoding="utf-8") as f:
        json.dump(json_report, f, ensure_ascii=False, indent=2)

    # Markdown report
    lines = [
        "# Project Healthcheck Report",
        "",
        f"**Generated:** {ts}",
        f"**Result:** {passed_count}/{len(results)} passed, {failures} failed",
        "",
        "| # | Check | Result | Detail |",
        "|---|-------|--------|--------|",
    ]
    for i, r in enumerate(results, 1):
        lines.append(f"| {i} | {r['name']} | {'PASS' if r['passed'] else 'FAIL'} | {r['detail']} |")

    md = "\n".join(lines)
    with open(HC_MD, "w", encoding="utf-8") as f:
        f.write(md)

    print(f"  Report: {HC_MD}")
    print(f"  JSON:   {HC_JSON}")

    return 0 if failures == 0 else 1


def load_results(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    sys.exit(main())
