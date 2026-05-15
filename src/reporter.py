import json
import csv
import os
import sys
from datetime import datetime

LOT_SIZE = 100


def generate(result, config, output_dir, prices=None, metadata=None):
    """Generate all output files from optimization result.

    Args:
        result: dict from optimizer.optimize() (may contain trade_details from repair)
        config: dict from holdings.yaml
        output_dir: directory path for output files
        prices: (N,) ndarray of stock prices (optional, for integer lot display)
        metadata: dict of provenance metadata (optional, written to results.json)
    """
    os.makedirs(output_dir, exist_ok=True)

    # Ensure stdout can handle Unicode on Windows
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    structured = _build_structured(result, config, prices=prices, metadata=metadata)
    _write_json(structured, output_dir)
    _write_csv(structured, output_dir, prices=prices)
    _write_trade_orders(structured, result, output_dir, config)
    try:
        _print_summary(structured, result)
    except UnicodeEncodeError:
        # Graceful fallback: summary already written to trade_orders.txt
        pass


def _build_structured(result, config, prices=None, metadata=None):
    candidates = config["candidates"]
    positions = config["portfolio"]["positions"]
    total_asset = config["portfolio"]["total_asset_value"]
    params = config["parameters"]
    cost = params["transaction_cost"]

    pos_map = {p["ticker"]: p for p in positions}
    ticker_names = _get_ticker_names()
    has_lots = "lots_full" in result
    trade_details = result.get("trade_details", [])

    stocks = []
    for i, ticker in enumerate(candidates):
        w = result["weights_full"][i]
        target_value = w * total_asset
        current_value = pos_map[ticker]["market_value"] if ticker in pos_map else 0.0
        delta = target_value - current_value
        name = ticker_names.get(ticker, ticker)

        if w > 1e-6 or abs(delta) > 1e-2:
            action = _classify_action(ticker, pos_map, w, delta)
            stock_entry = {
                "ticker": ticker,
                "name": name,
                "weight": round(w, 6),
                "target_value": round(target_value, 2),
                "current_value": round(current_value, 2),
                "delta": round(delta, 2),
                "action": action,
            }
            if has_lots:
                n_lots = int(result["lots_full"][i])
                px = float(result["prices"][i]) if result["prices"] is not None else 0.0
                stock_entry["lots"] = n_lots
                stock_entry["price_per_share"] = round(px, 2)
                stock_entry["lot_amount"] = round(n_lots * LOT_SIZE * px, 2)

            # Merge trade_details if available
            if i < len(trade_details):
                td = trade_details[i]
                stock_entry["current_shares"] = td.get("current_shares", 0)
                stock_entry["target_shares"] = td.get("target_shares", 0)
                stock_entry["trade_shares"] = td.get("trade_shares", 0)
                stock_entry["trade_lots"] = td.get("trade_lots", 0)
                stock_entry["est_exec_price"] = td.get("est_exec_price", 0)
                stock_entry["trade_amount"] = td.get("trade_amount", 0)
                stock_entry["cost_breakdown"] = {
                    "commission": td.get("commission", 0),
                    "stamp_tax": td.get("stamp_tax", 0),
                    "transfer_fee": td.get("transfer_fee", 0),
                    "slippage": td.get("slippage_cost", 0),
                    "total": td.get("total_cost", 0),
                }
                stock_entry["tradeable"] = td.get("tradeable", True)
                stock_entry["untradeable_reason"] = td.get("untradeable_reason", "")

            stocks.append(stock_entry)

    total_turnover_value = sum(abs(s["delta"]) for s in stocks) / 2

    optimal = {
        "stocks": stocks,
        "expected_monthly_return": round(result["expected_return"], 6),
        "monthly_std_dev": round(result["risk"], 6),
        "sharpe_objective": round(result["objective"], 6),
        "total_turnover": round(result["turnover"], 6),
        "estimated_transaction_cost": round(total_turnover_value * cost, 2),
    }

    if has_lots:
        optimal["invested_amount"] = round(float(result["invested_amount"]), 2)
        optimal["post_cash"] = round(float(result.get("post_cash", result["cash_remainder"])), 2)
        optimal["cash_remainder"] = optimal["post_cash"]  # now includes costs
        optimal["invested_ratio"] = round(float(result["invested_amount"]) / total_asset, 4)
        optimal["min_invested_ratio"] = float(params.get("min_invested_ratio", 0.0))
        optimal["cash_ratio"] = round(1.0 - optimal["invested_ratio"], 4)
        optimal["cash_before_trades"] = round(float(result.get("cash_before_trades",
            config["portfolio"]["total_asset_value"] - float(result.get("invested_amount", 0)))), 2)
        optimal["cash_monthly_yield"] = round(
            float(optimal["post_cash"]) * params["risk_free_rate"], 2)
        if "total_buy_principal" in result:
            optimal["total_buy_principal"] = result["total_buy_principal"]
        if "total_buy_cost" in result:
            optimal["total_buy_cost"] = result["total_buy_cost"]
        if "total_sell_principal" in result:
            optimal["total_sell_principal"] = result["total_sell_principal"]
        if "total_sell_cost" in result:
            optimal["total_sell_cost"] = result["total_sell_cost"]
        if "total_sell_proceeds" in result:
            optimal["total_sell_proceeds"] = result["total_sell_proceeds"]
        if "total_trade_cost" in result:
            optimal["total_trade_cost"] = result["total_trade_cost"]

    out = {
        "timestamp": datetime.now().isoformat(),
        "parameters": {
            "total_asset_value": total_asset,
            "risk_free_rate": params["risk_free_rate"],
            "transaction_cost": params["transaction_cost"],
            "kmax": params["kmax"],
            "weight_lower": params["weight_lower"],
            "weight_upper": params["weight_upper"],
            "turnover_max": params["turnover_max"],
            "target_return": params["target_return"],
        },
        "optimal_portfolio": optimal,
    }
    if metadata is not None:
        out["metadata"] = metadata
    return out


def _classify_action(ticker, pos_map, weight, delta):
    has_position = ticker in pos_map
    is_selected = weight > 1e-6

    if has_position and not is_selected:
        return "清仓卖出"
    elif not has_position and is_selected:
        return "新买入"
    elif has_position and is_selected:
        if delta > 1.0:
            return "加仓"
        elif delta < -1.0:
            return "减仓"
        else:
            return "持仓不变"
    return "无操作"


def _write_json(structured, output_dir):
    path = os.path.join(output_dir, "results.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(structured, f, ensure_ascii=False, indent=2)


def _write_csv(structured, output_dir, prices=None):
    path = os.path.join(output_dir, "results.csv")
    stocks = structured["optimal_portfolio"]["stocks"]
    has_lots = any("lots" in s for s in stocks)
    has_details = any("trade_lots" in s for s in stocks)

    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        if has_details:
            writer.writerow(["Ticker", "名称", "操作", "当前股数", "目标股数",
                             "交易股数", "手数", "参考价", "预估成交价",
                             "交易金额", "佣金", "印花税", "过户费", "滑点", "总成本",
                             "权重", "可交易", "不可交易原因"])
        elif has_lots:
            writer.writerow(["Ticker", "名称", "股价", "手数", "成交金额", "权重",
                             "目标市值", "当前市值", "变动金额", "操作"])
        else:
            writer.writerow(["Ticker", "名称", "权重", "目标市值", "当前市值", "变动金额", "操作"])

        for s in stocks:
            if has_details:
                cb = s.get("cost_breakdown", {})
                writer.writerow([
                    s["ticker"], s["name"],
                    s.get("action", ""),
                    s.get("current_shares", ""),
                    s.get("target_shares", ""),
                    s.get("trade_shares", ""),
                    s.get("trade_lots", ""),
                    s.get("price_per_share", s.get("reference_price", "")),
                    s.get("est_exec_price", ""),
                    s.get("trade_amount", s.get("lot_amount", "")),
                    cb.get("commission", ""),
                    cb.get("stamp_tax", ""),
                    cb.get("transfer_fee", ""),
                    cb.get("slippage", ""),
                    cb.get("total", ""),
                    f"{s['weight']*100:.2f}%",
                    "✓" if s.get("tradeable", True) else "✗",
                    s.get("untradeable_reason", ""),
                ])
            elif has_lots:
                writer.writerow([
                    s["ticker"], s["name"],
                    s.get("price_per_share", ""),
                    s.get("lots", ""),
                    s.get("lot_amount", ""),
                    f"{s['weight']*100:.2f}%",
                    s["target_value"], s["current_value"],
                    s["delta"], s["action"],
                ])
            else:
                writer.writerow([
                    s["ticker"], s["name"],
                    f"{s['weight']*100:.2f}%",
                    s["target_value"], s["current_value"],
                    s["delta"], s["action"],
                ])

        p = structured["optimal_portfolio"]
        if has_details:
            writer.writerow([])
            writer.writerow(["交易前现金", p.get("cash_before_trades", "")])
            writer.writerow(["买入本金", p.get("total_buy_principal", "")])
            writer.writerow(["买入费用", p.get("total_buy_cost", "")])
            writer.writerow(["卖出本金", p.get("total_sell_principal", "")])
            writer.writerow(["卖出费用", p.get("total_sell_cost", "")])
            writer.writerow(["总交易费用", p.get("total_trade_cost", "")])
            writer.writerow(["交易后现金", p.get("post_cash", p.get("cash_remainder", ""))])
        elif has_lots:
            writer.writerow([])
            writer.writerow(["投入金额", p.get("invested_amount", "")])
            writer.writerow(["剩余现金", p.get("cash_remainder", "")])

        writer.writerow([])
        writer.writerow(["预期月收益率", f"{p['expected_monthly_return']*100:.2f}%"])
        writer.writerow(["月标准差", f"{p['monthly_std_dev']*100:.2f}%"])
        writer.writerow(["夏普目标值", p["sharpe_objective"]])
        writer.writerow(["总换手率", f"{p['total_turnover']*100:.2f}%"])
        writer.writerow(["预估交易成本", p["estimated_transaction_cost"]])


def _write_trade_orders(structured, result, output_dir, config):
    path = os.path.join(output_dir, "trade_orders.txt")
    p = structured["parameters"]
    opt = structured["optimal_portfolio"]
    stocks = opt["stocks"]
    has_details = any("trade_lots" in s for s in stocks)
    trade_details = result.get("trade_details", [])

    # Cost params
    costs_cfg = config.get("costs", {})
    has_cost_model = bool(costs_cfg)

    lines = []
    lines.append("=" * 72)
    lines.append("  投资组合优化结果 — 交易指令明细")
    lines.append("=" * 72)
    lines.append(f"  时间: {structured['timestamp'][:19]}")
    lines.append(f"  总资产: ¥{p['total_asset_value']:,.2f}")
    lines.append(f"  最大持股数: {p['kmax']}")
    if has_details:
        lines.append(f"  模式: 整数手 (一手=100股) + 实盘约束修复")
    lines.append("")

    if has_cost_model:
        lines.append("--- 成本参数 ---")
        lines.append(f"  佣金: {costs_cfg.get('commission_rate', 0.00025)*100:.3f}%  "
                     f"(最低 ¥{costs_cfg.get('min_commission', 5.0):.0f})")
        lines.append(f"  印花税: {costs_cfg.get('stamp_tax_rate', 0.0005)*100:.2f}% (仅卖出)")
        lines.append(f"  过户费: {costs_cfg.get('transfer_fee_rate', 0.00001)*100:.3f}%")
        lines.append(f"  滑点: {costs_cfg.get('slippage_rate', 0.0020)*100:.2f}%")
    else:
        lines.append(f"  交易成本: {p['transaction_cost']*100:.3f}% (统一费率)")
    lines.append("")

    # Current positions
    lines.append("--- 当前持仓 ---")
    if trade_details:
        current_holdings = [d for d in trade_details if d["current_shares"] > 0]
        if current_holdings:
            for d in current_holdings:
                val = d["current_shares"] * d["reference_price"]
                pct = val / p["total_asset_value"] * 100
                lines.append(f"  {d['ticker']:8s}: {d['current_shares']:>6d}股  "
                             f"¥{val:,.2f} ({pct:.2f}%)")
        else:
            lines.append("  (空仓)")
    else:
        # Fallback to structured data
        current_stocks = [s for s in stocks if s["current_value"] > 0.01]
        if current_stocks:
            for s in current_stocks:
                pct = s["current_value"] / p["total_asset_value"] * 100
                lines.append(f"  {s['name']} ({s['ticker']}): ¥{s['current_value']:,.2f} ({pct:.2f}%)")
        else:
            lines.append("  (空仓)")
    lines.append("")

    # Trade instructions
    lines.append("--- 交易指令 ---")
    if has_details:
        header = (f"  {'股票':6s} {'名称':8s} {'操作':6s} "
                  f"{'当前':>6s} {'目标':>6s} {'交易':>7s} {'手':>3s} "
                  f"{'参考价':>8s} {'预估':>8s} {'金额':>10s} "
                  f"{'佣金':>8s} {'印花税':>8s} {'过户费':>6s} {'滑点':>7s} {'总成本':>8s} "
                  f"{'权重':>7s} {'可交易'}")
        lines.append(header)
        lines.append("  " + "─" * 140)

        for s in stocks:
            cb = s.get("cost_breakdown", {})
            tradeable_mark = "✓" if s.get("tradeable", True) else "✗"
            lines.append(
                f"  {s['ticker']:6s} {s['name']:8s} "
                f"{s.get('action', ''):6s} "
                f"{s.get('current_shares', 0):>6d} "
                f"{s.get('target_shares', 0):>6d} "
                f"{s.get('trade_shares', 0):>+7d} "
                f"{s.get('trade_lots', 0):>3d} "
                f"{s.get('price_per_share', 0):>8.2f} "
                f"{s.get('est_exec_price', 0):>8.2f} "
                f"{s.get('trade_amount', 0):>10.2f} "
                f"{cb.get('commission', 0):>8.2f} "
                f"{cb.get('stamp_tax', 0):>8.2f} "
                f"{cb.get('transfer_fee', 0):>6.2f} "
                f"{cb.get('slippage', 0):>7.2f} "
                f"{cb.get('total', 0):>8.2f} "
                f"{s['weight']*100:>6.2f}% "
                f"  {tradeable_mark}"
            )
    else:
        for s in stocks:
            pct = s["weight"] * 100
            if "lots" in s:
                lines.append(f"  {s['name']} ({s['ticker']}): "
                             f"¥{s['price_per_share']:.2f}/股 × {s['lots']}手 = "
                             f"¥{s['lot_amount']:,.2f} | 权重 {pct:.2f}% | [{s['action']}]")
            else:
                lines.append(f"  {s['name']} ({s['ticker']}): {pct:.2f}% → "
                             f"¥{s['target_value']:,.2f} | [{s['action']}]")

    if not stocks:
        lines.append("  (无可行解)")
    lines.append("")

    # Untradeable stocks
    if has_details:
        untradeable = [s for s in stocks if not s.get("tradeable", True)]
        if untradeable:
            lines.append("--- 不可交易股票 ---")
            for s in untradeable:
                lines.append(f"  {s['ticker']:8s} ({s['name']}): "
                             f"{s.get('untradeable_reason', '未知原因')}")
            lines.append("")

    # Cash summary (with cost breakdown)
    if has_details and "invested_amount" in opt:
        cash_before = opt.get("cash_before_trades", p["total_asset_value"])
        invested = opt["invested_amount"]
        buy_principal = opt.get("total_buy_principal", 0)
        buy_cost = opt.get("total_buy_cost", 0)
        sell_principal = opt.get("total_sell_principal", 0)
        sell_cost = opt.get("total_sell_cost", 0)
        total_cost = opt.get("total_trade_cost", buy_cost + sell_cost)
        post_cash = opt.get("post_cash", cash_before - buy_principal - buy_cost + sell_principal - sell_cost)

        lines.append("--- 资金汇总 ---")
        lines.append(f"  交易前现金:     ¥{cash_before:,.2f}")
        invested_ratio = opt.get("invested_ratio", 0)
        min_inv_ratio = opt.get("min_invested_ratio", 0)
        lines.append(f"  投入金额:       ¥{invested:,.2f} ({invested_ratio*100:.1f}%  最低要求 {min_inv_ratio*100:.0f}%)")
        if buy_principal > 0:
            lines.append(f"  买入本金:       ¥{buy_principal:,.2f}")
            lines.append(f"  买入费用:       ¥{buy_cost:,.2f} (佣金+过户费+滑点)")
        if sell_principal > 0:
            lines.append(f"  卖出本金:       ¥{sell_principal:,.2f}")
            lines.append(f"  卖出费用:       ¥{sell_cost:,.2f} (佣金+印花税+过户费+滑点)")
        lines.append(f"  总交易费用:     ¥{total_cost:,.2f}")
        lines.append(f"  交易后现金:     ¥{post_cash:,.2f}")
        # Verify: post_cash should equal cash_before - buy_principal - buy_cost + sell_principal - sell_cost
        expected = cash_before - buy_principal - buy_cost + sell_principal - sell_cost
        if abs(post_cash - expected) > 1.0:
            lines.append(f"  [!] 现金核对异常: 期望{expected:,.2f}, 实际{post_cash:,.2f}")
        lines.append("")

    lines.append("--- 组合指标 ---")
    lines.append(f"  预期月收益率: {opt['expected_monthly_return']*100:.2f}%")
    lines.append(f"  组合月标准差: {opt['monthly_std_dev']*100:.2f}%")
    lines.append(f"  夏普目标值:   {opt['sharpe_objective']:.4f}")
    lines.append(f"  总换手率:     {opt['total_turnover']*100:.2f}%")
    lines.append(f"  预估交易成本: ¥{opt['estimated_transaction_cost']:,.2f}")
    if has_details:
        total_buy = opt.get("total_buy_cost", 0)
        total_sell = opt.get("total_sell_proceeds", 0)
        # total_sell_proceeds is already net of costs
        lines.append(f"  买入总费用:   ¥{total_buy:,.2f} (含佣金/过户费/滑点)")
        lines.append(f"  卖出回笼:     ¥{total_sell:,.2f} (已扣除佣金/印花税/过户费/滑点)")
    lines.append("")
    lines.append("=" * 72)

    content = "\n".join(lines)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def _print_summary(structured, result):
    opt = structured["optimal_portfolio"]
    has_details = any("trade_lots" in s for s in opt["stocks"])
    trade_details = result.get("trade_details", [])

    print(f"\n{'='*56}")
    mode_str = "整数手 + 实盘修复" if has_details else ""
    print(f"  最优投资组合  |  KMAX={structured['parameters']['kmax']}  {mode_str}")
    print(f"{'='*56}")

    for s in opt["stocks"]:
        if s["weight"] > 1e-6:
            tradeable = " ✓" if s.get("tradeable", True) else " ✗"
            reason = f" [{s.get('untradeable_reason', '')}]" if not s.get("tradeable", True) else ""
            if has_details:
                print(f"  {s['name']} ({s['ticker']}): "
                      f"¥{s.get('price_per_share', 0):.2f}/股 "
                      f"{s.get('current_shares', 0)}→{s.get('target_shares', 0)}股 "
                      f"({s.get('trade_shares', 0):+d}股/{s.get('trade_lots', 0)}手)  "
                      f"{s['weight']*100:.2f}%{tradeable}{reason}")
            elif "lots" in s:
                print(f"  {s['name']} ({s['ticker']}): "
                      f"¥{s['price_per_share']}/股 × {s['lots']}手 = "
                      f"¥{s['lot_amount']:,.2f}  ({s['weight']*100:.2f}%)  [{s['action']}]")
            else:
                print(f"  {s['name']} ({s['ticker']}): {s['weight']*100:.2f}%  "
                      f"¥{s['target_value']:,.2f}  [{s['action']}]")

    if has_details:
        invested = opt.get("invested_amount", 0)
        post_cash = opt.get("post_cash", opt.get("cash_remainder", 0))
        total_cost = opt.get("total_trade_cost", 0)
        invested_ratio = opt.get("invested_ratio", 0)
        min_inv_ratio = opt.get("min_invested_ratio", 0)
        print(f"  ---")
        print(f"  投入金额: ¥{invested:,.2f} ({invested_ratio*100:.1f}%  "
              f"{'≥' if min_inv_ratio > 0 else ''}{min_inv_ratio*100:.0f}%"
              f"{' ✓' if invested_ratio >= min_inv_ratio - 1e-4 else ' ⚠'})")
        print(f"  交易费用: ¥{total_cost:,.2f}")
        print(f"  交易后现金: ¥{post_cash:,.2f} ({(1-invested_ratio)*100:.1f}%)")

    print(f"  ---")
    print(f"  预期月收益率: {opt['expected_monthly_return']*100:.2f}%")
    print(f"  月标准差:     {opt['monthly_std_dev']*100:.2f}%")
    print(f"  夏普目标值:   {opt['sharpe_objective']:.4f}")
    print(f"  换手率:       {opt['total_turnover']*100:.2f}%")
    print(f"  预估交易成本: ¥{opt['estimated_transaction_cost']:,.2f}")

    untradeable = [s for s in opt["stocks"] if not s.get("tradeable", True)]
    if untradeable:
        print(f"\n  ⚠ {len(untradeable)} 只股票不可交易:")
        for s in untradeable:
            print(f"    {s['ticker']:8s} ({s['name']}): {s.get('untradeable_reason', '?')}")

    print(f"  结果已保存至 output/ 目录")
    print(f"{'='*56}\n")


def _get_ticker_names():
    return {
        "WLY": "五粮液", "SUPOR": "苏泊尔", "HIK": "海康威视",
        "PAB": "平安银行", "BYD": "比亚迪", "VANKE": "万科A",
        "KLY": "凯莱英", "DFD": "多氟多", "CATL": "宁德时代",
        "MT": "贵州茅台", "MIDEA": "美的集团", "PINGAN": "中国平安",
        "CMB": "招商银行", "GREE": "格力电器", "LUXSHARE": "立讯精密",
        "EASMONEY": "东方财富", "LONGI": "隆基绿能", "HENGRUI": "恒瑞医药",
        "YANGTZE": "长江电力",
        "ABC": "农业银行", "BG": "宝钢股份", "BOE": "京东方A",
        "CEB": "光大银行", "CSCEC": "中国建筑", "CU": "中国联通",
        "TCL": "TCL科技", "TLYS": "铜陵有色",
        "SINOPEC": "中国石化", "CSEC": "中国神华", "PETRO": "中国石油",
        "ZIJIN": "紫金矿业", "COSCO": "中远海控", "HSRAIL": "京沪高铁",
        "CITICS": "中信证券", "CIB": "兴业银行", "MUYUAN": "牧原股份",
        "IFLYTEK": "科大讯飞", "FJ": "山西汾酒", "LZJ": "泸州老窖",
        "NAURA": "北方华创", "SMIC": "中芯国际", "CTRIP": "中国中免",
        "SFEX": "顺丰控股",
        "MINDRAY": "迈瑞医疗",
    }
