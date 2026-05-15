"""
数据缓存更新 CLI + 核心编排。

用法:
    python update_data.py                           # 增量更新
    python update_data.py --full                    # 全量强制刷新
    python update_data.py --stocks 000858,002415    # 指定股票
    python update_data.py --config my_config.yaml   # 自定义配置
    python update_data.py --dry-run                 # 仅检查，不写入

数据流:
    网络 → raw cache → latest_prices.json / prices.json
    网络 → qfq cache → fetched_data.xlsx / fetched_ohlcv.csv

核心原则:
    - raw cache: 不复权真实价格 → 下单金额 / 一手成本
    - qfq cache: 前复权价格 → 收益率矩阵 / 因子计算 / 回测
    - 本地缓存优先，网络仅增量
    - AKShare 主源，BaoStock fallback
"""

import os
import sys
import time
import argparse
import yaml
import numpy as np
import pandas as pd
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from src.date_utils import normalize_date, next_calendar_day, today_str, days_before
from src.data_store import (
    load_cache, save_cache,
    get_last_dates,
    merge_raw_cache, merge_qfq_cache,
    build_daily_returns_from_cache,
    extract_latest_raw_prices,
    build_ohlcv_export,
    write_latest_prices_json,
    write_fetched_excel,
)
from src.data_quality import (
    generate_report,
    generate_failed_fetch_csv,
    make_failed_record,
)

DEFAULT_CONFIG = os.path.join(SCRIPT_DIR, "holdings.yaml")
FULL_REFRESH_MARKER = os.path.join(
    SCRIPT_DIR, "data", "normalized", ".last_qfq_full_refresh")


# ═══════════════════════════════════════════════════════════════
# 主入口
# ═══════════════════════════════════════════════════════════════

def update_all(config_path=DEFAULT_CONFIG, codes=None, full_refresh=False,
               months=60, dry_run=False):
    """更新 raw/qfq 缓存，生成派生文件和质量报告。

    Args:
        config_path:  holdings.yaml 路径
        codes:        股票代码列表 (None=从 config 读取)
        full_refresh: True=忽略缓存全量重新获取
        months:       首次获取的历史月数
        dry_run:      仅检查，不写入

    Returns:
        dict with keys: data_path, prices_dict, daily_data, raw_cache_path, qfq_cache_path
    """
    # 1. 加载配置
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    data_cfg = config.get("data_fetch", {})
    primary = data_cfg.get("primary_source", "akshare")
    fallbacks = data_cfg.get("fallback_sources", ["baostock"])
    max_retries = data_cfg.get("max_retries", 3)
    retry_delay = data_cfg.get("retry_delay_seconds", 2)
    req_sleep = data_cfg.get("request_sleep_seconds", 1)
    batch_size = data_cfg.get("batch_size", 20)
    batch_sleep = data_cfg.get("batch_sleep_seconds", 10)
    refresh_qfq_days = data_cfg.get("refresh_qfq_days", 120)
    monthly_full = data_cfg.get("monthly_full_refresh_qfq", True)
    bs_cfg = data_cfg.get("baostock", {})
    bs_enabled = bs_cfg.get("enabled", True)
    bs_raw_adj = bs_cfg.get("raw_adjustflag", "3")
    bs_qfq_adj = bs_cfg.get("qfq_adjustflag", "2")

    paths = data_cfg.get("paths", {})
    raw_cache_path = os.path.join(SCRIPT_DIR, paths.get(
        "raw_cache", "data/normalized/daily_ohlcv_raw.csv"))
    qfq_cache_path = os.path.join(SCRIPT_DIR, paths.get(
        "qfq_cache", "data/normalized/daily_ohlcv_qfq.csv"))
    latest_prices_path = os.path.join(SCRIPT_DIR, paths.get(
        "latest_prices", "data/normalized/latest_prices.json"))
    prices_json_path = os.path.join(SCRIPT_DIR, "prices.json")
    fetched_data_path = os.path.join(SCRIPT_DIR, "fetched_data.xlsx")
    fetched_ohlcv_path = os.path.join(SCRIPT_DIR, "fetched_ohlcv.csv")

    if not bs_enabled and "baostock" in fallbacks:
        fallbacks.remove("baostock")

    # 2. 解析股票代码
    if codes is None:
        codes = _resolve_codes_from_config(config)
    if not codes:
        print("错误: 无股票代码可处理")
        sys.exit(1)

    today = today_str()
    failed_records = []

    print("=" * 56)
    print("  Data Cache Layer — 数据更新")
    print(f"  股票: {len(codes)} 只 | 主源: {primary}"
          f" | fallback: {fallbacks if fallbacks else '无'}")
    print(f"  模式: {'全量刷新' if full_refresh else '增量更新'}")
    if dry_run:
        print("  *** DRY RUN 模式 (不写入) ***")
    print("=" * 56)

    # 3. BaoStock login (仅当 baoStock 在 fallback 列表中)
    bs_logged_in = False
    if "baostock" in fallbacks:
        from src.data_sources.baostock_source import login as bs_login, logout as bs_logout
        bs_logged_in = bs_login()
        if bs_logged_in:
            print("  BaoStock: 已登录")
        else:
            print("  BaoStock: 登录失败，仅使用 AKShare")

    try:
        # 4. 更新 raw 缓存
        print("\n── 更新 raw 缓存 (不复权真实价格) ──")
        raw_df = _update_cache(
            cache_path=raw_cache_path,
            codes=codes,
            adjust="raw",
            primary=primary,
            fallbacks=fallbacks,
            baostock_adjustflag=bs_raw_adj,
            full_refresh=full_refresh,
            months=months,
            today=today,
            max_retries=max_retries,
            retry_delay=retry_delay,
            req_sleep=req_sleep,
            batch_size=batch_size,
            batch_sleep=batch_sleep,
            dry_run=dry_run,
            merge_fn=merge_raw_cache,
            failed_records=failed_records,
            # raw doesn't need refresh window
            refresh_days=0,
            monthly_full_refresh=False,
        )

        # 5. 更新 qfq 缓存
        print("\n── 更新 qfq 缓存 (前复权价格) ──")
        qfq_full = full_refresh
        if not qfq_full and monthly_full:
            if _should_monthly_full_refresh():
                qfq_full = True
                print(f"  触发月度 qfq 全量刷新")
            else:
                print(f"  本月已做 qfq 全量刷新，增量更新 (刷新窗口={refresh_qfq_days}天)")

        qfq_df = _update_cache(
            cache_path=qfq_cache_path,
            codes=codes,
            adjust="qfq",
            primary=primary,
            fallbacks=fallbacks,
            baostock_adjustflag=bs_qfq_adj,
            full_refresh=qfq_full,
            months=months,
            today=today,
            max_retries=max_retries,
            retry_delay=retry_delay,
            req_sleep=req_sleep,
            batch_size=batch_size,
            batch_sleep=batch_sleep,
            dry_run=dry_run,
            merge_fn=merge_qfq_cache,
            failed_records=failed_records,
            refresh_days=refresh_qfq_days,
            monthly_full_refresh=False,  # already handled above
        )

        if qfq_full:
            _write_full_refresh_timestamp()

        # 6. 加载最终缓存 (dry-run 后 reload)
        raw_df = load_cache(raw_cache_path)
        qfq_df = load_cache(qfq_cache_path)

        if raw_df is None and qfq_df is None:
            print("\n错误: raw 和 qfq 缓存均为空，无本地数据可用")
            sys.exit(1)

        # 7. 提取最新价格 (必须从 raw cache)
        print("\n── 生成派生文件 ──")
        if raw_df is not None and not raw_df.empty:
            raw_prices = extract_latest_raw_prices(raw_df)
            if not dry_run:
                write_latest_prices_json(raw_prices, latest_prices_path)
                write_latest_prices_json(raw_prices, prices_json_path)
            print(f"  prices.json / latest_prices.json: "
                  f"来自 raw cache ({len(raw_prices)} 只股票)")
        else:
            raw_prices = {}
            print("  警告: raw cache 为空，无法生成真实价格文件")

        # 8. 生成 fetched_data.xlsx (从 qfq cache)
        if qfq_df is not None and not qfq_df.empty:
            returns_df, dates_list, codes_found = build_daily_returns_from_cache(
                qfq_df, codes)
            if not returns_df.empty:
                if not dry_run:
                    write_fetched_excel(returns_df, dates_list, codes_found,
                                        fetched_data_path, mode="daily")
                print(f"  fetched_data.xlsx: 来自 qfq cache "
                      f"({len(dates_list)}天 × {len(codes_found)}只)")
            else:
                print("  警告: 无法从 qfq cache 生成收益率矩阵 (收益数据为空)")

            # 9. 生成 fetched_ohlcv.csv (从 qfq cache, 含 adjust_type=qfq)
            if not dry_run:
                build_ohlcv_export(qfq_df, fetched_ohlcv_path)
        else:
            print("  警告: qfq cache 为空，无法生成 fetched_data.xlsx / fetched_ohlcv.csv")

        # 10. 生成数据质量报告
        print("\n── 数据质量报告 ──")
        if not dry_run:
            report_df = generate_report(raw_df, qfq_df, codes, data_cfg)
            output_dir = os.path.join(SCRIPT_DIR, "output")
            os.makedirs(output_dir, exist_ok=True)
            report_path = os.path.join(output_dir, "data_quality_report.csv")
            report_df.to_csv(report_path, index=False, encoding="utf-8")
            print(f"  已写入: {report_path} ({len(report_df)} 条记录)")

            if failed_records:
                failed_path = os.path.join(output_dir, "failed_fetch.csv")
                generate_failed_fetch_csv(failed_records, failed_path)
            else:
                print("  所有股票获取成功，无失败记录")

        # 11. 构建 legacy daily_data (从 raw cache)
        if raw_df is not None and not raw_df.empty:
            daily_data = _build_legacy_daily_data(raw_df, codes)
        else:
            daily_data = None

        print("\n  数据更新完成.")

        return {
            "data_path": fetched_data_path,
            "prices_dict": raw_prices,
            "daily_data": daily_data,
            "raw_cache_path": raw_cache_path,
            "qfq_cache_path": qfq_cache_path,
        }

    finally:
        # 保证 BaoStock logout
        if bs_logged_in:
            from src.data_sources.baostock_source import logout as bs_logout
            bs_logout()
            print("  BaoStock: 已登出")


# ═══════════════════════════════════════════════════════════════
# 缓存更新核心逻辑
# ═══════════════════════════════════════════════════════════════

def _update_cache(cache_path, codes, adjust, primary, fallbacks,
                  baostock_adjustflag, full_refresh, months, today,
                  max_retries, retry_delay, req_sleep, batch_size, batch_sleep,
                  dry_run, merge_fn, failed_records, refresh_days,
                  monthly_full_refresh):
    """更新单个缓存文件 (raw 或 qfq)。

    Args:
        merge_fn: merge_raw_cache (raw) 或 merge_qfq_cache (qfq)
        refresh_days: qfq 刷新窗口日历天数 (raw = 0)
    """
    old_df = load_cache(cache_path)
    old_last_dates = get_last_dates(old_df, codes)

    all_new_data = []
    n_success = 0
    n_fallback = 0
    n_cached = 0
    n_failed = 0

    for batch_idx in range(0, len(codes), batch_size):
        batch_codes = codes[batch_idx:batch_idx + batch_size]
        if batch_idx > 0:
            print(f"  批次休眠 {batch_sleep}s...")
            time.sleep(batch_sleep)

        for code in batch_codes:
            last_date = old_last_dates.get(code)

            # 确定抓取起始日
            if full_refresh or last_date is None:
                start_date = _default_start_date(months, today)
            else:
                start_date = next_calendar_day(last_date)

            # qfq 刷新窗口: 起始日再往前推 refresh_days
            if adjust == "qfq" and refresh_days > 0 and not full_refresh:
                window_start = days_before(today, refresh_days)
                if start_date > window_start:
                    start_date = window_start

            # 如果起始日已到今天之后，不需要更新
            if start_date >= today:
                continue

            # 带 fallback 抓取
            df, src_name = _fetch_with_retry(
                code, start_date, today, adjust,
                primary, fallbacks, baostock_adjustflag,
                max_retries, retry_delay, req_sleep,
            )

            if df is not None and not df.empty:
                all_new_data.append(df)
                if src_name == primary:
                    n_success += 1
                else:
                    n_fallback += 1
                    ticker = _get_ticker(code)
                    print(f"    {code} {ticker}: {primary} 失败, "
                          f"fallback {src_name} 成功")
            elif old_last_dates.get(code) is not None:
                n_cached += 1
                failed_records.append(make_failed_record(
                    code=code, adjust_type=adjust,
                    primary=primary, fallbacks=fallbacks,
                    success_source="",
                    used_old_cache=True,
                    error_type="AllSourcesFailed",
                    error_message="所有数据源均失败，使用旧缓存",
                    retry_count=max_retries,
                ))
            else:
                n_failed += 1
                failed_records.append(make_failed_record(
                    code=code, adjust_type=adjust,
                    primary=primary, fallbacks=fallbacks,
                    success_source="",
                    used_old_cache=False,
                    error_type="AllSourcesFailedNoCache",
                    error_message="所有数据源均失败，且无本地缓存",
                    retry_count=max_retries,
                ))

    print(f"  成功: {n_success} (主源) + {n_fallback} (fallback)  |  "
          f"使用旧缓存: {n_cached}  |  失败: {n_failed}")

    if not all_new_data and old_df is not None:
        return old_df

    if not all_new_data:
        return None

    new_df = pd.concat(all_new_data, ignore_index=True)

    if dry_run:
        print(f"  [dry-run] 新数据: {len(new_df)} 行，跳过写入")
        return new_df

    if old_df is not None:
        if adjust == "qfq":
            refresh_start = days_before(today, refresh_days) if refresh_days > 0 else "2000-01-01"
            merged = merge_fn(old_df, new_df, refresh_start)
        else:
            merged = merge_fn(old_df, new_df)
    else:
        merged = new_df

    save_cache(merged, cache_path)
    return merged


def _fetch_with_retry(code, start_date, end_date, adjust,
                      primary, fallbacks, baostock_adjustflag,
                      max_retries, retry_delay, req_sleep):
    """带重试的单股票抓取。"""
    from src.data_sources import fetch_with_fallback

    time.sleep(req_sleep)

    for attempt in range(max_retries):
        df, src_name = fetch_with_fallback(
            code, start_date, end_date, adjust,
            primary=primary, fallbacks=fallbacks,
            baostock_adjustflag=baostock_adjustflag,
        )
        if df is not None and not df.empty:
            return df, src_name

        if attempt < max_retries - 1:
            time.sleep(retry_delay)

    return None, None


# ═══════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════

def _resolve_codes_from_config(config):
    """从 holdings.yaml 解析股票代码列表。"""
    from src.fetcher import STOCK_DB, TICKER_TO_CODE

    candidates = config.get("candidates", [])
    if not candidates:
        candidates = list(STOCK_DB.keys())[:10]

    codes = []
    for c in candidates:
        if c in TICKER_TO_CODE:
            codes.append(TICKER_TO_CODE[c])
        elif c in STOCK_DB:
            codes.append(c)
    return codes


def _default_start_date(months, today):
    """默认最早起始日 (N 个月前)。"""
    from datetime import timedelta
    dt = datetime.strptime(today, "%Y-%m-%d")
    start = dt - timedelta(days=int(months) * 31)
    return start.strftime("%Y-%m-%d")


def _get_ticker(code):
    from src.fetcher import STOCK_DB
    return STOCK_DB.get(code, code)


def _should_monthly_full_refresh():
    """检查本月是否已做 qfq 全量刷新。"""
    if not os.path.exists(FULL_REFRESH_MARKER):
        return True
    try:
        with open(FULL_REFRESH_MARKER, "r") as f:
            last_month = f.read().strip()
        current_month = datetime.now().strftime("%Y-%m")
        return last_month != current_month
    except Exception:
        return True


def _write_full_refresh_timestamp():
    """写入本月 qfq 全量刷新标记。"""
    os.makedirs(os.path.dirname(FULL_REFRESH_MARKER), exist_ok=True)
    with open(FULL_REFRESH_MARKER, "w") as f:
        f.write(datetime.now().strftime("%Y-%m"))


def _build_legacy_daily_data(raw_df, codes):
    """从 raw 缓存构建 legacy daily_data 格式。"""
    from src.data_store import cache_to_legacy_daily_data
    return cache_to_legacy_daily_data(raw_df, codes)


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="数据缓存更新")
    parser.add_argument("--full", action="store_true", help="全量强制刷新")
    parser.add_argument("--stocks", default="", help="股票代码，逗号分隔")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="YAML配置文件路径")
    parser.add_argument("--months", type=int, default=60, help="首次获取历史月数")
    parser.add_argument("--dry-run", action="store_true", help="仅检查不写入")
    args = parser.parse_args()

    codes = None
    if args.stocks:
        codes = [s.strip() for s in args.stocks.split(",") if s.strip()]

    update_all(
        config_path=args.config,
        codes=codes,
        full_refresh=args.full,
        months=args.months,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
