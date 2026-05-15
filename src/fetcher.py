"""
Legacy 兼容性包装 — A股数据抓取模块。

本模块保留原有公开 API 不变，确保已有调用方不被破坏。
新代码请使用:
    - update_data.py         → 数据缓存更新编排
    - src/data_store.py      → 缓存读写 / 收益率派生 / 价格提取
    - src/data_sources/      → AKShare / BaoStock 适配器

用法 (保持不变):
    python src/fetcher.py                          # 用默认候选池抓取
    python src/fetcher.py --stocks 000858,002415,002594  # 自定义股票代码
    python src/fetcher.py --output 新数据.xlsx       # 指定输出路径
    python src/fetcher.py --run                     # 抓取后直接运行pipeline
"""

import pandas as pd
import numpy as np
import argparse
import os
import sys
from datetime import datetime, timedelta

STOCK_DB = {
    "000858": "WLY",    # 五粮液
    "002032": "SUPOR",  # 苏泊尔
    "002415": "HIK",    # 海康威视
    "000001": "PAB",    # 平安银行
    "002594": "BYD",    # 比亚迪
    "000002": "VANKE",  # 万科A
    "002821": "KLY",    # 凯莱英
    "002407": "DFD",    # 多氟多
    "300750": "CATL",   # 宁德时代
    "600519": "MT",     # 贵州茅台
    "000333": "MIDEA",  # 美的集团
    "601318": "PINGAN", # 中国平安
    "600036": "CMB",    # 招商银行
    "000651": "GREE",   # 格力电器
    "002475": "LUXSHARE", # 立讯精密
    "300059": "EASMONEY", # 东方财富
    "601012": "LONGI",  # 隆基绿能
    "600276": "HENGRUI", # 恒瑞医药
    "600900": "YANGTZE", # 长江电力
    # 低价/传统行业
    "601288": "ABC",    # 农业银行
    "600019": "BG",     # 宝钢股份
    "000725": "BOE",    # 京东方A
    "601818": "CEB",    # 光大银行
    "601668": "CSCEC",  # 中国建筑
    "600050": "CU",     # 中国联通
    "000100": "TCL",    # TCL科技
    "000630": "TLYS",   # 铜陵有色
    # 新增: 能源/材料/交通/金融/科技/消费
    "600028": "SINOPEC",# 中国石化
    "601088": "CSEC",   # 中国神华
    "601857": "PETRO",  # 中国石油
    "601899": "ZIJIN",  # 紫金矿业
    "601919": "COSCO",  # 中远海控
    "601816": "HSRAIL", # 京沪高铁
    "600030": "CITICS", # 中信证券
    "601166": "CIB",    # 兴业银行
    "002714": "MUYUAN", # 牧原股份
    "002230": "IFLYTEK",# 科大讯飞
    "600809": "FJ",     # 山西汾酒
    "000568": "LZJ",    # 泸州老窖
    "002371": "NAURA",  # 北方华创
    "688981": "SMIC",   # 中芯国际
    "601888": "CTRIP",  # 中国中免
    "002352": "SFEX",   # 顺丰控股
    "300760": "MINDRAY",# 迈瑞医疗
}

TICKER_TO_CODE = {v: k for k, v in STOCK_DB.items()}
CODE_TO_NAME = {
    "000858": "五粮液", "002032": "苏泊尔", "002415": "海康威视",
    "000001": "平安银行", "002594": "比亚迪", "000002": "万科A",
    "002821": "凯莱英", "002407": "多氟多", "300750": "宁德时代",
    "600519": "贵州茅台", "000333": "美的集团", "601318": "中国平安",
    "600036": "招商银行", "000651": "格力电器", "002475": "立讯精密",
    "300059": "东方财富", "601012": "隆基绿能", "600276": "恒瑞医药",
    "600900": "长江电力",
    "601288": "农业银行", "600019": "宝钢股份", "000725": "京东方A",
    "601818": "光大银行", "601668": "中国建筑", "600050": "中国联通",
    "000100": "TCL科技", "000630": "铜陵有色",
    "600028": "中国石化", "601088": "中国神华", "601857": "中国石油",
    "601899": "紫金矿业", "601919": "中远海控", "601816": "京沪高铁",
    "600030": "中信证券", "601166": "兴业银行", "002714": "牧原股份",
    "002230": "科大讯飞", "600809": "山西汾酒", "000568": "泸州老窖",
    "002371": "北方华创", "688981": "中芯国际", "601888": "中国中免",
    "002352": "顺丰控股",
    "300760": "迈瑞医疗",
}


def fetch_daily(codes, months=60):
    """Fetch daily OHLCV data via akshare (East Money API).

    Returns dict: code -> DataFrame with all columns from akshare:
        [日期, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率]
    """
    import akshare as ak

    start_date = (datetime.now() - timedelta(days=months * 31)).strftime("%Y%m%d")
    end_date = datetime.now().strftime("%Y%m%d")

    print(f"抓取 {len(codes)} 只股票 {start_date} ~ {end_date} 的日线数据...")
    results = {}
    for code in codes:
        try:
            df = ak.stock_zh_a_hist(symbol=code, period="daily",
                                    start_date=start_date, end_date=end_date,
                                    adjust="qfq")  # 前复权
            if df is None or df.empty:
                print(f"  {code} {CODE_TO_NAME.get(code, '?')}: 无数据")
                continue
            df["日期"] = pd.to_datetime(df["日期"])
            df = df.sort_values("日期")
            results[code] = df.copy()  # 保留全部 OHLCV 列
            print(f"  {code} {CODE_TO_NAME.get(code, '?')}: {len(df)} 条")
        except Exception as e:
            print(f"  {code} {CODE_TO_NAME.get(code, '?')}: 抓取失败 — {e}")
    return results


def to_daily_returns(daily_data):
    """Convert daily close prices to daily return rates.

    For each stock: return[t] = close[t] / close[t-1] - 1
    All stocks aligned by common trading dates.
    """
    # Build per-stock return series keyed by date
    stock_series = {}
    for code, df in daily_data.items():
        df = df.copy()
        df = df.sort_values("日期")
        df["ret"] = df["收盘"].pct_change()  # close[t]/close[t-1] - 1
        df = df.dropna(subset=["ret"])
        s = df.set_index("日期")["ret"]
        stock_series[code] = s

    # Find common date range
    all_dates = sorted(set.union(*(set(s.index) for s in stock_series.values())))
    if not all_dates:
        return pd.DataFrame(), [], []

    codes = list(daily_data.keys())

    data = {}
    for d in all_dates:
        row = {}
        for code in codes:
            s = stock_series.get(code)
            row[code] = float(s.loc[d]) if s is not None and d in s.index else np.nan
        data[str(d.date())] = row

    return pd.DataFrame(data).T, all_dates, codes


def to_monthly_ratios(daily_data):
    """Convert daily close prices to monthly return ratios.

    For each month, ratio = 月末收盘价 / 月初收盘价
    (using first and last trading day of each calendar month)

    Kept for backward compatibility.
    """
    monthly_rows = {}
    for code, df in daily_data.items():
        df = df.copy()
        df["ym"] = df["日期"].dt.to_period("M")
        for month, grp in df.groupby("ym"):
            grp_sorted = grp.sort_values("日期")
            first_close = grp_sorted["收盘"].iloc[0]
            last_close = grp_sorted["收盘"].iloc[-1]
            ratio = last_close / first_close
            monthly_rows.setdefault(month, {})[code] = ratio

    months = sorted(monthly_rows.keys())
    codes = list(daily_data.keys())

    data = {}
    for month in months:
        row = {}
        for code in codes:
            row[code] = monthly_rows[month].get(code, np.nan)
        data[str(month)] = row

    return pd.DataFrame(data).T, months, codes


def extract_latest_prices(daily_data):
    """Extract latest closing price per stock from daily OHLCV data.

    Returns dict: code -> float (latest adjusted close price)
    """
    prices = {}
    for code, df in daily_data.items():
        prices[code] = float(df["收盘"].iloc[-1])
    return prices


def write_ohlcv_cache(daily_data, output_path):
    """Save full OHLCV data as CSV cache.

    写入列: date, code, ticker, name, open, high, low, close,
            volume, amount, pct_change

    pct_change 从 akshare 的百分数(0.43=0.43%)转为小数(0.0043)。

    Args:
        daily_data: dict[code] -> DataFrame (all akshare columns)
        output_path: path to CSV file
    """
    rows = []
    col_open = _find_ohlcv_col(daily_data, ["开盘", "open"])
    col_close = _find_ohlcv_col(daily_data, ["收盘", "close"])
    col_high = _find_ohlcv_col(daily_data, ["最高", "high"])
    col_low = _find_ohlcv_col(daily_data, ["最低", "low"])
    col_volume = _find_ohlcv_col(daily_data, ["成交量", "volume"])
    col_amount = _find_ohlcv_col(daily_data, ["成交额", "amount"])
    col_pct = _find_ohlcv_col(daily_data, ["涨跌幅", "pct_change", "pct_chg"])

    for code, df in daily_data.items():
        ticker = STOCK_DB.get(code, code)
        name = CODE_TO_NAME.get(code, "")
        for _, row in df.iterrows():
            date_str = str(row["日期"])[:10]
            open_v = _safe_float(row.get(col_open)) if col_open else None
            high_v = _safe_float(row.get(col_high)) if col_high else None
            low_v = _safe_float(row.get(col_low)) if col_low else None
            close_v = _safe_float(row.get(col_close)) if col_close else None
            volume_v = _safe_float(row.get(col_volume)) if col_volume else None
            amount_v = _safe_float(row.get(col_amount)) if col_amount else None
            pct_raw = _safe_float(row.get(col_pct)) if col_pct else None

            # Normalize pct_change: if value > 1, it's percentage (0.43 = 0.43%) → /100
            pct_v = None
            if pct_raw is not None:
                if abs(pct_raw) > 1:
                    pct_v = pct_raw / 100.0
                else:
                    pct_v = pct_raw

            rows.append({
                "date": date_str, "code": code, "ticker": ticker, "name": name,
                "open": open_v, "high": high_v, "low": low_v, "close": close_v,
                "volume": volume_v, "amount": amount_v, "pct_change": pct_v,
            })

    df_out = pd.DataFrame(rows)
    df_out.to_csv(output_path, index=False, encoding="utf-8")
    print(f"已写入 OHLCV 缓存: {output_path} ({len(df_out)} 行 × {len(df_out.columns)} 列)")


def load_ohlcv_cache(cache_path):
    """Load OHLCV CSV cache.

    Returns:
        dict[code] -> DataFrame indexed by date with columns
            [ticker, name, open, high, low, close, volume, amount, pct_change]
        or None if file missing or unreadable.
    """
    if not os.path.exists(cache_path):
        return None
    try:
        df = pd.read_csv(cache_path, encoding="utf-8")
        if df.empty:
            return None
        df["date"] = pd.to_datetime(df["date"])
        result = {}
        for code, grp in df.groupby("code"):
            g = grp.set_index("date").sort_index()
            result[str(code)] = g
        return result
    except Exception as e:
        print(f"  警告: OHLCV 缓存加载失败 — {e}")
        return None


def _find_ohlcv_col(daily_data, candidates):
    """Find first existing column name across all DataFrames in daily_data."""
    for df in daily_data.values():
        for c in candidates:
            if c in df.columns:
                return c
    return None


def _safe_float(val):
    """Convert value to float, return None if NaN/inf."""
    try:
        v = float(val)
        if np.isnan(v) or np.isinf(v):
            return None
        return v
    except (ValueError, TypeError):
        return None


def write_prices_json(prices, output_dir):
    """Write latest stock prices as JSON, keyed by A-share code."""
    import json
    path = os.path.join(output_dir, "prices.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(prices, f, ensure_ascii=False, indent=2)
    print(f"已写入价格数据: {path}")


def write_excel(returns_df, dates_or_months, codes, output_path, mode="daily"):
    """Write return data to Excel in pipeline-compatible format.

    Args:
        returns_df: DataFrame (n_periods × n_stocks) of returns (daily or monthly ratios)
        dates_or_months: list of date labels
        codes: list of stock codes
        output_path: Excel file path
        mode: "daily" for daily returns, "monthly" for monthly ratios
    """
    name_map = {c: CODE_TO_NAME.get(c, c) for c in codes}

    if mode == "daily":
        header_label = "股票日收益率数据"
    else:
        header_label = "股票收益倍数数据（月末复权价值/月初复权价值）"

    header_row1 = [header_label] + [""] * len(codes)
    header_row2 = ["日期"] + [name_map[c] for c in codes]

    rows = []
    for idx in returns_df.index:
        label = str(idx)[:10]  # YYYY-MM-DD
        row = [label]
        for code in codes:
            val = returns_df.loc[idx, code]
            row.append(round(float(val), 6) if not pd.isna(val) else "")
        rows.append(row)

    # 截断过长数据
    max_rows = 3000
    if len(rows) > max_rows:
        rows = rows[-max_rows:]
        print(f"  数据超过 {max_rows} 行, 截取最近 {max_rows} 行")

    df_out = pd.DataFrame([header_row1, header_row2] + rows)

    sheet_name = "股票日收益率" if mode == "daily" else "股票收益倍数"
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        df_out.to_excel(writer, sheet_name=sheet_name, index=False, header=False)

    print(f"已写入: {output_path}  ({len(rows)} 个交易日 × {len(codes)} 只股票)")


def main():
    parser = argparse.ArgumentParser(description="A股月度收益倍数数据抓取")
    parser.add_argument("--stocks", default="",
                        help="股票代码，逗号分隔 (默认: 使用内置8只)")
    parser.add_argument("--output", default="",
                        help="输出Excel路径")
    parser.add_argument("--months", type=int, default=60,
                        help="抓取月数 (默认60，即5年日线数据)")
    parser.add_argument("--run", action="store_true",
                        help="抓取后直接运行pipeline")
    args = parser.parse_args()

    if args.stocks:
        codes = [s.strip() for s in args.stocks.split(",")]
    else:
        codes = list(STOCK_DB.keys())

    if not args.output:
        args.output = "fetched_data.xlsx"

    daily = fetch_daily(codes, args.months)
    if len(daily) < 2:
        sys.exit("错误: 至少需要2只股票的数据")

    monthly_df, months, codes_found = to_monthly_ratios(daily)
    if len(months) < 24:
        sys.exit(f"错误: 月度数据不足 ({len(months)} 个月)，至少需要24个月（2年）")

    tickers_found = [STOCK_DB.get(c, c) for c in codes_found]
    print(f"股票: {', '.join(tickers_found)}")
    print(f"月度区间: {months[0]} ~ {months[-1]} ({len(months)} 个月)")

    output_path = os.path.join(os.getcwd(), args.output)
    write_excel(monthly_df, months, codes_found, output_path)

    prices = extract_latest_prices(daily)
    write_prices_json(prices, os.getcwd())

    if args.run:
        print("\n运行pipeline...")
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, script_dir)
        from pipeline import DEFAULT_DATA
        import subprocess
        subprocess.run([sys.executable, os.path.join(script_dir, "pipeline.py"),
                        "--data", output_path])


if __name__ == "__main__":
    main()
