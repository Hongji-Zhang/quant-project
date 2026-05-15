"""
Historical Paper Year Replay: walk-forward monthly rebalance simulation.

Simulates monthly portfolio rebalancing from start_date to end_date using
strict look-ahead prevention. Training data is truncated at each decision date,
execution prices come from raw OHLCV close on execution date.

Usage:
    python paper_year_replay.py --start 2025-01-01 --end 2026-01-01
    python paper_year_replay.py --start 2025-01-01 --end 2026-01-01 --capital 500000 --kmax 5
    python paper_year_replay.py --summary
    python paper_year_replay.py --audit
"""

import argparse
import json
import os
import sys
import time
import yaml
import threading
import numpy as np
import pandas as pd

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from src.optimizer import optimize
from src.data_reader import read_data, compute_covariance
from src.cost_model import AShareCostModel
from src.constraints import load_sector_map

LOT_SIZE = 100
DEFAULT_RAW_CACHE = os.path.join(SCRIPT_DIR, "data", "normalized", "daily_ohlcv_raw.csv")
DEFAULT_DATA = os.path.join(SCRIPT_DIR, "fetched_data.xlsx")
DEFAULT_CONFIG = os.path.join(SCRIPT_DIR, "holdings.yaml")
DEFAULT_OUTPUT_DIR = os.path.join(SCRIPT_DIR, "paper_trading")


def load_raw_cache(path):
    """Load raw OHLCV cache. Returns DataFrame with parsed types."""
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"])
    # code is stored as int (e.g. 1 → "000001")
    df["code"] = df["code"].astype(str).str.zfill(6)
    return df


def get_execution_prices(raw_df, target_date, candidates, code_to_ticker,
                         mode="close"):
    """Get execution prices for candidates on target_date.

    Args:
        mode: "close" (default), "next_open" (next trading day open),
              "vwap" (amount/volume on target_date)

    Returns (N,) array of prices, with NaN for missing.
    """
    target_ts = pd.Timestamp(target_date)
    ticker_to_code = {v: k for k, v in code_to_ticker.items()}

    prices = np.full(len(candidates), np.nan)
    for i, ticker in enumerate(candidates):
        code = ticker_to_code.get(ticker)
        if code is None:
            continue

        if mode == "next_open":
            # Find the next trading day after target_date
            stock_data = raw_df[raw_df["code"] == code].copy()
            stock_data = stock_data.sort_values("date")
            next_rows = stock_data[stock_data["date"] > target_ts]
            if len(next_rows) > 0:
                row = next_rows.iloc[0]
                prices[i] = float(row["open"])
            else:
                # Fallback: use close on target_date (last trading day)
                day_rows = stock_data[stock_data["date"] == target_ts]
                if len(day_rows) > 0:
                    prices[i] = float(day_rows.iloc[0]["close"])
        elif mode == "vwap":
            day_data = raw_df[raw_df["date"] == target_ts]
            row = day_data[day_data["code"] == code]
            if len(row) > 0:
                r = row.iloc[0]
                vol = float(r["volume"])
                amt = float(r["amount"])
                if vol > 0 and amt > 0:
                    prices[i] = amt / vol
                else:
                    prices[i] = float(r["close"])  # fallback
        else:  # "close" (default)
            day_data = raw_df[raw_df["date"] == target_ts]
            row = day_data[day_data["code"] == code]
            if len(row) > 0:
                prices[i] = float(row.iloc[0]["close"])
    return prices


def get_trading_days(raw_df, start, end):
    """Get sorted list of trading days in [start, end]."""
    dates = pd.to_datetime(raw_df["date"].unique())
    dates = dates[(dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))]
    return sorted(dates)


def find_monthly_rebalance_dates(trading_days):
    """Pick first trading day of each month from the trading_days list."""
    df = pd.DataFrame({"date": trading_days})
    df["year_month"] = df["date"].dt.to_period("M")
    rebalance_dates = df.groupby("year_month")["date"].min().tolist()
    return sorted(rebalance_dates)


def slice_training_data(returns_df, decision_date, lookback=252):
    """Extract training returns up to decision_date.

    Args:
        returns_df: DataFrame with date column + ticker columns (daily returns)
        decision_date: cutoff date (inclusive)
        lookback: max number of past trading days to use

    Returns:
        (n_days, n_stocks) ndarray of training returns
    """
    ret_df = returns_df.copy()
    ret_df["date"] = pd.to_datetime(ret_df["date"])
    mask = ret_df["date"] <= pd.Timestamp(decision_date)
    train = ret_df[mask].tail(lookback)
    # Drop date column, keep only ticker columns
    ticker_cols = [c for c in train.columns if c != "date"]
    vals = train[ticker_cols].values.astype(float)
    vals = np.nan_to_num(vals, nan=0.0)
    return vals, list(ticker_cols)


def compute_wmap(candidates, holdings_shares, prices, total_equity):
    """Compute current weight map from shares-based holdings.

    Args:
        candidates: list of ticker strings
        holdings_shares: dict ticker -> shares held
        prices: (N,) per-share prices at execution date
        total_equity: current total equity (cash + holdings value)

    Returns:
        (N,) wmap array
    """
    wmap = np.zeros(len(candidates))
    for i, ticker in enumerate(candidates):
        shares = holdings_shares.get(ticker, 0)
        if shares > 0 and not np.isnan(prices[i]):
            wmap[i] = shares * prices[i] / total_equity
    return wmap


def execute_trades(target_lots, current_shares, prices, cash, cost_model, candidates):
    """Execute trades to move from current holdings to target lots.

    Strategy: sell excess first (to raise cash), then buy deficits.
    Never goes negative in cash or shares.

    Args:
        target_lots: dict ticker -> target lots (from optimizer)
        current_shares: dict ticker -> current shares
        prices: dict ticker -> price_per_share
        cash: float, available cash before trades
        cost_model: AShareCostModel instance
        candidates: list of ticker strings

    Returns:
        trades: list of trade dicts
        new_shares: dict ticker -> shares after trades
        new_cash: float after all trades
        total_cost: float
    """
    trades = []
    new_shares = dict(current_shares)
    new_cash = float(cash)
    total_cost = 0.0
    total_sell_proceeds = 0.0

    # Convert target lots to shares
    target_shares = {}
    for ticker, lots in target_lots.items():
        target_shares[ticker] = int(lots) * LOT_SIZE

    # 1. Sell excess positions
    for ticker in candidates:
        current = new_shares.get(ticker, 0)
        target = target_shares.get(ticker, 0)
        if current > target:
            sell_shares = current - target
            price = prices.get(ticker, np.nan)
            if np.isnan(price) or price <= 0:
                continue
            sell_amount = sell_shares * price
            cost_info = cost_model.sell_cost(sell_amount)
            proceeds = sell_amount - cost_info["total"]
            new_cash += proceeds
            new_shares[ticker] = target
            total_cost += cost_info["total"]
            total_sell_proceeds += sell_amount
            trades.append({
                "ticker": ticker,
                "action": "SELL",
                "shares": sell_shares,
                "lots": sell_shares // LOT_SIZE,
                "price": round(price, 2),
                "amount": round(sell_amount, 2),
                "cost": cost_info["total"],
                "proceeds": round(proceeds, 2),
            })

    # 2. Buy new positions
    for ticker in candidates:
        current = new_shares.get(ticker, 0)
        target = target_shares.get(ticker, 0)
        if target > current:
            buy_shares = target - current
            price = prices.get(ticker, np.nan)
            if np.isnan(price) or price <= 0:
                continue
            buy_amount = buy_shares * price
            cost_info = cost_model.buy_cost(buy_amount)
            needed = buy_amount + cost_info["total"]

            if needed > new_cash:
                # Reduce buy to fit available cash
                max_buy_shares = int((new_cash - cost_model.min_commission) /
                                    (price * (1 + cost_model.commission_rate +
                                              cost_model.transfer_fee_rate +
                                              cost_model.slippage_rate)))
                max_buy_shares = AShareCostModel.round_lots(max_buy_shares)
                if max_buy_shares <= 0:
                    trades.append({
                        "ticker": ticker,
                        "action": "BUY_SKIPPED",
                        "shares": 0,
                        "lots": 0,
                        "price": round(price, 2),
                        "amount": 0,
                        "cost": 0,
                        "proceeds": 0,
                        "reason": "cash insufficient",
                    })
                    new_shares[ticker] = current  # unchanged
                    continue
                buy_shares = max_buy_shares
                buy_amount = buy_shares * price
                cost_info = cost_model.buy_cost(buy_amount)
                needed = buy_amount + cost_info["total"]

            if needed <= new_cash:
                new_cash -= needed
                new_shares[ticker] = current + buy_shares
                total_cost += cost_info["total"]
                trades.append({
                    "ticker": ticker,
                    "action": "BUY",
                    "shares": buy_shares,
                    "lots": buy_shares // LOT_SIZE,
                    "price": round(price, 2),
                    "amount": round(buy_amount, 2),
                    "cost": cost_info["total"],
                    "proceeds": -round(needed, 2),
                })
            else:
                trades.append({
                    "ticker": ticker,
                    "action": "BUY_SKIPPED",
                    "shares": 0,
                    "lots": 0,
                    "price": round(price, 2),
                    "amount": 0,
                    "cost": 0,
                    "proceeds": 0,
                    "reason": "cash insufficient",
                })

    return trades, new_shares, new_cash, total_cost


def compute_total_equity(holdings_shares, prices, cash):
    """Compute total equity = cash + sum(shares * price)."""
    equity = cash
    for ticker, shares in holdings_shares.items():
        price = prices.get(ticker, 0)
        if not np.isnan(price):
            equity += shares * price
    return equity


def compute_portfolio_return(equity_before, equity_after):
    """Simple period return."""
    if equity_before <= 0:
        return 0.0
    return (equity_after - equity_before) / equity_before


def compute_max_drawdown(equity_series):
    """Compute max drawdown from equity series."""
    if len(equity_series) < 2:
        return 0.0
    peak = equity_series[0]
    mdd = 0.0
    for val in equity_series:
        if val > peak:
            peak = val
        dd = (peak - val) / peak
        if dd > mdd:
            mdd = dd
    return mdd


# ── Winsorize returns ────────────────────────────────────────────────

def winsorize_returns_matrix(returns, lower_pct, upper_pct):
    """Winsorize each column (stock) of returns matrix at given percentiles.

    Args:
        returns: (T, N) numpy array of daily returns (fractional, e.g. 0.01 = 1%)
        lower_pct: lower percentile (e.g. 1.0 for 1st percentile)
        upper_pct: upper percentile (e.g. 99.0 for 99th percentile)

    Returns:
        Winsorized copy of returns array (same shape).
    """
    clipped = returns.copy()
    for j in range(clipped.shape[1]):
        col = clipped[:, j]
        lower = np.percentile(col, lower_pct)
        upper = np.percentile(col, upper_pct)
        clipped[:, j] = np.clip(col, lower, upper)
    return clipped


# ── Corporate action handling ───────────────────────────────────────
def load_corporate_actions(yaml_path):
    """Load corporate action events from YAML config.

    Returns list of event dicts sorted by ex_date, or empty list if file missing.
    Each event: {ticker, code, ex_date (pd.Timestamp), share_multiplier,
                 cash_dividend_per_share, description}
    """
    if not os.path.exists(yaml_path):
        return []
    with open(yaml_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not data or "events" not in data:
        return []
    events = []
    for ev in data["events"]:
        ex_date = pd.Timestamp(ev["ex_date"])
        events.append({
            "ticker": ev["ticker"],
            "code": ev.get("code", ""),
            "ex_date": ex_date,
            "share_multiplier": float(ev.get("share_multiplier", 1.0)),
            "cash_dividend_per_share": float(ev.get("cash_dividend_per_share", 0.0)),
            "description": ev.get("description", ""),
        })
    events.sort(key=lambda e: e["ex_date"])
    return events


def apply_corporate_actions(holdings, cash, events, from_date, to_date):
    """Apply corporate actions for events in (from_date, to_date].

    Modifies holdings (shares *= multiplier) and cash in place.
    Returns (holdings, cash) for convenience.

    Args:
        holdings: dict ticker -> shares (mutated)
        cash: float (mutated)
        events: list of corporate action event dicts
        from_date: pd.Timestamp, exclusive lower bound
        to_date: pd.Timestamp, inclusive upper bound
    """
    for ev in events:
        if from_date < ev["ex_date"] <= to_date:
            ticker = ev["ticker"]
            if ticker in holdings and holdings[ticker] > 0:
                old_shares = holdings[ticker]
                # Cash dividend first (before share adjustment)
                if ev["cash_dividend_per_share"] > 0:
                    div_amount = old_shares * ev["cash_dividend_per_share"]
                    cash += div_amount
                # Share multiplier
                holdings[ticker] = old_shares * ev["share_multiplier"]
    return holdings, cash


def load_returns_df(data_path, candidates):
    """Load daily returns DataFrame from fetched_data.xlsx."""
    from src.data_reader import peek_data_tickers
    data_tickers = peek_data_tickers(data_path)

    # Map tickers
    data = read_data(data_path, candidates)
    dates = data["dates"]
    returns_arr = data["returns"]
    tickers = data["stock_names"]

    df = pd.DataFrame(returns_arr, columns=tickers)
    df.insert(0, "date", dates)
    return df


def resolve_target_return(mu_window):
    """Compute target_return as P35 of window mean returns, floored at 0.0."""
    valid = mu_window[~np.isnan(mu_window)]
    if len(valid) == 0:
        return 0.0
    q35 = float(np.quantile(valid, 0.35))
    return max(q35, 0.0)


def _optimize_with_timeout(mu, sigma, wmap, config, prices, sector_map,
                           max_dd, train_subset, use_industry, timeout_sec=30):
    """Run optimize() in a thread with timeout. Returns (result, timed_out)."""
    result_holder = [None]
    error_holder = [None]

    def _target():
        try:
            result_holder[0] = optimize(
                mu, sigma, wmap, config, prices=prices,
                sector_map=sector_map,
                max_drawdown_limit=max_dd,
                daily_returns=train_subset,
                no_industry_constraint=not use_industry,
                return_diagnostics=True,
            )
        except Exception as e:
            error_holder[0] = e

    thread = threading.Thread(target=_target, daemon=True)
    thread.start()
    thread.join(timeout=timeout_sec)

    if thread.is_alive():
        # Timed out
        return None, True
    if error_holder[0] is not None:
        raise error_holder[0]
    return result_holder[0], False


class YearReplay:
    def __init__(self, start, end, capital, config_path, kmax,
                 output_dir, max_drawdown=0.20, use_industry=True,
                 valuation_mode="raw", winsorize_returns=None,
                 execution_price="close",
                 single_stop_loss=None, portfolio_stop_loss=None):
        self.start = start
        self.end = end
        self.initial_capital = capital
        self.config_path = config_path
        self.kmax = kmax
        self.output_dir = output_dir
        self.max_drawdown = max_drawdown
        self.use_industry = use_industry
        self.valuation_mode = valuation_mode
        self.winsorize_returns = winsorize_returns  # None or (lower_pct, upper_pct)
        self.execution_price = execution_price  # "close", "next_open", "vwap"
        self.single_stop_loss = single_stop_loss  # None or float (e.g. 0.08 = 8%)
        self.portfolio_stop_loss = portfolio_stop_loss  # None or float
        self.corporate_actions = []

        # Stop-loss tracking
        self.cost_basis = {}       # ticker -> avg_entry_price
        self.peak_equity = capital  # peak equity since start
        self.stop_loss_events = []  # list of trigger records

        # State
        self.cash = capital
        self.holdings = {}         # ticker -> shares
        self.equity_history = []   # (date, equity)
        self.records = []          # per-rebalance record
        self.all_trades = []       # all trades
        self.bugs = []
        self.lookahead_risks = []
        self.raw_equity_series = []  # parallel raw equity for comparison mode

        # Daily mark-to-market tracking
        self._period_states = []     # snapshots: {date, holdings, cash} per rebalance
        self.daily_equity = []       # [{date, equity, cash, market_value, drawdown}]
        self.daily_max_drawdown = 0.0

    def run(self):
        print("=" * 60)
        print(f"  Paper Year Replay: {self.start} → {self.end}")
        print("=" * 60)

        # ── Load config ───────────────────────────────────────
        with open(self.config_path, "r", encoding="utf-8") as f:
            self.config = yaml.safe_load(f)
        self.config["parameters"]["kmax"] = self.kmax
        self.config["parameters"]["target_return"] = 0.0  # will be updated per window
        # Reduce time budget for per-window optimization
        if "optimizer" not in self.config:
            self.config["optimizer"] = {}
        self.config["optimizer"]["time_budget_seconds"] = 20
        self.config["optimizer"]["integer_search_method"] = "exhaustive"
        self.prefilter_top = 8  # pre-filter to top-N candidates by training mu per window
        candidates = self.config["candidates"]
        print(f"  候选池: {len(candidates)} 只")
        print(f"  KMAX = {self.kmax}")

        # ── Load code mapping ─────────────────────────────────
        from src.fetcher import STOCK_DB, TICKER_TO_CODE
        self.code_to_ticker = STOCK_DB
        self.ticker_to_code = TICKER_TO_CODE

        # ── Load raw OHLCV cache ──────────────────────────────
        print(f"\n加载 raw OHLCV 缓存...")
        raw_df = load_raw_cache(DEFAULT_RAW_CACHE)
        print(f"  {len(raw_df)} 行, {raw_df['code'].nunique()} 只股票")

        # ── Load returns data ─────────────────────────────────
        print(f"\n加载收益率数据...")
        returns_df = load_returns_df(DEFAULT_DATA, candidates)
        print(f"  {len(returns_df)} 个交易日, {len(returns_df.columns)-1} 列")

        # Verify candidates have data
        ret_tickers = set(returns_df.columns) - {"date"}
        missing = set(candidates) - ret_tickers
        if missing:
            msg = f"候选股缺收益率数据: {missing}"
            print(f"  WARNING: {msg}")
            self.bugs.append(msg)
            candidates = [t for t in candidates if t in ret_tickers]
            self.config["candidates"] = candidates

        # ── Load sector map ───────────────────────────────────
        sector_map = None
        if self.use_industry:
            try:
                sector_map = load_sector_map(candidates)
                print(f"  行业映射: {len(set(sector_map.values()))} 个行业")
            except Exception as e:
                print(f"  WARNING: 行业映射加载失败: {e}")
                self.use_industry = False

        # ── Cost model ────────────────────────────────────────
        cost_model = AShareCostModel(self.config)

        # ── Find trading days and rebalance schedule ──────────
        trading_days = get_trading_days(raw_df, self.start, self.end)
        if len(trading_days) < 2:
            sys.exit(f"错误: 区间 {self.start}~{self.end} 交易日不足 ({len(trading_days)}天)")

        self.first_trading_day = trading_days[0]
        self.last_trading_day = trading_days[-1]
        print(f"\n交易日范围: {self.first_trading_day.date()} ~ {self.last_trading_day.date()}")
        print(f"共 {len(trading_days)} 个交易日")

        # ── Load corporate actions ──────────────────────────────
        corp_actions_path = os.path.join(SCRIPT_DIR, "corporate_actions.yaml")
        if self.valuation_mode in ("adjusted", "both"):
            self.corporate_actions = load_corporate_actions(corp_actions_path)
            if self.corporate_actions:
                print(f"\n已加载 {len(self.corporate_actions)} 个公司事件:")
                for ev in self.corporate_actions:
                    print(f"  {ev['ticker']} ({ev['code']}) {ev['ex_date'].date()}: "
                          f"×{ev['share_multiplier']:.4f} {ev.get('description','')}")
                for ev in self.corporate_actions:
                    if ev["ex_date"] < self.first_trading_day:
                        msg = (f"未来函数风险: {ev['ticker']} 除权日 {ev['ex_date'].date()} "
                               f"早于首个交易日 {self.first_trading_day.date()}")
                        print(f"  WARNING: {msg}")
                        self.lookahead_risks.append(msg)
            else:
                print(f"\nWARNING: corporate_actions.yaml 为空或缺失")
                self.valuation_mode = "raw"

        rebalance_dates = find_monthly_rebalance_dates(trading_days)
        print(f"调仓月份: {len(rebalance_dates)} 个")
        for d in rebalance_dates:
            print(f"  {d.date()}")

        # ── Get all trading days for decisions ────────────────
        # decision_date = last trading day before execution_date
        all_dates_series = pd.to_datetime(raw_df["date"].unique())
        all_dates_series = all_dates_series[(all_dates_series >= pd.Timestamp("2021-01-01")) &
                                            (all_dates_series <= pd.Timestamp(self.end))]
        all_dates = sorted(all_dates_series)

        # ── Run monthly rebalances ────────────────────────────
        print(f"\n{'='*60}")
        print(f"  开始模拟调仓")
        print(f"{'='*60}")

        N = len(candidates)
        self._all_candidates = list(candidates)  # save for daily equity lookup
        equity_series = [self.initial_capital]
        last_exec_date = self.first_trading_day  # for corporate action windowing

        # Save initial period state (all cash, no holdings) for daily tracking
        self._period_states.append({
            "date": self.first_trading_day,
            "holdings": {},
            "cash": float(self.initial_capital),
        })

        for ri, exec_date in enumerate(rebalance_dates):
            exec_date_ts = pd.Timestamp(exec_date)

            # ── Apply corporate actions for window (last_exec_date, exec_date_ts] ──
            if self.valuation_mode == "both":
                # Snapshot raw equity before applying adjustments
                prices_raw_snap = self._get_price_dict(raw_df, exec_date_ts, candidates)
                raw_eq = compute_total_equity(self.holdings, prices_raw_snap, self.cash)
                self.raw_equity_series.append(raw_eq)
            self._apply_corporate_actions_if_needed(last_exec_date, exec_date_ts)
            last_exec_date = exec_date_ts

            # Find decision_date: last trading day < execution_date
            prior_dates = [d for d in all_dates if d < exec_date_ts]
            if len(prior_dates) == 0:
                decision_date = exec_date_ts
            else:
                decision_date = prior_dates[-1]

            print(f"\n── 调仓 #{ri+1} ──────────────────────────────")
            print(f"  决策日: {decision_date.date()}  执行日: {exec_date.date()}")

            # ── Training data ─────────────────────────────────
            train_returns, train_tickers = slice_training_data(
                returns_df, decision_date, lookback=252)
            n_train = len(train_returns)
            print(f"  训练窗口: {n_train} 天")

            if n_train < 20:
                print(f"  WARNING: 训练数据不足 ({n_train}天)，跳过")
                self.records.append({
                    "rebalance_idx": ri + 1,
                    "decision_date": str(decision_date.date()),
                    "execution_date": str(exec_date.date()),
                    "feasible": False,
                    "infeasible_reason": "insufficient_training_data",
                    "predicted_monthly_return": 0.0,
                    "realized_monthly_return": 0.0,
                    "benchmark_ew_monthly_return": 0.0,
                })
                # Still record equity (no change)
                prices_dict = self._get_price_dict(raw_df, exec_date_ts, candidates)
                eq = compute_total_equity(self.holdings, prices_dict, self.cash)
                equity_series.append(eq)
                self._period_states.append({
                    "date": exec_date, "holdings": dict(self.holdings),
                    "cash": float(self.cash),
                })
                continue

            # ── Compute mu, sigma ─────────────────────────────
            # Only keep candidates that are in train_tickers
            cand_indices = []
            for i, t in enumerate(candidates):
                if t in train_tickers:
                    cand_indices.append((i, train_tickers.index(t)))

            if len(cand_indices) < 2:
                print(f"  WARNING: 训练数据中候选股不足 ({len(cand_indices)})，跳过")
                self.records.append({
                    "rebalance_idx": ri + 1,
                    "decision_date": str(decision_date.date()),
                    "execution_date": str(exec_date.date()),
                    "feasible": False,
                    "infeasible_reason": "insufficient_candidates_in_training",
                    "predicted_monthly_return": 0.0,
                    "realized_monthly_return": 0.0,
                    "benchmark_ew_monthly_return": 0.0,
                })
                prices_dict = self._get_price_dict(raw_df, exec_date_ts, candidates)
                eq = compute_total_equity(self.holdings, prices_dict, self.cash)
                equity_series.append(eq)
                self._period_states.append({
                    "date": exec_date, "holdings": dict(self.holdings),
                    "cash": float(self.cash),
                })
                continue
            active_candidates = [candidates[i] for i, _ in cand_indices]
            active_indices = [j for _, j in cand_indices]
            train_subset = train_returns[:, active_indices]

            mu_full = np.mean(train_subset, axis=0)
            train_sigma = train_subset
            if self.winsorize_returns is not None:
                lower_pct, upper_pct = self.winsorize_returns
                train_sigma = winsorize_returns_matrix(train_subset, lower_pct, upper_pct)
            sigma_full = compute_covariance(train_sigma, method="ledoit_wolf")

            # ── Pre-filter: top-N by mu to keep optimization fast ──
            if self.prefilter_top and len(active_candidates) > self.prefilter_top:
                # Always keep currently-held stocks (need to potentially sell them)
                held_set = {t for t, s in self.holdings.items() if s > 0}
                mu_ranked = np.argsort(-mu_full)
                top_indices = set()
                for idx in mu_ranked:
                    if len(top_indices) >= self.prefilter_top:
                        break
                    top_indices.add(int(idx))
                # Add held stocks
                for i, t in enumerate(active_candidates):
                    if t in held_set:
                        top_indices.add(i)
                top_indices = sorted(top_indices)
                # Remap: active_candidates → filtered, train_subset → filtered columns
                train_col_indices = [active_indices[j] for j in top_indices]
                active_candidates = [active_candidates[j] for j in top_indices]
                mu_full = mu_full[top_indices]
                sigma_full = sigma_full[np.ix_(top_indices, top_indices)]
                train_subset = train_returns[:, train_col_indices]
                print(f"  预筛选: {len(top_indices)} 只候选 (top-{self.prefilter_top} mu + 持仓)")

            # Set target_return per window
            target = resolve_target_return(mu_full)
            self.config["parameters"]["target_return"] = target

            # ── Execution prices ───────────────────────────────
            prices_full = get_execution_prices(
                raw_df, exec_date_ts, active_candidates, self.code_to_ticker,
                mode=self.execution_price)

            n_missing = int(np.sum(np.isnan(prices_full)))
            if n_missing > 0:
                missing_tickers = [active_candidates[i] for i in range(len(active_candidates))
                                   if np.isnan(prices_full[i])]
                print(f"  WARNING: {n_missing} 只缺执行价格: {missing_tickers[:5]}...")
                # Drop stocks with missing prices
                valid_mask = ~np.isnan(prices_full)
                if np.sum(valid_mask) < 2:
                    print(f"  有效价格不足，跳过本轮")
                    self.records.append({
                        "rebalance_idx": ri + 1,
                        "decision_date": str(decision_date.date()),
                        "execution_date": str(exec_date.date()),
                        "feasible": False,
                        "infeasible_reason": "insufficient_execution_prices",
                        "predicted_monthly_return": 0.0,
                        "realized_monthly_return": 0.0,
                        "benchmark_ew_monthly_return": 0.0,
                    })
                    self._period_states.append({
                        "date": exec_date, "holdings": dict(self.holdings),
                        "cash": float(self.cash),
                    })
                    continue
                active_candidates = [active_candidates[i] for i in range(len(active_candidates))
                                     if valid_mask[i]]
                mu_full = mu_full[valid_mask]
                sigma_full = sigma_full[np.ix_(valid_mask, valid_mask)]
                prices_full = prices_full[valid_mask]

            # ── Current state ──────────────────────────────────
            prices_dict = {active_candidates[i]: prices_full[i]
                          for i in range(len(active_candidates))}
            current_equity = compute_total_equity(self.holdings, prices_dict, self.cash)

            # Build wmap from current holdings
            wmap = compute_wmap(active_candidates, self.holdings, prices_full, current_equity)

            # Update config for this run
            self.config["candidates"] = active_candidates
            self.config["portfolio"]["total_asset_value"] = float(current_equity)
            # Set positions for build_wmap
            positions = []
            for ticker, shares in self.holdings.items():
                if shares > 0 and ticker in prices_dict:
                    positions.append({
                        "ticker": ticker,
                        "market_value": shares * prices_dict[ticker],
                    })
            self.config["portfolio"]["positions"] = positions

            # ── State BEFORE ───────────────────────────────────
            cash_before = float(self.cash)
            holdings_before = dict(self.holdings)
            invested_before = sum(self.holdings.get(t, 0) * prices_dict.get(t, 0)
                                 for t in self.holdings if t in prices_dict)

            n_holdings_before = sum(1 for s in self.holdings.values() if s > 0)

            # ── Stop-Loss Check ─────────────────────────────────
            stop_loss_triggered = False
            stop_loss_type = None
            stop_loss_tickers = []

            # Update peak equity
            if current_equity > self.peak_equity:
                self.peak_equity = current_equity

            # Portfolio-level stop-loss (highest priority)
            if (self.portfolio_stop_loss is not None and
                self.peak_equity > 0 and
                current_equity / self.peak_equity - 1 < -self.portfolio_stop_loss):
                stop_loss_triggered = True
                stop_loss_type = f"portfolio_{self.portfolio_stop_loss:.0%}"
                stop_loss_tickers = [t for t, s in self.holdings.items() if s > 0]
                print(f"  STOP-LOSS: 组合回撤 {(1 - current_equity/self.peak_equity)*100:.1f}% "
                      f"> {self.portfolio_stop_loss*100:.0f}% (peak={self.peak_equity:,.0f})")

            # Single-stock stop-loss
            if (not stop_loss_triggered and self.single_stop_loss is not None):
                for ticker, shares in list(self.holdings.items()):
                    if shares <= 0:
                        continue
                    price_now = prices_dict.get(ticker)
                    cost = self.cost_basis.get(ticker)
                    if price_now and cost and cost > 0:
                        loss_pct = price_now / cost - 1
                        if loss_pct < -self.single_stop_loss:
                            stop_loss_tickers.append(ticker)
                            loss_str = f"{loss_pct*100:.1f}%"
                            print(f"  STOP-LOSS: {ticker} 亏损 {loss_str} "
                                  f"> {self.single_stop_loss*100:.0f}% "
                                  f"(cost={cost:.2f}, now={price_now:.2f})")
                if stop_loss_tickers:
                    stop_loss_triggered = True
                    stop_loss_type = f"single_{self.single_stop_loss:.0%}"

            if stop_loss_triggered:
                # Sell affected stocks at current prices
                for ticker in stop_loss_tickers:
                    shares = self.holdings.get(ticker, 0)
                    if shares > 0 and ticker in prices_dict:
                        price = prices_dict[ticker]
                        proceeds = shares * price
                        cost_dict = cost_model.trade_cost("sell", proceeds)
                        cost = cost_dict.get("total", cost_dict.get("total_cost", proceeds * 0.00051))
                        self.cash += proceeds - cost
                        total_cost_recorded = cost
                        if ticker in self.cost_basis:
                            del self.cost_basis[ticker]
                        self.all_trades.append({
                            "rebalance_idx": ri + 1,
                            "date": str(exec_date.date()),
                            "ticker": ticker,
                            "action": "STOP_SELL",
                            "shares": -shares,
                            "price": round(price, 2),
                            "amount": -proceeds,
                            "cost": round(cost, 2),
                        })
                # Remove sold holdings
                for ticker in stop_loss_tickers:
                    self.holdings[ticker] = 0

                # Record stop-loss event
                new_eq = compute_total_equity(
                    {t: s for t, s in self.holdings.items() if s > 0},
                    prices_dict, self.cash)
                self.stop_loss_events.append({
                    "rebalance_idx": ri + 1,
                    "date": str(exec_date.date()),
                    "type": stop_loss_type,
                    "tickers": stop_loss_tickers,
                    "peak_equity": round(self.peak_equity, 2),
                    "equity_before": round(current_equity, 2),
                    "equity_after": round(new_eq, 2),
                })

                # Record as a no-optimize rebalance
                self.records.append({
                    "rebalance_idx": ri + 1,
                    "decision_date": str(decision_date.date()),
                    "execution_date": str(exec_date.date()),
                    "cash_before": cash_before,
                    "cash_after": round(self.cash, 2),
                    "equity_before": round(current_equity, 2),
                    "equity_after": round(new_eq, 2),
                    "invested_before": round(invested_before, 2),
                    "invested_after": 0,
                    "invested_ratio": 0,
                    "n_holdings": 0,
                    "n_buys": 0,
                    "n_sells": len(stop_loss_tickers),
                    "turnover": round(sum(
                        abs(self.holdings.get(t, 0)) * prices_dict.get(t, 0)
                        for t in stop_loss_tickers) / current_equity
                        if current_equity > 0 else 0, 4),
                    "total_cost": round(total_cost_recorded, 2),
                    "selected_tickers": "",
                    "feasible": True,
                    "infeasible_reason": "",
                    "stop_loss": stop_loss_type,
                    "sharpe_objective": 0,
                    "expected_return": 0,
                    "portfolio_std": 0,
                })
                equity_series.append(new_eq)
                self.peak_equity = max(self.peak_equity, new_eq)
                # Reset cost basis for next rebalance
                self.cost_basis = {}
                self._period_states.append({
                    "date": exec_date, "holdings": dict(self.holdings),
                    "cash": float(self.cash),
                })
                continue  # skip optimization this period

            # ── Optimize ───────────────────────────────────────
            print(f"  求解最优组合 (target_return={target:.6f})...")
            try:
                result = optimize(
                    mu_full, sigma_full, wmap, self.config, prices=prices_full,
                    sector_map=sector_map if self.use_industry else None,
                    max_drawdown_limit=self.max_drawdown,
                    daily_returns=train_subset,
                    no_industry_constraint=not self.use_industry,
                    return_diagnostics=True,
                )
            except Exception as e:
                print(f"  ERROR: optimize() 异常: {e}")
                self.bugs.append(f"Rebalance {ri+1}: optimize() crashed: {e}")
                result = None

            # ── Check feasibility ──────────────────────────────
            if result is None or (isinstance(result, dict) and result.get("status") == "infeasible"):
                infeasible_reason = "no_feasible_solution"
                if isinstance(result, dict) and "optimizer_stats" in result:
                    stats = result["optimizer_stats"]
                    infeasible_reason = f"no_feasible: dd={stats.get('dd_rejected',0)} wt={stats.get('weight_rejected',0)} tg={stats.get('target_rejected',0)}"

                print(f"  INFEASIBLE: {infeasible_reason}")
                self.records.append({
                    "rebalance_idx": ri + 1,
                    "decision_date": str(decision_date.date()),
                    "execution_date": str(exec_date.date()),
                    "cash_before": cash_before,
                    "cash_after": cash_before,
                    "equity_before": current_equity,
                    "equity_after": current_equity,
                    "invested_before": invested_before,
                    "invested_after": invested_before,
                    "invested_ratio": invested_before / current_equity if current_equity > 0 else 0,
                    "n_holdings": n_holdings_before,
                    "n_buys": 0,
                    "n_sells": 0,
                    "turnover": 0,
                    "total_cost": 0,
                    "selected_tickers": "",
                    "feasible": False,
                    "infeasible_reason": infeasible_reason,
                    "sharpe_objective": 0,
                    "expected_return": 0,
                    "portfolio_std": 0,
                })
                equity_series.append(current_equity)
                continue

            # ── Extract target portfolio ───────────────────────
            target_indices = result["indices"]
            target_tickers = [active_candidates[i] for i in target_indices]
            target_lots_arr = result["lots"]
            target_weights_arr = result["weights"]
            sharpe_obj = result.get("objective", 0)

            # Build target lots dict
            target_lots = {}
            for i, idx in enumerate(target_indices):
                ticker = active_candidates[idx]
                target_lots[ticker] = int(target_lots_arr[i])

            print(f"  目标组合: {target_tickers}")
            print(f"  目标权重: {[f'{w:.1%}' for w in target_weights_arr]}")
            print(f"  目标手数: {[target_lots[t] for t in target_tickers]}")
            print(f"  Sharpe: {sharpe_obj:.4f}")

            # ── Execute trades ──────────────────────────────────
            trades, new_holdings, new_cash, total_cost = execute_trades(
                target_lots, self.holdings, prices_dict, self.cash, cost_model,
                active_candidates,
            )

            # ── State AFTER ────────────────────────────────────
            new_equity = compute_total_equity(new_holdings, prices_dict, new_cash)
            invested_after = sum(new_holdings.get(t, 0) * prices_dict.get(t, 0)
                                for t in new_holdings if t in prices_dict)
            invested_ratio = invested_after / new_equity if new_equity > 0 else 0
            n_holdings_after = sum(1 for s in new_holdings.values() if s > 0)

            n_buys = sum(1 for t in trades if t["action"] == "BUY")
            n_sells = sum(1 for t in trades if t["action"] == "SELL")
            turnover = sum(abs(t["amount"]) for t in trades
                          if t["action"] in ("BUY", "SELL"))
            turnover_ratio = turnover / current_equity if current_equity > 0 else 0

            # ── Bug checks ─────────────────────────────────────
            if new_cash < -0.01:
                msg = f"Rebalance {ri+1}: 负现金 ¥{new_cash:,.2f}"
                print(f"  BUG: {msg}")
                self.bugs.append(msg)

            for ticker, shares in new_holdings.items():
                if shares < 0:
                    msg = f"Rebalance {ri+1}: {ticker} 负持仓 {shares}股"
                    print(f"  BUG: {msg}")
                    self.bugs.append(msg)
                if shares % LOT_SIZE != 0:
                    msg = f"Rebalance {ri+1}: {ticker} 非整数手 {shares}股"
                    print(f"  BUG: {msg}")
                    self.bugs.append(msg)

            if invested_ratio < self.config["parameters"].get("min_invested_ratio", 0.8) - 0.01:
                msg = (f"Rebalance {ri+1}: invested_ratio={invested_ratio:.1%} "
                       f"< min_invested_ratio")
                print(f"  WARNING: {msg}")
                self.bugs.append(msg)

            # ── Record ─────────────────────────────────────────
            expected_ret = float(np.dot(target_weights_arr,
                                        mu_full[target_indices]))
            risk = float(np.sqrt(target_weights_arr @
                                 sigma_full[np.ix_(target_indices, target_indices)]
                                 @ target_weights_arr))

            record = {
                "rebalance_idx": ri + 1,
                "decision_date": str(decision_date.date()),
                "execution_date": str(exec_date.date()),
                "cash_before": round(cash_before, 2),
                "cash_after": round(new_cash, 2),
                "equity_before": round(current_equity, 2),
                "equity_after": round(new_equity, 2),
                "invested_before": round(invested_before, 2),
                "invested_after": round(invested_after, 2),
                "invested_ratio": round(invested_ratio, 4),
                "n_holdings": n_holdings_after,
                "n_buys": n_buys,
                "n_sells": n_sells,
                "turnover": round(turnover_ratio, 4),
                "total_cost": round(total_cost, 2),
                "selected_tickers": ",".join(target_tickers),
                "feasible": True,
                "infeasible_reason": "",
                "sharpe_objective": round(sharpe_obj, 4),
                "expected_return": round(expected_ret, 6),
                "predicted_monthly_return": round(expected_ret, 8),
                "portfolio_std": round(risk, 6),
            }
            self.records.append(record)
            equity_series.append(new_equity)

            # ── Update state ───────────────────────────────────
            self.cash = new_cash
            self.holdings = new_holdings
            self._period_states.append({
                "date": exec_date, "holdings": dict(new_holdings),
                "cash": float(new_cash),
            })

            # Record trades
            for t in trades:
                t["rebalance_idx"] = ri + 1
                t["date"] = str(exec_date.date())
            self.all_trades.extend(trades)

            # ── Update cost basis ──────────────────────────────
            for t in trades:
                ticker = t["ticker"]
                if t["action"] == "BUY":
                    shares_bought = t["shares"]
                    price = t["price"]
                    # Weighted-average cost basis
                    old_shares = max(self.holdings.get(ticker, 0) - shares_bought, 0)
                    old_cost = self.cost_basis.get(ticker, price)
                    if old_shares > 0 and old_cost > 0:
                        total_cost_old = old_shares * old_cost
                        total_cost_new = shares_bought * price
                        self.cost_basis[ticker] = (total_cost_old + total_cost_new) / (old_shares + shares_bought)
                    else:
                        self.cost_basis[ticker] = price
                elif t["action"] == "SELL":
                    if ticker in self.cost_basis and self.holdings.get(ticker, 0) == 0:
                        del self.cost_basis[ticker]
            # Initialize cost basis for any holding without one (first rebalance)
            for ticker, shares in self.holdings.items():
                if shares > 0 and ticker not in self.cost_basis and ticker in prices_dict:
                    self.cost_basis[ticker] = prices_dict[ticker]

            print(f"  交易: {n_buys}买 {n_sells}卖  成本: ¥{total_cost:,.2f}")
            print(f"  权益: ¥{current_equity:,.0f} → ¥{new_equity:,.0f}  "
                  f"投入率: {invested_ratio:.1%}")

            # Restore candidates for next iteration
            self.config["candidates"] = candidates

        # ── Build daily mark-to-market equity ──────────────────
        self._build_daily_equity(raw_df, trading_days)

        # ── Final valuation ────────────────────────────────────
        # Apply corporate actions for any events after last rebalance
        self._apply_corporate_actions_if_needed(last_exec_date, pd.Timestamp(self.last_trading_day))

        final_date = self.last_trading_day
        final_prices = self._get_price_dict(raw_df, pd.Timestamp(final_date), candidates)
        final_equity = compute_total_equity(self.holdings, final_prices, self.cash)

        # Also compute equity at end of each month (even without rebalance)
        # Use the equity_series we tracked

        print(f"\n{'='*60}")
        print(f"  模拟完成")
        print(f"{'='*60}")
        print(f"  初始资金: ¥{self.initial_capital:,.0f}")
        print(f"  最终权益: ¥{final_equity:,.0f}")
        print(f"  总收益率: {(final_equity/self.initial_capital - 1)*100:.2f}%")
        if len(equity_series) > 1:
            mdd = compute_max_drawdown(np.array(equity_series))
            print(f"  最大回撤: {mdd*100:.2f}%")

        # ── Post-process: realized returns and benchmark returns ──
        # Compute realized monthly returns from equity_series
        for i, record in enumerate(self.records):
            if record.get("feasible") and i + 1 < len(equity_series):
                prev_eq = equity_series[i]
                next_eq = equity_series[i + 1]
                if prev_eq > 0:
                    record["realized_monthly_return"] = round((next_eq - prev_eq) / prev_eq, 8)
                else:
                    record["realized_monthly_return"] = 0.0
            else:
                record["realized_monthly_return"] = 0.0

            # Compute benchmark equal-weight return for this window
            try:
                record["benchmark_ew_monthly_return"] = round(
                    self._compute_benchmark_ew_return(raw_df, record, candidates), 8)
            except Exception:
                record["benchmark_ew_monthly_return"] = 0.0

        # ── Save outputs ──────────────────────────────────────
        self._save_outputs(final_equity, equity_series, final_prices)
        return final_equity

    def _build_daily_equity(self, raw_df, trading_days):
        """Build daily mark-to-market equity series between rebalance dates.

        Iterates through saved period states (holdings + cash after each
        rebalance) and marks equity to market on every trading day. No
        trades, no optimization, no state changes -- just MTM valuation.
        """
        if not self._period_states:
            return

        trading_days_sorted = sorted(trading_days)
        # Collect all tickers ever held across all periods for price lookup
        all_tickers = set()
        for p in self._period_states:
            all_tickers.update(p["holdings"].keys())
        # Also include original candidates for completeness
        all_tickers.update(self._all_candidates)
        all_tickers = list(all_tickers)

        for i, period in enumerate(self._period_states):
            start_date = period["date"]
            holdings = period["holdings"]
            cash = period["cash"]

            # Determine end date (exclusive for intermediate, inclusive for last)
            if i + 1 < len(self._period_states):
                end_date = self._period_states[i + 1]["date"]
                include_end = False
            else:
                end_date = self.last_trading_day
                include_end = True

            # Get trading days in this period
            if include_end:
                period_days = [d for d in trading_days_sorted
                               if start_date <= d <= end_date]
            else:
                period_days = [d for d in trading_days_sorted
                               if start_date <= d < end_date]

            if not period_days:
                continue

            for day in period_days:
                try:
                    day_ts = pd.Timestamp(day)
                    prices = self._get_price_dict(raw_df, day_ts, all_tickers)
                except Exception:
                    continue

                equity = compute_total_equity(holdings, prices, cash)
                market_value = equity - cash

                self.daily_equity.append({
                    "date": str(day.date()),
                    "equity": round(equity, 2),
                    "cash": round(cash, 2),
                    "market_value": round(market_value, 2),
                })

        # Compute per-day drawdown (peak-to-trough) AFTER building series
        if self.daily_equity:
            peak = self.daily_equity[0]["equity"]
            for entry in self.daily_equity:
                eq = entry["equity"]
                if eq > peak:
                    peak = eq
                dd = (peak - eq) / peak if peak > 0 else 0.0
                entry["drawdown"] = round(dd, 6)

            daily_values = [e["equity"] for e in self.daily_equity]
            self.daily_max_drawdown = compute_max_drawdown(np.array(daily_values))

    def _apply_corporate_actions_if_needed(self, from_date, to_date):
        """Apply corporate actions between rebalance dates.

        Modifies self.holdings and self.cash in place.
        Logs adjustments to stdout.
        """
        if self.valuation_mode == "raw" or not self.corporate_actions:
            return
        old_holdings = dict(self.holdings)
        old_cash = float(self.cash)
        apply_corporate_actions(
            self.holdings, self.cash, self.corporate_actions, from_date, to_date
        )
        for ticker in set(list(old_holdings.keys()) + list(self.holdings.keys())):
            old_s = old_holdings.get(ticker, 0)
            new_s = self.holdings.get(ticker, 0)
            if old_s != new_s:
                print(f"  公司事件调整: {ticker} {old_s:.0f}股 → {new_s:.0f}股 "
                      f"(因子={new_s/old_s:.3f})")
        if self.cash > old_cash + 0.01:
            print(f"  现金分红: +¥{self.cash - old_cash:,.2f}")

    def _get_price_dict(self, raw_df, date_ts, candidates):
        prices_arr = get_execution_prices(raw_df, date_ts, candidates,
                                          self.code_to_ticker,
                                          mode=self.execution_price)
        return {candidates[i]: prices_arr[i]
                for i in range(len(candidates)) if not np.isnan(prices_arr[i])}

    def _compute_benchmark_ew_return(self, raw_df, record, all_candidates):
        """Compute equal-weight return of all candidates for this rebalance window."""
        exec_date = pd.Timestamp(record.get("execution_date"))
        # Find next execution date from records
        ridx = int(record.get("rebalance_idx", 0))
        next_exec = None
        for r in self.records:
            if int(r.get("rebalance_idx", 0)) == ridx + 1:
                nd = r.get("execution_date")
                if nd:
                    next_exec = pd.Timestamp(nd)
                break
        if next_exec is None:
            return 0.0

        returns = []
        for ticker in all_candidates:
            try:
                prices = get_execution_prices(raw_df, exec_date, [ticker], self.code_to_ticker,
                                             mode=self.execution_price)
                next_prices = get_execution_prices(raw_df, next_exec, [ticker], self.code_to_ticker,
                                                   mode=self.execution_price)
                if not np.isnan(prices[0]) and not np.isnan(next_prices[0]) and prices[0] > 0:
                    returns.append((next_prices[0] / prices[0]) - 1.0)
            except Exception:
                continue

        if returns:
            return float(np.mean(returns))
        return 0.0

    def _build_output_basename(self):
        """Build parameterized output filename base.

        Format: year_replay_{start}_{end}_{mode}_{winsorize}_{exec}_{stop}_k{kmax}
        Winsorize string: 'none' or 'w{lo}_{hi}' (underscores for readability).
        Stop-loss string: 'ns' (no stop) or 's{PCT}' (single) or 'p{PCT}' (portfolio)
          or 'sp{PCT}' (single+portfolio same threshold)
        """
        start_str = str(self.start).replace("/", "-")
        end_str = str(self.end).replace("/", "-")
        mode = self.valuation_mode
        kmax = self.kmax
        exec_str = self.execution_price  # "close", "next_open", "vwap"
        if self.winsorize_returns:
            lo, hi = self.winsorize_returns
            lo_s = str(int(lo)) if lo == int(lo) else f"{lo:.1f}"
            hi_s = str(int(hi)) if hi == int(hi) else f"{hi:.1f}"
            wr_str = f"w{lo_s}_{hi_s}"
        else:
            wr_str = "none"

        # Stop-loss suffix
        has_single = self.single_stop_loss is not None
        has_portfolio = self.portfolio_stop_loss is not None
        if has_single and has_portfolio:
            pct = int(self.single_stop_loss * 100)
            sl_str = f"sp{pct}"
        elif has_single:
            pct = int(self.single_stop_loss * 100)
            sl_str = f"s{pct}"
        elif has_portfolio:
            pct = int(self.portfolio_stop_loss * 100)
            sl_str = f"p{pct}"
        else:
            sl_str = "ns"
        return f"year_replay_{start_str}_{end_str}_{mode}_{wr_str}_{exec_str}_{sl_str}_k{kmax}"

    def _save_outputs(self, final_equity, equity_series, final_prices):
        os.makedirs(self.output_dir, exist_ok=True)

        # ── Parameterized output base name ────────────────────
        base = self._build_output_basename()

        # ── Summary CSV ───────────────────────────────────────
        summary_path = os.path.join(self.output_dir, f"{base}.csv")
        if self.records:
            df = pd.DataFrame(self.records)
            df.to_csv(summary_path, index=False, encoding="utf-8-sig")
            print(f"\n  已保存: {summary_path}")

        # ── Trades CSV ────────────────────────────────────────
        trades_path = os.path.join(self.output_dir, f"{base}_trades.csv")
        if self.all_trades:
            df_t = pd.DataFrame(self.all_trades)
            df_t.to_csv(trades_path, index=False, encoding="utf-8-sig")
            print(f"  已保存: {trades_path}")

        # ── Daily NAV CSV ─────────────────────────────────────
        daily_nav_path = os.path.join(self.output_dir, f"{base}_daily_nav.csv")
        if self.daily_equity:
            df_daily = pd.DataFrame(self.daily_equity)
            df_daily.to_csv(daily_nav_path, index=False, encoding="utf-8-sig")
            print(f"  已保存: {daily_nav_path}")

        # ── Snapshot JSON ─────────────────────────────────────
        snap_path = os.path.join(self.output_dir, f"{base}_snapshot.json")

        n_feasible = sum(1 for r in self.records if r.get("feasible"))
        n_infeasible = len(self.records) - n_feasible

        monthly_returns = []
        if len(equity_series) > 1:
            for i in range(1, len(equity_series)):
                r = (equity_series[i] - equity_series[i-1]) / equity_series[i-1]
                monthly_returns.append(round(r, 6))

        total_return = (final_equity - self.initial_capital) / self.initial_capital
        n_months = len(self.records)
        cagr = (final_equity / self.initial_capital) ** (1 / max(n_months/12, 0.083)) - 1 if n_months > 0 else 0

        # Vol and Sharpe from monthly returns
        if len(monthly_returns) > 1:
            monthly_vol = float(np.std(monthly_returns, ddof=1))
            monthly_mean = float(np.mean(monthly_returns))
            # Annualized
            ann_vol = monthly_vol * np.sqrt(12)
            ann_ret = monthly_mean * 12
            sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
        else:
            monthly_vol = 0
            ann_vol = 0
            sharpe = 0

        mdd = compute_max_drawdown(np.array(equity_series))

        total_trades = sum(r.get("n_buys", 0) + r.get("n_sells", 0) for r in self.records)
        total_cost_all = sum(r.get("total_cost", 0) for r in self.records)
        avg_invested = (np.mean([r.get("invested_ratio", 0) for r in self.records])
                        if self.records else 0)

        max_weight = 0
        final_holdings_list = []
        for ticker, shares in self.holdings.items():
            if shares > 0 and ticker in final_prices:
                price = final_prices[ticker]
                value = shares * price
                weight = value / final_equity if final_equity > 0 else 0
                max_weight = max(max_weight, weight)
                final_holdings_list.append({
                    "ticker": ticker,
                    "shares": shares,
                    "lots": shares // LOT_SIZE,
                    "price": round(price, 2),
                    "value": round(value, 2),
                    "weight": round(weight, 4),
                })

        snapshot = {
            "valuation_mode": self.valuation_mode,
            "execution_price": self.execution_price,
            "single_stop_loss": self.single_stop_loss,
            "portfolio_stop_loss": self.portfolio_stop_loss,
            "winsorize_returns": list(self.winsorize_returns) if self.winsorize_returns else None,
            "corporate_actions_applied": len(self.corporate_actions),
            "simulation_period": {
                "start": str(self.first_trading_day.date()),
                "end": str(self.last_trading_day.date()),
            },
            "initial_capital": self.initial_capital,
            "final_equity": round(final_equity, 2),
            "total_return": round(total_return, 4),
            "cagr": round(cagr, 4),
            "max_drawdown": round(mdd, 4),
            "daily_max_drawdown": round(self.daily_max_drawdown, 4),
            "daily_nav_points": len(self.daily_equity),
            "monthly_volatility": round(monthly_vol, 6),
            "annualized_volatility": round(ann_vol, 4),
            "annualized_return": round(ann_ret, 4) if len(monthly_returns) > 1 else 0,
            "sharpe_ratio": round(sharpe, 4),
            "total_trades": total_trades,
            "total_cost": round(total_cost_all, 2),
            "avg_invested_ratio": round(avg_invested, 4),
            "max_single_weight": round(max_weight, 4),
            "n_rebalances": len(self.records),
            "n_feasible": n_feasible,
            "n_infeasible": n_infeasible,
            "negative_cash_events": sum(1 for b in self.bugs if "负现金" in b),
            "negative_holdings_events": sum(1 for b in self.bugs if "负持仓" in b),
            "non_integer_lot_events": sum(1 for b in self.bugs if "非整数手" in b),
            "constraint_violations": len([b for b in self.bugs if "invested_ratio" in b]),
            "stop_loss_events": self.stop_loss_events,
            "stop_loss_trigger_count": len(self.stop_loss_events),
            "final_holdings": final_holdings_list,
            "final_cash": round(self.cash, 2),
            "monthly_returns": monthly_returns,
            "equity_series": [round(e, 2) for e in equity_series],
            "bugs_found": self.bugs,
            "lookahead_risks": self.lookahead_risks,
        }

        # Add comparison table for "both" mode
        if self.valuation_mode == "both" and self.raw_equity_series:
            comparison = []
            for i, raw_eq in enumerate(self.raw_equity_series):
                adjusted_eq = equity_series[i] if i < len(equity_series) else equity_series[-1]
                diff = adjusted_eq - raw_eq
                diff_pct = (diff / raw_eq * 100) if raw_eq > 0 else 0.0
                comparison.append({
                    "rebalance_idx": i + 1,
                    "raw_equity": round(raw_eq, 2),
                    "adjusted_equity": round(adjusted_eq, 2),
                    "difference": round(diff, 2),
                    "difference_pct": round(diff_pct, 2),
                })
            snapshot["valuation_comparison"] = comparison

        with open(snap_path, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False, indent=2)
        print(f"  已保存: {snap_path}")

        # ── Update replay index ────────────────────────────────
        index_path = os.path.join(self.output_dir, "year_replay_index.json")
        index = []
        if os.path.exists(index_path):
            try:
                with open(index_path, "r", encoding="utf-8") as f:
                    index = json.load(f)
            except Exception:
                index = []
        # Remove existing entry for same basename (update in place)
        index = [e for e in index if e.get("basename") != base]
        index.append({
            "basename": base,
            "start": str(self.start),
            "end": str(self.end),
            "valuation_mode": self.valuation_mode,
            "execution_price": self.execution_price,
            "winsorize_returns": list(self.winsorize_returns) if self.winsorize_returns else None,
            "kmax": self.kmax,
            "capital": self.initial_capital,
            "final_equity": round(final_equity, 2),
            "total_return": snapshot.get("total_return"),
            "sharpe_ratio": snapshot.get("sharpe_ratio"),
            "max_drawdown": snapshot.get("max_drawdown"),
            "timestamp": pd.Timestamp.now().isoformat(),
        })
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=2)


def print_summary():
    # Read from index if available, fall back to legacy hardcoded path
    index_path = os.path.join(DEFAULT_OUTPUT_DIR, "year_replay_index.json")
    snap_path = None

    if os.path.exists(index_path):
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                index = json.load(f)
            if index:
                latest = index[-1]  # most recent run
                snap_path = os.path.join(DEFAULT_OUTPUT_DIR, f"{latest['basename']}_snapshot.json")
                if not os.path.exists(snap_path):
                    snap_path = None
        except Exception:
            pass

    if snap_path is None:
        # Legacy fallback
        snap_path = os.path.join(DEFAULT_OUTPUT_DIR, "year_replay_2025_2026_snapshot.json")

    if not os.path.exists(snap_path):
        print("错误: 未找到 snapshot 文件，请先运行模拟")
        return

    with open(snap_path, "r", encoding="utf-8") as f:
        snap = json.load(f)

    # Show which file we're reading from
    print(f"  [读取: {os.path.basename(snap_path)}]")

    print("=" * 60)
    print("  Paper Year Replay — 汇总报告")
    print("=" * 60)
    print(f"  模拟区间: {snap['simulation_period']['start']} ~ {snap['simulation_period']['end']}")
    print(f"  估值模式: {snap.get('valuation_mode', 'raw')} "
          f"(公司事件={snap.get('corporate_actions_applied', 0)}个)")
    print(f"  执行价格: {snap.get('execution_price', 'close')}")
    print(f"  初始资金: ¥{snap['initial_capital']:,.0f}")
    print(f"  最终权益: ¥{snap['final_equity']:,.0f}")
    print(f"  总收益率: {snap['total_return']*100:.2f}%")
    print(f"  年化收益 (CAGR): {snap['cagr']*100:.2f}%")
    print(f"  最大回撤 (月度): {snap['max_drawdown']*100:.2f}%")
    daily_mdd = snap.get('daily_max_drawdown', None)
    if daily_mdd is not None:
        nav_pts = snap.get('daily_nav_points', 'N/A')
        print(f"  最大回撤 (每日): {daily_mdd*100:.2f}%  (数据点={nav_pts})")
    print(f"  年化波动率: {snap['annualized_volatility']*100:.2f}%")
    print(f"  Sharpe: {snap['sharpe_ratio']:.4f}")
    print(f"  总交易次数: {snap['total_trades']}")
    print(f"  总交易成本: ¥{snap['total_cost']:,.2f}")
    print(f"  平均资金使用率: {snap['avg_invested_ratio']*100:.1f}%")
    print(f"  最大单股权重: {snap['max_single_weight']*100:.1f}%")
    print(f"  调仓次数: {snap['n_rebalances']} (可行={snap['n_feasible']}, 不可行={snap['n_infeasible']})")
    print(f"  负现金事件: {snap['negative_cash_events']}")
    print(f"  负持仓事件: {snap['negative_holdings_events']}")
    print(f"  非整数手事件: {snap['non_integer_lot_events']}")
    print(f"  约束违规: {snap['constraint_violations']}")

    if snap.get("bugs_found"):
        print(f"\n  BUGS ({len(snap['bugs_found'])}):")
        for b in snap["bugs_found"]:
            print(f"    - {b}")

    if snap.get("lookahead_risks"):
        print(f"\n  未来函数风险 ({len(snap['lookahead_risks'])}):")
        for r in snap["lookahead_risks"]:
            print(f"    - {r}")

    # Comparison table (if available)
    comparison = snap.get("valuation_comparison")
    if comparison:
        print(f"\n  {'─'*50}")
        print(f"  Raw vs Adjusted 权益对比")
        print(f"  {'─'*50}")
        print(f"  {'调仓':>5s}  {'Raw权益':>14s}  {'调整后权益':>14s}  {'差异':>12s}  {'差异%':>8s}")
        for row in comparison:
            print(f"  {row['rebalance_idx']:5d}  ¥{row['raw_equity']:>12,.0f}  "
                  f"¥{row['adjusted_equity']:>12,.0f}  "
                  f"¥{row['difference']:>10,.0f}  {row['difference_pct']:>7.1f}%")

    print(f"\n  最终持仓:")
    for h in snap.get("final_holdings", []):
        print(f"    {h['ticker']:10s}: {h['lots']:4d}手 ({h['shares']:6d}股)  "
              f"@{h['price']:8.2f}  ¥{h['value']:>10,.0f}  ({h['weight']*100:5.1f}%)")
    print(f"    现金: ¥{snap['final_cash']:,.0f}")


def run_audit():
    """Run look-ahead and constraint audit on existing simulation outputs."""
    # Read from index if available
    index_path = os.path.join(DEFAULT_OUTPUT_DIR, "year_replay_index.json")
    snap_path = os.path.join(DEFAULT_OUTPUT_DIR, "year_replay_2025_2026_snapshot.json")
    csv_path = os.path.join(DEFAULT_OUTPUT_DIR, "year_replay_2025_2026.csv")

    if os.path.exists(index_path):
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                index = json.load(f)
            if index:
                latest = index[-1]
                snap_path = os.path.join(DEFAULT_OUTPUT_DIR, f"{latest['basename']}_snapshot.json")
                csv_path = os.path.join(DEFAULT_OUTPUT_DIR, f"{latest['basename']}.csv")
        except Exception:
            pass

    print("=" * 60)
    print("  Paper Year Replay — 审计报告")
    print("=" * 60)

    issues = 0

    # Check files exist
    if not os.path.exists(snap_path):
        print("  FAIL: snapshot 文件不存在")
        return 1
    if not os.path.exists(csv_path):
        print("  FAIL: summary CSV 不存在")
        return 1

    with open(snap_path, "r", encoding="utf-8") as f:
        snap = json.load(f)

    # 1. Look-ahead check: Verify each rebalance's execution_date > decision_date
    df = pd.read_csv(csv_path)
    if "decision_date" in df.columns and "execution_date" in df.columns:
        for i, row in df.iterrows():
            if pd.Timestamp(row["decision_date"]) > pd.Timestamp(row["execution_date"]):
                print(f"  FAIL: Rebalance {i+1}: decision_date > execution_date")
                issues += 1
    print(f"  [{'PASS' if issues == 0 else 'FAIL'}] 未来函数检查 (decision < execution)")

    # 2. Negative cash
    if snap.get("negative_cash_events", 0) > 0:
        print(f"  FAIL: {snap['negative_cash_events']} 次负现金事件")
        issues += 1
    else:
        print(f"  [PASS] 无负现金事件")

    # 3. Negative holdings
    if snap.get("negative_holdings_events", 0) > 0:
        print(f"  FAIL: {snap['negative_holdings_events']} 次负持仓事件")
        issues += 1
    else:
        print(f"  [PASS] 无负持仓事件")

    # 4. Non-integer lots
    if snap.get("non_integer_lot_events", 0) > 0:
        print(f"  FAIL: {snap['non_integer_lot_events']} 次非整数手事件")
        issues += 1
    else:
        print(f"  [PASS] 无非整数手事件")

    # 5. Feasibility rate
    n_total = snap.get("n_rebalances", 1)
    n_feasible = snap.get("n_feasible", 0)
    feas_rate = n_feasible / n_total if n_total > 0 else 0
    if feas_rate < 0.5:
        print(f"  WARN: 可行率仅 {feas_rate:.0%} ({n_feasible}/{n_total})")
    else:
        print(f"  [PASS] 可行率 {feas_rate:.0%} ({n_feasible}/{n_total})")

    # 6. Constraints
    if snap.get("constraint_violations", 0) > 0:
        print(f"  WARN: {snap['constraint_violations']} 次约束违规")
    else:
        print(f"  [PASS] 无约束违规")

    # 7. Output integrity
    final_equity_snap = snap.get("final_equity", 0)
    if final_equity_snap <= 0:
        print(f"  FAIL: 期末权益异常: ¥{final_equity_snap:,.0f}")
        issues += 1
    else:
        print(f"  [PASS] 期末权益: ¥{final_equity_snap:,.0f}")

    print(f"\n  总问题数: {issues}")
    return 0 if issues == 0 else 1


def main():
    parser = argparse.ArgumentParser(description="Paper Year Replay — 历史实盘模拟")
    parser.add_argument("--start", default="2025-01-01", help="起始日期")
    parser.add_argument("--end", default="2026-01-01", help="结束日期")
    parser.add_argument("--capital", type=float, default=500000, help="初始资金")
    parser.add_argument("--kmax", type=int, default=5, help="最大持仓数")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="配置文件路径")
    parser.add_argument("--output", default=DEFAULT_OUTPUT_DIR, help="输出目录")
    parser.add_argument("--max-drawdown", type=float, default=0.20, help="最大回撤约束")
    parser.add_argument("--no-industry", action="store_true", help="关闭行业约束")
    parser.add_argument("--valuation-mode", default="raw",
                        choices=["raw", "adjusted", "both"],
                        help="公司事件调整模式: raw(不复权,默认), adjusted(复权调整), both(对比)")
    parser.add_argument("--summary", action="store_true", help="显示汇总报告")
    parser.add_argument("--audit", action="store_true", help="运行审计检查")
    parser.add_argument("--winsorize-returns", default="none",
                        help="Winsorize returns for covariance: 'none', '1,99', '2.5,97.5'")
    parser.add_argument("--execution-price", default="close",
                        choices=["close", "next_open", "vwap"],
                        help="执行价格类型: close(默认), next_open(次日开盘), vwap(量价加权)")
    parser.add_argument("--single-stop-loss", type=float, default=None,
                        help="单票止损阈值 (e.g. 0.08 = -8%%)")
    parser.add_argument("--portfolio-stop-loss", type=float, default=None,
                        help="组合回撤止损阈值 (e.g. 0.08 = -8%%)")
    args = parser.parse_args()

    if args.summary:
        print_summary()
        return

    if args.audit:
        rc = run_audit()
        sys.exit(rc)

    # Parse winsorize-returns
    winsorize_param = None
    if args.winsorize_returns and args.winsorize_returns != "none":
        parts = args.winsorize_returns.split(",")
        if len(parts) == 2:
            winsorize_param = (float(parts[0]), float(parts[1]))

    replay = YearReplay(
        start=args.start,
        end=args.end,
        capital=args.capital,
        config_path=args.config,
        kmax=args.kmax,
        output_dir=args.output,
        max_drawdown=args.max_drawdown,
        use_industry=not args.no_industry,
        valuation_mode=args.valuation_mode,
        winsorize_returns=winsorize_param,
        execution_price=args.execution_price,
        single_stop_loss=args.single_stop_loss,
        portfolio_stop_loss=args.portfolio_stop_loss,
    )
    replay.run()

    # Print summary after run
    print_summary()

    # Auto-audit
    print()
    run_audit()


if __name__ == "__main__":
    main()
