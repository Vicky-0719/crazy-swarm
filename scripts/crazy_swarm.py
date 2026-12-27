#!/usr/bin/env python3
"""
Crazy Swarm v2 — Unified, portable heterogeneous Model x Harness orchestrator.

Supports:
  - Mode A (diverge / critique): Read-only parallel ideation & blind red-team peer review
    for BOTH research proposals (--task-type research) and engineering RFCs (--task-type engineering).
  - Mode B (experiment / merge / cleanup): High-concurrency isolated git worktree coding +
    automated mechanical evaluation (--eval-cmd / --metric-regex) + diff/metric leaderboard +
    one-command winner merge.
  - Combinatorial Model x Harness matrix: --harnesses h1 h2 --models p/m1 p/m2 expands all pairs.
  - Live Dynamic Dashboard (serve / --live): Swarm-parity 4-tab live web board (Overview & Signals,
    Members, Human-facing Board with hidden internal paths, Diff / Proposals compare).

Zero third-party Python dependencies (standard library only). Cross-platform (Windows / macOS / Linux).
No plaintext API keys are ever persisted to configs or run logs.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import http.server
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dashboard_ui import build_state_payload, render_dashboard_html, write_static_dashboard  # noqa: E402

SKILL_ROOT = SCRIPT_DIR.parent
RESOURCES_DIR = SKILL_ROOT / "resources"
HOME_DIR = Path(os.environ.get("CRAZY_SWARM_HOME", str(Path.home() / ".crazy-swarm"))).expanduser()
PROVIDERS_PATH = HOME_DIR / "providers.json"
ROSTERS_PATH = HOME_DIR / "rosters.json"
RUNS_DIR = HOME_DIR / "runs"
WORKTREES_DIR = HOME_DIR / "worktrees"
RUNTIME_DIR = HOME_DIR / "runtime"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Thread-safe Live State & Human-Facing Board Logger
# ---------------------------------------------------------------------------

class RunTracker:
    """Thread-safe state store writing manifest.json, board.jsonl, and dashboard.html incrementally."""

    def __init__(self, run_dir: Path, manifest: dict[str, Any]) -> None:
        self.run_dir = run_dir
        self.lock = threading.Lock()
        self.manifest = manifest
        self.best_metric: float | None = None
        self.best_worker: str = ""
        self._flush_locked()

    def _now_str(self) -> str:
        return dt.datetime.now().strftime("%H:%M:%S")

    def _flush_locked(self) -> None:
        self.manifest["updated_at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        (self.run_dir / "manifest.json").write_text(
            json.dumps(self.manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        try:
            write_static_dashboard(self.run_dir)
        except Exception:
            pass

    def post_event(self, actor: str, badge: str, message: str, level: str = "info") -> None:
        ev = {
            "time": self._now_str(),
            "actor": actor,
            "badge": badge,
            "level": level,  # breakthrough | progress | risk | info
            "message": message,
        }
        with self.lock:
            with (self.run_dir / "board.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            self._flush_locked()

    def update_worker(self, wid: str, **updates: Any) -> None:
        with self.lock:
            for w in self.manifest["workers"]:
                if w["id"] == wid:
                    w.update(updates)
                    break
            self._recompute_winner_locked()
            self._flush_locked()

    def record_metric_check(self, wid: str, metric_val: float | None, eval_passed: bool | None) -> bool:
        """Returns True if this worker achieved a new breakthrough (best metric or first pass)."""
        with self.lock:
            goal = self.manifest.get("metric_goal", "max")
            is_breakthrough = False
            if eval_passed is True and metric_val is not None:
                if self.best_metric is None:
                    self.best_metric = metric_val
                    self.best_worker = wid
                    is_breakthrough = True
                elif (goal == "max" and metric_val > self.best_metric) or (goal == "min" and metric_val < self.best_metric):
                    self.best_metric = metric_val
                    self.best_worker = wid
                    is_breakthrough = True
            elif eval_passed is True and not self.best_worker:
                self.best_worker = wid
                is_breakthrough = True
            self._recompute_winner_locked()
            self._flush_locked()
            return is_breakthrough

    def _recompute_winner_locked(self) -> None:
        goal = self.manifest.get("metric_goal", "max")
        candidates = [w for w in self.manifest["workers"] if w.get("status") in ("passed", "ok")]
        if not candidates:
            return
        with_metric = [w for w in candidates if isinstance(w.get("metric_value"), (int, float))]
        if with_metric:
            best = max(with_metric, key=lambda x: x["metric_value"]) if goal == "max" else min(with_metric, key=lambda x: x["metric_value"])
            self.manifest["winner_id"] = best["id"]
        else:
            best = min(candidates, key=lambda x: x.get("duration_sec") or 99999)
            self.manifest["winner_id"] = best["id"]

    def set_run_status(self, status: str) -> None:
        with self.lock:
            self.manifest["status"] = status
            self._recompute_winner_locked()
            self._flush_locked()


# ---------------------------------------------------------------------------
# Live Dashboard HTTP Server (Zero Dependencies)
# ---------------------------------------------------------------------------

def start_live_server(run_dir: Path, port: int = 8765, background: bool = False) -> tuple[http.server.ThreadingHTTPServer | None, int]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Keep terminal clean

        def do_GET(self) -> None:
            if self.path.startswith("/api/state"):
                payload = json.dumps(build_state_payload(run_dir), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)
                return
            html_bytes = render_dashboard_html(run_dir, live_mode=True).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html_bytes)

    chosen_port = port
    server = None
    for p in range(port, port + 20):
        try:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", p), Handler)
            chosen_port = p
            break
        except OSError:
            continue
    if server is None:
        return None, port

    if background:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        return server, chosen_port

    print(f"[crazy-swarm] 动态监管看板已启动: http://127.0.0.1:{chosen_port}  (Run: {run_dir.name})")
    print("按 Ctrl+C 停止看板服务。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return None, chosen_port


# ---------------------------------------------------------------------------
# Provider Supply & Binary Discovery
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
    db_path = Path.home() / ".cc-switch" / "cc-switch.db"
    if not db_path.exists():
        return None, f"missing:{db_path}"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT app_type, name, is_current, settings_config FROM providers "
            "ORDER BY CASE WHEN app_type=? AND is_current=1 THEN 0 WHEN is_current=1 THEN 1 ELSE 2 END",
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


def load_providers_file() -> dict[str, Any]:
    path = PROVIDERS_PATH if PROVIDERS_PATH.exists() else (RESOURCES_DIR / "providers.example.json")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_providers_config() -> dict[str, Any]:
    return load_providers_file().get("providers", {})


def load_tool_paths() -> dict[str, str]:
    return load_providers_file().get("tool_paths", {})


def load_rosters_config() -> dict[str, Any]:
    path = ROSTERS_PATH if ROSTERS_PATH.exists() else (RESOURCES_DIR / "rosters.example.json")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def resolve_provider(provider_name: str, providers: dict[str, Any]) -> dict[str, Any]:
    if provider_name not in providers:
        raise ValueError(f"Unknown provider '{provider_name}'. Configured: {', '.join(providers.keys())}")
    raw = providers[provider_name]
    mode = raw.get("mode", "native")

    base_url = raw.get("base_url")
    if not base_url and raw.get("base_url_env"):
        env_url = os.environ.get(raw["base_url_env"], "").strip()
        if env_url:
            suffix = raw.get("base_url_suffix", "")
            base_url = env_url.rstrip("/")
            if suffix and not base_url.endswith(suffix):
                base_url = base_url + suffix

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
    }


def resolve_bin(harness: str) -> str | None:
    if harness == "direct_api":
        return "built-in"
    env_override = os.environ.get(f"CRAZY_SWARM_{harness.upper()}_BIN")
    if env_override and Path(env_override).exists():
        return env_override

    tool_paths = load_tool_paths()
    if harness in tool_paths and Path(tool_paths[harness]).exists():
        return tool_paths[harness]

    # Auto-check HOME_DIR/tools/node_modules/.bin/<harness> (e.g. off-C-drive Pi install)
    local_bin_dir = HOME_DIR / "tools" / "node_modules" / ".bin"
    for ext in ((".cmd", ".exe", "") if os.name == "nt" else ("",)):
        p = local_bin_dir / f"{harness}{ext}"
        if p.exists():
            return str(p)

    # Check Antigravity CLI default install location on Windows
    if harness == "agy" and os.name == "nt":
        agy_local = Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe"
        if agy_local.exists():
            return str(agy_local)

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
    if os.name == "nt":
        p = Path(pi_bin)
        cand_js = p.parent.parent / "@earendil-works" / "pi-coding-agent" / "dist" / "bundle" / "cli.js"
        node_bin = shutil.which("node.exe") or shutil.which("node")
        if node_bin and cand_js.exists():
            return [node_bin, str(cand_js)]
    return [pi_bin]


def run_subprocess_safe(
    cmd: list[str] | str,
    stdin_data: str | None,
    cwd: str,
    env: dict[str, str],
    timeout: int,
    shell: bool = False,
) -> tuple[int, str, str, bool]:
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
        shell=shell,
    )
    try:
        stdout, stderr = proc.communicate(input=stdin_data, timeout=timeout)
        return proc.returncode, stdout or "", stderr or "", False
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
# Ephemeral Harness Configs (Zero Plaintext Secrets on Disk)
# ---------------------------------------------------------------------------

def write_ephemeral_pi_models(agent_dir: Path, provider_info: dict[str, Any], model_id: str, env_var_name: str) -> None:
    agent_dir.mkdir(parents=True, exist_ok=True)
    api_map = {
        "openai_compatible": "openai-completions",
        "openai_responses": "openai-responses",
        "anthropic": "anthropic-messages",
    }
    pi_api = api_map.get(provider_info["mode"], "openai-completions")
    prov_cfg: dict[str, Any] = {
        "name": f"CrazySwarm {provider_info['name']}",
        "baseUrl": provider_info["base_url"],
        "api": pi_api,
        "apiKey": f"${env_var_name}",
        "models": [{"id": model_id, "name": model_id, "reasoning": True, "contextWindow": 200000, "maxTokens": 16384}],
    }
    if pi_api != "anthropic-messages":
        prov_cfg["authHeader"] = True
    payload = {"$schema": "https://pi.dev/schemas/models.schema.json", "providers": {provider_info["name"]: prov_cfg}}
    (agent_dir / "models.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def write_ephemeral_opencode_cfg(
    cfg_path: Path, provider_info: dict[str, Any], model_id: str, env_var_name: str, writable: bool
) -> None:
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    npm_pkg = "@ai-sdk/anthropic" if provider_info["mode"] == "anthropic" else "@ai-sdk/openai-compatible"
    perm = {"edit": "allow", "write": "allow", "bash": "allow"} if writable else {"edit": "deny", "write": "deny", "bash": "deny"}
    payload = {
        "$schema": "https://opencode.ai/config.json",
        "permission": perm,
        "provider": {
            provider_info["name"]: {
                "npm": npm_pkg,
                "name": provider_info["name"],
                "options": {"baseURL": provider_info["base_url"] or "", "apiKey": f"{{env:{env_var_name}}}"},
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
    last_text = ""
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
                    last_text = "".join(parts)
            msgs = ev.get("messages")
            if isinstance(msgs, list):
                for m in reversed(msgs):
                    if isinstance(m, dict) and m.get("role") == "assistant":
                        parts = [c.get("text", "") for c in (m.get("content") or []) if isinstance(c, dict) and c.get("type") == "text"]
                        if parts:
                            last_text = "".join(parts)
                            break
    return last_text.strip() or "".join(chunks).strip() or raw.strip()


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


def extract_agy_json_text(raw: str) -> str:
    text = raw.strip()
    if not text:
        return ""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and isinstance(obj.get("response"), str):
            return obj["response"].strip()
    except Exception:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and isinstance(obj.get("response"), str):
                    return obj["response"].strip()
            except Exception:
                continue
    return text


def summarize_first_line(text: str, max_len: int = 160) -> str:
    for ln in text.splitlines():
        clean = re.sub(r"^[#>*\-\s]+", "", ln).strip()
        if len(clean) >= 6:
            return clean[:max_len] + ("..." if len(clean) > max_len else "")
    return ""


# ---------------------------------------------------------------------------
# Git Worktree Helpers (Mode B)
# ---------------------------------------------------------------------------

def run_git(repo: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def create_worktree(repo: Path, wt_path: Path, branch: str, base_ref: str) -> None:
    wt_path.parent.mkdir(parents=True, exist_ok=True)
    if wt_path.exists():
        run_git(repo, ["worktree", "remove", "--force", str(wt_path)], check=False)
        shutil.rmtree(wt_path, ignore_errors=True)
    run_git(repo, ["branch", "-D", branch], check=False)
    run_git(repo, ["worktree", "add", "-b", branch, str(wt_path), base_ref], check=True)


def snapshot_worktree_diff(wt_path: Path, base_ref: str, wid: str) -> tuple[list[str], str, str]:
    """Stage & commit changes in the isolated worktree branch, then return (changed_files, diff_stat, full_diff)."""
    st = run_git(wt_path, ["status", "--porcelain"], check=False)
    if st.stdout.strip():
        run_git(wt_path, ["add", "-A"], check=False)
        run_git(
            wt_path,
            [
                "-c", "user.name=CrazySwarm",
                "-c", "user.email=crazy-swarm@local",
                "commit", "-m", f"crazy-swarm: experiment output from {wid}",
            ],
            check=False,
        )
    files_out = run_git(wt_path, ["diff", "--name-only", f"{base_ref}...HEAD"], check=False).stdout.strip()
    changed_files = [ln.strip() for ln in files_out.splitlines() if ln.strip()]
    diff_stat = run_git(wt_path, ["diff", "--stat", f"{base_ref}...HEAD"], check=False).stdout.strip()
    full_diff = run_git(wt_path, ["diff", f"{base_ref}...HEAD"], check=False).stdout
    return changed_files, diff_stat, full_diff


# ---------------------------------------------------------------------------
# Worker Invocation (Supports Read-Only Mode A & Writable Worktree Mode B)
# ---------------------------------------------------------------------------

def run_direct_api(provider_info: dict[str, Any], model: str, prompt_text: str, timeout: int) -> tuple[int, str, str]:
    mode = provider_info["mode"]
    base_url = (provider_info["base_url"] or "").rstrip("/")
    api_key = provider_info["api_key"] or ""
    if mode == "anthropic":
        url = base_url if base_url.endswith("/v1/messages") else (f"{base_url}/messages" if base_url.endswith("/v1") else f"{base_url}/v1/messages")
        headers = {"x-api-key": api_key, "Authorization": f"Bearer {api_key}", "anthropic-version": "2023-06-01", "Content-Type": "application/json", "User-Agent": "crazy-swarm/2.0"}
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
                return 0, "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip(), ""
            if mode == "openai_responses":
                if isinstance(data.get("output_text"), str):
                    return 0, data["output_text"].strip(), ""
                texts = [c.get("text", "") for item in data.get("output", []) for c in item.get("content", []) if isinstance(c, dict)]
                return 0, "\n".join(texts).strip(), ""
            return 0, (data["choices"][0]["message"].get("content") or "").strip(), ""
    except urllib.error.HTTPError as e:
        return e.code, "", f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:500]}"
    except Exception as exc:
        return 1, "", str(exc)


def execute_worker_core(
    worker: dict[str, Any],
    provider_info: dict[str, Any],
    prompt_text: str,
    out_dir: Path,
    work_dir: Path,
    timeout: int,
    allow_tools: bool = True,
    writable: bool = False,
) -> dict[str, Any]:
    wid = worker["id"]
    harness = worker["harness"]
    model = worker["model"]
    t0 = time.time()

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
        "summary": "",
        "error": "",
    }

    try:
        if not provider_info["ready"]:
            raise RuntimeError(f"Provider '{provider_info['name']}' is not ready: {provider_info['reason']}")

        if harness == "direct_api":
            if writable:
                raise RuntimeError("direct_api cannot edit files in Mode B; use codex, claude, pi, or opencode.")
            if provider_info["mode"] == "native":
                raise RuntimeError("direct_api requires an explicit API provider (not 'native').")
            rc, content, err = run_direct_api(provider_info, model, prompt_text, timeout)
            result["exit_code"] = rc
            result["duration_sec"] = round(time.time() - t0, 2)
            (out_dir / f"{wid}.md").write_text(content, encoding="utf-8")
            (out_dir / f"{wid}.stderr.log").write_text(err, encoding="utf-8")
            result["status"] = "ok" if (rc == 0 and content.strip()) else "error"
            result["summary"] = summarize_first_line(content)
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
            sandbox_mode = "workspace-write" if writable else "read-only"
            cmd = [
                bin_path, "exec", "-m", model,
                "--sandbox", sandbox_mode,
                "--ephemeral", "--skip-git-repo-check",
                "-C", str(work_dir),
                "-o", str(codex_out_file),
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
            tools_arg = ("Read,Edit,Write,Bash,Glob,Grep" if writable else "Read,Glob,Grep") if allow_tools else ""
            cmd = [
                bin_path, "-p", "--model", model,
                "--tools", tools_arg,
                "--no-session-persistence",
                "--output-format", "json",
            ]
            if writable:
                cmd.append("--dangerously-skip-permissions")
            stdin_data = prompt_text
            if provider_info["mode"] != "native":
                extra_env["ANTHROPIC_BASE_URL"] = provider_info["base_url"] or ""
                extra_env["ANTHROPIC_AUTH_TOKEN"] = provider_info["api_key"] or ""
                extra_env["ANTHROPIC_API_KEY"] = provider_info["api_key"] or ""

        elif harness == "pi":
            cmd = resolve_pi_invocation(bin_path) + [
                "-p", "--mode", "json",
                "--no-session", "--no-mcp", "--no-extensions", "--no-skills",
                "--no-prompt-templates", "--no-themes", "--no-context-files",
            ]
            if provider_info["mode"] != "native":
                pi_agent_dir = RUNTIME_DIR / "pi" / wid
                write_ephemeral_pi_models(pi_agent_dir, provider_info, model, ephemeral_key_env)
                cmd += ["--agent-dir", str(pi_agent_dir), "--provider", provider_info["name"], "--model", model]
                extra_env["PI_CODING_AGENT_DIR"] = str(pi_agent_dir)
                extra_env[ephemeral_key_env] = provider_info["api_key"] or ""
            else:
                cmd += ["--model", model]
            if not allow_tools:
                cmd += ["--no-tools"]
            elif writable:
                pi_tools = "read,edit,write,powershell,bash,grep,find,ls" if os.name == "nt" else "read,edit,write,bash,grep,find,ls"
                cmd += ["--tools", pi_tools]
            else:
                cmd += ["--tools", "read,grep,find,ls"]
            cmd += [f"@{prompt_file}", "Follow every instruction in the attached prompt file completely."]
            extra_env["PI_OFFLINE"] = "1"

        elif harness == "agy":
            # Antigravity CLI native harness (ideal for Gemini 4 Neon / Gemini 4 Carbon on desktop quota)
            prompt_arg = (
                prompt_text
                if len(prompt_text) <= 2500 and "\n" not in prompt_text
                else f"Read the prompt file at {prompt_file} and follow every instruction inside it completely."
            )
            cmd = [
                bin_path,
                "--model", model,
                "--output-format", "json",
                "--disable-slash-commands",
                "--add-dir", str(out_dir),
            ]
            if writable:
                cmd += ["--mode", "accept-edits", "--dangerously-skip-permissions"]
            else:
                cmd += ["--sandbox"]
            cmd += ["-p", prompt_arg]

        elif harness == "opencode":
            oc_model = model if "/" in model else f"{provider_info['name']}/{model}"
            cmd = [
                bin_path, "run", "--pure", "--format", "json",
                "-m", oc_model,
                "-f", str(prompt_file),
            ]
            if writable:
                cmd.append("--dangerously-skip-permissions")
            cmd += ["--", "Follow every instruction in the attached prompt file completely."]
            if provider_info["mode"] != "native":
                oc_cfg = RUNTIME_DIR / "opencode" / f"{wid}.json"
                write_ephemeral_opencode_cfg(oc_cfg, provider_info, model, ephemeral_key_env, writable=writable)
                extra_env["OPENCODE_CONFIG"] = str(oc_cfg)
                extra_env[ephemeral_key_env] = provider_info["api_key"] or ""
                cmd[cmd.index("-m") + 1] = f"{provider_info['name']}/{model}"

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
        elif harness == "agy":
            content = extract_agy_json_text(raw_stdout)
        elif harness == "pi":
            content = extract_pi_json_text(raw_stdout)
        elif harness == "agy":
            # Antigravity CLI native harness (ideal for Gemini 4 Neon / Gemini 4 Carbon on desktop quota)
            prompt_arg = (
                prompt_text
                if len(prompt_text) <= 2500 and "\n" not in prompt_text
                else f"Read the prompt file at {prompt_file} and follow every instruction inside it completely."
            )
            cmd = [
                bin_path,
                "--model", model,
                "--output-format", "json",
                "--disable-slash-commands",
                "--add-dir", str(out_dir),
            ]
            if writable:
                cmd += ["--mode", "accept-edits", "--dangerously-skip-permissions"]
            else:
                cmd += ["--sandbox"]
            cmd += ["-p", prompt_arg]

        elif harness == "opencode":
            content = extract_opencode_json_text(raw_stdout)
        else:
            content = raw_stdout.strip()

        (out_dir / f"{wid}.md").write_text(content, encoding="utf-8")
        result["exit_code"] = returncode
        result["duration_sec"] = round(time.time() - t0, 2)
        result["summary"] = summarize_first_line(content)
        if returncode == 0 and (content.strip() or writable):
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
# Prompt Builders (Mode A Research/Engineering + Mode B Experiment)
# ---------------------------------------------------------------------------

def build_diverge_prompt(
    user_prompt: str, worker: dict[str, Any], context_dir: str | None, files: list[str], lang: str, task_type: str
) -> str:
    ctx_lines = []
    if context_dir:
        ctx_lines.append(f"- Context directory (READ-ONLY): `{context_dir}`")
    if files:
        ctx_lines.append("- Key files:")
        ctx_lines.extend(f"  - `{fp}`" for fp in files)
    ctx_block = "\n".join(ctx_lines) if ctx_lines else "- No local workspace files specified."

    if task_type == "engineering":
        schema = """### 1. Root Cause / Architectural Bottleneck
### 2. Concrete Implementation Proposals (2 distinct approaches)
For each approach provide:
- **Approach Title**
- **Architecture & File-Level Change Plan**
- **Key Trade-offs (Latency / Complexity / Maintainability)**
- **Verification & Rollback Strategy**
### 3. Recommended Choice & First PR Step"""
    else:
        schema = """### 1. Problem Reframing & Hidden Bottleneck
### 2. Core Proposals (2 to 3 distinct, concrete ideas)
For each idea provide:
- **Idea Title**
- **Core Mechanism**
- **Why Existing Work Misses This**
- **Minimal Falsifiable Experiment (MVP)**
- **Biggest Failure Mode / Risk**
### 3. Top Bet & Immediate Next Step"""

    return f"""You are an independent expert in a blind multi-agent panel.
Assigned role: **{worker.get('role', 'Specialist')}**
Analytical lens: {worker.get('lens', '')}

STRICT CONSTRAINTS:
- READ-ONLY MODE: Never modify, create, or delete repository files.
- Do NOT mention your model or harness name (outputs are anonymized for blind peer review).
- Write in {lang}. Be concrete and falsifiable.

CONTEXT:
{ctx_block}

USER PROMPT:
{user_prompt}

REQUIRED OUTPUT FORMAT (Markdown):
{schema}
"""


def build_critique_prompt(original_prompt: str, blind_board_md: str, worker: dict[str, Any], lang: str, task_type: str) -> str:
    persona = "Staff Engineer & Security/Reliability Reviewer" if task_type == "engineering" else "Strict Top-Conference Area Chair"
    return f"""You are a {persona} auditing anonymized proposals.
Reviewer lens: {worker.get('lens', '')}

STRICT CONSTRAINTS:
- READ-ONLY MODE. Write in {lang}. Be incisive and evidence-driven.

ORIGINAL PROMPT:
{original_prompt}

ANONYMIZED PROPOSALS:
{blind_board_md}

REQUIRED OUTPUT FORMAT (Markdown):
### 1. Proposal-by-Proposal Audit (Novelty/Quality, Feasibility, Impact 1-10, Strongest Insight, Fatal Flaws)
### 2. Cross-Proposal Ranking & Best Hybrid Combination
### 3. Kill List
"""


def build_experiment_prompt(user_prompt: str, worker: dict[str, Any], eval_cmd: str | None, metric_name: str, lang: str) -> str:
    eval_block = (
        f"- Automated evaluation command that will judge your branch after you finish: `{eval_cmd}`\n"
        f"- Primary metric tracked: `{metric_name or 'exit_code == 0'}`\n"
        "- You SHOULD run the evaluation/test command yourself inside this isolated worktree to verify your changes before finishing."
        if eval_cmd
        else "- Run any relevant local tests to verify your changes cleanly before finishing."
    )
    return f"""You are an autonomous coding & experimentation agent running inside an ISOLATED git worktree branch.
Assigned role: **{worker.get('role', 'Experiment Implementer')}**
Strategy lens: {worker.get('lens', '')}

TASK GOAL:
{user_prompt}

EXECUTION RULES:
- You have full permission to read, edit, create files, and run tests inside THIS worktree directory.
- Do NOT modify files outside this worktree. Do NOT force-push or touch remote git repos.
{eval_block}
- Keep edits clean, focused, and reproducible.
- End with a concise summary in {lang}: (1) what experimental approach you implemented, (2) exact files changed, (3) observed test/metric result.
"""


# ---------------------------------------------------------------------------
# Combinatorial Matrix & Roster Resolution
# ---------------------------------------------------------------------------

def parse_target_model(harness: str, target: str) -> tuple[str, str]:
    if "/" in target:
        provider, model = target.split("/", 1)
        return provider, model
    provider = "native" if harness in ("codex", "claude", "agy") else "openrouter"
    return provider, target


def parse_custom_workers(specs: list[str]) -> list[dict[str, Any]]:
    workers: list[dict[str, Any]] = []
    for idx, spec in enumerate(specs, 1):
        wid = None
        rest = spec
        if "=" in spec:
            wid, rest = spec.split("=", 1)
        if ":" not in rest:
            raise ValueError(f"Invalid worker spec '{spec}', expected [id=]harness:[provider/]model")
        harness, target = rest.split(":", 1)
        provider, model = parse_target_model(harness, target)
        if not wid:
            safe_m = re.sub(r"[^A-Za-z0-9._-]+", "_", model)
            wid = f"{harness}_{safe_m}_{idx}"
        workers.append(
            {
                "id": wid,
                "harness": harness,
                "provider": provider,
                "model": model,
                "role": f"{harness} × {model}",
                "lens": "Deliver concrete, verifiable results.",
            }
        )
    return workers


def build_matrix_workers(harnesses: list[str], models: list[str]) -> list[dict[str, Any]]:
    """Cartesian product of harnesses x models for high-concurrency experimental sweeps."""
    workers: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for h in harnesses:
        for m_spec in models:
            provider, model = parse_target_model(h, m_spec)
            safe_m = re.sub(r"[^A-Za-z0-9._-]+", "_", model)[:24]
            base_id = f"{h}_{safe_m}"
            wid = base_id
            n = 2
            while wid in seen_ids:
                wid = f"{base_id}_{n}"
                n += 1
            seen_ids.add(wid)
            workers.append(
                {
                    "id": wid,
                    "harness": h,
                    "provider": provider,
                    "model": model,
                    "role": f"Matrix Track ({h} × {model})",
                    "lens": "Pursue a strong, clean, verifiable experimental solution.",
                }
            )
    return workers


def resolve_workers(args: argparse.Namespace, roster_data: dict[str, Any]) -> list[dict[str, Any]]:
    if getattr(args, "harnesses", None) and getattr(args, "models", None):
        return build_matrix_workers(args.harnesses, args.models)
    if getattr(args, "workers", None):
        return parse_custom_workers(args.workers)
    roster_name = getattr(args, "roster", "default") or "default"
    rosters = roster_data.get("rosters", {})
    if roster_name not in rosters:
        raise ValueError(f"Unknown roster '{roster_name}'. Available: {', '.join(rosters.keys())}")
    return list(rosters[roster_name]["workers"])


def read_prompt_arg(args: argparse.Namespace) -> str:
    if getattr(args, "prompt_file", None):
        return Path(args.prompt_file).read_text(encoding="utf-8")
    if getattr(args, "prompt", None):
        return args.prompt
    raise ValueError("Provide --prompt or --prompt-file")


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    target_home = Path(args.home).expanduser() if args.home else HOME_DIR
    target_home.mkdir(parents=True, exist_ok=True)
    (target_home / "runs").mkdir(parents=True, exist_ok=True)
    (target_home / "worktrees").mkdir(parents=True, exist_ok=True)

    p_dst = target_home / "providers.json"
    r_dst = target_home / "rosters.json"
    for src_name, dst in (("providers.example.json", p_dst), ("rosters.example.json", r_dst)):
        if not dst.exists() or args.force:
            shutil.copyfile(RESOURCES_DIR / src_name, dst)
            print(f"Created: {dst}")
        else:
            print(f"Exists (kept): {dst}")

    print("\nDetected local harnesses:")
    for h in ("agy", "codex", "claude", "pi", "opencode", "direct_api"):
        print(f"  - {h:10s}: {resolve_bin(h) or 'not found'}")

    print("\nDetected API key env vars:")
    for var in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "CRAZY_SWARM_RELAY_URL", "CRAZY_SWARM_RELAY_KEY"):
        print(f"  - {var:24s}: {'SET' if os.environ.get(var) else 'not set'}")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    print("=== CRAZY SWARM v2 DOCTOR ===")
    print(f"Skill root      : {SKILL_ROOT}")
    print(f"CRAZY_SWARM_HOME: {HOME_DIR} (exists={HOME_DIR.exists()})")
    print(f"providers.json  : {PROVIDERS_PATH if PROVIDERS_PATH.exists() else RESOURCES_DIR / 'providers.example.json'}")
    print(f"rosters.json    : {ROSTERS_PATH if ROSTERS_PATH.exists() else RESOURCES_DIR / 'rosters.example.json'}")

    print("\n=== HARNESS BINARIES ===")
    for h in ("agy", "codex", "claude", "pi", "opencode", "direct_api"):
        print(f"  {h:10s} : {resolve_bin(h) or 'MISSING'}")

    print("\n=== CONFIGURED API PROVIDERS ===")
    providers = load_providers_config()
    for name in providers:
        info = resolve_provider(name, providers)
        status = "READY" if info["ready"] else f"NOT_READY ({info['reason']})"
        print(f"  {name:18s} | {info['mode']:17s} | key={mask_key(info['api_key']):12s} | {status}")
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
    print("=== CRAZY SWARM v2 EXECUTION PLAN (DRY RUN — ZERO API COST) ===")
    print(f"Stage       : {args.stage}")
    print(f"Context/Repo: {args.context_dir or '<none>'}")
    print(f"Workers ({len(workers)}):")
    for w in workers:
        pinfo = resolve_provider(w.get("provider", "native"), providers)
        bin_ok = bool(resolve_bin(w["harness"]))
        if args.stage == "experiment" and w["harness"] == "direct_api":
            status = "UNSUPPORTED_IN_MODE_B(direct_api)"
        elif not bin_ok:
            status = "MISSING_BIN"
        elif not pinfo["ready"]:
            status = f"PROVIDER_ERR:{pinfo['reason']}"
        else:
            status = "READY"
        print(f"  - {w['id']:24s} | {w['harness']:10s} x {pinfo['name']}/{w['model']:26s} | {status}")
    return 0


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

    manifest = {
        "run_id": run_id,
        "mode": "mode_a",
        "task_type": args.task_type,
        "title": args.title or f"Mode A 异构发散 ({args.task_type})",
        "status": "running",
        "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "workers": [
            {
                "id": w["id"],
                "harness": w["harness"],
                "provider": w.get("provider", "native"),
                "model": w["model"],
                "role": w.get("role", ""),
                "phase": "queued",
                "status": "queued",
                "duration_sec": 0.0,
            }
            for w in workers
        ],
    }
    tracker = RunTracker(run_dir, manifest)
    tracker.post_event("coordinator", "【启动】", f"启动 Mode A 并发任务，共 **{len(workers)}** 组 `Model × Harness` 成员并行推进。", level="progress")

    live_srv = None
    if args.live:
        live_srv, port = start_live_server(run_dir, port=args.port, background=True)
        if live_srv:
            print(f"[crazy-swarm] 实时动态看板: http://127.0.0.1:{port}")

    timeout = args.timeout or int(roster_data.get("default_timeout_sec", 240))
    max_conc = args.concurrency or len(workers)
    files = args.files or []
    work_dir = Path(args.context_dir) if (args.context_dir and Path(args.context_dir).exists()) else workers_dir

    def run_one(w: dict[str, Any]) -> dict[str, Any]:
        wid = w["id"]
        tracker.update_worker(wid, phase="running", status="running")
        pinfo = resolve_provider(w.get("provider", "native"), providers)
        wp = build_diverge_prompt(prompt_text, w, args.context_dir, files, args.lang, args.task_type)
        res = execute_worker_core(w, pinfo, wp, workers_dir, work_dir, timeout, allow_tools=not args.no_tools, writable=False)
        tracker.update_worker(wid, **res, phase=res["status"])
        if res["status"] == "ok":
            tracker.post_event(wid, "【完成】", f"**{wid}** 完成方案输出（耗时 **{res['duration_sec']}s**）：{res['summary']}", level="progress")
        else:
            tracker.post_event(wid, "【异常】", f"**{wid}** 未能完成（{res['status']}）：{res['error'][:160]}", level="risk")
        return res

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_conc) as pool:
        futs = [pool.submit(run_one, w) for w in workers]
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            results.append(r)
            print(f"  -> {r['id']:24s} [{r['harness']} x {r['provider']}/{r['model']}] status={r['status']} ({r['duration_sec']}s)")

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

    public_lines = [f"# Crazy Swarm Mode-A Board (Run `{run_id}`)", "", "## Original Prompt", prompt_text, ""]
    for r in results:
        body = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip() or f"_FAILED ({r['status']}): {r['error']}_"
        public_lines += [f"## {r['id']} (`{r['harness']}` x `{r['provider']}/{r['model']}`)", "", body, "", "---", ""]

    (run_dir / "board_public.md").write_text("\n".join(public_lines), encoding="utf-8")
    (run_dir / "board_blind.md").write_text("\n".join(blind_lines), encoding="utf-8")
    (run_dir / "blind_map.json").write_text(json.dumps(blind_map, ensure_ascii=False, indent=2), encoding="utf-8")

    tracker.set_run_status("done")
    tracker.post_event("coordinator", "【阶段完成】", f"Stage 1 全部结束：**{len(ok_results)}/{len(results)}** 组成功交付，已生成匿名盲审板与监管看板。", level="breakthrough")

    if live_srv:
        live_srv.shutdown()
    print(f"\n[crazy-swarm] Stage 1 完成 ({len(ok_results)}/{len(results)} 成功)")
    print(f"  静态看板: {run_dir / 'dashboard.html'}")
    print(f"  盲审黑板: {run_dir / 'board_blind.md'}")
    return 0 if ok_results else 2


def cmd_critique(args: argparse.Namespace) -> int:
    providers = load_providers_config()
    roster_data = load_rosters_config()
    if not args.roster and not args.workers and not (args.harnesses and args.models):
        args.roster = "critique"
    critics = resolve_workers(args, roster_data)

    run_dir = RUNS_DIR / args.run_id
    blind_path = run_dir / "board_blind.md"
    if not blind_path.exists():
        print(f"ERROR: Blind board not found: {blind_path}", file=sys.stderr)
        return 1

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8")) if (run_dir / "manifest.json").exists() else {"run_id": args.run_id, "workers": []}
    tracker = RunTracker(run_dir, manifest)
    task_type = manifest.get("task_type", "research")
    blind_md = blind_path.read_text(encoding="utf-8")
    orig_prompt = (run_dir / "prompt.md").read_text(encoding="utf-8") if (run_dir / "prompt.md").exists() else ""
    critiques_dir = run_dir / "critiques"
    critiques_dir.mkdir(parents=True, exist_ok=True)
    timeout = args.timeout or int(roster_data.get("default_timeout_sec", 240))

    tracker.post_event("coordinator", "【盲审启动】", f"启动 Stage 2 匿名红队评审，共 **{len(critics)}** 位评审员并行打分。", level="progress")
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(critics)) as pool:
        futs = []
        for c in critics:
            pinfo = resolve_provider(c.get("provider", "native"), providers)
            cp = build_critique_prompt(orig_prompt, blind_md, c, args.lang, task_type)
            futs.append(pool.submit(execute_worker_core, c, pinfo, cp, critiques_dir, critiques_dir, timeout, False, False))
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            results.append(r)
            print(f"  -> {r['id']:24s} [{r['harness']} x {r['provider']}/{r['model']}] status={r['status']} ({r['duration_sec']}s)")

    lines = [f"# Stage 2 Blind Critiques (Run `{args.run_id}`)", ""]
    for r in results:
        body = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip() or f"_FAILED ({r['status']}): {r['error']}_"
        lines += [f"## {r['id']} (`{r['harness']}` x `{r['provider']}/{r['model']}`)", "", body, "", "---", ""]
    (run_dir / "critique_board.md").write_text("\n".join(lines), encoding="utf-8")
    tracker.post_event("coordinator", "【盲审完成】", "红队评审报告已合入看板，可切换揭盲查看赢家来源。", level="breakthrough")
    print(f"\n[crazy-swarm] Stage 2 完成! 看板已更新: {run_dir / 'dashboard.html'}")
    return 0


# ---------------------------------------------------------------------------
# Mode B: High-Concurrency Isolated git worktree Experiment + Eval + Merge
# ---------------------------------------------------------------------------

def cmd_experiment(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    if not (repo / ".git").exists():
        # Verify git rev-parse
        chk = run_git(repo, ["rev-parse", "--show-toplevel"], check=False)
        if chk.returncode != 0:
            print(f"ERROR: Target directory is not a git repository: {repo}", file=sys.stderr)
            return 1
        repo = Path(chk.stdout.strip()).resolve()

    providers = load_providers_config()
    roster_data = load_rosters_config()
    workers = resolve_workers(args, roster_data)
    prompt_text = read_prompt_arg(args)
    base_commit = run_git(repo, ["rev-parse", args.base_ref], check=True).stdout.strip()

    run_id = args.run_id or ("exp_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
    run_dir = RUNS_DIR / run_id
    workers_dir = run_dir / "workers"
    workers_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "prompt.md").write_text(prompt_text, encoding="utf-8")

    manifest = {
        "run_id": run_id,
        "mode": "mode_b",
        "title": args.title or f"Mode B 并行实验矩阵 ({len(workers)} 路并发)",
        "status": "running",
        "repo": str(repo),
        "base_ref": base_commit,
        "eval_cmd": args.eval_cmd or "",
        "metric_name": args.metric_name or "",
        "metric_goal": args.metric_goal,
        "winner_id": "",
        "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "workers": [
            {
                "id": w["id"],
                "harness": w["harness"],
                "provider": w.get("provider", "native"),
                "model": w["model"],
                "role": w.get("role", ""),
                "branch": f"crazy/{run_id}/{w['id']}",
                "worktree_path": str(WORKTREES_DIR / run_id / w["id"]),
                "phase": "queued",
                "status": "queued",
                "duration_sec": 0.0,
                "changed_files": [],
                "diff_stat": "",
                "eval_passed": None,
                "metric_value": None,
            }
            for w in workers
        ],
    }
    tracker = RunTracker(run_dir, manifest)
    tracker.post_event(
        "coordinator",
        "【实验矩阵启动】",
        f"开启 **{len(workers)} 路并发** `Model × Harness` 隔离实验（每路独立 git worktree），自动评测命令已就绪。",
        level="progress",
    )

    live_srv = None
    if args.live:
        live_srv, port = start_live_server(run_dir, port=args.port, background=True)
        if live_srv:
            print(f"[crazy-swarm] 实时动态监管看板: http://127.0.0.1:{port}")

    timeout = args.timeout or int(roster_data.get("default_timeout_sec", 300))
    eval_timeout = args.eval_timeout or 180
    max_conc = args.concurrency or len(workers)
    metric_re = re.compile(args.metric_regex) if args.metric_regex else None

    def run_experiment_worker(w: dict[str, Any]) -> dict[str, Any]:
        wid = w["id"]
        branch = f"crazy/{run_id}/{wid}"
        wt_path = WORKTREES_DIR / run_id / wid
        diff_path = workers_dir / f"{wid}.diff"
        eval_log_path = workers_dir / f"{wid}.eval.log"

        try:
            tracker.update_worker(wid, phase="setup_worktree", status="setup_worktree")
            create_worktree(repo, wt_path, branch, base_commit)

            tracker.update_worker(wid, phase="coding", status="coding")
            pinfo = resolve_provider(w.get("provider", "native"), providers)
            ep = build_experiment_prompt(prompt_text, w, args.eval_cmd, args.metric_name or "", args.lang)
            res = execute_worker_core(w, pinfo, ep, workers_dir, wt_path, timeout, allow_tools=True, writable=True)

            # Capture diff on isolated branch regardless of eval
            changed_files, diff_stat, full_diff = snapshot_worktree_diff(wt_path, base_commit, wid)
            diff_path.write_text(full_diff, encoding="utf-8")

            eval_passed: bool | None = None
            eval_rc: int | None = None
            eval_dur: float | None = None
            metric_val: float | None = None
            final_status = res["status"]

            if res["status"] == "ok" and args.eval_cmd:
                tracker.update_worker(
                    wid,
                    phase="evaluating",
                    status="evaluating",
                    changed_files=changed_files,
                    diff_stat=diff_stat,
                    diff_path=str(diff_path),
                )
                et0 = time.time()
                eval_rc, eval_out, eval_err, eval_to = run_subprocess_safe(
                    cmd=args.eval_cmd,
                    stdin_data=None,
                    cwd=str(wt_path),
                    env=make_env(),
                    timeout=eval_timeout,
                    shell=True,
                )
                eval_dur = round(time.time() - et0, 2)
                combined_eval = (eval_out + ("\n--- STDERR ---\n" + eval_err if eval_err.strip() else "")).strip()
                eval_log_path.write_text(combined_eval, encoding="utf-8")
                eval_passed = (not eval_to) and (eval_rc == 0)
                if metric_re:
                    matches = metric_re.findall(combined_eval)
                    if matches:
                        try:
                            val_raw = matches[-1]
                            if isinstance(val_raw, tuple):
                                val_raw = val_raw[0]
                            metric_val = float(val_raw)
                        except Exception:
                            metric_val = None
                final_status = "passed" if eval_passed else "eval_failed"
            elif res["status"] == "ok":
                final_status = "passed" if changed_files else "ok"

            total_dur = round(res["duration_sec"] + (eval_dur or 0.0), 2)
            update_payload = {
                **res,
                "status": final_status,
                "phase": final_status,
                "duration_sec": total_dur,
                "branch": branch,
                "worktree_path": str(wt_path),
                "changed_files": changed_files,
                "diff_stat": diff_stat,
                "diff_path": str(diff_path),
                "eval_log_path": str(eval_log_path) if eval_log_path.exists() else "",
                "eval_passed": eval_passed,
                "eval_exit_code": eval_rc,
                "eval_duration_sec": eval_dur,
                "metric_value": metric_val,
            }
            tracker.update_worker(wid, **update_payload)

            is_bt = tracker.record_metric_check(wid, metric_val, eval_passed)
            metric_str = f"，**{args.metric_name or '指标'} = {metric_val}**" if metric_val is not None else ""
            if is_bt:
                tracker.post_event(
                    wid,
                    "【重大突破】",
                    f"**{wid}**（`{w['harness']} × {w['model']}`）刷新当前最佳成绩：验收通过{metric_str}，改动 **{len(changed_files)}** 个文件（总耗时 {total_dur}s）。",
                    level="breakthrough",
                )
            elif final_status in ("passed", "ok"):
                tracker.post_event(
                    wid,
                    "【验收通过】",
                    f"**{wid}** 完成实验并通过验收{metric_str}，改动 **{len(changed_files)}** 个文件（{total_dur}s）。",
                    level="progress",
                )
            else:
                reason_txt = f"评测退出码 {eval_rc}" if final_status == "eval_failed" else (res["error"][:140] or final_status)
                tracker.post_event(
                    wid,
                    "【未通过】",
                    f"**{wid}** 实验未过关（**{final_status}**）：{reason_txt}",
                    level="risk",
                )
            return update_payload
        except Exception as exc:
            err_payload = {
                "id": wid,
                "harness": w["harness"],
                "provider": w.get("provider", "native"),
                "model": w["model"],
                "status": "error",
                "phase": "error",
                "error": str(exc),
                "duration_sec": 0.0,
            }
            tracker.update_worker(wid, **err_payload)
            tracker.post_event(wid, "【异常】", f"**{wid}** 启动失败：{exc}", level="risk")
            return err_payload

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_conc) as pool:
        futs = [pool.submit(run_experiment_worker, w) for w in workers]
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            results.append(r)
            m_tag = f" metric={r.get('metric_value')}" if r.get("metric_value") is not None else ""
            print(f"  -> {r['id']:24s} [{r['harness']} x {r['model']}] status={r['status']}{m_tag} ({r.get('duration_sec',0)}s)")

    tracker.set_run_status("done")
    winner_id = tracker.manifest.get("winner_id")
    passed_cnt = sum(1 for r in results if r.get("status") in ("passed", "ok"))
    if winner_id:
        tracker.post_event(
            "coordinator",
            "【实验收官】",
            f"全部 **{len(results)}** 路并行实验完成（**{passed_cnt}** 路通过），当前推荐赢家为 **{winner_id}**，可在 Diff 页对比后一键合并。",
            level="breakthrough",
        )
    else:
        tracker.post_event("coordinator", "【实验收官】", f"全部 **{len(results)}** 路实验结束，暂无通过验收的分支，请查看失败日志定位问题。", level="risk")

    if live_srv:
        live_srv.shutdown()

    print(f"\n[crazy-swarm] Mode B 并行实验完成 ({passed_cnt}/{len(results)} 通过)")
    print(f"  Run ID  : {run_id}")
    print(f"  推荐赢家: {winner_id or '<无>'}")
    print(f"  监管看板: {run_dir / 'dashboard.html'}")
    if winner_id:
        print(f"  合并命令: python {Path(__file__)} merge --run-id {run_id} --worker {winner_id}")
    return 0 if passed_cnt else 2


def cmd_merge(args: argparse.Namespace) -> int:
    run_dir = RUNS_DIR / args.run_id
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    repo = Path(manifest["repo"])
    worker = next((w for w in manifest["workers"] if w["id"] == args.worker), None)
    if not worker:
        print(f"ERROR: Worker '{args.worker}' not found in run '{args.run_id}'", file=sys.stderr)
        return 1

    branch = worker["branch"]
    st = run_git(repo, ["status", "--porcelain"], check=True).stdout.strip()
    if st and not args.allow_dirty:
        print("ERROR: Target repository has uncommitted changes. Commit/stash first or pass --allow-dirty.", file=sys.stderr)
        return 1

    if args.strategy == "squash":
        run_git(repo, ["merge", "--squash", branch], check=True)
        run_git(repo, ["commit", "-m", f"merge(crazy-swarm): adopt winning experiment {args.worker} ({args.run_id})"], check=True)
    else:
        run_git(repo, ["merge", "--no-ff", branch, "-m", f"merge(crazy-swarm): adopt winning experiment {args.worker} ({args.run_id})"], check=True)

    tracker = RunTracker(run_dir, manifest)
    tracker.post_event("coordinator", "【已合并主干】", f"已将赢家分支 **{args.worker}**（`{branch}`）正式合并回主仓库。", level="breakthrough")
    print(f"[crazy-swarm] 已成功合并赢家分支 {branch} 到 {repo}")
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    run_dir = RUNS_DIR / args.run_id
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    repo = Path(manifest["repo"])
    removed = 0
    for w in manifest.get("workers", []):
        wt = Path(w.get("worktree_path", ""))
        if wt and wt.exists():
            run_git(repo, ["worktree", "remove", "--force", str(wt)], check=False)
            shutil.rmtree(wt, ignore_errors=True)
            removed += 1
        if args.delete_branches and w.get("branch") and w.get("id") != args.keep_winner:
            run_git(repo, ["branch", "-D", w["branch"]], check=False)
    run_git(repo, ["worktree", "prune"], check=False)
    wt_root = WORKTREES_DIR / args.run_id
    if wt_root.exists():
        shutil.rmtree(wt_root, ignore_errors=True)
    print(f"[crazy-swarm] 已清理 {removed} 个临时 worktree（run_id={args.run_id}）。")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    if args.run_id == "latest":
        runs = sorted([p for p in RUNS_DIR.iterdir() if p.is_dir() and (p / "manifest.json").exists()], key=lambda p: p.stat().st_mtime, reverse=True)
        if not runs:
            print(f"ERROR: No runs found under {RUNS_DIR}", file=sys.stderr)
            return 1
        run_dir = runs[0]
    else:
        run_dir = RUNS_DIR / args.run_id
    if not run_dir.exists():
        print(f"ERROR: Run dir not found: {run_dir}", file=sys.stderr)
        return 1
    start_live_server(run_dir, port=args.port, background=False)
    return 0


def cmd_inject(args: argparse.Namespace) -> int:
    """Inject an external / host-subagent proposal (e.g., Antigravity Gemini 4 Neon/Carbon) into an existing Mode A run."""
    run_dir = RUNS_DIR / args.run_id
    manifest_p = run_dir / "manifest.json"
    if not manifest_p.exists():
        print(f"ERROR: manifest.json not found in {run_dir}", file=sys.stderr)
        return 1

    body = Path(args.file).read_text(encoding="utf-8", errors="replace").strip() if args.file else (args.content or "").strip()
    if not body:
        print("ERROR: Provide --file or --content with non-empty proposal text", file=sys.stderr)
        return 1

    workers_dir = run_dir / "workers"
    workers_dir.mkdir(parents=True, exist_ok=True)
    out_p = workers_dir / f"{args.id}.md"
    out_p.write_text(body, encoding="utf-8")

    manifest = json.loads(manifest_p.read_text(encoding="utf-8-sig"))
    new_entry = {
        "id": args.id,
        "harness": args.harness,
        "provider": args.provider,
        "model": args.model,
        "role": args.role or f"Host Ideator ({args.model})",
        "phase": "ok",
        "status": "ok",
        "exit_code": 0,
        "duration_sec": args.duration_sec,
        "output_path": str(out_p),
        "stderr_path": "",
        "summary": summarize_first_line(body),
        "error": "",
    }
    workers = [w for w in manifest.get("workers", []) if w.get("id") != args.id]
    workers.append(new_entry)
    manifest["workers"] = workers

    # Rebuild board_public.md, board_blind.md, blind_map.json
    prompt_text = (run_dir / "prompt.md").read_text(encoding="utf-8") if (run_dir / "prompt.md").exists() else ""
    ok_results = [w for w in workers if w.get("status") == "ok" and w.get("output_path") and Path(w["output_path"]).exists()]
    shuffled = list(ok_results)
    random.Random(f"{args.run_id}:{len(ok_results)}").shuffle(shuffled)

    blind_map: dict[str, dict[str, Any]] = {}
    blind_lines = [f"# Anonymized Proposals (Run `{args.run_id}`)", ""]
    for idx, r in enumerate(shuffled):
        label = f"Proposal {chr(ord('A') + idx)}"
        btxt = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip()
        blind_map[label] = {k: r.get(k, "") for k in ("id", "harness", "provider", "model", "role", "duration_sec")}
        blind_lines += [f"## {label}", "", btxt, "", "---", ""]

    public_lines = [f"# Crazy Swarm Mode-A Board (Run `{args.run_id}`)", "", "## Original Prompt", prompt_text, ""]
    for r in workers:
        op = Path(r["output_path"]) if r.get("output_path") else None
        btxt = op.read_text(encoding="utf-8", errors="replace").strip() if (op and op.exists()) else f"_FAILED ({r.get('status')}): {r.get('error', '')}_"
        public_lines += [f"## {r['id']} (`{r['harness']}` x `{r.get('provider','')}/{r['model']}`)", "", btxt, "", "---", ""]

    (run_dir / "board_public.md").write_text("\n".join(public_lines), encoding="utf-8")
    (run_dir / "board_blind.md").write_text("\n".join(blind_lines), encoding="utf-8")
    (run_dir / "blind_map.json").write_text(json.dumps(blind_map, ensure_ascii=False, indent=2), encoding="utf-8")

    tracker = RunTracker(run_dir, manifest)
    tracker.post_event(
        args.id,
        "【并入看板】",
        f"**{args.id}**（`{args.harness} × {args.model}`）提案已并入匿名盲审板与监管看板：{new_entry['summary']}",
        level="progress",
    )
    print(f"[crazy-swarm] 已并入 {args.id} ({args.harness} x {args.model}) 到 run_id={args.run_id}，盲审板与看板已刷新。")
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
            futs.append(pool.submit(execute_worker_core, w, pinfo, p, out_dir, out_dir, 90, False, False))
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            results.append(r)
            preview = Path(r["output_path"]).read_text(encoding="utf-8", errors="replace").strip()[:80].replace("\n", " ") if Path(r["output_path"]).exists() else ""
            print(f"  -> {r['id']:22s} | {r['harness']:10s} x {r['provider']}/{r['model']:24s} | {r['status']:7s} | {r['duration_sec']:>5.2f}s | {preview or r['error'][:80]}")
    ok = sum(1 for r in results if r["status"] == "ok")
    print(f"\nSmoke test finished: {ok}/{len(results)} passed. Logs in {out_dir}")
    return 0 if ok == len(results) else 2


# ---------------------------------------------------------------------------
# Argument Parser
# ---------------------------------------------------------------------------

def add_selection_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--roster", default="default", help="Preset roster name from rosters.json")
    p.add_argument("--workers", nargs="+", help="Custom specs: [id=]harness:[provider/]model")
    p.add_argument("--harnesses", nargs="+", help="Matrix mode: harnesses to cross with --models")
    p.add_argument("--models", nargs="+", help="Matrix mode: provider/model entries to cross with --harnesses")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="crazy_swarm", description="Crazy Swarm v2: heterogeneous Model x Harness orchestrator (Mode A + Mode B)")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize providers.json & rosters.json in CRAZY_SWARM_HOME")
    p_init.add_argument("--home", default=None)
    p_init.add_argument("--force", action="store_true")

    sub.add_parser("doctor", help="Check binaries and provider readiness (zero cost)")
    sub.add_parser("list-rosters", help="List configured rosters")

    p_plan = sub.add_parser("plan", help="Dry-run execution plan (zero cost)")
    p_plan.add_argument("--stage", default="diverge", choices=["diverge", "critique", "experiment"])
    add_selection_args(p_plan)
    p_plan.add_argument("--context-dir", default=None)

    p_div = sub.add_parser("diverge", help="Mode A Stage 1: concurrent read-only ideation / RFC design")
    p_div.add_argument("--prompt", default=None)
    p_div.add_argument("--prompt-file", default=None)
    p_div.add_argument("--task-type", default="research", choices=["research", "engineering"])
    p_div.add_argument("--title", default=None)
    add_selection_args(p_div)
    p_div.add_argument("--context-dir", default=None)
    p_div.add_argument("--files", nargs="*", default=[])
    p_div.add_argument("--run-id", default=None)
    p_div.add_argument("--timeout", type=int, default=None)
    p_div.add_argument("--concurrency", type=int, default=None)
    p_div.add_argument("--lang", default="Chinese (with standard English technical terms)")
    p_div.add_argument("--no-tools", action="store_true")
    p_div.add_argument("--live", action="store_true", help="Serve live auto-refresh dashboard during run")
    p_div.add_argument("--port", type=int, default=8765)

    p_crit = sub.add_parser("critique", help="Mode A Stage 2: blind red-team critique")
    p_crit.add_argument("--run-id", required=True)
    p_crit.add_argument("--roster", default=None)
    p_crit.add_argument("--workers", nargs="+")
    p_crit.add_argument("--harnesses", nargs="+")
    p_crit.add_argument("--models", nargs="+")
    p_crit.add_argument("--timeout", type=int, default=None)
    p_crit.add_argument("--lang", default="Chinese (with standard English technical terms)")

    p_exp = sub.add_parser("experiment", aliases=["implement"], help="Mode B: parallel git worktree coding + auto eval + leaderboard")
    p_exp.add_argument("--repo", default=".", help="Target git repository path")
    p_exp.add_argument("--base-ref", default="HEAD", help="Git ref to branch worktrees from")
    p_exp.add_argument("--prompt", default=None)
    p_exp.add_argument("--prompt-file", default=None)
    p_exp.add_argument("--title", default=None)
    add_selection_args(p_exp)
    p_exp.add_argument("--eval-cmd", default=None, help="Mechanical verification/benchmark command run inside each worktree")
    p_exp.add_argument("--metric-regex", default=None, help="Regex with 1 numeric capture group to parse metric from eval output")
    p_exp.add_argument("--metric-name", default="", help="Display label for parsed metric (e.g. AUROC, val_bpb, F1)")
    p_exp.add_argument("--metric-goal", default="max", choices=["max", "min"])
    p_exp.add_argument("--run-id", default=None)
    p_exp.add_argument("--timeout", type=int, default=None)
    p_exp.add_argument("--eval-timeout", type=int, default=180)
    p_exp.add_argument("--concurrency", type=int, default=None)
    p_exp.add_argument("--lang", default="Chinese (with standard English technical terms)")
    p_exp.add_argument("--live", action="store_true", help="Serve live auto-refresh dashboard while running")
    p_exp.add_argument("--port", type=int, default=8765)

    p_merge = sub.add_parser("merge", help="Mode B: merge winning experiment branch back into target repo")
    p_merge.add_argument("--run-id", required=True)
    p_merge.add_argument("--worker", required=True)
    p_merge.add_argument("--strategy", default="merge", choices=["merge", "squash"])
    p_merge.add_argument("--allow-dirty", action="store_true")

    p_clean = sub.add_parser("cleanup", help="Mode B: remove temporary worktrees for a run")
    p_clean.add_argument("--run-id", required=True)
    p_clean.add_argument("--keep-winner", default=None)
    p_clean.add_argument("--delete-branches", action="store_true")

    p_serve = sub.add_parser("serve", help="Start live dynamic web dashboard server for a run")
    p_serve.add_argument("--run-id", default="latest")
    p_serve.add_argument("--port", type=int, default=8765)

    p_inject = sub.add_parser("inject", help="Inject an external/host subagent proposal (e.g. Gemini 4 Neon/Carbon) into a run")
    p_inject.add_argument("--run-id", required=True)
    p_inject.add_argument("--id", required=True)
    p_inject.add_argument("--harness", default="antigravity")
    p_inject.add_argument("--provider", default="native")
    p_inject.add_argument("--model", required=True)
    p_inject.add_argument("--role", default="")
    p_inject.add_argument("--file", default=None)
    p_inject.add_argument("--content", default=None)
    p_inject.add_argument("--duration-sec", type=float, default=0.0)

    p_smoke = sub.add_parser("smoke-test", help="Minimal 1-line end-to-end test across CLI harnesses")
    add_selection_args(p_smoke)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    cmd = "experiment" if args.command == "implement" else args.command
    return {
        "init": cmd_init,
        "doctor": cmd_doctor,
        "list-rosters": cmd_list_rosters,
        "plan": cmd_plan,
        "diverge": cmd_diverge,
        "critique": cmd_critique,
        "experiment": cmd_experiment,
        "merge": cmd_merge,
        "cleanup": cmd_cleanup,
        "serve": cmd_serve,
        "inject": cmd_inject,
        "smoke-test": cmd_smoke_test,
    }[cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
