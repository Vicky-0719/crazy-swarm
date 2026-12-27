#!/usr/bin/env python3
"""
Crazy Swarm — Portable heterogeneous Model x Harness dispatcher (Mode A: Ideation & Blind Critique).

Zero third-party Python dependencies (standard library only).
Cross-platform (Windows / macOS / Linux).
Decouples Harnesses (codex, claude, pi, opencode, direct_api) from API Supplies (providers.json):
  - native CLI logins / subscriptions (zero extra config)
  - OpenRouter or any OpenAI-compatible aggregator
  - Official OpenAI / Anthropic / DeepSeek / Gemini API keys
  - Custom self-hosted / third-party relays (CRAZY_SWARM_RELAY_URL + CRAZY_SWARM_RELAY_KEY)
  - Local Ollama / vLLM / LM Studio endpoints
  - Optional cc-switch read-only key lookup (if configured by user)

No plaintext API keys are ever persisted to run artifacts or generated CLI configs.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import html
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

SKILL_ROOT = Path(__file__).resolve().parent.parent
RESOURCES_DIR = SKILL_ROOT / "resources"
HOME_DIR = Path(os.environ.get("CRAZY_SWARM_HOME", str(Path.home() / ".crazy-swarm"))).expanduser()
PROVIDERS_PATH = HOME_DIR / "providers.json"
ROSTERS_PATH = HOME_DIR / "rosters.json"
RUNS_DIR = HOME_DIR / "runs"
RUNTIME_DIR = HOME_DIR / "runtime"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Key & Provider Supply Resolution
# ---------------------------------------------------------------------------

def mask_key(key: str | None) -> str:
    if not key:
        return "<NONE>"
    if key in ("ollama", "local", "dummy"):
        return f"<{key}>"
    if len(key) <= 8:
        return "***"
    return f"{key[:6]}***{key[-2:]}"


def read_cc_switch_key(app_filter: str = "codex") -> tuple[str | None, str]:
    """Optional read-only key lookup from ~/.cc-switch/cc-switch.db if user opts in."""
    db_path = Path.home() / ".cc-switch" / "cc-switch.db"
    if not db_path.exists():
        return None, f"missing:{db_path}"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT app_type, name, is_current, settings_config FROM providers "
            "ORDER BY CASE WHEN app_type=? AND is_current=1 THEN 0 "
            "WHEN is_current=1 THEN 1 ELSE 2 END",
            (app_filter,),
        ).fetchall()
        conn.close()
        for app_type, name, is_cur, cfg in rows:
            if not cfg:
                continue
            try:
                j = json.loads(cfg)
                auth = j.get("auth") if isinstance(j.get("auth"), dict) else {}
                for kname in ("OPENAI_API_KEY", "api_key"):
                    v = auth.get(kname)
                    if isinstance(v, str) and len(v) > 8:
                        return v, f"cc-switch:{app_type}/{name}(cur={is_cur})"
                env_obj = j.get("env") if isinstance(j.get("env"), dict) else {}
                for kname in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
                    v = env_obj.get(kname)
                    if isinstance(v, str) and len(v) > 8 and is_cur == 1:
                        return v, f"cc-switch:{app_type}/{name}(cur={is_cur})"
            except Exception:
                pass
            m = re.search(r'experimental_bearer_token\s*=\s*"([^"]+)"', cfg)
            if m:
                return m.group(1), f"cc-switch:{app_type}/{name}(cur={is_cur})"
    except Exception as exc:
        return None, f"cc-switch-error:{exc}"
    return None, "cc-switch:not_found"


def load_providers_config() -> dict[str, Any]:
    path = PROVIDERS_PATH if PROVIDERS_PATH.exists() else (RESOURCES_DIR / "providers.example.json")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f).get("providers", {})


def load_rosters_config() -> dict[str, Any]:
    path = ROSTERS_PATH if ROSTERS_PATH.exists() else (RESOURCES_DIR / "rosters.example.json")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def resolve_provider(provider_name: str, providers: dict[str, Any]) -> dict[str, Any]:
    if provider_name not in providers:
        raise ValueError(f"Unknown provider '{provider_name}'. Configured: {', '.join(providers.keys())}")
    raw = providers[provider_name]
    mode = raw.get("mode", "native")

    # Resolve base_url (literal or from env var)
    base_url = raw.get("base_url")
    if not base_url and raw.get("base_url_env"):
        env_url = os.environ.get(raw["base_url_env"], "").strip()
        if env_url:
            suffix = raw.get("base_url_suffix", "")
            base_url = env_url.rstrip("/")
            if suffix and not base_url.endswith(suffix):
                base_url = base_url + suffix

    # Resolve API key (never persisted)
    api_key = None
    key_source = "none"
    if mode == "native":
        key_source = "native-cli-login"
    else:
        api_key_env = raw.get("api_key_env")
        api_key_source = raw.get("api_key_source", "")
        if api_key_env and os.environ.get(api_key_env):
            api_key = os.environ[api_key_env].strip()
            key_source = f"env:{api_key_env}"
        elif api_key_source.startswith("cc-switch"):
            app_flt = api_key_source.split(":", 1)[1] if ":" in api_key_source else "codex"
            api_key, key_source = read_cc_switch_key(app_flt)
        elif raw.get("allow_dummy_key"):
            api_key = raw.get("dummy_key", "local")
            key_source = "dummy-local"
        else:
            key_source = f"missing:{api_key_env or api_key_source or 'api_key_env'}"

    ready = True
    reason = "ok"
    if mode != "native":
        if not base_url:
            ready = False
            reason = f"missing base_url ({raw.get('base_url_env', 'base_url')})"
        elif not api_key:
            ready = False
            reason = f"missing API key ({key_source})"

    return {
        "name": provider_name,
        "mode": mode,
        "base_url": base_url,
        "api_key": api_key,
        "key_source": key_source,
        "ready": ready,
        "reason": reason,
        "default_models": raw.get("default_models", []),
        "description": raw.get("description", ""),
    }


# ---------------------------------------------------------------------------
# Binary Discovery & Safe Subprocess Runner
# ---------------------------------------------------------------------------

def resolve_bin(harness: str) -> str | None:
    if harness == "direct_api":
        return "built-in"
    env_override = os.environ.get(f"CRAZY_SWARM_{harness.upper()}_BIN")
    if env_override and Path(env_override).exists():
        return env_override

    candidates = [f"{harness}.cmd", f"{harness}.exe", harness] if os.name == "nt" else [harness]
    for c in candidates:
        found = shutil.which(c)
        if found:
            return found

    if os.name == "nt":
        npm_dir = Path(os.environ.get("APPDATA", "")) / "npm"
        for ext in (".cmd", ".exe"):
            p = npm_dir / f"{harness}{ext}"
            if p.exists():
                return str(p)
    return None


def resolve_pi_invocation(pi_bin: str) -> list[str]:
    """On Windows, invoke node.exe directly on Pi's bundle/cli.js if available to avoid .cmd wrapper quirks."""
    if os.name == "nt":
        p = Path(pi_bin)
        cand_js = p.parent.parent / "@earendil-works" / "pi-coding-agent" / "dist" / "bundle" / "cli.js"
        node_bin = shutil.which("node.exe") or shutil.which("node")
        if node_bin and cand_js.exists():
            return [node_bin, str(cand_js)]
    return [pi_bin]


def run_subprocess_safe(
    cmd: list[str],
    stdin_data: str | None,
    cwd: str,
    env: dict[str, str],
    timeout: int,
) -> tuple[int, str, str, bool]:
    """Run subprocess with DEVNULL when stdin_data is None and guaranteed tree kill on timeout."""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        stdout, stderr = proc.communicate(input=stdin_data, timeout=timeout)
        return proc.returncode, stdout or "", stderr or "", False
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            proc.kill()
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except Exception:
            stdout, stderr = "", ""
        return -1, stdout or "", stderr or "", True


def make_env(extra: dict[str, str] | None = None, bypass_proxy_url: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if bypass_proxy_url:
        host = urlparse(bypass_proxy_url).hostname
        if host and host not in ("localhost", "127.0.0.1"):
            no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
            if host not in no_proxy:
                no_proxy = f"{no_proxy},{host}".lstrip(",")
                env["NO_PROXY"] = no_proxy
                env["no_proxy"] = no_proxy
    if extra:
        env.update(extra)
    return env


# ---------------------------------------------------------------------------
# Ephemeral Harness Config Builders (Zero Plaintext Secrets on Disk)
# ---------------------------------------------------------------------------

def write_ephemeral_pi_models(agent_dir: Path, provider_info: dict[str, Any], model_id: str, env_var_name: str) -> None:
    agent_dir.mkdir(parents=True, exist_ok=True)
    mode = provider_info["mode"]
    api_map = {
        "openai_compatible": "openai-completions",
        "openai_responses": "openai-responses",
        "anthropic": "anthropic-messages",
    }
    pi_api = api_map.get(mode, "openai-completions")
    prov_cfg: dict[str, Any] = {
        "name": f"CrazySwarm {provider_info['name']}",
        "baseUrl": provider_info["base_url"],
        "api": pi_api,
        "apiKey": f"${env_var_name}",
        "models": [{"id": model_id, "name": model_id, "reasoning": True, "contextWindow": 200000, "maxTokens": 16384}],
    }
    if pi_api != "anthropic-messages":
        prov_cfg["authHeader"] = True
    payload = {
        "$schema": "https://pi.dev/schemas/models.schema.json",
        "providers": {provider_info["name"]: prov_cfg},
    }
    (agent_dir / "models.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def write_ephemeral_opencode_cfg(cfg_path: Path, provider_info: dict[str, Any], model_id: str, env_var_name: str) -> None:
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    base_url = provider_info["base_url"] or ""
    if provider_info["mode"] == "anthropic":
        npm_pkg = "@ai-sdk/anthropic"
    else:
        npm_pkg = "@ai-sdk/openai-compatible"
    payload = {
        "$schema": "https://opencode.ai/config.json",
        "permission": {"edit": "deny", "write": "deny", "bash": "deny"},
        "provider": {
            provider_info["name"]: {
                "npm": npm_pkg,
                "name": provider_info["name"],
                "options": {
                    "baseURL": base_url,
                    "apiKey": f"{{env:{env_var_name}}}",
                },
                "models": {model_id: {"name": model_id}},
            }
        },
    }
    cfg_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Output Parsers
# ---------------------------------------------------------------------------

def extract_pi_json_text(raw: str) -> str:
    chunks: list[str] = []
    last_assistant_text = ""
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        ev_type = ev.get("type", "")
        if ev_type == "message_update":
            ame = ev.get("assistantMessageEvent") or {}
            if ame.get("type") == "text_delta" and isinstance(ame.get("delta"), str):
                chunks.append(ame["delta"])
        elif ev_type in ("message_end", "turn_end", "agent_end"):
            msg = ev.get("message")
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                parts = [c.get("text", "") for c in (msg.get("content") or []) if isinstance(c, dict) and c.get("type") == "text"]
                if parts:
                    last_assistant_text = "".join(parts)
            msgs = ev.get("messages")
            if isinstance(msgs, list):
                for m in reversed(msgs):
                    if isinstance(m, dict) and m.get("role") == "assistant":
                        parts = [c.get("text", "") for c in (m.get("content") or []) if isinstance(c, dict) and c.get("type") == "text"]
                        if parts:
                            last_assistant_text = "".join(parts)
                            break
    return last_assistant_text.strip() or "".join(chunks).strip() or raw.strip()


def extract_opencode_json_text(raw: str) -> str:
    parts: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if ev.get("type") == "text":
            part = ev.get("part") or {}
            if isinstance(part.get("text"), str):
                parts.append(part["text"])
        elif isinstance(ev.get("text"), str):
            parts.append(ev["text"])
    return "".join(parts).strip() or raw.strip()


def extract_claude_json_text(raw: str) -> str:
    text = raw.strip()
    if not text:
        return ""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and isinstance(obj.get("result"), str):
            return obj["result"].strip()
    except Exception:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and isinstance(obj.get("result"), str):
                    return obj["result"].strip()
            except Exception:
                continue
    return text


# ---------------------------------------------------------------------------
# Worker Execution
# ---------------------------------------------------------------------------

def run_direct_api(provider_info: dict[str, Any], model: str, prompt_text: str, timeout: int) -> tuple[int, str, str]:
    mode = provider_info["mode"]
    base_url = (provider_info["base_url"] or "").rstrip("/")
    api_key = provider_info["api_key"] or ""
    if mode == "anthropic":
        url = base_url if base_url.endswith("/v1/messages") else (f"{base_url}/messages" if base_url.endswith("/v1") else f"{base_url}/v1/messages")
        headers = {
            "x-api-key": api_key,
            "Authorization": f"Bearer {api_key}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "User-Agent": "crazy-swarm/2.0",
        }
        payload = {"model": model, "max_tokens": 4096, "messages": [{"role": "user", "content": prompt_text}]}
    elif mode == "openai_responses":
        url = f"{base_url}/responses" if base_url.endswith("/v1") else f"{base_url}/v1/responses"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "User-Agent": "crazy-swarm/2.0"}
        payload = {"model": model, "input": prompt_text}
    else:
        url = f"{base_url}/chat/completions" if base_url.endswith("/v1") else f"{base_url}/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "User-Agent": "crazy-swarm/2.0"}
        payload = {"model": model, "messages": [{"role": "user", "content": prompt_text}]}

    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if mode == "anthropic":
                blocks = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
                return 0, "\n".join(blocks).strip(), ""
            if mode == "openai_responses":
                if isinstance(data.get("output_text"), str):
                    return 0, data["output_text"].strip(), ""
                texts = []
                for item in data.get("output", []):
                    for c in item.get("content", []):
                        if isinstance(c, dict) and isinstance(c.get("text"), str):
                            texts.append(c["text"])
                return 0, "\n".join(texts).strip(), ""
            msg = data["choices"][0]["message"]
            return 0, (msg.get("content") or "").strip(), ""
    except urllib.error.HTTPError as e:
        return e.code, "", f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:500]}"
    except Exception as exc:
        return 1, "", str(exc)


def execute_worker(
    worker: dict[str, Any],
    provider_info: dict[str, Any],
    prompt_text: str,
    out_dir: Path,
    context_dir: str | None,
    timeout: int,
    allow_tools: bool = True,
) -> dict[str, Any]:
    wid = worker["id"]
    harness = worker["harness"]
    model = worker["model"]
    t0 = time.time()

    work_dir = Path(context_dir) if (context_dir and Path(context_dir).exists()) else out_dir
    prompt_file = out_dir / f"{wid}.prompt.md"
    prompt_file.write_text(prompt_text, encoding="utf-8")

    result: dict[str, Any] = {
        "id": wid,
        "harness": harness,
        "provider": provider_info["name"],
        "model": model,
        "role": worker.get("role", ""),
        "status": "error",
        "exit_code": -1,
        "duration_sec": 0.0,
        "output_path": str(out_dir / f"{wid}.md"),
        "stderr_path": str(out_dir / f"{wid}.stderr.log"),
        "error": "",
    }

    try:
        if not provider_info["ready"]:
            raise RuntimeError(f"Provider '{provider_info['name']}' is not ready: {provider_info['reason']}")

        if harness == "direct_api":
            if provider_info["mode"] == "native":
                raise RuntimeError("direct_api requires an explicit API provider (not 'native').")
            rc, content, err = run_direct_api(provider_info, model, prompt_text, timeout)
            result["exit_code"] = rc
            result["duration_sec"] = round(time.time() - t0, 2)
            (out_dir / f"{wid}.md").write_text(content, encoding="utf-8")
            (out_dir / f"{wid}.stderr.log").write_text(err, encoding="utf-8")
            result["status"] = "ok" if (rc == 0 and content.strip()) else "error"
            result["error"] = err
            return result

        bin_path = resolve_bin(harness)
        if not bin_path:
            raise FileNotFoundError(f"CLI binary not found for harness '{harness}'")

        cmd: list[str]
        stdin_data: str | None = None
        extra_env: dict[str, str] = {}
        codex_out_file = out_dir / f"{wid}.last.md"
        ephemeral_key_env = "CRAZY_SWARM_ACTIVE_KEY"

        if harness == "codex":
            cmd = [
                bin_path,
                "exec",
                "-m",
                model,
                "--sandbox",
                "read-only",
                "--ephemeral",
                "--skip-git-repo-check",
                "-C",
                str(work_dir),
                "-o",
                str(codex_out_file),
            ]
            if provider_info["mode"] != "native":
                wire = "responses" if provider_info["mode"] == "openai_responses" else "chat"
                cmd += [
                    "-c", 'model_provider="crazy_custom"',
                    "-c", 'model_providers.crazy_custom.name="CrazySwarm"',
                    "-c", f'model_providers.crazy_custom.base_url="{provider_info["base_url"]}"',
                    "-c", f'model_providers.crazy_custom.wire_api="{wire}"',
                    "-c", f'model_providers.crazy_custom.env_key="{ephemeral_key_env}"',
                ]
                extra_env[ephemeral_key_env] = provider_info["api_key"] or ""
            cmd.append("-")
            stdin_data = prompt_text

        elif harness == "claude":
            tools_arg = "Read,Glob,Grep" if allow_tools else ""
            cmd = [
                bin_path,
                "-p",
                "--model",
                model,
                "--tools",
                tools_arg,
                "--no-session-persistence",
                "--output-format",
                "json",
            ]
            stdin_data = prompt_text
            if provider_info["mode"] != "native":
                extra_env["ANTHROPIC_BASE_URL"] = provider_info["base_url"] or ""
                extra_env["ANTHROPIC_AUTH_TOKEN"] = provider_info["api_key"] or ""
                extra_env["ANTHROPIC_API_KEY"] = provider_info["api_key"] or ""

        elif harness == "pi":
            cmd = resolve_pi_invocation(bin_path) + [
                "-p",
                "--mode",
                "json",
                "--no-session",
                "--no-mcp",
                "--no-extensions",
                "--no-skills",
                "--no-prompt-templates",
                "--no-themes",
                "--no-context-files",
            ]
            if provider_info["mode"] != "native":
                pi_agent_dir = RUNTIME_DIR / "pi" / wid
                write_ephemeral_pi_models(pi_agent_dir, provider_info, model, ephemeral_key_env)
                cmd += ["--agent-dir", str(pi_agent_dir), "--provider", provider_info["name"], "--model", model]
                extra_env["PI_CODING_AGENT_DIR"] = str(pi_agent_dir)
                extra_env[ephemeral_key_env] = provider_info["api_key"] or ""
            else:
                cmd += ["--model", model]
            cmd += ["--tools", "read,grep,find,ls"] if allow_tools else ["--no-tools"]
            cmd += [f"@{prompt_file}", "Follow every instruction in the attached prompt file completely."]
            extra_env["PI_OFFLINE"] = "1"

        elif harness == "opencode":
            oc_model = model if "/" in model else f"{provider_info['name']}/{model}"
            cmd = [
                bin_path,
                "run",
                "--pure",
                "--format",
                "json",
                "-m",
                oc_model,
                "-f",
                str(prompt_file),
                "--",
                "Follow every instruction in the attached prompt file completely.",
            ]
            if provider_info["mode"] != "native":
                oc_cfg = RUNTIME_DIR / "opencode" / f"{wid}.json"
                write_ephemeral_opencode_cfg(oc_cfg, provider_info, model, ephemeral_key_env)
                extra_env["OPENCODE_CONFIG"] = str(oc_cfg)
                extra_env[ephemeral_key_env] = provider_info["api_key"] or ""
                oc_model = f"{provider_info['name']}/{model}"
                cmd[cmd.index("-m") + 1] = oc_model

        else:
            raise ValueError(f"Unsupported harness: {harness}")

        env = make_env(extra_env, bypass_proxy_url=provider_info.get("base_url"))
        returncode, raw_stdout, raw_stderr, timed_out = run_subprocess_safe(
            cmd=cmd, stdin_data=stdin_data, cwd=str(work_dir), env=env, timeout=timeout
        )
        (out_dir / f"{wid}.raw.out").write_text(raw_stdout, encoding="utf-8")
        (out_dir / f"{wid}.stderr.log").write_text(raw_stderr, encoding="utf-8")

        if timed_out:
            result["duration_sec"] = round(time.time() - t0, 2)
            result["status"] = "timeout"
            result["error"] = f"Timed out after {timeout}s"
            return result

        if harness == "codex" and codex_out_file.exists():
            content = codex_out_file.read_text(encoding="utf-8", errors="replace").strip()
        elif harness == "claude":
            content = extract_claude_json_text(raw_stdout)
        elif harness == "pi":
            content = extract_pi_json_text(raw_stdout)
        elif harness == "opencode":
            content = extract_opencode_json_text(raw_stdout)
        else:
            content = raw_stdout.strip()

        (out_dir / f"{wid}.md").write_text(content, encoding="utf-8")
        result["exit_code"] = returncode
        result["duration_sec"] = round(time.time() - t0, 2)
        if returncode == 0 and content.strip():
            result["status"] = "ok"
        else:
            result["status"] = "error"
            result["error"] = (raw_stderr.strip() or raw_stdout.strip())[:500]
    except Exception as exc:
        result["duration_sec"] = round(time.time() - t0, 2)
        result["status"] = "error"
        result["error"] = str(exc)

    return result


# ---------------------------------------------------------------------------
# Prompts & Static HTML Dashboard Generator
# ---------------------------------------------------------------------------

def build_diverge_prompt(user_prompt: str, worker: dict[str, Any], context_dir: str | None, files: list[str], lang: str) -> str:
    ctx_lines = []
    if context_dir:
        ctx_lines.append(f"- Workspace / context directory (READ-ONLY): `{context_dir}`")
    if files:
        ctx_lines.append("- Key reference files to inspect if relevant:")
        ctx_lines.extend(f"  - `{fp}`" for fp in files)
    ctx_block = "\n".join(ctx_lines) if ctx_lines else "- No local workspace files specified; reason directly from the prompt."

    return f"""You are an independent research & engineering ideator participating in a blind multi-agent brainstorming panel.
Your assigned perspective: **{worker.get('role', 'Ideator')}**
Your analytical lens: {worker.get('lens', '')}

STRICT CONSTRAINTS:
- READ-ONLY MODE: Never modify, create, or delete any repository files. Do not run destructive commands.
- Do NOT mention your model name or harness name in the proposal body (your response will be anonymized for blind peer review).
- Write your response in {lang}.
- Be concrete, falsifiable, and avoid generic buzzwords.

CONTEXT:
{ctx_block}

USER PROMPT:
{user_prompt}

REQUIRED OUTPUT FORMAT (Markdown):
### 1. Problem Reframing & Hidden Bottleneck
### 2. Core Proposals (2 to 3 distinct, concrete ideas)
For each idea provide:
- **Idea Title**
- **Core Mechanism**
- **Why Existing Work Misses This**
- **Minimal Falsifiable Experiment (MVP)**
- **Biggest Failure Mode / Risk**
### 3. Top Bet & Immediate Next Step
"""


def build_critique_prompt(original_prompt: str, blind_board_md: str, worker: dict[str, Any], lang: str) -> str:
    return f"""You are a tough, fair top-tier conference area chair / red-team reviewer evaluating anonymized proposals from multiple independent teams.
Your reviewer persona: **{worker.get('role', 'Reviewer')}**
Your audit lens: {worker.get('lens', '')}

STRICT CONSTRAINTS:
- READ-ONLY MODE. Do not modify any files.
- Write in {lang}.

ORIGINAL USER PROMPT:
{original_prompt}

ANONYMIZED PROPOSALS TO AUDIT:
{blind_board_md}

REQUIRED OUTPUT FORMAT (Markdown):
### 1. Proposal-by-Proposal Audit
For EACH Proposal (Proposal A, Proposal B, ...):
- **Novelty (1-10)** / **Feasibility (1-10)** / **Impact (1-10)**
- **Strongest Insight**
- **Fatal Flaws / Hidden Confounders**
- **Novelty Overlap Risk**
### 2. Cross-Proposal Synthesis & Ranking
### 3. Kill List
"""


def render_dashboard_html(run_dir: Path) -> None:
    manifest_p = run_dir / "manifest.json"
    if not manifest_p.exists():
        return
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    blind_map = json.loads((run_dir / "blind_map.json").read_text(encoding="utf-8")) if (run_dir / "blind_map.json").exists() else {}
    prompt_text = (run_dir / "prompt.md").read_text(encoding="utf-8") if (run_dir / "prompt.md").exists() else ""
    critique_md = (run_dir / "critique_board.md").read_text(encoding="utf-8") if (run_dir / "critique_board.md").exists() else ""

    # Invert blind_map by worker id
    id_to_label = {v["id"]: k for k, v in blind_map.items()}
    cards_data = []
    for w in manifest.get("workers", []):
        out_p = Path(w["output_path"])
        body = out_p.read_text(encoding="utf-8", errors="replace").strip() if out_p.exists() else ""
        if not body and w.get("error"):
            body = f"FAILED ({w['status']}): {w['error']}"
        cards_data.append(
            {
                "id": w["id"],
                "blind_label": id_to_label.get(w["id"], w["id"]),
                "harness": w["harness"],
                "provider": w.get("provider", ""),
                "model": w["model"],
                "role": w.get("role", ""),
                "status": w["status"],
                "duration_sec": w["duration_sec"],
                "body": body,
            }
        )

    data_json = json.dumps(
        {
            "run_id": manifest.get("run_id"),
            "created_at": manifest.get("created_at"),
            "prompt": prompt_text,
            "cards": cards_data,
            "critique": critique_md,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Crazy Swarm Board — {html.escape(str(manifest.get("run_id", "")))}</title>
<style>
  :root {{ --bg:#0f1117; --card:#171a23; --border:#2a2f3d; --text:#e6e8ef; --muted:#9aa3b2; --accent:#6aa9ff; --ok:#3ecf8e; --err:#f87171; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); line-height:1.55; }}
  header {{ padding:18px 24px; border-bottom:1px solid var(--border); display:flex; justify-content:space-between; align-items:center; gap:16px; flex-wrap:wrap; }}
  h1 {{ margin:0; font-size:18px; }}
  .meta {{ color:var(--muted); font-size:13px; }}
  .controls button {{ background:var(--card); color:var(--text); border:1px solid var(--border); padding:8px 14px; border-radius:8px; cursor:pointer; font-weight:600; }}
  .controls button.active {{ border-color:var(--accent); color:var(--accent); }}
  main {{ max-width:1440px; margin:0 auto; padding:20px 24px; }}
  .prompt-box {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 18px; margin-bottom:20px; white-space:pre-wrap; font-size:14px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:16px; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; display:flex; flex-direction:column; overflow:hidden; }}
  .card-head {{ padding:12px 16px; border-bottom:1px solid var(--border); display:flex; justify-content:space-between; align-items:center; gap:8px; }}
  .badge {{ font-size:12px; padding:2px 8px; border-radius:999px; font-weight:600; }}
  .badge.ok {{ background:rgba(62,207,142,.15); color:var(--ok); }}
  .badge.err {{ background:rgba(248,113,113,.15); color:var(--err); }}
  .card-sub {{ color:var(--muted); font-size:12px; padding:6px 16px 0; }}
  .card-body {{ padding:12px 16px 18px; white-space:pre-wrap; font-size:13.5px; overflow-x:auto; max-height:620px; overflow-y:auto; }}
  .section-title {{ margin:26px 0 12px; font-size:16px; color:var(--accent); }}
</style>
</head>
<body>
<header>
  <div>
    <h1>Crazy Swarm Mode-A Board</h1>
    <div class="meta" id="meta"></div>
  </div>
  <div class="controls">
    <button id="btn-blind" class="active" onclick="setBlind(true)">Blind Mode</button>
    <button id="btn-unblind" onclick="setBlind(false)">Unblind Identities</button>
  </div>
</header>
<main>
  <div class="prompt-box" id="prompt"></div>
  <div class="grid" id="grid"></div>
  <div id="critique-wrap" style="display:none">
    <h2 class="section-title">Stage 2 — Blind Red-Team Critique</h2>
    <div class="prompt-box" id="critique"></div>
  </div>
</main>
<script>
const DATA = {data_json};
let isBlind = true;
document.getElementById("meta").textContent = `Run: ${{DATA.run_id}} | Created: ${{DATA.created_at}} | Workers: ${{DATA.cards.length}}`;
document.getElementById("prompt").textContent = DATA.prompt;
if (DATA.critique) {{
  document.getElementById("critique-wrap").style.display = "block";
  document.getElementById("critique").textContent = DATA.critique;
}}
function setBlind(b) {{
  isBlind = b;
  document.getElementById("btn-blind").classList.toggle("active", b);
  document.getElementById("btn-unblind").classList.toggle("active", !b);
  render();
}}
function render() {{
  const grid = document.getElementById("grid");
  grid.innerHTML = "";
  const list = isBlind ? [...DATA.cards].sort((a,b) => a.blind_label.localeCompare(b.blind_label)) : DATA.cards;
  for (const c of list) {{
    const card = document.createElement("div");
    card.className = "card";
    const title = isBlind ? c.blind_label : `${{c.id}} (${{c.blind_label}})`;
    const sub = isBlind ? `Latency: ${{c.duration_sec}}s` : `${{c.harness}} × ${{c.provider}}/${{c.model}} | ${{c.role}} | ${{c.duration_sec}}s`;
    const cls = c.status === "ok" ? "ok" : "err";
    card.innerHTML = `<div class="card-head"><strong></strong><span class="badge ${{cls}}">${{c.status}}</span></div><div class="card-sub"></div><div class="card-body"></div>`;
    card.querySelector("strong").textContent = title;
    card.querySelector(".card-sub").textContent = sub;
    card.querySelector(".card-body").textContent = c.body;
    grid.appendChild(card);
  }}
}}
render();
</script>
</body>
</html>"""
    (run_dir / "dashboard.html").write_text(page, encoding="utf-8")


# ---------------------------------------------------------------------------
# Worker & Roster Resolution
# ---------------------------------------------------------------------------

def parse_custom_workers(specs: list[str]) -> list[dict[str, Any]]:
    """
    Parse custom worker specs:
      harness:provider/model
      harness:model              (defaults provider to 'native' for codex/claude, 'openrouter' otherwise)
      id=harness:provider/model
    """
    workers: list[dict[str, Any]] = []
    for idx, spec in enumerate(specs, 1):
        wid = None
        rest = spec
        if "=" in spec:
            wid, rest = spec.split("=", 1)
        if ":" not in rest:
            raise ValueError(f"Invalid worker spec '{spec}', expected [id=]harness:[provider/]model")
        harness, target = rest.split(":", 1)
        if "/" in target:
            provider, model = target.split("/", 1)
        else:
            provider = "native" if harness in ("codex", "claude") else "openrouter"
            model = target
        if not wid:
            safe_m = re.sub(r"[^A-Za-z0-9._-]+", "_", model)
            wid = f"{harness}_{safe_m}_{idx}"
        workers.append(
            {
                "id": wid,
                "harness": harness,
                "provider": provider,
                "model": model,
                "role": f"Custom Worker ({harness} x {provider}/{model})",
                "lens": "Deliver concrete, non-generic, falsifiable insights grounded in the prompt and context.",
            }
        )
    return workers


def resolve_workers(args: argparse.Namespace, roster_data: dict[str, Any]) -> list[dict[str, Any]]:
    if getattr(args, "workers", None):
        return parse_custom_workers(args.workers)
    roster_name = getattr(args, "roster", "default")
    rosters = roster_data.get("rosters", {})
    if roster_name not in rosters:
        raise ValueError(f"Unknown roster '{roster_name}'. Available: {', '.join(rosters.keys())}")
    return list(rosters[roster_name]["workers"])


# ---------------------------------------------------------------------------
# CLI Subcommands
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    target_home = Path(args.home).expanduser() if args.home else HOME_DIR
    target_home.mkdir(parents=True, exist_ok=True)
    (target_home / "runs").mkdir(parents=True, exist_ok=True)

    p_dst = target_home / "providers.json"
    r_dst = target_home / "rosters.json"

    if not p_dst.exists() or args.force:
        shutil.copyfile(RESOURCES_DIR / "providers.example.json", p_dst)
        print(f"Created: {p_dst}")
    else:
        print(f"Exists (kept): {p_dst}")

    if not r_dst.exists() or args.force:
        shutil.copyfile(RESOURCES_DIR / "rosters.example.json", r_dst)
        print(f"Created: {r_dst}")
    else:
        print(f"Exists (kept): {r_dst}")

    # Detect local environment to guide user
    print("\nDetected local harnesses:")
    for h in ("codex", "claude", "pi", "opencode"):
        print(f"  - {h:10s}: {resolve_bin(h) or 'not found'}")
    print("  - direct_api: built-in (always ready)")

    print("\nDetected API key env vars:")
    for var in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "CRAZY_SWARM_RELAY_URL", "CRAZY_SWARM_RELAY_KEY"):
        val = os.environ.get(var)
        print(f"  - {var:24s}: {'SET' if val else 'not set'}")

    print(f"\nNext: edit {p_dst} / {r_dst} if needed, then run `python {Path(__file__).name} doctor`.")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    print("=== CRAZY SWARM DOCTOR (PORTABLE) ===")
    print(f"Skill root     : {SKILL_ROOT}")
    print(f"CRAZY_SWARM_HOME: {HOME_DIR} (exists={HOME_DIR.exists()})")
    print(f"providers.json : {PROVIDERS_PATH if PROVIDERS_PATH.exists() else RESOURCES_DIR / 'providers.example.json'}")
    print(f"rosters.json   : {ROSTERS_PATH if ROSTERS_PATH.exists() else RESOURCES_DIR / 'rosters.example.json'}")

    print("\n=== HARNESS BINARIES ===")
    for h in ("codex", "claude", "pi", "opencode", "direct_api"):
        print(f"  {h:10s} : {resolve_bin(h) or 'MISSING'}")

    print("\n=== CONFIGURED API PROVIDERS ===")
    providers = load_providers_config()
    for name in providers:
        info = resolve_provider(name, providers)
        status = "READY" if info["ready"] else f"NOT_READY ({info['reason']})"
        print(f"  {name:16s} | {info['mode']:17s} | key={mask_key(info['api_key']):12s} | {status}")
    return 0


def cmd_list_rosters(_args: argparse.Namespace) -> int:
    data = load_rosters_config()
    for name, info in data.get("rosters", {}).items():
        print(f"\n[{name}] {info.get('description', '')}")
        for w in info.get("workers", []):
            print(f"  - {w['id']:22s} | {w['harness']:10s} x {w.get('provider','native')}/{w['model']:26s} | {w.get('role', '')}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    providers = load_providers_config()
    roster_data = load_rosters_config()
    workers = resolve_workers(args, roster_data)
    print("=== CRAZY SWARM EXECUTION PLAN (DRY RUN — ZERO API COST) ===")
    print(f"Stage      : {args.stage}")
    print(f"Context Dir: {args.context_dir or '<none>'}")
    print(f"Workers ({len(workers)}):")
    for w in workers:
        pinfo = resolve_provider(w.get("provider", "native"), providers)
        bin_ok = bool(resolve_bin(w["harness"]))
        status = "READY" if (bin_ok and pinfo["ready"]) else ("MISSING_BIN" if not bin_ok else f"PROVIDER_ERR:{pinfo['reason']}")
        print(f"  - {w['id']:22s} | {w['harness']:10s} x {pinfo['name']}/{w['model']:26s} | {status}")
    return 0


def read_prompt_arg(args: argparse.Namespace) -> str:
    if getattr(args, "prompt_file", None):
        return Path(args.prompt_file).read_text(encoding="utf-8")
    if getattr(args, "prompt", None):
        return args.prompt
    raise ValueError("Provide --prompt or --prompt-file")


def cmd_diverge(args: argparse.Namespace) -> int:
    providers = load_providers_config()
    roster_data = load_rosters_config()
    workers = resolve_workers(args, roster_data)
    prompt_text = read_prompt_arg(args)

    run_id = args.run_id or dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RUNS_DIR / run_id
    workers_dir = run_dir / "workers"
    workers_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "prompt.md").write_text(prompt_text, encoding="utf-8")

    timeout = args.timeout or int(roster_data.get("default_timeout_sec", 240))
    files = args.files or []
    print(f"[crazy-swarm] Starting Stage 1 (diverge) run_id={run_id} with {len(workers)} workers...")

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(workers)) as pool:
        futs = []
        for w in workers:
            pinfo = resolve_provider(w.get("provider", "native"), providers)
            wp = build_diverge_prompt(prompt_text, w, args.context_dir, files, args.lang)
            futs.append(pool.submit(execute_worker, w, pinfo, wp, workers_dir, args.context_dir, timeout, not args.no_tools))
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            results.append(res)
            print(f"  -> {res['id']:22s} [{res['harness']} x {res['provider']}/{res['model']}] status={res['status']} ({res['duration_sec']}s)")

    order = {w["id"]: i for i, w in enumerate(workers)}
    results.sort(key=lambda r: order.get(r["id"], 999))

    ok_results = [r for r in results if r["status"] == "ok"]
    shuffled = list(ok_results)
    random.Random(run_id).shuffle(shuffled)

    blind_map: dict[str, dict[str, Any]] = {}
    blind_lines = [f"# Anonymized Proposals (Run `{run_id}`)", ""]
    for idx, r in enumerate(shuffled):
        label = f"Proposal {chr(ord('A') + idx)}"
        body = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip()
        blind_map[label] = {k: r[k] for k in ("id", "harness", "provider", "model", "role", "duration_sec")}
        blind_lines += [f"## {label}", "", body, "", "---", ""]

    public_lines = [
        f"# Crazy Swarm Mode-A Board (Run `{run_id}`)",
        "",
        "## Original Prompt",
        prompt_text,
        "",
        "| Worker | Harness | Provider / Model | Status | Time(s) |",
        "| :--- | :--- | :--- | :--- | ---: |",
    ]
    for r in results:
        public_lines.append(f"| `{r['id']}` | `{r['harness']}` | `{r['provider']}/{r['model']}` | {r['status']} | {r['duration_sec']} |")
    public_lines.append("")
    for r in results:
        body = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip() or f"_FAILED ({r['status']}): {r['error']}_"
        public_lines += [f"## {r['id']} (`{r['harness']}` x `{r['provider']}/{r['model']}`)", "", body, "", "---", ""]

    (run_dir / "board_public.md").write_text("\n".join(public_lines), encoding="utf-8")
    (run_dir / "board_blind.md").write_text("\n".join(blind_lines), encoding="utf-8")
    (run_dir / "blind_map.json").write_text(json.dumps(blind_map, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "manifest.json").write_text(
        json.dumps({"run_id": run_id, "created_at": dt.datetime.now().isoformat(), "workers": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    render_dashboard_html(run_dir)

    print(f"\n[crazy-swarm] Stage 1 complete! ({len(ok_results)}/{len(results)} succeeded)")
    print(f"  Dashboard   : {run_dir / 'dashboard.html'}")
    print(f"  Public Board: {run_dir / 'board_public.md'}")
    print(f"  Blind Board : {run_dir / 'board_blind.md'}")
    return 0 if ok_results else 2


def cmd_critique(args: argparse.Namespace) -> int:
    providers = load_providers_config()
    roster_data = load_rosters_config()
    if not args.roster and not args.workers:
        args.roster = "critique"
    critics = resolve_workers(args, roster_data)

    run_dir = RUNS_DIR / args.run_id
    blind_path = run_dir / "board_blind.md"
    if not blind_path.exists():
        print(f"ERROR: Blind board not found: {blind_path}", file=sys.stderr)
        return 1

    blind_md = blind_path.read_text(encoding="utf-8")
    orig_prompt = (run_dir / "prompt.md").read_text(encoding="utf-8") if (run_dir / "prompt.md").exists() else ""
    critiques_dir = run_dir / "critiques"
    critiques_dir.mkdir(parents=True, exist_ok=True)
    timeout = args.timeout or int(roster_data.get("default_timeout_sec", 240))

    print(f"[crazy-swarm] Starting Stage 2 (blind critique) run_id={args.run_id} with {len(critics)} critics...")
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(critics)) as pool:
        futs = []
        for c in critics:
            pinfo = resolve_provider(c.get("provider", "native"), providers)
            cp = build_critique_prompt(orig_prompt, blind_md, c, args.lang)
            futs.append(pool.submit(execute_worker, c, pinfo, cp, critiques_dir, None, timeout, False))
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            results.append(res)
            print(f"  -> {res['id']:22s} [{res['harness']} x {res['provider']}/{res['model']}] status={res['status']} ({res['duration_sec']}s)")

    lines = [f"# Stage 2 Blind Critiques (Run `{args.run_id}`)", ""]
    for r in results:
        body = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip() or f"_FAILED ({r['status']}): {r['error']}_"
        lines += [f"## {r['id']} (`{r['harness']}` x `{r['provider']}/{r['model']}`)", "", body, "", "---", ""]
    (run_dir / "critique_board.md").write_text("\n".join(lines), encoding="utf-8")
    render_dashboard_html(run_dir)
    print(f"\n[crazy-swarm] Stage 2 complete! Updated dashboard: {run_dir / 'dashboard.html'}")
    return 0


def cmd_smoke_test(args: argparse.Namespace) -> int:
    providers = load_providers_config()
    roster_data = load_rosters_config()
    workers = resolve_workers(args, roster_data)
    run_id = "smoke_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = RUNS_DIR / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[crazy-swarm] Running minimal end-to-end smoke test ({len(workers)} workers)...")
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(workers)) as pool:
        futs = []
        for w in workers:
            pinfo = resolve_provider(w.get("provider", "native"), providers)
            p = f"Reply with ONLY this exact token and nothing else: OK_{w['id']}"
            futs.append(pool.submit(execute_worker, w, pinfo, p, out_dir, None, 90, False))
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            results.append(r)
            preview = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip()[:80].replace("\n", " ") if Path(r["output_path"]).exists() else ""
            print(f"  -> {r['id']:22s} | {r['harness']:10s} x {r['provider']}/{r['model']:24s} | {r['status']:7s} | {r['duration_sec']:>5.2f}s | {preview or r['error'][:80]}")
    ok = sum(1 for r in results if r["status"] == "ok")
    print(f"\nSmoke test finished: {ok}/{len(results)} passed. Logs in {out_dir}")
    return 0 if ok == len(results) else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="crazy_swarm", description="Crazy Swarm: portable heterogeneous Model x Harness dispatcher")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize providers.json and rosters.json in CRAZY_SWARM_HOME")
    p_init.add_argument("--home", default=None, help="Override target directory (default: ~/.crazy-swarm)")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config files")

    sub.add_parser("doctor", help="Check binaries and provider readiness (zero API cost)")
    sub.add_parser("list-rosters", help="List configured rosters")

    p_plan = sub.add_parser("plan", help="Dry-run plan before spending quota")
    p_plan.add_argument("--stage", default="diverge", choices=["diverge", "critique"])
    p_plan.add_argument("--roster", default="default")
    p_plan.add_argument("--workers", nargs="+", help="Custom specs: [id=]harness:[provider/]model")
    p_plan.add_argument("--context-dir", default=None)

    p_div = sub.add_parser("diverge", help="Stage 1: concurrent read-only ideation across Model x Harness")
    p_div.add_argument("--prompt", default=None)
    p_div.add_argument("--prompt-file", default=None)
    p_div.add_argument("--roster", default="default")
    p_div.add_argument("--workers", nargs="+")
    p_div.add_argument("--context-dir", default=None)
    p_div.add_argument("--files", nargs="*", default=[])
    p_div.add_argument("--run-id", default=None)
    p_div.add_argument("--timeout", type=int, default=None)
    p_div.add_argument("--lang", default="Chinese (with standard English technical terms)")
    p_div.add_argument("--no-tools", action="store_true")

    p_crit = sub.add_parser("critique", help="Stage 2: blind red-team critique of a Stage 1 run")
    p_crit.add_argument("--run-id", required=True)
    p_crit.add_argument("--roster", default=None)
    p_crit.add_argument("--workers", nargs="+")
    p_crit.add_argument("--timeout", type=int, default=None)
    p_crit.add_argument("--lang", default="Chinese (with standard English technical terms)")

    p_smoke = sub.add_parser("smoke-test", help="Minimal 1-line end-to-end smoke test")
    p_smoke.add_argument("--roster", default="default")
    p_smoke.add_argument("--workers", nargs="+")

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return {
        "init": cmd_init,
        "doctor": cmd_doctor,
        "list-rosters": cmd_list_rosters,
        "plan": cmd_plan,
        "diverge": cmd_diverge,
        "critique": cmd_critique,
        "smoke-test": cmd_smoke_test,
    }[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
