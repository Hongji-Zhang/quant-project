"""
投资组合优化流水线 v2.2 — 动态股票池 + 风险控制

增强项:
  - 动态候选池: 中证800 → 硬过滤 → 多因子 → 行业均衡 (80-120只)
  - 5年日线数据
  - Ledoit-Wolf 收缩协方差估计
  - 多因子预期收益模型 (含行业中性化)
  - Walk-forward 滚动回测 + 样本外验证
  - 实盘约束 (涨跌停/流动性/滑点/冲击成本)
  - 风险管理 (动态权重上限/行业集中度/最大回撤)
  - 再平衡逻辑 (月度/阈值触发/成本感知)
  - 行业集中度硬约束: 单行业≤25%权重, ≤3只股票
  - 最大回撤硬约束: 历史最大回撤≤20% (无解时自动放宽至25%)
  - 因子暴露中性化: SIZE和VOL行业内z-score标准化

用法:
    python pipeline.py --fetch --kmax 10
    python pipeline.py --fetch --pool-size 80 --kmax 8
    python pipeline.py --fetch --static-pool --kmax 5
    python pipeline.py --fetch --kmax 10 --backtest
    python pipeline.py --fetch --kmax 10 --max-drawdown 20
    python pipeline.py --fetch --kmax 10 --no-factor-neutralization
    python pipeline.py --fetch --kmax 10 --no-industry-constraint
"""

import argparse
import os
import sys
import yaml
import numpy as np

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.data_reader import read_data, read_latest_prices, compute_covariance
from src.optimizer import optimize, build_wmap, repair_trade_orders
from src.reporter import generate
from src.constraints import (
    dynamic_weight_bounds, validate_portfolio, filter_universe,
    detect_limit_status, estimate_slippage, compute_liquidity_limits,
    load_sector_map, build_industry_groups,
    compute_max_drawdown, compute_portfolio_max_drawdown,
    print_industry_distribution,
)
from src.factors import (
    compute_factor_scores, cross_section_zscore, composite_expected_return,
    compute_factor_exposures, print_factor_exposures,
)
from src.backtest import walk_forward, print_backtest_summary, write_backtest_report
from src.expected_return import shrink_expected_returns, write_expected_return_report

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA = os.path.join(SCRIPT_DIR, "修改后的数据.xlsx")
DEFAULT_CONFIG = os.path.join(SCRIPT_DIR, "holdings.yaml")
DEFAULT_OUTPUT = os.path.join(SCRIPT_DIR, "output")


def _resolve_target_return(config, mu_final):
    """Resolve target_return: numeric → use directly; 'auto' → infer from μ_final.

    Returns:
        resolved_target: float
        info: dict with mode, value, and auto-inference parameters
    """
    params = config["parameters"]
    target = params.get("target_return", 0.0003)

    # Manual mode: numeric value → backward compatible
    if isinstance(target, (int, float)):
        return float(target), {"mode": "manual", "value": float(target)}

    # Auto mode: infer from μ_final distribution
    if target == "auto":
        q = float(params.get("target_return_quantile", 0.35))
        floor = float(params.get("target_return_floor", 0.0001))
        cap_val = params.get("target_return_cap")
        cap = float(cap_val) if cap_val is not None else None

        valid = mu_final[~np.isnan(mu_final)]
        if len(valid) == 0:
            inferred = floor
        else:
            q_clipped = min(max(q, 0.0), 1.0)
            inferred = float(np.quantile(valid, q_clipped))
            inferred = max(inferred, floor)
            if cap is not None:
                inferred = min(inferred, cap)

        mu_sorted = np.sort(valid)
        n = len(mu_sorted)
        mu_summary = {
            "n": n,
            "min": float(mu_sorted[0]) if n > 0 else 0.0,
            "p25": float(np.quantile(mu_sorted, 0.25)) if n >= 4 else (float(mu_sorted[0]) if n > 0 else 0.0),
            "median": float(np.quantile(mu_sorted, 0.50)) if n >= 2 else (float(mu_sorted[0]) if n > 0 else 0.0),
            "p75": float(np.quantile(mu_sorted, 0.75)) if n >= 4 else (float(mu_sorted[-1]) if n > 0 else 0.0),
            "max": float(mu_sorted[-1]) if n > 0 else 0.0,
            "mean": float(np.mean(mu_sorted)) if n > 0 else 0.0,
        }

        print(f"  target_return: auto → {inferred:.6f} "
              f"(P{int(q*100)} of μ_final, floor={floor})")

        return inferred, {
            "mode": "auto",
            "value": inferred,
            "quantile": q,
            "floor": floor,
            "cap": cap,
            "mu_summary": mu_summary,
        }

    # Fallback: treat as numeric
    return float(target), {"mode": "manual", "value": float(target)}


def main():
    parser = argparse.ArgumentParser(description="投资组合优化流水线 v2.2")
    parser.add_argument("--data", default=DEFAULT_DATA, help="原始数据Excel路径")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="YAML配置文件路径")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录")
    parser.add_argument("--kmax", type=int, default=None, help="覆盖最大持股数")
    parser.add_argument("--fetch", action="store_true", help="从网络抓取最新A股数据")
    parser.add_argument("--stocks", default="",
                        help="--fetch时使用的股票代码(逗号分隔)")
    parser.add_argument("--months", type=int, default=60, help="--fetch时抓取月数")
    parser.add_argument("--backtest", action="store_true", help="运行滚动回测")
    parser.add_argument("--train-months", type=int, default=36,
                        help="回测训练窗口月数 (默认36)")
    parser.add_argument("--no-factors", action="store_true",
                        help="禁用因子模型，使用历史均值")
    parser.add_argument("--no-ledoit", action="store_true",
                        help="禁用Ledoit-Wolf，使用样本协方差")
    # 动态池参数
    parser.add_argument("--pool-size", type=int, default=100,
                        help="动态候选池大小 (80-120, 默认100)")
    parser.add_argument("--static-pool", action="store_true",
                        help="使用静态候选池 (忽略动态池)")
    parser.add_argument("--pool-refresh", action="store_true",
                        help="强制刷新动态候选池 (忽略缓存)")
    # v2.2 风险控制参数
    parser.add_argument("--no-industry-constraint", action="store_true",
                        help="关闭行业集中度约束")
    parser.add_argument("--max-drawdown", type=float, default=20.0,
                        help="最大回撤约束百分比 (默认20, 即-20%%)")
    parser.add_argument("--no-factor-neutralization", action="store_true",
                        help="关闭因子行业中性化")
    args = parser.parse_args()

    # ── 加载配置 ─────────────────────────────────────────────
    with open(args.config, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if args.kmax is not None:
        config["parameters"]["kmax"] = args.kmax

    # ── 解析候选池 ───────────────────────────────────────────
    dynamic_pool_cfg = config.get("dynamic_pool", {})
    use_dynamic = dynamic_pool_cfg.get("enabled", True) and not args.static_pool

    if use_dynamic and not args.stocks:
        if dynamic_pool_cfg.get("source") == "local_cache":
            # Local dynamic pool: filter from existing 30-stock cache (no network)
            print("=" * 56)
            print("  本地动态候选池 (30-stock cache → 过滤 → 预期收益排序)")
            print("=" * 56)
            from src.local_pool_filter import build_local_dynamic_pool
            max_size = dynamic_pool_cfg.get("max_candidates", 25)
            candidates, pool_diag = build_local_dynamic_pool(
                config, max_candidates=max_size)
            for entry in pool_diag.get("excluded", []):
                print(f"  排除 {entry['ticker']}: {entry['reason']}")
            print(f"  候选池: {len(candidates)} 只 "
                  f"(原始{pool_diag['universe_count']}只, "
                  f"排除{len(pool_diag['excluded'])}只)")
            if pool_diag.get("warning"):
                print(f"  ⚠ {pool_diag['warning']}")
        else:
            print("=" * 56)
            print("  动态候选池模式 (中证800 → 多因子 → 行业均衡)")
            print("=" * 56)

            pool_size = min(max(args.pool_size, 80), 120)

            from src.pool_builder import build_dynamic_candidate_pool
            candidates = build_dynamic_candidate_pool(
                config, pool_size=pool_size,
                force_refresh=args.pool_refresh or args.fetch,
            )

            if not candidates:
                sys.exit("错误: 动态池构建失败, 请检查网络或改用 --static-pool")

        config["candidates"] = candidates
        print()
    else:
        candidates = config.get("candidates", [])
        if not candidates:
            sys.exit("错误: 候选池为空。请启用 dynamic_pool 或指定静态 candidates")
        if args.static_pool:
            print("  使用静态候选池模式")
        print(f"  候选池: {len(candidates)} 只")

    kmax = config["parameters"]["kmax"]

    # ── 1. 数据获取 ─────────────────────────────────────────────
    daily_data = None
    prices_dict = None
    if args.fetch:
        data_path, prices_dict, daily_data = _run_fetcher(args, candidates)
    else:
        data_path = args.data

    if not os.path.exists(data_path):
        sys.exit(f"错误: 数据文件不存在: {data_path}")

    print(f"数据文件: {data_path}")
    print(f"KMAX = {kmax}")

    # ── 风险控制参数 ──────────────────────────────────────────
    max_dd_limit = args.max_drawdown / 100.0 if args.max_drawdown > 0 else None
    use_industry_constraint = not args.no_industry_constraint
    use_factor_neutralization = not args.no_factor_neutralization

    print(f"行业约束: {'启用' if use_industry_constraint else '关闭'}  "
          f"|  最大回撤约束: {f'{args.max_drawdown}%' if max_dd_limit else '关闭'}  "
          f"|  因子中性化: {'启用' if use_factor_neutralization else '关闭'}")
    print()

    # ── 2. 读取数据 + Ledoit-Wolf ──────────────────────────────
    print("读取数据...")

    # ── 2a. 检测 data columns vs candidates 对齐 ──────────────────
    from src.data_reader import peek_data_tickers
    data_tickers = peek_data_tickers(data_path)
    cand_set = set(candidates)
    data_set = set(data_tickers)
    missing = cand_set - data_set
    if missing:
        print(f"  WARNING: {len(missing)} candidates not in data file: "
              f"{sorted(missing)}")
        overlap = [t for t in candidates if t in data_set]
        min_needed = max(2, min(kmax, len(data_tickers)))
        if len(overlap) >= min_needed:
            candidates = overlap
            config["candidates"] = candidates
            print(f"  -> using intersection: {len(candidates)} stocks "
                  f"(dropped {len(missing)} not in data)")
        else:
            candidates = data_tickers
            config["candidates"] = candidates
            print(f"  -> fallback to all data columns: {len(candidates)} stocks "
                  f"(candidates had only {len(overlap)}/{min_needed} usable)")

    data = read_data(data_path, candidates)
    print(f"  {len(data['dates'])} 个交易日, {len(data['stock_names'])} 只股票")

    prices = _resolve_prices(prices_dict, data_path, candidates)
    if prices is not None:
        valid = int(np.sum(~np.isnan(prices)))
        print(f"  已加载 {valid}/{len(prices)} 只股票实时价格，启用整数手约束")
    else:
        print("  未找到价格数据，使用连续权重优化")

    # 协方差
    sigma_method = "sample" if args.no_ledoit else "ledoit_wolf"
    sigma = compute_covariance(data["returns"], method=sigma_method)
    if not args.no_ledoit:
        print(f"  协方差: Ledoit-Wolf 收缩估计")
    else:
        print(f"  协方差: 样本估计")

    # ── 3. 股票过滤 ────────────────────────────────────────────
    if daily_data is not None:
        codes = _candidates_to_codes(candidates)
        valid_codes, rejected = filter_universe(codes, daily_data)
        if rejected:
            print(f"\n  自动过滤 {len(rejected)} 只股票:")
            for code, reason in list(rejected.items())[:10]:
                ticker = _code_to_ticker(code)
                print(f"    - {ticker} ({code}): {reason}")
            if len(rejected) > 10:
                print(f"    ... 及其他 {len(rejected)-10} 只")
    else:
        codes = _candidates_to_codes(candidates)
        valid_codes = codes
        print(f"\n  注意: 无日线数据，跳过股票过滤")

    valid_tickers = [_code_to_ticker(c) for c in valid_codes
                     if _code_to_ticker(c) in candidates]
    if len(valid_tickers) < 2:
        sys.exit("错误: 过滤后剩余股票不足 (<2)，无法构建组合")

    filtered_candidates = [t for t in candidates if t in valid_tickers]
    if len(filtered_candidates) < len(candidates):
        dropped = set(candidates) - set(filtered_candidates)
        print(f"  最终候选池: {len(filtered_candidates)} 只 (剔除: {len(dropped)} 只)")
        config["candidates"] = filtered_candidates
        data = read_data(data_path, filtered_candidates)
        sigma = compute_covariance(data["returns"], method=sigma_method)

    candidates = config["candidates"]

    # ── 3.5 实盘状态检测 (涨跌停/停牌/流动性/滑点) ──────────
    limit_up = set()
    limit_down = set()
    suspended_set = set()
    liquidity_max_lots = None
    slippage_rates = None

    if daily_data is not None:
        codes = _candidates_to_codes(candidates)
        limit_up, limit_down, suspended_set = detect_limit_status(daily_data, codes)
        active_flags = (len(limit_up) + len(limit_down) + len(suspended_set))
        if active_flags > 0:
            print(f"\n  实盘状态: 涨停{len(limit_up)}只, 跌停{len(limit_down)}只, "
                  f"停牌{len(suspended_set)}只")
            for code in list(limit_up)[:3]:
                tkr = _code_to_ticker(code)
                print(f"    涨停: {tkr} ({code})")
            for code in list(limit_down)[:3]:
                tkr = _code_to_ticker(code)
                print(f"    跌停: {tkr} ({code})")
            for code in list(suspended_set)[:3]:
                tkr = _code_to_ticker(code)
                print(f"    停牌: {tkr} ({code})")
        else:
            print(f"\n  实盘状态: 无异常 (0涨停/0跌停/0停牌)")

        # 流动性上限
        prices = _resolve_prices(prices_dict, data_path, candidates) if prices is None else prices
        if prices is not None:
            liquidity_max_lots = compute_liquidity_limits(
                daily_data, codes, prices, lot_size=100, max_volume_pct=0.05)
            limited_n = int(np.sum(np.isfinite(liquidity_max_lots) & (liquidity_max_lots < 999999)))
            if limited_n > 0:
                print(f"  流动性限制: {limited_n}只 (单日≤日均成交量5%)")

        # 滑点估算 (按市值分档)
        if prices is not None:
            slippage_rates = estimate_slippage(prices)
            if slippage_rates is not None:
                min_sl, max_sl = np.min(slippage_rates), np.max(slippage_rates)
                print(f"  滑点范围: {min_sl*10000:.0f}~{max_sl*10000:.0f}bps")
    else:
        print(f"\n  注意: 无日线数据，跳过涨跌停/停牌/流动性检测")

    # ── 4. 加载行业映射 ────────────────────────────────────────
    sector_map = None
    if use_industry_constraint or use_factor_neutralization:
        sector_map = load_sector_map(candidates)
        n_mapped = sum(1 for t in candidates if sector_map.get(t, "其他") != "其他")
        sectors_found = len(set(sector_map.get(t, "其他") for t in candidates))
        print(f"  行业映射: {n_mapped}/{len(candidates)} 只已分类, {sectors_found} 个行业")

    # ── 5. 预期收益 ────────────────────────────────────────────
    if not args.no_factors:
        print("\n计算多因子预期收益...")
        # 因子中性化: 对 SIZE(4) 和 VOL(1) 做行业中性化
        neutralize = [1, 4] if (use_factor_neutralization and sector_map) else None
        factor_raw = compute_factor_scores(
            data["returns"], prices=prices,
            tickers=candidates, sector_map=sector_map,
            neutralize_factors=neutralize,
        )
        # 中性化后的列 (1=SIZE, 4=VOL) 已标准化, 跳过 cross_section_zscore
        skip_cols = {1, 4} if neutralize else None
        factor_z = cross_section_zscore(factor_raw, skip_cols=skip_cols)

        # ── 因子权重 (Phase 4: ICIR or equal) ────────────────────
        fw_cfg = config.get("factor_weighting")
        fw_method = fw_cfg.get("method", "equal") if fw_cfg else "equal"
        ic_report_rows = None
        factor_weights = None  # None → composite_expected_return 用等权

        if fw_method == "icir":
            from src.factor_ic import (
                FACTOR_REQUIRES_ONLY_RETURNS, FACTOR_NAMES,
                compute_factor_ic_series, compute_icir_weights,
                build_ic_report, build_fallback_ic_report,
            )
            n_assets = factor_z.shape[0]
            min_assets = int(fw_cfg.get("min_assets_for_ic", 20))
            min_periods = int(fw_cfg.get("min_ic_periods", 6))
            ic_lookback = int(fw_cfg.get("ic_lookback_periods", 12))
            fwd_days = int(fw_cfg.get("forward_return_days", 20))
            lb_days = int(fw_cfg.get("lookback_days", 252))
            allow_neg = bool(fw_cfg.get("allow_negative_ic", False))

            if n_assets < min_assets:
                fb_reason = (
                    f"n_assets ({n_assets}) < min_assets_for_ic ({min_assets})"
                )
                ic_report_rows = build_fallback_ic_report(
                    FACTOR_NAMES, n_assets, fb_reason,
                )
                print(f"  因子权重: ICIR → fallback equal ({fb_reason})")
            else:
                ic_data = compute_factor_ic_series(
                    data["returns"],
                    date_labels=data.get("dates"),
                    ic_lookback_periods=ic_lookback,
                    forward_return_days=fwd_days,
                    lookback_days=lb_days,
                    min_assets_per_period=min_assets,
                    factor_names=FACTOR_NAMES,
                    factor_valid_mask=FACTOR_REQUIRES_ONLY_RETURNS,
                )
                w_info = compute_icir_weights(
                    ic_data["ic_matrix"],
                    factor_valid_mask=FACTOR_REQUIRES_ONLY_RETURNS,
                    allow_negative_ic=allow_neg,
                    min_ic_periods=min_periods,
                )
                if w_info["fallback"]:
                    factor_weights = None
                    print(f"  因子权重: ICIR → fallback equal ({w_info['fallback_reason']})")
                else:
                    factor_weights = w_info["weights"]
                    w_str = ", ".join(
                        f"{n}:{w:.3f}" for n, w in zip(FACTOR_NAMES, factor_weights)
                        if w > 0.001
                    )
                    print(f"  因子权重: ICIR ({w_str})")
                ic_report_rows = build_ic_report(
                    ic_data, w_info, FACTOR_NAMES,
                    date_labels=data.get("dates"),
                )
        else:
            fw_method = "equal"

        mu = composite_expected_return(factor_z, weights=factor_weights)

        if neutralize:
            print(f"  因子模型: 动量/波动率/价值/质量/市值 {fw_method}合成")
            print(f"  行业中性化: SIZE + VOL 因子已行业内 z-score 标准化")
        else:
            print(f"  因子模型: 动量/波动率/价值/质量/市值 {fw_method}合成 (无中性化)")
    else:
        mu = data["mu"]
        factor_z = None
        ic_report_rows = None
        print(f"\n  使用历史均值收益 (无因子模型)")

    # ── 4b. 预期收益收缩 (Phase 3) ──────────────────────────────
    er_cfg = config.get("expected_return")
    if er_cfg is None:
        print(f"\n预期收益: 无配置，保持原始估计 (legacy)")
    elif er_cfg.get("method", "shrinkage") == "shrinkage":
        lm = er_cfg.get("shrink_strength", 0.3)
        fa_enabled = er_cfg.get("frequency_alignment", {}).get("enabled", True)
        fa_suffix = " + 频率对齐" if fa_enabled else ""
        print(f"\n预期收益收缩: λ={lm}, base={er_cfg.get('base_return', 'cross_sectional_mean')}{fa_suffix}")
    else:
        print(f"\n预期收益: method=none (不做收缩)")

    mu_final, er_report = shrink_expected_returns(
        mu, config, returns=data.get("returns"), factor_scores=factor_z,
        tickers=candidates,
    )
    if er_report and (er_cfg is not None and er_cfg.get("report", True)):
        write_expected_return_report(er_report, args.output)

    # ── 5b. target_return 解析 (手动 / auto) ──────────────────────
    target_return, target_return_info = _resolve_target_return(config, mu_final)
    config["parameters"]["target_return"] = target_return

    # ── 5c. 因子IC报告 (Phase 4) ──────────────────────────────────
    if ic_report_rows:
        from src.factor_ic import write_ic_report
        write_ic_report(ic_report_rows, args.output)

    # ── 6. 动态权重上限 ─────────────────────────────────────────
    lowers, uppers = dynamic_weight_bounds(
        data["returns"],
        base_lower=config["parameters"]["weight_lower"],
        base_upper=config["parameters"]["weight_upper"],
        vol_penalty=True,
    )
    print(f"  动态个股权重上限: {np.min(uppers):.0%} ~ {np.max(uppers):.0%}")

    # ── 7. 优化 ────────────────────────────────────────────────
    print("\n构建持仓映射...")
    wmap = build_wmap(candidates, config)

    # 准备日收益数据 (最大回撤约束用, 取最近250个交易日)
    daily_returns_for_dd = None
    if max_dd_limit is not None:
        n_days = data["returns"].shape[0]
        dd_window = min(250, n_days)
        daily_returns_for_dd = data["returns"][-dd_window:, :]

    # ── 7a. 约束预检诊断 (Phase 5) ──────────────────────────────
    from src.diagnostics import (
        diagnose_pool, diagnose_weight_math, diagnose_single_stocks,
        diagnose_industry, diagnose_integer_lots,
        build_diagnostics, generate_suggestions,
        write_diagnostics_json, write_diagnostics_txt,
    )

    A = config["portfolio"]["total_asset_value"]
    base_lower = config["parameters"]["weight_lower"]
    base_upper = config["parameters"]["weight_upper"]

    rejected_dict = {}
    if daily_data is not None:
        try:
            _, rejected_dict = filter_universe(
                _candidates_to_codes(candidates), daily_data)
        except Exception:
            pass

    pool_diag = diagnose_pool(candidates, candidates, rejected_dict, kmax)
    weight_diag = diagnose_weight_math(kmax, base_lower, base_upper,
                                       target_return_info=target_return_info)
    stock_diag = diagnose_single_stocks(
        candidates, daily_returns_for_dd, prices, A, base_lower, max_dd_limit,
    )
    industry_diag = diagnose_industry(
        candidates, sector_map, kmax, not use_industry_constraint,
    )
    lots_diag = diagnose_integer_lots(candidates, config, prices)

    # ── 7b. 执行优化 ────────────────────────────────────────────
    print(f"求解最优组合 (KMAX={kmax})...")

    if max_dd_limit is not None:
        print(f"  最大回撤约束: ≤{max_dd_limit:.0%} (基于最近{dd_window}个交易日)")

    result = optimize(mu_final, sigma, wmap, config, prices=prices,
                       weight_upper_arr=uppers, weight_lower_arr=lowers,
                       sector_map=sector_map,
                       daily_returns=daily_returns_for_dd,
                       max_drawdown_limit=max_dd_limit,
                       no_industry_constraint=not use_industry_constraint,
                       return_diagnostics=True)

    # ── 7c. 诊断汇总 ────────────────────────────────────────────
    opt_stats = result.get("optimizer_stats") if isinstance(result, dict) else None
    suggestions = generate_suggestions(
        pool_diag, weight_diag, stock_diag, industry_diag, lots_diag, opt_stats,
    )
    diag = build_diagnostics(
        pool_diag, weight_diag, stock_diag, industry_diag, lots_diag,
        opt_stats, suggestions,
    )

    if result is None or (isinstance(result, dict) and result.get("status") == "infeasible"):
        # ── 不可行: 输出详细 txt + json ────────────────────────
        diag["status"] = "infeasible"
        write_diagnostics_txt(diag, args.output)
        write_diagnostics_json(diag, args.output)
        # 打印简洁失败原因
        if opt_stats:
            dd_r = opt_stats.get("dd_rejected", 0)
            wt_r = opt_stats.get("weight_rejected", 0)
            tg_r = opt_stats.get("target_rejected", 0)
            ind_r = opt_stats.get("industry_rejected", 0)
            total_s = opt_stats.get("total_subsets", 0)
            parts = []
            if wt_r > 0:
                parts.append(f"weight bounds ({wt_r})")
            if tg_r > 0:
                parts.append(f"target return ({tg_r})")
            if dd_r > 0:
                parts.append(f"max drawdown ({dd_r})")
            if ind_r > 0:
                parts.append(f"industry ({ind_r})")
            if parts:
                print(f"  拒绝分布 (共{total_s}子集): {', '.join(parts)}")
        if weight_diag.get("messages"):
            for m in weight_diag["messages"]:
                print(f"  权重冲突: {m}")
        if stock_diag.get("all_drawdown_fail") and stock_diag.get("drawdown_threshold") is not None:
            print(f"  单票: 无候选满足 max_drawdown ≤ {max_dd_limit:.0%}")
        sys.exit("错误: 在给定约束下未找到可行解。详见 output/constraint_diagnostics.txt")
    else:
        # ── 可行: 输出简版 txt + json ──────────────────────────
        diag["status"] = "feasible"
        write_diagnostics_json(diag, args.output)
        write_diagnostics_txt(diag, args.output)

    # ── 7.5 实盘交易指令修复 (涨跌停/停牌/流动性/现金/权重) ──
    if prices is not None:
        print("\n修复交易指令 (涨跌停/停牌/流动性/现金约束)...")
        result = repair_trade_orders(
            result, config, prices,
            limit_up=limit_up, limit_down=limit_down, suspended=suspended_set,
            liquidity_max_lots=liquidity_max_lots, slippage_rates=slippage_rates,
            daily_data=daily_data, sector_map=sector_map,
        )

        # 统计修复结果
        details = result.get("trade_details", [])
        untradeable = [d for d in details if not d["tradeable"]]
        if untradeable:
            print(f"  ⚠ {len(untradeable)} 只股票不可交易:")
            for d in untradeable:
                print(f"    - {d['ticker']:8s}: {d['untradeable_reason']}")
        else:
            print(f"  ✓ 所有交易指令可执行")

        buys = [d for d in details if d["action"] == "买入"]
        sells = [d for d in details if d["action"] == "卖出"]
        print(f"  买入: {len(buys)}笔, 卖出: {len(sells)}笔")
        print(f"  买入总成本: ¥{result.get('total_buy_cost', 0):,.2f}  "
              f"(含佣金/过户费/滑点)")
        print(f"  卖出回笼: ¥{result.get('total_sell_proceeds', 0):,.2f}  "
              f"(扣除佣金/印花税/过户费/滑点)")

    # ── 8. 约束验证与日志 ──────────────────────────────────────
    w_full = result["weights_full"]
    held_mask = w_full > 0.001
    held_tickers = [candidates[i] for i in range(len(candidates)) if held_mask[i]]
    held_weights = w_full[held_mask]

    # 行业分布
    if sector_map and len(held_tickers) > 0:
        print_industry_distribution(held_tickers, held_weights, sector_map,
                                     title="最终组合行业分布")

    # 最大回撤
    if "max_drawdown" in result and result["max_drawdown"] != 0.0:
        mdd_val = result["max_drawdown"]
        status = "✓" if abs(mdd_val) <= max_dd_limit else "⚠"
        print(f"\n  组合最大回撤: {mdd_val:.2%} {status}"
              f"  (约束: ≤{max_dd_limit:.0%})")
    elif daily_returns_for_dd is not None:
        mdd_val = compute_portfolio_max_drawdown(daily_returns_for_dd, w_full)
        status = "✓" if abs(mdd_val) <= (max_dd_limit or 0.20) else "⚠"
        print(f"\n  组合最大回撤: {mdd_val:.2%} {status}")

    # 因子暴露
    if factor_z is not None and len(held_tickers) > 0:
        # 构建基准暴露 (等权组合的因子暴露作为近似基准)
        eq_weights = np.ones(len(candidates)) / len(candidates)
        benchmark_exp = compute_factor_exposures(factor_z, eq_weights)
        print_factor_exposures(factor_z, w_full, benchmark_exposures=benchmark_exp)

    # 综合约束检查
    violations = validate_portfolio(
        candidates, w_full, config,
        daily_data=None, returns=data["returns"],
        sector_map=sector_map,
    )
    if violations:
        print(f"\n  约束警告 ({len(violations)}项):")
        for v in violations[:5]:
            print(f"    - {v}")
    else:
        print(f"\n  ✓ 所有约束检查通过")

    # ── 9. 生成报告 ────────────────────────────────────────────
    print("\n生成报告...")
    metadata = _build_metadata(args, data, candidates, prices)
    generate(result, config, args.output, prices=prices, metadata=metadata)

    # ── 10. 滚动回测 ───────────────────────────────────────────
    if args.backtest:
        print("\n运行 Walk-Forward 滚动回测...")
        bt_prices = prices if prices is not None else np.full(
            len(candidates), np.nan)
        bt_result = walk_forward(
            data["returns"], candidates, config,
            prices=bt_prices,
            train_months=min(args.train_months, data["returns"].shape[0] // 2),
            test_months=3, step_months=3,
        )
        if bt_result is not None:
            print_backtest_summary(bt_result)
            write_backtest_report(bt_result, args.output)
        else:
            print("  数据不足以进行滚动回测")
    else:
        print("\n(提示: 加 --backtest 运行滚动回测)")


def _resolve_prices(prices_dict, data_path, candidates):
    if prices_dict:
        from src.fetcher import STOCK_DB
        ticker_to_price = {}
        for code, price in prices_dict.items():
            ticker = STOCK_DB.get(code, code)
            ticker_to_price[ticker] = price
        return np.array([ticker_to_price.get(t, np.nan) for t in candidates])

    prices_path = os.path.join(os.path.dirname(data_path) or SCRIPT_DIR,
                               "prices.json")
    return read_latest_prices(prices_path, candidates)


def _build_metadata(args, data, candidates, prices):
    """Build provenance metadata for results.json."""
    import os as _os
    data_file = getattr(args, "data", None) or "fetched_data.xlsx"
    n_prices = 0 if prices is None else int((~np.isnan(prices)).sum())
    price_source = "prices.json" if n_prices > 0 else "none"

    return {
        "price_source": price_source,
        "price_date": data.get("dates", [None])[-1] if data.get("dates") else None,
        "data_file": _os.path.basename(data_file),
        "n_trading_days": len(data.get("dates", [])),
        "n_candidates": len(candidates),
        "n_prices_available": n_prices,
    }


def _run_fetcher(args, candidates):
    """通过 Data Cache Layer 更新缓存，生成派生文件。

    候选池由调用方提供 (可能来自动态池)。
    数据流:
        网络 → raw cache  ─→ prices.json (真实价格)
        网络 → qfq cache  ─→ fetched_data.xlsx (收益率矩阵)
                           ─→ fetched_ohlcv.csv  (adjust_type=qfq)

    prices_dict 必须来自 raw cache，不可用 qfq 价格计算真实交易金额。
    """
    from src.fetcher import STOCK_DB, TICKER_TO_CODE

    if args.stocks:
        codes = [s.strip() for s in args.stocks.split(",")]
    else:
        codes = [TICKER_TO_CODE.get(t, t) for t in candidates
                 if TICKER_TO_CODE.get(t)]

    if not codes:
        codes = list(STOCK_DB.keys())

    print(f"更新 {len(codes)} 只股票数据缓存 (最多 {args.months} 个月历史)...")

    # 调用 Data Cache Layer 更新 raw/qfq 缓存，生成所有派生文件
    from update_data import update_all
    result = update_all(
        config_path=args.config,
        codes=codes,
        full_refresh=False,
        months=args.months,
        dry_run=False,
    )

    data_path = result["data_path"]
    prices_dict = result["prices_dict"]
    daily_data = result["daily_data"]

    # 验证数据充足性
    if daily_data is None or len(daily_data) < 2:
        sys.exit("错误: 缓存更新后股票数据不足 (<2)")

    # 检查 fetched_data.xlsx 的交易日数
    from src.data_store import load_cache
    qfq_path = result.get("qfq_cache_path",
                          os.path.join(SCRIPT_DIR, "data/normalized/daily_ohlcv_qfq.csv"))
    qfq_df = load_cache(qfq_path)
    if qfq_df is not None and not qfq_df.empty:
        from src.data_store import build_daily_returns_from_cache
        ret_df, dates_list, _ = build_daily_returns_from_cache(qfq_df, codes)
        if len(dates_list) < 250:
            sys.exit(f"错误: 日线数据不足 ({len(dates_list)} 个交易日)，至少需要250个交易日（1年）")

    print(f"  已保存: {data_path}")
    print(f"  prices.json 来自 raw cache (真实价格)，非 qfq 价格")
    return data_path, prices_dict, daily_data


def _candidates_to_codes(candidates):
    from src.fetcher import TICKER_TO_CODE
    return [TICKER_TO_CODE.get(t, t) for t in candidates]


def _code_to_ticker(code):
    from src.fetcher import STOCK_DB
    return STOCK_DB.get(code, code)


if __name__ == "__main__":
    main()
