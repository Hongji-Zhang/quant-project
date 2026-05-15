---
name: quant-reporting-standard
description: A股量化项目K4报告标准 — 规定所有策略报告必须同时展示 monthly/daily 双回撤，daily_max_drawdown 为主风险指标
---

# Quant Reporting Standard

## Trigger

当生成策略报告、回测报告、性能摘要或更新文档中的风险指标时调用。

## K4 Official Risk Baseline

| Metric | Value | Source |
|--------|-------|--------|
| **Primary: daily_max_drawdown** | **~15.5%** (range 15.1-15.7%) | 2023-2025 K4 close/next_open/vwap |
| Secondary: monthly max drawdown | ~10% (range 8.9-11.7%) | 2023-2025 K4 close/next_open/vwap |
| Final equity (close) | ¥670,421 | Conservative baseline |
| Sharpe (close) | 0.9911 | Conservative baseline |
| Feasible | 36/36 | All execution prices |

## Mandatory Reporting Rules

### Rule 1: Always show BOTH drawdowns

Every strategy report MUST include:
```
monthly max drawdown: X.XX%
daily max drawdown: X.XX%
daily/monthly ratio: X.XXx
```

### Rule 2: daily_max_drawdown is PRIMARY

- Daily max drawdown is the **primary risk metric**
- Monthly max drawdown is a **secondary, monthly-sampled indicator**
- "max drawdown" without qualifier is **ambiguous and forbidden**

### Rule 3: Note the sampling difference

When reporting drawdown, always clarify:
> Monthly max drawdown is sampled at rebalance dates only (~13 points/year).  
> Daily max drawdown uses daily mark-to-market (~250 points/year).  
> Monthly sampling underestimates true path risk by 1.5-2.8x.

### Rule 4: Legacy data compatibility

- Old snapshots without `daily_max_drawdown` show "N/A" for daily drawdown
- Do NOT guess daily drawdown from monthly
- Flag pre-daily-tracking data clearly

## Report Template Sections

When generating a strategy performance report, include:

```markdown
## Performance Summary

| Metric | Value |
|--------|-------|
| Final equity | ¥XXX |
| Total return | XX% |
| Sharpe ratio | X.XXX |
| Monthly max drawdown | XX% |
| **Daily max drawdown** | **XX%** |
| Daily/monthly ratio | X.XXx |
| Daily NAV points | XXX |
| Feasible months | XX/XX |
| Total trades | XX |

## Risk Assessment

Primary risk metric: daily_max_drawdown = XX%
- This is ~X% of K4 baseline (~15.5%)
- Monthly sampled drawdown would report only XX% (X.XXx lower)
- Daily path risk is [acceptable/elevated/critical] relative to baseline
```

## What NOT to do

- ❌ "max drawdown = 9.84%" (ambiguous — monthly or daily?)
- ❌ "最大回撤约 10%" (no qualifier)
- ❌ Report only monthly drawdown

- ✅ "monthly max drawdown = 9.84%, daily max drawdown = 15.13%"
- ✅ "日频最大回撤 15.13%（主风险指标），月频采样回撤 9.84%（辅助）"
