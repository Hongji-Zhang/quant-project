# K4 Reporting Standard: Daily Drawdown as Primary Risk Metric

## Why daily_max_drawdown is primary
- Monthly sampling underestimates true path drawdown by 1.5-2.8x
- Daily max DD is stable across execution prices (0.61pp range)
- Monthly DD varies significantly (2.81pp range)

## Current K4 baseline
- daily_max_drawdown ≈ 15.5% (range: 15.1-15.7%)
- Based on 2023-2025 KMAX=4 close execution replay

## Reporting rules
1. All strategy reports MUST show BOTH monthly and daily drawdown
2. Daily drawdown is the primary risk metric
3. Monthly drawdown is secondary (monthly-sampled, underestimates risk)
4. "max drawdown" without qualifier is ambiguous — always specify monthly or daily

## Interpreting old data
- Old snapshots without daily_max_drawdown: only monthly is available
- Assume daily ≈ 1.5-3x monthly for rough estimation
