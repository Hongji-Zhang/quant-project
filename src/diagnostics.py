"""
Phase 5: Constraint feasibility diagnostics

当 optimizer 无可行解时，输出五层诊断报告：
  Layer 0: 候选池 — n vs KMAX, 过滤统计
  Layer 1: 权重数学 — KMAX×U < 1, required_min_positions, k×L > 1
  Layer 2: 单票 — drawdown, 一手金额, 最低权重手数
  Layer 3: 行业 — sector weight capacity, 行业数 vs KMAX
  Layer 4: 整数手 — 最便宜一手, 资金可行性

优化成功时输出简版 txt + json；失败时输出详细版 txt + json。
不自动放松约束，只输出建议。
"""
import os
import json
import numpy as np
from datetime import datetime


# ═══════════════════════════════════════════════════════════════
# Layer 0: Pool diagnostics
# ═══════════════════════════════════════════════════════════════

def diagnose_pool(candidates, filtered_candidates=None, rejected=None, kmax=5):
    """候选池层面诊断。"""
    n_candidates = len(candidates) if candidates else 0
    n_filtered = len(rejected) if rejected else 0
    n_tradeable = n_candidates - n_filtered

    rejected_detail = {}
    if rejected:
        rejected_detail = {str(k): str(v) for k, v in rejected.items()}

    return {
        "n_candidates": n_candidates,
        "n_tradeable": n_tradeable,
        "n_filtered": n_filtered,
        "filtered": rejected_detail,
        "n_vs_kmax_ok": n_tradeable >= kmax,
        "n_lt_2": n_tradeable < 2,
        "summary": (
            f"候选 {n_candidates} 只, 可交易 {n_tradeable} 只, "
            f"被过滤 {n_filtered} 只"
        ),
    }


# ═══════════════════════════════════════════════════════════════
# Layer 1: Weight math diagnostics
# ═══════════════════════════════════════════════════════════════

def diagnose_weight_math(kmax, weight_lower, weight_upper, min_invested_ratio=0.0,
                         target_return_info=None):
    """权重约束数学可行性检查。

    核心逻辑:
      required_min_positions = ceil(1 / weight_upper)
      需要存在 k 满足:
        required_min_positions <= k <= KMAX
      并且 k * weight_lower <= 1

    注: optimizer 对 k=1 有特殊规则 (放宽 upper bound 到 1.0).
    """
    req_min = max(1, int(np.ceil(1.0 / max(weight_upper, 1e-8))))
    kmax_times_upper = kmax * weight_upper
    kmax_upper_lt_1 = kmax_times_upper < 1.0 - 1e-6
    req_min_gt_kmax = req_min > kmax

    # lower_conflict_at_req_min 始终计算 (不受 req_min>kmax 影响)
    lower_conflict_at_req_min = req_min * weight_lower > 1.0 + 1e-6

    # 检查是否存在可行的 k
    feasible_k_exists = False
    best_k = None
    for k in range(req_min, kmax + 1):
        if k * weight_lower <= 1.0 + 1e-6:
            feasible_k_exists = True
            best_k = k
            break

    messages = []
    if req_min_gt_kmax:
        messages.append(
            f"weight_upper={weight_upper:.0%} 与 KMAX={kmax} 冲突: "
            f"ceil(1/{weight_upper:.0%})={req_min} > KMAX={kmax}. "
            f"需要至少 {req_min} 只股票才能满仓, 但 KMAX 只允许 {kmax} 只."
        )
    if lower_conflict_at_req_min:
        messages.append(
            f"weight_lower={weight_lower:.0%} 与 required_min_positions={req_min} 冲突: "
            f"{req_min} × {weight_lower:.0%} = {req_min*weight_lower:.0%} > 100%"
        )
    if not feasible_k_exists and not req_min_gt_kmax:
        messages.append(
            f"weight_lower={weight_lower:.0%} 过高: "
            f"在 k={req_min}..{kmax} 范围内无可行持股数"
        )

    # 最低投资比例可行性检查
    min_inv_ok = True
    req_for_min_inv = 0
    if min_invested_ratio > 0:
        kmax_upper_vs_min_inv = kmax * weight_upper >= min_invested_ratio - 1e-6
        req_for_min_inv = max(1, int(np.ceil(min_invested_ratio / max(weight_upper, 1e-8))))
        req_for_min_inv_gt_kmax = req_for_min_inv > kmax
        min_inv_ok = kmax_upper_vs_min_inv and not req_for_min_inv_gt_kmax

        if not kmax_upper_vs_min_inv:
            messages.append(
                f"min_invested_ratio={min_invested_ratio:.0%} 与 KMAX×weight_upper 冲突: "
                f"KMAX={kmax} × {weight_upper:.0%} = {kmax*weight_upper:.0%} < {min_invested_ratio:.0%}. "
                f"即使满仓上限也无法达到最低投资比例."
            )
        if req_for_min_inv_gt_kmax:
            messages.append(
                f"min_invested_ratio={min_invested_ratio:.0%} 需要至少 {req_for_min_inv} 只股票 "
                f"(≥ ceil({min_invested_ratio:.0%}/{weight_upper:.0%})), "
                f"但 KMAX={kmax}"
            )

    return {
        "kmax": kmax,
        "weight_lower": weight_lower,
        "weight_upper": weight_upper,
        "kmax_times_upper": round(kmax_times_upper, 4),
        "kmax_upper_lt_1": kmax_upper_lt_1,
        "required_min_positions": req_min,
        "required_min_positions_gt_kmax": req_min_gt_kmax,
        "lower_bound_conflict_at_min_positions": lower_conflict_at_req_min,
        "feasible_k_exists": feasible_k_exists,
        "best_feasible_k": best_k,
        "k1_special_case_note": (
            "optimizer allows k=1 without upper bound; "
            "multi-stock (k≥2) requires U ≥ 1/KMAX"
        ),
        "min_invested_ratio": min_invested_ratio,
        "min_invested_ratio_enabled": min_invested_ratio > 0,
        "min_invested_vs_kmax_upper_ok": min_inv_ok if min_invested_ratio > 0 else True,
        "required_positions_for_min_invested": req_for_min_inv,
        "target_return_mode": target_return_info.get("mode", "manual") if target_return_info else "manual",
        "target_return": target_return_info.get("value") if target_return_info else None,
        "target_return_quantile": target_return_info.get("quantile") if target_return_info else None,
        "target_return_floor": target_return_info.get("floor") if target_return_info else None,
        "target_return_cap": target_return_info.get("cap") if target_return_info else None,
        "mu_final_summary": target_return_info.get("mu_summary") if target_return_info else None,
        "messages": messages,
        "summary": (
            f"KMAX={kmax}, L={weight_lower:.0%}, U={weight_upper:.0%}, "
            f"KMAX×U={kmax_times_upper:.0%}, "
            f"ceil(1/U)={req_min}"
            + (f" > KMAX (冲突)" if req_min_gt_kmax else f" ≤ KMAX (ok)")
        ),
    }


# ═══════════════════════════════════════════════════════════════
# Layer 2: Single-stock diagnostics
# ═══════════════════════════════════════════════════════════════

LOT_SIZE = 100


def diagnose_single_stocks(candidates, daily_returns, prices,
                           total_asset, weight_lower, max_dd_limit):
    """单票层面诊断: drawdown, 一手金额, 最低权重手数。

    注意: 个股 max_drawdown 超标不代表组合层面一定不可行。
    组合分散后 portfolio max_drawdown 可能低于单票 max_drawdown.
    """
    N = len(candidates)
    per_stock = []

    for i in range(N):
        tkr = candidates[i] if i < len(candidates) else f"stock_{i}"

        # 单票 drawdown
        dd_val = 0.0
        dd_ok = True
        if daily_returns is not None and i < daily_returns.shape[1]:
            col = daily_returns[:, i]
            col = col[~np.isnan(col)]
            if len(col) >= 5:
                cum = np.cumprod(1.0 + col)
                peak = np.maximum.accumulate(cum)
                dd_val = float(np.min(cum / peak - 1.0))
        if max_dd_limit is not None:
            dd_ok = abs(dd_val) <= max_dd_limit + 1e-6

        # 一手/整数手
        px = float(prices[i]) if prices is not None and not np.isnan(prices[i]) else 0.0
        one_lot_cost = LOT_SIZE * px if px > 0 else 0.0
        max_buyable = int(total_asset / one_lot_cost) if one_lot_cost > 0 else 0
        min_lots_for_lower = int(np.ceil(
            weight_lower * total_asset / one_lot_cost
        )) if one_lot_cost > 0 else 999999
        can_afford = one_lot_cost > 0 and one_lot_cost <= total_asset
        can_meet_min = one_lot_cost > 0 and min_lots_for_lower <= max_buyable

        per_stock.append({
            "ticker": tkr,
            "max_drawdown": round(dd_val, 4),
            "drawdown_ok": dd_ok,
            "one_lot_cost": round(one_lot_cost, 2),
            "min_lots_for_weight_lower": min_lots_for_lower,
            "max_buyable_lots": max_buyable,
            "can_afford_one_lot": can_afford,
            "can_meet_min_weight": can_meet_min,
        })

    n_dd_ok = sum(1 for s in per_stock if s["drawdown_ok"])
    n_dd_fail = N - n_dd_ok
    all_dd_fail = n_dd_ok == 0 and max_dd_limit is not None
    any_affordable = any(s["can_afford_one_lot"] for s in per_stock)
    any_meets_min = any(s["can_meet_min_weight"] for s in per_stock)

    dd_note = (
        "Single-stock drawdown check only. "
        "Portfolio diversification may reduce combined drawdown. "
        "See optimizer_stats for portfolio-level rejection counts."
    ) if max_dd_limit is not None else ""

    return {
        "per_stock": per_stock,
        "n_drawdown_ok": n_dd_ok,
        "n_drawdown_fail": n_dd_fail,
        "all_drawdown_fail": all_dd_fail,
        "any_stock_affordable": any_affordable,
        "any_stock_meets_min_weight": any_meets_min,
        "drawdown_threshold": max_dd_limit,
        "drawdown_note": dd_note,
        "summary": (
            f"单票 drawdown ≤{max_dd_limit:.0%}: {n_dd_ok}/{N} 只通过"
            if max_dd_limit is not None
            else f"无 drawdown 约束"
        ),
    }


# ═══════════════════════════════════════════════════════════════
# Layer 3: Industry diagnostics
# ═══════════════════════════════════════════════════════════════

def diagnose_industry(candidates, sector_map, kmax, no_industry_constraint=False):
    """行业约束可行性检查。

    检查:
      - 行业数是否足够填充 KMAX
      - 行业权重容量: n_sectors × cap < 100% ?
    """
    if no_industry_constraint or sector_map is None:
        return {
            "enabled": False,
            "n_sectors": 0,
            "stock_count_per_sector": {},
            "max_weight_per_sector": 0.25,
            "max_stocks_per_sector": 3,
            "sector_weight_capacity": 1.0,
            "sector_weight_capacity_lt_1": False,
            "sectors_vs_kmax_ok": True,
            "can_fill_kmax": True,
            "summary": "行业约束: 关闭",
        }

    cap_weight = 0.25
    cap_stocks = 3
    sector_counts = {}
    for t in candidates:
        sec = sector_map.get(t, "其他")
        sector_counts[sec] = sector_counts.get(sec, 0) + 1

    n_sectors = len(sector_counts)
    # 每个行业最多 cap_stocks 只, 总共最多 n_sectors * cap_stocks
    max_possible_stocks = sum(min(v, cap_stocks) for v in sector_counts.values())
    can_fill_kmax = max_possible_stocks >= kmax
    sectors_vs_kmax_ok = n_sectors >= kmax

    sector_weight_capacity = n_sectors * cap_weight if n_sectors > 0 else 0.0
    capacity_lt_1 = sector_weight_capacity < 1.0 - 1e-6

    msgs = []
    if not can_fill_kmax:
        msgs.append(
            f"行业约束导致最多可选 {max_possible_stocks} 只 "
            f"(每行业 ≤{cap_stocks} 只), 无法满足 KMAX={kmax}"
        )
    if capacity_lt_1:
        msgs.append(
            f"行业权重容量不足: {n_sectors} 个行业 × {cap_weight:.0%} = "
            f"{sector_weight_capacity:.0%} < 100%. "
            f"即使每个行业投满也无法满仓."
        )

    return {
        "enabled": True,
        "n_sectors": n_sectors,
        "stock_count_per_sector": sector_counts,
        "max_weight_per_sector": cap_weight,
        "max_stocks_per_sector": cap_stocks,
        "max_possible_stocks": max_possible_stocks,
        "sectors_vs_kmax_ok": sectors_vs_kmax_ok,
        "can_fill_kmax": can_fill_kmax,
        "sector_weight_capacity": round(sector_weight_capacity, 4),
        "sector_weight_capacity_lt_1": capacity_lt_1,
        "messages": msgs,
        "summary": (
            f"行业约束: {n_sectors} 个行业, 最多 {max_possible_stocks} 只持股, "
            f"权重容量 {sector_weight_capacity:.0%}"
        ),
    }


# ═══════════════════════════════════════════════════════════════
# Layer 4: Integer lots diagnostics
# ═══════════════════════════════════════════════════════════════

def diagnose_integer_lots(candidates, config, prices):
    """整数手/现金可行性检查。"""
    if prices is None:
        return {"enabled": False, "summary": "整数手检查: 关闭 (无价格数据)"}

    A = float(config["portfolio"]["total_asset_value"])
    per_stock = []
    min_cost = float("inf")
    cheapest = ""
    max_cost = 0.0
    n_with_price = 0

    for i, t in enumerate(candidates):
        px = float(prices[i]) if not np.isnan(prices[i]) else 0.0
        cost = LOT_SIZE * px if px > 0 else 0.0
        if cost > 0:
            n_with_price += 1
            if cost < min_cost:
                min_cost = cost
                cheapest = t
            if cost > max_cost:
                max_cost = cost
        per_stock.append({
            "ticker": t,
            "price": round(px, 2),
            "one_lot_cost": round(cost, 2),
        })

    # 最低投资比例可行性检查
    params = config.get("parameters", {})
    min_inv_ratio = float(params.get("min_invested_ratio", 0.0))
    min_inv_enabled = min_inv_ratio > 0
    kmax = int(params.get("kmax", 5))
    weight_upper = float(params.get("weight_upper", 0.22))
    min_inv_feasible = True
    req_positions_for_min_inv = 0
    if min_inv_enabled:
        kmax_upper_vs_min_inv = kmax * weight_upper >= min_inv_ratio - 1e-6
        req_positions_for_min_inv = max(1, int(np.ceil(min_inv_ratio / max(weight_upper, 1e-8))))
        req_pos_gt_kmax = req_positions_for_min_inv > kmax
        min_inv_feasible = kmax_upper_vs_min_inv and not req_pos_gt_kmax

    return {
        "enabled": True,
        "total_asset": A,
        "n_with_price": n_with_price,
        "min_one_lot_cost": round(min_cost, 2),
        "max_one_lot_cost": round(max_cost, 2),
        "cheapest_ticker": cheapest,
        "any_stock_affordable": min_cost <= A if n_with_price > 0 else False,
        "min_invested_ratio": min_inv_ratio,
        "min_invested_ratio_enabled": min_inv_enabled,
        "min_invested_feasible": min_inv_feasible,
        "required_positions_for_min_invested": req_positions_for_min_inv,
        "kmax": kmax,
        "per_stock": per_stock,
        "summary": (
            f"整数手: {n_with_price}/{len(candidates)} 只有价格, "
            f"最便宜一手 {cheapest} {min_cost:.0f}元"
            if n_with_price > 0
            else "整数手: 无有效价格"
        ),
    }


# ═══════════════════════════════════════════════════════════════
# Suggestions
# ═══════════════════════════════════════════════════════════════

def generate_suggestions(pool, weight, stocks, industry, lots, opt_stats):
    """根据诊断结果生成建议。不自动修改 config。"""
    suggestions = []

    # Pool
    if not pool["n_vs_kmax_ok"]:
        suggestions.append(
            f"候选池不足: {pool['n_tradeable']} 只可用, 但 KMAX 要求至少 "
            f"{pool['n_tradeable']} 只. 建议增加候选池或使用 --fetch + 动态池."
        )
    if pool["n_lt_2"]:
        suggestions.append("候选池 < 2 只, 无法构建任何组合.")

    # Weight
    if weight["required_min_positions_gt_kmax"]:
        suggestions.append(
            f"weight_upper={weight['weight_upper']:.0%} 与 KMAX={weight['kmax']} "
            f"数学冲突: ceil(1/U)={weight['required_min_positions']} > KMAX. "
            f"建议提高 weight_upper 至 ≥{1.0/weight['kmax']:.0%} 或提高 KMAX."
        )
    if weight["lower_bound_conflict_at_min_positions"]:
        suggestions.append(
            f"weight_lower={weight['weight_lower']:.0%} 过高: "
            f"至少需要 {weight['required_min_positions']} 只股票, "
            f"但 {weight['required_min_positions']}×{weight['weight_lower']:.0%} = "
            f"{weight['required_min_positions']*weight['weight_lower']:.0%} > 100%. "
            f"建议降低 weight_lower."
        )
    if not weight["feasible_k_exists"] and not weight["required_min_positions_gt_kmax"]:
        suggestions.append(
            f"weight_lower={weight['weight_lower']:.0%} 过高: 在 "
            f"k={weight['required_min_positions']}..{weight['kmax']} 范围内无可行持股数."
        )

    # Drawdown (single-stock)
    if stocks["all_drawdown_fail"] and stocks["drawdown_threshold"] is not None:
        dd_t = stocks["drawdown_threshold"]
        worst_dd = min(s["max_drawdown"] for s in stocks["per_stock"])
        suggestions.append(
            f"max_drawdown={dd_t:.0%} 过严: {stocks['n_drawdown_fail']}/{len(stocks['per_stock'])} "
            f"只股票超过阈值 (最轻回撤 {worst_dd:.1%}). "
            f"建议放宽至 ≥{abs(worst_dd):.0%}."
        )

    # Drawdown (portfolio-level from optimizer)
    if opt_stats is not None:
        dd_rej = opt_stats.get("dd_rejected", 0)
        feasible = opt_stats.get("feasible_count", 0)
        total = opt_stats.get("total_subsets", 0)
        if dd_rej > 0 and feasible == 0 and total > 0:
            suggestions.append(
                f"Portfolio-level max_drawdown 拒绝所有 {total} 个组合. "
                f"即使组合分散后仍无可行解. 建议放宽 drawdown 阈值."
            )

    # Industry
    if industry["enabled"]:
        if not industry["can_fill_kmax"]:
            suggestions.append(
                f"行业约束导致无法填满 KMAX: 最多可选 {industry['max_possible_stocks']} 只. "
                f"建议关闭行业约束或增加候选行业数."
            )
        if industry["sector_weight_capacity_lt_1"]:
            suggestions.append(
                f"行业权重容量不足: {industry['n_sectors']} 个行业 × "
                f"{industry['max_weight_per_sector']:.0%} = "
                f"{industry['sector_weight_capacity']:.0%} < 100%. "
                f"建议增加候选行业或放宽行业权重上限."
            )

    # Integer lots
    if lots.get("enabled"):
        if not lots.get("any_stock_affordable", True):
            suggestions.append(
                f"资金不足: 最便宜一手需 {lots['min_one_lot_cost']:.0f}元, "
                f"但总资产仅 {lots['total_asset']:.0f}元."
            )
        if lots.get("min_invested_ratio_enabled") and not lots.get("min_invested_feasible", True):
            min_inv = lots.get("min_invested_ratio", 0)
            req_pos = lots.get("required_positions_for_min_invested", 0)
            suggestions.append(
                f"min_invested_ratio={min_inv:.0%} 在数学上不可行: "
                f"需要至少 ceil({min_inv:.0%}/U)={req_pos} 只股票, "
                f"但 KMAX={lots.get('kmax', '?')}. 建议提高 KMAX 或放宽 min_invested_ratio."
            )

    return suggestions


# ═══════════════════════════════════════════════════════════════
# Builder + output
# ═══════════════════════════════════════════════════════════════

def build_diagnostics(pool, weight, stocks, industry, lots, opt_stats, suggestions):
    """汇总所有诊断层为一个 dict."""
    return {
        "status": "pending",  # filled by caller
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pool": pool,
        "weight_math": weight,
        "single_stock": stocks,
        "industry": industry,
        "integer_lots": lots,
        "optimizer_stats": opt_stats,
        "suggestions": suggestions,
    }


def write_diagnostics_json(diag, output_dir):
    """输出 JSON 格式诊断报告."""
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "constraint_diagnostics.json")

    # 清理: NaN → null, inf → string
    def _clean(obj):
        if isinstance(obj, dict):
            return {k: _clean(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_clean(v) for v in obj]
        if isinstance(obj, float):
            if np.isnan(obj):
                return None
            if np.isinf(obj):
                return "inf" if obj > 0 else "-inf"
            return round(obj, 6)
        return obj

    with open(path, "w", encoding="utf-8") as f:
        json.dump(_clean(diag), f, ensure_ascii=False, indent=2)
    print(f"  约束诊断 (JSON): {path}")
    return path


def write_diagnostics_txt(diag, output_dir):
    """输出人类可读诊断报告.

    失败 → 详细版; 可行 → 简版.
    """
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "constraint_diagnostics.txt")
    status = diag.get("status", "unknown").upper()
    is_failure = status == "INFEASIBLE"

    lines = []
    sep = "=" * 60

    lines.append(sep)
    lines.append(f"  约束可行性诊断报告")
    lines.append(f"  状态: {status}")
    lines.append(f"  时间: {diag.get('timestamp', '')}")
    lines.append(sep)

    # ── Pool ────────────────────────────────────────────────
    pool = diag.get("pool", {})
    lines.append("")
    lines.append("[候选池]")
    lines.append(f"  候选: {pool.get('n_candidates', 0)} 只"
                 f"  |  可交易: {pool.get('n_tradeable', 0)} 只"
                 f"  |  被过滤: {pool.get('n_filtered', 0)} 只")
    if pool.get("filtered"):
        for tkr, reason in pool["filtered"].items():
            lines.append(f"    - {tkr}: {reason}")
    ok = "✓" if pool.get("n_vs_kmax_ok", True) else "✗ 冲突"
    lines.append(f"  {ok} 可用股票数 vs KMAX")

    if not pool.get("n_vs_kmax_ok", True) or is_failure:
        lines.append(f"  → {pool.get('summary', '')}")

    # ── Weight math ─────────────────────────────────────────
    w = diag.get("weight_math", {})
    lines.append("")
    lines.append("[权重约束数学检查]")
    lines.append(f"  KMAX: {w.get('kmax')}"
                 f"  |  下限: {w.get('weight_lower', 0):.0%}"
                 f"  |  上限: {w.get('weight_upper', 0):.0%}")
    lines.append(f"  KMAX × 上限 = {w.get('kmax_times_upper', 0):.0%}")
    lines.append(f"  ceil(1/上限) = {w.get('required_min_positions', 0)}"
                 + (f" > KMAX (冲突)" if w.get('required_min_positions_gt_kmax')
                    else " ≤ KMAX (ok)"))
    if w.get("lower_bound_conflict_at_min_positions"):
        req_min = w.get("required_min_positions", 0)
        wl = w.get("weight_lower", 0)
        lines.append(f"  ✗ weight_lower 冲突: {req_min} × {wl:.0%} = {req_min*wl:.0%} > 100%")
    if w.get("min_invested_ratio_enabled"):
        min_inv = w.get("min_invested_ratio", 0)
        ok = "✓" if w.get("min_invested_vs_kmax_upper_ok", True) else "✗ 冲突"
        req_pos = w.get("required_positions_for_min_invested", 0)
        lines.append(f"  {ok} min_invested_ratio={min_inv:.0%}: ceil({min_inv:.0%}/上限)={req_pos}只 ≤ KMAX={w.get('kmax')}")
    if w.get("target_return_mode"):
        tr_mode = w.get("target_return_mode", "manual")
        tr_val = w.get("target_return", 0)
        if tr_mode == "auto":
            tr_q = w.get("target_return_quantile", 0.35)
            tr_floor = w.get("target_return_floor")
            tr_cap = w.get("target_return_cap")
            parts = [f"target_return=auto → {tr_val:.6f} (P{int(tr_q*100)})"]
            if tr_floor is not None:
                parts.append(f"floor={tr_floor}")
            if tr_cap is not None:
                parts.append(f"cap={tr_cap}")
            lines.append(f"  {'✓' if tr_val > 0 else '⚠'} {', '.join(parts)}")
            mu_summ = w.get("mu_final_summary")
            if mu_summ:
                lines.append(f"    μ_final: n={mu_summ.get('n')}  "
                             f"min={mu_summ.get('min', 0):.6f}  "
                             f"P25={mu_summ.get('p25', 0):.6f}  "
                             f"median={mu_summ.get('median', 0):.6f}  "
                             f"P75={mu_summ.get('p75', 0):.6f}  "
                             f"max={mu_summ.get('max', 0):.6f}")
        else:
            lines.append(f"  target_return: {tr_val:.6f} (manual)")
    if w.get("messages"):
        for m in w["messages"]:
            lines.append(f"  → {m}")
    if is_failure:
        lines.append(f"  k=1 特殊规则: {w.get('k1_special_case_note', '')}")

    # ── Single stock ────────────────────────────────────────
    stocks = diag.get("single_stock", {})
    lines.append("")
    lines.append("[单票诊断]")
    if stocks:
        dd_t = stocks.get("drawdown_threshold")
        if dd_t is not None:
            lines.append(f"  drawdown 阈值: ≤{dd_t:.0%}"
                         f"  |  通过: {stocks.get('n_drawdown_ok', 0)}/{len(stocks.get('per_stock', []))} 只")
        for s in stocks.get("per_stock", []):
            flags = []
            if not s.get("drawdown_ok", True):
                flags.append(f"dd={s['max_drawdown']:.1%}")
            if not s.get("can_afford_one_lot", True):
                flags.append("买不起1手")
            elif not s.get("can_meet_min_weight", True):
                flags.append(f"最低权重需{s['min_lots_for_weight_lower']}手")
            flag_str = " ⚠ " + ", ".join(flags) if flags else " ✓"
            lines.append(f"    {s['ticker']:8s}: 1手={s['one_lot_cost']:>8.0f}元, "
                         f"dd={s['max_drawdown']:.1%}{flag_str}")
        if is_failure and stocks.get("drawdown_note"):
            lines.append(f"  → {stocks['drawdown_note']}")
    else:
        lines.append("  (无价格数据)")

    # ── Industry ────────────────────────────────────────────
    ind = diag.get("industry", {})
    lines.append("")
    lines.append("[行业约束]")
    if ind.get("enabled"):
        lines.append(f"  行业数: {ind.get('n_sectors', 0)}"
                     f"  |  每行业最多 {ind.get('max_stocks_per_sector', 3)} 只"
                     f"  |  每行业权重 ≤{ind.get('max_weight_per_sector', 0):.0%}")
        lines.append(f"  最多可选: {ind.get('max_possible_stocks', 0)} 只")
        lines.append(f"  行业权重容量: {ind.get('sector_weight_capacity', 0):.0%}")
        can_fill = "✓" if ind.get("can_fill_kmax", True) else "✗"
        lines.append(f"  {can_fill} 能否填满 KMAX")
        cap_ok = "✓" if not ind.get("sector_weight_capacity_lt_1", False) else "✗ 行业权重容量<100%"
        lines.append(f"  {cap_ok}")
        if ind.get("messages"):
            for m in ind["messages"]:
                lines.append(f"  → {m}")
        lines.append(f"  → {ind.get('summary', '')}")
    else:
        lines.append("  状态: 关闭")

    # ── Integer lots ────────────────────────────────────────
    lots = diag.get("integer_lots", {})
    if lots.get("enabled"):
        lines.append("")
        lines.append("[整数手/现金]")
        lines.append(f"  总资产: {lots.get('total_asset', 0):,.0f} 元")
        lines.append(f"  最便宜一手: {lots.get('cheapest_ticker', '-')} "
                     f"{lots.get('min_one_lot_cost', 0):,.0f} 元")
        lines.append(f"  有价格: {lots.get('n_with_price', 0)} 只")
        afford = "✓" if lots.get("any_stock_affordable", True) else "✗"
        lines.append(f"  {afford} 能否负担至少一手")
        if lots.get("min_invested_ratio_enabled"):
            min_inv = lots.get("min_invested_ratio", 0)
            ok = "✓" if lots.get("min_invested_feasible", True) else "✗ 冲突"
            req_pos = lots.get("required_positions_for_min_invested", 0)
            lines.append(f"  {ok} 最低投资比例: min_invested_ratio={min_inv:.0%} "
                         f"→ 需要 ceil({min_inv:.0%}/上限)={req_pos}只 ≤ KMAX")

    # ── Optimizer stats ─────────────────────────────────────
    opt = diag.get("optimizer_stats")
    if opt:
        lines.append("")
        lines.append("[优化器统计]")
        lines.append(f"  搜索子集: {opt.get('total_subsets', 0)}")
        lines.append(f"  可行: {opt.get('feasible_count', 0)}")
        # Granular rejection breakdown
        dd_r = opt.get('dd_rejected', 0)
        wt_r = opt.get('weight_rejected', 0)
        tg_r = opt.get('target_rejected', 0)
        ind_r = opt.get('industry_rejected', 0)
        slsqp_r = opt.get('slsqp_rejected', 0)
        oth_r = opt.get('other_rejected', 0)
        inv_r = opt.get('invested_ratio_rejected', 0)
        parts = []
        if dd_r > 0:
            parts.append(f"回撤={dd_r}")
        if wt_r > 0:
            parts.append(f"权重={wt_r}")
        if tg_r > 0:
            parts.append(f"目标收益={tg_r}")
        if ind_r > 0:
            parts.append(f"行业={ind_r}")
        if slsqp_r > 0:
            parts.append(f"SLSQP={slsqp_r}")
        if oth_r > 0:
            parts.append(f"其他={oth_r}")
        if inv_r > 0:
            parts.append(f"投资比例={inv_r}")
        if parts:
            lines.append(f"  拒绝分布: {', '.join(parts)}")
        else:
            lines.append(f"  回撤拒绝: {dd_r}")
            lines.append(f"  行业拒绝: {ind_r}")
        tried = opt.get("tried_drawdown_limits", [])
        if tried and len(tried) > 1:
            lines.append(f"  尝试回撤阈值: {[f'{x:.0%}' for x in tried]}")
        if dd_r > 0 and opt.get("feasible_count", 0) == 0:
            total_sub = opt.get("total_subsets", 0)
            if dd_r >= total_sub:
                lines.append(f"  → 所有 {total_sub} 个组合被 portfolio max_drawdown 拒绝")
            else:
                lines.append(f"  → {dd_r} 个组合被 portfolio max_drawdown 拒绝")

    # ── Suggestions ─────────────────────────────────────────
    sugg = diag.get("suggestions", [])
    if sugg and is_failure:
        lines.append("")
        lines.append("[建议]")
        for i, s in enumerate(sugg, 1):
            lines.append(f"  {i}. {s}")

    lines.append("")
    lines.append(sep)
    if not is_failure:
        lines.append("  所有主要约束通过 ✓")

    text = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"  约束诊断 (TXT): {path}")
    return path
