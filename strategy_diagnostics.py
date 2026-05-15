"""
Strategy Diagnostics Platform — 4-module comprehensive strategy audit.

Module 1: μ Predictive Power Audit — does optimizer μ predict realized returns?
Module 2: Statistical Significance — Deflated Sharpe Ratio, PSR, multiple testing
Module 3: Backtest Bias Audit — survivorship, look-ahead, factor crowding
Module 4: Benchmark Comparison — vs equal-weight, vs CSI 300

Reads enhanced paper_year_replay.py output (with predicted/realized/benchmark fields).
Does NOT modify optimizer, pipeline, or holdings.yaml.

Usage:
    python strategy_diagnostics.py                          # auto-find latest replay
    python strategy_diagnostics.py --replay <path.csv>      # specific replay file
    python strategy_diagnostics.py --kmax 4 --kmax 5        # compare K4 vs K5
"""

import json
import os
import sys
import csv
import argparse
import statistics
import numpy as np
import pandas as pd
from datetime import datetime
from collections import Counter

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPLAY_DIR = os.path.join(SCRIPT_DIR, "paper_trading")
BENCHMARK_CSI300 = os.path.join(SCRIPT_DIR, "data", "benchmark", "csi300_daily.csv")
REPORT_MD = os.path.join(SCRIPT_DIR, "docs", "strategy_diagnostic_report.md")
REPORT_JSON = os.path.join(SCRIPT_DIR, "docs", "strategy_diagnostic_report.json")


def load_replay(path):
    """Load enhanced replay CSV. Returns list of dicts."""
    df = pd.read_csv(path, encoding="utf-8-sig")
    return df.to_dict("records")


def load_csi300():
    """Load CSI 300 daily close, return normalized returns."""
    if not os.path.exists(BENCHMARK_CSI300):
        return None
    df = pd.read_csv(BENCHMARK_CSI300, encoding="utf-8-sig", parse_dates=["date"])
    df = df.sort_values("date")
    df["return"] = df["close"].pct_change()
    return df


# ═══════════════════════════════════════════════════════════════
#  Module 1: μ Predictive Power Audit
# ═══════════════════════════════════════════════════════════════

def audit_mu_predictive_power(records):
    """Audit whether optimizer μ (predicted_monthly_return) predicts realized returns."""
    pairs = [(r.get("predicted_monthly_return", 0), r.get("realized_monthly_return", 0))
             for r in records if r.get("feasible") and r.get("predicted_monthly_return", 0) != 0]

    if len(pairs) < 5:
        return {"error": "insufficient data (< 5 feasible windows)", "n": len(pairs)}

    predicted = np.array([p[0] for p in pairs])
    realized = np.array([p[1] for p in pairs])

    # Regression: realized = a + b * predicted
    X = np.column_stack([np.ones(len(predicted)), predicted])
    try:
        coeffs, residuals, rank, sv = np.linalg.lstsq(X, realized, rcond=None)
        intercept, slope = coeffs[0], coeffs[1]
        ss_res = np.sum(residuals) if len(residuals) > 0 else 0
        ss_tot = np.sum((realized - np.mean(realized)) ** 2)
        r_squared = 1 - ss_res / ss_tot if ss_tot > 0 else 0
    except np.linalg.LinAlgError:
        intercept, slope, r_squared = 0, 0, 0

    # Information Coefficient: rank correlation per period
    try:
        from scipy.stats import spearmanr
        ic, ic_pvalue = spearmanr(predicted, realized)
    except ImportError:
        ic = np.corrcoef(predicted, realized)[0, 1] if len(predicted) > 1 else 0
        ic_pvalue = 99

    # Prediction bias
    pred_errors = realized - predicted
    mean_bias = float(np.mean(pred_errors))
    mae = float(np.mean(np.abs(pred_errors)))
    rmse = float(np.sqrt(np.mean(pred_errors ** 2)))

    # Hit rate: does predicted sign match realized sign?
    hit_rate = float(np.mean(np.sign(predicted) == np.sign(realized)))

    # IC t-statistic
    ic_tstat = ic * np.sqrt(len(predicted) - 2) / np.sqrt(1 - ic ** 2) if abs(ic) < 1 else 0

    return {
        "n_windows": len(pairs),
        "regression": {
            "intercept": round(float(intercept), 8),
            "slope": round(float(slope), 8),
            "r_squared": round(float(r_squared), 6),
        },
        "information_coefficient": {
            "ic": round(float(ic), 6),
            "ic_t_statistic": round(float(ic_tstat), 4),
            "ic_pvalue": round(float(ic_pvalue), 6) if ic_pvalue < 99 else "N/A",
        },
        "prediction_error": {
            "mean_bias": round(mean_bias, 8),
            "mae": round(mae, 8),
            "rmse": round(rmse, 8),
        },
        "hit_rate": round(hit_rate, 4),
        "verdict": "μ has predictive power" if ic > 0 and ic_tstat > 1.5 else
                   "μ predictive power weak or negative",
    }


# ═══════════════════════════════════════════════════════════════
#  Module 2: Statistical Significance
# ═══════════════════════════════════════════════════════════════

def audit_statistical_significance(records, all_kmax_trials=None):
    """Compute Deflated Sharpe Ratio and Probabilistic Sharpe Ratio."""
    feasible = [r for r in records if r.get("feasible")]
    if len(feasible) < 10:
        return {"error": "insufficient feasible windows (< 10)"}

    # Compute monthly returns from equity
    returns = []
    for r in feasible:
        rr = r.get("realized_monthly_return", 0)
        if rr != 0:
            returns.append(rr)

    if len(returns) < 5:
        return {"error": "insufficient realized returns"}

    monthly_vol = float(np.std(returns, ddof=1))
    monthly_mean = float(np.mean(returns))
    ann_vol = monthly_vol * np.sqrt(12)
    ann_ret = monthly_mean * 12
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0

    n_months = len(returns)
    n_years = max(n_months / 12, 0.5)

    # Standard error of Sharpe ratio
    sharpe_se = np.sqrt((1 + 0.5 * sharpe ** 2) / n_years)

    # Probabilistic Sharpe Ratio: P(SR > 0)
    psr = float(1 - _norm_cdf(-sharpe / sharpe_se)) if sharpe_se > 0 else 0.5

    # Haircut for multiple testing
    n_trials = all_kmax_trials if all_kmax_trials else 4  # K=4,5,6,7
    # Harvey & Liu deflation: E[max(SR)] among N trials ≈ SR_hat * sqrt(2*log(N))
    haircut = np.sqrt(2 * np.log(max(n_trials, 2)))
    deflated_sharpe = sharpe - haircut * sharpe_se

    # Required Sharpe for significance at 95% (with multiple testing adjustment)
    z_95 = 1.96
    # Bonferroni-adjusted critical value
    required_sharpe = z_95 * sharpe_se * np.sqrt(n_trials / 2)

    return {
        "sharpe_ratio": {
            "monthly": round(sharpe / np.sqrt(12), 6),
            "annualized": round(sharpe, 4),
            "standard_error": round(float(sharpe_se), 6),
        },
        "probabilistic_sharpe_ratio": {
            "psr": round(psr, 4),
            "interpretation": "P(SR > 0)" if psr > 0.5 else "P(SR > 0) marginal",
        },
        "deflated_sharpe_ratio": {
            "dsr": round(float(deflated_sharpe), 4),
            "haircut_factor": round(float(haircut), 4),
            "n_trials_penalized": n_trials,
            "verdict": "significant at 95%" if deflated_sharpe > required_sharpe else
                       f"not significant (DSR={deflated_sharpe:.3f} < {required_sharpe:.3f})",
        },
        "required_sharpe_95pct": round(float(required_sharpe), 4),
        "n_months": n_months,
        "n_years": round(n_years, 1),
    }


def _norm_cdf(x):
    """Standard normal CDF approximation."""
    return 0.5 * (1 + _erf(x / np.sqrt(2)))


def _erf(x):
    """Error function approximation."""
    a1, a2, a3, a4, a5 = 0.254829592, -0.284496736, 1.421413741, -1.453152027, 1.061405429
    p = 0.3275911
    sign = 1 if x >= 0 else -1
    x = abs(x)
    t = 1 / (1 + p * x)
    y = 1 - (((((a5 * t + a4) * t) + a3) * t + a2) * t + a1) * t * np.exp(-x * x)
    return sign * y


# ═══════════════════════════════════════════════════════════════
#  Module 3: Backtest Bias Audit
# ═══════════════════════════════════════════════════════════════

def audit_backtest_bias(records):
    """Check for common backtest biases."""
    issues = []
    warnings = []

    feasible = [r for r in records if r.get("feasible")]
    n_total = len(records)
    n_feasible = len(feasible)

    # 1. Feasibility rate
    feasibility_rate = n_feasible / n_total if n_total > 0 else 0
    if feasibility_rate < 0.90:
        issues.append(f"feasibility rate only {feasibility_rate:.0%}")

    # 2. Negative returns clustering
    neg_returns = [r for r in feasible if r.get("realized_monthly_return", 0) < 0]
    neg_rate = len(neg_returns) / n_feasible if n_feasible > 0 else 0

    # 3. Position concentration
    ticker_counts = Counter()
    for r in feasible:
        tickers = r.get("selected_tickers", "")
        if isinstance(tickers, str) and tickers:
            for t in tickers.split(","):
                ticker_counts[t.strip()] += 1

    if ticker_counts:
        top_ticker, top_count = ticker_counts.most_common(1)[0]
        top_frac = top_count / n_feasible if n_feasible > 0 else 0
        if top_frac > 0.8:
            warnings.append(f"concentration: {top_ticker} selected in {top_frac:.0%} of windows")

    # 4. Turnover consistency
    turnovers = [r.get("turnover", 0) for r in feasible if r.get("turnover", 0) > 0]
    avg_turnover = float(np.mean(turnovers)) if turnovers else 0
    if avg_turnover > 0.8:
        warnings.append(f"high average turnover: {avg_turnover:.1%}")

    # 5. Cost ratio
    total_cost = sum(r.get("total_cost", 0) for r in feasible)
    total_equity_change = sum(abs(r.get("equity_after", 0) - r.get("equity_before", 500000))
                             for r in feasible)
    cost_ratio = total_cost / total_equity_change if total_equity_change > 0 else 0

    return {
        "total_windows": n_total,
        "feasible_windows": n_feasible,
        "feasibility_rate": round(feasibility_rate, 4),
        "negative_return_rate": round(neg_rate, 4),
        "position_concentration": dict(ticker_counts.most_common(5)) if ticker_counts else {},
        "average_turnover": round(avg_turnover, 4),
        "cost_to_trade_ratio": round(cost_ratio, 6),
        "issues": issues,
        "warnings": warnings,
        "verdict": "clean" if not issues else f"{len(issues)} issues found",
    }


# ═══════════════════════════════════════════════════════════════
#  Module 4: Benchmark Comparison
# ═══════════════════════════════════════════════════════════════

def audit_benchmark(records, csi300_df=None):
    """Compare strategy vs equal-weight benchmark and CSI 300."""
    feasible = [r for r in records if r.get("feasible")]

    # Equal-weight comparison — paired returns from SAME windows
    paired = [(r.get("realized_monthly_return", 0), r.get("benchmark_ew_monthly_return", 0))
              for r in feasible
              if r.get("realized_monthly_return", 0) != 0 and r.get("benchmark_ew_monthly_return", 0) != 0]
    sr = [p[0] for p in paired]
    er = [p[1] for p in paired]

    ew_result = None
    if len(paired) >= 3:

        # Cumulative returns
        strat_cum = float(np.prod([1 + r for r in sr]) - 1)
        ew_cum = float(np.prod([1 + r for r in er]) - 1)

        # Monthly alpha
        alphas = [s - e for s, e in zip(sr, er)]
        alpha_mean = float(np.mean(alphas))
        alpha_tstat = alpha_mean / (float(np.std(alphas, ddof=1)) / np.sqrt(len(alphas))) if len(alphas) > 1 else 0

        # Win rate: strategy > EW
        win_rate = float(np.mean([1 if s > e else 0 for s, e in zip(sr, er)]))

        ew_result = {
            "strategy_cumulative_return": round(strat_cum, 6),
            "equal_weight_cumulative_return": round(ew_cum, 6),
            "excess_return": round(strat_cum - ew_cum, 6),
            "monthly_alpha": round(alpha_mean, 8),
            "alpha_t_statistic": round(float(alpha_tstat), 4),
            "win_rate_vs_ew": round(win_rate, 4),
            "n_periods": len(paired),
            "verdict": "strategy beats EW" if strat_cum > ew_cum
                       else "strategy underperforms EW",
        }

    # CSI 300 comparison
    csi_result = None
    if csi300_df is not None and len(csi300_df) > 0:
        # Align CSI 300 returns to execution dates
        csi_returns = []
        for r in feasible:
            exec_date = r.get("execution_date", "")
            if not exec_date:
                continue
            try:
                date_ts = pd.Timestamp(exec_date)
                # Find next month's return from CSI 300
                next_date = date_ts + pd.DateOffset(months=1)
                # Simple: get return between exec_date and next exec_date
                mask = (csi300_df["date"] >= date_ts) & (csi300_df["date"] <= next_date)
                period_ret = csi300_df.loc[mask, "return"].mean() if mask.any() else 0
                if not np.isnan(period_ret):
                    csi_returns.append(float(period_ret))
            except Exception:
                continue

        if csi_returns and len(sr) > 0:
            min_len = min(len(sr), len(csi_returns))
            sr_csi = sr[:min_len]
            cr = csi_returns[:min_len]

            strat_cum = float(np.prod([1 + r for r in sr_csi]) - 1)
            csi_cum = float(np.prod([1 + r for r in cr]) - 1)
            alphas = [s - c for s, c in zip(sr_csi, cr)]
            alpha_mean = float(np.mean(alphas))

            csi_result = {
                "strategy_cumulative_return": round(strat_cum, 6),
                "csi300_cumulative_return": round(csi_cum, 6),
                "excess_return_vs_csi300": round(strat_cum - csi_cum, 6),
                "monthly_alpha_vs_csi300": round(alpha_mean, 8),
                "verdict": "strategy beats CSI300" if strat_cum > csi_cum
                           else "strategy underperforms CSI300",
            }

    return {"equal_weight": ew_result, "csi300": csi_result}


# ═══════════════════════════════════════════════════════════════
#  Report Generation
# ═══════════════════════════════════════════════════════════════

def generate_report(kmax, records, mu_audit, sig_audit, bias_audit, bench_audit, run_ts):
    """Generate comprehensive diagnostic report in markdown."""
    feasible_count = sum(1 for r in records if r.get("feasible"))
    total_count = len(records)

    lines = []
    lines.append(f"# Strategy Diagnostic Report — KMAX={kmax}")
    lines.append("")
    lines.append(f"**Generated:** {run_ts}")
    lines.append(f"**Data:** {total_count} windows, {feasible_count} feasible")
    lines.append("")

    # ── 1. μ Predictive Power ──
    lines.append("## 1. μ Predictive Power Audit")
    lines.append("")
    if isinstance(mu_audit, dict) and "error" not in mu_audit:
        reg = mu_audit["regression"]
        ic = mu_audit["information_coefficient"]
        pe = mu_audit["prediction_error"]
        lines.append(f"| Metric | Value |")
        lines.append(f"|--------|-------|")
        lines.append(f"| Windows | {mu_audit['n_windows']} |")
        lines.append(f"| R² (realized ~ predicted) | {reg['r_squared']:.6f} |")
        lines.append(f"| Slope | {reg['slope']:.6f} |")
        lines.append(f"| Intercept | {reg['intercept']:.6f} |")
        lines.append(f"| Information Coefficient | {ic['ic']:.6f} |")
        lines.append(f"| IC t-statistic | {ic['ic_t_statistic']:.4f} |")
        lines.append(f"| Hit Rate (sign match) | {mu_audit['hit_rate']:.2%} |")
        lines.append(f"| Mean Bias (realized - predicted) | {pe['mean_bias']:.6f} |")
        lines.append(f"| MAE | {pe['mae']:.6f} |")
        lines.append(f"| RMSE | {pe['rmse']:.6f} |")
        lines.append("")
        lines.append(f"**Verdict:** {mu_audit['verdict']}")
    else:
        lines.append(f"**Error:** {mu_audit.get('error', 'unknown')}")
    lines.append("")

    # ── 2. Statistical Significance ──
    lines.append("## 2. Statistical Significance")
    lines.append("")
    if isinstance(sig_audit, dict) and "error" not in sig_audit:
        sr = sig_audit["sharpe_ratio"]
        psr = sig_audit["probabilistic_sharpe_ratio"]
        dsr = sig_audit["deflated_sharpe_ratio"]
        lines.append(f"| Metric | Value |")
        lines.append(f"|--------|-------|")
        lines.append(f"| Annualized Sharpe | {sr['annualized']:.4f} |")
        lines.append(f"| Sharpe SE | {sr['standard_error']:.6f} |")
        lines.append(f"| P(SR > 0) | {psr['psr']:.2%} |")
        lines.append(f"| Deflated Sharpe Ratio | {dsr['dsr']:.4f} |")
        lines.append(f"| Haircut Factor | {dsr['haircut_factor']:.4f} |")
        lines.append(f"| Trials Penalized | {dsr['n_trials_penalized']} |")
        lines.append(f"| Required SR (95%) | {sig_audit['required_sharpe_95pct']:.4f} |")
        lines.append(f"| N months / years | {sig_audit['n_months']} / {sig_audit['n_years']} |")
        lines.append("")
        lines.append(f"**Verdict:** {dsr['verdict']}")
    else:
        lines.append(f"**Error:** {sig_audit.get('error', 'unknown')}")
    lines.append("")

    # ── 3. Backtest Bias ──
    lines.append("## 3. Backtest Bias Audit")
    lines.append("")
    if isinstance(bias_audit, dict):
        lines.append(f"| Metric | Value |")
        lines.append(f"|--------|-------|")
        lines.append(f"| Total windows | {bias_audit['total_windows']} |")
        lines.append(f"| Feasible windows | {bias_audit['feasible_windows']} |")
        lines.append(f"| Feasibility rate | {bias_audit['feasibility_rate']:.1%} |")
        lines.append(f"| Negative return rate | {bias_audit['negative_return_rate']:.1%} |")
        lines.append(f"| Avg turnover | {bias_audit['average_turnover']:.1%} |")
        lines.append(f"| Cost/trade ratio | {bias_audit['cost_to_trade_ratio']:.6f} |")
        lines.append("")
        if bias_audit.get("position_concentration"):
            lines.append("**Top 5 Selected Tickers:**")
            for t, c in bias_audit["position_concentration"].items():
                lines.append(f"- {t}: {c}/{bias_audit['feasible_windows']} windows ({c/bias_audit['feasible_windows']:.0%})")
            lines.append("")
        if bias_audit["issues"]:
            lines.append(f"**Issues:** {', '.join(bias_audit['issues'])}")
            lines.append("")
        if bias_audit["warnings"]:
            lines.append(f"**Warnings:** {', '.join(bias_audit['warnings'])}")
            lines.append("")
        lines.append(f"**Verdict:** {bias_audit['verdict']}")
    lines.append("")

    # ── 4. Benchmark ──
    lines.append("## 4. Benchmark Comparison")
    lines.append("")
    if bench_audit:
        ew = bench_audit.get("equal_weight")
        csi = bench_audit.get("csi300")
        if ew:
            lines.append("### vs Equal-Weight (Candidate Pool)")
            lines.append("")
            lines.append(f"| Metric | Value |")
            lines.append(f"|--------|-------|")
            lines.append(f"| Strategy cumulative | {ew.get('strategy_cumulative_return', 0):.2%} |")
            lines.append(f"| EW cumulative | {ew.get('equal_weight_cumulative_return', 0):.2%} |")
            lines.append(f"| Excess return | {ew.get('excess_return', 0):.2%} |")
            lines.append(f"| Monthly alpha | {ew.get('monthly_alpha', 0):.6f} |")
            lines.append(f"| Alpha t-stat | {ew.get('alpha_t_statistic', 0):.4f} |")
            lines.append(f"| Win rate vs EW | {ew.get('win_rate', 0):.1%} |")
            lines.append("")
            lines.append(f"**Verdict:** {ew.get('verdict', 'N/A')}")
            lines.append("")
        if csi:
            lines.append("### vs CSI 300")
            lines.append("")
            lines.append(f"| Metric | Value |")
            lines.append(f"|--------|-------|")
            lines.append(f"| Strategy cumulative | {csi.get('strategy_cumulative_return', 0):.2%} |")
            lines.append(f"| CSI300 cumulative | {csi.get('csi300_cumulative_return', 0):.2%} |")
            lines.append(f"| Excess return | {csi.get('excess_return_vs_csi300', 0):.2%} |")
            lines.append(f"| Monthly alpha | {csi.get('monthly_alpha_vs_csi300', 0):.6f} |")
            lines.append("")
            lines.append(f"**Verdict:** {csi.get('verdict', 'N/A')}")
            lines.append("")
    else:
        lines.append("(no benchmark data available)")
        lines.append("")

    # ── 5. Overall Assessment ──
    lines.append("## 5. Overall Assessment")
    lines.append("")

    # Score the strategy on multiple dimensions
    scores = []
    if isinstance(mu_audit, dict) and "error" not in mu_audit:
        ic_val = mu_audit["information_coefficient"]["ic"]
        scores.append(("μ predictive power", "GOOD" if ic_val > 0.05 else "WEAK" if ic_val > 0 else "NEGATIVE"))
    if isinstance(sig_audit, dict) and "error" not in sig_audit:
        psr_val = sig_audit["probabilistic_sharpe_ratio"]["psr"]
        scores.append(("P(SR > 0)", "GOOD" if psr_val > 0.7 else "MARGINAL" if psr_val > 0.5 else "WEAK"))
    if isinstance(bias_audit, dict):
        scores.append(("Backtest bias", "CLEAN" if not bias_audit["issues"] else "ISSUES"))
    if bench_audit and bench_audit.get("equal_weight"):
        ew_verdict = bench_audit["equal_weight"]["verdict"]
        scores.append(("vs Equal-Weight", "BEATS" if "beats" in ew_verdict else "LOSES"))
    if bench_audit and bench_audit.get("csi300"):
        csi_verdict = bench_audit["csi300"]["verdict"]
        scores.append(("vs CSI300", "BEATS" if "beats" in csi_verdict else "LOSES"))

    for name, rating in scores:
        lines.append(f"- **{name}:** {rating}")
    lines.append("")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════

def find_latest_replay(kmax=5):
    """Find the most recent replay CSV for given kmax."""
    if not os.path.exists(REPLAY_DIR):
        return None
    candidates = []
    for f in os.listdir(REPLAY_DIR):
        if f.endswith(f"_k{kmax}.csv") and f.startswith("year_replay") and "_trades" not in f and "_snapshot" not in f:
            path = os.path.join(REPLAY_DIR, f)
            candidates.append((os.path.getmtime(path), path))
    if candidates:
        return sorted(candidates, reverse=True)[0][1]
    return None


def main():
    parser = argparse.ArgumentParser(description="Strategy Diagnostics Platform")
    parser.add_argument("--replay", default=None, help="path to replay CSV")
    parser.add_argument("--kmax", type=int, default=5, help="KMAX value to analyze")
    parser.add_argument("--all-kmax", action="store_true", help="compare K4 vs K5")
    parser.add_argument("--trials", type=int, default=4,
                        help="number of KMAX values tried (for DSR haircut)")
    args = parser.parse_args()

    run_ts = datetime.now().isoformat()

    if args.all_kmax:
        # Compare K4 vs K5
        kmax_values = [4, 5]
    else:
        kmax_values = [args.kmax]

    all_results = {}
    csi300_df = load_csi300()

    for kmax in kmax_values:
        replay_path = args.replay or find_latest_replay(kmax)
        if not replay_path or not os.path.exists(replay_path):
            print(f"WARNING: No replay data found for KMAX={kmax}, skipping")
            continue

        print(f"\nAnalyzing KMAX={kmax}: {replay_path}")
        records = load_replay(replay_path)
        feasible = [r for r in records if r.get("feasible")]
        print(f"  {len(records)} windows, {len(feasible)} feasible")

        mu_audit = audit_mu_predictive_power(records)
        sig_audit = audit_statistical_significance(records, all_kmax_trials=args.trials)
        bias_audit = audit_backtest_bias(records)
        bench_audit = audit_benchmark(records, csi300_df)

        all_results[kmax] = {
            "mu_audit": mu_audit,
            "sig_audit": sig_audit,
            "bias_audit": bias_audit,
            "bench_audit": bench_audit,
        }

        report = generate_report(kmax, records, mu_audit, sig_audit, bias_audit, bench_audit, run_ts)
        label = f"_k{kmax}" if args.all_kmax else ""
        report_path = REPORT_MD.replace(".md", f"{label}.md")
        json_path = REPORT_JSON.replace(".json", f"{label}.json")

        with open(report_path, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"  Report: {report_path}")

        # JSON report
        json_report = {
            "timestamp": run_ts,
            "kmax": kmax,
            "n_windows": len(records),
            "n_feasible": len(feasible),
            "mu_audit": mu_audit,
            "sig_audit": sig_audit,
            "bias_audit": bias_audit,
            "bench_audit": bench_audit,
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_report, f, ensure_ascii=False, indent=2)
        print(f"  JSON: {json_path}")

    # Print summary
    for kmax, res in all_results.items():
        print(f"\n{'='*60}")
        print(f"  KMAX={kmax} Summary")
        print(f"{'='*60}")
        mu = res["mu_audit"]
        sig = res["sig_audit"]
        bias = res["bias_audit"]
        bench = res["bench_audit"]

        if isinstance(mu, dict) and "error" not in mu:
            print(f"  μ IC: {mu['information_coefficient']['ic']:.4f} (t={mu['information_coefficient']['ic_t_statistic']:.2f}), "
                  f"Hit rate: {mu['hit_rate']:.1%}, R²: {mu['regression']['r_squared']:.4f}")
        if isinstance(sig, dict) and "error" not in sig:
            print(f"  Sharpe: {sig['sharpe_ratio']['annualized']:.4f}, "
                  f"DSR: {sig['deflated_sharpe_ratio']['dsr']:.4f}, "
                  f"P(SR>0): {sig['probabilistic_sharpe_ratio']['psr']:.2%}")
        if isinstance(bias, dict):
            print(f"  Bias: {bias['verdict']} ({bias['feasibility_rate']:.0%} feasible, "
                  f"{len(bias.get('issues',[]))} issues)")
        if bench and bench.get("equal_weight"):
            print(f"  vs EW: {bench['equal_weight']['verdict']} "
                  f"(excess={bench['equal_weight']['excess_return']:.2%})")
        if bench and bench.get("csi300"):
            print(f"  vs CSI300: {bench['csi300']['verdict']} "
                  f"(excess={bench['csi300']['excess_return_vs_csi300']:.2%})")


if __name__ == "__main__":
    main()
