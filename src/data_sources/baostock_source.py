"""
BaoStock 数据源适配器 (fallback)。

当 AKShare 失败时自动切换至此源。

Login/logout 由调用方 (update_data.py) 统一管理:
    - 整个任务只 login 一次
    - finally 块保证 logout

代码转换规则:
    600xxx/601xxx/603xxx/688xxx → sh.XXXXXX
    000xxx/001xxx/002xxx/300xxx → sz.XXXXXX

标准列 (与 akshare_source 完全一致):
    date, code, ticker, name, open, high, low, close,
    volume, amount, pct_change, tradestatus, is_st,
    adjust_type, source, updated_at

单位规范:
    volume  = 股 (BaoStock 原始单位即为股，直接使用)
    amount  = 元
    pct_change = 小数 (BaoStock 原始 pctChg 为百分数，/100 转换)
"""

import pandas as pd
import numpy as np
from datetime import datetime

from src.date_utils import normalize_date

SOURCE_NAME = "baostock"

_bs = None
_logged_in = False


def login():
    """BaoStock 登录。整个任务周期只调用一次。"""
    global _bs, _logged_in
    if _logged_in:
        return True
    try:
        import baostock as bs
        _bs = bs
        result = bs.login()
        if result.error_code == "0":
            _logged_in = True
            return True
        print(f"  [baostock] login 失败: {result.error_msg}")
        return False
    except ImportError:
        print("  [baostock] baostock 未安装, 请 pip install baostock")
        return False
    except Exception as e:
        print(f"  [baostock] login 异常: {e}")
        return False


def logout():
    """BaoStock 登出。应在 finally 块中调用。"""
    global _bs, _logged_in
    if _logged_in and _bs is not None:
        try:
            _bs.logout()
        except Exception:
            pass
    _logged_in = False


def is_logged_in():
    return _logged_in


def fetch_daily(code, start_date, end_date, adjustflag="2"):
    """
    获取单只股票日线数据。

    Args:
        code:        股票代码，如 '600519'
        start_date:  'YYYY-MM-DD'
        end_date:    'YYYY-MM-DD'
        adjustflag:  '3'=不复权(raw), '2'=前复权(qfq)

    Returns:
        标准格式 pd.DataFrame，失败返回 None
    """
    if not _logged_in:
        if not login():
            return None

    bs_code = _convert_code(code)
    adjust = "raw" if adjustflag == "3" else "qfq"

    fields = ("date,code,open,high,low,close,preclose,"
              "volume,amount,adjustflag,turn,tradestatus,pctChg,isST")

    try:
        rs = _bs.query_history_k_data_plus(
            bs_code, fields,
            start_date=start_date, end_date=end_date,
            frequency="d", adjustflag=adjustflag,
        )
        if rs.error_code != "0":
            return None

        rows = []
        while rs.next():
            rows.append(rs.get_row_data())

        if not rows:
            return None

        df = pd.DataFrame(rows, columns=rs.fields)
        return _standardize(df, code, adjust)

    except Exception:
        return None


def _standardize(df, code, adjust):
    """将 BaoStock 返回列转为标准格式。"""
    import src.fetcher as _fetcher

    ticker = _fetcher.STOCK_DB.get(code, code)
    name = _fetcher.CODE_TO_NAME.get(code, "")

    col_map = {
        "date": "date",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
        "volume": "volume",
        "amount": "amount",
        "pctChg": "pct_change",
        "tradestatus": "tradestatus",
        "isST": "is_st",
    }
    df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})

    df["date"] = df["date"].apply(normalize_date)
    df["code"] = code
    df["ticker"] = ticker
    df["name"] = name

    for c in ["open", "high", "low", "close", "volume", "amount"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    # volume: BaoStock 单位已是 股，直接使用
    # (不做转换)

    # pctChg: BaoStock 始终返回百分数 (如 0.8233 = 0.8233%) → /100 转为小数
    if "pct_change" in df.columns:
        df["pct_change"] = pd.to_numeric(df["pct_change"], errors="coerce")
        df["pct_change"] = df["pct_change"].apply(_normalize_pct_change)

    # tradestatus: '1'=正常交易, '0'=停牌 → int
    if "tradestatus" in df.columns:
        df["tradestatus"] = pd.to_numeric(df["tradestatus"], errors="coerce").fillna(1).astype(int)

    # isST: '1'=ST, '0'=非ST → int
    if "is_st" in df.columns:
        df["is_st"] = df["is_st"].apply(lambda x: 1 if str(x).strip() == "1" else 0)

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


def _convert_code(code):
    """A 股代码 → BaoStock 格式。

    600xxx / 601xxx / 603xxx / 688xxx → sh.XXXXXX
    000xxx / 001xxx / 002xxx / 300xxx → sz.XXXXXX
    """
    code = str(code).strip()
    if code.startswith(("60", "68")):
        return f"sh.{code}"
    return f"sz.{code}"


def _normalize_pct_change(val):
    """BaoStock pctChg 始终为百分数 (0.8233 = 0.8233%)，一律 /100 转为小数。"""
    try:
        v = float(val)
        if np.isnan(v) or np.isinf(v):
            return None
        return v / 100.0
    except (ValueError, TypeError):
        return None
