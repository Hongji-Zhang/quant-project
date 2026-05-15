# Minimum Validation Matrix

每次重要代码修改后，按需运行以下检查。不必每次都跑全部。

## Level 1: 基础检查（每次修改后必跑）

```bash
git status --short                                          # 确认 clean
python pipeline.py --data fetched_data.xlsx --kmax 4       # ~30s
python dry_run.py                                           # ~5s
python paper_ledger.py --summary                            # ~1s
```

判断标准:
- pipeline FEASIBLE, invested >=80%
- dry_run 全部检查通过，0 errors
- paper_ledger --summary 正常输出
- output/results.json 归属 KMAX=4

## Level 2: Paper Observation 检查（修改 paper_parallel_compare.py 后必跑）

```bash
python paper_parallel_compare.py --skip-run                 # ~10s
python paper_parallel_compare.py --history-summary          # ~1s
```

判断标准:
- --skip-run 可正常读取 latest 结果
- --history-summary 正常输出
- observation history 记录数 >=1

## Level 3: 完整观察周期（重大版本发布前）

```bash
python paper_parallel_compare.py --data fetched_data.xlsx   # ~180s
python project_healthcheck.py                               # ~60s (含 pipeline)
```

判断标准:
- K4/K5 均 FEASIBLE
- dry_run 均通过
- output/results.json 最终归属 KMAX=4
- output attribution guard 验证通过
- healthcheck 全部 10 项 PASS

## Level 4: Replay 检查（仅 replay 相关改动后）

```bash
python paper_year_replay.py --start 2023-01-01 --end 2026-01-01 \
    --capital 500000 --kmax 4 --valuation-mode adjusted       # ~5min
```

判断标准:
- 36/36 feasible
- 0 constraint violations
- 0 negative events

**不要每次都跑长窗口 replay** — 仅 replay 代码改动后跑最短窗口 (2023-2025)。

## Ledger 向后兼容检查

```bash
python paper_ledger.py --summary
python paper_ledger.py --summary --ledger-dir paper_trading
```

两个命令输出应一致（默认 ledger-dir 为 paper_trading）。

## 快速健康检查

```bash
python project_healthcheck.py --quick                       # ~15s, 跳过 pipeline
```

## 禁止事项

- 验证过程中不修改 holdings.yaml
- 验证后 output/results.json 必须归属 KMAX=4
- 不提交 paper_trading/ 或 output/ 目录下的生成文件
