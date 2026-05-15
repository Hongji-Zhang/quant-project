---
name: portfolio-optimize
description: A股量化组合优化 — 整数手约束下最大化夏普比率。当用户询问"优化组合""调仓方案""推荐组合"或任何A股持仓调整请求时调用。任务开始前应先调用 quant-guardrails。
---

# Portfolio Optimize

## Trigger

- "帮我优化投资组合" / "调仓方案" / "推荐组合"
- "我有XX万，持有XX" / "加仓XX" / "减仓XX"
- 任何涉及 A 股持仓调整的请求

## Guardrails (先调用 quant-guardrails)

- 默认不联网，不运行 `--fetch` / `update_data`
- 不接入真实券商 API
- 不修改 `_eval_lots_obj()` k==1 逻辑
- 默认 `integer_search_method: exhaustive`

## Stable Baseline

```bash
python pipeline.py --data fetched_data.xlsx --kmax 4
```

当前配置: weight_lower=0.03, weight_upper=0.22, min_invested_ratio=0.80, target_return=0.0003 (manual, 日频), risk_free_rate=0.00004 (日频), time_budget_seconds=30

## Workflow

### Step 1: 提取用户参数

| 参数 | 默认值 | 如何识别 |
|------|--------|---------|
| total_asset_value | 500000 | "XX万" "总资产XX" |
| positions | 空仓 | "持有XX%的YY" "当前持仓ZZ" |
| kmax | 4 | "最多X只" |
| target_return | 0.0003 | "目标收益X%" (日频) |

### Step 2: 更新 holdings.yaml

修改 `portfolio.total_asset_value` / `positions` / `candidates` / `parameters.kmax`。

positions 格式:
```yaml
positions:
  - ticker: HIK
    shares: 3000          # 优先用 shares
    market_value: 106650  # fallback
```

### Step 3: 运行优化

```bash
python pipeline.py --data fetched_data.xlsx --kmax <N>
```

如果网络可用且用户明确要求: `python pipeline.py --fetch --kmax <N>`（需要授权）。

### Step 4: 验证输出

```bash
python dry_run.py                    # 单次成交验证
python paper_ledger.py               # 记录到 ledger
python paper_ledger.py --summary     # 查看历史
```

### Step 5: 呈现结果

读取 `output/trade_orders.txt`，突出:
- 选中股票 + 权重 + 手数
- 买卖操作 + 预估成本
- 投入金额 vs 现金
- 夏普 / 收益 / 风险

## 搜索方法

| KMAX | 方法 | 说明 |
|------|------|------|
| ≤5 | exhaustive (默认) | 全局最优 |
| ≥6 | continuous_repair | 推荐，快速合规 |
| — | greedy_beam | experimental，不推荐 |

## 当前候选池 (15 stocks)

| Ticker | 名称 | Ticker | 名称 |
|--------|------|--------|------|
| WLY | 五粮液 | LZJ | 泸州老窖 |
| MT | 贵州茅台 | PAB | 平安银行 |
| CMB | 招商银行 | ABC | 农业银行 |
| HIK | 海康威视 | BOE | 京东方A |
| LUXSHARE | 立讯精密 | BYD | 比亚迪 |
| CATL | 宁德时代 | LONGI | 隆基绿能 |
| HENGRUI | 恒瑞医药 | MINDRAY | 迈瑞医疗 |
| ZIJIN | 紫金矿业 | | |

## 模型说明

整数手约束下最大化交易成本调整后夏普比率:
$$ \max \frac{w'(\mu - r_f \cdot \mathbf{1}) - c \cdot \text{turnover}}{\sqrt{w'\Sigma w}} $$

其中 `w_i = n_i × 100 × p_i / A`（n_i 为整数手数）。所有收益率/利率为**日频**。

约束: 预算、KMAX 持仓数、个股权重 [3%, 22%]、行业 ≤25% + ≤3只、最大回撤 ≤20%、最低投资 80%、目标收益、换手 ≤100%。

## 故障排查

- INFEASIBLE → 检查 `output/constraint_diagnostics.txt`
- 超时 → 改用 `continuous_repair` 或减小 KMAX
- 网络错误 → 使用 `--data fetched_data.xlsx`（无需联网）
