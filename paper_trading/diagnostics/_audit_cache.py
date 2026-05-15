#!/usr/bin/env python3
"""AKShare cache integrity audit - Agent B."""
import pandas as pd
import numpy as np
import json
import csv
import os
import yaml

STOCK_DB = {
    "000858": "WLY", "002032": "SUPOR", "002415": "HIK", "000001": "PAB",
    "002594": "BYD", "000002": "VANKE", "002821": "KLY", "002407": "DFD",
    "300750": "CATL", "600519": "MT", "000333": "MIDEA", "601318": "PINGAN",
    "600036": "CMB", "000651": "GREE", "002475": "LUXSHARE", "300059": "EASMONEY",
    "601012": "LONGI", "600276": "HENGRUI", "600900": "YANGTZE",
    "601288": "ABC", "600019": "BG", "000725": "BOE", "601818": "CEB",
    "601668": "CSCEC", "600050": "CU", "000100": "TCL", "000630": "TLYS",
    "600028": "SINOPEC", "601088": "CSEC", "601857": "PETRO", "601899": "ZIJIN",
    "601919": "COSCO", "601816": "HSRAIL", "600030": "CITICS", "601166": "CIB",
    "002714": "MUYUAN", "002230": "IFLYTEK", "600809": "FJ", "000568": "LZJ",
    "002371": "NAURA", "688981": "SMIC", "601888": "CTRIP", "002352": "SFEX",
    "300760": "MINDRAY",
}
TICKER_TO_CODE = {v: k for k, v in STOCK_DB.items()}
CODE_TO_NAME = {
    "000858": "wly", "002032": "supor", "002415": "hik", "000001": "pab",
    "002594": "byd", "000002": "vanke", "002821": "kly", "002407": "dfd",
    "300750": "catl", "600519": "mt", "000333": "midea", "601318": "pingan",
    "600036": "cmb", "000651": "gree", "002475": "luxshare", "300059": "eastmoney",
    "601012": "longi", "600276": "hengrui", "600900": "yangtze",
    "601288": "abc", "600019": "bg", "000725": "boe", "601818": "ceb",
    "601668": "cscec", "600050": "cu", "000100": "tcl", "000630": "tlys",
    "600028": "sinopec", "601088": "csec", "601857": "petro", "601899": "zijin",
    "601919": "cosco", "601816": "hsrail", "600030": "citics", "601166": "cib",
    "002714": "muyuan", "002230": "iflytek", "600809": "fj", "000568": "lzj",
    "002371": "naura", "688981": "smic", "601888": "ctrip", "002352": "sfex",
    "300760": "mindray",
}

def main():
    # Load candidates from holdings.yaml
    with open("holdings.yaml", "r", encoding="utf-8") as f:
        holdings = yaml.safe_load(f)
    candidates = holdings["candidates"]

    # Load caches
    raw_path = "data/normalized/daily_ohlcv_raw.csv"
    qfq_path = "data/normalized/daily_ohlcv_qfq.csv"
    raw = pd.read_csv(raw_path, dtype={"code": str, "date": str})
    qfq = pd.read_csv(qfq_path, dtype={"code": str, "date": str})

    num_cols = ["open", "high", "low", "close", "volume", "amount"]
    for col in num_cols:
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
        qfq[col] = pd.to_numeric(qfq[col], errors="coerce")

    print("=" * 110)
    header = f"{'Ticker':<10s} {'Code':<7s} {'Raw':<5s} {'QFQ':<5s} {'RawDateMin':<12s} {'RawDateMax':<12s} {'RawDays':>7s} {'QFQDays':>7s} {'Issues'}"
    print(header)
    print("=" * 110)

    results = []

    for ticker in candidates:
        code = TICKER_TO_CODE.get(ticker, "UNKNOWN")
        issues = []

        raw_code = raw[raw["code"] == code]
        raw_exists = len(raw_code) > 0
        qfq_code = qfq[qfq["code"] == code]
        qfq_exists = len(qfq_code) > 0

        raw_dmin = str(raw_code["date"].min()) if raw_exists else "N/A"
        raw_dmax = str(raw_code["date"].max()) if raw_exists else "N/A"
        qfq_dmin = str(qfq_code["date"].min()) if qfq_exists else "N/A"
        qfq_dmax = str(qfq_code["date"].max()) if qfq_exists else "N/A"
        raw_days = len(raw_code) if raw_exists else 0
        qfq_days = len(qfq_code) if qfq_exists else 0

        # --- Quality checks on raw data ---
        if raw_exists:
            rd = raw_code
            for col in ["close", "open"]:
                if (rd[col] <= 0).any():
                    n_bad = (rd[col] <= 0).sum()
                    issues.append(f"raw {col}<=0:{n_bad}")
            if (rd["high"] < rd["low"]).any():
                n_bad = (rd["high"] < rd["low"]).sum()
                issues.append(f"raw high<low:{n_bad}")
            if (rd["volume"] < 0).any():
                n_bad = (rd["volume"] < 0).sum()
                issues.append(f"raw vol<0:{n_bad}")
            if (rd["amount"] < 0).any():
                n_bad = (rd["amount"] < 0).sum()
                issues.append(f"raw amt<0:{n_bad}")
            for col in ["close", "open", "high", "low"]:
                n_nan = rd[col].isna().sum()
                if n_nan > 0:
                    issues.append(f"raw {col} NaN:{n_nan}")

            # Trading days per year
            try:
                dmin = pd.to_datetime(raw_dmin)
                dmax = pd.to_datetime(raw_dmax)
                years = (dmax - dmin).days / 365.25
                if years > 0:
                    dpy = raw_days / years
                    if dpy < 200:
                        issues.append(f"low days/yr:{dpy:.0f}")
            except Exception:
                pass

        if qfq_exists:
            qd = qfq_code
            for col in ["close", "open"]:
                if (qd[col] <= 0).any():
                    n_bad = (qd[col] <= 0).sum()
                    issues.append(f"qfq {col}<=0:{n_bad}")
            if (qd["high"] < qd["low"]).any():
                n_bad = (qd["high"] < qd["low"]).sum()
                issues.append(f"qfq high<low:{n_bad}")
            if (qd["volume"] < 0).any():
                n_bad = (qd["volume"] < 0).sum()
                issues.append(f"qfq vol<0:{n_bad}")

        # Date alignment
        raw_only = 0
        qfq_only = 0
        if raw_exists and qfq_exists:
            raw_dates = set(raw_code["date"].unique())
            qfq_dates = set(qfq_code["date"].unique())
            raw_only = len(raw_dates - qfq_dates)
            qfq_only = len(qfq_dates - raw_dates)
            if raw_only > 0:
                issues.append(f"raw-only:{raw_only}")
            if qfq_only > 0:
                issues.append(f"qfq-only:{qfq_only}")

        # Execution price support
        exec_prices = []
        if raw_exists and len(raw_code) >= 2:
            exec_prices = ["close", "next_open", "vwap"]
        elif raw_exists:
            exec_prices = ["close", "vwap"]

        status = "PASS"
        if not raw_exists or not qfq_exists:
            status = "FAIL"
        elif issues:
            status = "WARN"

        short_issues = "; ".join(issues) if issues else "OK"
        print(f"{ticker:<10s} {code:<7s} {'YES' if raw_exists else 'NO':<5s} {'YES' if qfq_exists else 'NO':<5s} {raw_dmin:<12s} {raw_dmax:<12s} {raw_days:>7d} {qfq_days:>7d} {short_issues}")

        results.append({
            "ticker": ticker,
            "code": code,
            "name": CODE_TO_NAME.get(code, "?"),
            "status": status,
            "raw_exists": raw_exists,
            "qfq_exists": qfq_exists,
            "raw_date_min": raw_dmin,
            "raw_date_max": raw_dmax,
            "qfq_date_min": qfq_dmin,
            "qfq_date_max": qfq_dmax,
            "raw_days": int(raw_days),
            "qfq_days": int(qfq_days),
            "issues": issues,
            "execution_prices": exec_prices,
            "raw_only_dates": raw_only,
            "qfq_only_dates": qfq_only,
        })

    print("\n" + "=" * 110)
    pass_count = sum(1 for r in results if r["status"] == "PASS")
    warn_count = sum(1 for r in results if r["status"] == "WARN")
    fail_count = sum(1 for r in results if r["status"] == "FAIL")
    print(f"Summary: {pass_count} PASS, {warn_count} WARN, {fail_count} FAIL")
    print(f"Raw cache: {raw['code'].nunique()} codes, {len(raw)} rows")
    print(f"QFQ cache: {qfq['code'].nunique()} codes, {len(qfq)} rows")

    # Save JSON
    os.makedirs("paper_trading/diagnostics", exist_ok=True)
    with open("paper_trading/diagnostics/akshare_cache_integrity_summary.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print("\nSaved: paper_trading/diagnostics/akshare_cache_integrity_summary.json")

    # Save CSV
    with open("paper_trading/diagnostics/akshare_cache_integrity_by_ticker.csv", "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["ticker", "code", "name", "status", "raw_exists", "qfq_exists",
                         "raw_date_min", "raw_date_max", "qfq_date_min", "qfq_date_max",
                         "raw_days", "qfq_days", "issues", "execution_prices",
                         "raw_only_dates", "qfq_only_dates"])
        for r in results:
            writer.writerow([r["ticker"], r["code"], r["name"], r["status"],
                            r["raw_exists"], r["qfq_exists"],
                            r["raw_date_min"], r["raw_date_max"],
                            r["qfq_date_min"], r["qfq_date_max"],
                            r["raw_days"], r["qfq_days"],
                            "; ".join(r["issues"]) if r["issues"] else "",
                            "; ".join(r["execution_prices"]),
                            r["raw_only_dates"] if r["raw_only_dates"] is not None else "N/A",
                            r["qfq_only_dates"] if r["qfq_only_dates"] is not None else "N/A"])
    print("Saved: paper_trading/diagnostics/akshare_cache_integrity_by_ticker.csv")

    # Return results for further checks
    return results, raw, qfq

if __name__ == "__main__":
    results, raw, qfq = main()
