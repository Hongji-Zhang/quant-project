import pandas as pd
import numpy as np
import json
import os

from src.covariance import ledoit_wolf

NAME_TO_TICKER = {
    "五粮液": "WLY", "苏泊尔": "SUPOR", "海康威视": "HIK",
    "平安银行": "PAB", "比亚迪": "BYD", "万科A": "VANKE",
    "凯莱英": "KLY", "多氟多": "DFD", "宁德时代": "CATL",
    "贵州茅台": "MT", "美的集团": "MIDEA", "中国平安": "PINGAN",
    "招商银行": "CMB", "格力电器": "GREE", "立讯精密": "LUXSHARE",
    "东方财富": "EASMONEY", "隆基绿能": "LONGI", "恒瑞医药": "HENGRUI",
    "长江电力": "YANGTZE",
    "农业银行": "ABC", "宝钢股份": "BG", "京东方A": "BOE",
    "光大银行": "CEB", "中国建筑": "CSCEC", "中国联通": "CU",
    "TCL科技": "TCL", "铜陵有色": "TLYS",
    "中国石化": "SINOPEC", "中国神华": "CSEC", "中国石油": "PETRO",
    "紫金矿业": "ZIJIN", "中远海控": "COSCO", "京沪高铁": "HSRAIL",
    "中信证券": "CITICS", "兴业银行": "CIB", "牧原股份": "MUYUAN",
    "科大讯飞": "IFLYTEK", "山西汾酒": "FJ", "泸州老窖": "LZJ",
    "北方华创": "NAURA", "中芯国际": "SMIC", "中国中免": "CTRIP",
    "顺丰控股": "SFEX",
    "迈瑞医疗": "MINDRAY",
}

def read_latest_prices(prices_path, candidates):
    """Read prices.json and reorder to match candidate ticker order.

    Args:
        prices_path: path to prices.json (code -> price mapping)
        candidates: list of ticker strings in desired order

    Returns:
        (N,) ndarray of prices, or None if file is missing
    """
    if not os.path.exists(prices_path):
        return None

    with open(prices_path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    from src.fetcher import STOCK_DB
    ticker_to_price = {}
    for code, price in raw.items():
        ticker = STOCK_DB.get(code, code)
        ticker_to_price[ticker] = price

    prices = np.array([ticker_to_price.get(t, np.nan) for t in candidates])
    return prices


def peek_data_tickers(excel_path):
    """读取 Excel 列名并解析为 ticker 列表, 不解析数值数据.

    复用 read_data() 的 sheet/header/ticker 解析逻辑,
    确保与 read_data() 产生的 tickers_in_file 一致.
    """
    xls = pd.ExcelFile(excel_path)
    sheet = _find_data_sheet(xls)
    df = pd.read_excel(xls, sheet_name=sheet, header=None, nrows=5)
    data_start_row = _find_header_row(df)
    col_names_raw = df.iloc[data_start_row, 1:].tolist()
    return [_resolve_ticker(c) for c in col_names_raw]


def read_data(excel_path, candidates):
    """Read raw price ratio Excel, return returns matrix, mu, sigma.

    Args:
        excel_path: Path to the Excel file with monthly return ratios.
        candidates: List of ticker strings in desired output order.

    Returns:
        dict with keys: returns (12×N ndarray), mu (N,), sigma (N×N),
                        stock_names (N,), dates (12,)
    """
    xls = pd.ExcelFile(excel_path)
    sheet = _find_data_sheet(xls)
    df = pd.read_excel(xls, sheet_name=sheet, header=None)

    data_start_row = _find_header_row(df)
    col_names_raw = df.iloc[data_start_row, 1:].tolist()
    dates = df.iloc[data_start_row + 1:, 0].tolist()

    tickers_in_file = [_resolve_ticker(c) for c in col_names_raw]
    n_stocks_file = len(tickers_in_file)
    n_periods = len(dates)

    values = np.zeros((n_periods, n_stocks_file))
    for j in range(n_stocks_file):
        col_vals = df.iloc[data_start_row + 1:, j + 1].values
        values[:, j] = pd.to_numeric(col_vals, errors='coerce')
    # Fill NaN (missing trading days / suspended stocks) with 0 return
    values = np.nan_to_num(values, nan=0.0)

    # 日收益格式: 值已是小数收益率 (如 0.005 = 0.5%)
    # 月收益倍数格式: 值 > 0.9 (收盘价比)，需要 returns = ratios - 1.0
    sample_val = float(np.nanmedian(np.abs(values)))
    if sheet == "股票日收益率" or sample_val < 0.5:
        returns = values  # already daily returns
    else:
        returns = values - 1.0  # convert ratios to returns
    mu, sigma = _compute_mu_sigma(returns)

    idx_map = _build_index_map(tickers_in_file, candidates)
    reorder = [idx_map[t] for t in candidates]

    return {
        "returns": returns[:, reorder],
        "mu": mu[reorder],
        "sigma": sigma[np.ix_(reorder, reorder)],
        "stock_names": [tickers_in_file[i] for i in reorder],
        "dates": dates,
    }

def _find_data_sheet(xls):
    for s in xls.sheet_names:
        if s in ("股票日收益率", "股票收益倍数", "Sheet1"):
            return s
    return xls.sheet_names[0]

def _find_header_row(df):
    for i in range(min(5, len(df))):
        row = df.iloc[i].astype(str).tolist()
        if "日期" in row[0] or "时间" in row[0] or "date" in row[0].lower():
            return i
    return 1

def _resolve_ticker(raw_name):
    raw = str(raw_name).strip()
    if raw in NAME_TO_TICKER:
        return NAME_TO_TICKER[raw]
    if raw in set(NAME_TO_TICKER.values()):
        return raw
    return raw

def _build_index_map(tickers_in_file, candidates):
    return {t: i for i, t in enumerate(tickers_in_file)}


def _compute_mu_sigma(returns):
    mu = np.mean(returns, axis=0)
    sigma = ledoit_wolf(returns)
    return mu, sigma


def compute_covariance(returns, method="ledoit_wolf"):
    """计算协方差矩阵。

    Args:
        returns: (n_periods, n_assets) ndarray
        method: "sample" 样本协方差 / "ledoit_wolf" 收缩估计

    Returns:
        sigma: (n_assets, n_assets) ndarray
    """
    if method == "ledoit_wolf":
        return ledoit_wolf(returns)
    return np.cov(returns, rowvar=False, ddof=1)
