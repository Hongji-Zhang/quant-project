# Project State Audit

**Date:** 2026-05-14
**Latest commit:** `dbcb442` (post KMAX=4 official baseline alignment)

## Git State

```
dbcb442 docs: align all references to KMAX=4 official baseline
7658d66 feat: switch official default from KMAX=5 to KMAX=4
b2cac26 docs: add strategy diagnostics phase to PROJECT_STATUS
```

Working tree: clean.

## holdings.yaml

| 参数 | 值 |
|------|-----|
| kmax | 10 (yaml default, CLI override to 4) |
| candidates | 29 stocks |
| weight_upper | 0.25 |
| weight_lower | 0.03 |
| min_invested_ratio | 0.80 |
| total_asset_value | 500000 |
| dynamic_pool | disabled |

## output/results.json

| 字段 | 值 |
|------|-----|
| kmax | 4 |
| stocks | 4 |
| invested | 80.6% |
| sharpe | -0.0260 |
| attribution | KMAX=4 official baseline |

## corporate_actions.yaml

| 类型 | 数量 |
|------|------|
| Total | 70 |
| Share-change | 9 |
| Cash-only | 61 |
| Coverage | 2021-2025 |

## Paper Observation Status

- `paper_parallel_compare.py`: operational, K4=official, K5=reference
- Observation history: 1 record (2026-05-14)
- `--history-summary`: works, sample size warning active
- K4/K5 independent ledgers: 1 record each
- Output attribution guard: verified (KMAX=4)

## Key Scripts Status

| Script | Status |
|--------|--------|
| `pipeline.py` | FEASIBLE, KMAX=4 |
| `dry_run.py` | PASS |
| `paper_ledger.py` | OK, --ledger-dir backward compat |
| `paper_parallel_compare.py` | OK, K4 official / K5 reference |
| `paper_year_replay.py` | OK (not tested in this session) |

## Known Limitations

1. **Observation history: only 1 record** — need >=3 for statistical confidence
2. **Empty starting portfolio** — all paper observations from zero holdings
3. **Single price snapshot** — 2026-05-12, no intra-month data
4. **SLSQP non-determinism** — single-run Sharpe varies ±0.04
5. **No dynamic pool** — static 29-candidate pool only
6. **No daily simulation** — monthly rebalance frequency only
7. **No real trading integration** — paper observation only
