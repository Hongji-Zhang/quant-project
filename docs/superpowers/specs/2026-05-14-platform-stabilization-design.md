# Paper Observation Research Platform Stabilization — Design

**Date:** 2026-05-14
**Approach:** 方案一 (full coverage, lean depth)

## Outputs

| Goal | File | Type |
|------|------|------|
| A | `docs/project_state_audit.md` | Audit doc |
| B | `project_healthcheck.py` | Script |
| C | `docs/paper_parallel_observation.md` | Update existing |
| D | `docs/kmax_candidate_decision_policy.md` | Decision policy |
| E | `.gitignore` | Minor update |
| F | `docs/minimum_validation_matrix.md` | Validation matrix |
| G | `docs/current_handoff_summary.md` | Handoff summary |

## Healthcheck Script

10 checks, outputs to `paper_trading/healthcheck/`. Never alters official baseline.
Auto-restores KMAX=5 if output/results.json is wrong.

## Commits

1. `feat: add project healthcheck script`
2. `docs: add project state audit`
3. `docs: add KMAX policy, validation matrix, runbook, handoff`

## Boundaries

No changes to: holdings.yaml, corporate_actions.yaml, optimizer, pipeline core, output/results.json ownership.
