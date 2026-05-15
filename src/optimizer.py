import numpy as np
from scipy.optimize import minimize
from itertools import combinations, product
import sys
import time

LOT_SIZE = 100
MAX_ENUM_COMBOS = 50000


def build_wmap(candidates, config):
    """Build mapped old-holding weights for each new candidate stock."""
    positions = {p["ticker"]: p["market_value"] for p in config["portfolio"]["positions"]}
    total = config["portfolio"]["total_asset_value"]
    mapping = config.get("mapping", {})
    N = len(candidates)
    wmap = np.zeros(N)
    for j, ticker in enumerate(candidates):
        mapped_total = 0.0
        for old_t, new_t in mapping.items():
            if new_t == ticker and old_t in positions:
                mapped_total += positions[old_t] / total
        wmap[j] = mapped_total
    return wmap


def optimize(mu, sigma, wmap, config, prices=None,
             weight_upper_arr=None, weight_lower_arr=None,
             sector_map=None, daily_returns=None,
             max_drawdown_limit=None, no_industry_constraint=False,
             return_diagnostics=False):
    """Find optimal portfolio via brute-force subset enumeration + SLSQP (or integer lots).

    Args:
        mu: (N,) expected monthly returns
        sigma: (N×N) covariance matrix
        wmap: (N,) mapped old weights into new candidate pool
        config: full config dict from holdings.yaml
        prices: (N,) ndarray of latest stock prices, or None for continuous mode
        weight_upper_arr: (N,) ndarray of per-stock max weight, overrides config scalar
        weight_lower_arr: (N,) ndarray of per-stock min weight, overrides config scalar
        sector_map: dict ticker -> sector_name, for industry constraint
        daily_returns: (n_days, N) ndarray of daily returns, for max drawdown constraint
        max_drawdown_limit: float or None, max drawdown limit (e.g. 0.20 = 20%)
        no_industry_constraint: bool, if True skip industry constraint
        return_diagnostics: bool, if True return diagnostic dict on failure instead of None

    Returns:
        dict with optimal weights, tickers, objective, etc., or None if infeasible
    """
    candidates = config["candidates"]

    # 构建行业信息
    stock_sectors = None
    if sector_map and not no_industry_constraint:
        stock_sectors = [sector_map.get(t, "其他") for t in candidates]

    if prices is not None:
        return _optimize_integer(mu, sigma, wmap, config, prices,
                                  weight_upper_arr, weight_lower_arr,
                                  stock_sectors, daily_returns,
                                  max_drawdown_limit, return_diagnostics)

    params = config["parameters"]
    N = len(candidates)
    kmax = params["kmax"]
    cost = params["transaction_cost"]
    rf = params["risk_free_rate"]
    L_base = params["weight_lower"]
    U_base = params["weight_upper"]
    T = params["turnover_max"]
    target = params["target_return"]

    U_arr = weight_upper_arr if weight_upper_arr is not None else np.full(N, U_base)
    L_arr = weight_lower_arr if weight_lower_arr is not None else np.full(N, L_base)

    sigma_reg = sigma + np.eye(N) * 1e-10

    all_subsets = []
    for k in range(1, kmax + 1):
        all_subsets.extend(combinations(range(N), k))

    total_subsets = len(all_subsets)
    if total_subsets > 2000:
        print(f"警告: 组合数={total_subsets}，可能较慢，建议减小KMAX或候选池")

    # 最大回撤自动放宽
    dd_limits = _get_drawdown_limits(max_drawdown_limit)

    for dd_limit in dd_limits:
        if dd_limit != max_drawdown_limit:
            print(f"  最大回撤约束放宽至 {dd_limit:.0%}")

        best_obj = -np.inf
        best_result = None
        feasible_count = 0
        dd_rejected = 0
        industry_rejected = 0

        for si, subset in enumerate(all_subsets):
            k = len(subset)
            idx = list(subset)
            mu_k = mu[idx]
            sigma_k = sigma_reg[np.ix_(idx, idx)]
            wmap_k = wmap[idx]

            # 行业数量约束预检 (快速排除不满足的subset)
            if stock_sectors is not None:
                if not _check_industry_count_pre(idx, stock_sectors, max_count=3):
                    industry_rejected += 1
                    continue

            if k == 1:
                ub = 1.0
            else:
                L_sub = L_arr[list(subset)]
                U_sub = U_arr[list(subset)]
                if np.min(L_sub) < 0 or np.max(U_sub) > 1:
                    continue
                if k * np.min(L_sub) > 1.0 + 1e-6 or k * np.max(U_sub) < 1.0 - 1e-6:
                    continue
                ub_arr = U_sub
                lb_arr = L_sub

            # 预计算该subset的日收益 (最大回撤用)
            daily_sub = daily_returns[:, idx] if daily_returns is not None else None

            if k == 1:
                result = _solve_subset(idx, mu_k, sigma_k, wmap_k, cost, rf,
                                        L_base, ub, T, target, k,
                                        stock_sectors, daily_sub, dd_limit)
            else:
                result = _solve_subset(idx, mu_k, sigma_k, wmap_k, cost, rf,
                                        lb_arr, ub_arr, T, target, k,
                                        stock_sectors, daily_sub, dd_limit)
            if result is not None and "rejection_reasons" not in result:
                feasible_count += 1
                if result["objective"] > best_obj:
                    best_obj = result["objective"]
                    best_result = result
            elif dd_limit is not None and result is not None:
                dd_rejected += 1

        if best_result is not None:
            if dd_limit != max_drawdown_limit:
                print(f"  在放宽约束下找到解 (原约束{max_drawdown_limit:.0%}下无解)")
            break

        if dd_limit is not None and feasible_count == 0 and dd_rejected > 0:
            print(f"  最大回撤≤{dd_limit:.0%}: {dd_rejected}个子集被拒绝, 0个可行")

    if best_result is None:
        if return_diagnostics:
            return {
                "status": "infeasible",
                "optimizer_stats": {
                    "total_subsets": total_subsets,
                    "feasible_count": feasible_count,
                    "dd_rejected": dd_rejected,
                    "industry_rejected": industry_rejected,
                    "tried_drawdown_limits": dd_limits,
                },
            }
        return None

    best_result["tickers"] = [candidates[i] for i in best_result["indices"]]
    weights_full = np.zeros(N)
    for i, idx in enumerate(best_result["indices"]):
        weights_full[idx] = best_result["weights"][i]
    best_result["weights_full"] = weights_full

    return best_result


def _get_drawdown_limits(limit):
    """返回尝试的最大回撤限制列表 [原始值, 放宽值]."""
    if limit is None:
        return [None]
    return [limit, limit * 1.25]


def _check_industry_count_pre(indices, stock_sectors, max_count=3):
    """预检: subset中是否有行业股票数超过上限 (即使未分配权重)。

    如果某个行业在subset中选了超过max_count只股票，
    那么这些股票不可能同时持有 (即使权重很小也超限)。
    提前拒绝这种subset可以加速搜索。
    """
    sector_counts = {}
    for idx in indices:
        sec = stock_sectors[idx]
        sector_counts[sec] = sector_counts.get(sec, 0) + 1
        if sector_counts[sec] > max_count:
            return False
    return True


def _solve_subset(indices, mu_k, sigma_k, wmap_k, cost, rf, L, U, T, target, k,
                  stock_sectors=None, daily_subset=None, max_drawdown_limit=None):
    """Solve continuous optimization for a given stock subset.

    Variables: [w_0..w_{k-1}, dp_0..dp_{k-1}, dm_0..dm_{k-1}]
      w_i: weight of stock i in subset
      dp_i, dm_i: positive/negative deviation from mapped weight (abs decomposition)

    L and U can be scalars (same for all) or arrays (per-stock).
    """
    n_vars = 3 * k

    L_arr = np.broadcast_to(L, k) if np.ndim(L) == 0 else np.asarray(L)
    U_arr = np.broadcast_to(U, k) if np.ndim(U) == 0 else np.asarray(U)

    def objective(x):
        w = x[:k]
        dp = x[k:2*k]
        dm = x[2*k:]
        ret = np.dot(w, mu_k)
        turnover = np.sum(dp + dm)
        risk2 = w @ sigma_k @ w
        if risk2 < 1e-16:
            return -1e10
        return -((ret - cost * turnover - rf) / np.sqrt(risk2))

    constraints = []

    constraints.append({"type": "eq", "fun": lambda x: np.sum(x[:k]) - 1.0})

    for i in range(k):
        constraints.append({
            "type": "eq",
            "fun": (lambda ii: lambda x: x[ii] - wmap_k[ii] - x[k+ii] + x[2*k+ii])(i)
        })

    constraints.append({
        "type": "ineq",
        "fun": lambda x: T - np.sum(x[k:2*k] + x[2*k:])
    })

    constraints.append({
        "type": "ineq",
        "fun": lambda x: np.dot(x[:k], mu_k) - target
    })

    # 行业权重约束 (≤25%)
    if stock_sectors is not None:
        subset_sectors = [stock_sectors[idx] for idx in indices]
        for sector in set(subset_sectors):
            sec_positions = [pos for pos, s in enumerate(subset_sectors) if s == sector]
            if len(sec_positions) >= 1:
                constraints.append({
                    "type": "ineq",
                    "fun": (lambda sp: lambda x: 0.25 - sum(x[p] for p in sp))(sec_positions)
                })

    bounds = [(float(L_arr[i]), float(U_arr[i])) for i in range(k)]
    bounds += [(0.0, T) for _ in range(2*k)]

    fail_reasons = set()

    for init_mode in range(3):
        if init_mode == 0:
            w0 = np.ones(k) / k
        elif init_mode == 1:
            w0 = np.copy(wmap_k)
            if np.sum(w0) < 1e-8:
                w0 = np.ones(k) / k
            else:
                w0 = w0 / np.sum(w0)
        else:
            w0 = np.ones(k) / k
            w0[np.argmax(mu_k)] += 0.3
            w0 = w0 / np.sum(w0)

        dp0 = np.maximum(w0 - wmap_k, 0)
        dm0 = np.maximum(wmap_k - w0, 0)
        x0 = np.concatenate([w0, dp0, dm0])

        res = minimize(
            objective, x0, method="SLSQP",
            bounds=bounds, constraints=constraints,
            options={"maxiter": 10000, "ftol": 1e-14}
        )

        w_opt = res.x[:k]
        w_opt = np.maximum(w_opt, 0)
        w_opt = w_opt / np.sum(w_opt)

        dp_opt = np.maximum(w_opt - wmap_k, 0)
        dm_opt = np.maximum(wmap_k - w_opt, 0)
        turnover = np.sum(dp_opt + dm_opt)

        ret = np.dot(w_opt, mu_k)
        risk2 = w_opt @ sigma_k @ w_opt
        risk = np.sqrt(max(risk2, 1e-16))
        obj = (ret - cost * turnover - rf) / risk

        if abs(np.sum(w_opt) - 1.0) > 1e-3 or ret < target - 1e-3 or turnover > T + 1e-3:
            fail_reasons.add("slsqp_convergence")
            continue

        valid_bounds = True
        for i_w, w_i in enumerate(w_opt):
            lo = L_arr[i_w] if i_w < len(L_arr) else 0.0
            hi = U_arr[i_w] if i_w < len(U_arr) else 1.0
            if w_i < lo - 1e-4 or w_i > hi + 1e-4:
                if k != 1 or w_i > 1.0 + 1e-4:
                    valid_bounds = False
                    break
        if not valid_bounds:
            fail_reasons.add("weight")
            continue

        # 行业数量约束: 检查连续解中每个行业持股数
        if stock_sectors is not None:
            if not _check_industry_count(w_opt, indices, stock_sectors, max_count=3,
                                          weight_threshold=0.005):
                fail_reasons.add("industry")
                continue

        # 最大回撤约束
        if daily_subset is not None and max_drawdown_limit is not None:
            mdd = _compute_mdd_from_weights(daily_subset, w_opt)
            if abs(mdd) > max_drawdown_limit + 1e-6:
                fail_reasons.add("drawdown")
                continue

        return {
            "indices": indices,
            "weights": w_opt,
            "objective": obj,
            "expected_return": ret,
            "risk": risk,
            "turnover": turnover,
        }

    return {"rejection_reasons": fail_reasons}


def _check_industry_count(weights, indices, stock_sectors, max_count=3,
                           weight_threshold=0.005):
    """检查每个行业的持股数量是否超限 (适用于连续优化后)。"""
    sector_counts = {}
    for pos, idx in enumerate(indices):
        if weights[pos] > weight_threshold:
            sec = stock_sectors[idx]
            sector_counts[sec] = sector_counts.get(sec, 0) + 1
            if sector_counts[sec] > max_count:
                return False
    return True


def _compute_mdd_from_weights(daily_returns_subset, weights):
    """从日收益子集和权重计算组合最大回撤。

    Args:
        daily_returns_subset: (n_days, k) ndarray
        weights: (k,) ndarray

    Returns:
        mdd: float 最大回撤 (负值, 如 -0.15 表示 15% 回撤)
    """
    port_daily = daily_returns_subset @ weights
    cum_ret = np.cumprod(1.0 + port_daily)
    peak = np.maximum.accumulate(cum_ret)
    drawdown = cum_ret / peak - 1.0
    return float(np.min(drawdown))


# ── Integer lot optimization ──────────────────────────────────────────

def _optimize_integer(mu, sigma, wmap, config, prices,
                       weight_upper_arr=None, weight_lower_arr=None,
                       stock_sectors=None, daily_returns=None,
                       max_drawdown_limit=None, return_diagnostics=False):
    """Top-level integer lot solver. Mirrors optimize() but uses lot enumeration."""
    A = config["portfolio"]["total_asset_value"]
    params = config["parameters"]
    candidates = config["candidates"]
    N = len(candidates)
    kmax = params["kmax"]
    cost = params["transaction_cost"]
    rf = params["risk_free_rate"]
    L_base = params["weight_lower"]
    U_base = params["weight_upper"]
    T = params["turnover_max"]
    target = params["target_return"]
    min_invested = float(params.get("min_invested_ratio", 0.0))

    U_arr = weight_upper_arr if weight_upper_arr is not None else np.full(N, U_base)
    L_arr = weight_lower_arr if weight_lower_arr is not None else np.full(N, L_base)

    sigma_reg = sigma + np.eye(N) * 1e-10
    lot_cost = LOT_SIZE * prices
    valid_mask = ~np.isnan(lot_cost)

    n_missing = int(np.sum(~valid_mask))
    if n_missing > 0:
        missing = [candidates[i] for i in range(N) if ~valid_mask[i]]
        print(f"  警告: {n_missing} 只股票缺少价格数据，将跳过: {', '.join(missing)}")

    wmap_adj = _adjust_wmap_for_lots(wmap, config, prices)

    all_subsets = []
    for k in range(1, kmax + 1):
        all_subsets.extend(combinations(range(N), k))

    total_subsets = len(all_subsets)
    if total_subsets > 2000:
        print(f"警告: 组合数={total_subsets}，可能较慢，建议减小KMAX或候选池")

    # 最大回撤自动放宽
    dd_limits = _get_drawdown_limits(max_drawdown_limit)
    total_dd_rejected = 0
    total_weight_rejected = 0
    total_target_rejected = 0
    total_slsqp_rejected = 0
    total_other_rejected = 0
    total_invested_ratio_rejected = 0
    total_industry_rejected_pre = 0

    # ── Time budget / max_subsets safety valve (P0) ────────────────
    opt_cfg = config.get("optimizer", {})
    _time_budget = opt_cfg.get("time_budget_seconds")
    _max_subsets = opt_cfg.get("max_subsets")
    if _time_budget is not None and _time_budget <= 0:
        _time_budget = None
    if _max_subsets is not None and _max_subsets <= 0:
        _max_subsets = None
    _start_time = time.perf_counter()
    _subsets_evaluated = 0
    _stopped_by_time = False
    _stopped_by_subsets = False

    for dd_limit in dd_limits:
        if dd_limit != max_drawdown_limit:
            print(f"  最大回撤约束放宽至 {dd_limit:.0%}")

        best_obj = -np.inf
        best_result = None
        feasible_count = 0
        dd_rejected = 0
        industry_rejected = 0
        weight_rejected = 0
        target_rejected = 0
        slsqp_rejected = 0
        other_rejected = 0
        invested_ratio_rejected = 0
        n_printed_mdd = 0  # 打印前3个回撤值

        # ── Search method dispatch ──────────────────────────
        search_method = opt_cfg.get("integer_search_method", "exhaustive")
        if search_method == "continuous_repair":
            repair_mult = int(opt_cfg.get("repair_top_multiplier", 2))
            cr_result = _continuous_repair_search(
                mu, sigma_reg, wmap_adj, lot_cost, prices,
                valid_mask, A, cost, rf, L_arr, U_arr, T, target,
                kmax, N, candidates, stock_sectors, daily_returns,
                dd_limit, min_invested, repair_mult)
            if cr_result[0] is not None:
                best_result = cr_result[0]
                best_obj = best_result["objective"]
                feasible_count = cr_result[1]; dd_rejected = cr_result[2]
                weight_rejected = cr_result[3]; target_rejected = cr_result[4]
                invested_ratio_rejected = cr_result[5]; slsqp_rejected = cr_result[6]
                other_rejected = cr_result[7]; industry_rejected = cr_result[8]
                _subsets_evaluated = feasible_count + dd_rejected + weight_rejected + \
                    target_rejected + invested_ratio_rejected + industry_rejected
                if n_printed_mdd < 1:
                    tickers_k = [candidates[i] for i in best_result.get("indices", [])]
                    print(f"    候选: {tickers_k} Sharpe={best_result['objective']:.4f}")
                    n_printed_mdd += 1
            else:
                dd_rejected = cr_result[2]; weight_rejected = cr_result[3]
                target_rejected = cr_result[4]; invested_ratio_rejected = cr_result[5]
                slsqp_rejected = cr_result[6]; other_rejected = cr_result[7]
                industry_rejected = cr_result[8]
            continue

        if search_method == "greedy_beam":
            beam_width = int(opt_cfg.get("beam_width", 20))
            seed_count = int(opt_cfg.get("greedy_seed_count", 10))
            gb_result = _greedy_beam_search(
                mu, sigma_reg, wmap_adj, lot_cost, prices,
                valid_mask, A, cost, rf, L_arr, U_arr, T, target,
                kmax, N, candidates, stock_sectors, daily_returns,
                dd_limit, min_invested, beam_width, seed_count)
            if gb_result[0] is not None:
                best_result = gb_result[0]
                best_obj = best_result["objective"]
                feasible_count = gb_result[1]
                dd_rejected = gb_result[2]
                weight_rejected = gb_result[3]
                target_rejected = gb_result[4]
                invested_ratio_rejected = gb_result[5]
                slsqp_rejected = gb_result[6]
                other_rejected = gb_result[7]
                industry_rejected = gb_result[8]
                _subsets_evaluated = gb_result[1] + gb_result[2] + gb_result[3] + \
                    gb_result[4] + gb_result[5] + gb_result[8]
            else:
                dd_rejected = gb_result[2]
                weight_rejected = gb_result[3]
                target_rejected = gb_result[4]
                invested_ratio_rejected = gb_result[5]
                slsqp_rejected = gb_result[6]
                other_rejected = gb_result[7]
                industry_rejected = gb_result[8]
            continue  # skip subset loop, go to cumulative stats

        for subset in all_subsets:
            # ── Time budget / max_subsets check ──────────────────
            _elapsed = time.perf_counter() - _start_time
            if _time_budget is not None and _elapsed >= _time_budget:
                _stopped_by_time = True
                break
            if _max_subsets is not None and _subsets_evaluated >= _max_subsets:
                _stopped_by_subsets = True
                break
            _subsets_evaluated += 1

            idx = list(subset)
            k = len(idx)

            if not all(valid_mask[i] for i in idx):
                continue

            # 行业数量预检
            if stock_sectors is not None:
                if not _check_industry_count_pre(idx, stock_sectors, max_count=3):
                    industry_rejected += 1
                    continue

            mu_k = mu[idx]
            sigma_k = sigma_reg[np.ix_(idx, idx)]
            wmap_k = wmap_adj[idx]
            lot_cost_k = lot_cost[idx]
            prices_k = prices[idx]

            L_sub = L_arr[idx] if k > 1 else np.ones(k)
            U_sub = U_arr[idx] if k > 1 else np.ones(k)

            if k == 1:
                lot_min = np.array([1], dtype=int)
                lot_max = np.floor(A / lot_cost_k).astype(int)
            else:
                lot_min = np.maximum(0, np.ceil(L_sub * A / lot_cost_k)).astype(int)
                lot_max_asset = np.floor(A / lot_cost_k).astype(int)
                lot_max_weight = np.floor(U_sub * A / lot_cost_k).astype(int)
                lot_max = np.minimum(lot_max_asset, lot_max_weight)

            if np.any(lot_max < lot_min) or np.all(lot_max == 0):
                weight_rejected += 1
                continue

            range_sizes = [int(hi - lo + 1) for lo, hi in zip(lot_min, lot_max)]
            total_combos = int(np.prod(range_sizes))

            # 预计算该subset的日收益 (避免在循环内重复切片)
            daily_sub = daily_returns[:, idx] if daily_returns is not None else None

            if total_combos <= MAX_ENUM_COMBOS:
                result = _enumerate_lots(idx, mu_k, sigma_k, wmap_k,
                                         lot_cost_k, prices_k, lot_min, lot_max,
                                         A, cost, rf, L_sub, U_sub, T, target, k,
                                         stock_sectors, daily_sub, dd_limit,
                                         min_invested_ratio=min_invested)
            else:
                print(f"    搜索空间={total_combos:,}，使用启发式算法")
                result = _fallback_integer(idx, mu_k, sigma_k, wmap_k,
                                           lot_cost_k, prices_k, lot_min, lot_max,
                                           A, cost, rf, L_sub, U_sub, T, target, k,
                                           stock_sectors, daily_sub, dd_limit,
                                           min_invested_ratio=min_invested)

            # Check if result is a rejection dict (from enumeration/search failure)
            rej_reasons = None
            if isinstance(result, dict) and "rejection_reasons" in result:
                rej_reasons = result["rejection_reasons"]
                result = None

            if result is not None and "rejection_reasons" not in result:
                feasible_count += 1
                if result["objective"] > best_obj:
                    best_obj = result["objective"]
                    best_result = result
                    if dd_limit is not None:
                        mdd_val = result.get("max_drawdown", 0)
                        if n_printed_mdd < 3:
                            tickers_k = [candidates[i] for i in idx]
                            print(f"    候选: {tickers_k} 回撤={mdd_val:.1%}  "
                                  f"Sharpe={result['objective']:.4f}")
                            n_printed_mdd += 1
            elif rej_reasons is not None:
                if "drawdown" in rej_reasons:
                    dd_rejected += 1
                if "weight" in rej_reasons or "budget" in rej_reasons:
                    weight_rejected += 1
                if "target" in rej_reasons:
                    target_rejected += 1
                if "invested_ratio" in rej_reasons:
                    invested_ratio_rejected += 1
                if "slsqp_failed" in rej_reasons or "slsqp_convergence" in rej_reasons:
                    slsqp_rejected += 1
                if rej_reasons - {"drawdown", "weight", "budget", "target",
                                  "invested_ratio",
                                  "slsqp_failed", "slsqp_convergence",
                                  "turnover", "risk", "industry"}:
                    other_rejected += 1

        # 累计 (必须在 early stop 之前, 防止 time/max_subsets 导致统计丢失)
        total_dd_rejected += dd_rejected
        total_weight_rejected += weight_rejected
        total_target_rejected += target_rejected
        total_slsqp_rejected += slsqp_rejected
        total_other_rejected += other_rejected
        total_invested_ratio_rejected += invested_ratio_rejected
        total_industry_rejected_pre += industry_rejected

        # Early stop: skip relaxed-drawdown loop
        if _stopped_by_time:
            print(f"  [time budget] exhausted ({_time_budget:.0f}s), "
                  f"evaluated {_subsets_evaluated}/{total_subsets} subsets")
            break
        if _stopped_by_subsets:
            print(f"  [max subsets] reached ({_max_subsets}), "
                  f"evaluated {_subsets_evaluated}/{total_subsets} subsets")
            break

        if best_result is not None:
            if feasible_count == 0 and dd_rejected > 0:
                continue  # 所有可行解都被回撤拒绝, 尝试放宽
            if dd_limit != max_drawdown_limit:
                print(f"  在放宽回撤约束下找到解 (原约束{max_drawdown_limit:.0%}无解)")
            break

        if dd_limit is not None and feasible_count == 0:
            parts = []
            if dd_rejected > 0:
                parts.append(f"drawdown={dd_rejected}")
            if weight_rejected > 0:
                parts.append(f"weight={weight_rejected}")
            if target_rejected > 0:
                parts.append(f"target={target_rejected}")
            if industry_rejected > 0:
                parts.append(f"industry={industry_rejected}")
            if slsqp_rejected > 0:
                parts.append(f"slsqp={slsqp_rejected}")
            if other_rejected > 0:
                parts.append(f"other={other_rejected}")
            if invested_ratio_rejected > 0:
                parts.append(f"invested_ratio={invested_ratio_rejected}")
            print(f"  最大回撤≤{dd_limit:.0%}: {', '.join(parts) if parts else '0'}个被拒绝")

    if best_result is None:
        if return_diagnostics:
            return {
                "status": "infeasible",
                "optimizer_stats": {
                    "total_subsets": total_subsets,
                    "feasible_count": feasible_count,
                    "dd_rejected": total_dd_rejected,
                    "weight_rejected": total_weight_rejected,
                    "target_rejected": total_target_rejected,
                    "industry_rejected": total_industry_rejected_pre,
                    "slsqp_rejected": total_slsqp_rejected,
                    "other_rejected": total_other_rejected,
                    "invested_ratio_rejected": total_invested_ratio_rejected,
                    "tried_drawdown_limits": dd_limits,
                    "elapsed_seconds": round(time.perf_counter() - _start_time, 3),
                    "subsets_evaluated": _subsets_evaluated,
                    "stopped_by_time_budget": _stopped_by_time,
                    "stopped_by_max_subsets": _stopped_by_subsets,
                    "time_budget_seconds": _time_budget,
                    "max_subsets": _max_subsets,
                },
            }
        return None

    best_result["tickers"] = [candidates[i] for i in best_result["indices"]]
    weights_full = np.zeros(N)
    lots_full = np.zeros(N, dtype=int)
    for j, i in enumerate(best_result["indices"]):
        weights_full[i] = best_result["weights"][j]
        lots_full[i] = int(best_result["lots"][j])
    best_result["weights_full"] = weights_full
    best_result["lots_full"] = lots_full
    best_result["prices"] = prices
    best_result["total_asset"] = A
    best_result["optimizer_diag"] = {
        "elapsed_seconds": round(time.perf_counter() - _start_time, 3),
        "subsets_evaluated": _subsets_evaluated,
        "stopped_by_time_budget": _stopped_by_time,
        "stopped_by_max_subsets": _stopped_by_subsets,
        "time_budget_seconds": _time_budget,
        "max_subsets": _max_subsets,
        "best_result_found_before_stop": True,
        "search_method": opt_cfg.get("integer_search_method", "exhaustive"),
    }

    return best_result


def _enumerate_lots(indices, mu_k, sigma_k, wmap_k, lot_cost_k, prices_k,
                    lot_min, lot_max, A, cost, rf, L, U, T, target, k,
                    stock_sectors=None, daily_subset=None, max_drawdown_limit=None,
                    min_invested_ratio=0.0):
    """Brute-force enumerate all feasible lot combinations for one subset."""
    best_obj = -np.inf
    best_state = None
    rejection_reasons = set()

    sort_order = np.argsort(-lot_cost_k)
    sorted_ranges = [range(int(lot_min[si]), int(lot_max[si]) + 1) for si in sort_order]
    sorted_lot_cost = lot_cost_k[sort_order]

    for combo in _iter_combos_pruned(sorted_ranges, sorted_lot_cost, A, k):
        n = np.zeros(k, dtype=int)
        for j, si in enumerate(sort_order):
            n[si] = combo[j]

        obj = _eval_lots_obj(n, mu_k, sigma_k, wmap_k, lot_cost_k,
                             A, cost, rf, L, U, T, target, k=k,
                             indices=indices, stock_sectors=stock_sectors,
                             daily_subset=daily_subset,
                             max_drawdown_limit=max_drawdown_limit,
                             rejection_reasons=rejection_reasons,
                             min_invested_ratio=min_invested_ratio)
        if obj is not None and obj > best_obj:
            best_obj = obj
            invested = float(np.dot(n, lot_cost_k))
            w = n * lot_cost_k / A
            best_state = (n.copy(), w, invested)

    if best_state is None:
        return {"rejection_reasons": rejection_reasons}

    n, w, invested = best_state
    ret = float(np.dot(w, mu_k))
    risk2 = float(w @ sigma_k @ w)
    risk = float(np.sqrt(max(risk2, 1e-16)))
    turnover = float(np.sum(np.abs(w - wmap_k)))
    excess = ret - rf * float(np.sum(w)) - cost * turnover

    # 计算最终组合的最大回撤
    mdd = 0.0
    if daily_subset is not None:
        mdd = _compute_mdd_from_weights(daily_subset, w)

    return {
        "indices": indices,
        "weights": w,
        "lots": n,
        "invested_amount": invested,
        "cash_remainder": A - invested,
        "objective": excess / risk,
        "expected_return": ret + (1.0 - float(np.sum(w))) * rf,
        "risk": risk,
        "turnover": turnover,
        "max_drawdown": mdd,
    }


def _iter_combos_pruned(ranges, sorted_lot_cost, A, k, depth=0, current=None):
    """Recursive generator yielding lot combos, pruning by cumulative cost."""
    if current is None:
        current = ()
    if depth == k:
        yield current
        return
    r = ranges[depth]
    lot_c = sorted_lot_cost[depth]
    cum_so_far = sum(current[j] * sorted_lot_cost[j] for j in range(depth))
    for n_val in r:
        cum = cum_so_far + n_val * lot_c
        if cum > A:
            break
        yield from _iter_combos_pruned(ranges, sorted_lot_cost, A, k,
                                       depth + 1, current + (n_val,))


def _eval_lots_obj(n, mu_k, sigma_k, wmap_k, lot_cost_k, A, cost, rf, L, U, T, target, k=1,
                   indices=None, stock_sectors=None, daily_subset=None,
                   max_drawdown_limit=None, rejection_reasons=None,
                   min_invested_ratio=0.0):
    """Evaluate Sharpe objective for a lot vector. Returns float or None.

    L and U can be scalars or (k,) arrays for per-stock bounds.

    If rejection_reasons (a set) is provided, populates it with failure reasons:
      "budget", "weight", "industry", "turnover", "target", "risk", "drawdown"
    """
    def _reject(reason):
        if rejection_reasons is not None:
            rejection_reasons.add(reason)
        return None

    invested = float(np.dot(n, lot_cost_k))
    if invested <= 0 or invested > A + 1e-6:
        return _reject("budget")
    invested_ratio = invested / A
    if invested_ratio < min_invested_ratio - 1e-4:
        return _reject("invested_ratio")
    w = n * lot_cost_k / A
    L_arr = np.broadcast_to(L, k) if np.ndim(L) == 0 else np.asarray(L)
    U_arr = np.broadcast_to(U, k) if np.ndim(U) == 0 else np.asarray(U)
    if k == 1:
        if np.any(w < L_arr - 1e-6):
            return _reject("weight")
    else:
        if np.any(w < L_arr - 1e-6) or np.any(w > U_arr + 1e-6):
            return _reject("weight")

    # 行业集中度约束
    if stock_sectors is not None and indices is not None:
        sector_w = {}
        sector_n = {}
        for pos, idx in enumerate(indices):
            if w[pos] < 0.0005:
                continue
            sec = stock_sectors[idx]
            sector_w[sec] = sector_w.get(sec, 0.0) + w[pos]
            sector_n[sec] = sector_n.get(sec, 0) + 1

        for sec in sector_w:
            if sector_w[sec] > 0.25 + 1e-6:
                return _reject("industry")
            if sector_n.get(sec, 0) > 3:
                return _reject("industry")

    turnover_val = float(np.sum(np.abs(w - wmap_k)))
    if turnover_val > T + 1e-4:
        return _reject("turnover")
    ret = float(np.dot(w, mu_k))
    if ret < target - 1e-4:
        return _reject("target")
    risk2 = float(w @ sigma_k @ w)
    if risk2 < 1e-16:
        return _reject("risk")

    # 最大回撤约束 (最后检查, 最昂贵)
    if daily_subset is not None and max_drawdown_limit is not None:
        mdd = _compute_mdd_from_weights(daily_subset, w)
        if abs(mdd) > max_drawdown_limit + 1e-6:
            return _reject("drawdown")

    excess = ret - rf * float(np.sum(w)) - cost * turnover_val
    return excess / np.sqrt(risk2)


def _fallback_integer(indices, mu_k, sigma_k, wmap_k, lot_cost_k, prices_k,
                      lot_min, lot_max, A, cost, rf, L, U, T, target, k,
                      stock_sectors=None, daily_subset=None, max_drawdown_limit=None,
                      min_invested_ratio=0.0):
    """Continuous SLSQP + rounding + local hill-climb for large search spaces."""
    cont_result = _solve_subset(indices, mu_k, sigma_k, wmap_k,
                                cost, rf, L, U, T, target, k,
                                stock_sectors, daily_subset, max_drawdown_limit)
    if cont_result is None:
        return {"rejection_reasons": {"slsqp_failed"}}
    if isinstance(cont_result, dict) and "rejection_reasons" in cont_result:
        return cont_result  # pass through rejection dict

    w_cont = cont_result["weights"]
    n_init = np.zeros(k, dtype=int)
    for i in range(k):
        target_lots = w_cont[i] * A / lot_cost_k[i]
        n_init[i] = int(np.clip(round(target_lots), lot_min[i], lot_max[i]))

    return _local_search(indices, mu_k, sigma_k, wmap_k, lot_cost_k, prices_k,
                         n_init, lot_min, lot_max, A, cost, rf, L, U, T, target, k,
                         stock_sectors, daily_subset, max_drawdown_limit,
                         min_invested_ratio=min_invested_ratio)


def _local_search(indices, mu_k, sigma_k, wmap_k, lot_cost_k, prices_k,
                  n_init, lot_min, lot_max, A, cost, rf, L, U, T, target, k,
                  stock_sectors=None, daily_subset=None, max_drawdown_limit=None,
                  min_invested_ratio=0.0):
    """Hill-climb from n_init with single-stock +/-1 and pair-swap moves."""
    rejection_reasons = set()

    def _obj(vec):
        return _eval_lots_obj(vec, mu_k, sigma_k, wmap_k, lot_cost_k,
                              A, cost, rf, L, U, T, target, k=k,
                              indices=indices, stock_sectors=stock_sectors,
                              daily_subset=daily_subset,
                              max_drawdown_limit=max_drawdown_limit,
                              rejection_reasons=rejection_reasons,
                              min_invested_ratio=min_invested_ratio)

    best_n = n_init.copy()
    best_obj = _obj(best_n)
    if best_obj is None:
        best_obj = -np.inf

    improved = True
    while improved:
        improved = False

        for i in range(k):
            for delta in [-1, 1]:
                cand = best_n.copy()
                cand[i] += delta
                if cand[i] < lot_min[i] or cand[i] > lot_max[i]:
                    continue
                oval = _obj(cand)
                if oval is not None and oval > best_obj:
                    best_obj = oval
                    best_n = cand
                    improved = True

        if not improved:
            for i in range(k):
                for j in range(i + 1, k):
                    for di, dj in [(-1, 1), (1, -1)]:
                        cand = best_n.copy()
                        cand[i] += di
                        cand[j] += dj
                        if (cand[i] < lot_min[i] or cand[i] > lot_max[i] or
                                cand[j] < lot_min[j] or cand[j] > lot_max[j]):
                            continue
                        oval = _obj(cand)
                        if oval is not None and oval > best_obj:
                            best_obj = oval
                            best_n = cand
                            improved = True

    if best_obj == -np.inf:
        return {"rejection_reasons": rejection_reasons}

    invested = float(np.dot(best_n, lot_cost_k))
    w = best_n * lot_cost_k / A
    ret = float(np.dot(w, mu_k))
    risk2 = float(w @ sigma_k @ w)
    risk = float(np.sqrt(max(risk2, 1e-16)))
    turnover = float(np.sum(np.abs(w - wmap_k)))
    excess = ret - rf * float(np.sum(w)) - cost * turnover

    mdd = 0.0
    if daily_subset is not None:
        mdd = _compute_mdd_from_weights(daily_subset, w)

    return {
        "indices": indices,
        "weights": w,
        "lots": best_n,
        "invested_amount": invested,
        "cash_remainder": A - invested,
        "objective": excess / risk,
        "expected_return": ret + (1.0 - float(np.sum(w))) * rf,
        "risk": risk,
        "turnover": turnover,
        "max_drawdown": mdd,
    }


def _greedy_beam_search(mu, sigma_reg, wmap_adj, lot_cost, prices,
                        valid_mask, A, cost, rf, L_arr, U_arr, T, target,
                        kmax, N, candidates, stock_sectors, daily_returns,
                        dd_limit, min_invested, beam_width, seed_count):
    """Greedy constructive search: seed with best k=1 stocks, greedily add.

    For each seed stock, greedily add the best-scoring unused stock until
    kmax is reached. Returns the best solution across all seeds.
    Reuses _enumerate_lots (k=1) and _fallback_integer (k≥2).
    """
    # Phase 1: Score individual stocks (use per-stock weight_lower for L)
    singles = []
    for i in range(N):
        if not valid_mask[i]:
            continue
        idx = [i]
        L_sub = np.array([L_arr[i]])
        U_sub = np.ones(1)
        lot_cost_k = lot_cost[idx]
        prices_k = prices[idx]
        mu_k = mu[idx]
        sigma_k = sigma_reg[np.ix_(idx, idx)]
        wmap_k = wmap_adj[idx]
        lot_min = np.array([1], dtype=int)
        lot_max = np.floor(A / lot_cost_k).astype(int)
        if lot_max[0] < 1:
            continue
        daily_sub = daily_returns[:, idx] if daily_returns is not None else None
        result = _enumerate_lots(idx, mu_k, sigma_k, wmap_k,
                                 lot_cost_k, prices_k, lot_min, lot_max,
                                 A, cost, rf, L_sub, U_sub, T, target, 1,
                                 None, daily_sub, dd_limit,
                                 min_invested_ratio=min_invested)
        if result is not None and "rejection_reasons" not in result:
            singles.append((idx, result))
    singles.sort(key=lambda x: -x[1]["objective"])

    if not singles:
        return None, 0, 0, 0, 0, 0, 0, 0, 0

    best_overall = singles[0][1]
    feasible_count = len(singles)
    dd_rejected = 0
    weight_rejected = 0
    target_rejected = 0
    invested_ratio_rejected = 0
    slsqp_rejected = 0
    other_rejected = 0
    industry_rejected = 0

    # Phase 2: Greedy construct portfolio from each seed using mi=0
    # (min_invested not achievable until k >= ceil(min_inv / max(U)))
    # Verify min_invested on final portfolio only.
    min_k_for_inv = max(1, int(np.ceil(min_invested / max(U_arr))))

    n_seeds = min(len(singles), seed_count)
    for seed_i in range(n_seeds):
        current_indices = list(singles[seed_i][0])
        current_result = singles[seed_i][1]

        for _ in range(kmax - 1):
            best_candidate = None
            best_candidate_obj = -np.inf
            for i in range(N):
                if i in current_indices or not valid_mask[i]:
                    continue
                new_idx = sorted(current_indices + [i])
                if stock_sectors is not None:
                    if not _check_industry_count_pre(new_idx, stock_sectors, max_count=3):
                        continue
                idx_arr = list(new_idx)
                kk = len(idx_arr)
                mu_k = mu[idx_arr]; sigma_k = sigma_reg[np.ix_(idx_arr, idx_arr)]
                wmap_k = wmap_adj[idx_arr]; lot_cost_k = lot_cost[idx_arr]
                prices_k = prices[idx_arr]
                L_sub = L_arr[idx_arr]; U_sub = U_arr[idx_arr]
                lot_min = np.maximum(0, np.ceil(L_sub * A / lot_cost_k)).astype(int)
                lot_max_asset = np.floor(A / lot_cost_k).astype(int)
                lot_max_weight = np.floor(U_sub * A / lot_cost_k).astype(int)
                lot_max = np.minimum(lot_max_asset, lot_max_weight)
                if np.any(lot_max < lot_min) or np.all(lot_max == 0):
                    continue
                daily_sub = daily_returns[:, idx_arr] if daily_returns is not None else None
                range_sizes = [int(hi - lo + 1) for lo, hi in zip(lot_min, lot_max)]
                tc = int(np.prod(range_sizes))
                if tc <= MAX_ENUM_COMBOS:
                    result = _enumerate_lots(idx_arr, mu_k, sigma_k, wmap_k,
                                             lot_cost_k, prices_k, lot_min, lot_max,
                                             A, cost, rf, L_sub, U_sub, T, target, kk,
                                             stock_sectors, daily_sub, dd_limit,
                                             min_invested_ratio=0.0)
                else:
                    result = _fallback_integer(idx_arr, mu_k, sigma_k, wmap_k,
                                               lot_cost_k, prices_k, lot_min, lot_max,
                                               A, cost, rf, L_sub, U_sub, T, target, kk,
                                               stock_sectors, daily_sub, dd_limit,
                                               min_invested_ratio=0.0)
                if result is not None and "rejection_reasons" not in result:
                    if result["objective"] > best_candidate_obj:
                        best_candidate_obj = result["objective"]
                        best_candidate = (idx_arr, result)
            if best_candidate is None:
                break
            feasible_count += 1
            current_indices = best_candidate[0]
            current_result = best_candidate[1]

        # Verify final portfolio from this seed meets min_invested
        final_inv = current_result.get("invested_amount", 0) / A
        if final_inv >= min_invested - 1e-4:
            if current_result["objective"] > best_overall["objective"]:
                best_overall = current_result

    # Full constraint re-validation on best_overall
    # Greedy seed phase bypassed some constraints (e.g. industry for k=1).
    # Re-evaluate with complete constraint set before accepting.
    best_idx = best_overall.get("indices", [])
    best_lots = best_overall.get("lots", [])
    best_k = len(best_idx)
    if best_k > 0:
        mu_v = mu[best_idx]
        sigma_v = sigma_reg[np.ix_(best_idx, best_idx)]
        wmap_v = wmap_adj[best_idx]
        lot_cost_v = lot_cost[best_idx]
        L_v = L_arr[best_idx] if best_k > 1 else np.array([L_arr[best_idx[0]]])
        U_v = U_arr[best_idx] if best_k > 1 else np.ones(best_k)
        daily_v = daily_returns[:, best_idx] if daily_returns is not None else None

        rej = set()
        obj = _eval_lots_obj(best_lots, mu_v, sigma_v, wmap_v, lot_cost_v,
                             A, cost, rf, L_v, U_v, T, target, k=best_k,
                             indices=best_idx, stock_sectors=stock_sectors,
                             daily_subset=daily_v,
                             max_drawdown_limit=dd_limit,
                             rejection_reasons=rej,
                             min_invested_ratio=min_invested)
        if obj is None:
            return None, feasible_count, dd_rejected, weight_rejected, \
                target_rejected, invested_ratio_rejected, slsqp_rejected, \
                other_rejected, industry_rejected

    return (best_overall, feasible_count, dd_rejected, weight_rejected,
            target_rejected, invested_ratio_rejected, slsqp_rejected,
            other_rejected, industry_rejected)


def _continuous_repair_search(mu, sigma_reg, wmap_adj, lot_cost, prices,
                               valid_mask, A, cost, rf, L_arr, U_arr, T, target,
                               kmax, N, candidates, stock_sectors, daily_returns,
                               dd_limit, min_invested, repair_multiplier):
    """Continuous-first repair: SLSQP on all stocks → top-M subset → integer enum.

    1. Solve continuous SLSQP with all N stocks (fully invested).
    2. Take top M = repair_multiplier * kmax stocks by continuous weight.
    3. Exhaustive subset enumeration on reduced pool of M stocks.
    """
    # Step 1: Continuous SLSQP on all stocks, no industry constraint
    # (industry checked strictly in integer enumeration, SLSQP struggles with it in continuous space)
    indices_all = list(range(N))
    mu_all = mu[indices_all]
    sigma_all = sigma_reg[np.ix_(indices_all, indices_all)]
    wmap_all = wmap_adj[indices_all]
    daily_all = daily_returns[:, indices_all] if daily_returns is not None else None

    cont = _solve_subset(indices_all, mu_all, sigma_all, wmap_all,
                         cost, rf, L_arr, U_arr, T, target, N,
                         None, daily_all, dd_limit)  # stock_sectors=None for SLSQP
    if cont is None or (isinstance(cont, dict) and "rejection_reasons" in cont):
        return None, 0, 0, 0, 0, 0, 0, 0, 0

    # Step 2: Select top-M stocks. Use SLSQP weights if differentiated;
    # fall back to expected-return ranking when weights are near-equal.
    w_cont = cont["weights"]
    M = min(N, max(kmax, int(repair_multiplier * kmax)))
    w_range = float(np.max(w_cont) - np.min(w_cont))
    if w_range < 1e-5:
        top_indices = np.argsort(-mu)[:M]
        print(f"  [continuous_repair] {N} stocks → top {M} by expected return"
              f" (SLSQP weights degenerate, range={w_range:.2e})")
    else:
        top_indices = np.argsort(-w_cont)[:M]
        print(f"  [continuous_repair] {N} stocks → top {M} by continuous weight")
    top_indices = sorted(top_indices.tolist())

    # Step 3: Evaluate top-kmax stocks directly + greedy fallback
    # For large kmax, avoid combinatorial explosion on reduced pool
    from itertools import combinations
    all_subsets = []
    if kmax <= 5:
        for k in range(1, kmax + 1):
            all_subsets.extend(combinations(range(M), k))
    else:
        # For kmax>5: top-kmax only, plus kmax-1, kmax-2 fallbacks
        for k in [kmax, kmax - 1, kmax - 2]:
            if k >= 1:
                all_subsets.extend(combinations(range(min(M, kmax + 2)), k))

    feasible_count = 0
    dd_rejected = 0; weight_rejected = 0; target_rejected = 0
    invested_ratio_rejected = 0; slsqp_rejected = 0
    other_rejected = 0; industry_rejected = 0
    best_obj = -np.inf
    best_result = None

    for subset in all_subsets:
        idx = [top_indices[i] for i in subset]
        k = len(idx)

        if stock_sectors is not None:
            if not _check_industry_count_pre(idx, stock_sectors, max_count=3):
                industry_rejected += 1
                continue

        mu_k = mu[idx]; sigma_k = sigma_reg[np.ix_(idx, idx)]
        wmap_k = wmap_adj[idx]; lot_cost_k = lot_cost[idx]; prices_k = prices[idx]
        L_sub = L_arr[idx] if k > 1 else np.ones(k)
        U_sub = U_arr[idx] if k > 1 else np.ones(k)

        if k == 1:
            lot_min = np.array([1], dtype=int)
            lot_max = np.floor(A / lot_cost_k).astype(int)
        else:
            lot_min = np.maximum(0, np.ceil(L_sub * A / lot_cost_k)).astype(int)
            lot_max_asset = np.floor(A / lot_cost_k).astype(int)
            lot_max_weight = np.floor(U_sub * A / lot_cost_k).astype(int)
            lot_max = np.minimum(lot_max_asset, lot_max_weight)

        if np.any(lot_max < lot_min) or np.all(lot_max == 0):
            weight_rejected += 1
            continue

        daily_sub = daily_returns[:, idx] if daily_returns is not None else None
        range_sizes = [int(hi - lo + 1) for lo, hi in zip(lot_min, lot_max)]
        total_combos = int(np.prod(range_sizes))

        if total_combos <= MAX_ENUM_COMBOS:
            result = _enumerate_lots(idx, mu_k, sigma_k, wmap_k,
                                     lot_cost_k, prices_k, lot_min, lot_max,
                                     A, cost, rf, L_sub, U_sub, T, target, k,
                                     stock_sectors, daily_sub, dd_limit,
                                     min_invested_ratio=min_invested)
        else:
            result = _fallback_integer(idx, mu_k, sigma_k, wmap_k,
                                       lot_cost_k, prices_k, lot_min, lot_max,
                                       A, cost, rf, L_sub, U_sub, T, target, k,
                                       stock_sectors, daily_sub, dd_limit,
                                       min_invested_ratio=min_invested)

        if result is not None and "rejection_reasons" not in result:
            feasible_count += 1
            if result["objective"] > best_obj:
                best_obj = result["objective"]
                best_result = result
        elif isinstance(result, dict) and "rejection_reasons" in result:
            rej = result["rejection_reasons"]
            if "drawdown" in rej: dd_rejected += 1
            if "weight" in rej or "budget" in rej: weight_rejected += 1
            if "target" in rej: target_rejected += 1
            if "invested_ratio" in rej: invested_ratio_rejected += 1
            if "slsqp_failed" in rej or "slsqp_convergence" in rej: slsqp_rejected += 1
            if rej - {"drawdown", "weight", "budget", "target",
                      "invested_ratio", "slsqp_failed", "slsqp_convergence",
                      "turnover", "risk", "industry"}: other_rejected += 1

    if best_result is None:
        return None, feasible_count, dd_rejected, weight_rejected, \
            target_rejected, invested_ratio_rejected, slsqp_rejected, \
            other_rejected, industry_rejected

    return (best_result, feasible_count, dd_rejected, weight_rejected,
            target_rejected, invested_ratio_rejected, slsqp_rejected,
            other_rejected, industry_rejected)


def _adjust_wmap_for_lots(wmap, config, prices):
    """Adjust wmap to whole-lot multiples only for existing positions."""
    positions = config["portfolio"]["positions"]
    if not positions:
        return wmap
    A = config["portfolio"]["total_asset_value"]
    candidates = config["candidates"]

    wmap_adj = wmap.copy()
    for pos in positions:
        ticker = pos["ticker"]
        if ticker not in candidates:
            continue
        i = candidates.index(ticker)
        if np.isnan(prices[i]):
            continue
        shares = _get_position_shares(pos, prices[i])
        whole_lots = shares // LOT_SIZE
        wmap_adj[i] = whole_lots * LOT_SIZE * prices[i] / A
    return wmap_adj


def _get_position_shares(pos, price):
    """Get shares from a position entry with priority: shares > lots > market_value.

    Args:
        pos: dict from config.portfolio.positions (ticker, shares?, lots?, market_value?)
        price: float, current price per share

    Returns:
        int: number of shares (always integer, rounded down to lot boundary)
    """
    if "shares" in pos and pos["shares"] is not None:
        return int(pos["shares"])
    if "lots" in pos and pos["lots"] is not None:
        return int(pos["lots"]) * LOT_SIZE
    if "market_value" in pos:
        mv = float(pos["market_value"])
        if mv > 0 and price > 0:
            raw = int(mv / price)
            return (raw // LOT_SIZE) * LOT_SIZE
    return 0


def _get_current_lots(candidates, config, prices):
    """Build current_lots array from positions config.

    Priority: shares > lots > market_value/price.
    Missing/unknown stocks get 0 lots.
    """
    positions = config["portfolio"]["positions"]
    N = len(candidates)
    current_lots = np.zeros(N, dtype=int)
    if not positions:
        return current_lots

    pos_map = {p["ticker"]: p for p in positions}
    for i, ticker in enumerate(candidates):
        if ticker not in pos_map:
            continue
        pos = pos_map[ticker]
        px = float(prices[i]) if prices is not None and not np.isnan(prices[i]) else 0.0
        shares = _get_position_shares(pos, px)
        current_lots[i] = shares // LOT_SIZE
    return current_lots


# TODO: move execution-level repair logic to trade_sizer.py in Phase 2
def repair_trade_orders(result, config, prices,
                         limit_up=None, limit_down=None, suspended=None,
                         liquidity_max_lots=None, slippage_rates=None,
                         daily_data=None, sector_map=None):
    """Repair optimizer output to satisfy real-world trading constraints.

    Repair steps (in order):
      1. Get current_lots from positions (shares > lots > market_value priority)
      2. Limit-up/suspended: forbid buying (target ≤ current)
      3. Limit-down/suspended: forbid selling (target ≥ current)
      4. Liquidity: constrain |trade_lots| ≤ max_trade_lots
      5. Cash: ensure cash covers buys + all costs; post_cash ≥ 0
      6. Weight bounds: single stock ≤ weight_upper, ≥ weight_lower
      7. Industry bounds: single sector ≤ 25% weight

    Args:
        result: dict from optimize()
        config: holdings config
        prices: (N,) ndarray
        limit_up: set of codes in limit-up
        limit_down: set of codes in limit-down
        suspended: set of codes suspended
        liquidity_max_lots: (N,) ndarray max tradeable lots per stock
        slippage_rates: (N,) ndarray per-stock slippage rates
        daily_data: dict[code] → DataFrame (for warning messages)
        sector_map: dict ticker → sector

    Returns:
        result dict with trade_details added and lots/weights repaired
    """
    from src.cost_model import AShareCostModel
    from src.fetcher import TICKER_TO_CODE

    cost_m = AShareCostModel(config)
    candidates = config["candidates"]
    N = len(candidates)
    A = config["portfolio"]["total_asset_value"]
    params = config["parameters"]
    weight_upper = params["weight_upper"]
    weight_lower = params["weight_lower"]

    if prices is None or np.all(np.isnan(prices)):
        result["trade_details"] = []
        return result

    # ── 1. Current positions ──────────────────────────────────
    current_lots = _get_current_lots(candidates, config, prices)

    target_lots = result.get("lots_full", np.zeros(N, dtype=int)).copy()
    target_lots = np.maximum(target_lots.astype(int), 0)

    # Track untradeable reasons set during repair steps (not recomputed at end)
    untradeable_reason = [""] * N
    trade_details = []
    total_buy_cost = 0.0
    total_sell_proceeds = 0.0

    # ── 2 & 3. Pre-compute per-stock status ───────────────────
    codes_for_candidates = [TICKER_TO_CODE.get(t, t) for t in candidates]
    limit_up = limit_up or set()
    limit_down = limit_down or set()
    suspended = suspended or set()

    # ── Per-stock repair pass ─────────────────────────────────
    for i in range(N):
        code = codes_for_candidates[i]
        px = float(prices[i]) if not np.isnan(prices[i]) else 0.0
        cur_lots = int(current_lots[i])
        tgt_lots = int(target_lots[i])

        # Suspended → no trading at all
        if code in suspended:
            target_lots[i] = cur_lots
            untradeable_reason[i] = "停牌-不可交易"
            continue

        # Limit-up → cannot buy (but can sell)
        if code in limit_up and tgt_lots > cur_lots:
            target_lots[i] = cur_lots
            untradeable_reason[i] = "涨停-不可买入"
            continue

        # Limit-down → cannot sell (but can buy)
        if code in limit_down and tgt_lots < cur_lots:
            target_lots[i] = cur_lots
            untradeable_reason[i] = "跌停-不可卖出"
            continue

        # Missing critical data
        if px <= 0:
            target_lots[i] = cur_lots
            untradeable_reason[i] = "数据缺失-无有效价格"

    # ── 4. Liquidity constraint on trade_lots ─────────────────
    if liquidity_max_lots is not None:
        for i in range(N):
            cur_lots = int(current_lots[i])
            tgt_lots = int(target_lots[i])
            trade_delta = tgt_lots - cur_lots
            max_trade = int(liquidity_max_lots[i]) if not np.isnan(liquidity_max_lots[i]) and not np.isinf(liquidity_max_lots[i]) else 999999
            if abs(trade_delta) > max_trade:
                trade_delta = np.sign(trade_delta) * max_trade
                tgt_lots = cur_lots + trade_delta
                target_lots[i] = tgt_lots
                # Mark if this was the limiting factor
                if abs(trade_delta) > 0 and not any(
                        code in suspended or code in limit_up or code in limit_down
                        for code in [codes_for_candidates[i]]):
                    pass  # liquidity limited but still tradeable (partial fill)

    # ── 5. Cash constraint (with all costs) ───────────────────
    # First pass: compute required cash / released cash
    MAX_ITER = 100
    for _iter in range(MAX_ITER):
        cash_needed = 0.0
        cash_released = 0.0
        for i in range(N):
            cur_lots = int(current_lots[i])
            tgt_lots = int(target_lots[i])
            px = float(prices[i]) if not np.isnan(prices[i]) else 0.0
            trade_lots = tgt_lots - cur_lots
            trade_amount = abs(trade_lots) * LOT_SIZE * px

            if trade_lots > 0:
                costs = cost_m.buy_cost(trade_amount)
                cash_needed += trade_amount + costs["total"]
            elif trade_lots < 0:
                costs = cost_m.sell_cost(trade_amount)
                cash_released += trade_amount - costs["total"]

        available = A - float(np.dot(current_lots, LOT_SIZE * prices))  # currently invested
        # Actually: available_cash = A - sum(current invested)
        current_invested = float(np.dot(current_lots, LOT_SIZE * prices))
        available_cash = A - current_invested + cash_released
        net_need = cash_needed - cash_released
        post_cash = available_cash - net_need

        if post_cash >= -0.01:
            break

        # Cash shortfall: reduce largest buy
        deficit = -post_cash
        buy_candidates = []
        for i in range(N):
            if int(target_lots[i]) > int(current_lots[i]):
                px_i = float(prices[i]) if not np.isnan(prices[i]) else 0.0
                buy_candidates.append((i, px_i * LOT_SIZE))

        if not buy_candidates:
            break

        # Reduce the most expensive buy by 1 lot
        buy_candidates.sort(key=lambda x: -x[1])
        reduced = False
        for i, _ in buy_candidates:
            if int(target_lots[i]) > int(current_lots[i]):
                target_lots[i] -= 1
                reduced = True
                break

        if not reduced:
            break
    else:
        # If we exceeded max iterations, force all remaining buys to 0
        for i in range(N):
            if int(target_lots[i]) > int(current_lots[i]):
                target_lots[i] = int(current_lots[i])

    # ── 6. Single-stock weight bound repair ───────────────────
    for _iter in range(MAX_ITER):
        total_invested = float(np.dot(target_lots, LOT_SIZE * prices))
        weights = target_lots * LOT_SIZE * prices / max(A, 1.0)
        violations = []
        for i in range(N):
            w = weights[i]
            if w > weight_upper + 1e-6 and target_lots[i] > 0:
                violations.append((i, w - weight_upper, w))
        if not violations:
            break
        # Fix worst violator
        violations.sort(key=lambda x: -x[1])
        i = violations[0][0]
        target_lots[i] -= 1
        if target_lots[i] < 0:
            target_lots[i] = 0

    # ── 7. Industry weight bound repair (≤ 25%) ───────────────
    if sector_map is not None:
        for _iter in range(MAX_ITER):
            total_invested = float(np.dot(target_lots, LOT_SIZE * prices))
            weights = target_lots * LOT_SIZE * prices / max(A, 1.0)
            sector_w = {}
            for i in range(N):
                w = weights[i]
                if w < 0.001:
                    continue
                sec = sector_map.get(candidates[i], "其他")
                sector_w[sec] = sector_w.get(sec, 0.0) + w

            worst_sec = None
            worst_excess = 0.0
            for sec, sw in sector_w.items():
                if sw > 0.25 + 1e-6:
                    excess = sw - 0.25
                    if excess > worst_excess:
                        worst_excess = excess
                        worst_sec = sec

            if worst_sec is None:
                break

            # Reduce the largest holding in the violating sector
            sec_indices = [i for i in range(N)
                           if sector_map.get(candidates[i], "其他") == worst_sec
                           and target_lots[i] > 0]
            if not sec_indices:
                break
            sec_indices.sort(key=lambda i: -weights[i])
            target_lots[sec_indices[0]] -= 1
            if target_lots[sec_indices[0]] < 0:
                target_lots[sec_indices[0]] = 0

    # ── 8. Build trade_details ────────────────────────────────
    final_invested = float(np.dot(target_lots, LOT_SIZE * prices))
    final_weights = target_lots * LOT_SIZE * prices / max(A, 1.0)
    current_invested = float(np.dot(current_lots, LOT_SIZE * prices))
    cash_before_trades = A - current_invested

    total_buy_principal = 0.0
    total_buy_cost = 0.0
    total_sell_principal = 0.0
    total_sell_cost = 0.0

    for i in range(N):
        ticker = candidates[i]
        code = codes_for_candidates[i]
        px = float(prices[i]) if not np.isnan(prices[i]) else 0.0
        cur_lots = int(current_lots[i])
        tgt_lots = int(target_lots[i])
        trade_lots = tgt_lots - cur_lots
        cur_shares = cur_lots * LOT_SIZE
        tgt_shares = tgt_lots * LOT_SIZE
        trade_shares = trade_lots * LOT_SIZE
        trade_amount = float(abs(trade_lots) * LOT_SIZE * px) if px > 0 else 0.0

        # Determine action
        if trade_lots > 0:
            action = "买入"
        elif trade_lots < 0:
            action = "卖出"
        else:
            action = "不操作"

        # Determine tradeability from pre-recorded reasons
        is_tradeable = (untradeable_reason[i] == "")
        reason = untradeable_reason[i]

        # Cost breakdown
        slip_rate = float(slippage_rates[i]) if slippage_rates is not None else cost_m.slippage_rate
        if trade_amount > 0:
            if trade_lots > 0:
                cost_detail = cost_m.buy_cost(trade_amount)
            else:
                cost_detail = cost_m.sell_cost(trade_amount)
            # Override slippage if per-stock rate available and using detailed costs
            if cost_m.has_detailed_costs and slippage_rates is not None:
                custom_slip = trade_amount * slip_rate
                orig_slip = cost_detail["slippage"]
                cost_detail["total"] = cost_detail["total"] - orig_slip + custom_slip
                cost_detail["slippage"] = round(custom_slip, 2)
                cost_detail["total"] = round(cost_detail["total"], 2)
        else:
            cost_detail = {"commission": 0.0, "stamp_tax": 0.0,
                           "transfer_fee": 0.0, "slippage": 0.0, "total": 0.0}

        est_exec_price = px * (1.0 + slip_rate) if trade_lots > 0 else px * (1.0 - slip_rate)

        # Track principal and costs separately
        if trade_lots > 0:
            total_buy_principal += trade_amount
            total_buy_cost += cost_detail["total"]
        elif trade_lots < 0:
            total_sell_principal += trade_amount
            total_sell_cost += cost_detail["total"]

        detail = {
            "ticker": ticker,
            "name": "",  # filled by reporter
            "action": action,
            "current_shares": cur_shares,
            "target_shares": tgt_shares,
            "trade_shares": trade_shares,
            "trade_lots": abs(trade_lots),
            "reference_price": round(px, 2),
            "est_exec_price": round(est_exec_price, 2),
            "trade_amount": round(trade_amount, 2),
            "commission": cost_detail["commission"],
            "stamp_tax": cost_detail["stamp_tax"],
            "transfer_fee": cost_detail["transfer_fee"],
            "slippage_cost": cost_detail["slippage"],
            "total_cost": cost_detail["total"],
            "post_weight": round(float(final_weights[i]), 6) if final_weights[i] > 0.001 else 0.0,
            "post_cash": 0.0,  # filled below after total_trade_cost computed
            "tradeable": is_tradeable,
            "untradeable_reason": reason,
        }
        trade_details.append(detail)

    # post_cash = total_asset - final_invested - all_trading_costs
    total_trade_cost = total_buy_cost + total_sell_cost
    post_cash = A - final_invested - total_buy_cost - total_sell_cost
    total_sell_proceeds = total_sell_principal - total_sell_cost

    # Fill per-stock post_cash
    for d in trade_details:
        d["post_cash"] = round(post_cash, 2)

    # ── 9. Update result ──────────────────────────────────────
    result["lots_full"] = target_lots
    result["weights_full"] = final_weights
    result["invested_amount"] = final_invested
    result["cash_before_trades"] = round(cash_before_trades, 2)
    result["post_cash"] = round(post_cash, 2)
    result["cash_remainder"] = round(post_cash, 2)  # backward compat, now includes costs
    result["trade_details"] = trade_details
    result["total_buy_principal"] = round(total_buy_principal, 2)
    result["total_buy_cost"] = round(total_buy_cost, 2)
    result["total_sell_principal"] = round(total_sell_principal, 2)
    result["total_sell_cost"] = round(total_sell_cost, 2)
    result["total_sell_proceeds"] = round(total_sell_proceeds, 2)
    result["total_trade_cost"] = round(total_trade_cost, 2)

    return result
