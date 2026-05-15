"""
多因子模型模块

因子:
  - 动量 (MOM): 过去 6~12 个月收益
  - 波动率 (VOL): 历史波动率倒数 (低波动溢价)
  - 价值 (VAL): PE/PB 倒数 (低估值溢价)
  - 质量 (QUAL): ROE, 毛利率
  - 市值 (SIZE): 流通市值对数 (小市值效应)

行业中性化: 对 SIZE 和 VOL 因子做行业内 z-score 标准化,
消除行业偏差, 保留 MOM/VAL/QUAL 的原始暴露作为 alpha 来源。

输出: 因子暴露矩阵 B (n_assets × n_factors) 和复合预期收益 mu_factor
"""
import numpy as np
from collections import defaultdict


def compute_factor_scores(returns, prices=None, financials=None, mkt_caps=None,
                          tickers=None, sector_map=None, neutralize_factors=None):
    """计算多因子得分。

    Args:
        returns: (n_periods, n_assets) 月度收益率 ndarray
        prices: (n_assets,) 最新股价 ndarray, optional
        financials: dict[ticker] -> {pe, pb, roe, gross_margin}, optional
        mkt_caps: (n_assets,) 流通市值 ndarray, optional
        tickers: list of str, 股票 ticker 列表 (行业中性化时需要)
        sector_map: dict ticker -> sector_name (行业中性化时需要)
        neutralize_factors: list of int, 需要行业中性化的因子列索引,
            默认 None (不中性化), 推荐 [1, 4] (VOL, SIZE)

    Returns:
        factor_scores: (n_assets, 5) 因子暴露矩阵
        factor_names: list of str
    """
    n_assets = returns.shape[1]
    valid_mask = ~np.isnan(returns).all(axis=0)

    # 1) 动量因子: 过去 6 个月累计收益 (不足 6 个月则用全部)
    mom_window = min(6, returns.shape[0])
    mom_rets = returns[-mom_window:, :]
    momentum = np.zeros(n_assets)
    for i in range(n_assets):
        col = mom_rets[:, i]
        col = col[~np.isnan(col)]
        if len(col) >= 3:
            momentum[i] = (1 + col).prod() - 1
    momentum[~valid_mask] = np.nan

    # 2) 波动率因子: 年化波动率倒数 (低波动股票得分高)
    volatility = np.zeros(n_assets)
    for i in range(n_assets):
        col = returns[:, i]
        col = col[~np.isnan(col)]
        if len(col) >= 6:
            volatility[i] = 1.0 / max(np.std(col, ddof=1) * np.sqrt(12) + 0.001, 0.001)
    volatility[~valid_mask] = np.nan

    # 3) 价值因子: 用 PE/PB 倒数，无财务数据时用价格倒数作为代理
    value = np.zeros(n_assets)
    if financials is not None:
        for i in range(n_assets):
            pass  # 由外部财务数据填充
    if prices is not None:
        for i in range(n_assets):
            if np.isfinite(prices[i]) and prices[i] > 0:
                value[i] = 1.0 / max(prices[i], 0.01)
            else:
                value[i] = np.nan
    value[~valid_mask] = np.nan

    # 4) 质量因子: ROE + 毛利率 (无财务数据时用 nan 填充)
    quality = np.full(n_assets, np.nan)
    if financials is not None:
        for i, ticker in enumerate(financials):
            if ticker in financials:
                fin = financials[ticker]
                if fin:
                    q = 0.0
                    if fin.get("roe") is not None and np.isfinite(fin["roe"]):
                        q += float(fin["roe"]) * 0.6
                    if fin.get("gross_margin") is not None and np.isfinite(fin["gross_margin"]):
                        q += float(fin["gross_margin"]) * 0.4
                    if q != 0.0:
                        quality[i] = q
    quality[~valid_mask] = np.nan

    # 5) 市值因子: 对数市值倒数 (小市值效应)
    size_factor = np.zeros(n_assets)
    if mkt_caps is not None:
        log_cap = np.log(np.maximum(mkt_caps, 1e-8))
        size_factor = -log_cap  # 小市值 → 高得分
    else:
        size_factor = np.full(n_assets, np.nan)
    size_factor[~valid_mask] = np.nan

    factor_matrix = np.column_stack([momentum, volatility, value, quality, size_factor])

    # 行业中性化: SIZE 和 VOL 因子
    if neutralize_factors and tickers and sector_map:
        factor_matrix = industry_neutralize(factor_matrix, tickers, sector_map,
                                            neutralize_factors)

    return factor_matrix


def industry_neutralize(factor_scores, tickers, sector_map, factor_indices):
    """对指定因子进行行业中性化处理。

    在每个行业内部对因子值做 z-score 标准化:
        (因子值 - 行业均值) / 行业标准差

    这样处理后, 行业内因子均值为 0, 标准差为 1,
    组合的行业暴露自动接近中性。

    Args:
        factor_scores: (n_assets, n_factors) ndarray
        tickers: list of str, length n_assets
        sector_map: dict ticker -> sector_name
        factor_indices: list of int, 需要中性化的因子列索引

    Returns:
        neutralized: (n_assets, n_factors) ndarray (新数组, 不修改输入)
    """
    result = factor_scores.copy()

    # 按行业分组
    industry_groups = defaultdict(list)
    for i, ticker in enumerate(tickers):
        sector = sector_map.get(ticker, "其他")
        industry_groups[sector].append(i)

    for sector, indices in industry_groups.items():
        n_stocks = len(indices)
        if n_stocks < 3:
            # 行业内股票太少, 无法可靠估计均值和标准差, 设为 0
            for j in factor_indices:
                result[indices, j] = 0.0
            continue

        for j in factor_indices:
            col = factor_scores[indices, j]
            valid = ~np.isnan(col)
            n_valid = valid.sum()
            if n_valid < 3:
                result[indices, j] = 0.0
                continue

            mu = np.mean(col[valid])
            sd = np.std(col[valid], ddof=1)
            sd = max(sd, 1e-8)
            result[indices, j] = np.where(valid, (col - mu) / sd, 0.0)

    return result


def cross_section_zscore(scores, skip_cols=None):
    """横截面 z-score 标准化 (按列，忽略 nan)。

    Args:
        scores: (n_assets, n_factors) ndarray
        skip_cols: set of int, 跳过的列索引 (已标准化的列)

    Returns:
        z: (n_assets, n_factors) z-scored array
    """
    z = np.zeros_like(scores)
    skip = skip_cols or set()
    for j in range(scores.shape[1]):
        if j in skip:
            z[:, j] = scores[:, j]  # 保持已标准化的值
            continue
        col = scores[:, j]
        valid = ~np.isnan(col)
        if valid.sum() >= 3:
            mu_c = np.mean(col[valid])
            sd_c = np.std(col[valid], ddof=1)
            sd_c = max(sd_c, 1e-8)
            z[:, j] = (col - mu_c) / sd_c
    return z


def composite_expected_return(factor_scores, weights=None):
    """将因子得分合成为预期收益。

    Args:
        factor_scores: (n_assets, n_factors) z-scored factors
        weights: 因子权重 [动量, 波动率, 价值, 质量, 市值], default equal

    Returns:
        mu_factor: (n_assets,) 复合预期收益
    """
    n_factors = factor_scores.shape[1]
    if weights is None:
        weights = np.ones(n_factors) / n_factors

    composite = np.nansum(factor_scores * weights, axis=1)
    composite[np.isnan(composite)] = 0.0

    # 缩放到合理的月收益范围 (均值 ~0.01, 标准差 ~0.03)
    mu_scale = 0.02
    mu_center = 0.01
    return composite * mu_scale + mu_center


def compute_factor_exposures(factor_scores, weights, factor_names=None):
    """计算组合的因子暴露值。

    Args:
        factor_scores: (n_assets, n_factors) ndarray
        weights: (n_assets,) ndarray 组合权重
        factor_names: optional list of str

    Returns:
        exposures: dict factor_name -> float
    """
    if factor_names is None:
        factor_names = ["动量", "波动率", "价值", "质量", "市值"]

    exposures = {}
    for j, name in enumerate(factor_names):
        col = factor_scores[:, j]
        valid = ~np.isnan(col)
        if valid.any():
            exposures[name] = float(np.dot(weights[valid], col[valid]))
        else:
            exposures[name] = 0.0

    return exposures


def print_factor_exposures(factor_scores, weights, factor_names=None,
                            benchmark_exposures=None):
    """打印组合因子暴露及与基准的偏差。

    Args:
        factor_scores: (n_assets, n_factors) ndarray
        weights: (n_assets,) ndarray
        factor_names: optional list of str
        benchmark_exposures: optional dict name -> float (基准暴露)
    """
    if factor_names is None:
        factor_names = ["动量", "波动率", "价值", "质量", "市值"]

    exposures = compute_factor_exposures(factor_scores, weights, factor_names)

    print(f"\n  因子暴露分析:")
    print(f"  {'因子':8s} {'组合暴露':>10s}", end="")
    if benchmark_exposures:
        print(f"  {'基准暴露':>10s}  {'偏差':>10s}  {'状态'}", end="")
    print()
    print(f"  {'-'*48}")

    for name in factor_names:
        exp = exposures.get(name, 0.0)
        line = f"  {name:8s} {exp:10.4f}"
        if benchmark_exposures and name in benchmark_exposures:
            bench = benchmark_exposures[name]
            dev = exp - bench
            # SIZE 和 VOL 的偏差阈值是 ±0.2 std
            status = "✓" if abs(dev) <= 0.2 else "⚠ 偏差超标"
            line += f"  {bench:10.4f}  {dev:+10.4f}  {status}"
        print(line)
