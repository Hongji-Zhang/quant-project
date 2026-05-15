# Quant Portfolio Optimizer — Roadmap

## Completed

- [x] Phase 1: Realistic trading costs (AShareCostModel)
- [x] Phase 2: Daily simulation engine (T+1, limits)
- [x] Phase 3: Expected return shrinkage
- [x] Phase 3.1: Frequency alignment (monthly→daily)
- [x] Phase 4: ICIR dynamic factor weighting
- [x] Phase 5: Constraint feasibility diagnostics
- [x] Data Cache Layer: raw/qfq local OHLCV cache
- [x] P0 Safety Valve: time_budget_seconds
- [x] Min Invested Ratio: min_invested_ratio=0.80
- [x] Auto Target Return: target_return=auto
- [x] P1 Greedy Beam Search: integer_search_method=greedy_beam
- [x] P2 Continuous Repair: integer_search_method=continuous_repair
- [x] Claude Code project agents: 6 subagents

## Future (No ETA)

- [ ] 30-100 stock pool (requires `--fetch` or additional local data)
- [ ] P3: Simulated annealing / genetic algorithm for integer lots
- [ ] Factor timing / dynamic factor rotation
- [ ] Multi-period rebalancing simulation
- [ ] Risk parity / equal risk contribution
- [ ] Transaction cost-aware rebalancing triggers

## Not In Scope

- 华泰/QMT/PTrade broker integration
- Real-time market data
- 实盘交易执行
- Black-Litterman model
- Options / futures / bonds

## Expansion Plan (30-100 stocks)

### Prerequisites

- `--fetch` working OR `fetched_data.xlsx` with 30-100 columns
- `holdings.yaml` candidates updated to match

### Recommended Settings

```yaml
parameters:
  kmax: 10
  target_return: auto
optimizer:
  integer_search_method: continuous_repair
  repair_top_multiplier: 2
```

### Expected Performance

| Pool Size | KMAX | Method | Expected Runtime |
|-----------|------|--------|-----------------|
| 30 | 10 | continuous_repair | ~30s |
| 50 | 10 | continuous_repair | ~60s |
| 100 | 10 | continuous_repair | ~2 min |
