# Crazy Swarm

A portable, zero-dependency **Agent Skill** for orchestrating **heterogeneous `Model × Harness` swarms** (Mode A: blind multi-agent ideation, adversarial peer review, and a standalone interactive HTML board).

Instead of locking every worker to one model family or one agent runtime, your primary chat agent (Antigravity, Claude Code, Codex, etc.) acts as the **Coordinator** and dispatches diverse headless CLI harnesses in parallel:

- **Codex CLI** (`codex exec --sandbox read-only`)
- **Claude Code** (`claude -p --output-format json`)
- **Pi CLI** (`pi -p --mode json` — minimalist 4-tool harness)
- **OpenCode** (`opencode run --pure --format json`)
- **Direct API** (zero external CLI dependency fallback)

All Mode-A workers run **strictly read-only**, and **no plaintext API keys are ever persisted** to generated harness configs or run logs.

---

## Why `Model × Harness`?

Running the same prompt across different model families *and* different agent harnesses yields genuinely orthogonal research and engineering ideas. Crazy Swarm enforces a two-stage blind loop to eliminate brand bias and groupthink:

1. **Stage 1 — Blind Parallel Divergence (`diverge`)**: Every `Model × Harness` worker works independently in read-only mode and writes a structured proposal (reframing, concrete mechanisms, MVP experiment, biggest risk).
2. **Stage 2 — Anonymized Red-Team Critique (`critique`)**: Proposals are stripped of model/harness identities into `Proposal A / B / C / ...` (`board_blind.md`) and audited by strict adversarial reviewers.
3. **Interactive Board (`dashboard.html`)**: Every run generates a self-contained static HTML dashboard with a one-click **Blind / Unblind** toggle, latency badges, and side-by-side critique view.

---

## Pluggable API Supply (Works With Whatever You Have)

Harnesses are completely decoupled from model API supplies via `$CRAZY_SWARM_HOME/providers.json` (defaults to `~/.crazy-swarm`):

| Supply Pattern | Best For | Setup |
| :--- | :--- | :--- |
| **`native`** | Users already logged into `codex`, `claude`, or `pi` subscriptions | Zero config — passes through existing CLI login |
| **`openrouter`** | Easiest single-key multi-family setup | `export OPENROUTER_API_KEY="sk-or-..."` |
| **Custom Relay** (`relay_chat` / `relay_anthropic`) | LiteLLM, NewAPI, OneAPI, or lab gateways | `CRAZY_SWARM_RELAY_URL` + `CRAZY_SWARM_RELAY_KEY` |
| **First-Party Keys** (`openai`, `anthropic`, `deepseek`) | Official multi-vendor keys | Standard env vars (`OPENAI_API_KEY`, etc.) |
| **Local Models** (`ollama`) | Free / offline / private repositories | `http://localhost:11434/v1` (no real key needed) |

See [references/api-supply-guide.md](./references/api-supply-guide.md) for full details (including optional read-only `cc-switch` key resolution and installing Pi CLI off your OS drive).

---

## Installation

### As an Agent Skill (Antigravity / Claude Code / Codex / Open Agent Skills)

Clone into your global or project skills folder:

```bash
# Antigravity global skill
git clone https://github.com/Vicky-0719/crazy-swarm.git ~/.gemini/config/skills/crazy-swarm

# Or project-scoped skill
git clone https://github.com/Vicky-0719/crazy-swarm.git .agents/skills/crazy-swarm
```

---

## Quick Start

1. **Initialize local config (zero API cost)**  
   Optionally set `CRAZY_SWARM_HOME=/path/on/data-drive/crazy-swarm` if your system drive is tight.

   ```bash
   python scripts/crazy_swarm.py init
   python scripts/crazy_swarm.py doctor
   ```

2. **Preview execution plan (dry run, zero cost)**

   ```bash
   python scripts/crazy_swarm.py plan --roster default
   ```

3. **Run a minimal smoke test**

   ```bash
   python scripts/crazy_swarm.py smoke-test --roster default
   ```

4. **Run Mode A: Blind Divergence + Red-Team Critique**

   ```bash
   python scripts/crazy_swarm.py diverge \
     --prompt "Propose concrete, falsifiable research ideas for evaluating agent harness engineering." \
     --roster default

   python scripts/crazy_swarm.py critique --run-id <RUN_ID> --roster critique
   ```

   Open `$CRAZY_SWARM_HOME/runs/<RUN_ID>/dashboard.html` in your browser to inspect all proposals and toggle **Blind / Unblind**.

### Custom `Model × Harness` Mixes on the Fly

```bash
python scripts/crazy_swarm.py diverge \
  --prompt "How should we design memory compaction for 24-hour coding agents?" \
  --workers \
    "codex_a=codex:native/gpt-5.4" \
    "pi_kimi=pi:openrouter/moonshotai/kimi-k2.5" \
    "oc_ds=opencode:openrouter/deepseek/deepseek-r1"
```

---

## Repository Layout

```text
crazy-swarm/
├── SKILL.md                     # Agent Skill instructions for the Coordinator
├── README.md                    # Documentation & quickstart
├── LICENSE                      # MIT License
├── scripts/
│   └── crazy_swarm.py           # Cross-platform Python 3 dispatcher (stdlib only)
├── resources/
│   ├── providers.example.json   # Pluggable API supply templates
│   └── rosters.example.json     # Preset Model x Harness rosters
└── references/
    └── api-supply-guide.md      # Guide for native CLIs, OpenRouter, relays, and Ollama
```

## License

MIT
