# Reference Data Cache Schema

## Overview

Reference data cache provides slow-changing reference data (corporate actions, fundamentals, classifications) for audit and future model integration. Data is stored in `data/reference/` and **not** committed to git.

## Directory

```
data/reference/
├── .gitkeep                          # committed
├── corporate_actions_full.csv        # raw fetched data (gitignored)
├── corporate_actions_normalized.csv  # standardized schema (gitignored)
├── corporate_action_candidates.csv   # raw/qfq scan candidates (gitignored)
└── reference_data_manifest.json      # metadata (gitignored)
```

## Scripts

| Script | Purpose |
|--------|---------|
| `reference_data_cache.py` | Fetch from akshare/baostock → normalized CSV + manifest |
| `corporate_action_scan.py` | Scan raw/qfq price gaps for uncovered events |

## `corporate_actions_normalized.csv` Schema

| # | Field | Type | Example | Description |
|---|-------|------|---------|-------------|
| 1 | ticker | str | BYD | Ticker matching holdings.yaml |
| 2 | code | str | 002594 | 6-digit A-share code |
| 3 | name | str | 比亚迪 | Chinese company name |
| 4 | ex_date | date | 2025-07-29 | Ex-dividend/ex-rights date |
| 5 | record_date | date | 2025-07-28 | Record date (can be NaT) |
| 6 | payment_date | date | 2025-07-30 | Cash payment date (can be NaT) |
| 7 | event_type | str | combo | cash_div / bonus_share / transfer / split / rights / combo |
| 8 | cash_dividend_per_share | float | 3.974 | Cash dividend per 1 share (CNY) |
| 9 | bonus_share_ratio | float | 0.8 | Bonus shares per 1 share (送股) |
| 10 | transfer_share_ratio | float | 1.2 | Transfer from reserves per 1 share (转增) |
| 11 | share_multiplier | float | 3.0 | 1 + bonus + transfer |
| 12 | raw_description | str | 10送8转12派39.74元 | Original description |
| 13 | source | str | akshare | Data source identifier |
| 14 | source_updated_at | datetime | 2026-05-13T18:10:10 | Fetch timestamp |
| 15 | confidence | str | high | high / medium / low |
| 16 | notes | str | status=董事会预案通过 | Additional notes |

### Event type taxonomy

| event_type | Description |
|------------|-------------|
| cash_div | Cash dividend only |
| bonus_share | Bonus shares (送股) only |
| transfer | Capital reserve transfer (转增) only |
| bonus_share,cash_div | Bonus + cash |
| transfer,cash_div | Transfer + cash |
| bonus_share,transfer | Bonus + transfer |
| combo | All three: cash + bonus + transfer |

### Per-share conversion

akshare returns values in "per 10 shares" units. All values are converted:
- `cash_dividend_per_share = 每10股派息 / 10`
- `bonus_share_ratio = 每10股送股 / 10`
- `transfer_share_ratio = 每10股转增 / 10`
- `share_multiplier = 1 + bonus_share_ratio + transfer_share_ratio`

## `corporate_action_candidates.csv` Schema

| # | Field | Type | Description |
|---|-------|------|-------------|
| 1 | ticker | str | Ticker |
| 2 | date | date | Detected anomaly date |
| 3 | raw_before | float | Raw close before |
| 4 | raw_after | float | Raw close after |
| 5 | raw_change_pct | float | Raw price change % |
| 6 | qfq_before | float | QFQ close before |
| 7 | qfq_after | float | QFQ close after |
| 8 | qfq_change_pct | float | QFQ price change % |
| 9 | implied_factor | float | Cumulative adjustment factor |
| 10 | likely_corporate_action | str | yes / possible |
| 11 | covered_by_yaml | str | yes / no |
| 12 | notes | str | Additional notes |

## `reference_data_manifest.json` Schema

Top-level keys:
- `generated_at`: ISO timestamp
- `start_date`, `end_date`: Data coverage
- `universe_size`: Number of stocks attempted
- `total_records`: Normalized event count
- `primary_source`: akshare / baostock / none
- `sources_attempted`: List of attempted sources
- `errors`: List of fetch failures
- `normalized_schema`: Field reference
- `byd_naura_verification`: Cross-check results

## Data Source Priority

1. **akshare** — `stock_fhps_detail_em()` (East Money dividend detail)
2. **baostock** — `query_dividend_data()` (Shenzhen/Shanghai exchange data)
3. **local raw/qfq inference** — via `corporate_action_scan.py`

MCP is NOT used. All data is fetched directly via Python akshare/baostock packages.

## Git Policy

- `data/reference/.gitkeep` — committed
- All `*.csv` and `*.json` under `data/reference/` — gitignored
- Source scripts (`reference_data_cache.py`, `corporate_action_scan.py`) — committed
