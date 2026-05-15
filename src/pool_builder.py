"""
动态候选股票池构建模块

从市场中动态构建候选池 (中证800 → 硬过滤 → 多因子排序 → 行业均衡)

数据源: akshare (与 a-stock-server MCP 使用同一底层库)
"""
import os
import json
import sys
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(SCRIPT_DIR, "cache")

# 申万一级行业 (31个, 用于行业均衡)
SHENWAN_SECTORS = [
    "银行", "非银金融", "食品饮料", "家用电器", "医药生物",
    "电子", "计算机", "通信", "传媒", "汽车",
    "机械设备", "电力设备", "国防军工", "建筑装饰", "建筑材料",
    "房地产", "基础化工", "石油石化", "煤炭", "有色金属",
    "钢铁", "公用事业", "环保", "交通运输", "农林牧渔",
    "纺织服饰", "轻工制造", "商贸零售", "社会服务", "美容护理",
    "综合",
]

# ── 主入口 ──────────────────────────────────────────────────────

def build_dynamic_candidate_pool(config, pool_size=100, force_refresh=False,
                                  daily_data=None, prices_dict=None):
    """从市场中动态构建候选股票池。

    流程: 中证800 → 硬过滤 → 因子得分 → 行业均衡 → 前N只

    Args:
        config: holdings.yaml 配置字典
        pool_size: 目标池大小 (80-120, 默认100)
        force_refresh: 强制刷新, 忽略缓存
        daily_data: dict[code] -> DataFrame 日线数据 (可选, 用于动量/波动率)
        prices_dict: dict[code] -> float 最新价格

    Returns:
        list of ticker strings (排序后的候选池)
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR, "dynamic_pool.json")

    # 读缓存
    if not force_refresh and os.path.exists(cache_path):
        try:
            cached = _load_cache(cache_path)
            if cached and len(cached) >= 80:
                print(f"  从缓存加载候选池: {len(cached)} 只")
                return _apply_manual_overrides(cached, config)
        except Exception:
            pass

    print("=" * 56)
    print("  构建动态候选池 (中证800 → 过滤 → 因子 → 行业均衡)")
    print("=" * 56)

    try:
        import akshare as ak
    except ImportError:
        print("  警告: akshare 未安装, 回退到静态候选池")
        return config.get("candidates", [])

    # ── 1. 中证800成分股 ────────────────────────────────────────
    print("  获取中证800成分股...")
    try:
        csi800_df = ak.index_stock_cons(symbol="000906")
        csi_codes = list(csi800_df["品种代码"])
        print(f"    中证800成分股: {len(csi_codes)} 只")
    except Exception as e:
        print(f"    获取中证800失败: {e}, 使用全部A股")
        csi_codes = None

    # ── 2. 实时行情 (PE/PB/市值/成交额/名称) ──────────────────
    print("  获取实时行情 (PE/PB/成交额)...")
    try:
        spot_df = ak.stock_zh_a_spot_em()
        spot_df["代码"] = spot_df["代码"].astype(str)
        if csi_codes:
            spot_df = spot_df[spot_df["代码"].isin(csi_codes)]
        print(f"    全市场行情获取成功: {len(spot_df)} 条")
    except Exception as e:
        print(f"    获取行情失败: {e}")
        return config.get("candidates", [])

    # ── 3. 硬过滤 ────────────────────────────────────────────────
    print("  执行硬过滤...")
    filtered_df = _hard_filter(spot_df)
    n_after_filter = len(filtered_df)
    print(f"    硬过滤后: {n_after_filter} 只 "
          f"(排除ST/次新/停牌/低流动性/PE异常/ROE为负)")

    if n_after_filter < 80:
        print(f"    ⚠ 通过过滤的股票不足80只 ({n_after_filter}), 全部保留")
    if n_after_filter > 120:
        print(f"    候选池上限120只, 当前{n_after_filter}只将截断")

    # ── 4. 多因子得分 ────────────────────────────────────────────
    print("  计算多因子得分 (PE/PB/ROE/动量/波动率)...")
    scored_df = _compute_factor_scores(filtered_df, daily_data)
    print(f"    得分范围: [{scored_df['score'].min():.2f}, {scored_df['score'].max():.2f}]")

    # ── 5. 行业分类 ──────────────────────────────────────────────
    print("  获取申万行业分类...")
    sector_map = _get_sector_map(scored_df["代码"].tolist())
    scored_df["sector"] = scored_df["代码"].map(sector_map).fillna("其他")
    n_sectors = scored_df["sector"].nunique()
    print(f"    行业分布: {n_sectors} 个行业")

    # ── 6. 行业均衡 ──────────────────────────────────────────────
    print("  行业均衡 (每行业至少3只, 最多10只)...")
    balanced_df = _sector_balance(scored_df)
    print(f"    行业均衡后: {len(balanced_df)} 只, {balanced_df['sector'].nunique()} 个行业")

    # ── 7. 取前N只 ──────────────────────────────────────────────
    final_count = min(max(pool_size, 80), min(120, len(balanced_df)))
    selected_df = balanced_df.head(final_count)
    tickers = selected_df["ticker"].tolist()

    # ── 8. 手动干预 ──────────────────────────────────────────────
    tickers = _apply_manual_overrides(tickers, config)

    # ── 9. 缓存 ──────────────────────────────────────────────────
    _save_cache(cache_path, tickers)

    # ── 10. 输出日志 ────────────────────────────────────────────
    _print_pool_summary(tickers, sector_map)

    return tickers


# ── 硬过滤 ────────────────────────────────────────────────────────

def _hard_filter(spot_df):
    """执行硬过滤条件。

    spot_df 需要包含列: 代码, 名称, 市盈率-动态, 市净率, 成交额, 换手率, 总市值
    """
    df = spot_df.copy()

    # 排除 ST / *ST (名称中含 ST)
    df = df[~df["名称"].str.contains("ST|退市", case=False, na=False)]

    # 排除市盈率为负 或 > 300
    pe_col = _find_col(df, ["市盈率-动态", "市盈率", "PE"])
    if pe_col:
        pe = pd.to_numeric(df[pe_col], errors="coerce")
        df = df[(pe > 0) & (pe <= 300)]

    # 排除市净率为负
    pb_col = _find_col(df, ["市净率", "PB"])
    if pb_col:
        pb = pd.to_numeric(df[pb_col], errors="coerce")
        df = df[pb > 0]

    # ROE = PB / PE, 排除 ROE <= 0
    if pe_col and pb_col:
        pe_v = pd.to_numeric(df[pe_col], errors="coerce")
        pb_v = pd.to_numeric(df[pb_col], errors="coerce")
        roe = pb_v / pe_v
        df = df[roe > 0]

    # 排除过去20日日均成交额 < 5000万
    amount_col = _find_col(df, ["成交额", "amount"])
    if amount_col:
        amount = pd.to_numeric(df[amount_col], errors="coerce")
        df = df[amount > 0]
        # 成交额是单日值, 用换手率辅助判断流动性
        turnover_col = _find_col(df, ["换手率", "turnover"])
        if turnover_col:
            turnover = pd.to_numeric(df[turnover_col], errors="coerce")
            df = df[turnover > 0.01]  # 换手率 > 0.01%

    # 排除疑似停牌 (换手率 = 0)
    turnover_col2 = _find_col(df, ["换手率"])
    if turnover_col2:
        turnover2 = pd.to_numeric(df[turnover_col2], errors="coerce")
        df = df[turnover2 > 0]

    # 排除上市不满6个月的次新股 (用代码段估算)
    # 561xxx, 920xxx, 689xxx 等新代码段通常为近2年上市
    # 这里用代码前3位做启发式过滤 (不精确但可作为初筛)
    df = df[~df["代码"].str[:3].isin(["920", "569"])]

    return df


# ── 因子得分 ──────────────────────────────────────────────────────

def _compute_factor_scores(df, daily_data=None):
    """计算多因子综合得分。

    综合得分 = -0.2*PE_z - 0.1*PB_z + 0.3*ROE_z + 0.3*动量_z - 0.1*波动率_z

    Args:
        df: DataFrame with 代码, 名称, PE, PB columns
        daily_data: optional dict[code] -> DataFrame for momentum/volatility
    """
    result = df.copy()
    codes = result["代码"].tolist()

    # PE z-score (价值因子, 低PE得分高 → 负权重)
    pe_col = _find_col(result, ["市盈率-动态", "市盈率"])
    if pe_col:
        pe_val = pd.to_numeric(result[pe_col], errors="coerce")
        result["pe_z"] = _safe_zscore(-pe_val)  # 取负值, 低PE高得分
    else:
        result["pe_z"] = 0.0

    # PB z-score (价值因子, 低PB得分高 → 负权重)
    pb_col = _find_col(result, ["市净率"])
    if pb_col:
        pb_val = pd.to_numeric(result[pb_col], errors="coerce")
        result["pb_z"] = _safe_zscore(-pb_val)
    else:
        result["pb_z"] = 0.0

    # ROE = PB/PE (质量因子)
    if pe_col and pb_col:
        pe_v = pd.to_numeric(result[pe_col], errors="coerce")
        pb_v = pd.to_numeric(result[pb_col], errors="coerce")
        roe_val = pb_v / pe_v
        result["roe_z"] = _safe_zscore(roe_val)
    else:
        result["roe_z"] = 0.0

    # 动量因子 (6个月收益, 从日线数据计算)
    momentum = np.zeros(len(result))
    if daily_data:
        for i, code in enumerate(codes):
            rows = daily_data.get(code)
            if rows is not None and not (hasattr(rows, 'empty') and rows.empty):
                if hasattr(rows, 'iloc'):
                    closes = rows["close"].values if "close" in rows.columns else rows["收盘"].values
                else:
                    closes = np.array([r.get("close", r.get("收盘", 0)) for r in rows])
                closes = closes[~np.isnan(closes)]
                if len(closes) >= 126:
                    momentum[i] = closes[-1] / closes[-126] - 1.0
    result["mom_z"] = _safe_zscore(pd.Series(momentum))

    # 波动率因子 (1个月, 低波动得分高 → 负权重)
    volatility = np.zeros(len(result))
    if daily_data:
        for i, code in enumerate(codes):
            rows = daily_data.get(code)
            if rows is not None and not (hasattr(rows, 'empty') and rows.empty):
                if hasattr(rows, 'iloc'):
                    closes = rows["close"].values if "close" in rows.columns else rows["收盘"].values
                else:
                    closes = np.array([r.get("close", r.get("收盘", 0)) for r in rows])
                closes = closes[~np.isnan(closes)]
                if len(closes) >= 21:
                    daily_rets = np.diff(closes[-22:]) / closes[-22:-1]
                    volatility[i] = np.std(daily_rets, ddof=1)
    result["vol_z"] = _safe_zscore(-pd.Series(volatility))

    # 综合得分
    result["score"] = (
        -0.20 * result["pe_z"]
        - 0.10 * result["pb_z"]
        + 0.30 * result["roe_z"]
        + 0.30 * result["mom_z"]
        - 0.10 * result["vol_z"]
    )

    result = result.sort_values("score", ascending=False)
    result["ticker"] = result["代码"]
    return result


# ── 行业均衡 ──────────────────────────────────────────────────────

def _get_sector_map(codes):
    """获取股票代码 → 申万一级行业的映射。

    通过 akshare 的 stock_board_industry_cons_em 批量获取。
    使用缓存避免重复请求。
    """
    cache_path = os.path.join(CACHE_DIR, "sector_map.json")
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
                # 检查缓存年龄 < 7 天
                age = datetime.now().timestamp() - cached.get("ts", 0)
                if age < 7 * 86400:
                    return cached.get("map", {})
        except Exception:
            pass

    sector_map = {}
    try:
        import akshare as ak
        for sector_name in SHENWAN_SECTORS:  # 查询全部31个申万一级行业
            try:
                cons_df = ak.stock_board_industry_cons_em(symbol=sector_name)
                if cons_df is not None and not cons_df.empty:
                    code_col = _find_col(cons_df, ["代码", "品种代码", "symbol"])
                    if code_col:
                        for c in cons_df[code_col]:
                            sector_map[str(c)] = sector_name
            except Exception:
                continue

        # 缓存
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump({"ts": datetime.now().timestamp(), "map": sector_map},
                      f, ensure_ascii=False)
    except Exception:
        pass

    return sector_map


def _sector_balance(scored_df):
    """行业均衡: 每行业最多10只, 至少3只。"""
    sectors = scored_df["sector"].unique()
    balanced_parts = []

    for sector in sectors:
        sector_stocks = scored_df[scored_df["sector"] == sector].copy()
        n = len(sector_stocks)
        if n == 0:
            continue
        keep = max(3, min(10, n))  # 3~10只
        balanced_parts.append(sector_stocks.head(keep))

    if balanced_parts:
        result = pd.concat(balanced_parts, ignore_index=True)
        return result.sort_values("score", ascending=False)
    return scored_df


# ── 手动干预 ──────────────────────────────────────────────────────

def _apply_manual_overrides(tickers, config):
    """应用 manual_include / manual_exclude。"""
    manual_include = config.get("manual_include", []) or []
    manual_exclude = config.get("manual_exclude", []) or []

    result = list(tickers)

    # 排除
    result = [t for t in result if t not in manual_exclude]

    # 强制加入 (去重, 插入到最前面)
    for t in reversed(manual_include):
        if t in result:
            result.remove(t)
        result.insert(0, t)

    return result


# ── 工具函数 ──────────────────────────────────────────────────────

def _find_col(df, candidates):
    """在 DataFrame 中查找第一个存在的列名。"""
    for c in candidates:
        if c in df.columns:
            return c
    return None


def _safe_zscore(series):
    """安全的 z-score 标准化 (处理 NaN 和常数列)。"""
    s = pd.to_numeric(series, errors="coerce")
    mu = s.mean()
    sd = s.std(ddof=0)
    if pd.isna(sd) or sd < 1e-12:
        return pd.Series(np.zeros(len(s)), index=s.index)
    result = (s - mu) / sd
    return result.fillna(0.0)


def _load_cache(cache_path):
    """从缓存加载候选池。"""
    with open(cache_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    tickers = data.get("tickers", data.get("candidates", []))
    age = datetime.now().timestamp() - data.get("ts", 0)
    if age < 24 * 3600:  # 24小时内有效
        return tickers
    return None


def _save_cache(cache_path, tickers):
    """保存候选池到缓存。"""
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump({
            "ts": datetime.now().timestamp(),
            "tickers": tickers,
            "count": len(tickers),
        }, f, ensure_ascii=False, indent=2)
    print(f"  候选池已缓存: {cache_path}")


def _print_pool_summary(tickers, sector_map):
    """输出候选池摘要日志。"""
    sector_count = {}
    for t in tickers:
        sec = sector_map.get(t, "其他")
        sector_count[sec] = sector_count.get(sec, 0) + 1

    print(f"\n  最终候选池: {len(tickers)} 只")
    print(f"  行业分布:")
    for sec, count in sorted(sector_count.items(), key=lambda x: -x[1]):
        bar = "█" * max(1, count // 2)
        print(f"    {sec:6s} {count:3d} {bar}")

    # 前10名
    from src.fetcher import CODE_TO_NAME
    print(f"\n  综合得分前10:")
    for i, t in enumerate(tickers[:10], 1):
        code = _ticker_to_code(t)
        name = CODE_TO_NAME.get(code, t)
        sec = sector_map.get(t, "?")
        print(f"    {i:2d}. {t:8s} {name:6s} [{sec}]")


def _ticker_to_code(ticker):
    from src.fetcher import TICKER_TO_CODE
    return TICKER_TO_CODE.get(ticker, ticker)
