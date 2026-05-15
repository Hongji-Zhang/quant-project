"""
Local-only dynamic candidate pool filter.

Operates on existing 30-stock OHLCV cache without network.
Filters stocks by lot_cost feasibility, price availability, data quality,
then ranks by expected return and returns top-M candidates.

Usage:
    from src.local_pool_filter import build_local_dynamic_pool
    candidates = build_local_dynamic_pool(config, max_candidates=25)
"""

import os
import json
import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_local_dynamic_pool(config, max_candidates=25, min_candidates=10):
    """Build candidate pool from local 30-stock cache.

    Filters:
      1. Remove stocks with lot_cost > weight_upper * total_asset (infeasible integer lots)
      2. Remove stocks with missing/non-positive latest price
      3. Remove stocks with insufficient OHLCV data (< 252 trading days)
      4. Rank remaining by expected return (via factor model + shrinkage)
      5. Return top max_candidates stocks

    Args:
        config: holdings.yaml config dict
        max_candidates: maximum pool size (default 25)
        min_candidates: minimum required (default 10, warns if not met)

    Returns:
        (candidates, diag) tuple:
          candidates: list of ticker strings
          diag: dict with exclusion info
    """
    from src.fetcher import STOCK_DB, TICKER_TO_CODE
    from src.data_store import load_cache

    A = config["portfolio"]["total_asset_value"]
    U = config["parameters"]["weight_upper"]
    max_lot_cost = U * A

    diag = {
        "universe": "30-stock local cache",
        "universe_count": 0,
        "excluded": [],
        "exclusion_reasons": {},
    }

    # Load prices
    prices_path = os.path.join(SCRIPT_DIR, "prices.json")
    if not os.path.exists(prices_path):
        return config.get("candidates", []), {"error": "prices.json not found"}
    with open(prices_path, "r", encoding="utf-8") as f:
        prices_dict = json.load(f)

    # Load qfq cache for data quality check
    qfq_path = os.path.join(SCRIPT_DIR, "data", "normalized", "daily_ohlcv_qfq.csv")
    qfq_df = load_cache(qfq_path)
    qfq_counts = {}
    if qfq_df is not None:
        for code, grp in qfq_df.groupby("code"):
            qfq_counts[code] = len(grp)

    diag["universe_count"] = len(prices_dict)

    # Build candidate list from cache
    all_tickers = []
    for code, price in prices_dict.items():
        ticker = STOCK_DB.get(code, code)
        lot_cost = price * 100

        reason = None
        if lot_cost > max_lot_cost:
            reason = f"lot_cost={lot_cost:,.0f} > {max_lot_cost:,.0f} (U={U}*A={A})"
        elif price <= 0 or np.isnan(price):
            reason = "invalid price"
        elif qfq_counts.get(code, 0) < 252:
            reason = f"insufficient data ({qfq_counts.get(code, 0)} days < 252)"

        if reason:
            diag["excluded"].append({"ticker": ticker, "code": code, "reason": reason})
            diag["exclusion_reasons"][ticker] = reason
        else:
            all_tickers.append(ticker)

    if len(all_tickers) < min_candidates:
        diag["warning"] = (
            f"Only {len(all_tickers)} candidates pass filters "
            f"(min required: {min_candidates})"
        )

    # Rank by expected return
    if len(all_tickers) > max_candidates:
        ranked = _rank_by_expected_return(all_tickers, config)
        candidates = ranked[:max_candidates]
    else:
        candidates = all_tickers

    diag["candidates_before_ranking"] = len(all_tickers)
    diag["candidates_after_ranking"] = len(candidates)
    return candidates, diag


def _rank_by_expected_return(tickers, config):
    """Rank tickers by expected return (factor model + shrinkage)."""
    from src.data_reader import read_data
    from src.factors import compute_factor_scores, composite_expected_return
    from src.expected_return import shrink_expected_returns

    data = read_data(
        os.path.join(SCRIPT_DIR, "fetched_data.xlsx"), tickers)
    returns = data["returns"]

    factor_z = compute_factor_scores(returns)
    mu_factor = composite_expected_return(factor_z, weights=None)
    mu_final, _ = shrink_expected_returns(
        mu_factor, config, returns=returns, factor_scores=factor_z)

    ranking = sorted(
        zip(tickers, mu_final), key=lambda x: -x[1])
    return [t for t, _ in ranking]
