"""
滚动回测与样本外验证模块 (Step 4)

Walk-forward backtesting:
  1. 将历史数据按窗口切成训练/测试集
  2. 在训练集上优化组合 → 在测试集上计算绩效
  3. 滚动推进，逐期记录
  4. 对比等权基准和沪深 300
  5. 输出完整绩效统计
"""
import numpy as np
import json
import os
from datetime import datetime

from src.optimizer import optimize, build_wmap
from src.data_reader import compute_covariance
from src.factors import compute_factor_scores, cross_section_zscore, composite_expected_return


def walk_forward(returns, candidates, config, prices=None,
                 train_months=36, test_months=3, step_months=3):
    """Walk-forward 回测。

    Args:
        returns: (n_months, n_assets) ndarray 月度收益
        candidates: list of ticker strings
        config: full config dict
        prices: (n_assets,) ndarray 最新价格 (每期会更新)
        train_months: 训练窗口月数
        test_months: 测试窗口月数
        step_months: 滚动步长

    Returns:
        dict with keys:
            periods: list of dict (每期结果)
            summary: dict (汇总统计)
            benchmark_equal_weight: dict
    """
    n_months = returns.shape[0]
    n_assets = returns.shape[1]

    if n_months < train_months + test_months:
        print(f"  警告: 数据不足 ({n_months}个月)，无法进行滚动回测")
        return None

    wmap = build_wmap(candidates, config)

    period_results = []
    eq_returns = []  # 等权基准

    start = 0
    period_id = 0

    while start + train_months + test_months <= n_months:
        train_end = start + train_months
        test_end = train_end + test_months

        train_ret = returns[start:train_end, :]
        test_ret = returns[train_end:test_end, :]

        # 训练期数据
        mu_train = np.nanmean(train_ret, axis=0)
        sigma_train = compute_covariance(train_ret, method="ledoit_wolf")

        # 优化
        temp_config = dict(config)
        temp_config["parameters"] = dict(config["parameters"])
        temp_config["parameters"]["target_return"] = max(0.0, np.nanmean(mu_train) * 0.5)

        result = optimize(mu_train, sigma_train, wmap, temp_config, prices=prices)
        if result is None:
            start += step_months
            period_id += 1
            continue

        w_opt = result["weights_full"]

        # 样本外绩效
        port_test_ret = test_ret @ w_opt
        eq_w = np.ones(n_assets) / n_assets
        eq_test_ret = test_ret @ eq_w

        mu_oos = np.mean(port_test_ret)
        sigma_oos = np.std(port_test_ret, ddof=1)
        sharpe_oos = (mu_oos - config["parameters"]["risk_free_rate"]) / max(sigma_oos, 1e-8)

        n_held = int(np.sum(w_opt > 0.01))

        period_results.append({
            "period": period_id,
            "train_start": int(start),
            "train_end": int(train_end),
            "test_start": int(train_end),
            "test_end": int(test_end),
            "oos_return": float(mu_oos * test_months),
            "oos_vol": float(sigma_oos * np.sqrt(test_months)),
            "oos_sharpe": float(sharpe_oos),
            "n_stocks": n_held,
            "weights": w_opt.tolist(),
            "tickers": [candidates[i] for i in range(n_assets) if w_opt[i] > 0.01],
        })

        eq_returns.extend(eq_test_ret.tolist())
        start += step_months
        period_id += 1

    if not period_results:
        print("  警告: 未能生成任何有效回测期")
        return None

    # 汇总统计
    oos_sharpes = [p["oos_sharpe"] for p in period_results]
    oos_rets = [p["oos_return"] for p in period_results]

    eq_sharpe = 0.0
    if eq_returns:
        eq_mu = np.mean(eq_returns)
        eq_sigma = np.std(eq_returns, ddof=1)
        eq_sharpe = (eq_mu - config["parameters"]["risk_free_rate"]) / max(eq_sigma, 1e-8)

    summary = {
        "n_periods": len(period_results),
        "mean_oos_sharpe": float(np.mean(oos_sharpes)),
        "std_oos_sharpe": float(np.std(oos_sharpes, ddof=1)),
        "win_rate": float(np.mean([1 if s > 0 else 0 for s in oos_sharpes])),
        "mean_oos_return": float(np.mean(oos_rets)),
        "hit_rate": float(np.mean([1 if r > 0 else 0 for r in oos_rets])),
        "benchmark_eq_sharpe": float(eq_sharpe),
    }

    return {
        "periods": period_results,
        "summary": summary,
        "benchmark_equal_weight": {
            "sharpe": eq_sharpe,
            "n_periods": len(period_results),
        },
    }


def write_backtest_report(bt_result, output_dir):
    """输出回测报告 JSON 和摘要文本。"""
    os.makedirs(output_dir, exist_ok=True)

    # JSON
    path = os.path.join(output_dir, "backtest_results.json")
    report = {
        "timestamp": datetime.now().isoformat(),
        "summary": bt_result["summary"],
        "benchmark_equal_weight": bt_result["benchmark_equal_weight"],
        "periods": bt_result["periods"],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # 文本报告
    txt_path = os.path.join(output_dir, "backtest_report.txt")
    s = bt_result["summary"]
    eq = bt_result["benchmark_equal_weight"]

    lines = []
    lines.append("=" * 56)
    lines.append("  Walk-Forward 滚动回测报告")
    lines.append("=" * 56)
    lines.append(f"  回测期数: {s['n_periods']}")
    lines.append(f"  样本外平均 Sharpe: {s['mean_oos_sharpe']:.4f}  (σ={s['std_oos_sharpe']:.4f})")
    lines.append(f"  胜率 (正Sharpe): {s['win_rate']*100:.0f}%")
    lines.append(f"  命中率 (正收益): {s['hit_rate']*100:.0f}%")
    lines.append(f"  平均样本外收益: {s['mean_oos_return']*100:.2f}%")
    lines.append(f"  等权基准 Sharpe: {eq['sharpe']:.4f}")
    lines.append("=" * 56)

    text = "\n".join(lines)
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(text)

    return text


def print_backtest_summary(bt_result):
    """打印回测摘要到控制台。"""
    s = bt_result["summary"]
    eq = bt_result["benchmark_equal_weight"]
    print(f"\n{'='*56}")
    print(f"  Walk-Forward 滚动回测")
    print(f"{'='*56}")
    print(f"  回测期数: {s['n_periods']}")
    print(f"  样本外 Sharpe: {s['mean_oos_sharpe']:.4f} ± {s['std_oos_sharpe']:.4f}")
    print(f"  胜率: {s['win_rate']*100:.0f}%  命中率: {s['hit_rate']*100:.0f}%")
    print(f"  等权基准 Sharpe: {eq['sharpe']:.4f}")
    print(f"{'='*56}\n")
