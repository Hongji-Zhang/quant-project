"""
缓存 I/O 与数据派生层。

管理 daily_ohlcv_raw.csv / daily_ohlcv_qfq.csv 缓存的读写、
合并去重、以及从缓存派生的 fetched_data.xlsx / prices.json / fetched_ohlcv.csv。

标准缓存列:
    date          — 'YYYY-MM-DD'
    code          — A 股 6 位代码
    ticker        — 英文缩写
    name          — 中文名称
    open          — 开盘价
    high          — 最高价
    low           — 最低价
    close         — 收盘价
    volume        — 成交量 (股, shares)
    amount        — 成交额 (元, CNY)
    pct_change    — 涨跌幅 (小数, 如 0.0043 = 0.43%)
    tradestatus   — 1=正常交易, 0=停牌
    is_st         — 1=ST, 0=非ST
    adjust_type   — 'raw' | 'qfq'
    source        — 'akshare' | 'baostock'
    updated_at    — ISO datetime

重要边界规则:
    - raw cache  → latest_prices.json / prices.json / 真实交易金额 / 一手成本
    - qfq cache  → 收益率矩阵 / 因子计算 / 回测 / fetched_data.xlsx
    - 严禁从 qfq cache 提取价格用于真实下单计算
"""

import os
import json
import numpy as np
import pandas as pd
from datetime import datetime

# 标准列定义
CACHE_COLUMNS = [
    "date", "code", "ticker", "name",
    "open", "high", "low", "close",
    "volume", "amount", "pct_change",
    "tradestatus", "is_st",
    "adjust_type", "source", "updated_at",
]

CACHE_DTYPE = {
    "date": str,
    "code": str,
    "ticker": str,
    "name": str,
}


# ═══════════════════════════════════════════════════════════════
# 缓存读写
# ═══════════════════════════════════════════════════════════════

def load_cache(path):
    """读取 CSV 缓存。不存在或为空返回 None。

    Args:
        path: CSV 文件路径

    Returns:
        pd.DataFrame | None
    """
    if not os.path.exists(path):
        return None
    try:
        df = pd.read_csv(path, encoding="utf-8", dtype=CACHE_DTYPE)
        if df.empty:
            return None
        return df
    except Exception as e:
        print(f"  警告: 加载缓存失败 {path} — {e}")
        return None


def save_cache(df, path):
    """写入 CSV 缓存。自动创建父目录。按 (code, date) 排序。

    Args:
        df: 标准格式 DataFrame
        path: 输出 CSV 路径
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df = df.sort_values(["code", "date"]).reset_index(drop=True)
    df.to_csv(path, index=False, encoding="utf-8")
    print(f"  已写入缓存: {path} ({len(df)} 行 × {len(df.columns)} 列)")


# ═══════════════════════════════════════════════════════════════
# 日期查询
# ═══════════════════════════════════════════════════════════════

def get_last_dates(df, codes):
    """获取每只股票在缓存中的最新日期。

    Args:
        df:   标准格式缓存 DataFrame
        codes: 股票代码列表

    Returns:
        dict[code → 'YYYY-MM-DD' | None]
    """
    if df is None or df.empty:
        return {c: None for c in codes}
    result = {}
    for code in codes:
        code_rows = df[df["code"] == code]
        if code_rows.empty:
            result[code] = None
        else:
            result[code] = code_rows["date"].max()
    return result


# ═══════════════════════════════════════════════════════════════
# 合并逻辑
# ═══════════════════════════════════════════════════════════════

def merge_raw_cache(old_df, new_df):
    """合并 raw 缓存: 简单拼接 + (code, date) 去重，new 优先。

    raw 数据不会因后续事件改变，所以只需追加新日期。

    Args:
        old_df: 旧缓存 DataFrame
        new_df: 新抓取数据 DataFrame

    Returns:
        pd.DataFrame
    """
    if old_df is None or old_df.empty:
        return new_df
    if new_df is None or new_df.empty:
        return old_df

    merged = pd.concat([old_df, new_df], ignore_index=True)
    merged = merged.drop_duplicates(subset=["code", "date"], keep="last")
    merged = merged.sort_values(["code", "date"]).reset_index(drop=True)
    return merged


def merge_qfq_cache(old_df, new_df, refresh_start_date):
    """合并 qfq 缓存: 刷新窗口内的旧数据被新数据覆盖。

    前复权价格会因后续除权除息而调整历史数据，因此需要:
    - refresh_start_date 之前的旧数据保留
    - refresh_start_date 及之后的数据用新数据覆盖

    Args:
        old_df:              旧缓存 DataFrame
        new_df:              新抓取数据 DataFrame
        refresh_start_date:  'YYYY-MM-DD'，从此日起用新数据覆盖

    Returns:
        pd.DataFrame
    """
    if old_df is None or old_df.empty:
        return new_df
    if new_df is None or new_df.empty:
        return old_df

    old_trimmed = old_df[old_df["date"] < refresh_start_date]
    merged = pd.concat([old_trimmed, new_df], ignore_index=True)
    merged = merged.drop_duplicates(subset=["code", "date"], keep="last")
    merged = merged.sort_values(["code", "date"]).reset_index(drop=True)
    return merged


# ═══════════════════════════════════════════════════════════════
# 派生: 收益率矩阵 (→ fetched_data.xlsx)
# ═══════════════════════════════════════════════════════════════

def build_daily_returns_from_cache(df, codes):
    """从 qfq 缓存计算日收益率矩阵。

    每只股票: return[t] = close[t] / close[t-1] - 1
    所有股票对齐到公共交易日。

    Args:
        df:    qfq 缓存 DataFrame
        codes: 股票代码列表

    Returns:
        (returns_df, dates_list, codes_list)
        returns_df: (n_dates × n_codes) pd.DataFrame
        dates_list: list of str
        codes_list: list of str
    """
    if df is None or df.empty:
        return pd.DataFrame(), [], []

    codes_found = [c for c in codes if c in df["code"].values]
    if not codes_found:
        return pd.DataFrame(), [], []

    stock_series = {}
    for code in codes_found:
        code_df = df[df["code"] == code].copy()
        code_df = code_df.sort_values("date")
        code_df["ret"] = code_df["close"].pct_change()
        code_df = code_df.dropna(subset=["ret"])
        if not code_df.empty:
            s = code_df.set_index("date")["ret"]
            stock_series[code] = s

    if not stock_series:
        return pd.DataFrame(), [], []

    all_dates = sorted(set.union(*(set(s.index) for s in stock_series.values())))
    if not all_dates:
        return pd.DataFrame(), [], []

    data = {}
    for d in all_dates:
        row = {}
        for code in codes_found:
            s = stock_series.get(code)
            row[code] = float(s.loc[d]) if s is not None and d in s.index else np.nan
        data[d] = row

    returns_df = pd.DataFrame(data).T
    returns_df.index.name = "date"
    return returns_df, all_dates, codes_found


def build_monthly_ratios_from_cache(df, codes):
    """从 qfq 缓存计算月度收益倍数 (保持向后兼容)。

    每月: ratio = 月末 close / 月初 close (首末日)
    """
    if df is None or df.empty:
        return pd.DataFrame(), [], []

    codes_found = [c for c in codes if c in df["code"].values]
    if not codes_found:
        return pd.DataFrame(), [], []

    monthly_rows = {}
    for code in codes_found:
        code_df = df[df["code"] == code].copy()
        code_df["ym"] = pd.to_datetime(code_df["date"]).dt.to_period("M")
        for month, grp in code_df.groupby("ym"):
            grp_sorted = grp.sort_values("date")
            first_close = grp_sorted["close"].iloc[0]
            last_close = grp_sorted["close"].iloc[-1]
            ratio = last_close / first_close
            monthly_rows.setdefault(str(month), {})[code] = ratio

    months = sorted(monthly_rows.keys())
    data = {}
    for month in months:
        row = {}
        for code in codes_found:
            row[code] = monthly_rows[month].get(code, np.nan)
        data[month] = row

    return pd.DataFrame(data).T, months, codes_found


# ═══════════════════════════════════════════════════════════════
# 派生: 最新价格 (→ prices.json)
# ═══════════════════════════════════════════════════════════════

def extract_latest_raw_prices(df):
    """从 raw 缓存提取每只股票的最新收盘价 (真实价格)。

    严禁: 使用 qfq cache 调用此函数。
    qfq 价格不能用于真实交易金额计算。

    Args:
        df: raw 缓存 DataFrame

    Returns:
        dict[code → float]  最新收盘价
    """
    if df is None or df.empty:
        return {}
    prices = {}
    for code, grp in df.groupby("code"):
        grp_sorted = grp.sort_values("date")
        prices[str(code)] = float(grp_sorted["close"].iloc[-1])
    return prices


# ═══════════════════════════════════════════════════════════════
# 派生: OHLCV 导出 (→ fetched_ohlcv.csv)
# ═══════════════════════════════════════════════════════════════

def build_ohlcv_export(df, output_path):
    """从 qfq 缓存导出 fetched_ohlcv.csv。

    导出字段: date, code, ticker, name, open, high, low, close,
              volume, amount, pct_change, tradestatus, is_st, adjust_type, source

    注意: 此文件为前复权价格 (adjust_type=qfq)，用于 adjusted backtest，
          不可用于真实下单金额计算。真实交易请用 raw cache 中的 close 字段。

    Args:
        df:          qfq 缓存 DataFrame
        output_path: 导出 CSV 路径
    """
    export_cols = [
        "date", "code", "ticker", "name",
        "open", "high", "low", "close",
        "volume", "amount", "pct_change",
        "tradestatus", "is_st",
        "adjust_type", "source",
    ]
    available = [c for c in export_cols if c in df.columns]
    df_out = df[available].copy()
    df_out = df_out.sort_values(["code", "date"]).reset_index(drop=True)
    df_out.to_csv(output_path, index=False, encoding="utf-8")
    print(f"  已写入 OHLCV 导出: {output_path} ({len(df_out)} 行, adjust_type=qfq)")


# ═══════════════════════════════════════════════════════════════
# 格式转换: 标准格式 → 旧 daily_data 格式 (向后兼容)
# ═══════════════════════════════════════════════════════════════

def cache_to_legacy_daily_data(df, codes):
    """将标准缓存 DataFrame 转为旧 daily_data 格式。

    旧格式: dict[code → DataFrame] with columns:
        日期, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 涨跌幅,
        振幅, 涨跌额, 换手率

    注意: 旧格式成交量单位为 手，涨跌幅为百分数。
          从标准缓存 (股/小数) 转回时需要反向转换。

    Args:
        df:    标准格式缓存 DataFrame (raw or qfq)
        codes: 股票代码列表

    Returns:
        dict[code → DataFrame]  旧格式
    """
    result = {}
    for code in codes:
        code_df = df[df["code"] == code].copy()
        if code_df.empty:
            continue

        code_df = code_df.rename(columns={
            "date": "日期",
            "open": "开盘",
            "high": "最高",
            "low": "最低",
            "close": "收盘",
            "volume": "成交量",
            "amount": "成交额",
            "pct_change": "涨跌幅",
        })

        # 成交量: 标准缓存(股) → 旧格式(手), /100
        if "成交量" in code_df.columns:
            code_df["成交量"] = code_df["成交量"] / 100.0

        # 涨跌幅: 标准缓存(小数) → 旧格式(百分数), *100
        if "涨跌幅" in code_df.columns:
            code_df["涨跌幅"] = code_df["涨跌幅"] * 100.0

        # 旧格式需要的补充列
        code_df["振幅"] = np.nan
        code_df["涨跌额"] = np.nan
        code_df["换手率"] = np.nan

        code_df = code_df.set_index("日期")
        result[code] = code_df

    return result


# ═══════════════════════════════════════════════════════════════
# 写入最新价格 JSON
# ═══════════════════════════════════════════════════════════════

def write_latest_prices_json(prices_dict, output_path):
    """写入 latest_prices.json / prices.json。

    Args:
        prices_dict: dict[code → float]  来自 raw cache 的真实价格
        output_path: JSON 文件路径
    """
    dirname = os.path.dirname(output_path)
    if dirname:
        os.makedirs(dirname, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(prices_dict, f, ensure_ascii=False, indent=2)
    print(f"  已写入价格数据: {output_path} ({len(prices_dict)} 只)")


# ═══════════════════════════════════════════════════════════════
# 写入 Excel (fetched_data.xlsx)
# ═══════════════════════════════════════════════════════════════

def write_fetched_excel(returns_df, dates, codes, output_path, mode="daily"):
    """写入 fetched_data.xlsx，格式与旧 write_excel 完全兼容。

    Args:
        returns_df:  (n_periods × n_stocks) DataFrame of returns
        dates:       list of date labels
        codes:       list of stock codes
        output_path: Excel 文件路径
        mode:        "daily" | "monthly"
    """
    import src.fetcher as _fetcher

    name_map = {c: _fetcher.CODE_TO_NAME.get(c, c) for c in codes}

    if mode == "daily":
        header_label = "股票日收益率数据"
    else:
        header_label = "股票收益倍数数据（月末复权价值/月初复权价值）"

    header_row1 = [header_label] + [""] * len(codes)
    header_row2 = ["日期"] + [name_map.get(c, c) for c in codes]

    rows = []
    for idx in returns_df.index:
        label = str(idx)[:10]
        row = [label]
        for code in codes:
            val = returns_df.loc[idx, code] if code in returns_df.columns else np.nan
            row.append(round(float(val), 6) if not pd.isna(val) else "")
        rows.append(row)

    max_rows = 3000
    if len(rows) > max_rows:
        rows = rows[-max_rows:]

    df_out = pd.DataFrame([header_row1, header_row2] + rows)
    sheet_name = "股票日收益率" if mode == "daily" else "股票收益倍数"

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        df_out.to_excel(writer, sheet_name=sheet_name, index=False, header=False)

    n_codes = len([c for c in codes if c in returns_df.columns])
    print(f"  已写入: {output_path} ({len(rows)} 个交易日 × {n_codes} 只股票)")
