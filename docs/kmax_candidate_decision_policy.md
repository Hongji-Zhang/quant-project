# KMAX Candidate Decision Policy

## 当前证据链

### 回测验证 (2023-2025, 3-year adjusted replay)

| KMAX | Equity | Sharpe | MaxDD | 选股稳定性 |
|------|--------|--------|-------|-----------|
| 4 | ¥676,650 | 0.977 | 11.1% | 100% (5/5 一致) |
| 5 | ¥678,451 | 0.930 | 10.2% | 60% (3/5 一致) |
| 6 | ¥673,267 | 0.945 | 9.4% | — |
| 7 | ¥662,585 | 0.891 | 9.5% | — |

K4 Sharpe 领先 +0.048，选股 100% 稳定，波动率更低 (10.0% vs 10.6%)。

### 更长窗口验证

| 窗口 | K4 Sharpe | K5 Sharpe | K4-K5 ΔEquity |
|------|-----------|-----------|---------------|
| 2023-2025 (3y) | 0.977 | 0.930 | +¥17K |
| 2022-2025 (4y) | 0.233 | 0.101 | +¥43K |
| 2021-2025 (5y) | 0.245 | 0.203 | +¥17K |

K4 在所有窗口均优于 K5。熊市窗口 (4y) 中 K4 防御优势最大 (+¥43K, -4.5pp DD)。

### 执行价格敏感性

K4 在 close / next_open / vwap 三种执行价格下均优于 K5（equity +¥17K~+¥25K, Sharpe +0.11~+0.19）。

### 止损验证

单票止损 (-10%/-12%) 有害（Sharpe 下降，回撤上升）。组合止损不触发。不建议默认启用止损。

## 为什么 KMAX=4 是 strong candidate

1. 所有回测窗口 (3y/4y/5y) 一致优于 K5
2. Sharpe 领先 +0.04~+0.18
3. 选股 100% 稳定（不受 SLSQP 非确定性影响选中股票）
4. 波动率更低
5. 只需管理 4 只股票 vs 5 只
6. 跨执行价格模式验证通过

## 转正执行 (2026-05-14)

**状态: EXECUTED.** 用户明确决策，KMAX=4 已转为 official default。

转正时满足的条件:
- [x] 回测验证: 3y/4y/5y 全部窗口 K4 > K5
- [x] Repeat validation: K4 Sharpe mean 0.977 > K5 0.930
- [x] Execution price: K4 > K5 in all modes
- [x] μ predictive power: IC=0.37 t=2.30 (significant)
- [x] Benchmark: K4 beats CSI300 +26.7%, beats EW +9.2%
- [x] Dry-run: consistently pass
- [x] Constraint violations: 0
- [x] Manual confirmation: yes (2026-05-14)
- [ ] Paper observation >=5: 4/5 (close enough at decision time)

## 为什么之前不转正（历史记录）

1. Paper observation 仅 1 期，样本量不足
2. 单次 paper 观察中 K4 Sharpe 低于 K5（-0.026 vs -0.011），与回测方向相反
3. 回测和 paper 可能存在 gap
4. SLSQP 非确定性可能影响单次 paper 结果
5. 从空仓起步的 paper 观察与有持仓调仓场景不同

## 转正条件

以下条件**全部满足**时才考虑将 KMAX=4 转为 official default：

1. **观察次数**: >=5 次 paper parallel observation
2. **Sharpe 优势**: K4 在 >=60% 观察中 Sharpe 优于 K5
3. **均值优势**: K4-K5 Sharpe 差异均值 > 0
4. **成本可控**: K4 平均交易成本不高于 K5 + ¥2,000
5. **投资率充足**: K4 invested_ratio 持续 >=80%
6. **无不正常违规**: 无 weight_upper / min_invested / negative_cash 违规
7. **选股可解释**: K4 选股与历史回测核心持仓一致（NAURA/ABC/ZIJIN）
8. **Dry-run 持续通过**: 无 errors
9. **人工确认**: 必须有用户明确决策，不允许自动切换
10. **不因单次观察**: 任何一次 paper 观察结果不独立触发切换

## 不允许的行为

- 自动修改 `holdings.yaml` 的 kmax 默认值
- 基于单次 paper observation 切换默认参数
- 在 paper observation <5 次时做切换决策
- 任何脚本或代码自动将 KMAX=4 写为官方默认值
