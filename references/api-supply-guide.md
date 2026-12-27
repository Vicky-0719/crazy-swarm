# API Supply Guide for Crazy Swarm

Different users have completely different model access setups. `crazy-swarm` decouples **Harness** (`codex`, `claude`, `pi`, `opencode`, `direct_api`) from **API Supply** (`providers.json`) so you never hardcode keys or vendor URLs inside the skill.

Set `CRAZY_SWARM_HOME` (default `~/.crazy-swarm`) to store your personal `providers.json`, `rosters.json`, and run outputs.

---

## 5 Supported Supply Patterns

### Pattern 1: Native CLI Subscriptions (Zero Extra API Config)
Best when you already signed into official CLIs (ChatGPT/Codex subscription, Claude Pro/Max, Pi `/login`, OpenCode auth).

- Set `"provider": "native"` on a worker in `rosters.json`.
- `crazy_swarm.py` does **not** override `BASE_URL` or inject relay tokens; it invokes the CLI directly using your existing login.

```json
{ "id": "codex_native", "harness": "codex", "provider": "native", "model": "gpt-5.4" }
```

### Pattern 2: Unified Aggregator (OpenRouter — Easiest for External Users)
One key (`OPENROUTER_API_KEY`) unlocks Claude, GPT, Gemini, DeepSeek, Kimi, Qwen, GLM, and Llama across `pi`, `opencode`, and `direct_api`.

```bash
export OPENROUTER_API_KEY="sk-or-..."
```
Works out-of-the-box with the built-in `openrouter` provider in `providers.json`.

### Pattern 3: Unified Custom Relay / Self-Hosted Proxy (LiteLLM, OneAPI, NewAPI, etc.)
One relay serving OpenAI-compatible and/or Anthropic-compatible endpoints.

Set two environment variables:
```bash
export CRAZY_SWARM_RELAY_URL="https://your-relay.example.com"
export CRAZY_SWARM_RELAY_KEY="sk-..."
```
In `providers.json`, define separate entries per wire protocol (`relay_chat` with `mode: "openai_compatible"`, `relay_anthropic` with `mode: "anthropic"`, `relay_responses` with `mode: "openai_responses"`). `crazy_swarm.py` dynamically renders temporary `pi` `models.json` and `opencode.json` referencing `$ENV_VAR` — keys are **never** written to disk.

### Pattern 4: Official Multi-Provider API Keys
Keep separate first-party keys in your shell environment:
- `OPENAI_API_KEY` -> `openai` provider
- `ANTHROPIC_API_KEY` -> `anthropic` provider
- `DEEPSEEK_API_KEY` -> `deepseek` provider
- `GEMINI_API_KEY` -> `gemini_openai` provider

### Pattern 5: Local Open-Weight Models (Ollama / LM Studio / vLLM — Zero Marginal Cost)
Point an `openai_compatible` provider at `http://localhost:11434/v1` (Ollama) or `http://localhost:8000/v1` (vLLM) with `"allow_dummy_key": true` and `"dummy_key": "local"`. Ideal for free harness ablations or private offline repositories.

---

## Optional: `cc-switch` Integration

If you use `cc-switch`, you can reference your currently active provider key dynamically without copying it into env vars by setting:

```json
"api_key_source": "cc-switch:codex"
```

inside a provider entry in `$CRAZY_SWARM_HOME/providers.json`. `crazy_swarm.py` reads `~/.cc-switch/cc-switch.db` in read-only mode at runtime and injects the key strictly in memory.

---

## Installing Optional CLI Harnesses (Off System Drive if Needed)

- **Pi CLI** (`@earendil-works/pi-coding-agent`):
  ```bash
  npm install --prefix /path/to/tools @earendil-works/pi-coding-agent
  # Optional: export CRAZY_SWARM_PI_BIN="/path/to/tools/node_modules/.bin/pi"
  ```
- **OpenCode**: `npm install -g opencode-ai`
- **Codex CLI**: `npm install -g @openai/codex`
- **Claude Code**: `npm install -g @anthropic-ai/claude-code`

If you only have **one** CLI installed (or none at all!), `direct_api` works immediately with zero external CLI dependencies.
