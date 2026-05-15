"""
数据源注册表 + 带 fallback 的统一抓取接口。
"""

from src.data_sources import akshare_source, baostock_source

SOURCE_REGISTRY = {
    "akshare": akshare_source,
    "baostock": baostock_source,
}


def fetch_with_fallback(code, start_date, end_date, adjust,
                        primary="akshare", fallbacks=None,
                        baostock_adjustflag=None):
    """
    依次尝试 primary → fallbacks 获取单只股票数据。

    Args:
        code:       股票代码
        start_date: 'YYYY-MM-DD'
        end_date:   'YYYY-MM-DD'
        adjust:     'raw' | 'qfq'
        primary:    首选数据源名称
        fallbacks:  备选数据源列表，默认 ['baostock']
        baostock_adjustflag: BaoStock adjustflag ('3'=raw, '2'=qfq)

    Returns:
        (DataFrame | None, source_name | None)
    """
    if fallbacks is None:
        fallbacks = ["baostock"]

    sources = [primary] + [s for s in fallbacks if s != primary]

    for src_name in sources:
        src = SOURCE_REGISTRY.get(src_name)
        if src is None:
            continue

        if src_name == "baostock":
            if baostock_adjustflag is None:
                bs_adj = "3" if adjust == "raw" else "2"
            else:
                bs_adj = baostock_adjustflag
            df = src.fetch_daily(code, start_date, end_date, adjustflag=bs_adj)
        else:
            df = src.fetch_daily(code, start_date, end_date, adjust=adjust)

        if df is not None and not df.empty:
            return df, src_name

    return None, None
