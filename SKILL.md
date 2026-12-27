---
name: crazy-swarm
description: >-
  Orchestrate a heterogeneous DIY multi-agent swarm ("Crazy Swarm") where the
  host AI agent acts as Coordinator and dispatches diverse Model x Harness CLI
  workers (Codex CLI, Claude Code, Pi CLI, OpenCode, and Direct API) across
  pluggable API supplies (native CLI logins, OpenRouter, custom relays, official
  API keys, or local Ollama/vLLM). Use when the user invokes "crazy swarm",
  "multi-model brainstorm", "blind critique", or wants heterogeneous research or
  engineering ideation across multiple models and agent harnesses.
---

# Crazy Swarm (Portable Mode A: Heterogeneous Ideation & Blind Critique)

You (the current conversation) act as the **Coordinator**. You dispatch heterogeneous `Model x Harness` workers in parallel using the bundled script [crazy_swarm.py](./scripts/crazy_swarm.py), run blind cross-model red-team critiques, and synthesize the final ranked recommendations.

All Mode-A workers run strictly **read-only**. No plaintext API keys are ever written to configs or run logs.

## First-Time Setup Check

Before running any task, verify the user's local environment at **zero API cost**:

```bash
python scripts/crazy_swarm.py doctor
```

If `$CRAZY_SWARM_HOME` (default `~/.crazy-swarm`) is not initialized yet, run:

```bash
python scripts/crazy_swarm.py init
```

`init` detects installed CLI harnesses (`codex`, `claude`, `pi`, `opencode`) and available API supplies (native logins, `OPENROUTER_API_KEY`, official provider env vars, custom OpenAI/Anthropic relay env vars, or local Ollama) and writes starter `providers.json` and `rosters.json` into `$CRAZY_SWARM_HOME`. See [api-supply-guide.md](./references/api-supply-guide.md) when helping the user configure a new provider or relay.

> Tip for tight system disks: set `CRAZY_SWARM_HOME=/path/on/data-drive/crazy-swarm` so all run logs, boards, and ephemeral Pi/OpenCode configs stay off the OS drive.

## Mandatory Coordinator Workflow

### Step 1: Frame & Dry-Run Plan (Zero Cost)

1. Clarify the user's prompt and note any optional local context directory (`--context-dir`) or key files (`--files`).
2. Run a zero-cost dry-run plan to inspect the exact lineup and readiness:
   ```bash
   python scripts/crazy_swarm.py plan --roster default --context-dir "<dir>"
   ```
3. **Cost-Approval Gate**: Show the user the exact `(worker, harness, provider, model)` lineup and wait for explicit approval before executing any paid API or subscription calls (unless the user already approved that exact run in the current message).

### Step 2: Stage 1 — Blind Parallel Divergence (`diverge`)

1. Save the refined prompt to a temp/run file (or pass `--prompt`) and launch workers concurrently in read-only mode:
   ```bash
   python scripts/crazy_swarm.py diverge --prompt-file "<prompt.md>" --roster default --context-dir "<dir>"
   ```
   - Pass `--no-tools` for purely conceptual prompts that do not need local file reading.
   - Override presets on the fly with `--workers [id=]harness:provider/model` (e.g. `pi:openrouter/moonshotai/kimi-k2.5`).
2. **Optional Host Synergy**: While Stage 1 runs, you may optionally run a web search or native read-only subagent using your host quota to check recent literature / prior art.
3. Inspect the generated outputs inside `$CRAZY_SWARM_HOME/runs/<run_id>/`:
   - `board_public.md` (labeled by worker)
   - `board_blind.md` (anonymized as `Proposal A / B / C / ...`)
   - `dashboard.html` (interactive local browser board with Blind / Unblind toggle)

### Step 3: Stage 2 — Blind Red-Team Critique (`critique`, optional or requested)

Feed `board_blind.md` to adversarial reviewers so model/harness branding cannot bias scoring:

```bash
python scripts/crazy_swarm.py critique --run-id <run_id> --roster critique
```

Inspect `critique_board.md`, `blind_map.json`, and the updated `dashboard.html`.

### Step 4: Unblind & Synthesize

Deliver a concise decision report to the user:
1. **Ranked Top Ideas** (idea, originating `Model x Harness`, Novelty / Feasibility / Impact summary).
2. **Cross-Pollination Hybrids** (best mechanism from Proposal X combined with framing/evaluation from Proposal Y).
3. **Kill List & Fatal Risks** (ideas rejected by red-team critique or colliding with prior art).
4. **Smallest Falsifiable Next Experiment** to validate the winning idea.
