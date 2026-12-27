# Crazy Swarm v2

A portable, zero-dependency **Agent Skill** for orchestrating **high-concurrency, heterogeneous `Model × Harness` swarms** — supporting both **Mode A** (blind ideation & engineering RFCs) and **Mode B** (isolated `git worktree` parallel coding, automated evaluation, diff comparison, and one-command winner merge) with a **Swarm-parity live dynamic dashboard**.

Your primary agent conversation (Antigravity, Claude Code, Codex, etc.) acts as the **Coordinator**, dispatching diverse headless CLI harnesses concurrently:

- **Antigravity CLI (`agy`)** (`agy --model gemini-4-neon-high / gemini-4-carbon-high --output-format json`)
- **Codex CLI** (`codex exec`)
- **Claude Code** (`claude -p --output-format json`)
- **Pi CLI** (`pi -p --mode json` — minimalist harness)
- **OpenCode** (`opencode run --pure --format json`)
- **Direct API** (zero external CLI dependency fallback for Mode A)

---

## Key Capabilities

1. **Combinatorial `Model × Harness` Matrix Fan-Out**  
   Pick a preset `--roster`, pass custom `--workers`, or run full Cartesian sweeps with `--harnesses codex claude pi opencode --models ... --concurrency N`.
2. **Mode A — Read-Only Ideation / Engineering RFC + Blind Critique**
   - Supports `--task-type research` (top-conference proposals) and `--task-type engineering` (architecture RFCs & refactoring plans).
   - Auto-anonymizes proposals into `Proposal A / B / C` for unbiased red-team review (`critique`).
3. **Mode B — Parallel `git worktree` Experiments + Mechanical Eval + Winner Merge**
   - Provisions an isolated `git worktree` and branch (`crazy/<run_id>/<worker_id>`) per worker — zero file collisions, main branch untouched.
   - Runs `--eval-cmd` automatically in each worktree, parses quantitative metrics via `--metric-regex` (`max` or `min`), captures full `git diff`, and ranks all branches on a live leaderboard.
   - One-command `merge` for the winning branch and `cleanup` for temporary worktrees.
4. **Swarm-Parity Live Dynamic Dashboard (`serve` / `--live`)**
   - Auto-refreshes every 2 seconds via built-in Python HTTP server (`/api/state`) and also snapshots an offline `dashboard.html`.
   - 4 supervision tabs: **Overview & Breakthrough Signals**, **Members**, **Human-Facing Live Board** (internal file paths hidden by default behind collapsible technical drawers), and **Side-by-Side Diff / Blind Proposal Compare**.
   - Built-in **ZH / EN** instant language toggle and bold highlighting for key progress signals & breakthroughs.
5. **Pluggable API Supply (Zero Plaintext Secrets on Disk)**  
   Decouples Harnesses from Providers via `$CRAZY_SWARM_HOME/providers.json`: works with **native CLI logins**, **OpenRouter**, **custom relays (LiteLLM / NewAPI / OneAPI)**, **official API keys**, **local Ollama / vLLM**, and optional read-only **`cc-switch`** lookup. See [references/api-supply-guide.md](./references/api-supply-guide.md).

---

## Installation

```bash
# Antigravity global skill
git clone https://github.com/Vicky-0719/crazy-swarm.git ~/.gemini/config/skills/crazy-swarm

# Or project-scoped skill
git clone https://github.com/Vicky-0719/crazy-swarm.git .agents/skills/crazy-swarm
```

---

## Quick Start

```bash
# 1. Initialize local supply config (optionally set CRAZY_SWARM_HOME to a data drive)
python scripts/crazy_swarm.py init
python scripts/crazy_swarm.py doctor

# 2. Dry-run a combinatorial matrix plan (zero cost)
python scripts/crazy_swarm.py plan --stage experiment \
  --harnesses codex claude pi opencode \
  --models native/gpt-5.4 openrouter/deepseek/deepseek-r1

# 3. Mode B: parallel worktree experiments + auto eval + live dashboard
python scripts/crazy_swarm.py experiment \
  --repo /path/to/your/git-repo \
  --prompt "Optimize retrieval latency while keeping Recall@10 >= 0.92" \
  --roster default \
  --eval-cmd "pytest -q && python eval_bench.py" \
  --metric-regex "Recall@10[=:]\s*([0-9.]+)" \
  --metric-name "Recall@10" \
  --metric-goal max \
  --live

# 4. Inspect live board anytime, then merge the winner & clean up
python scripts/crazy_swarm.py serve --run-id latest
python scripts/crazy_swarm.py merge --run-id <RUN_ID> --worker <WINNER_ID>
python scripts/crazy_swarm.py cleanup --run-id <RUN_ID> --keep-winner <WINNER_ID> --delete-branches
```

## License

MIT
