# A股投资组合优化工具 (整数手版 v2.3)

给定候选股票池、当前持仓和约束条件，在**整数手约束**（一手=100股）下最大化**交易成本调整后的夏普比率**，输出可直接执行的买卖指令（精确到手数）。

## 当前能做什么

- 读取本地 Excel 日频数据，15 只 A 股候选池
- 多因子预期收益估计 (动量/波动率/价值/质量/市值) + shrinkage 收缩 + 频率对齐
- Ledoit-Wolf 收缩协方差估计
- 整数手组合优化，三种搜索方法可选
- 全约束覆盖：预算、持仓数、个股权重、行业集中度、最大回撤、最低投资比例、目标收益、换手率
- 约束可行性五层诊断报告
- 实盘交易指令修复 (涨跌停/停牌/流动性/现金)
- 日频模拟引擎 (T+1)

## 快速开始

```bash
# 安装依赖
pip install numpy scipy pandas pyyaml openpyxl

# 稳定运行命令
python pipeline.py --data fetched_data.xlsx --kmax 4

# 查看结果
#   output/trade_orders.txt         — 买卖指令 (手数/股数/预估成本)
#   output/results.json             — 权重/投入/现金/夏普
#   output/results.csv              — Excel 可打开的数据表
#   output/constraint_diagnostics.txt — 约束可行性诊断
```

## 当前稳定配置 (`holdings.yaml`)

```yaml
portfolio:
  total_asset_value: 500000.00     # 总资产 50万
  positions: []                     # 当前空仓

parameters:
  risk_free_rate: 0.00004           # 日无风险利率 (~1.5%年化)
  kmax: 4                           # 命令行 --kmax 覆盖 (official baseline)
  weight_lower: 0.03                # 单只最低 3%
  weight_upper: 0.22                # 单只最高 22%
  target_return: 0.0003             # 日目标收益 (manual)
  min_invested_ratio: 0.80          # 至少投资 80%
  turnover_max: 1.00                # 最大换手 100%

optimizer:
  time_budget_seconds: 30
  integer_search_method: exhaustive # 默认，KMAX≤4 推荐
```

## 搜索方法选择

| KMAX | 推荐方法 | 配置 | 说明 |
|------|---------|------|------|
| ≤4 | `exhaustive` | (默认) | 全局最优，~30s |
| ≥6 | `continuous_repair` | `integer_search_method: continuous_repair` | 快速合规，~23s |
| — | `greedy_beam` | experimental | 当前约束下可能 INFEASIBLE，不推荐 |

## 输出示例

```
========================================================
  最优投资组合  |  KMAX=4  整数手 + 实盘修复
========================================================
  五粮液 (WLY): ¥92.13/股 0→1100股 (+1100股/11手)  20.27% ✓
  平安银行 (PAB): ¥11.30/股 0→9700股 (+9700股/97手)  21.92% ✓
  海康威视 (HIK): ¥35.55/股 0→3000股 (+3000股/30手)  21.33% ✓
  宁德时代 (CATL): ¥437.00/股 0→200股 (+200股/2手)  17.48% ✓
  ---
  投入金额: ¥405,003.00 (81.0%  ≥80% ✓)
  交易费用: ¥915.31
  交易后现金: ¥94,081.69 (19.0%)
```

## 模型说明

**目标函数**: max (w'(μ - rf·1) - cost × turnover) / √(w'Σw)

其中 `w_i = n_i × 100 × p_i / A`（n_i 为整数手数），剩余现金按无风险利率 `rf` 计息。

**约束**: 预算、KMAX 持仓数、个股权重 [3%, 22%]、行业 ≤25% + ≤3只、最大回撤 ≤20%、最低投资 80%、日目标收益 ≥0.03%、换手 ≤100%。

**所有收益率/利率均为日频**（非月频）。

## 已知限制

- 本地仅 15 只股票数据，扩展到 30/50/100 需要 `--fetch` 或手动准备数据
- `--fetch` 当前不可用 (东方财富 DPI 阻断)
- `greedy_beam` 为 experimental，当前约束下可能返回 INFEASIBLE
- KMAX=10 + exhaustive 超时 (组合爆炸)
- 不接入真实券商接口，实盘交易属于未来独立阶段

## 下一步路线

见 `docs/roadmap.md`。

## 安全说明

本工具生成交易指令供参考，**不会自动真实下单**。所有交易决策和风险由使用者自行承担。

## 依赖

Python ≥ 3.8，依赖：numpy, scipy, pandas, pyyaml, openpyxl
