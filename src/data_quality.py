"""
数据质量报告生成。

输出:
    output/data_quality_report.csv  — 每只股票的数据质量指标
    output/failed_fetch.csv         — 网络失败的股票详细记录
"""

import os
import pandas as pd
import numpy as np
from datetime import datetime


def generate_report(raw_df, qfq_df, codes, config):
    """生成 data_quality_report.csv。

    Args:
        raw_df:  raw 缓存 DataFrame (可为 None)
        qfq_df:  qfq 缓存 DataFrame (可为 None)
        codes:   股票代码列表
        config:  data_fetch 配置

    Returns:
        pd.DataFrame (可直接写 CSV)
    """
    min_valid_days = config.get("min_valid_days", 250)

    rows = []
    for code in codes:
        row = _check_stock(code, raw_df, qfq_df, min_valid_days)
        rows.append(row)

    df = pd.DataFrame(rows)
    return df


def _check_stock(code, raw_df, qfq_df, min_valid_days):
    """检查单只股票的数据质量。"""
    import src.fetcher as _fetcher
    ticker = _fetcher.STOCK_DB.get(code, code)
    name = _fetcher.CODE_TO_NAME.get(code, "")

    result = {
        "code": code,
        "ticker": ticker,
        "name": name,
    }

    for label, cache_df in [("raw", raw_df), ("qfq", qfq_df)]:
        prefix = f"{label}_"
        if cache_df is None or cache_df.empty:
            result[f"{prefix}start_date"] = None
            result[f"{prefix}end_date"] = None
            result[f"{prefix}days"] = 0
            result[f"{prefix}missing_pct"] = 1.0
            result[f"{prefix}sources"] = ""
            continue

        code_rows = cache_df[cache_df["code"] == code]
        if code_rows.empty:
            result[f"{prefix}start_date"] = None
            result[f"{prefix}end_date"] = None
            result[f"{prefix}days"] = 0
            result[f"{prefix}missing_pct"] = 1.0
            result[f"{prefix}sources"] = ""
            continue

        dates = pd.to_datetime(code_rows["date"])
        result[f"{prefix}start_date"] = dates.min().strftime("%Y-%m-%d")
        result[f"{prefix}end_date"] = dates.max().strftime("%Y-%m-%d")
        result[f"{prefix}days"] = len(dates)

        # missing_pct: close 为 NaN 的比例
        close_null = code_rows["close"].isna().sum()
        result[f"{prefix}missing_pct"] = round(close_null / len(code_rows), 4) if len(code_rows) > 0 else 1.0

        # sources: 数据来源列表
        sources = code_rows["source"].dropna().unique()
        result[f"{prefix}sources"] = ",".join(sorted(sources))

    # staleness
    raw_end = result.get("raw_end_date")
    if raw_end:
        age = (datetime.now() - pd.to_datetime(raw_end)).days
        result["stale_days"] = age
        result["is_stale"] = age > 7
    else:
        result["stale_days"] = None
        result["is_stale"] = True

    # warnings
    warnings = []
    raw_days = result.get("raw_days", 0)
    qfq_days = result.get("qfq_days", 0)
    if raw_days < min_valid_days:
        warnings.append(f"raw不足({raw_days}<{min_valid_days})")
    if qfq_days < min_valid_days:
        warnings.append(f"qfq不足({qfq_days}<{min_valid_days})")
    if result.get("is_stale"):
        warnings.append(f"数据过期({result.get('stale_days', '?')}天)")

    # pct_change 异常检查 (如果有 > 1 的值说明单位可能没转换)
    for label, cache_df in [("raw", raw_df), ("qfq", qfq_df)]:
        if cache_df is not None and not cache_df.empty:
            code_rows = cache_df[cache_df["code"] == code]
            pct = code_rows["pct_change"].dropna()
            if len(pct) > 0:
                pct_max = pct.abs().max()
                if pct_max > 0.5:
                    warnings.append(f"{label} pct_change异常(max={pct_max:.4f})")
                result[f"pct_change_mean"] = round(float(pct.mean()), 6)
                result[f"pct_change_std"] = round(float(pct.std()), 6)

    # 停牌统计
    for label, cache_df in [("raw", raw_df), ("qfq", qfq_df)]:
        if cache_df is not None and not cache_df.empty:
            code_rows = cache_df[cache_df["code"] == code]
            if "tradestatus" in code_rows.columns:
                suspended = (code_rows["tradestatus"] == 0).sum()
                result[f"{label}suspended_days"] = int(suspended)

    result["warnings"] = "; ".join(warnings) if warnings else ""

    return result


def generate_failed_fetch_csv(failed_records, output_path):
    """写入 failed_fetch.csv。

    无论是否有失败记录都写入，避免旧残留误导。
    空记录时写入仅表头的 CSV。

    Args:
        failed_records: list of dict, 每条包含:
            code, ticker, name, adjust_type,
            primary_source, fallback_sources, success_source,
            used_old_cache, error_type, error_message,
            retry_count, timestamp
        output_path: CSV 输出路径
    """
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    columns = [
        "code", "ticker", "name", "adjust_type",
        "primary_source", "fallback_sources", "success_source",
        "used_old_cache", "error_type", "error_message",
        "retry_count", "timestamp",
    ]

    if not failed_records:
        # 写入仅表头的空文件，覆盖旧残留
        pd.DataFrame(columns=columns).to_csv(output_path, index=False, encoding="utf-8")
        print("  没有获取失败的记录 (已清空旧残留)")
        return

    df = pd.DataFrame(failed_records)
    available = [c for c in columns if c in df.columns]
    df[available].to_csv(output_path, index=False, encoding="utf-8")
    print(f"  已写入失败记录: {output_path} ({len(df)} 条)")


def make_failed_record(code, adjust_type, primary, fallbacks,
                       success_source=None, used_old_cache=False,
                       error_type=None, error_message=None,
                       retry_count=0):
    """构造一条失败/成功记录。"""
    import src.fetcher as _fetcher
    return {
        "code": code,
        "ticker": _fetcher.STOCK_DB.get(code, code),
        "name": _fetcher.CODE_TO_NAME.get(code, ""),
        "adjust_type": adjust_type,
        "primary_source": primary,
        "fallback_sources": ",".join(fallbacks) if fallbacks else "",
        "success_source": success_source or "",
        "used_old_cache": used_old_cache,
        "error_type": error_type or "",
        "error_message": error_message or "",
        "retry_count": retry_count,
        "timestamp": datetime.now().isoformat(),
    }
