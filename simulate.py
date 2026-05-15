"""
投资组合模拟交易脚本 (日频版) v2.3 — 真实A股交易约束

用法:
    python simulate.py --start 2024-01-01 --trade-days 242 --capital 500000 --kmax 10
"""
import argparse, os, sys, yaml, json, csv
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

if sys.platform == "win32":
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src.data_reader import read_data, read_latest_prices, compute_covariance
from src.optimizer import optimize, build_wmap
from src.constraints import dynamic_weight_bounds, compute_max_drawdown, check_single_stock_tradeable
from src.factors import compute_factor_scores, cross_section_zscore, composite_expected_return
from src.cost_model import AShareCostModel

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOT_SIZE = 100


def main():
    parser = argparse.ArgumentParser(description="投资组合模拟交易 (日频) v2.3")
    parser.add_argument("--data", default=os.path.join(SCRIPT_DIR, "fetched_data.xlsx"), help="日收益率数据Excel")
    parser.add_argument("--config", default=os.path.join(SCRIPT_DIR, "holdings.yaml"), help="YAML配置文件")
    parser.add_argument("--output", default=os.path.join(SCRIPT_DIR, "output"), help="输出目录")
    parser.add_argument("--start", default="2024-01-01", help="模拟起始日期 YYYY-MM-DD")
    parser.add_argument("--trade-days", type=int, default=242, help="模拟交易日数 (A股一年约242天)")
    parser.add_argument("--capital", type=float, default=500000, help="初始资金 (元)")
    parser.add_argument("--kmax", type=int, default=10, help="最大持股数")
    parser.add_argument("--threshold", type=float, default=0.03, help="再平衡偏离阈值 (默认3%%)")
    args = parser.parse_args()

    with open(args.config, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    config["parameters"]["kmax"] = args.kmax
    config["portfolio"]["total_asset_value"] = args.capital

    sim_cfg = config.get("simulation", {})
    rebalance_freq = sim_cfg.get("rebalance_freq", 20)
    drift_threshold = sim_cfg.get("drift_threshold", args.threshold)
    train_window = sim_cfg.get("train_window", 252)
    min_train_days = sim_cfg.get("min_train_days", 250)
    t_plus_one = sim_cfg.get("t_plus_one", True)
    allow_partial_fill = sim_cfg.get("allow_partial_fill", True)
    max_participation_rate = sim_cfg.get("max_participation_rate", 0.005)
    limit_thresholds = sim_cfg.get("limit_thresholds", {})

    # 候选池
    dynamic_cfg = config.get("dynamic_pool", {})
    if dynamic_cfg.get("enabled", True):
        from src.pool_builder import build_dynamic_candidate_pool
        pool_size = dynamic_cfg.get("pool_size", 100)
        candidates = build_dynamic_candidate_pool(config, pool_size=pool_size, force_refresh=False)
        if not candidates:
            sys.exit("错误: 动态池构建失败")
        config["candidates"] = candidates
    else:
        candidates = config["candidates"]
    if not candidates:
        sys.exit("错误: 候选池为空")

    params = config["parameters"]
    rf_daily = params["risk_free_rate"]
    cost_m = AShareCostModel(config)

    # 加载数据
    data = read_data(args.data, candidates)
    returns = data["returns"]     # (n_days, n_assets) 日收益率
    date_labels = data["dates"]
    n_days, n_assets = returns.shape
    print(f"数据: {n_days} 个交易日 x {n_assets} 只股票")
    print(f"区间: {date_labels[0]} ~ {date_labels[-1]}")

    prices = _load_prices(args.data, candidates)
    has_prices = prices is not None

    date_strs = [str(d)[:10] for d in date_labels]

    # 尝试加载 OHLCV 缓存 (Phase 2.1)
    ohlcv_data = _load_ohlcv_for_simulation(SCRIPT_DIR, candidates, date_strs)
    has_ohlcv = ohlcv_data is not None

    # 反推历史close序列 (仅在无OHLCV时使用)
    historical_close = None
    if has_ohlcv:
        print("✓ OHLCV缓存已加载: next_open成交 + 涨跌停/流动性检查启用")
        # 从OHLCV提取close矩阵用于NAV计算和优化器
        historical_close = _extract_close_matrix(ohlcv_data, candidates, date_strs)
    else:
        print("⚠ 无OHLCV缓存(open/volume/pct_change), "
              "execution_price=next_close, 涨跌停/流动性检查降级")
        print("  历史价格由returns+latest_price反推, 仅用于模拟近似")
        historical_close = _backfill_close_prices(returns, prices)

    # 定位起始日
    start_str = args.start
    try:
        start_idx = date_strs.index(start_str)
    except ValueError:
        matched = [i for i, d in enumerate(date_strs) if str(d).startswith(start_str[:7])]
        if matched:
            start_idx = matched[0]
            start_str = date_strs[start_idx]
        else:
            sys.exit(f"未找到起始日期: {args.start}")

    if start_idx < min_train_days:
        sys.exit(f"训练数据不足: 起始日前仅有{start_idx}天, 至少{min_train_days}天")

    end_idx = min(start_idx + args.trade_days, n_days)
    actual_days = end_idx - start_idx
    print(f"模拟: {start_str} -> {date_strs[end_idx-1]} ({actual_days}天)")
    print(f"初始资金: {args.capital:,.0f} | T+1: {'启用' if t_plus_one else '关闭'}")
    print(f"执行价: next_close (fallback) | 训练窗口: {train_window}天")
    print()

    # 运行模拟
    result = _run_simulation(
        returns=returns,
        date_strs=date_strs,
        start_idx=start_idx,
        end_idx=end_idx,
        candidates=candidates,
        config=config,
        prices=prices,
        historical_close=historical_close,
        cost_m=cost_m,
        rebalance_freq=rebalance_freq,
        drift_threshold=drift_threshold,
        train_window=train_window,
        t_plus_one=t_plus_one,
        allow_partial_fill=allow_partial_fill,
        max_participation_rate=max_participation_rate,
        limit_thresholds=limit_thresholds,
        rf_daily=rf_daily,
        ohlcv_data=ohlcv_data,
        has_ohlcv=has_ohlcv,
    )

    # 绩效统计
    _print_performance(result, args.capital, rf_daily)

    # 输出文件
    os.makedirs(args.output, exist_ok=True)
    _write_daily_nav_csv(result, args.output)
    _write_trade_log_csv(result, args.output)
    _write_failed_orders_csv(result, args.output)
    _write_rebalance_summary_csv(result, args.output)


# ═══════════════════════════════════════════════════════════════
# 模拟引擎
# ═══════════════════════════════════════════════════════════════

def _run_simulation(returns, date_strs, start_idx, end_idx, candidates, config,
                    prices, historical_close, cost_m, rebalance_freq, drift_threshold,
                    train_window, t_plus_one, allow_partial_fill, max_participation_rate,
                    limit_thresholds, rf_daily,
                    ohlcv_data=None, has_ohlcv=False):
    """日频模拟主循环。返回 result dict。"""
    n_assets = len(candidates)
    params = config["parameters"]

    # 初始化持仓: [{ticker, shares, available_shares, locked_shares, available_date}]
    positions = []
    pos_map_cfg = {p["ticker"]: p for p in config["portfolio"]["positions"]}
    for i, tkr in enumerate(candidates):
        px = float(prices[i]) if prices is not None and not np.isnan(prices[i]) else 0.0
        cfg_pos = pos_map_cfg.get(tkr, {})
        shares = 0
        if "shares" in cfg_pos:
            shares = int(cfg_pos["shares"])
        elif "lots" in cfg_pos:
            shares = int(cfg_pos["lots"]) * LOT_SIZE
        elif "market_value" in cfg_pos and px > 0:
            shares = int(float(cfg_pos["market_value"]) / px) // LOT_SIZE * LOT_SIZE
        positions.append({
            "ticker": tkr, "shares": shares, "available_shares": shares,
            "locked_shares": 0, "available_date": date_strs[0],
        })

    cash = config["portfolio"]["total_asset_value"] - _total_invested(positions, historical_close, start_idx)

    pending_orders = []
    daily_nav = []
    trade_log = []
    failed_orders = []
    rebalance_summary = []
    last_rebalance_idx = -999

    for t in range(end_idx - start_idx):
        day_idx = start_idx + t
        today_str = date_strs[day_idx]
        next_trading_day = date_strs[day_idx + 1] if day_idx + 1 < len(date_strs) else today_str

        # ── STEP 0: T+1 解锁 ──────────────────────────────
        if t_plus_one:
            for pos in positions:
                if pos["locked_shares"] > 0 and pos["available_date"] <= today_str:
                    pos["available_shares"] += pos["locked_shares"]
                    pos["locked_shares"] = 0

        # ── STEP 1: 执行 pending_orders ───────────────────
        day_failed = 0
        if pending_orders:
            for order in pending_orders:
                success, reason = _execute_single_order(
                    order, positions, cash, day_idx, date_strs, next_trading_day,
                    candidates, historical_close, cost_m, t_plus_one,
                    allow_partial_fill, max_participation_rate, limit_thresholds,
                )
                if success:
                    trade_log.append(order["log_entry"])
                    cash = order["log_entry"]["post_cash"]
                else:
                    failed_orders.append({
                        "date": today_str, "ticker": order["ticker"],
                        "name": order.get("name", ""), "side": order["side"],
                        "shares": order["shares"], "reason": reason,
                        "reference_price": order["ref_price"],
                        "attempted_price": order["exec_price"],
                    })
                    day_failed += 1
        pending_orders = []

        # ── STEP 2: NAV mark-to-market ───────────────────
        invested = _total_invested(positions, historical_close, day_idx)
        nav = cash + invested

        # ── STEP 3: 调仓信号生成 ──────────────────────────
        is_rebalance = (t == 0) or ((t - last_rebalance_idx) >= rebalance_freq)
        day_turnover = 0.0
        day_drift = 0.0
        n_held = sum(1 for p in positions if p["shares"] > 0)

        if is_rebalance:
            train_start = max(0, day_idx - train_window)
            train_returns = returns[train_start:day_idx, :]
            if train_returns.shape[0] < 20:
                last_rebalance_idx = t
            else:
                mu_train = np.nanmean(train_returns, axis=0)
                sigma_train = compute_covariance(train_returns, method="ledoit_wolf")

                if train_returns.shape[0] >= 60:
                    factor_raw = compute_factor_scores(train_returns, prices=prices)
                    factor_z = cross_section_zscore(factor_raw)
                    mu = composite_expected_return(factor_z)
                else:
                    mu = mu_train

                lowers, uppers = dynamic_weight_bounds(train_returns)
                uppers = np.clip(uppers, params["weight_lower"], params["weight_upper"])
                lowers = np.clip(lowers, 0.02, 0.15)

                temp_cfg = dict(config)
                temp_cfg["portfolio"] = dict(config["portfolio"])
                temp_cfg["portfolio"]["total_asset_value"] = nav
                temp_cfg["parameters"] = dict(params)

                hist_mean = max(0.0, float(np.nanmean(mu_train)))
                temp_cfg["parameters"]["target_return"] = max(
                    params["target_return"] * 0.5,
                    min(params["target_return"], hist_mean * 0.8),
                )

                wmap = build_wmap(candidates, temp_cfg)
                opt_prices = prices if prices is not None else np.full(n_assets, np.nan)
                result = optimize(mu, sigma_train, wmap, temp_cfg,
                                   weight_upper_arr=uppers, weight_lower_arr=lowers,
                                   prices=opt_prices)

                if result is not None:
                    target_weights = result["weights_full"]
                    current_weights = _compute_current_weights(positions, historical_close, day_idx, nav)
                    day_drift = float(np.sum(np.abs(current_weights - target_weights)) / 2)

                    if t == 0 or day_drift > drift_threshold:
                        day_turnover = float(np.sum(np.abs(current_weights - target_weights))) / 2

                        # 生成订单
                        current_lots = _compute_current_lots(positions, LOT_SIZE)
                        target_lots = result.get("lots_full", np.zeros(n_assets, dtype=int))
                        target_lots = np.maximum(target_lots.astype(int), 0)

                        next_close_fallback = historical_close[day_idx + 1, :] if day_idx + 1 < historical_close.shape[0] else historical_close[day_idx, :]

                        for i in range(n_assets):
                            tgt_lots = int(target_lots[i])
                            cur_lots = int(current_lots[i])
                            delta_lots = tgt_lots - cur_lots
                            if delta_lots == 0:
                                continue
                            side = "buy" if delta_lots > 0 else "sell"
                            shares = abs(delta_lots) * LOT_SIZE
                            ticker = candidates[i]

                            # Determine execution price: next_open (OHLCV) > next_close (fallback)
                            exec_price = 0.0
                            exec_type = "next_close"
                            ohlcv_exec_row = None
                            if has_ohlcv and ohlcv_data:
                                ohlcv_exec_row = _get_ohlcv_row(ohlcv_data, ticker, next_trading_day)
                            if ohlcv_exec_row is not None:
                                open_v = ohlcv_exec_row.get("open") if hasattr(ohlcv_exec_row, 'get') else None
                                # Handle both Series and dict access
                                try:
                                    open_v = float(ohlcv_exec_row["open"]) if "open" in ohlcv_exec_row.index else None
                                except Exception:
                                    open_v = None
                                if open_v is not None and open_v > 0:
                                    exec_price = open_v
                                    exec_type = "next_open"
                            if exec_price <= 0:
                                fc = float(next_close_fallback[i]) if not np.isnan(next_close_fallback[i]) else 0.0
                                if fc > 0:
                                    exec_price = fc
                                    exec_type = "next_close"
                            if exec_price <= 0 and prices is not None:
                                exec_price = float(prices[i]) if not np.isnan(prices[i]) else 0.0
                                exec_type = "prev_close"
                            if exec_price <= 0:
                                failed_orders.append({
                                    "date": next_trading_day, "ticker": ticker,
                                    "name": "", "side": side, "shares": shares,
                                    "reason": "无有效价格", "reference_price": 0.0,
                                    "attempted_price": 0.0,
                                })
                                continue

                            order = {
                                "ticker": ticker, "name": "",
                                "side": side, "shares": shares, "lots": abs(delta_lots),
                                "ref_price": round(float(historical_close[day_idx, i]) if not np.isnan(historical_close[day_idx, i]) else exec_price, 2),
                                "exec_price": round(exec_price, 2),
                                "exec_type": exec_type,
                                "log_entry": None,
                                "ohlcv_row": ohlcv_exec_row,
                            }
                            pending_orders.append(order)

                        last_rebalance_idx = t

        # ── STEP 4: 记录快照 ──────────────────────────────
        daily_nav.append({
            "date": today_str, "nav": round(nav, 2), "cash": round(cash, 2),
            "invested": round(invested, 2), "n_positions": n_held,
            "daily_return": 0.0,
        })

        rebalance_summary.append({
            "date": today_str, "nav": round(nav, 2),
            "turnover_pct": round(day_turnover * 100, 2),
            "drift_pct": round(day_drift * 100, 2), "n_held": n_held,
            "n_buys": sum(1 for o in pending_orders if o["side"] == "buy"),
            "n_sells": sum(1 for o in pending_orders if o["side"] == "sell"),
            "n_failed": day_failed,
        })

    # 计算日收益率
    for i in range(1, len(daily_nav)):
        prev = daily_nav[i-1]["nav"]
        if prev > 0:
            daily_nav[i]["daily_return"] = round(daily_nav[i]["nav"] / prev - 1.0, 8)

    return {
        "daily_nav": daily_nav, "trade_log": trade_log,
        "failed_orders": failed_orders, "rebalance_summary": rebalance_summary,
        "date_strs": date_strs, "start_idx": start_idx, "end_idx": end_idx,
    }


def _execute_single_order(order, positions, cash, day_idx, date_strs, next_trading_day,
                           candidates, historical_close, cost_m, t_plus_one,
                           allow_partial_fill, max_participation_rate, limit_thresholds):
    """执行单个订单。返回 (success: bool, reason: str)。"""
    tkr = order["ticker"]
    side = order["side"]
    shares = order["shares"]
    exec_price = order["exec_price"]
    today_str = date_strs[day_idx] if day_idx < len(date_strs) else ""

    # 找或建position
    pos = None
    for p in positions:
        if p["ticker"] == tkr:
            pos = p
            break
    if pos is None:
        pos = {"ticker": tkr, "shares": 0, "available_shares": 0,
               "locked_shares": 0, "available_date": today_str}
        positions.append(pos)

    # ── 涨跌停/停牌检查 ──────────────────────────────────
    ohlcv_row = order.get("ohlcv_row")
    daily_row = {"date": today_str}
    if ohlcv_row is not None:
        # Extract OHLCV fields for real checks
        try:
            daily_row["open"] = float(ohlcv_row["open"]) if "open" in ohlcv_row.index else daily_row.get("open")
        except Exception:
            pass
        try:
            daily_row["close"] = float(ohlcv_row["close"]) if "close" in ohlcv_row.index else daily_row.get("close")
        except Exception:
            pass
        try:
            daily_row["volume"] = float(ohlcv_row["volume"]) if "volume" in ohlcv_row.index else daily_row.get("volume")
        except Exception:
            pass
        try:
            daily_row["amount"] = float(ohlcv_row["amount"]) if "amount" in ohlcv_row.index else daily_row.get("amount")
        except Exception:
            pass
        try:
            pct_raw = float(ohlcv_row["pct_change"]) if "pct_change" in ohlcv_row.index else None
            daily_row["pct_change"] = pct_raw
        except Exception:
            pass

    tradeable, reason, warnings = check_single_stock_tradeable(
        _ticker_to_code(tkr), side, daily_row, limit_thresholds)
    if not tradeable and reason:
        return (False, reason)

    # ── T+1 检查 ──────────────────────────────────────────
    if t_plus_one and side == "sell":
        if shares > pos["available_shares"]:
            return (False, "T+1限制")

    # ── 流动性检查 ─────────────────────────────────────────
    amount_val = daily_row.get("amount")
    if amount_val is not None and float(amount_val) > 0:
        max_value = float(amount_val) * float(max_participation_rate)
        order_value = shares * exec_price
        if order_value > max_value:
            if allow_partial_fill:
                max_shares = int(max_value / exec_price) // LOT_SIZE * LOT_SIZE
                if max_shares < LOT_SIZE:
                    return (False, "流动性-不足1手")
                shares = max_shares
                # Recalculate costs for reduced shares
                trade_amount = shares * exec_price
                costs = cost_m.trade_cost(side, trade_amount)
            else:
                return (False, "流动性不足")

    # ── 成本计算与现金检查 ────────────────────────────────
    trade_amount = shares * exec_price
    costs = cost_m.trade_cost(side, trade_amount)

    if side == "buy":
        required = trade_amount + costs["total"]
        if required > cash:
            max_shares = int(cash / (exec_price * (1.0 + costs["total"] / max(trade_amount, 1.0)))) // LOT_SIZE * LOT_SIZE
            if max_shares < LOT_SIZE:
                return (False, "现金不足-不足1手")
            shares = max_shares
            trade_amount = shares * exec_price
            costs = cost_m.trade_cost(side, trade_amount)
        cash = cash - trade_amount - costs["total"]
        pos["shares"] += shares
        if t_plus_one:
            pos["locked_shares"] += shares
            pos["available_date"] = next_trading_day
    else:
        if shares > pos["shares"]:
            shares = (pos["shares"] // LOT_SIZE) * LOT_SIZE
            trade_amount = shares * exec_price
            costs = cost_m.trade_cost(side, trade_amount)
        pos["shares"] -= shares
        pos["available_shares"] -= shares
        cash = cash + trade_amount - costs["total"]

    order["log_entry"] = {
        "date": today_str, "ticker": tkr, "name": order.get("name", ""),
        "side": side, "shares": shares, "lots": shares // LOT_SIZE,
        "exec_price": exec_price, "exec_price_type": order.get("exec_type", "next_close"),
        "amount": round(trade_amount, 2),
        "commission": costs["commission"], "stamp_tax": costs["stamp_tax"],
        "transfer_fee": costs["transfer_fee"], "slippage": costs["slippage"],
        "total_cost": costs["total"], "post_cash": round(cash, 2),
    }
    # Update cash for caller
    order["cash_after"] = cash
    return (True, "")


# ═══════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════

def _extract_close_matrix(ohlcv_data, candidates, date_strs):
    """Extract close price matrix from OHLCV data, aligned to date_strs.
    Returns (n_days, n_assets) ndarray or None.
    """
    n_days = len(date_strs)
    n_assets = len(candidates)
    closes = np.full((n_days, n_assets), np.nan)
    for j, ticker in enumerate(candidates):
        df = ohlcv_data.get(ticker)
        if df is None or "close" not in df.columns:
            continue
        for i, d in enumerate(date_strs):
            try:
                dt = pd.to_datetime(d)
                if dt in df.index:
                    v = float(df.loc[dt, "close"])
                    if v > 0:
                        closes[i, j] = v
            except Exception:
                pass
    return closes


def _backfill_close_prices(returns, latest_prices):
    """从returns+latest_price反推历史close序列。

    反推: close[t-1] = close[t] / (1 + returns[t])
    注意: 累积误差, 仅用于模拟近似。
    """
    if latest_prices is None:
        return None
    n_days, n_assets = returns.shape
    closes = np.full((n_days, n_assets), np.nan)
    closes[-1, :] = latest_prices
    for t in range(n_days - 2, -1, -1):
        for j in range(n_assets):
            if not np.isnan(closes[t+1, j]) and not np.isnan(returns[t+1, j]):
                closes[t, j] = closes[t+1, j] / (1.0 + returns[t+1, j])
    return closes


def _total_invested(positions, historical_close, day_idx):
    if historical_close is None:
        return 0.0
    total = 0.0
    closes = historical_close[day_idx, :]
    for i, pos in enumerate(positions):
        if pos["shares"] > 0 and i < closes.shape[0] and not np.isnan(closes[i]):
            total += pos["shares"] * closes[i]
    return total


def _compute_current_weights(positions, historical_close, day_idx, nav):
    if nav <= 0 or historical_close is None:
        return np.zeros(len(positions))
    closes = historical_close[day_idx, :]
    weights = np.zeros(len(positions))
    for i, pos in enumerate(positions):
        if pos["shares"] > 0 and i < closes.shape[0] and not np.isnan(closes[i]):
            weights[i] = pos["shares"] * closes[i] / nav
    return weights


def _compute_current_lots(positions, lot_size):
    lots = np.zeros(len(positions), dtype=int)
    for i, pos in enumerate(positions):
        lots[i] = pos["shares"] // lot_size
    return lots


def _ticker_to_code(ticker):
    from src.fetcher import TICKER_TO_CODE
    return TICKER_TO_CODE.get(ticker, ticker)


# ═══════════════════════════════════════════════════════════════
# 输出
# ═══════════════════════════════════════════════════════════════

def _print_performance(result, initial_capital, rf_daily):
    daily_nav = result["daily_nav"]
    trade_log = result["trade_log"]
    failed_orders = result["failed_orders"]
    n_days = max(len(daily_nav), 1)

    if len(daily_nav) < 2:
        print("\n⚠ 模拟数据不足")
        return

    nav_arr = np.array([d["nav"] for d in daily_nav])
    daily_rets = np.array([d["daily_return"] for d in daily_nav[1:]])
    final_nav = nav_arr[-1]
    total_ret = (final_nav / initial_capital - 1.0) * 100
    annual_factor = 242.0 / max(n_days, 1)
    annual_ret = ((final_nav / initial_capital) ** annual_factor - 1.0) * 100
    vol = float(np.std(daily_rets, ddof=1)) * np.sqrt(242) * 100 if len(daily_rets) > 1 else 0.0
    sharpe = (float(np.mean(daily_rets)) * 242 - rf_daily * 242) / max(
        float(np.std(daily_rets, ddof=1)) * np.sqrt(242), 1e-8) if len(daily_rets) > 1 else 0.0
    cum_ret = nav_arr / initial_capital
    mdd = compute_max_drawdown(cum_ret) * 100

    total_cost = sum(t["total_cost"] for t in trade_log)
    total_turnover = sum(abs(t["amount"]) for t in trade_log) / initial_capital * 100
    total_orders = len(trade_log) + len(failed_orders)
    fail_rate = len(failed_orders) / max(total_orders, 1) * 100
    avg_held = np.mean([d["n_positions"] for d in daily_nav]) if daily_nav else 0
    final_cash = daily_nav[-1]["cash"] if daily_nav else 0

    print(f"\n{'='*60}")
    print(f"  模拟结果 ({len(daily_nav)}天, {len(trade_log)}笔成交, {len(failed_orders)}笔失败)")
    print(f"{'='*60}")
    print(f"  初始资金:      {initial_capital:,.0f}")
    print(f"  最终净值:      {final_nav:,.0f}")
    print(f"  最终现金:      {final_cash:,.0f}")
    print(f"  总收益率:      {total_ret:+.2f}%")
    print(f"  年化收益率:    {annual_ret:+.2f}%")
    print(f"  年化波动率:    {vol:.2f}%")
    print(f"  夏普比率:      {sharpe:.3f}")
    print(f"  最大回撤:      {mdd:.2f}%")
    print(f"  总交易成本:    {total_cost:,.2f}")
    print(f"  总换手率:      {total_turnover:.1f}%")
    print(f"  成交失败率:    {fail_rate:.1f}%")
    print(f"  平均持股数:    {avg_held:.1f}")
    print(f"  {'✓ 达标' if sharpe > 1.0 and annual_ret > 12 and abs(mdd) < 20 else '✗ 未达标'}")
    print(f"{'='*60}")


def _write_daily_nav_csv(result, output_dir):
    path = os.path.join(output_dir, "daily_nav.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "nav", "cash", "invested", "n_positions", "daily_return"])
        for d in result["daily_nav"]:
            w.writerow([d["date"], d["nav"], d["cash"], d["invested"],
                        d["n_positions"], f"{d['daily_return']*100:.4f}%"])
    print(f"  daily_nav: {path}")


def _write_trade_log_csv(result, output_dir):
    path = os.path.join(output_dir, "trade_log.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "ticker", "name", "side", "shares", "lots",
                     "exec_price", "exec_price_type", "amount",
                     "commission", "stamp_tax", "transfer_fee", "slippage",
                     "total_cost", "post_cash"])
        for t in result["trade_log"]:
            w.writerow([t["date"], t["ticker"], t["name"], t["side"],
                        t["shares"], t["lots"], t["exec_price"], t["exec_price_type"],
                        t["amount"], t["commission"], t["stamp_tax"],
                        t["transfer_fee"], t["slippage"], t["total_cost"],
                        t["post_cash"]])
    print(f"  trade_log: {path}")


def _write_failed_orders_csv(result, output_dir):
    path = os.path.join(output_dir, "failed_orders.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "ticker", "name", "side", "shares", "reason",
                     "reference_price", "attempted_price"])
        for o in result["failed_orders"]:
            w.writerow([o["date"], o["ticker"], o["name"], o["side"],
                        o["shares"], o["reason"], o["reference_price"],
                        o["attempted_price"]])
    print(f"  failed_orders: {path}")


def _write_rebalance_summary_csv(result, output_dir):
    path = os.path.join(output_dir, "rebalance_summary.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "nav", "turnover_pct", "drift_pct", "n_held",
                     "n_buys", "n_sells", "n_failed"])
        for s in result["rebalance_summary"]:
            w.writerow([s["date"], s["nav"], s["turnover_pct"], s["drift_pct"],
                        s["n_held"], s["n_buys"], s["n_sells"], s["n_failed"]])
    print(f"  rebalance_summary: {path}")


def _load_ohlcv_for_simulation(data_dir, candidates, date_strs):
    """Try to load OHLCV cache. Returns dict[code]->DataFrame or None.

    Only loads data for stocks in candidates. Validates field integrity.
    """
    from src.fetcher import load_ohlcv_cache, TICKER_TO_CODE
    cache_path = os.path.join(data_dir, "fetched_ohlcv.csv")
    ohlcv = load_ohlcv_cache(cache_path)
    if ohlcv is None:
        return None

    # Index by ticker for faster lookup in simulation
    ohlcv_by_ticker = {}
    missing = 0
    for ticker in candidates:
        code = TICKER_TO_CODE.get(ticker, ticker)
        if code in ohlcv:
            df = ohlcv[code]
            # Validate required fields
            if "open" not in df.columns and "close" not in df.columns:
                missing += 1
                continue
            ohlcv_by_ticker[ticker] = df
        else:
            missing += 1

    if missing > 0:
        print(f"  OHLCV缓存: {len(ohlcv_by_ticker)}/{len(candidates)} 只股票可用"
              f" ({missing} 只缺失)")

    if len(ohlcv_by_ticker) == 0:
        return None
    return ohlcv_by_ticker


def _get_ohlcv_row(ohlcv_data, ticker, date_str):
    """Get OHLCV row for a ticker on a specific date. Returns dict or None."""
    df = ohlcv_data.get(ticker)
    if df is None:
        return None
    try:
        dt = pd.to_datetime(date_str)
        if dt not in df.index:
            return None
        row = df.loc[dt]
        return row
    except Exception:
        return None


def _load_prices(data_path, candidates):
    prices_path = os.path.join(os.path.dirname(data_path) or SCRIPT_DIR, "prices.json")
    return read_latest_prices(prices_path, candidates)


if __name__ == "__main__":
    main()
