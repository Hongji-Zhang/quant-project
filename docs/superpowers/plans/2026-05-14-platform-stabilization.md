# Paper Observation Research Platform Stabilization — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development

**Goal:** Stabilize the paper observation research platform with audit, healthcheck, docs, and handoff.

**Architecture:** 1 new script (`project_healthcheck.py`), 5 new docs, 1 doc update, .gitignore patch. No core code changes.

**Tech Stack:** Python 3.8+, YAML, JSON, subprocess

---

### Task 1: Project State Audit (Goal A)

**Files:**
- Create: `docs/project_state_audit.md`

- [ ] **Step 1: Gather audit data — run inspection commands**

```bash
git log --oneline -5
git status --short
python -c "import yaml; c=yaml.safe_load(open('holdings.yaml','r',encoding='utf-8')); print('kmax:', c['parameters']['kmax'], 'candidates:', len(c['candidates']))"
python -c "import yaml; c=yaml.safe_load(open('corporate_actions.yaml','r',encoding='utf-8')); print('events:', len(c['corporate_actions']))"
python -c "import json; d=json.load(open('output/results.json','r',encoding='utf-8')); print('kmax:', d['parameters']['kmax'], 'stocks:', len(d['optimal_portfolio']['stocks']))"
python paper_parallel_compare.py --history-summary 2>&1 | head -5
```

- [ ] **Step 2: Write audit doc with gathered data**

Create `docs/project_state_audit.md` with sections: git state, holdings config, output ownership, corporate actions status, paper observation status, known limitations.

- [ ] **Step 3: Commit**

```bash
git add docs/project_state_audit.md
git commit -m "docs: add project state audit"
```

### Task 2: Healthcheck Script (Goal B)

**Files:**
- Create: `project_healthcheck.py`
- Modify: `.gitignore`

- [ ] **Step 1: Write healthcheck script**

Create `project_healthcheck.py` with 10 checks:
1. git status clean
2. holdings.yaml exists/parses
3. corporate_actions.yaml exists/parses
4. output/results.json exists
5. output/results.json kmax == 5
6. pipeline KMAX=5 FEASIBLE (skip if output recent)
7. dry_run passes
8. paper_ledger --summary passes
9. paper_parallel_compare --skip-run works
10. paper_parallel_compare --history-summary works

Output to `paper_trading/healthcheck/latest_healthcheck.md` and `.json`.

- [ ] **Step 2: Update .gitignore**

Add `paper_trading/healthcheck/` to .gitignore.

- [ ] **Step 3: Run healthcheck to verify**

```bash
python project_healthcheck.py
```

- [ ] **Step 4: Commit**

```bash
git add project_healthcheck.py .gitignore
git commit -m "feat: add project healthcheck script"
```

### Task 3: Documentation Bundle (Goals C, D, E, F, G)

**Files:**
- Modify: `docs/paper_parallel_observation.md` (Goal C)
- Create: `docs/kmax_candidate_decision_policy.md` (Goal D)
- Check: `.gitignore` coverage (Goal E)
- Create: `docs/minimum_validation_matrix.md` (Goal F)
- Create: `docs/current_handoff_summary.md` (Goal G)

- [ ] **Step 1: Update paper observation runbook (Goal C)**

Add missing sections to `docs/paper_parallel_observation.md`: why KMAX=5 kept, K4 evidence summary, how to verify output ownership, decision criteria, expanded FAQ.

- [ ] **Step 2: Write KMAX candidate decision policy (Goal D)**

Create `docs/kmax_candidate_decision_policy.md` with: evidence chain (3y/4y/5y replay + repeat + exec price + stop-loss), why K4 is strong candidate, why not switch yet, 10 upgrade conditions.

- [ ] **Step 3: Verify .gitignore coverage (Goal E)**

Check all generated artifact directories are covered. Report any gaps.

- [ ] **Step 4: Write minimum validation matrix (Goal F)**

Create `docs/minimum_validation_matrix.md` with: baseline checks, paper observation checks, ledger checks, replay checks (conditional), pass criteria.

- [ ] **Step 5: Write current handoff summary (Goal G)**

Create `docs/current_handoff_summary.md` with: latest commit, official/candidate baselines, corporate actions state, completed phases, K4 evidence, runnable commands, prohibited actions, next steps.

- [ ] **Step 6: Commit**

```bash
git add docs/
git commit -m "docs: add KMAX policy, validation matrix, runbook, handoff summary"
```

### Task 4: Final Validation

- [ ] **Step 1: Run full validation suite**

```bash
python pipeline.py --data fetched_data.xlsx --kmax 5
python dry_run.py
python paper_ledger.py --summary
python paper_parallel_compare.py --skip-run
python paper_parallel_compare.py --history-summary
python project_healthcheck.py
```

- [ ] **Step 2: Verify final state**

```bash
python -c "import json; d=json.load(open('output/results.json','r',encoding='utf-8')); assert d['parameters']['kmax']==5, 'KMAX not 5!'; print('OK')"
git status --short
```

- [ ] **Step 3: Update PROJECT_STATUS.md**

Append platform stabilization phase summary.

- [ ] **Step 4: Final commit**

```bash
git add PROJECT_STATUS.md
git commit -m "docs: add platform stabilization phase summary"
```
