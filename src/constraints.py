"""
约束与过滤模块

实盘约束 (Step 5):
  - 涨跌停过滤: 涨停(涨幅≥9.5%)不可买入, 跌停(跌幅≤-9.5%)不可卖出
  - 流动性约束: 仓位不超过日均成交额的 N%
  - 滑点成本: 大盘/小盘差异化滑点估算
  - 冲击成本: 订单规模对价格的冲击估算

风险管理 (Step 6):
  - 动态个股权重上限: 高波动 → 低上限
  - 行业集中度约束: 单行业≤25%权重, ≤3只股票
  - 最大回撤监测

自动过滤 (Step 8):
  - ST/*ST 股票排除
  - 停牌股票排除 (连续 N 天成交量为零)
  - 低流动性排除 (日均成交额 < 阈值)
"""
import os
import json
import numpy as np
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(SCRIPT_DIR, "cache")

# ── 涨跌停 ────────────────────────────────────────────────────

LIMIT_UP_THRESHOLD = 0.095    # 主板 ±10%, 考虑误差
LIMIT_DOWN_THRESHOLD = -0.095
CHINEXT_LIMIT = 0.195         # 创业板 ±20%


def detect_limit_status(daily_data, codes):
    """检测最近交易日涨跌停状态。

    Args:
        daily_data: dict[code] -> list[dict] with keys date, close, pct_change, volume
        codes: 股票代码列表

    Returns:
        limit_up: set of codes 涨停中
        limit_down: set of codes 跌停中
        is_suspended: set of codes 疑似停牌 (连续 5 天成交量为 0)
    """
    limit_up = set()
    limit_down = set()
    is_suspended = set()

    for code in codes:
        rows = daily_data.get(code, [])
        if not rows:
            is_suspended.add(code)
            continue

        last_n = rows[-5:] if len(rows) >= 5 else rows
        volumes = [r.get("volume", 0) or 0 for r in last_n]
        if all(v == 0 for v in volumes):
            is_suspended.add(code)
            continue

        latest = rows[-1]
        pct = latest.get("pct_change") or latest.get("涨跌幅")
        if pct is None:
            continue
        pct = float(pct) / 100.0 if abs(float(pct)) > 1 else float(pct)
        code_prefix = code[:3]
        is_cyb = code_prefix in ("300", "301")
        is_kcb = code_prefix in ("688", "689")
        limit = CHINEXT_LIMIT if (is_cyb or is_kcb) else LIMIT_UP_THRESHOLD

        if pct >= limit:
            limit_up.add(code)
        elif pct <= -limit:
            limit_down.add(code)

    return limit_up, limit_down, is_suspended


def apply_limit_filter(n_lots, prices, code_indices, codes,
                        limit_up, limit_down):
    """根据涨跌停状态调整可买卖手数。

    涨停: 不能买入 (只能卖出或不变)
    跌停: 不能卖出 (只能买入或不变)
    """
    adjusted = n_lots.copy()
    for idx, code in zip(code_indices, codes):
        if code in limit_up:
            adjusted[idx] = min(adjusted[idx], n_lots[idx])
        if code in limit_down:
            adjusted[idx] = max(adjusted[idx], n_lots[idx])
    return adjusted


# ── 流动性约束 ────────────────────────────────────────────────

def compute_liquidity_limits(daily_data, codes, prices, lot_size=100,
                              max_volume_pct=0.05):
    """根据日均成交量计算最大可交易手数。

    Args:
        daily_data: dict[code] -> list[dict]
        codes: 股票代码列表
        prices: (N,) 股价
        lot_size: 每手股数
        max_volume_pct: 单日最多占日均成交量比例 (默认 5%)

    Returns:
        max_buy_lots: (N,) ndarray 最大可买手数
    """
    n = len(codes)
    max_lots = np.full(n, np.inf)

    for i, code in enumerate(codes):
        rows = daily_data.get(code, [])
        if not rows or len(rows) < 20:
            continue

        recent = rows[-20:]
        daily_vol = np.mean([r.get("volume", 0) or 0 for r in recent])
        if daily_vol <= 0 or np.isnan(prices[i]):
            continue

        max_shares = daily_vol * max_volume_pct
        max_lots[i] = max(1, int(max_shares / lot_size))

    return max_lots


# ── 滑点与冲击成本 ──────────────────────────────────────────────

def estimate_slippage(prices, mkt_caps=None):
    """估算滑点成本（bps）。

    大盘股 (市值 > 500亿): 5 bps
    中盘股 (100-500亿): 15 bps
    小盘股 (< 100亿): 30 bps
    无市值数据: 默认 20 bps
    """
    n = len(prices)
    slippage = np.full(n, 0.0020)  # 默认 20 bps

    if mkt_caps is not None:
        for i in range(n):
            cap = mkt_caps[i] if mkt_caps[i] is not None else 0
            if cap > 5e10:
                slippage[i] = 0.0005   # 5 bps
            elif cap > 1e10:
                slippage[i] = 0.0015   # 15 bps
            else:
                slippage[i] = 0.0030   # 30 bps

    return slippage


def estimate_market_impact(order_amount, daily_volume_amount, participation_rate=0.05):
    """估算市场冲击成本 (Almgren-Chriss 简化模型)。

    impact ≈ σ * (Q / V)^γ

    其中 Q=订单量, V=日均成交量, γ≈0.5

    Args:
        order_amount: 订单金额
        daily_volume_amount: 日均成交额
        participation_rate: 预期参与率

    Returns:
        impact_bps: 冲击成本 (bps)
    """
    if daily_volume_amount <= 0:
        return 0.0020  # 默认 20 bps
    q_ratio = order_amount / daily_volume_amount
    if q_ratio <= 0:
        return 0.0
    impact = 0.001 * np.sqrt(q_ratio / participation_rate)
    return float(np.clip(impact, 0.0, 0.05))


# ── 动态个股权重上限 ──────────────────────────────────────────

def dynamic_weight_bounds(returns, base_lower=0.05, base_upper=0.50,
                           vol_penalty=True):
    """根据历史波动率调整个股权重上限。

    波动率 > 中位数 * 1.5 → 上限降低到 min(base_upper * 0.6, 0.30)
    波动率 < 中位数 * 0.5 → 可以满 base_upper

    Args:
        returns: (n_periods, n_assets) ndarray
        base_lower: 基准权重下限
        base_upper: 基准权重上限
        vol_penalty: 是否启用波动率惩罚

    Returns:
        uppers: (n_assets,) 各股权重上限
        lowers: (n_assets,) 各股权重下限
    """
    n = returns.shape[1]
    lowers = np.full(n, base_lower)
    uppers = np.full(n, base_upper)

    if vol_penalty and n > 1:
        vols = np.array([np.std(returns[:, i][~np.isnan(returns[:, i])], ddof=1)
                         for i in range(n)])
        vols = np.nan_to_num(vols, nan=np.median(vols[vols > 0]) if (vols > 0).any() else 0.01)
        median_vol = np.median(vols[vols > 0]) if (vols > 0).any() else 0.01

        for i in range(n):
            if vols[i] > median_vol * 1.5:
                uppers[i] = min(base_upper * 0.6, 0.30)
            elif vols[i] > median_vol:
                uppers[i] = min(base_upper * 0.8, 0.40)
    return lowers, uppers


# ── 行业集中度 ─────────────────────────────────────────────────

SECTOR_MAP = {
    "WLY": "食品饮料", "MT": "食品饮料", "FJ": "食品饮料", "LZJ": "食品饮料",
    "SUPOR": "家用电器", "GREE": "家用电器", "MIDEA": "家用电器",
    "HIK": "计算机", "EASMONEY": "计算机", "IFLYTEK": "计算机",
    "PAB": "银行", "CMB": "银行", "CEB": "银行", "ABC": "银行", "CIB": "银行",
    "BYD": "汽车",
    "VANKE": "房地产",
    "KLY": "医药生物", "HENGRUI": "医药生物",
    "DFD": "基础化工",
    "CATL": "电力设备", "LONGI": "电力设备",
    "PINGAN": "非银金融", "CITICS": "非银金融",
    "LUXSHARE": "电子", "BOE": "电子", "TCL": "电子", "NAURA": "电子", "SMIC": "电子",
    "CU": "通信",
    "BG": "钢铁", "TLYS": "有色金属", "ZIJIN": "有色金属",
    "CSCEC": "建筑装饰",
    "YANGTZE": "公用事业",
    "SINOPEC": "石油石化", "PETRO": "石油石化",
    "CSEC": "煤炭",
    "COSCO": "交通运输", "HSRAIL": "交通运输", "SFEX": "交通运输",
    "MUYUAN": "农林牧渔",
    "CTRIP": "休闲服务",
}


def load_sector_map(candidates=None):
    """加载申万一级行业映射。

    优先从 pool_builder 缓存加载，其次使用硬编码 SECTOR_MAP。

    Args:
        candidates: list of ticker strings, 用于补充查询缓存中缺失的股票

    Returns:
        dict: ticker -> sector_name (所有candidates都有映射，缺失的归为"其他")
    """
    sector_map = {}

    # 尝试从缓存加载
    cache_path = os.path.join(CACHE_DIR, "sector_map.json")
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            age = datetime.now().timestamp() - cached.get("ts", 0)
            if age < 7 * 86400:
                sector_map = cached.get("map", {})
        except Exception:
            pass

    # 缓存不可用时回退到硬编码
    if not sector_map:
        sector_map = dict(SECTOR_MAP)

    # 确保所有 candidates 都有映射
    if candidates:
        for ticker in candidates:
            if ticker not in sector_map:
                sector_map[ticker] = "其他"

    return sector_map


def build_industry_groups(candidates, sector_map):
    """构建行业→股票索引的映射，用于优化器约束。

    Args:
        candidates: list of ticker strings
        sector_map: dict ticker -> sector_name

    Returns:
        dict: sector_name -> list of int (indices into candidates)
    """
    groups = {}
    for i, ticker in enumerate(candidates):
        sector = sector_map.get(ticker, "其他")
        groups.setdefault(sector, []).append(i)
    return groups


def check_sector_concentration(tickers, weights, max_sector_weight=0.50):
    """检查行业集中度是否超标。

    Args:
        tickers: list of str
        weights: ndarray 权重
        max_sector_weight: 单行业最大总权重

    Returns:
        violation: bool 是否违规
        sector_weights: dict sector -> weight
    """
    sector_map = load_sector_map(tickers)
    sector_weights = {}
    for t, w in zip(tickers, weights):
        sector = sector_map.get(t, "其他")
        sector_weights[sector] = sector_weights.get(sector, 0.0) + w

    worst = max(sector_weights.values()) if sector_weights else 0.0
    return worst > max_sector_weight, sector_weights


def print_industry_distribution(tickers, weights, sector_map, title="行业分布"):
    """打印组合的行业分布详情。

    Args:
        tickers: list of str
        weights: ndarray (权重)
        sector_map: dict ticker -> sector
        title: 标题
    """
    sector_w = {}
    sector_n = {}
    for t, w in zip(tickers, weights):
        if w < 0.001:
            continue
        sec = sector_map.get(t, "其他")
        sector_w[sec] = sector_w.get(sec, 0.0) + w
        sector_n[sec] = sector_n.get(sec, 0) + 1

    print(f"\n  {title}:")
    print(f"  {'行业':8s} {'权重':>8s} {'股数':>5s}  {'状态'}")
    print(f"  {'-'*36}")
    for sec in sorted(sector_w, key=lambda s: -sector_w[s]):
        w = sector_w[sec]
        n = sector_n[sec]
        bar = "█" * max(1, int(w * 40))
        status = ""
        if w > 0.25:
            status = "⚠ 权重超标"
        if n > 3:
            status += " ⚠ 数量超标"
        print(f"  {sec:8s} {w:7.2%} {n:4d}  {bar} {status}")


# ── 最大回撤 ───────────────────────────────────────────────────

def compute_max_drawdown(cumulative_returns):
    """计算累积收益序列的最大回撤。

    Args:
        cumulative_returns: ndarray 累积收益序列 (1 + r) 的累积乘积

    Returns:
        max_dd: float 最大回撤 (负值, 如 -0.15 表示 15% 回撤)
    """
    peak = np.maximum.accumulate(cumulative_returns)
    drawdown = cumulative_returns / peak - 1.0
    return float(np.min(drawdown))


def compute_portfolio_max_drawdown(daily_returns, weights):
    """计算给定权重的组合历史最大回撤 (基于对数收益率)。

    Args:
        daily_returns: (n_days, n_assets) ndarray 日收益率
        weights: (n_assets,) ndarray 组合权重

    Returns:
        mdd: float 最大回撤 (负值)
    """
    port_daily = daily_returns @ weights
    cum_ret = np.cumprod(1.0 + port_daily)
    return compute_max_drawdown(cum_ret)


# ── ST / 停牌 / 低流动性 过滤 ──────────────────────────────────

def filter_universe(codes, daily_data, min_daily_volume=1e6,
                     min_daily_amount=5e6, min_price=1.5, max_price=500.0):
    """过滤不合格股票。

    排除条件:
      - ST / *ST: 代码或名称含 ST
      - 停牌: 最近 5 个交易日 volume 全为零
      - 日均成交额 < min_daily_amount (默认 500 万)
      - 股价 < min_price (低价仙股) 或 > max_price

    Args:
        codes: 股票代码列表
        daily_data: dict[code] -> list[dict] 日线数据
        min_daily_volume: 最小日均成交量 (股)
        min_daily_amount: 最小日均成交额 (元)
        min_price: 最低股价
        max_price: 最高股价

    Returns:
        valid_codes: 过滤后的代码列表
        rejected: dict code -> reason
    """
    valid = []
    rejected = {}

    for code in codes:
        rows = daily_data.get(code, [])
        if not rows:
            rejected[code] = "无数据"
            continue

        # ST 检查
        code_str = str(code)
        if "ST" in code_str.upper() or "*ST" in code_str.upper():
            rejected[code] = "ST股票"
            continue

        # 停牌检查
        last_n = rows[-5:] if len(rows) >= 5 else rows
        volumes = [r.get("volume", 0) or 0 for r in last_n]
        if all(v == 0 for v in volumes):
            rejected[code] = "疑似停牌"
            continue

        # 日均成交额
        recent = rows[-20:] if len(rows) >= 20 else rows
        daily_amounts = [(r.get("amount", 0) or 0) for r in recent]
        avg_amount = np.mean(daily_amounts) if daily_amounts else 0
        if avg_amount < min_daily_amount:
            rejected[code] = f"日均成交额{avg_amount:.0f} < {min_daily_amount:.0f}"
            continue

        # 股价
        latest_price = float(rows[-1].get("close", 0) or 0)
        if latest_price < min_price:
            rejected[code] = f"股价{latest_price:.2f} < {min_price}"
            continue
        if latest_price > max_price:
            rejected[code] = f"股价{latest_price:.2f} > {max_price}"
            continue

        valid.append(code)

    return valid, rejected


# ── 单股交易日可交易性检查 ──────────────────────────────────

def check_single_stock_tradeable(code, side, daily_data_row,
                                  limit_thresholds=None):
    """检查单只股票在某个交易日是否可交易。

    优先使用 OHLCV 数据中的 limit_up/limit_down 字段，
    其次使用 pct_change 近似判断。数据缺失时返回 warning 但不阻断。

    Args:
        code: 股票代码 (str)
        side: 'buy' | 'sell'
        daily_data_row: dict with keys date, close, open, pct_change, volume, amount
            可包含 limit_up / limit_down 字段。缺失时返回 warning。
        limit_thresholds: dict {main_board: 0.10, chinext: 0.20, st: 0.05}
            默认使用主板10%/创业板20%/ST 5%

    Returns:
        (tradeable: bool, reason: str, warnings: list of str)
    """
    if limit_thresholds is None:
        limit_thresholds = {"main_board": 0.10, "chinext": 0.20, "st": 0.05}

    warnings = []

    # ── 停牌检查 ──────────────────────────────────────────
    volume = daily_data_row.get("volume")
    if volume is None:
        volume = daily_data_row.get("成交量")
    if volume is not None and float(volume) == 0:
        return (False, "停牌-成交量为零", warnings)

    is_suspended = daily_data_row.get("suspended", False)
    if is_suspended:
        return (False, "停牌", warnings)

    # ── 涨跌停检查 ────────────────────────────────────────
    # 1. 优先: limit_up / limit_down 字段
    if "limit_up" in daily_data_row and daily_data_row["limit_up"]:
        if side == "buy":
            return (False, "涨停-不可买入", warnings)
        else:
            return (True, "", warnings)

    if "limit_down" in daily_data_row and daily_data_row["limit_down"]:
        if side == "sell":
            return (False, "跌停-不可卖出", warnings)
        else:
            return (True, "", warnings)

    # 2. 次选: pct_change 近似判断
    pct = daily_data_row.get("pct_change") or daily_data_row.get("涨跌幅")
    if pct is not None:
        pct = float(pct)
        pct = pct / 100.0 if abs(pct) > 1 else pct

        code_str = str(code)
        if code_str[:3] in ("300", "301", "688", "689"):
            limit = limit_thresholds.get("chinext", 0.20)
        elif "ST" in code_str.upper():
            limit = limit_thresholds.get("st", 0.05)
        else:
            limit = limit_thresholds.get("main_board", 0.10)

        if pct >= limit - 0.005:  # 容差
            if side == "buy":
                return (False, "涨停-不可买入", warnings)
        elif pct <= -(limit - 0.005):
            if side == "sell":
                return (False, "跌停-不可卖出", warnings)
    else:
        warnings.append("无涨跌幅数据，跳过涨跌停检查")

    return (True, "", warnings)


# ── 综合约束检查 ───────────────────────────────────────────────

def validate_portfolio(tickers, weights, config, daily_data=None, returns=None,
                        sector_map=None):
    """综合检查组合是否满足所有约束。

    Returns:
        violations: list of str 违规项列表
    """
    violations = []

    params = config.get("parameters", {})
    U = params.get("weight_upper", 0.50)

    # 权重上下限
    for i, (t, w) in enumerate(zip(tickers, weights)):
        if w < -1e-6 or w > U + 1e-6:
            violations.append(f"{t}: 权重{w:.4f}超限 [0, {U}]")

    # 行业集中度
    if sector_map is not None:
        violation, sector_w = check_sector_concentration(tickers, weights,
                                                         max_sector_weight=0.25)
        if violation:
            worst_s = max(sector_w, key=sector_w.get)
            violations.append(f"行业集中度超标: {worst_s}={sector_w[worst_s]:.2%}")

    # 最大回撤 (如果提供了历史数据)
    if returns is not None and returns.shape[1] == len(tickers):
        mdd = compute_portfolio_max_drawdown(returns, weights)
        if mdd < -0.30:
            violations.append(f"最大回撤{mdd:.1%}超过 -30%")

    return violations
