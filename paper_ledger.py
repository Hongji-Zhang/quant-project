"""
Paper Trading Ledger v1.0

Records each dry-run execution to paper_trading/ledger.csv.
Tracks account state before/after trades, orders, costs, equity.

Usage:
    python paper_ledger.py                          # append current run
    python paper_ledger.py --results output/results.json
    python paper_ledger.py --summary                 # print ledger summary
    python paper_ledger.py --ledger-dir custom_dir   # use custom ledger directory
"""

import json
import os
import sys
import csv
import argparse
from datetime import datetime

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def _get_paths(ledger_dir):
    return (
        os.path.join(ledger_dir, "ledger.csv"),
        os.path.join(ledger_dir, "orders.csv"),
        os.path.join(ledger_dir, "latest_snapshot.json"),
    )


def ensure_dir(ledger_dir):
    os.makedirs(ledger_dir, exist_ok=True)


def load_results(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_ledger(ledger_dir=None):
    if ledger_dir is None:
        ledger_dir = os.path.join(SCRIPT_DIR, "paper_trading")
    ledger_csv = os.path.join(ledger_dir, "ledger.csv")
    if not os.path.exists(ledger_csv):
        return []
    rows = []
    with open(ledger_csv, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows


def build_run_record(data):
    """Extract a single ledger row from results.json with metadata audit trail."""
    params = data["parameters"]
    opt = data["optimal_portfolio"]
    meta = data.get("metadata", {})
    total_asset = params["total_asset_value"]
    stocks = opt.get("stocks", [])
    ts = data.get("timestamp", datetime.now().isoformat())

    # Holdings before
    holdings_before = {}
    for s in stocks:
        cur = s.get("current_shares", 0)
        if cur > 0:
            holdings_before[s["ticker"]] = cur
    cash_before = opt.get("cash_before_trades", total_asset)

    # Holdings after
    holdings_after = {}
    for s in stocks:
        tgt = s.get("target_shares", 0)
        if tgt > 0:
            holdings_after[s["ticker"]] = tgt
    post_cash = opt.get("post_cash", 0)
    invested = opt.get("invested_amount", 0)
    total_equity = post_cash + invested

    # Orders summary
    buys = sum(1 for s in stocks if s.get("trade_shares", 0) > 0)
    sells = sum(1 for s in stocks if s.get("trade_shares", 0) < 0)
    buy_amount = opt.get("total_buy_principal", 0)
    sell_amount = opt.get("total_sell_principal", 0)
    total_cost = opt.get("total_trade_cost", 0)

    record = {
        "timestamp": ts[:19],
        "total_asset": total_asset,
        "cash_before": round(cash_before, 2),
        "cash_after": round(post_cash, 2),
        "invested_before": round(total_asset - cash_before, 2),
        "invested_after": round(invested, 2),
        "total_equity": round(total_equity, 2),
        "n_buys": buys,
        "n_sells": sells,
        "buy_amount": round(buy_amount, 2),
        "sell_amount": round(sell_amount, 2),
        "total_cost": round(total_cost, 2),
        "holdings_before": json.dumps(holdings_before, ensure_ascii=False),
        "holdings_after": json.dumps(holdings_after, ensure_ascii=False),
        "n_stocks_held": len(holdings_after),
        "kmax": params["kmax"],
        "objective": round(opt.get("sharpe_objective", 0), 6),
        "expected_return": round(opt.get("expected_monthly_return", 0), 6),
        "risk": round(opt.get("monthly_std_dev", 0), 6),
        # Audit trail metadata
        "meta_data_file": meta.get("data_file", ""),
        "meta_price_source": meta.get("price_source", ""),
        "meta_price_date": meta.get("price_date", ""),
        "meta_n_candidates": meta.get("n_candidates", ""),
        "meta_n_prices": meta.get("n_prices_available", ""),
        "meta_n_trading_days": meta.get("n_trading_days", ""),
    }
    return record


def write_orders_log(data, ledger_dir=None):
    """Write per-order detail to orders.csv."""
    if ledger_dir is None:
        ledger_dir = os.path.join(SCRIPT_DIR, "paper_trading")
    orders_csv = os.path.join(ledger_dir, "orders.csv")
    opt = data["optimal_portfolio"]
    stocks = opt.get("stocks", [])
    ts = data.get("timestamp", datetime.now().isoformat())[:19]

    file_exists = os.path.exists(orders_csv)
    fields = ["timestamp", "ticker", "name", "action", "trade_shares",
              "price", "trade_amount", "cost", "tradeable", "reason"]

    with open(orders_csv, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        if not file_exists:
            w.writeheader()
        for s in stocks:
            cb = s.get("cost_breakdown", {})
            w.writerow({
                "timestamp": ts,
                "ticker": s["ticker"],
                "name": s.get("name", ""),
                "action": s.get("action", ""),
                "trade_shares": s.get("trade_shares", 0),
                "price": s.get("price_per_share", 0),
                "trade_amount": s.get("trade_amount", 0),
                "cost": cb.get("total", 0),
                "tradeable": s.get("tradeable", True),
                "reason": s.get("untradeable_reason", ""),
            })


def append_ledger(record, ledger_dir=None):
    """Append one row to ledger.csv, migrating schema if new columns added."""
    if ledger_dir is None:
        ledger_dir = os.path.join(SCRIPT_DIR, "paper_trading")
    ledger_csv = os.path.join(ledger_dir, "ledger.csv")
    new_fields = list(record.keys())
    existing_rows = []
    existing_fields = []

    if os.path.exists(ledger_csv):
        with open(ledger_csv, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            existing_fields = reader.fieldnames or []
            existing_rows = list(reader)

    all_fields = list(dict.fromkeys(existing_fields + new_fields))  # merged, order-preserving

    with open(ledger_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=all_fields, extrasaction='ignore')
        w.writeheader()
        for r in existing_rows:
            w.writerow(r)
        w.writerow(record)


def write_snapshot(record, ledger_dir=None):
    """Write latest snapshot as readable JSON with nested metadata."""
    if ledger_dir is None:
        ledger_dir = os.path.join(SCRIPT_DIR, "paper_trading")
    snapshot_json = os.path.join(ledger_dir, "latest_snapshot.json")
    meta_keys = {k: v for k, v in record.items() if k.startswith("meta_")}
    account_keys = {k: v for k, v in record.items() if not k.startswith("meta_")}
    snapshot = dict(account_keys)
    if meta_keys:
        snapshot["metadata"] = {k[5:]: v for k, v in meta_keys.items()}  # strip 'meta_' prefix
    with open(snapshot_json, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)


def print_summary(rows):
    if not rows:
        print("ledger 为空，请先运行 paper_ledger.py")
        return
    print(f"Paper Trading Ledger — {len(rows)} 条记录")
    print("-" * 50)
    latest = rows[-1]
    print(f"  最近运行: {latest.get('timestamp', '?')}")
    print(f"  总资产: ¥{float(latest.get('total_asset', 0)):,.0f}")
    print(f"  交易后权益: ¥{float(latest.get('total_equity', 0)):,.2f}")
    print(f"  持仓数: {latest.get('n_stocks_held', 0)}")
    print(f"  交易费用: ¥{float(latest.get('total_cost', 0)):,.2f}")
    print(f"  夏普: {float(latest.get('objective', 0)):.4f}")
    if len(rows) >= 2:
        prev = rows[-2]
        eq_change = float(latest.get('total_equity', 0)) - float(prev.get('total_equity', 0))
        print(f"  权益变动: ¥{eq_change:+,.2f}")
    # Audit trail metadata
    meta_file = latest.get('meta_data_file', '')
    if meta_file:
        print(f"  ---")
        print(f"  data_file:  {meta_file}")
        print(f"  price_src:  {latest.get('meta_price_source', '')}")
        print(f"  price_date: {latest.get('meta_price_date', '')}")
        print(f"  candidates: {latest.get('meta_n_candidates', '')}")
        print(f"  n_prices:   {latest.get('meta_n_prices', '')}")


def main():
    parser = argparse.ArgumentParser(description="Paper Trading Ledger")
    parser.add_argument("--results", default="output/results.json", help="results.json path")
    parser.add_argument("--summary", action="store_true", help="print ledger summary only")
    parser.add_argument("--ledger-dir", default=None,
                        help="ledger directory (default: paper_trading)")
    args = parser.parse_args()

    ledger_dir = args.ledger_dir or os.path.join(SCRIPT_DIR, "paper_trading")
    ensure_dir(ledger_dir)

    if args.summary:
        rows = load_ledger(ledger_dir)
        print_summary(rows)
        return

    if not os.path.exists(args.results):
        sys.exit(f"错误: 找不到 {args.results}，请先运行 pipeline.py")

    data = load_results(args.results)
    record = build_run_record(data)

    append_ledger(record, ledger_dir)
    write_orders_log(data, ledger_dir)
    write_snapshot(record, ledger_dir)

    ledger_csv = os.path.join(ledger_dir, "ledger.csv")
    print(f"Ledger 已更新: {ledger_csv}")
    print(f"  记录数: {len(load_ledger(ledger_dir))}")
    print(f"  时间: {record['timestamp']}")
    print(f"  权益: ¥{record['total_equity']:,.2f}")


if __name__ == "__main__":
    main()
