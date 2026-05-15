"""
日期格式转换工具。

内部统一使用 YYYY-MM-DD 字符串。
调用 AKShare API 时转为 YYYYMMDD，调用 BaoStock 时透传 YYYY-MM-DD。
"""

from datetime import datetime, timedelta


def normalize_date(d) -> str:
    """任意格式 → 'YYYY-MM-DD' 字符串."""
    if d is None:
        return None
    if isinstance(d, str):
        d = d.strip()
        if len(d) == 8 and d.isdigit():
            return f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        if len(d) == 10 and d[4] == "-" and d[7] == "-":
            return d
        try:
            dt = datetime.fromisoformat(d)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            return d
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if hasattr(d, "strftime"):
        return d.strftime("%Y-%m-%d")
    return str(d)


def to_akshare_date(date_str: str) -> str:
    """'YYYY-MM-DD' → 'YYYYMMDD' (AKShare API 格式)."""
    d = normalize_date(date_str)
    return d.replace("-", "")


def to_baostock_date(date_str: str) -> str:
    """'YYYY-MM-DD' → 'YYYY-MM-DD' (BaoStock 透传，仅做校验)."""
    d = normalize_date(date_str)
    return d


def next_calendar_day(date_str: str) -> str:
    """'YYYY-MM-DD' + 1 天 → 'YYYY-MM-DD'."""
    d = normalize_date(date_str)
    dt = datetime.strptime(d, "%Y-%m-%d")
    return (dt + timedelta(days=1)).strftime("%Y-%m-%d")


def days_before(date_str: str, days: int) -> str:
    """'YYYY-MM-DD' - N 天 → 'YYYY-MM-DD'."""
    d = normalize_date(date_str)
    dt = datetime.strptime(d, "%Y-%m-%d")
    return (dt - timedelta(days=days)).strftime("%Y-%m-%d")


def today_str() -> str:
    """返回今天日期 'YYYY-MM-DD'."""
    return datetime.now().strftime("%Y-%m-%d")
