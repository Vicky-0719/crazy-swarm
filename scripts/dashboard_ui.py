#!/usr/bin/env python3
"""
Crazy Swarm v2 — Dynamic Live & Static Dashboard Renderer.

Features:
  - Swarm-parity 4-tab layout: Overview (Signals & Leaderboard), Members, Board (Human-facing feed), Diff / Proposals
  - Personalized human-supervision UX:
      * Clean Chinese default UI with instant ZH / EN switcher
      * Bold high-contrast highlighting for key progress signals & breakthroughs
      * Internal agent file paths & raw logs hidden by default behind expandable technical drawers
  - Works in BOTH:
      * Live HTTP server mode (auto-polls /api/state every 2s while workers are running)
      * Offline static snapshot mode (embedded JSON, double-click dashboard.html anytime)
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any


def build_state_payload(run_dir: Path) -> dict[str, Any]:
    manifest_p = run_dir / "manifest.json"
    manifest = json.loads(manifest_p.read_text(encoding="utf-8-sig")) if manifest_p.exists() else {}
    blind_map = json.loads((run_dir / "blind_map.json").read_text(encoding="utf-8-sig")) if (run_dir / "blind_map.json").exists() else {}
    prompt_text = (run_dir / "prompt.md").read_text(encoding="utf-8") if (run_dir / "prompt.md").exists() else ""
    critique_md = (run_dir / "critique_board.md").read_text(encoding="utf-8") if (run_dir / "critique_board.md").exists() else ""

    events: list[dict[str, Any]] = []
    board_jsonl = run_dir / "board.jsonl"
    if board_jsonl.exists():
        for line in board_jsonl.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except Exception:
                continue

    id_to_label = {v["id"]: k for k, v in blind_map.items()}
    workers_out = []
    for w in manifest.get("workers", []):
        out_p = Path(w["output_path"]) if w.get("output_path") else None
        body = out_p.read_text(encoding="utf-8", errors="replace").strip() if (out_p and out_p.exists()) else ""
        diff_p = Path(w["diff_path"]) if w.get("diff_path") else None
        diff_text = diff_p.read_text(encoding="utf-8", errors="replace") if (diff_p and diff_p.exists()) else ""
        eval_log_p = Path(w["eval_log_path"]) if w.get("eval_log_path") else None
        eval_log = eval_log_p.read_text(encoding="utf-8", errors="replace")[-4000:] if (eval_log_p and eval_log_p.exists()) else ""

        workers_out.append(
            {
                "id": w.get("id", ""),
                "blind_label": id_to_label.get(w.get("id", ""), w.get("id", "")),
                "harness": w.get("harness", ""),
                "provider": w.get("provider", ""),
                "model": w.get("model", ""),
                "role": w.get("role", ""),
                "phase": w.get("phase", w.get("status", "queued")),
                "status": w.get("status", "queued"),
                "duration_sec": w.get("duration_sec", 0.0),
                "summary": w.get("summary", ""),
                "error": w.get("error", ""),
                "body": body,
                # Mode B fields
                "branch": w.get("branch", ""),
                "changed_files": w.get("changed_files", []),
                "diff_stat": w.get("diff_stat", ""),
                "diff_text": diff_text[:30000],
                "eval_passed": w.get("eval_passed"),
                "eval_exit_code": w.get("eval_exit_code"),
                "eval_duration_sec": w.get("eval_duration_sec"),
                "metric_value": w.get("metric_value"),
                "eval_log": eval_log,
                # Internal paths (hidden behind technical drawer in UI)
                "internal_paths": {
                    "worktree": w.get("worktree_path", ""),
                    "output": w.get("output_path", ""),
                    "stderr": w.get("stderr_path", ""),
                    "diff": w.get("diff_path", ""),
                },
            }
        )

    return {
        "run_id": manifest.get("run_id", run_dir.name),
        "mode": manifest.get("mode", "mode_a"),
        "task_type": manifest.get("task_type", "research"),
        "title": manifest.get("title", ""),
        "status": manifest.get("status", "running"),
        "created_at": manifest.get("created_at", ""),
        "updated_at": manifest.get("updated_at", ""),
        "eval_cmd": manifest.get("eval_cmd", ""),
        "metric_name": manifest.get("metric_name", ""),
        "metric_goal": manifest.get("metric_goal", "max"),
        "winner_id": manifest.get("winner_id", ""),
        "prompt": prompt_text,
        "workers": workers_out,
        "events": events,
        "critique": critique_md,
    }


def render_dashboard_html(run_dir: Path, live_mode: bool = False) -> str:
    state = build_state_payload(run_dir)
    data_json = json.dumps(state, ensure_ascii=False).replace("</", "<\\/")
    live_flag = "true" if live_mode else "false"
    title_esc = html.escape(str(state.get("title") or state.get("run_id") or "Crazy Swarm"))

    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Crazy Swarm 监管看板 — {title_esc}</title>
<style>
  :root {{
    --bg: #f6f7f9;
    --surface: #ffffff;
    --surface-2: #f0f2f5;
    --border: #dfe3ea;
    --ink: #111827;
    --ink-strong: #000000;
    --muted: #5b6475;
    --accent: #1d4ed8;
    --accent-soft: #eff6ff;
    --ok: #047857;
    --ok-soft: #ecfdf5;
    --warn: #b45309;
    --warn-soft: #fffbeb;
    --err: #b91c1c;
    --err-soft: #fef2f2;
    --gold: #92400e;
    --gold-soft: #fef3c7;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.6;
  }}
  header {{
    position: sticky; top: 0; z-index: 20;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 14px 24px;
    display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  }}
  .brand {{ display: flex; flex-direction: column; gap: 2px; }}
  .brand h1 {{ margin: 0; font-size: 18px; font-weight: 800; color: var(--ink-strong); display: flex; align-items: center; gap: 10px; }}
  .meta-line {{ font-size: 12.5px; color: var(--muted); }}
  .pill {{
    display: inline-flex; align-items: center; gap: 5px;
    font-size: 12px; font-weight: 700; padding: 2px 10px; border-radius: 999px;
  }}
  .pill.live {{ background: var(--ok-soft); color: var(--ok); }}
  .pill.running {{ background: var(--accent-soft); color: var(--accent); }}
  .pill.done {{ background: var(--ok-soft); color: var(--ok); }}
  .pill.error {{ background: var(--err-soft); color: var(--err); }}
  .pill.warn {{ background: var(--warn-soft); color: var(--warn); }}
  .pill.winner {{ background: var(--gold-soft); color: var(--gold); border: 1px solid #f59e0b; }}
  .dot {{ width: 7px; height: 7px; border-radius: 50%; background: currentColor; animation: pulse 1.4s infinite; }}
  @keyframes pulse {{ 0%,100% {{ opacity: 1; }} 50% {{ opacity: .35; }} }}

  .toolbar {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
  .btn {{
    background: var(--surface); color: var(--ink); border: 1px solid var(--border);
    padding: 6px 12px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer;
  }}
  .btn:hover {{ border-color: var(--accent); color: var(--accent); }}
  .btn.active {{ background: var(--ink-strong); color: #fff; border-color: var(--ink-strong); }}

  nav.tabs {{
    background: var(--surface); border-bottom: 1px solid var(--border);
    padding: 0 24px; display: flex; gap: 4px; overflow-x: auto;
  }}
  .tab {{
    padding: 11px 16px; border: none; background: transparent; cursor: pointer;
    font-size: 14px; font-weight: 600; color: var(--muted); border-bottom: 2.5px solid transparent;
  }}
  .tab.active {{ color: var(--ink-strong); border-bottom-color: var(--ink-strong); font-weight: 800; }}

  main {{ max-width: 1400px; margin: 0 auto; padding: 20px 24px 48px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-bottom: 18px; }}
  .kpi {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px;
  }}
  .kpi-label {{ font-size: 12px; color: var(--muted); font-weight: 600; }}
  .kpi-val {{ font-size: 22px; font-weight: 800; color: var(--ink-strong); margin-top: 4px; }}
  .kpi-sub {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}

  .progress-wrap {{ background: var(--surface-2); height: 8px; border-radius: 99px; overflow: hidden; margin-top: 8px; }}
  .progress-bar {{ height: 100%; background: var(--ink-strong); transition: width .35s ease; }}

  .panel {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 16px 20px; margin-bottom: 18px;
  }}
  .panel h2 {{ margin: 0 0 12px; font-size: 15.5px; font-weight: 800; color: var(--ink-strong); }}

  /* Breakthrough & Signal callouts — strictly bold dark emphasis for human supervision */
  .signal-list {{ display: flex; flex-direction: column; gap: 10px; }}
  .signal-item {{
    border-left: 4px solid var(--ink-strong);
    background: var(--surface-2);
    border-radius: 0 8px 8px 0;
    padding: 10px 14px;
    font-size: 13.5px;
  }}
  .signal-item.breakthrough {{ border-left-color: #d97706; background: #fffbeb; }}
  .signal-item.risk {{ border-left-color: #dc2626; background: #fef2f2; }}
  .signal-item.progress {{ border-left-color: #047857; background: #ecfdf5; }}
  .signal-tag {{ font-weight: 900; color: var(--ink-strong); margin-right: 6px; }}
  .signal-time {{ font-size: 11.5px; color: var(--muted); margin-left: 8px; }}
  .sig-strong {{ font-weight: 800; color: var(--ink-strong); }}

  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); }}
  th {{ font-size: 12px; color: var(--muted); font-weight: 700; background: var(--surface-2); }}
  tr.winner-row {{ background: #fffbeb; }}
  code {{ background: var(--surface-2); padding: 1px 6px; border-radius: 5px; font-size: 12.5px; font-family: ui-monospace, Consolas, monospace; }}

  .member-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; }}
  .card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 15px 17px; display: flex; flex-direction: column; gap: 8px;
  }}
  .card.winner-card {{ border: 2px solid #d97706; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }}
  .card-title {{ font-size: 15px; font-weight: 800; color: var(--ink-strong); }}
  .card-sub {{ font-size: 12.5px; color: var(--muted); }}
  .card-body {{
    white-space: pre-wrap; font-size: 13.5px; max-height: 460px; overflow-y: auto;
    background: var(--surface-2); border-radius: 8px; padding: 12px;
  }}

  details.tech-drawer {{
    margin-top: 6px; border-top: 1px dashed var(--border); padding-top: 8px; font-size: 12px; color: var(--muted);
  }}
  details.tech-drawer summary {{ cursor: pointer; font-weight: 600; user-select: none; }}
  details.tech-drawer pre {{
    background: #111827; color: #e5e7eb; padding: 10px; border-radius: 8px; overflow-x: auto; font-size: 11.5px; max-height: 220px;
  }}

  .diff-controls {{ display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }}
  .diff-controls select {{ padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border); font-size: 13px; background: var(--surface); }}
  .diff-split {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 14px; }}
  .diff-view {{
    font-family: ui-monospace, Consolas, monospace; font-size: 12px; line-height: 1.5;
    background: #0f172a; color: #e2e8f0; border-radius: 10px; padding: 12px;
    overflow: auto; max-height: 620px; white-space: pre;
  }}
  .diff-add {{ color: #4ade80; background: rgba(74, 222, 128, .10); display: block; }}
  .diff-del {{ color: #f87171; background: rgba(248, 113, 113, .10); display: block; }}
  .diff-hunk {{ color: #60a5fa; font-weight: 700; display: block; }}
  .merge-box {{
    background: #111827; color: #f9fafb; border-radius: 10px; padding: 12px 16px;
    font-family: ui-monospace, Consolas, monospace; font-size: 12.5px;
    display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap;
  }}
  .hidden {{ display: none !important; }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>
      <span id="hdr-title">Crazy Swarm 监管看板</span>
      <span id="hdr-status" class="pill running">加载中</span>
      <span id="hdr-live" class="pill live hidden"><span class="dot"></span><span data-i18n="live">实时同步中</span></span>
    </h1>
    <div class="meta-line" id="hdr-meta"></div>
  </div>
  <div class="toolbar">
    <button id="btn-blind" class="btn hidden" onclick="toggleBlind()"></button>
    <button id="btn-lang" class="btn" onclick="toggleLang()">EN</button>
    <button id="btn-refresh" class="btn hidden" onclick="pollState(true)" data-i18n="refresh">立即刷新</button>
  </div>
</header>

<nav class="tabs">
  <button class="tab active" data-tab="overview" onclick="setTab('overview')" data-i18n="tab_overview">总览与突破信号</button>
  <button class="tab" data-tab="members" onclick="setTab('members')" data-i18n="tab_members">成员状态</button>
  <button class="tab" data-tab="board" onclick="setTab('board')" data-i18n="tab_board">动态进展板</button>
  <button class="tab" data-tab="diff" onclick="setTab('diff')" id="tab-diff-label">Diff 与方案对比</button>
</nav>

<main>
  <!-- TAB 1: OVERVIEW -->
  <section id="sec-overview">
    <div class="kpi-grid" id="kpi-grid"></div>
    <div class="panel">
      <h2 data-i18n="signals_title">关键进度信号与重大突破</h2>
      <div class="signal-list" id="signals-list"></div>
    </div>
    <div class="panel">
      <h2 id="lb-title">并发实验 / 方案总表</h2>
      <div style="overflow-x:auto"><table id="lb-table"></table></div>
      <div id="winner-merge-wrap" class="hidden" style="margin-top:14px"></div>
    </div>
    <div class="panel">
      <h2 data-i18n="goal_title">任务目标（Prompt）</h2>
      <div id="prompt-box" style="white-space:pre-wrap;font-size:13.5px;"></div>
    </div>
  </section>

  <!-- TAB 2: MEMBERS -->
  <section id="sec-members" class="hidden">
    <div class="member-grid" id="member-grid"></div>
  </section>

  <!-- TAB 3: BOARD -->
  <section id="sec-board" class="hidden">
    <div class="panel">
      <h2 data-i18n="board_title">动态进展板（仅呈现面向人工监管的关键里程碑，隐藏内部路径噪音）</h2>
      <div class="signal-list" id="board-feed"></div>
    </div>
  </section>

  <!-- TAB 4: DIFF / PROPOSALS -->
  <section id="sec-diff" class="hidden">
    <div id="diff-mode-b" class="hidden">
      <div class="panel">
        <div class="diff-controls">
          <strong data-i18n="compare_left">左侧对比分支：</strong>
          <select id="sel-left" onchange="renderDiffCompare()"></select>
          <strong data-i18n="compare_right">右侧对比分支：</strong>
          <select id="sel-right" onchange="renderDiffCompare()"></select>
        </div>
        <div class="diff-split" id="diff-split"></div>
      </div>
    </div>
    <div id="diff-mode-a" class="hidden">
      <div class="member-grid" id="proposal-grid"></div>
      <div id="critique-panel" class="panel hidden" style="margin-top:18px">
        <h2 data-i18n="critique_title">第二阶段：匿名红队评审</h2>
        <div id="critique-body" style="white-space:pre-wrap;font-size:13.5px;"></div>
      </div>
    </div>
  </section>
</main>

<script>
const LIVE_MODE = {live_flag};
let STATE = {data_json};
let LANG = "zh";
let CURRENT_TAB = "overview";
let BLIND = (STATE.mode === "mode_a");

const I18N = {{
  zh: {{
    live: "实时同步中", refresh: "立即刷新",
    tab_overview: "总览与突破信号", tab_members: "成员状态", tab_board: "动态进展板",
    tab_diff_b: "Diff 与评测对比", tab_diff_a: "提案与盲审对比",
    signals_title: "关键进度信号与重大突破",
    board_title: "动态进展板（面向人工监管，自动隐藏内部路径噪音）",
    goal_title: "任务目标（Prompt）",
    compare_left: "左侧候选分支：", compare_right: "右侧候选分支：",
    critique_title: "第二阶段：匿名红队评审",
    blind_on: "当前：匿名盲审（点击揭盲）", blind_off: "当前：已揭盲（点击隐藏身份）",
    kpi_progress: "总体完成度", kpi_winner: "当前领先赢家", kpi_active: "并发队列状态", kpi_metric: "核心验收指标",
    tech_drawer: "展开 Agent 内部技术详情（工作树路径 / 原始日志）",
    copy_merge: "复制合并命令", copied: "已复制",
    no_signals: "暂未产生里程碑信号，等待 Worker 回报进度...",
    status_map: {{
      queued: "排队中", setup_worktree: "建工作树", coding: "改代码中",
      running: "思考生成中", evaluating: "跑评测中", ok: "已完成",
      passed: "验收通过", eval_failed: "评测未过", error: "执行异常", timeout: "超时中断", done: "全部完成"
    }}
  }},
  en: {{
    live: "Live Sync", refresh: "Refresh",
    tab_overview: "Overview & Signals", tab_members: "Members", tab_board: "Live Board",
    tab_diff_b: "Diff & Eval Compare", tab_diff_a: "Proposals & Blind Review",
    signals_title: "Key Progress Signals & Breakthroughs",
    board_title: "Live Board (Human-supervision feed; internal paths tucked away)",
    goal_title: "Mission Prompt",
    compare_left: "Left Branch:", compare_right: "Right Branch:",
    critique_title: "Stage 2: Blind Red-Team Critique",
    blind_on: "Blind Mode (Click to Unblind)", blind_off: "Unblinded (Click to Hide Identities)",
    kpi_progress: "Overall Progress", kpi_winner: "Leading Winner", kpi_active: "Worker Fleet", kpi_metric: "Evaluation Metric",
    tech_drawer: "Expand internal agent details (paths / raw logs)",
    copy_merge: "Copy Merge Command", copied: "Copied",
    no_signals: "Waiting for milestone signals from workers...",
    status_map: {{
      queued: "Queued", setup_worktree: "Worktree", coding: "Coding",
      running: "Running", evaluating: "Evaluating", ok: "Done",
      passed: "Passed", eval_failed: "Eval Failed", error: "Error", timeout: "Timeout", done: "Completed"
    }}
  }}
}};

function t(k) {{ return (I18N[LANG] && I18N[LANG][k]) || k; }}
function stLabel(s) {{ return (I18N[LANG].status_map[s]) || s; }}
function esc(s) {{ return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }}
function renderInlineBold(text) {{
  return esc(text).replace(/\\*\\*(.+?)\\*\\*/g, '<strong class="sig-strong">$1</strong>');
}}

function setTab(tab) {{
  CURRENT_TAB = tab;
  document.querySelectorAll(".tab").forEach(el => el.classList.toggle("active", el.dataset.tab === tab));
  ["overview","members","board","diff"].forEach(id => {{
    document.getElementById("sec-" + id).classList.toggle("hidden", id !== tab);
  }});
}}

function toggleLang() {{
  LANG = LANG === "zh" ? "en" : "zh";
  document.getElementById("btn-lang").textContent = LANG === "zh" ? "EN" : "中文";
  renderAll();
}}

function toggleBlind() {{
  BLIND = !BLIND;
  renderAll();
}}

function pillClass(st) {{
  if (["ok","passed","done"].includes(st)) return "done";
  if (["error","timeout","eval_failed"].includes(st)) return "error";
  if (["evaluating","setup_worktree"].includes(st)) return "warn";
  return "running";
}}

function renderDiffLines(text) {{
  if (!text) return '<span style="color:#94a3b8">（无代码变更 / No diff）</span>';
  return text.split("\\n").map(ln => {{
    const e = esc(ln);
    if (ln.startsWith("+") && !ln.startsWith("+++")) return `<span class="diff-add">${{e}}</span>`;
    if (ln.startsWith("-") && !ln.startsWith("---")) return `<span class="diff-del">${{e}}</span>`;
    if (ln.startsWith("@@") || ln.startsWith("diff --git")) return `<span class="diff-hunk">${{e}}</span>`;
    return e + "\\n";
  }}).join("");
}}

function rankWorkers(workers) {{
  const goal = STATE.metric_goal || "max";
  return [...workers].sort((a, b) => {{
    const pa = (a.status === "passed" || a.status === "ok") ? 1 : 0;
    const pb = (b.status === "passed" || b.status === "ok") ? 1 : 0;
    if (pa !== pb) return pb - pa;
    const ma = (typeof a.metric_value === "number") ? a.metric_value : null;
    const mb = (typeof b.metric_value === "number") ? b.metric_value : null;
    if (ma !== null && mb !== null && ma !== mb) return goal === "min" ? (ma - mb) : (mb - ma);
    if (ma !== null) return -1;
    if (mb !== null) return 1;
    return (a.duration_sec || 9999) - (b.duration_sec || 9999);
  }});
}}

function renderAll() {{
  document.querySelectorAll("[data-i18n]").forEach(el => {{
    el.textContent = t(el.dataset.i18n);
  }});
  const isModeB = STATE.mode === "mode_b";
  document.getElementById("tab-diff-label").textContent = isModeB ? t("tab_diff_b") : t("tab_diff_a");

  // Header
  document.getElementById("hdr-title").textContent = STATE.title || `Crazy Swarm (${{STATE.run_id}})`;
  const hst = document.getElementById("hdr-status");
  hst.textContent = stLabel(STATE.status);
  hst.className = "pill " + pillClass(STATE.status);
  document.getElementById("hdr-live").classList.toggle("hidden", !LIVE_MODE);
  document.getElementById("btn-refresh").classList.toggle("hidden", !LIVE_MODE);
  const modeText = isModeB ? "Mode B · 并行改代码 + 自动评测" : `Mode A · 异构发散与盲审 (${{STATE.task_type || "research"}})`;
  document.getElementById("hdr-meta").textContent = `${{modeText}}  |  Run: ${{STATE.run_id}}  |  更新: ${{STATE.updated_at || STATE.created_at}}`;

  const btnBlind = document.getElementById("btn-blind");
  btnBlind.classList.toggle("hidden", isModeB);
  btnBlind.textContent = BLIND ? t("blind_on") : t("blind_off");
  btnBlind.classList.toggle("active", BLIND);

  // KPIs
  const ws = STATE.workers || [];
  const total = ws.length || 1;
  const doneCnt = ws.filter(w => ["ok","passed","eval_failed","error","timeout"].includes(w.status)).length;
  const passCnt = ws.filter(w => ["ok","passed"].includes(w.status)).length;
  const activeCnt = ws.filter(w => !["ok","passed","eval_failed","error","timeout","queued"].includes(w.status)).length;
  const pct = Math.round((doneCnt / total) * 100);
  const ranked = rankWorkers(ws);
  const winner = STATE.winner_id ? ws.find(w => w.id === STATE.winner_id) : (ranked[0] && ["ok","passed"].includes(ranked[0].status) ? ranked[0] : null);

  document.getElementById("kpi-grid").innerHTML = `
    <div class="kpi">
      <div class="kpi-label">${{t("kpi_progress")}}</div>
      <div class="kpi-val">${{doneCnt}} / ${{ws.length}} (${{pct}}%)</div>
      <div class="progress-wrap"><div class="progress-bar" style="width:${{pct}}%"></div></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">${{t("kpi_active")}}</div>
      <div class="kpi-val">${{passCnt}} 通过 / ${{activeCnt}} 运行中</div>
      <div class="kpi-sub">异常或未过: ${{doneCnt - passCnt}}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">${{t("kpi_winner")}}</div>
      <div class="kpi-val" style="font-size:16px">${{winner ? (isModeB || !BLIND ? esc(winner.id) : esc(winner.blind_label)) : "尚待决出"}}</div>
      <div class="kpi-sub">${{winner ? esc(winner.harness + " × " + winner.model) : "等待评测结果"}}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">${{t("kpi_metric")}}</div>
      <div class="kpi-val" style="font-size:18px">${{winner && winner.metric_value !== null && winner.metric_value !== undefined ? esc(String(winner.metric_value)) : (STATE.metric_name || (isModeB ? "测试通过率" : "匿名评审"))}}</div>
      <div class="kpi-sub">${{STATE.metric_name ? `${{STATE.metric_name}} (${{STATE.metric_goal === "min" ? "越低越好" : "越高越好"}})` : (STATE.eval_cmd ? "自动验收已启用" : "只读方案阶段")}}</div>
    </div>
  `;

  // Signals & Breakthroughs (filtered to highlights for overview)
  const evs = STATE.events || [];
  const sigs = evs.filter(e => ["breakthrough","progress","risk"].includes(e.level));
  const sigBox = document.getElementById("signals-list");
  if (!sigs.length) {{
    sigBox.innerHTML = `<div class="meta-line">${{t("no_signals")}}</div>`;
  }} else {{
    sigBox.innerHTML = [...sigs].reverse().slice(0, 12).map(e => `
      <div class="signal-item ${{esc(e.level || 'info')}}">
        <span class="signal-tag">${{esc(e.badge || "【进度】")}}</span>
        <span>${{renderInlineBold(e.message || "")}}</span>
        <span class="signal-time">${{esc(e.time || "")}}</span>
      </div>
    `).join("");
  }}

  // Full board feed (human-readable, no raw paths!)
  const boardFeed = document.getElementById("board-feed");
  if (!evs.length) {{
    boardFeed.innerHTML = `<div class="meta-line">${{t("no_signals")}}</div>`;
  }} else {{
    boardFeed.innerHTML = [...evs].reverse().map(e => `
      <div class="signal-item ${{esc(e.level || 'info')}}">
        <span class="signal-tag">${{esc(e.badge || "【动态】")}}</span>
        <strong>${{esc(e.actor || "coordinator")}}</strong>：
        <span>${{renderInlineBold(e.message || "")}}</span>
        <span class="signal-time">${{esc(e.time || "")}}</span>
      </div>
    `).join("");
  }}

  // Leaderboard table
  document.getElementById("lb-title").textContent = isModeB ? "并发实验排行榜（按验收结果与核心指标排序）" : "并发方案总览";
  let th = isModeB
    ? "<tr><th>排名</th><th>实验成员</th><th>Harness × 模型</th><th>状态</th><th>核心指标</th><th>改动范围</th><th>耗时</th></tr>"
    : "<tr><th>成员 / 匿名编号</th><th>Harness × 模型</th><th>角色视角</th><th>状态</th><th>耗时</th></tr>";
  let rows = ranked.map((w, idx) => {{
    const isWin = winner && w.id === winner.id;
    const winTag = isWin ? ' <span class="pill winner">🏆 领先</span>' : "";
    if (isModeB) {{
      const mVal = (w.metric_value !== null && w.metric_value !== undefined) ? `<strong>${{esc(w.metric_value)}}</strong>` : "—";
      const chg = w.changed_files && w.changed_files.length ? `${{w.changed_files.length}} 个文件` : "无改动";
      return `<tr class="${{isWin ? 'winner-row' : ''}}">
        <td><strong>#${{idx + 1}}</strong></td>
        <td><strong>${{esc(w.id)}}</strong>${{winTag}}</td>
        <td><code>${{esc(w.harness)}}</code> × <code>${{esc(w.model)}}</code></td>
        <td><span class="pill ${{pillClass(w.status)}}">${{stLabel(w.status)}}</span></td>
        <td>${{mVal}}</td>
        <td>${{esc(chg)}}</td>
        <td>${{w.duration_sec || 0}}s</td>
      </tr>`;
    }}
    const nameCell = BLIND ? `<strong>${{esc(w.blind_label)}}</strong>` : `<strong>${{esc(w.id)}}</strong> (${{esc(w.blind_label)}})`;
    const comboCell = BLIND ? "<em>匿名隐藏</em>" : `<code>${{esc(w.harness)}}</code> × <code>${{esc(w.model)}}</code>`;
    return `<tr>
      <td>${{nameCell}}</td>
      <td>${{comboCell}}</td>
      <td>${{BLIND ? "—" : esc(w.role)}}</td>
      <td><span class="pill ${{pillClass(w.status)}}">${{stLabel(w.status)}}</span></td>
      <td>${{w.duration_sec || 0}}s</td>
    </tr>`;
  }}).join("");
  document.getElementById("lb-table").innerHTML = `<thead>${{th}}</thead><tbody>${{rows}}</tbody>`;

  // Winner merge command box (Mode B)
  const mw = document.getElementById("winner-merge-wrap");
  if (isModeB && winner && winner.branch) {{
    const mergeCmd = `python scripts/crazy_swarm.py merge --run-id ${{STATE.run_id}} --worker ${{winner.id}}`;
    mw.classList.remove("hidden");
    mw.innerHTML = `<div class="merge-box">
      <div><strong>🏆 推荐合并赢家分支（${{esc(winner.id)}}）：</strong> <code>${{esc(mergeCmd)}}</code></div>
      <button class="btn" onclick="navigator.clipboard && navigator.clipboard.writeText('${{mergeCmd}}'); this.textContent=t('copied');">${{t("copy_merge")}}</button>
    </div>`;
  }} else {{
    mw.classList.add("hidden");
  }}

  document.getElementById("prompt-box").textContent = STATE.prompt || "";

  // Members cards
  document.getElementById("member-grid").innerHTML = ws.map(w => {{
    const isWin = winner && w.id === winner.id;
    const hideId = !isModeB && BLIND;
    const title = hideId ? w.blind_label : w.id;
    const sub = hideId ? `耗时 ${{w.duration_sec}}s` : `${{w.harness}} × ${{w.provider}}/${{w.model}}  |  ${{w.role || "Worker"}}  |  ${{w.duration_sec}}s`;
    const metricBadge = (w.metric_value !== null && w.metric_value !== undefined)
      ? `<span class="pill done">${{esc(STATE.metric_name || "指标")}}: ${{esc(w.metric_value)}}</span>` : "";
    const diffStatHtml = w.diff_stat ? `<div style="font-size:12.5px;color:var(--muted);white-space:pre-wrap;"><strong>改动统计：</strong>\\n${{esc(w.diff_stat)}}</div>` : "";
    const summaryHtml = w.summary ? `<div style="font-size:13.5px;">${{renderInlineBold(w.summary)}}</div>` : "";
    const errHtml = w.error ? `<div class="signal-item risk"><strong>异常摘要：</strong>${{esc(w.error.slice(0, 300))}}</div>` : "";
    const internalInfo = JSON.stringify(w.internal_paths || {{}}, null, 2);
    return `<div class="card ${{isWin ? 'winner-card' : ''}}">
      <div class="card-head">
        <div>
          <div class="card-title">${{esc(title)}} ${{isWin ? '🏆' : ''}}</div>
          <div class="card-sub">${{esc(sub)}}</div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end;">
          ${{metricBadge}}
          <span class="pill ${{pillClass(w.status)}}">${{stLabel(w.status)}}</span>
        </div>
      </div>
      ${{summaryHtml}}
      ${{diffStatHtml}}
      ${{errHtml}}
      <details class="tech-drawer">
        <summary>${{t("tech_drawer")}}</summary>
        <pre>${{esc(internalInfo)}}${{w.eval_log ? "\\n--- EVAL LOG ---\\n" + esc(w.eval_log) : ""}}</pre>
      </details>
    </div>`;
  }}).join("");

  // Tab 4: Diff (Mode B) or Proposals (Mode A)
  document.getElementById("diff-mode-b").classList.toggle("hidden", !isModeB);
  document.getElementById("diff-mode-a").classList.toggle("hidden", isModeB);

  if (isModeB) {{
    const selL = document.getElementById("sel-left");
    const selR = document.getElementById("sel-right");
    const prevL = selL.value;
    const prevR = selR.value;
    const opts = ranked.map(w => `<option value="${{esc(w.id)}}">${{esc(w.id)}} (${{stLabel(w.status)}}${{w.metric_value !== null && w.metric_value !== undefined ? ', ' + w.metric_value : ''}})</option>`).join("");
    selL.innerHTML = opts;
    selR.innerHTML = opts;
    if (prevL && ranked.some(w => w.id === prevL)) selL.value = prevL;
    if (prevR && ranked.some(w => w.id === prevR)) selR.value = prevR;
    else if (ranked.length > 1) selR.value = ranked[1].id;
    renderDiffCompare();
  }} else {{
    const list = BLIND ? [...ws].sort((a,b) => a.blind_label.localeCompare(b.blind_label)) : ws;
    document.getElementById("proposal-grid").innerHTML = list.map(w => `
      <div class="card">
        <div class="card-head">
          <div class="card-title">${{esc(BLIND ? w.blind_label : (w.id + " (" + w.blind_label + ")"))}}</div>
          <span class="pill ${{pillClass(w.status)}}">${{stLabel(w.status)}}</span>
        </div>
        <div class="card-sub">${{BLIND ? ("耗时 " + w.duration_sec + "s") : esc(w.harness + " × " + w.provider + "/" + w.model)}}</div>
        <div class="card-body">${{esc(w.body || w.error || "（运行中或暂无内容）")}}</div>
      </div>
    `).join("");
    const cp = document.getElementById("critique-panel");
    if (STATE.critique) {{
      cp.classList.remove("hidden");
      document.getElementById("critique-body").textContent = STATE.critique;
    }} else {{
      cp.classList.add("hidden");
    }}
  }}
}}

function renderDiffCompare() {{
  const ws = STATE.workers || [];
  const idL = document.getElementById("sel-left").value;
  const idR = document.getElementById("sel-right").value;
  const pick = [ws.find(w => w.id === idL), ws.find(w => w.id === idR)].filter(Boolean);
  document.getElementById("diff-split").innerHTML = pick.map(w => `
    <div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">${{esc(w.id)}} (<code>${{esc(w.harness)}}</code> × <code>${{esc(w.model)}}</code>)</div>
          <div class="card-sub">分支: ${{esc(w.branch || "—")}}  |  状态: ${{stLabel(w.status)}}  |  耗时: ${{w.duration_sec}}s</div>
        </div>
        ${{w.metric_value !== null && w.metric_value !== undefined ? `<span class="pill done">${{esc(STATE.metric_name || "指标")}}: ${{esc(w.metric_value)}}</span>` : ""}}
      </div>
      <div class="diff-view">${{renderDiffLines(w.diff_text)}}</div>
      <details class="tech-drawer">
        <summary>展开 Agent 总结与评测输出</summary>
        <pre>${{esc((w.body || "") + "\\n\\n--- EVAL ---\\n" + (w.eval_log || ""))}}</pre>
      </details>
    </div>
  `).join("");
}}

async function pollState(manual = false) {{
  if (!LIVE_MODE) return;
  try {{
    const r = await fetch("/api/state?t=" + Date.now());
    if (r.ok) {{
      STATE = await r.json();
      renderAll();
    }}
  }} catch (e) {{
    if (manual) console.error(e);
  }}
}}

renderAll();
if (LIVE_MODE) {{
  setInterval(pollState, 2000);
}}
</script>
</body>
</html>"""
    return page


def write_static_dashboard(run_dir: Path) -> Path:
    out_path = run_dir / "dashboard.html"
    out_path.write_text(render_dashboard_html(run_dir, live_mode=False), encoding="utf-8")
    return out_path
