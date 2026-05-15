"""
AKShare 数据源适配器。

从 AKShare East Money API 获取 A 股日线数据，输出标准格式 DataFrame。

标准列:
    date, code, ticker, name, open, high, low, close,
    volume, amount, pct_change, tradestatus, is_st,
    adjust_type, source, updated_at

单位规范:
    volume  = 股 (AKShare 原始单位是 手，×100 转换)
    amount  = 元
    pct_change = 小数 (AKShare 原始是百分数如 0.43=0.43%，/100 转换)
"""

import pandas as pd
import numpy as np
from datetime import datetime

from src.date_utils import normalize_date, to_akshare_date

SOURCE_NAME = "akshare"


def fetch_daily(code, start_date, end_date, adjust="qfq"):
    """
    获取单只股票日线数据。

    Args:
        code:       股票代码，如 '600519'
        start_date: 'YYYY-MM-DD'
        end_date:   'YYYY-MM-DD'
        adjust:     'raw' (不复权) | 'qfq' (前复权)

    Returns:
        标准格式 pd.DataFrame，失败返回 None
    """
    import akshare as ak

    start = to_akshare_date(start_date)
    end = to_akshare_date(end_date)

    ak_adjust = "" if adjust == "raw" else "qfq"

    try:
        df = ak.stock_zh_a_hist(
            symbol=code, period="daily",
            start_date=start, end_date=end,
            adjust=ak_adjust,
        )
    except Exception:
        return None

    if df is None or df.empty:
        return None

    return _standardize(df, code, adjust)


def _standardize(df, code, adjust):
    """将 AKShare 返回列转为标准格式。"""
    import src.fetcher as _fetcher

    ticker = _fetcher.STOCK_DB.get(code, code)
    name = _fetcher.CODE_TO_NAME.get(code, "")

    col_map = {
        "日期": "date",
        "开盘": "open",
        "最高": "high",
        "最低": "low",
        "收盘": "close",
        "成交量": "volume",
        "成交额": "amount",
        "涨跌幅": "pct_change",
    }
    df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})

    df["date"] = df["date"].apply(normalize_date)
    df["code"] = code
    df["ticker"] = ticker
    df["name"] = name

    for c in ["open", "high", "low", "close", "volume", "amount"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    # volume: AKShare 单位是 手 → ×100 转为 股
    if "volume" in df.columns:
        df["volume"] = df["volume"] * 100

    # pct_change: 百分数 → 小数 (0.43 → 0.0043)
    if "pct_change" in df.columns:
        df["pct_change"] = pd.to_numeric(df["pct_change"], errors="coerce")
        df["pct_change"] = df["pct_change"].apply(_normalize_pct_change)

    # AKShare 不直接提供 tradestatus / is_st，填默认值
    df["tradestatus"] = 1
    df["is_st"] = 0

    df["adjust_type"] = "raw" if adjust == "raw" else "qfq"
    df["source"] = SOURCE_NAME
    df["updated_at"] = datetime.now().isoformat()

    keep_cols = [
        "date", "code", "ticker", "name",
        "open", "high", "low", "close",
        "volume", "amount", "pct_change",
        "tradestatus", "is_st",
        "adjust_type", "source", "updated_at",
    ]
    df = df[[c for c in keep_cols if c in df.columns]]
    df = df.sort_values("date").reset_index(drop=True)
    return df


def _normalize_pct_change(val):
    """若 |val| > 1 视为百分数 (0.43 = 0.43%)，/100 转为小数。"""
    try:
        v = float(val)
        if np.isnan(v) or np.isinf(v):
            return None
        if abs(v) > 1.0:
            return v / 100.0
        return v
    except (ValueError, TypeError):
        return None
