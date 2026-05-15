"""
Dry-run trade execution simulator v1.1

Reads output/results.json and validates trade orders without executing real trades.
Checks: cash sufficiency, negative positions, integer lots, cost accounting, ticker validity,
price source validation against raw OHLCV cache.

Usage:
    python dry_run.py                          # reads output/results.json
    python dry_run.py --results output/results.json
    python dry_run.py --price-source raw       # validate prices against raw cache
    python dry_run.py --price-source auto      # auto-detect (default)

Price validation:
    Cross-checks results.json price_per_share against latest close in raw OHLCV cache
    (data/normalized/daily_ohlcv_raw.csv). Reports deviations >0.5%.
"""

import json
import os
import sys
import argparse

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

LOT_SIZE = 100


def load_results(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_raw_price_diagnostics(candidates, cache_path=None):
    """Load raw OHLCV cache and extract latest close prices for cross-validation.

    Args:
        candidates: list of ticker strings to check
        cache_path: path to daily_ohlcv_raw.csv (default: data/normalized/daily_ohlcv_raw.csv)

    Returns:
        dict with keys: prices, price_source, price_date, tickers_matched,
                        tickers_missing, deviations, raw_close_used, fallback
    """
    import pandas as pd

    if cache_path is None:
        cache_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "data", "normalized", "daily_ohlcv_raw.csv")

    diag = {
        "prices": {},
        "price_source": "none",
        "price_date": None,
        "tickers_matched": [],
        "tickers_missing": [],
        "deviations": [],
        "raw_close_used": False,
        "fallback": False,
    }

    if not os.path.exists(cache_path):
        diag["fallback"] = True
        return diag

    try:
        from src.fetcher import STOCK_DB
    except Exception:
        diag["fallback"] = True
        return diag

    try:
        df = pd.read_csv(cache_path, encoding="utf-8", dtype={"code": str})
        if df.empty:
            diag["fallback"] = True
            return diag
    except Exception:
        diag["fallback"] = True
        return diag

    diag["price_source"] = "raw_cache"
    diag["raw_close_used"] = True
    diag["price_date"] = str(df["date"].max())

    for code, grp in df.groupby("code"):
        ticker = STOCK_DB.get(code, None)
        if ticker is None:
            continue
        grp_sorted = grp.sort_values("date")
        diag["prices"][ticker] = float(grp_sorted["close"].iloc[-1])

    for ticker in candidates:
        if ticker in diag["prices"]:
            diag["tickers_matched"].append(ticker)
        else:
            diag["tickers_missing"].append(ticker)

    diag["fallback"] = len(diag["tickers_matched"]) == 0
    return diag


def validate_and_simulate(data, raw_diag=None):
    params = data["parameters"]
    opt = data["optimal_portfolio"]
    total_asset = params["total_asset_value"]
    stocks = opt.get("stocks", [])

    checks = []
    warnings = []
    errors = []

    # ── Extract positions ──────────────────────────────────────
    initial_cash = opt.get("cash_before_trades", total_asset)
    initial_positions = {}
    for s in stocks:
        cur_shares = s.get("current_shares", 0)
        if cur_shares > 0:
            initial_positions[s["ticker"]] = {
                "shares": cur_shares,
                "price": s.get("price_per_share", 0),
                "value": cur_shares * s.get("price_per_share", 0),
            }

    initial_invested = sum(p["value"] for p in initial_positions.values())
    initial_cash = total_asset - initial_invested

    # ── Simulate trades ────────────────────────────────────────
    trades = []
    total_buy = 0.0
    total_sell = 0.0
    total_cost = 0.0

    for s in stocks:
        ticker = s["ticker"]
        action = s.get("action", "")
        trade_shares = s.get("trade_shares", 0)
        trade_lots = s.get("trade_lots", 0)
        price = s.get("price_per_share", 0)
        trade_amount = s.get("trade_amount", 0)
        name = s.get("name", ticker)
        cb = s.get("cost_breakdown", {})
        trade_cost = cb.get("total", 0)
        tradeable = s.get("tradeable", True)
        reason = s.get("untradeable_reason", "")

        # Check 1: Ticker validity
        if not ticker or ticker == name == "":
            errors.append(f"Unrecognized ticker in stock entry: {s}")

        # Check 2: Integer lot validation
        if trade_shares != 0 and abs(trade_shares) % LOT_SIZE != 0:
            errors.append(f"{ticker}: trade shares {trade_shares} not in lots of {LOT_SIZE}")

        if trade_lots > 0 and abs(trade_shares) != trade_lots * LOT_SIZE:
            warnings.append(f"{ticker}: trade_lots={trade_lots} but trade_shares={trade_shares}")

        # Check 3: Untradeable
        if not tradeable:
            warnings.append(f"{ticker}: untradeable — {reason}")
            continue

        # Check 4: Negative position check
        cur_shares = s.get("current_shares", 0)
        tgt_shares = s.get("target_shares", 0)
        if tgt_shares < 0:
            errors.append(f"{ticker}: negative target position ({tgt_shares} shares)")

        if action in ("买入", "新买入", "加仓"):
            total_buy += trade_amount
            total_cost += trade_cost
        elif action in ("卖出", "清仓卖出", "减仓"):
            total_sell += trade_amount
            total_cost += trade_cost

        trades.append({
            "ticker": ticker,
            "name": name,
            "action": action,
            "trade_shares": trade_shares,
            "price": price,
            "amount": trade_amount,
            "cost": trade_cost,
            "tradeable": tradeable,
        })

    # Check 5: Cash sufficiency
    cash_needed = total_buy + total_cost
    cash_available = initial_cash + total_sell
    post_cash = cash_available - cash_needed

    checks.append(("现金充足", post_cash >= -0.01,
                   f"¥{post_cash:,.2f}"))

    # Check 6: Cost accounting match
    reported_cost = opt.get("total_trade_cost", 0)
    cost_match = abs(total_cost - reported_cost) < 1.0
    checks.append(("交易成本一致", cost_match,
                   f"计算={total_cost:.2f} vs 报告={reported_cost:.2f}"))

    # Check 7: Invested ratio
    invested = opt.get("invested_amount", 0)
    invested_ratio = invested / total_asset if total_asset > 0 else 0
    min_inv = opt.get("min_invested_ratio", 0)
    checks.append(("最低投资比例", invested_ratio >= min_inv - 1e-4,
                   f"{invested_ratio:.1%} ≥ {min_inv:.0%}"))

    # Check 8: Negative positions in final state
    for s in stocks:
        tgt = s.get("target_shares", 0)
        if tgt < 0:
            errors.append(f"{s['ticker']}: final position negative ({tgt})")

    # Check 9: Price cross-validation against raw cache
    price_deviations = []
    if raw_diag and raw_diag.get("raw_close_used"):
        for s in stocks:
            ticker = s["ticker"]
            rp = s.get("price_per_share", 0)
            raw_p = raw_diag["prices"].get(ticker)
            if raw_p and raw_p > 0:
                diff_pct = abs(rp - raw_p) / raw_p * 100
                if diff_pct > 0.5:
                    msg = f"{ticker}: results price={rp:.2f} vs raw close={raw_p:.2f} diff={diff_pct:.1f}%"
                    warnings.append(msg)
                    price_deviations.append(msg)
        raw_diag["deviations"] = price_deviations

    # ── Final positions ────────────────────────────────────────
    final_positions = {}
    for s in stocks:
        tgt_shares = s.get("target_shares", 0)
        if tgt_shares > 0:
            final_positions[s["ticker"]] = {
                "shares": tgt_shares,
                "price": s.get("price_per_share", 0),
                "value": tgt_shares * s.get("price_per_share", 0),
            }
    final_invested = sum(p["value"] for p in final_positions.values())

    return {
        "initial_cash": initial_cash,
        "initial_invested": initial_invested,
        "initial_positions": initial_positions,
        "trades": trades,
        "total_buy": total_buy,
        "total_sell": total_sell,
        "total_cost": total_cost,
        "post_cash": post_cash,
        "final_invested": final_invested,
        "final_positions": final_positions,
        "checks": checks,
        "warnings": warnings,
        "errors": errors,
    }


def print_report(sim, data, raw_diag=None, meta=None):
    opt = data["optimal_portfolio"]
    params = data["parameters"]

    print("=" * 60)
    print("  Dry-Run 模拟成交报告")
    print("=" * 60)
    print(f"  总资产: ¥{params['total_asset_value']:,.2f}")
    print(f"  KMAX: {params['kmax']}")
    print()

    # Initial state
    print("── 初始状态 ──")
    print(f"  初始现金:     ¥{sim['initial_cash']:,.2f}")
    print(f"  初始持仓市值:  ¥{sim['initial_invested']:,.2f}")
    if sim["initial_positions"]:
        for t, p in sim["initial_positions"].items():
            print(f"    {t}: {p['shares']}股 @ ¥{p['price']:.2f} = ¥{p['value']:,.2f}")
    else:
        print("    (空仓)")
    print()

    # Planned trades
    print("── 计划交易 ──")
    tradeable_trades = [t for t in sim["trades"] if t["trade_shares"] != 0]
    if tradeable_trades:
        for t in tradeable_trades:
            status = " ✓" if t["tradeable"] else " ✗"
            print(f"  {t['name']}({t['ticker']}): {t['action']} "
                  f"{t['trade_shares']:+d}股 @ ¥{t['price']:.2f} "
                  f"金额=¥{t['amount']:,.2f} 费用=¥{t['cost']:.2f}{status}")
    else:
        print("  (无交易)")
    print()

    # Cost summary
    print("── 交易成本 ──")
    print(f"  买入金额:      ¥{sim['total_buy']:,.2f}")
    print(f"  卖出金额:      ¥{sim['total_sell']:,.2f}")
    print(f"  总交易费用:    ¥{sim['total_cost']:,.2f}")
    print()

    # Final state
    print("── 成交后状态 ──")
    print(f"  成交后现金:    ¥{sim['post_cash']:,.2f}")
    print(f"  成交后持仓市值: ¥{sim['final_invested']:,.2f}")
    invested_ratio = sim['final_invested'] / params['total_asset_value']
    min_inv = opt.get('min_invested_ratio', 0)
    flag = " ✓" if invested_ratio >= min_inv - 1e-4 else " ⚠"
    print(f"  投资比例:      {invested_ratio:.1%} (要求 ≥{min_inv:.0%}){flag}")
    if sim["final_positions"]:
        for t, p in sim["final_positions"].items():
            w = p['value'] / params['total_asset_value']
            print(f"    {t}: {p['shares']}股 @ ¥{p['price']:.2f} = ¥{p['value']:,.2f} ({w:.1%})")
    else:
        print("    (空仓)")
    print()

    # Checks
    print("── 验证检查 ──")
    all_pass = True
    for name, passed, detail in sim["checks"]:
        status = "✓" if passed else "✗"
        if not passed:
            all_pass = False
        print(f"  [{status}] {name}: {detail}")
    print()

    # Warnings
    if sim["warnings"]:
        print("── 警告 ──")
        for w in sim["warnings"]:
            print(f"  ⚠ {w}")
        print()

    # Errors
    if sim["errors"]:
        print("── 错误 ──")
        for e in sim["errors"]:
            print(f"  ✗ {e}")
        print()

    # Price source diagnostics
    if raw_diag:
        print("── 价格来源诊断 ──")
        print(f"  price_source:   {raw_diag['price_source']}")
        print(f"  price_date:     {raw_diag.get('price_date', 'N/A')}")
        print(f"  raw_close_used: {'yes' if raw_diag['raw_close_used'] else 'no'}")
        print(f"  ticker_match:   {len(raw_diag['tickers_matched'])}/{len(raw_diag['tickers_matched']) + len(raw_diag['tickers_missing'])} matched")
        if raw_diag['tickers_missing']:
            print(f"    missing: {', '.join(raw_diag['tickers_missing'])}")
        print(f"  fallback:       {'yes' if raw_diag['fallback'] else 'no'}")
        if raw_diag.get("deviations"):
            print(f"  deviations:     {len(raw_diag['deviations'])} detected")
            for d in raw_diag["deviations"]:
                print(f"    - {d}")
        print()

    # Pipeline metadata (from results.json)
    if meta:
        print("── Pipeline Metadata ──")
        print(f"  data_file:        {meta.get('data_file', 'N/A')}")
        print(f"  pipeline_price:   {meta.get('price_source', 'N/A')}")
        print(f"  pipeline_date:    {meta.get('price_date', 'N/A')}")
        print(f"  n_trading_days:   {meta.get('n_trading_days', 'N/A')}")
        print(f"  n_candidates:     {meta.get('n_candidates', 'N/A')}")
        print(f"  n_prices:         {meta.get('n_prices_available', 'N/A')}")
        print()

    # Verdict
    print("=" * 60)
    if sim["errors"]:
        print("  结论: 存在错误，交易指令不可执行")
    elif not all_pass:
        print("  结论: 部分检查未通过，需人工审核")
    else:
        print("  结论: 全部检查通过，交易指令可执行")
    print("=" * 60)


def main():
    parser = argparse.ArgumentParser(description="Dry-run trade execution simulator")
    parser.add_argument("--results", default="output/results.json", help="results.json path")
    parser.add_argument("--price-source", default="auto",
                        help="auto (validate against raw cache if available) | raw | none")
    parser.add_argument("--raw-cache", default=None,
                        help="path to daily_ohlcv_raw.csv (default: data/normalized/daily_ohlcv_raw.csv)")
    args = parser.parse_args()

    if not os.path.exists(args.results):
        sys.exit(f"错误: 找不到 {args.results}，请先运行 pipeline.py")

    data = load_results(args.results)

    # Load raw cache diagnostics
    raw_diag = None
    if args.price_source != "none":
        stocks = data["optimal_portfolio"].get("stocks", [])
        candidates = [s["ticker"] for s in stocks if s.get("ticker")]
        raw_diag = load_raw_price_diagnostics(
            candidates, cache_path=args.raw_cache)
        if args.price_source == "raw" and raw_diag.get("fallback"):
            print("警告: --price-source raw 但 raw cache 不可用")

    meta = data.get("metadata", None)

    sim = validate_and_simulate(data, raw_diag=raw_diag)
    print_report(sim, data, raw_diag=raw_diag, meta=meta)

    # Exit code: 1 if errors, 0 otherwise
    if sim["errors"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
