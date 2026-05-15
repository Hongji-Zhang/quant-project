# Paper Parallel Observation — 运行说明

## 1. 这个机制解决什么问题

KMAX=4 已于 2026-05-14 正式转为 official baseline（七轮回测 + strategy diagnostics 验证通过）。本机制用于在 paper trading 环境下持续并行观察 KMAX=4 (official) 和 KMAX=5 (reference)，验证 official baseline 切换的长期稳定性，积累跨市场环境的对比数据。

本机制：
- 每次同时运行 KMAX=4 (official) 和 KMAX=5 (reference) pipeline
- 生成对比报告、交易差异、风险检查
- 追加历史观察记录，支持跨期汇总分析
- 运行后恢复 `output/results.json` 为 KMAX=4 official baseline

## 2. 为什么 KMAX=4 现在是 official

七轮回测验证 + strategy diagnostics 全部通过：

- **3年窗口 (2023-2025)**: K4 Sharpe 0.977 vs K5 0.930 (+0.048)
- **4年窗口 (2022-2025)**: K4 Sharpe 0.233 vs K5 0.101 (+0.132)
- **5年窗口 (2021-2025)**: K4 Sharpe 0.245 vs K5 0.203 (+0.042)
- K4 在所有窗口回撤更低、权益更高
- K4 选股更稳定（100% 一致 vs K5 60%）
- μ predictive power: IC=0.37 t=2.30 (K4) vs IC=0.23 t=1.35 (K5)
- Strategy beats CSI300 by +26.7%, beats EW by +9.2%
- 决策策略条件全部满足

## 3. 为什么继续并行观察 KMAX=5

- SLSQP 非确定性可能产生单次波动
- 从空仓起步的观察与实际持仓调仓有差异
- 需要在不同市场环境下交叉验证
- 保守原则：official 切换后仍需积累 paper 数据确认长期稳定性
- KMAX=5 作为 historical comparison reference 保留

## 4. 如何运行

### 完整观察周期

```bash
python paper_parallel_compare.py --data fetched_data.xlsx
```

这会：
1. 运行 KMAX=4 pipeline → `paper_trading/parallel_observation/latest_k4_candidate/`
2. 运行 KMAX=5 pipeline → `paper_trading/parallel_observation/latest_k5_official/`
3. 对两个结果执行 dry_run 验证
4. 对两个结果执行 paper_ledger 记账（各自独立账本）
5. 生成 comparison_report.md, comparison_summary.json, trade_diff.csv
6. 追加 observation_history.csv 和 observation_history.jsonl
7. 恢复 `output/results.json` 为 KMAX=4 official baseline
8. 验证 output/results.json 归属正确性

### 仅重新生成报告（不重跑 pipeline）

```bash
python paper_parallel_compare.py --skip-run
```

读取已有的 k5/k4 目录结果，重新生成对比报告并追加历史记录。适用于：
- 之前的报告有问题需要修复后重新生成
- 只想更新历史记录

注意：`--skip-run` 仍然会追加历史记录（当前状态就是一次观察）。

### 生成历史汇总

```bash
python paper_parallel_compare.py --history-summary
python paper_parallel_compare.py --history-summary --last 10
```

输出 `observation_history_summary.md` 和 `observation_history_summary.json`。

## 5. 输出文件说明

| 文件 | 路径 | 说明 |
|------|------|------|
| `comparison_report.md` | `paper_trading/parallel_observation/` | 11 节完整对比报告 |
| `comparison_summary.json` | `paper_trading/parallel_observation/` | 结构化对比数据 |
| `trade_diff.csv` | `paper_trading/parallel_observation/` | 逐 ticker 交易差异 |
| `observation_history.csv` | `paper_trading/parallel_observation/` | 历史观察记录 (CSV) |
| `observation_history.jsonl` | `paper_trading/parallel_observation/` | 历史观察记录 (JSONL) |
| `observation_history_summary.md` | `paper_trading/parallel_observation/` | 历史汇总报告 |
| `observation_history_summary.json` | `paper_trading/parallel_observation/` | 历史汇总数据 |
| K4 results | `paper_trading/parallel_observation/latest_k4_candidate/` | KMAX=4 完整 pipeline 输出 + ledger |
| K5 results | `paper_trading/parallel_observation/latest_k5_official/` | KMAX=5 完整 pipeline 输出 + ledger |

**重要：以上所有文件均为 gitignored，不会被提交到仓库。**

### 关于目录名的说明 (legacy directory names)

目录名 `latest_k5_official/` 和 `latest_k4_candidate/` 是历史遗留命名（在 KMAX=4 转正之前创建）。为了保持向后兼容、不破坏已有 paper observation 历史数据，这些目录名保持不变。

**当前真实角色以代码逻辑和报告文本为准，不受目录名影响：**

| 目录名 (磁盘) | 代码中的角色 | 真实含义 |
|---------------|-------------|---------|
| `latest_k4_candidate/` | KMAX=4 official | official baseline 输出 |
| `latest_k5_official/` | KMAX=5 reference | 历史对比参考 |

- `observation_history.csv` 中的 `official_kmax` 字段始终为 `4`
- 报告标题和表格表头写明 "KMAX=4 (official) | KMAX=5 (reference)"
- `output/results.json` 运行后恢复为 KMAX=4

**不要仅凭目录名判断当前 official baseline。**

## 6. 观察目标

Official baseline 已切换到 KMAX=4。持续并行观察 KMAX=5 用于：

1. **确认 K4 Sharpe 优势持续**: K4 在 ≥60% 的观察中 Sharpe 优于 K5
2. **监控回撤**: K4 daily_max_drawdown 不显著高于 K5（差异 < 3pp）
3. **验证投资率**: K4 invested_ratio 持续 ≥80%
4. **选股稳定性**: K4 选股与历史回测核心持仓（NAURA/ABC/ZIJIN）一致
5. **约束合规**: 所有风险检查持续通过
6. **成本可控**: K4 交易成本不显著高于 K5（差异 < ¥2,000 或 0.4% AUM）

**如果单次 K4 输给 K5**：属于正常现象。SLSQP 非确定性 + 单一价格快照可能导致 K4 某次表现不如 K5。关注多期均值和趋势，不因单次结果做决定。

## 7. 注意事项

- **不接实盘**: 本机制仅用于 paper trading 观察
- **不自动修改 default**: KMAX=4 已是 official baseline，不自动回退
- **output/results.json 归属**: 每次运行后自动恢复为 KMAX=4 official baseline，并验证
- **不扩股票池**: 使用现有 29-candidate 静态池
- **不改 optimizer**: 不修改 `_eval_lots_obj()` 或搜索逻辑
- **不做因子模型变更**: 不修改 expected_return / covariance 估计方法
- **不做 dynamic_pool**: 保持 static pool 模式
- **不联网**: 不使用 `--fetch` 或任何网络数据源

## 8. Paper Ledger 独立账本

KMAX=4 和 KMAX=5 各自拥有独立的 ledger：
- K4: `paper_trading/parallel_observation/latest_k4_candidate/ledger.csv`
- K5: `paper_trading/parallel_observation/latest_k5_official/ledger.csv`

使用 `paper_ledger.py --ledger-dir <path>` 可以查看独立账本：
```bash
python paper_ledger.py --summary --ledger-dir paper_trading/parallel_observation/latest_k4_candidate
python paper_ledger.py --summary --ledger-dir paper_trading/parallel_observation/latest_k5_official
```

不传 `--ledger-dir` 时，行为与之前完全一致（使用 `paper_trading/ledger.csv`）。

## 9. 常见问题

### Q: 为什么单次 K4 可能输给 K5？

A: SLSQP/continuous_repair 优化器存在运行间非确定性。单次 paper observation 是单点快照，不等同于多期回测均值。历史七轮回测 + strategy diagnostics 中 K4 在所有维度均优于 K5，单次 paper 的差异在非确定性范围内。

### Q: 为什么还需要继续观察？

A: Official baseline 已切换。持续观察的目的是确认 K4 在不同市场环境下的长期稳定性，以及尽早发现可能的问题（如极端市场条件下 K4 表现恶化）。

### Q: SLSQP 非确定性有多大影响？

A: 在 KMAX Repeat Validation Phase 中，K4 同一配置 5 次运行权益标准差 ¥4,049 (0.6% of AUM)，Sharpe 标准差 0.026。K5 波动更大（Sharpe std 0.040）。单次观察差异在 ±0.04 Sharpe 范围内不可靠。

### Q: 如果长期观察 K5 持续优于 K4 怎么办？

A: 不会自动回退。需要用户评估后明确决策。回退条件：K5 在 ≥70% 的观察中 Sharpe 优于 K4，且均值差异 ≥0.05，且持续 ≥10 次观察。

## 10. 如何确认 output/results.json 归属 KMAX=4

```bash
python -c "import json; d=json.load(open('output/results.json','r',encoding='utf-8')); print('kmax:', d['parameters']['kmax'])"
```

输出应为 `kmax: 4`。如果显示 `kmax: 5`（被异常覆盖），运行：

```bash
python pipeline.py --data fetched_data.xlsx --kmax 4
```

或者直接跑 healthcheck（会自动恢复）：

```bash
python project_healthcheck.py
```

## 11. 为什么不直接接实盘

1. 当前系统是研究/观察平台，不是交易执行系统
2. 缺少真实券商接口（华泰/QMT/PTrade）
3. 缺少日频监控和风控基础设施
4. 实盘涉及真实资金和法律合规要求
5. 需要先完成足够的 paper observation 积累

## 12. 为什么不继续优化参数

1. KMAX=4 已通过七轮回测验证 + strategy diagnostics，边际收益递减
2. 参数过拟合风险：继续调整可能拟合历史噪音
3. 当前重点是观察真实表现，不是优化历史回测
4. SLSQP 非确定性已经造成 ±0.04 Sharpe 波动
5. 更多参数调整不会改变核心结论 (K4 > K5)

## 13. 健康检查

使用统一健康检查脚本：

```bash
python project_healthcheck.py          # 完整检查 (~60s)
python project_healthcheck.py --quick  # 快速检查 (~15s, 跳过pipeline)
```

10 项检查涵盖：git / holdings / corporate_actions / output / pipeline / dry_run / ledger / paper_compare。

