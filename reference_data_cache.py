"""
Reference data cache builder — corporate actions from akshare/baostock.

Creates:
  data/reference/corporate_actions_full.csv       — raw fetched data
  data/reference/corporate_actions_normalized.csv  — standardized schema
  data/reference/reference_data_manifest.json      — metadata

Usage:
  python reference_data_cache.py --start 2021-01-01

Data source priority: akshare > baostock > (no fallback fetch; scan handles local)
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import yaml

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REFERENCE_DIR = os.path.join(SCRIPT_DIR, "data", "reference")
CORP_ACTIONS_YAML = os.path.join(SCRIPT_DIR, "corporate_actions.yaml")

# Standardized output schema
NORMALIZED_COLUMNS = [
    "ticker", "code", "name",
    "ex_date", "record_date", "payment_date",
    "event_type",
    "cash_dividend_per_share",
    "bonus_share_ratio",
    "transfer_share_ratio",
    "share_multiplier",
    "raw_description",
    "source", "source_updated_at",
    "confidence", "notes",
]

# ---- stock universe --------------------------------------------------


def load_universe():
    """Load ticker/code/name mapping from STOCK_DB (fetcher.py)."""
    from src.fetcher import STOCK_DB, CODE_TO_NAME

    universe = {}
    for code, ticker in STOCK_DB.items():
        universe[ticker] = {
            "code": code,
            "name": CODE_TO_NAME.get(code, ticker),
        }
    return universe


# ---- akshare source --------------------------------------------------


def _parse_per10(val):
    """Convert '每10股派X元' style value to per-share."""
    if pd.isna(val) or val == 0:
        return 0.0
    return float(val) / 10.0


def fetch_akshare(code: str) -> pd.DataFrame | None:
    """Fetch dividend/allotment history from East Money via akshare.

    Returns DataFrame with raw columns, or None on failure.
    """
    try:
        import akshare as ak

        raw = ak.stock_fhps_detail_em(symbol=code)
        if raw is None or raw.empty:
            return None
        return raw.copy()
    except Exception:
        return None


def _classify_event(bonus_10: float, transfer_10: float, cash_10: float) -> str:
    """Classify corporate action into event_type."""
    has_bonus = bonus_10 > 0
    has_transfer = transfer_10 > 0
    has_cash = cash_10 > 0
    if has_bonus and has_transfer and has_cash:
        return "combo"
    if has_bonus and has_transfer:
        return "bonus_share,transfer"
    if has_bonus and has_cash:
        return "bonus_share,cash_div"
    if has_transfer and has_cash:
        return "transfer,cash_div"
    if has_bonus:
        return "bonus_share"
    if has_transfer:
        return "transfer"
    if has_cash:
        return "cash_div"
    return "other"


def normalize_akshare(raw: pd.DataFrame, ticker: str, code: str, name: str) -> pd.DataFrame:
    """Normalize akshare raw DataFrame to standardized schema."""
    records = []
    source_ts = datetime.now().isoformat()

    for _, row in raw.iterrows():
        bonus_10 = float(row.iloc[3]) if not pd.isna(row.iloc[3]) else 0.0  # 送股比例(每10股)
        transfer_10 = float(row.iloc[4]) if not pd.isna(row.iloc[4]) else 0.0  # 转股比例(每10股)
        cash_10_val = float(row.iloc[5]) if not pd.isna(row.iloc[5]) else 0.0  # 现金分红(每10股)

        bonus = _parse_per10(bonus_10 * 10) if bonus_10 < 1 else _parse_per10(bonus_10)
        transfer = _parse_per10(transfer_10 * 10) if transfer_10 < 1 else _parse_per10(transfer_10)
        cash = _parse_per10(cash_10_val * 10) if cash_10_val < 1 else _parse_per10(cash_10_val)

        ex_date_raw = row.iloc[16]  # 除权除息日
        record_date_raw = row.iloc[15]  # 股权登记日
        status = str(row.iloc[17])  # 方案进度
        description = str(row.iloc[6]) if not pd.isna(row.iloc[6]) else ""

        ex_date = pd.Timestamp(ex_date_raw) if not pd.isna(ex_date_raw) else pd.NaT
        record_date = pd.Timestamp(record_date_raw) if not pd.isna(record_date_raw) else pd.NaT

        if pd.isna(ex_date):
            continue  # skip events without ex-date

        records.append({
            "ticker": ticker,
            "code": code,
            "name": name,
            "ex_date": ex_date,
            "record_date": record_date if not pd.isna(record_date) else pd.NaT,
            "payment_date": pd.NaT,
            "event_type": _classify_event(bonus_10, transfer_10, cash_10_val),
            "cash_dividend_per_share": cash,
            "bonus_share_ratio": bonus,
            "transfer_share_ratio": transfer,
            "share_multiplier": 1.0 + bonus + transfer,
            "raw_description": description,
            "source": "akshare",
            "source_updated_at": source_ts,
            "confidence": "high" if "实施" in status else "low",
            "notes": f"status={status}" if "实施" not in status else "",
        })

    return pd.DataFrame(records, columns=NORMALIZED_COLUMNS)


# ---- baostock fallback ------------------------------------------------


def fetch_baostock(code: str) -> pd.DataFrame | None:
    """Fetch dividend data via baostock as fallback."""
    try:
        import baostock as bs

        lg = bs.login()
        if lg.error_code != "0":
            print(f"    baostock login failed: {lg.error_msg}")
            return None

        rs = bs.query_dividend_data(code=code, year=None, yearType="report")
        if rs.error_code != "0":
            print(f"    baostock query failed for {code}: {rs.error_msg}")
            bs.logout()
            return None

        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        bs.logout()

        if not rows:
            return None
        return pd.DataFrame(rows, columns=rs.fields)
    except Exception as e:
        print(f"    baostock exception for {code}: {e}")
        return None


def normalize_baostock(raw: pd.DataFrame, ticker: str, code: str, name: str) -> pd.DataFrame:
    """Normalize baostock dividend DataFrame to standardized schema."""
    records = []
    source_ts = datetime.now().isoformat()

    for _, row in raw.iterrows():
        try:
            ex_date_str = row.get("dividExDate", "")
            if not ex_date_str or ex_date_str == "":
                continue

            ex_date = pd.Timestamp(ex_date_str)

            cash_per_10 = float(row.get("dividCashPsBeforeTax", 0) or 0)
            bonus_10 = float(row.get("dividStocksPs", 0) or 0)  # 送股 per 10
            transfer_10 = float(row.get("dividReserveToStocksPs", 0) or 0)  # 转增 per 10

            cash = _parse_per10(cash_per_10)
            bonus = _parse_per10(bonus_10)
            transfer = _parse_per10(transfer_10)

            record_date_str = row.get("dividRecordDate", "")
            payment_date_str = row.get("dividPayDate", "")
            record_date = pd.Timestamp(record_date_str) if record_date_str else pd.NaT
            payment_date = pd.Timestamp(payment_date_str) if payment_date_str else pd.NaT

            records.append({
                "ticker": ticker,
                "code": code,
                "name": name,
                "ex_date": ex_date,
                "record_date": record_date,
                "payment_date": payment_date,
                "event_type": _classify_event(bonus_10, transfer_10, cash_per_10),
                "cash_dividend_per_share": cash,
                "bonus_share_ratio": bonus,
                "transfer_share_ratio": transfer,
                "share_multiplier": 1.0 + bonus + transfer,
                "raw_description": "",
                "source": "baostock",
                "source_updated_at": source_ts,
                "confidence": "high",
                "notes": "",
            })
        except Exception:
            continue

    return pd.DataFrame(records, columns=NORMALIZED_COLUMNS)


# ---- main ------------------------------------------------------------


def build_manifest(records_count: int, universe_size: int, start_date: str,
                   end_date: str, source: str, errors: list[str]) -> dict:
    return {
        "generated_at": datetime.now().isoformat(),
        "start_date": start_date,
        "end_date": end_date,
        "universe_size": universe_size,
        "total_records": records_count,
        "primary_source": source,
        "sources_attempted": ["akshare", "baostock"],
        "errors": errors,
        "normalized_schema": {col: "see docs/reference_data_schema.md" for col in NORMALIZED_COLUMNS},
    }


def verify_by_dna_aura(direct: pd.DataFrame) -> dict:
    """Cross-check BYD/NAURA against corporate_actions.yaml."""
    if not os.path.exists(CORP_ACTIONS_YAML):
        return {"byd_detected": "unknown", "naura_detected": "unknown",
                "notes": "corporate_actions.yaml not found"}

    with open(CORP_ACTIONS_YAML, encoding="utf-8") as f:
        yaml_data = yaml.safe_load(f)
    events = yaml_data.get("events", []) if yaml_data else []

    result = {}
    for ref_ticker in ["BYD", "NAURA"]:
        yaml_ev = [e for e in events if e.get("ticker") == ref_ticker]
        direct_ev = direct[direct["ticker"] == ref_ticker] if not direct.empty else pd.DataFrame()

        yaml_mult = yaml_ev[0]["share_multiplier"] if yaml_ev else None
        yaml_date = yaml_ev[0].get("ex_date", "") if yaml_ev else ""

        result[f"{ref_ticker.lower()}_detected"] = "yes" if not direct_ev.empty else "no"
        result[f"{ref_ticker.lower()}_record_count"] = len(direct_ev)
        result[f"{ref_ticker.lower()}_yaml_multiplier"] = yaml_mult
        if not direct_ev.empty:
            direct_2025 = direct_ev[direct_ev["ex_date"].astype(str).str.startswith("2025")]
            if not direct_2025.empty:
                row = direct_2025.iloc[0]
                result[f"{ref_ticker.lower()}_direct_multiplier"] = float(row["share_multiplier"])
                result[f"{ref_ticker.lower()}_direct_cash"] = float(row["cash_dividend_per_share"])
                result[f"{ref_ticker.lower()}_direct_bonus"] = float(row["bonus_share_ratio"])
                result[f"{ref_ticker.lower()}_direct_transfer"] = float(row["transfer_share_ratio"])
                result[f"{ref_ticker.lower()}_ex_date"] = str(row["ex_date"])[:10]
        result[f"{ref_ticker.lower()}_yaml_ex_date"] = yaml_date
        result[f"{ref_ticker.lower()}_source"] = "direct" if not direct_ev.empty else "yaml_only"

    return result


def main():
    parser = argparse.ArgumentParser(description="Build corporate actions reference cache")
    parser.add_argument("--start", default="2021-01-01", help="Start date (default 2021-01-01)")
    args = parser.parse_args()

    os.makedirs(REFERENCE_DIR, exist_ok=True)

    universe = load_universe()
    tickers = list(universe.keys())
    print(f"Universe: {len(tickers)} stocks from STOCK_DB")
    print(f"Date range: {args.start} to {datetime.now().strftime('%Y-%m-%d')}")

    all_normalized = []
    all_full = []
    errors = []
    source_used = None

    for ticker in sorted(tickers):
        info = universe[ticker]
        code = info["code"]
        name = info["name"]
        print(f"  {code} {ticker} {name}...", end=" ")

        normalized = None

        # Priority 1: akshare
        raw = fetch_akshare(code)
        if raw is not None and not raw.empty:
            source_used = "akshare"
            normalized = normalize_akshare(raw, ticker, code, name)
            all_full.append(raw.assign(ticker=ticker, code=code))
            print(f"akshare: {len(normalized)} events")
        else:
            # Priority 2: baostock
            raw = fetch_baostock(code)
            if raw is not None and not raw.empty:
                source_used = source_used or "baostock"
                normalized = normalize_baostock(raw, ticker, code, name)
                all_full.append(raw.assign(ticker=ticker, code=code))
                print(f"baostock: {len(normalized)} events")
            else:
                msg = f"no data from akshare or baostock for {code} {ticker}"
                print(msg)
                errors.append(msg)

        if normalized is not None and not normalized.empty:
            all_normalized.append(normalized)

    if all_normalized:
        df_normalized = pd.concat(all_normalized, ignore_index=True)
        df_normalized = df_normalized.sort_values(["ticker", "ex_date"]).reset_index(drop=True)
        path = os.path.join(REFERENCE_DIR, "corporate_actions_normalized.csv")
        df_normalized.to_csv(path, index=False, encoding="utf-8-sig")
        print(f"\nNormalized: {len(df_normalized)} events → {path}")
    else:
        df_normalized = pd.DataFrame(columns=NORMALIZED_COLUMNS)
        path = os.path.join(REFERENCE_DIR, "corporate_actions_normalized.csv")
        df_normalized.to_csv(path, index=False, encoding="utf-8-sig")
        print("\nNormalized: 0 events (empty)")

    if all_full:
        df_full = pd.concat(all_full, ignore_index=True)
        full_path = os.path.join(REFERENCE_DIR, "corporate_actions_full.csv")
        df_full.to_csv(full_path, index=False, encoding="utf-8-sig")
        print(f"Full cache: {len(df_full)} rows → {full_path}")
    else:
        full_path = os.path.join(REFERENCE_DIR, "corporate_actions_full.csv")
        pd.DataFrame().to_csv(full_path, index=False)
        print("Full cache: empty")

    # Build manifest
    manifest = build_manifest(
        records_count=len(df_normalized),
        universe_size=len(tickers),
        start_date=args.start,
        end_date=datetime.now().strftime("%Y-%m-%d"),
        source=source_used or "none",
        errors=errors,
    )

    # BYD/NAURA verification
    verification = verify_by_dna_aura(df_normalized)
    manifest["byd_naura_verification"] = verification

    manifest_path = os.path.join(REFERENCE_DIR, "reference_data_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(f"Manifest: {manifest_path}")

    # Print verification summary
    print("\n=== BYD/NAURA Verification ===")
    for key, val in verification.items():
        print(f"  {key}: {val}")

    if errors:
        print(f"\nErrors ({len(errors)}):")
        for e in errors:
            print(f"  - {e}")


if __name__ == "__main__":
    main()
