---
name: crazy-swarm
description: >-
  Orchestrate a heterogeneous multi-agent swarm ("Crazy Swarm v2") where the host
  AI agent acts as Coordinator and dispatches high-concurrency Model x Harness
  combinations (Codex CLI, Claude Code, Pi CLI, OpenCode, Direct API) across
  pluggable API supplies. Supports Mode A (read-only research ideation / engineering
  RFCs + blind red-team critique) and Mode B (isolated git worktree parallel coding
  + automated --eval-cmd benchmarking + diff comparison + winner merge), with a
  Swarm-parity live dynamic web dashboard. Use whenever the user invokes "crazy swarm",
  "模式A", "模式B", "多模型并行实验", "多模型头脑风暴", or wants Model x Harness
  parallel experimentation with live board supervision.
---

# Crazy Swarm v2 (Mode A Ideation & Mode B Parallel Worktree Experiments)

You (the current conversation) are the **Coordinator**. You drive heterogeneous `Model x Harness` combinations through the single unified script [crazy_swarm.py](./scripts/crazy_swarm.py) and its live dashboard renderer [dashboard_ui.py](./scripts/dashboard_ui.py).

All personal configs, run logs, and isolated git worktrees live in `$CRAZY_SWARM_HOME` (defaults to `~/.crazy-swarm`; users on tight system drives set `CRAZY_SWARM_HOME` to a data drive).

## Mandatory Ideation Rule: Always Include Gemini 4 (Neon & Carbon)

**Gemini 4 Neon** and **Gemini 4 Carbon** excel at high-novelty ideation and problem reframing. Whenever running **Mode A ideation** (or brainstorming before Mode B), ALWAYS include Gemini 4 Neon and/or Carbon in the panel via either:
1. **Direct `agy` CLI Harness (recommended, included in `default` & `ideation_frontier` rosters)**:
   - `agy` × `native/gemini-4-neon-high` (or `gemini-4-neon-xhigh`)
   - `agy` × `native/gemini-4-carbon-high`
   - Uses your signed-in Antigravity quota directly (zero third-party relay cost) and works in both Mode A and Mode B!
2. **Host Native Subagent + `inject` (alternative when coordinating inside Antigravity Desktop)**:
   - Spawn `invoke_subagent` with `Model: "Gemini Neon (High)"` and/or `"Gemini Carbon (High)"` in parallel with CLI workers, then merge their markdown outputs into the exact same blind board and dashboard before Stage 2 critique:
     ```bash
     python scripts/crazy_swarm.py inject --run-id <RUN_ID> --id agy_neon --harness antigravity --model gemini-4-neon-high --file "<neon_out.md>"
     ```

## Human-Supervision Reporting Standard (Always Follow)

When reporting swarm progress in chat or on the dashboard:
- **Use concise Chinese by default** (matching the user's language).
- **Hide internal agent plumbing noise** (raw worktree paths, temp JSON paths, verbose logs) from top-level human updates — surface them only if asked or inside collapsible details.
- **Bold key progress signals and breakthroughs** (e.g., **【重大突破】**, new best metric scores, test pass counts, winner branch, or blocking risks).

## First-Time Check (Zero Cost)

```bash
python scripts/crazy_swarm.py doctor
```

If `$CRAZY_SWARM_HOME` is not configured yet, run `python scripts/crazy_swarm.py init` and consult [api-supply-guide.md](./references/api-supply-guide.md).

## Mandatory Cost-Approval Gate

Before invoking `diverge`, `critique`, `experiment`, or `smoke-test` (anything that calls paid APIs or subscriptions):
1. Run a zero-cost dry-run plan first:
   ```bash
   python scripts/crazy_swarm.py plan --stage experiment --roster default --context-dir "<repo>"
   ```
   Or for a Cartesian `Model x Harness` sweep:
   ```bash
   python scripts/crazy_swarm.py plan --stage experiment --harnesses codex claude pi opencode --models provider/m1 provider/m2
   ```
2. Show the exact `(worker, harness, provider, model)` matrix to the user and **wait for explicit approval** before executing (unless already approved in the current request).

---

## Mode A: Read-Only Ideation / Engineering RFC + Blind Critique

```bash
# Stage 1: concurrent read-only divergence (research or engineering template)
python scripts/crazy_swarm.py diverge \
  --task-type research \
  --prompt-file "<prompt.md>" \
  --roster default \
  --context-dir "<dir>" \
  --live

# Stage 2: anonymized red-team review
python scripts/crazy_swarm.py critique --run-id <RUN_ID> --roster critique
```

- Use `--task-type engineering` for architecture RFCs, refactoring plans, and bug root-cause panels.
- Use `--no-tools` for purely conceptual ideation without local file reading.

---

## Mode B: High-Concurrency Isolated `git worktree` Experiments + Eval + Winner Merge

Each worker gets its own isolated `git worktree` and branch (`crazy/<run_id>/<worker_id>`), runs with write + test execution permissions, and is judged mechanically by `--eval-cmd` (plus optional `--metric-regex` / `--metric-name` / `--metric-goal max|min`).

```bash
# Run parallel Model x Harness experiments with live auto-refresh board
python scripts/crazy_swarm.py experiment \
  --repo "<git_repo_path>" \
  --prompt-file "<task.md>" \
  --harnesses codex claude pi opencode \
  --models "<provider/modelA>" "<provider/modelB>" \
  --concurrency 6 \
  --eval-cmd "pytest -q" \
  --metric-regex "AUROC[=:]\s*([0-9.]+)" \
  --metric-name "AUROC" \
  --metric-goal max \
  --live
```

### Reviewing Results, Merging Winner, and Cleaning Up

1. Open the Live Dynamic Board (`http://127.0.0.1:8765` while running, or reopen anytime via `python scripts/crazy_swarm.py serve --run-id <RUN_ID>`) or static `$CRAZY_SWARM_HOME/runs/<RUN_ID>/dashboard.html`.
2. Summarize the leaderboard for the user (highlighting **breakthrough metrics**, pass/fail status, and high-level diff trade-offs without dumping internal paths).
3. Once the user picks a winner, merge cleanly into the main repo and prune temporary worktrees:
   ```bash
   python scripts/crazy_swarm.py merge --run-id <RUN_ID> --worker <WINNER_ID>
   python scripts/crazy_swarm.py cleanup --run-id <RUN_ID> --keep-winner <WINNER_ID> --delete-branches
   ```
