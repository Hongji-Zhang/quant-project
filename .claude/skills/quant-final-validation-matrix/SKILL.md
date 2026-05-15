---
name: quant-final-validation-matrix
description: A股量化项目最终验证矩阵 — 任何阶段完成后必须运行的标准验证命令集。确认 pipeline/dry_run/ledger/healthcheck 全部通过。
---

# Quant Final Validation Matrix

## Trigger

任何阶段任务完成后，提交代码前必须运行。

## Standard Verification Commands

```bash
python pipeline.py --data fetched_data.xlsx --kmax 4
python dry_run.py
python paper_ledger.py --summary
python paper_parallel_compare.py --history-summary
python project_healthcheck.py
git status
```

## Quick Verification (skip pipeline re-run)

```bash
python dry_run.py
python paper_ledger.py --summary
python project_healthcheck.py --quick
git status
```

## Additional Checks (if applicable)

```bash
# If paper_year_replay.py was modified
python paper_year_replay.py --summary

# If reporting was changed
python paper_parallel_compare.py --skip-run
```

## Pass Criteria

| Check | Must Pass? | Criteria |
|-------|-----------|----------|
| pipeline --kmax 4 | **Yes** | FEASIBLE, invested ≥80% |
| dry_run | **Yes** | All checks pass, 0 errors |
| paper_ledger --summary | **Yes** | Normal output, no errors |
| paper_parallel_compare --history-summary | **Yes** | Normal output |
| project_healthcheck | **Almost all** | 10/11 PASS acceptable (git dirty = expected before commit) |
| output/results.json | **Yes** | kmax=4, verified by healthcheck FINAL check |
| git status | **Clean after commit** | Only expected files modified |

## Healthcheck Expected Results

```
[PASS] holdings_yaml: kmax=10, candidates=29
[PASS] corporate_actions_yaml: 70 events
[PASS] output_results_exists
[PASS] output_attribution_kmax4: kmax=4
[PASS] pipeline_k4_feasible: invested=80.6%
[PASS] dry_run: pass
[PASS] paper_ledger_summary: pass
[PASS] paper_compare_skip_run: pass
[PASS] paper_compare_history_summary: pass
[PASS] FINAL_attribution_kmax4: kmax=4
```

git_status_clean may show FAIL before commit — acceptable.

## What NOT to do during verification

- Do NOT overwrite output/results.json with KMAX=5
- Do NOT run --fetch
- Do NOT run large backtests (2021-2025 replay) unless specifically required
- Do NOT modify holdings.yaml
