"""
预期收益收缩估计模块 (Phase 3 + Phase 3.1)

将原始预期收益 μ_raw 通过 shrinkage 收缩到更稳健的估计：
    μ_shrunk = λ × μ_aligned + (1-λ) × μ_base

Phase 3.1: 在 shrinkage 前做 frequency alignment
    factor_model 输出月频 μ → 转为日频 μ，与 sigma/rf/target 对齐

用法:
    from src.expected_return import shrink_expected_returns
    mu_final, report = shrink_expected_returns(mu_raw, config, returns=returns)
"""
import numpy as np
import csv
import os


def _align_frequency(mu_raw, source, target_frequency, config):
    """将 factor_model 月频 μ 转换为与 returns/sigma 同频。

    Args:
        mu_raw: (N,) ndarray 原始预期收益
        source: "factor_model" | "historical_mean"
        target_frequency: "daily" | "monthly" | "unknown" (来自 returns 检测)
        config: holdings.yaml 完整配置字典

    Returns:
        mu_aligned: (N,) ndarray
        raw_frequency: str (raw μ 的频率)
        frequency_adjusted: bool
        warnings: list of str
    """
    er_cfg = config.get("expected_return", {})
    if not isinstance(er_cfg, dict):
        er_cfg = {}
    fa_cfg = er_cfg.get("frequency_alignment", {})

    enabled = fa_cfg.get("enabled", True)
    fm_freq = fa_cfg.get("factor_model_frequency", "monthly")
    tdm = int(fa_cfg.get("trading_days_per_month", 21))

    warnings = []

    # ── raw_frequency 判定 ──────────────────────────────────────
    if source == "factor_model":
        raw_frequency = fm_freq
    else:
        raw_frequency = target_frequency

    # ── 是否执行转换 ────────────────────────────────────────────
    if not enabled:
        return mu_raw, raw_frequency, False, warnings

    if source != "factor_model":
        return mu_raw, raw_frequency, False, warnings

    if not (raw_frequency == "monthly" and target_frequency == "daily"):
        return mu_raw, raw_frequency, False, warnings

    # ── 健壮性: trading_days_per_month ──────────────────────────
    if tdm <= 0:
        warnings.append("trading_days_per_month <= 0, using default 21")
        tdm = 21

    # ── 健壮性: mu_raw 异常值 ───────────────────────────────────
    mu_neg = mu_raw <= -0.99
    if mu_neg.any():
        warnings.append(
            f"mu_raw <= -0.99 detected ({mu_neg.sum()} stocks); "
            f"using linear fallback mu_raw / {tdm} for those"
        )

    # ── 复利转换: monthly → daily ───────────────────────────────
    mu_aligned = np.where(
        mu_neg,
        mu_raw / tdm,  # 线性 fallback
        np.power(1.0 + mu_raw, 1.0 / tdm) - 1.0,
    )

    warnings.append(
        f"μ converted: monthly → daily (trading_days_per_month={tdm})"
    )

    return mu_aligned, raw_frequency, True, warnings


def shrink_expected_returns(mu_raw, config, returns=None, factor_scores=None,
                             tickers=None):
    """对原始预期收益做 frequency alignment + shrinkage 估计。

    Phase 3.1 flow:
        mu_raw → [align if factor_model+monthly→daily] → mu_aligned
               → shrinkage on mu_aligned → clip → mu_final

    Args:
        mu_raw: (N,) ndarray 原始预期收益
        config: holdings.yaml 配置字典
        returns: (T, N) ndarray 原始收益矩阵 (用于频率检测), optional
        factor_scores: (N, F) ndarray 因子得分, optional
        tickers: list of str, optional

    Returns:
        mu_final: (N,) ndarray 收缩后的预期收益 (已对齐)
        report_rows: list of dict 诊断报告行
    """
    N = len(mu_raw)
    er_cfg = config.get("expected_return")

    # ── 向后兼容: key 完全不存在 → 不做 shrinkage, 不做 alignment ──
    if er_cfg is None:
        return mu_raw, _build_passthrough_report(
            mu_raw, returns, tickers, "legacy",
            target_freq=_detect_frequency(returns, mu_raw)[0]
        )

    # ── 空节 {} → 默认 shrinkage + 默认 alignment ──
    if not er_cfg:
        er_cfg = {"method": "shrinkage"}

    method = er_cfg.get("method", "none")
    if method == "none":
        target_freq = _detect_frequency(returns, mu_raw)[0]
        source = "factor_model" if factor_scores is not None else "historical_mean"
        return mu_raw, _build_passthrough_report(
            mu_raw, returns, tickers, f"none_passthrough ({source})",
            target_freq=target_freq
        )

    # ── 频率检测 ────────────────────────────────────────────
    target_frequency, freq_warning = _detect_frequency(returns, mu_raw)

    # ── 频率对齐 (Phase 3.1) ─────────────────────────────────
    source = "factor_model" if factor_scores is not None else "historical_mean"
    mu_work, raw_frequency, freq_adjusted, align_warnings = _align_frequency(
        mu_raw, source, target_frequency, config
    )

    # ── Shrinkage (使用对齐后的 mu_work) ──────────────────────
    shrink_strength = float(er_cfg.get("shrink_strength", 0.3))
    shrink_strength = min(max(shrink_strength, 0.0), 1.0)
    base_method = er_cfg.get("base_return", "cross_sectional_mean")
    rf = config["parameters"]["risk_free_rate"]

    mu_base_val = _compute_mu_base(mu_work, base_method, rf)
    mu_base = np.full(N, mu_base_val)
    mu_shrunk = shrink_strength * mu_work + (1.0 - shrink_strength) * mu_base

    # ── Cap/Floor ───────────────────────────────────────────
    cap = er_cfg.get("cap")
    floor = er_cfg.get("floor")
    auto_clip = er_cfg.get("auto_clip", False)

    if cap is not None:
        cap = float(cap)
    if floor is not None:
        floor = float(floor)

    if auto_clip and N >= 20:
        if cap is None:
            cap = float(np.percentile(mu_raw, 95))
        if floor is None:
            floor = float(np.percentile(mu_raw, 5))

    mu_final = mu_shrunk.copy()
    if cap is not None:
        mu_final = np.minimum(mu_final, cap)
    if floor is not None:
        mu_final = np.maximum(mu_final, floor)
    clipped = (mu_shrunk != mu_final)

    # ── 汇总 warnings ───────────────────────────────────────
    warnings = []
    if freq_warning:
        warnings.append(freq_warning)
    warnings.extend(align_warnings)
    if factor_scores is not None and target_frequency == "daily" and not freq_adjusted:
        warnings.append(
            "factor_model output may be monthly-scaled but alignment skipped; "
            "verify mu vs returns frequency"
        )

    # ── Build report ────────────────────────────────────────
    report_rows = []
    for i in range(N):
        tkr = tickers[i] if tickers is not None else f"stock_{i}"
        name = ""
        row = {
            "ticker": tkr,
            "name": name,
            "source": source,
            "raw_frequency": raw_frequency,
            "target_frequency": target_frequency,
            "frequency_adjusted": freq_adjusted,
            "mu_raw": round(float(mu_raw[i]), 8),
            "mu_aligned": round(float(mu_work[i]), 8),
            "mu_base": round(float(mu_base[i]), 8),
            "mu_shrunk": round(float(mu_shrunk[i]), 8),
            "mu_final": round(float(mu_final[i]), 8),
            "clipped": bool(clipped[i]) if i < len(clipped) else False,
            "shrink_strength": shrink_strength,
            "base_method": base_method,
            "warning": "; ".join(warnings) if i == 0 else "",
        }
        report_rows.append(row)

    return mu_final, report_rows


def _build_passthrough_report(mu_raw, returns, tickers, source_label, target_freq=None):
    N = len(mu_raw)
    if target_freq is None:
        target_freq, _ = _detect_frequency(returns, mu_raw)
    rows = []
    for i in range(N):
        tkr = tickers[i] if tickers is not None else f"stock_{i}"
        rows.append({
            "ticker": tkr, "name": "",
            "source": source_label,
            "raw_frequency": target_freq,
            "target_frequency": target_freq,
            "frequency_adjusted": False,
            "mu_raw": round(float(mu_raw[i]), 8),
            "mu_aligned": round(float(mu_raw[i]), 8),
            "mu_base": round(float(mu_raw[i]), 8),
            "mu_shrunk": round(float(mu_raw[i]), 8),
            "mu_final": round(float(mu_raw[i]), 8),
            "clipped": False,
            "shrink_strength": 1.0 if "none_passthrough" in source_label else "N/A",
            "base_method": "N/A",
            "warning": "",
        })
    return rows


def _compute_mu_base(mu_work, method, rf):
    if method == "zero":
        return 0.0
    elif method == "risk_free":
        return float(rf)
    else:  # cross_sectional_mean (default)
        return float(np.mean(mu_work))


def _detect_frequency(returns, mu_raw):
    """Detect return frequency from data patterns.

    Returns:
        freq: 'daily' | 'monthly' | 'unknown'
        warning: str or None
    """
    if returns is None:
        return "unknown", "无法检测频率: returns 为 None"

    n_periods = returns.shape[0]
    if n_periods >= 200:
        return "daily", None
    elif n_periods >= 24:
        return "monthly", "数据可能为月度频率, 因子模型若使用硬编码月度缩放会失真"
    else:
        return "unknown", f"数据过少 ({n_periods} 期), 无法判断频率"


def write_expected_return_report(report_rows, output_dir):
    """Write expected_return_report.csv."""
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "expected_return_report.csv")
    fields = ["ticker", "name", "source",
              "raw_frequency", "target_frequency", "frequency_adjusted",
              "mu_raw", "mu_aligned", "mu_base", "mu_shrunk", "mu_final",
              "clipped", "shrink_strength", "base_method", "warning"]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(report_rows)
    print(f"  预期收益报告: {path}")
    return path
