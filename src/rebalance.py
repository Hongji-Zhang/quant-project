"""
再平衡策略模块 (Step 7)

策略:
  - 月度定期再平衡: 每月执行一次优化调仓
  - 阈值触发再平衡: 实际权重偏离目标超过 θ 时触发
  - 成本感知: 调仓幅度 < 最小交易量时跳过
"""
import numpy as np

LOT_SIZE = 100


def check_rebalance_trigger(current_weights, target_weights, threshold=0.03):
    """检查是否需要再平衡。

    Args:
        current_weights: (N,) ndarray 当前实际权重
        target_weights: (N,) ndarray 目标权重
        threshold: 总偏离度阈值 (默认 3%)

    Returns:
        should_rebalance: bool
        drift: float 总偏离度 = Σ|w_current - w_target| / 2
    """
    drift = float(np.sum(np.abs(current_weights - target_weights)) / 2)
    return drift > threshold, drift


def cost_aware_rebalance(current_lots, target_lots, prices,
                          slippage_bps=0.0020, min_trade_amount=5000):
    """成本感知的再平衡，过滤过小的交易。

    Args:
        current_lots: (N,) ndarray 当前手数
        target_lots: (N,) ndarray 目标手数
        prices: (N,) ndarray 最新股价
        slippage_bps: 滑点比例
        min_trade_amount: 最小交易金额 (元)

    Returns:
        trade_lots: (N,) ndarray 实际执行手数 (含成本过滤)
        trade_list: list of dict 交易清单
    """
    n = len(current_lots)
    trade_lots = current_lots.copy().astype(int)
    trade_list = []

    for i in range(n):
        delta = int(target_lots[i]) - int(current_lots[i])
        if delta == 0:
            continue

        unit_value = LOT_SIZE * prices[i]
        trade_amount = abs(delta) * unit_value

        # 预估总成本
        est_cost = trade_amount * slippage_bps
        net_amount = trade_amount - est_cost

        if net_amount < min_trade_amount:
            continue  # 金额太小，跳过

        trade_lots[i] = int(target_lots[i])

        trade_list.append({
            "index": i,
            "action": "买入" if delta > 0 else "卖出",
            "delta_lots": delta,
            "delta_shares": delta * LOT_SIZE,
            "price_per_share": float(prices[i]),
            "trade_amount": float(trade_amount),
            "est_slippage": float(est_cost),
        })

    return trade_lots, trade_list


def monthly_rebalance_schedule(returns, current_weights, config, prices=None,
                                threshold=0.03):
    """月度再平衡执行逻辑。

    1. 从 returns 滚动窗口优化得到目标权重
    2. 检查偏离是否超过阈值
    3. 执行成本感知调仓

    Args:
        returns: (n_months, n_assets) ndarray
        current_weights: (N,) ndarray 当前持仓权重
        config: dict
        prices: (N,) ndarray 或 None
        threshold: 触发阈值

    Returns:
        dict with keys:
            should_trade: bool
            trade_details: list of dict or None
            target_weights: ndarray
            drift: float
    """
    from src.optimizer import optimize, build_wmap
    from src.data_reader import compute_covariance

    mu = np.nanmean(returns, axis=0)
    sigma = compute_covariance(returns, method="ledoit_wolf")
    wmap = build_wmap(config["candidates"], config)

    result = optimize(mu, sigma, wmap, config, prices=prices)
    if result is None:
        return {"should_trade": False, "trade_details": None, "target_weights": current_weights, "drift": 0.0}

    target_weights = result["weights_full"]
    should, drift = check_rebalance_trigger(current_weights, target_weights, threshold)

    trade_details = None
    if should and prices is not None:
        A = config["portfolio"]["total_asset_value"]
        current_lots = np.floor(current_weights * A / (LOT_SIZE * prices)).astype(int)
        target_lots = np.floor(target_weights * A / (LOT_SIZE * prices)).astype(int)
        _, trade_details = cost_aware_rebalance(current_lots, target_lots, prices)

    return {
        "should_trade": should,
        "trade_details": trade_details,
        "target_weights": target_weights,
        "drift": drift,
        "result": result,
    }


def apply_threshold_filter(trades, min_trade_amount=5000.0):
    """过滤金额过小的交易以节省手续费。

    Args:
        trades: list of trade dicts
        min_trade_amount: 最小交易金额

    Returns:
        filtered: list of trade dicts
    """
    return [t for t in trades if t["trade_amount"] >= min_trade_amount]
