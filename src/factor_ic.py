"""
Phase 4: Factor IC / ICIR dynamic weighting

计算每个因子的历史 IC (信息系数)，基于 ICIR 动态调整因子权重。
不直接改交易执行层。

不可靠因子 (VAL/QUAL/SIZE) 因缺少历史价格/财务/市值数据，IC 标记为 NaN。
Spearman rank correlation 用于 IC 计算，对异常值更稳健。
"""
import numpy as np
import csv
import os

FACTOR_NAMES = ["动量(MOM)", "波动率(VOL)", "价值(VAL)", "质量(QUAL)", "市值(SIZE)"]

# 标记哪些因子可以仅从 returns 重建历史 IC
# MOM + VOL: 仅需 returns[t-252:t]
# VAL: 需要历史 prices (当前价=未来函数)
# QUAL: 需要历史 financials (不可得)
# SIZE: 需要历史 mkt_caps (不可得)
FACTOR_REQUIRES_ONLY_RETURNS = [True, True, False, False, False]


def compute_factor_ic_series(
    returns,
    date_labels=None,
    ic_lookback_periods=12,
    forward_return_days=20,
    lookback_days=252,
    min_assets_per_period=5,
    factor_names=None,
    factor_valid_mask=None,
):
    """计算每个因子的历史 IC 时间序列。

    对每个历史再平衡时点 t:
      - 用 returns[t-lookback_days:t] 计算因子暴露
      - 用 returns[t:t+forward_return_days] 累计收益作为前向收益
      - IC = Spearman rank corr(因子暴露[:,j], 前向收益)

    Args:
        returns: (T, N) ndarray 日收益矩阵
        date_labels: list[str] or None, 日期标签 (供报告使用)
        ic_lookback_periods: int, 历史回看期数 (默认 12)
        forward_return_days: int, 前向收益天数 (默认 20)
        lookback_days: int, 因子计算回看天数 (默认 252)
        min_assets_per_period: int, 每期最少有效股票数
        factor_names: list[str] or None
        factor_valid_mask: list[bool] or None, 哪些因子可重建 IC

    Returns:
        dict with keys:
            ic_matrix: (n_periods, n_factors) ndarray
            date_info: dict or None
            n_assets_per_period: list[int]
            n_valid_periods: int
            n_assets_total: int
            warnings: list[str]
    """
    T, N = returns.shape
    n_factors = len(factor_names) if factor_names else 5
    if factor_valid_mask is None:
        factor_valid_mask = [True] * n_factors
    if factor_names is None:
        factor_names = FACTOR_NAMES[:n_factors]

    ic_matrix = np.full((ic_lookback_periods, n_factors), np.nan)
    rebalance_dates = []
    forward_starts = []
    forward_ends = []
    n_assets_list = []
    warnings = []

    # 按步长滑动
    step = max(forward_return_days, 1)

    for i in range(ic_lookback_periods):
        t_end = T - (i + 1) * step  # 再平衡时点 (历史, 不在当前)
        t_start = t_end - lookback_days

        if t_start < 0:
            warnings.append(
                f"period {i}: insufficient history (need {lookback_days} days, "
                f"have {t_end})"
            )
            break

        lookback_rets = returns[t_start:t_end]       # (L, N)
        forward_rets_raw = returns[t_end:t_end + forward_return_days]  # (F, N)

        if forward_rets_raw.shape[0] < 2:
            warnings.append(
                f"period {i}: insufficient forward returns "
                f"({forward_rets_raw.shape[0]} days)"
            )
            break

        # 过滤: lookback 和 forward 都有效的股票
        valid_lb = ~np.isnan(lookback_rets).all(axis=0)
        valid_fw = ~np.isnan(forward_rets_raw).all(axis=0)
        valid_cols = valid_lb & valid_fw
        n_valid_assets = int(np.sum(valid_cols))

        if n_valid_assets < min_assets_per_period:
            warnings.append(
                f"period {i}: only {n_valid_assets} valid assets "
                f"(need {min_assets_per_period}), skipping"
            )
            n_assets_list.append(n_valid_assets)
            continue

        # 计算因子暴露 (仅用 returns, 不传 prices/financials/mkt_caps)
        factor_raw = _compute_factor_scores_from_returns(lookback_rets)
        # 过滤 NaN 列
        for j in range(n_factors):
            col = factor_raw[:, j]
            if not np.all(np.isnan(col)):
                valid = ~np.isnan(col)
                if valid.sum() >= 3:
                    mu = np.mean(col[valid])
                    sd = np.std(col[valid], ddof=1)
                    sd = max(sd, 1e-8)
                    factor_raw[valid, j] = (col[valid] - mu) / sd

        # 前向累计收益 (复利)
        fwd_cum = np.prod(1.0 + forward_rets_raw, axis=0) - 1.0  # (N,)

        # 每因子计算 Spearman rank IC
        for j in range(n_factors):
            if not factor_valid_mask[j]:
                continue  # 不可靠因子, 保持 NaN

            factor_col = factor_raw[:, j][valid_cols]  # (K,)
            fwd_col = fwd_cum[valid_cols]              # (K,)

            ic_val = _safe_spearman(factor_col, fwd_col)
            if ic_val is not None:
                ic_matrix[i, j] = ic_val
            else:
                warnings.append(
                    f"period {i}, factor {factor_names[j]}: "
                    f"spearmanr returned NaN (constant or insufficient variance)"
                )

        n_assets_list.append(n_valid_assets)

        # 日期信息
        if date_labels is not None and t_end < len(date_labels):
            rebalance_dates.append(str(date_labels[t_end]))
            fw_end_idx = min(t_end + forward_return_days, len(date_labels) - 1)
            forward_starts.append(str(date_labels[t_end]))
            forward_ends.append(str(date_labels[fw_end_idx]))
        else:
            rebalance_dates.append("")
            forward_starts.append("")
            forward_ends.append("")

    n_valid_periods = int(np.sum(~np.isnan(ic_matrix).all(axis=1)))

    return {
        "ic_matrix": ic_matrix,
        "date_info": {
            "rebalance_dates": rebalance_dates,
            "forward_starts": forward_starts,
            "forward_ends": forward_ends,
        } if date_labels is not None else None,
        "n_assets_per_period": n_assets_list,
        "n_valid_periods": n_valid_periods,
        "n_assets_total": N,
        "warnings": warnings,
    }


def _compute_factor_scores_from_returns(returns):
    """从 returns 重建因子得分 (仅用 returns 依赖)。

    与 factors.py:compute_factor_scores 对齐，但不传 prices/financials/mkt_caps。
    VAL/QUAL/SIZE 会全为 nan。
    """
    n_periods, n_assets = returns.shape
    valid_mask = ~np.isnan(returns).all(axis=0)

    # 动量因子 (6个月累计)
    mom_window = min(6, n_periods)
    mom_rets = returns[-mom_window:, :]
    momentum = np.full(n_assets, np.nan)
    for i in range(n_assets):
        col = mom_rets[:, i]
        col = col[~np.isnan(col)]
        if len(col) >= 3:
            momentum[i] = (1 + col).prod() - 1
    momentum[~valid_mask] = np.nan

    # 波动率因子 (年化波动率倒数)
    volatility = np.full(n_assets, np.nan)
    for i in range(n_assets):
        col = returns[:, i]
        col = col[~np.isnan(col)]
        if len(col) >= 6:
            volatility[i] = 1.0 / max(
                np.std(col, ddof=1) * np.sqrt(12) + 0.001, 0.001
            )
    volatility[~valid_mask] = np.nan

    # VAL/QUAL/SIZE: 无历史数据, 全 nan
    value = np.full(n_assets, np.nan)
    quality = np.full(n_assets, np.nan)
    size_factor = np.full(n_assets, np.nan)

    return np.column_stack([momentum, volatility, value, quality, size_factor])


def _safe_spearman(x, y):
    """安全的 Spearman rank correlation, 处理常数/NaN/小样本。

    Returns:
        float or None (if computation failed)
    """
    from scipy.stats import spearmanr

    # 去除 NaN
    mask = ~np.isnan(x) & ~np.isnan(y)
    x_clean = x[mask]
    y_clean = y[mask]

    if len(x_clean) < 5:
        return None

    # 检查常数
    if np.std(x_clean) < 1e-15 or np.std(y_clean) < 1e-15:
        return None

    try:
        result = spearmanr(x_clean, y_clean)
        corr = float(result.correlation)
        if np.isnan(corr):
            return None
        return corr
    except Exception:
        return None


def compute_icir_weights(
    ic_matrix,
    factor_valid_mask=None,
    allow_negative_ic=False,
    min_ic_periods=6,
    min_valid_factors=1,
):
    """从 IC 矩阵计算 ICIR 并生成因子权重。

    Args:
        ic_matrix: (n_periods, n_factors) ndarray, 含 NaN
        factor_valid_mask: list[bool] or None
        allow_negative_ic: bool, Phase 4 v1 不支持 (强制 nonnegative)
        min_ic_periods: int, 最少有效 IC 期数
        min_valid_factors: int, 至少需要几个因子有有效 ICIR

    Returns:
        dict with keys:
            weights: (n_factors,) ndarray
            ic_mean: (n_factors,)
            ic_std: (n_factors,)
            icir_raw: (n_factors,)
            icir_clipped: (n_factors,)
            fallback: bool
            fallback_reason: str or None
            warnings: list[str]
    """
    n_periods, n_factors = ic_matrix.shape
    if factor_valid_mask is None:
        factor_valid_mask = [True] * n_factors

    ic_mean = np.full(n_factors, np.nan)
    ic_std = np.full(n_factors, np.nan)
    icir_raw = np.full(n_factors, np.nan)
    icir_clipped = np.full(n_factors, np.nan)
    warnings = []

    if allow_negative_ic:
        warnings.append(
            "negative IC weighting not supported in Phase 4, "
            "using nonnegative ICIR instead"
        )

    for j in range(n_factors):
        if not factor_valid_mask[j]:
            continue  # 保持 NaN

        valid_ic = ic_matrix[:, j][~np.isnan(ic_matrix[:, j])]
        if len(valid_ic) < min_ic_periods:
            continue  # 保持 NaN

        ic_mean[j] = float(np.mean(valid_ic))
        ic_std[j] = float(np.std(valid_ic, ddof=1))
        if ic_std[j] < 1e-8:
            icir_raw[j] = 0.0
        else:
            icir_raw[j] = ic_mean[j] / ic_std[j]

        # 强制 nonnegative
        icir_clipped[j] = max(icir_raw[j], 0.0)

    # 判定 fallback
    valid_icir = np.isfinite(icir_clipped) & (icir_clipped > 0)
    n_valid_icir = int(np.sum(valid_icir))

    if n_valid_icir < min_valid_factors:
        weights = np.ones(n_factors) / n_factors
        reasons = []
        # 找出具体原因
        n_with_icir = int(np.sum(np.isfinite(icir_clipped)))
        n_positive = int(np.sum(valid_icir))
        valid_factors = int(np.sum(factor_valid_mask))
        if valid_factors == 0:
            reasons.append("no valid factors for IC computation")
        elif n_with_icir == 0:
            reasons.append(
                f"insufficient IC periods (need {min_ic_periods})"
            )
        elif n_positive == 0:
            reasons.append("all ICIR <= 0 or NaN")
        fallback_reason = "; ".join(reasons) if reasons else \
            f"valid ICIR factors ({n_valid_icir}) < min_valid_factors ({min_valid_factors})"
        return {
            "weights": weights,
            "ic_mean": ic_mean,
            "ic_std": ic_std,
            "icir_raw": icir_raw,
            "icir_clipped": icir_clipped,
            "fallback": True,
            "fallback_reason": fallback_reason,
            "warnings": warnings,
        }

    # 归一化
    weights = np.zeros(n_factors)
    weights[valid_icir] = icir_clipped[valid_icir] / np.sum(icir_clipped[valid_icir])

    return {
        "weights": weights,
        "ic_mean": ic_mean,
        "ic_std": ic_std,
        "icir_raw": icir_raw,
        "icir_clipped": icir_clipped,
        "fallback": False,
        "fallback_reason": None,
        "warnings": warnings,
    }


def build_ic_report(ic_data, weights_info, factor_names, date_labels=None):
    """构建 factor_ic_report.csv 的 report rows。

    Args:
        ic_data: dict from compute_factor_ic_series
        weights_info: dict from compute_icir_weights
        factor_names: list[str]
        date_labels: list[str] or None

    Returns:
        list[dict]
    """
    ic_matrix = ic_data["ic_matrix"]
    n_periods, n_factors = ic_matrix.shape
    date_info = ic_data.get("date_info")

    weights_arr = weights_info.get("weights", np.ones(n_factors) / n_factors)
    fallback = weights_info.get("fallback", False)
    fallback_reason = weights_info.get("fallback_reason", "")
    method_used = "equal" if fallback else "icir"

    rows = []
    for j in range(n_factors):
        fname = factor_names[j] if j < len(factor_names) else f"factor_{j}"
        for i in range(n_periods):
            ic_val = ic_matrix[i, j]
            if np.isnan(ic_val) and i >= ic_data.get("n_valid_periods", n_periods):
                continue  # skip periods beyond valid range

            rd = ""
            fs = ""
            fe = ""
            ri = ""
            if date_info is not None and i < len(date_info.get("rebalance_dates", [])):
                rd = date_info["rebalance_dates"][i]
                fs = date_info["forward_starts"][i]
                fe = date_info["forward_ends"][i]
            else:
                ri = str(i + 1) if not np.isnan(ic_val) else ""

            n_assets = (
                ic_data["n_assets_per_period"][i]
                if i < len(ic_data["n_assets_per_period"])
                else 0
            )

            # per-period warning for unreliable factors
            p_warning = ""
            if not FACTOR_REQUIRES_ONLY_RETURNS[j] and not np.isnan(ic_val):
                p_warning = (
                    "factor requires historical price/financials/mkt_cap data, "
                    "IC may be unreliable"
                )
            elif np.isnan(ic_val) and i < ic_data.get("n_valid_periods", n_periods):
                p_warning = "IC computation failed (constant or insufficient variance)"

            rows.append({
                "factor_name": fname,
                "rebalance_date": rd,
                "forward_start": fs,
                "forward_end": fe,
                "rebalance_index": ri,
                "ic": round(float(ic_val), 6) if not (np.isnan(ic_val)) else "",
                "ic_mean": round(float(weights_info["ic_mean"][j]), 6)
                if not np.isnan(weights_info["ic_mean"][j]) else "",
                "ic_std": round(float(weights_info["ic_std"][j]), 6)
                if not np.isnan(weights_info["ic_std"][j]) else "",
                "icir_raw": round(float(weights_info["icir_raw"][j]), 6)
                if not np.isnan(weights_info["icir_raw"][j]) else "",
                "icir_clipped": round(float(weights_info["icir_clipped"][j]), 6)
                if not np.isnan(weights_info["icir_clipped"][j]) else "",
                "factor_weight": round(float(weights_arr[j]), 6),
                "factor_valid": bool(FACTOR_REQUIRES_ONLY_RETURNS[j]),
                "n_assets": n_assets,
                "n_valid_periods": ic_data.get("n_valid_periods", 0),
                "method_used": method_used,
                "fallback_reason": fallback_reason,
                "warning": p_warning if i == 0 else "",
            })

    return rows


def build_fallback_ic_report(factor_names, n_assets, fallback_reason):
    """小样本 fallback 时生成 report rows (每因子一行)。"""
    rows = []
    for fn in factor_names:
        rows.append({
            "factor_name": fn,
            "rebalance_date": "",
            "forward_start": "",
            "forward_end": "",
            "rebalance_index": "",
            "ic": "",
            "ic_mean": "",
            "ic_std": "",
            "icir_raw": "",
            "icir_clipped": "",
            "factor_weight": round(1.0 / len(factor_names), 6),
            "factor_valid": True,
            "n_assets": n_assets,
            "n_valid_periods": 0,
            "method_used": "equal",
            "fallback_reason": fallback_reason,
            "warning": "",
        })
    return rows


def write_ic_report(report_rows, output_dir):
    """Write factor_ic_report.csv."""
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "factor_ic_report.csv")
    fields = [
        "factor_name", "rebalance_date", "forward_start", "forward_end",
        "rebalance_index", "ic", "ic_mean", "ic_std", "icir_raw", "icir_clipped",
        "factor_weight", "factor_valid", "n_assets", "n_valid_periods",
        "method_used", "fallback_reason", "warning",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(report_rows)
    print(f"  IC因子报告: {path}")
    return path
