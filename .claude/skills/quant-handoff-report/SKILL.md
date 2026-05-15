---
name: quant-handoff-report
description: A股量化项目阶段总报告模板 — 任何阶段任务完成后调用，输出统一格式的最终交接报告。
---

# Quant Handoff Report

## Trigger

任何阶段任务完成后调用，用于输出统一总报告。

## Current Project Facts (auto-included context)

| Fact | Value |
|------|-------|
| Official baseline | **KMAX=4** |
| Historical reference | KMAX=5 |
| Primary risk metric | **daily_max_drawdown ≈ 15.5%** |
| Secondary risk metric | monthly max_drawdown ≈ 10% |
| Conservative equity baseline | ¥670,421 (close execution, 2023-2025) |
| Conservative Sharpe baseline | 0.9911 |
| output/results.json | **MUST be KMAX=4** |
| K4 vs K5 discussion | **Closed** — no further debate |
| Execution price sensitivity | **Closed** — daily DD stable (0.61pp range) |

## Report Template

所有字段必须填写，无法填写的标注 N/A 或 "无"。

```markdown
## 总报告

### 1. 完成了哪些阶段
- <phase name>

### 2. 使用了哪些 agents 和 skills
- agents: <list>
- skills: <list>

### 3. 修改了哪些文件
- <file1>
- <file2>

### 4. Commit hash 和 message
- `<hash>` <message>

### 5. 最小验证命令
```bash
python pipeline.py --data fetched_data.xlsx --kmax 4
python dry_run.py
python paper_ledger.py --summary
python project_healthcheck.py
```

### 6. 验证结果
- pipeline KMAX=4: FEASIBLE / FAIL
- dry_run: PASS / FAIL
- paper_ledger: PASS / FAIL
- healthcheck: X/11 PASS
- output/results.json: KMAX=4 / MISMATCH

### 7. 当前配置
| 参数 | 值 |
|------|-----|
| official baseline | KMAX=4 |
| integer_search_method | exhaustive |
| weight_upper | 0.22 |
| weight_lower | 0.03 |
| min_invested_ratio | 0.80 |
| candidates | 29 |

### 8. K4 风险基线
| 指标 | 值 |
|------|-----|
| daily_max_drawdown (主风险指标) | ~15.5% |
| monthly max_drawdown (辅助) | ~10% |
| daily/monthly ratio | 1.5-2.8x |
| final equity (close) | ~¥670k |
| Sharpe (close) | ~0.99 |

### 9. 是否保持既有功能正常
- dry_run.py: yes / no / N/A
- paper_ledger.py: yes / no / N/A
- paper_parallel_compare.py: yes / no / N/A
- paper_year_replay.py: yes / no / N/A

### 10. 阻塞点
- <blocker> 或 "无"

### 11. 风险或可疑结果
- <risk> 或 "无"
- 注意区分 monthly max_drawdown 和 daily_max_drawdown

### 12. 推荐下一步
- <recommendation>

### 13. git status --short
```
(clean) 或 <modified files>
```
```

## Output Rules

- 使用以上模板，不省略字段
- 每个字段至少一行，重要字段可多行
- commit hash 用 backtick 包裹
- 验证命令用 code block
- 配置用 table
- **K4 风险基线字段（第8项）必须包含 daily_max_drawdown 和 monthly_max_drawdown 双指标**
