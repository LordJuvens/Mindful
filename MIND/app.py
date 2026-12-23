"""
app.py — MIND Desktop Application Entry Point.

Starts a FastAPI backend on localhost:7432 (or next available port) and
launches a pywebview window pointing at it. The frontend is embedded inline
as an HTML string returned by GET /.

Architecture:
  app.py
    ├─ FastAPI backend  (wraps existing MIND modules, no modifications to mind/)
    └─ pywebview window (native desktop window, not a browser tab)

The existing CLI (python -m mind.cli.main) is completely unchanged.
"""

from __future__ import annotations

import os
import sys
import socket
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

# ── Base directory: project root when running normally, exe dir when frozen ───
# This MUST happen before any MIND module is imported because mind.core.config
# calls load_dotenv() at module-import time.
if getattr(sys, "frozen", False):
    # Running as a PyInstaller-bundled exe
    _BASE_DIR = os.path.dirname(sys.executable)

    # Redirect stderr → log file so errors are visible when --windowed hides the console.
    # In --windowed mode sys.stderr starts as None; we must guarantee it is a real
    # writable stream before uvicorn (or anything else) tries to call .isatty() on it.
    _log_path = os.path.join(_BASE_DIR, "mind_error.log")
    try:
        _log_file = open(_log_path, "w", buffering=1, encoding="utf-8")
        sys.stderr = _log_file
    except Exception:
        pass
    # Final safety-net: if stderr is still None (log-file open failed, or
    # PyInstaller --windowed swallowed it), replace it with a no-op sink so
    # nothing can crash on sys.stderr.isatty() / sys.stderr.write().
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
else:
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── Pre-load .env from base directory ─────────────────────────────────────────
# dotenv respects already-set env vars (override=False default), so this is safe.
# It must run before "from mind.core.config import ..." below.
from dotenv import load_dotenv as _load_dotenv
_load_dotenv(os.path.join(_BASE_DIR, ".env"))

# ── Point the database at <base_dir>/data/mind.db if not overridden ───────────
if "MIND_DB_PATH" not in os.environ:
    os.environ["MIND_DB_PATH"] = os.path.join(_BASE_DIR, "data", "mind.db")

# ── Ensure project root is on the path ────────────────────────────────────────
_ROOT = _BASE_DIR
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# ── FastAPI + Uvicorn ──────────────────────────────────────────────────────────
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import uvicorn

# ── MIND modules (read-only imports — nothing in mind/ is modified) ────────────
from mind.core.config import get_config
from mind.core.schema import initialise_db, get_connection
from mind.core.identity import (
    get_identity_prompt,
    seed_identity,
    list_identity,
    add_focus,
)
from mind.memory.conflicts import format_conflict_warning
from mind.memory.decay import apply_decay
from mind.memory.extractor import extract
from mind.memory.feeder import feed_file
from mind.memory.gates import admit
from mind.memory.reflect import run_reflection
from mind.memory.store import save_memory, update_association
from mind.memory.suggestions import get_pending_suggestions
from mind.memory.triggers import (
    check_reflection_triggers,
    get_pending_reflection,
    record_reflection_timestamp,
)
from mind.retrieval.retriever import classify_query_type, retrieve


# ── Module-level state ─────────────────────────────────────────────────────────

_config = None
_db_path: str = ""
_session_id: int = 0
_history: list[dict] = []          # last 6 turns (12 messages)
_session_memory_ids: list[int] = []
_new_memories_count: int = 0
_port: int = 7432
_window = None                      # pywebview window reference


# ── Helpers ────────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _open_session(db_path: str) -> int:
    conn = get_connection(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO sessions (started_at) VALUES (?)", (_now_iso(),)
            )
            return cursor.lastrowid
    finally:
        conn.close()


def _close_session(db_path: str, session_id: int, summary: str, memory_count: int) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE sessions SET ended_at=?, summary=?, memory_count=? WHERE id=?",
                (_now_iso(), summary, memory_count, session_id),
            )
    finally:
        conn.close()


def _count_total_memories(db_path: str) -> int:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM memories WHERE status='ACTIVE' AND type != 'IDENTITY'"
        ).fetchone()
        return row[0]
    finally:
        conn.close()


def _format_memories_for_prompt(memories: list[dict]) -> str:
    if not memories:
        return "None yet."
    lines = []
    for m in memories:
        tag = f"[{m['type']}:{m['source']}]"
        lines.append(f"{tag} {m['content']}")
    return "\n".join(lines)


def _generate_session_summary(config, history: list[dict]) -> str:
    if not history:
        return ""
    try:
        from mind.core.local_model import call_reflection_model
        transcript = "\n".join(
            f"{m['role'].upper()}: {m['content']}" for m in history
        )
        return call_reflection_model(
            f"Summarise this session in 2-3 sentences:\n\n{transcript}",
            max_tokens=256,
            temperature=0.3,
        ).strip()
    except Exception:
        return ""


def _call_llm(config, system_prompt: str, history: list[dict]) -> str:
    try:
        from mind.core.local_model import call_reflection_model
        transcript = "\n".join(
            f"{m['role'].upper()}: {m['content']}" for m in history
        )
        return call_reflection_model(
            transcript,
            max_tokens=2048,
            temperature=0.5,
            system=system_prompt,
        )
    except Exception as exc:
        return f"[MIND] Local model error: {exc}"


def _find_free_port(start: int = 7432) -> int:
    """Try ports starting at `start` until one is free."""
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("No free port found in range 7432-7451")


def _do_shutdown():
    """Run decay, save session summary, update session record."""
    global _config, _db_path, _session_id, _history, _new_memories_count
    try:
        decay_stats = apply_decay(_db_path)
        summary = _generate_session_summary(_config, _history)
        _close_session(_db_path, _session_id, summary, _new_memories_count)
    except Exception:
        pass


# ── Lifespan ───────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # startup already done in __main__ block before uvicorn starts
    yield
    # on shutdown
    _do_shutdown()


# ── FastAPI app ────────────────────────────────────────────────────────────────

app = FastAPI(title="MIND", lifespan=lifespan)


# ── Pydantic request bodies ────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str

class FocusRequest(BaseModel):
    content: str

class FeedRequest(BaseModel):
    path: str


# ── Frontend HTML (inline) ─────────────────────────────────────────────────────

FRONTEND_HTML = r"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>MIND</title>
<style>
  :root[data-theme="dark"] {
    --bg:        #0f1117;
    --surface:   #1a1d27;
    --border:    #2a2d3a;
    --text:      #e8eaf0;
    --muted:     #6b7280;
    --accent:    #4f9cf9;
    --warning:   #f59e0b;
    --notice:    #06b6d4;
    --success:   #10b981;
    --user-bg:   #1e2235;
    --mind-bg:   #141720;
    --input-bg:  #1a1d27;
    --overlay-bg:#0f1117ee;
  }
  :root[data-theme="light"] {
    --bg:        #f5f7fa;
    --surface:   #ffffff;
    --border:    #d1d5db;
    --text:      #1f2937;
    --muted:     #6b7280;
    --accent:    #2563eb;
    --warning:   #d97706;
    --notice:    #0891b2;
    --success:   #059669;
    --user-bg:   #e8f0fe;
    --mind-bg:   #f0f4ff;
    --input-bg:  #ffffff;
    --overlay-bg:#f5f7faee;
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }

  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  /* ── Header ─────────────────────────────────────────────────────────────── */
  #header {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 10px 18px;
    display: flex;
    align-items: center;
    gap: 14px;
    flex-shrink: 0;
    user-select: none;
  }
  #header h1 {
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 1.1rem;
    font-weight: 700;
    color: var(--accent);
    letter-spacing: 0.12em;
  }
  .badge {
    background: var(--border);
    color: var(--muted);
    font-size: 0.72rem;
    padding: 2px 8px;
    border-radius: 10px;
    font-family: 'Consolas', 'Courier New', monospace;
  }
  #header-spacer { flex: 1; }
  .icon-btn {
    background: none;
    border: 1px solid var(--border);
    color: var(--muted);
    border-radius: 6px;
    padding: 4px 9px;
    cursor: pointer;
    font-size: 0.85rem;
    transition: color 0.15s, border-color 0.15s;
  }
  .icon-btn:hover { color: var(--text); border-color: var(--accent); }

  /* ── Main layout ─────────────────────────────────────────────────────────── */
  #main {
    display: flex;
    flex: 1;
    overflow: hidden;
  }

  /* ── Conversation panel ──────────────────────────────────────────────────── */
  #conv-wrap {
    flex: 1;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    border-right: 1px solid var(--border);
  }
  #conv {
    flex: 1;
    overflow-y: auto;
    padding: 18px 20px;
    scroll-behavior: smooth;
  }
  #conv::-webkit-scrollbar { width: 6px; }
  #conv::-webkit-scrollbar-track { background: transparent; }
  #conv::-webkit-scrollbar-thumb { background: var(--border); border-radius: 3px; }

  .msg {
    margin-bottom: 14px;
    max-width: 88%;
    animation: fadeIn 0.18s ease;
  }
  @keyframes fadeIn { from { opacity:0; transform:translateY(4px); } to { opacity:1; transform:none; } }

  .msg-user {
    margin-left: auto;
    background: var(--user-bg);
    border-radius: 12px 12px 2px 12px;
    padding: 10px 14px;
  }
  .msg-mind {
    margin-right: auto;
    background: var(--mind-bg);
    border-left: 3px solid var(--accent);
    border-radius: 2px 12px 12px 12px;
    padding: 10px 14px;
  }
  .msg-meta {
    font-size: 0.68rem;
    color: var(--muted);
    margin-bottom: 4px;
    font-family: 'Consolas', 'Courier New', monospace;
  }
  .msg-text {
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 0.88rem;
    line-height: 1.55;
    white-space: pre-wrap;
    word-break: break-word;
  }

  .inline-warning {
    background: #f59e0b18;
    border-left: 3px solid var(--warning);
    border-radius: 4px;
    padding: 8px 12px;
    margin-bottom: 10px;
    font-size: 0.8rem;
    color: var(--warning);
    font-family: 'Consolas', 'Courier New', monospace;
    animation: fadeIn 0.18s ease;
  }
  .inline-notice {
    background: #06b6d418;
    border-left: 3px solid var(--notice);
    border-radius: 4px;
    padding: 8px 12px;
    margin-bottom: 10px;
    font-size: 0.8rem;
    color: var(--notice);
    font-family: 'Consolas', 'Courier New', monospace;
    animation: fadeIn 0.18s ease;
  }
  .inline-info {
    background: #4f9cf918;
    border-left: 3px solid var(--accent);
    border-radius: 4px;
    padding: 10px 14px;
    margin-bottom: 10px;
    font-size: 0.82rem;
    color: var(--text);
    font-family: 'Consolas', 'Courier New', monospace;
    white-space: pre-wrap;
    animation: fadeIn 0.18s ease;
  }
  .inline-success {
    background: #10b98118;
    border-left: 3px solid var(--success);
    border-radius: 4px;
    padding: 8px 12px;
    margin-bottom: 10px;
    font-size: 0.8rem;
    color: var(--success);
    font-family: 'Consolas', 'Courier New', monospace;
    animation: fadeIn 0.18s ease;
  }

  #thinking {
    display: none;
    color: var(--muted);
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 0.82rem;
    padding: 0 20px 10px;
    animation: pulse 1.2s infinite;
  }
  @keyframes pulse { 0%,100%{opacity:0.5} 50%{opacity:1} }

  /* ── Input bar ───────────────────────────────────────────────────────────── */
  #input-bar {
    background: var(--surface);
    border-top: 1px solid var(--border);
    padding: 12px 14px;
    display: flex;
    gap: 8px;
    align-items: flex-end;
    flex-shrink: 0;
  }
  #msg-input {
    flex: 1;
    background: var(--input-bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text);
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 0.88rem;
    padding: 9px 12px;
    resize: none;
    max-height: 120px;
    line-height: 1.4;
    outline: none;
    transition: border-color 0.15s;
  }
  #msg-input:focus { border-color: var(--accent); }
  #msg-input::placeholder { color: var(--muted); }

  .send-btn {
    background: var(--accent);
    border: none;
    border-radius: 8px;
    color: #fff;
    padding: 9px 16px;
    font-size: 0.88rem;
    font-weight: 600;
    cursor: pointer;
    transition: opacity 0.15s;
    white-space: nowrap;
  }
  .send-btn:hover { opacity: 0.85; }
  .send-btn:disabled { opacity: 0.4; cursor: default; }

  /* ── Memory panel ────────────────────────────────────────────────────────── */
  #sidebar {
    width: 240px;
    min-width: 200px;
    display: flex;
    flex-direction: column;
    background: var(--surface);
    overflow: hidden;
    flex-shrink: 0;
  }
  #sidebar-inner {
    flex: 1;
    overflow-y: auto;
    padding: 14px 12px;
  }
  #sidebar-inner::-webkit-scrollbar { width: 4px; }
  #sidebar-inner::-webkit-scrollbar-thumb { background: var(--border); }

  .panel-section { margin-bottom: 16px; }
  .panel-heading {
    font-size: 0.68rem;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 7px;
    padding-bottom: 4px;
    border-bottom: 1px solid var(--border);
  }
  .mem-item {
    display: flex;
    gap: 6px;
    margin-bottom: 5px;
    font-size: 0.75rem;
    line-height: 1.35;
  }
  .mem-badge {
    flex-shrink: 0;
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 0.65rem;
    background: var(--border);
    color: var(--muted);
    border-radius: 3px;
    padding: 1px 4px;
    height: fit-content;
    margin-top: 1px;
  }
  .mem-content { color: var(--text); word-break: break-word; }

  .sidebar-btn {
    display: block;
    width: 100%;
    text-align: left;
    background: var(--border);
    border: none;
    border-radius: 6px;
    color: var(--text);
    padding: 6px 10px;
    font-size: 0.78rem;
    font-family: 'Consolas', 'Courier New', monospace;
    cursor: pointer;
    margin-bottom: 5px;
    transition: background 0.12s;
  }
  .sidebar-btn:hover { background: var(--accent); color: #fff; }

  /* ── Settings overlay ────────────────────────────────────────────────────── */
  #overlay {
    display: none;
    position: fixed;
    inset: 0;
    background: var(--overlay-bg);
    backdrop-filter: blur(4px);
    z-index: 100;
    align-items: center;
    justify-content: center;
  }
  #overlay.open { display: flex; }
  #overlay-box {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 24px 28px;
    min-width: 320px;
    max-width: 420px;
    box-shadow: 0 8px 32px #0006;
  }
  #overlay-box h2 {
    font-size: 1rem;
    margin-bottom: 14px;
    color: var(--accent);
    font-family: 'Consolas', 'Courier New', monospace;
  }
  .info-row {
    display: flex;
    justify-content: space-between;
    font-size: 0.82rem;
    padding: 4px 0;
    border-bottom: 1px solid var(--border);
    color: var(--muted);
  }
  .info-row span:last-child { color: var(--text); font-family: monospace; }
  .overlay-actions { margin-top: 18px; display: flex; gap: 8px; justify-content: flex-end; }
  .danger-btn {
    background: #ef444422;
    border: 1px solid #ef4444;
    color: #ef4444;
    border-radius: 6px;
    padding: 6px 14px;
    font-size: 0.82rem;
    cursor: pointer;
    transition: background 0.15s;
  }
  .danger-btn:hover { background: #ef444433; }
  .close-btn {
    background: var(--border);
    border: none;
    border-radius: 6px;
    color: var(--text);
    padding: 6px 14px;
    font-size: 0.82rem;
    cursor: pointer;
  }
</style>
</head>
<body>

<!-- ── Header ──────────────────────────────────────────────────────────────── -->
<div id="header">
  <h1>MIND</h1>
  <span class="badge" id="badge-session">Session —</span>
  <span class="badge" id="badge-memories">— memories</span>
  <div id="header-spacer"></div>
  <button class="icon-btn" id="theme-toggle" title="Toggle theme">◐</button>
  <button class="icon-btn" id="gear-btn" title="Settings">⚙</button>
</div>

<!-- ── Main ────────────────────────────────────────────────────────────────── -->
<div id="main">

  <!-- Conversation -->
  <div id="conv-wrap">
    <div id="conv"></div>
    <div id="thinking">mind is thinking…</div>
    <div id="input-bar">
      <textarea id="msg-input" rows="1" placeholder="Type a message… (Enter to send, Shift+Enter for newline)"></textarea>
      <button class="send-btn" id="send-btn">Send</button>
    </div>
  </div>

  <!-- Sidebar -->
  <div id="sidebar">
    <div id="sidebar-inner">
      <div class="panel-section">
        <div class="panel-heading">Recent Memories</div>
        <div id="mem-list"><span style="color:var(--muted);font-size:0.75rem">Loading…</span></div>
      </div>
      <div class="panel-section">
        <div class="panel-heading">Focus</div>
        <div id="focus-list"><span style="color:var(--muted);font-size:0.75rem">—</span></div>
      </div>
      <div class="panel-section">
        <div class="panel-heading">Actions</div>
        <button class="sidebar-btn" id="btn-reflect">/reflect</button>
        <button class="sidebar-btn" id="btn-identity">/identity</button>
        <button class="sidebar-btn" id="btn-stats">/stats</button>
        <button class="sidebar-btn" id="btn-feed">/feed file…</button>
      </div>
    </div>
  </div>

</div>

<!-- ── Settings overlay ────────────────────────────────────────────────────── -->
<div id="overlay">
  <div id="overlay-box">
    <h2>⚙ Session Info</h2>
    <div id="overlay-info"></div>
    <div class="overlay-actions">
      <button class="danger-btn" id="shutdown-btn">Shut Down</button>
      <button class="close-btn" id="overlay-close">Close</button>
    </div>
  </div>
</div>

<script>
// ── State ────────────────────────────────────────────────────────────────────
const API = '';   // same origin
let busy = false;

// ── Helpers ──────────────────────────────────────────────────────────────────
function ts() {
  return new Date().toLocaleTimeString('en-GB', {hour:'2-digit', minute:'2-digit'});
}
function escHtml(s) {
  return String(s)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
    .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}
function scrollBottom() {
  const c = document.getElementById('conv');
  c.scrollTop = c.scrollHeight;
}
async function apiFetch(path, opts={}) {
  const res = await fetch(API + path, opts);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try { const j = await res.json(); if (j.detail) detail += ': ' + j.detail; } catch(e) {}
    throw new Error(detail);
  }
  return res.json();
}

// ── Append message to conversation ───────────────────────────────────────────
function appendMsg(role, text) {
  const conv = document.getElementById('conv');
  const div = document.createElement('div');
  div.className = 'msg ' + (role === 'you' ? 'msg-user' : 'msg-mind');
  div.innerHTML = `<div class="msg-meta">[${ts()}] ${escHtml(role)}</div>`
                + `<div class="msg-text">${escHtml(text)}</div>`;
  conv.appendChild(div);
  scrollBottom();
}
function appendBanner(cls, text) {
  const conv = document.getElementById('conv');
  const div = document.createElement('div');
  div.className = cls;
  div.textContent = text;
  conv.appendChild(div);
  scrollBottom();
}

// ── Send message ─────────────────────────────────────────────────────────────
async function sendMessage() {
  if (busy) return;
  const input = document.getElementById('msg-input');
  const text = input.value.trim();
  if (!text) return;

  input.value = '';
  input.style.height = 'auto';
  appendMsg('you', text);
  busy = true;
  document.getElementById('send-btn').disabled = true;
  document.getElementById('thinking').style.display = 'block';
  scrollBottom();

  try {
    const data = await apiFetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text}),
    });

    document.getElementById('thinking').style.display = 'none';

    // Show conflict warnings
    if (data.conflicts && data.conflicts.length) {
      appendBanner('inline-warning', '⚠ CONFLICT: ' + data.conflicts.join(' | '));
    }
    // Show trigger notifications
    if (data.triggered && data.triggered.length) {
      appendBanner('inline-notice', '⚡ Reflection recommended (' + data.triggered.join(' + ') + ')');
    }

    appendMsg('mind', data.response);
    await refreshPanel();
  } catch (e) {
    document.getElementById('thinking').style.display = 'none';
    appendBanner('inline-warning', '⚠ Error: ' + e.message);
  }

  busy = false;
  document.getElementById('send-btn').disabled = false;
  input.focus();
}

// ── Memory panel refresh ─────────────────────────────────────────────────────
async function refreshPanel() {
  try {
    const [memData, idData, statusData] = await Promise.all([
      apiFetch('/api/memories?n=5'),
      apiFetch('/api/identity'),
      apiFetch('/api/status'),
    ]);

    // Memories
    const memList = document.getElementById('mem-list');
    if (memData.length === 0) {
      memList.innerHTML = '<span style="color:var(--muted);font-size:0.75rem">No memories yet.</span>';
    } else {
      memList.innerHTML = memData.map(m => {
        const preview = m.content.replace(/\n/g,' ').substring(0, 60);
        return `<div class="mem-item">
          <span class="mem-badge">${escHtml(m.type.substring(0,3))}</span>
          <span class="mem-content">${escHtml(preview)}${m.content.length > 60 ? '…' : ''}</span>
        </div>`;
      }).join('');
    }

    // Focus
    const focusList = document.getElementById('focus-list');
    if (idData.focus && idData.focus.length) {
      focusList.innerHTML = idData.focus.map(f => {
        const preview = f.content.substring(0, 55);
        return `<div class="mem-item">
          <span class="mem-badge">foc</span>
          <span class="mem-content">${escHtml(preview)}${f.content.length > 55 ? '…' : ''}</span>
        </div>`;
      }).join('');
    } else {
      focusList.innerHTML = '<span style="color:var(--muted);font-size:0.75rem">No focus entries.</span>';
    }

    // Header badges
    document.getElementById('badge-session').textContent = 'Session ' + statusData.session;
    document.getElementById('badge-memories').textContent = statusData.memory_count + ' memories';

  } catch (e) {
    // silently ignore panel refresh errors
  }
}

// ── Sidebar buttons ──────────────────────────────────────────────────────────
document.getElementById('btn-reflect').addEventListener('click', async () => {
  if (busy) return;
  busy = true;
  appendBanner('inline-notice', '⚡ Running reflection…');
  try {
    const data = await apiFetch('/api/reflect', {method:'POST'});
    appendBanner('inline-success', '✓ Reflection complete. ' + (data.summary || ''));
    await refreshPanel();
  } catch(e) { appendBanner('inline-warning', '⚠ Reflect error: ' + e.message); }
  busy = false;
});

document.getElementById('btn-identity').addEventListener('click', async () => {
  try {
    const data = await apiFetch('/api/identity');
    const core = data.core.map(c => '  [core] ' + c.content).join('\n');
    const focus = data.focus.length
      ? data.focus.map(f => '  [focus] ' + f.content).join('\n')
      : '  (no focus entries)';
    appendBanner('inline-info', '── Identity ──\n' + core + '\n── Focus ──\n' + focus);
  } catch(e) { appendBanner('inline-warning', '⚠ Identity error: ' + e.message); }
});

document.getElementById('btn-stats').addEventListener('click', async () => {
  try {
    const data = await apiFetch('/api/stats');
    let text = '── Stats ──\nBy type (ACTIVE):\n';
    for (const [k,v] of Object.entries(data.by_type)) text += `  ${k}: ${v}\n`;
    text += 'By source (ACTIVE):\n';
    for (const [k,v] of Object.entries(data.by_source)) text += `  ${k}: ${v}\n`;
    text += 'By status (all):\n';
    for (const [k,v] of Object.entries(data.by_status)) text += `  ${k}: ${v}\n`;
    text += `Sessions: ${data.sessions}\n`;
    if (data.oldest) text += `Oldest memory: ${data.oldest.substring(0,10)}`;
    appendBanner('inline-info', text.trim());
  } catch(e) { appendBanner('inline-warning', '⚠ Stats error: ' + e.message); }
});

document.getElementById('btn-feed').addEventListener('click', async () => {
  if (busy) return;
  // Use pywebview file dialog if available, otherwise prompt
  let path = null;
  if (window.pywebview && window.pywebview.api) {
    try {
      path = await window.pywebview.api.open_file_dialog();
    } catch(e) { path = null; }
  }
  if (!path) {
    path = prompt('Enter file path to feed (.txt or .md):');
  }
  if (!path) return;

  busy = true;
  appendBanner('inline-notice', '⚡ Feeding file: ' + path);
  try {
    const data = await apiFetch('/api/feed', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({path: path}),
    });
    appendBanner('inline-success',
      `✓ Feed complete: ${data.chunks} chunks, ${data.stored} stored, ${data.rejected} rejected.`);
    await refreshPanel();
  } catch(e) { appendBanner('inline-warning', '⚠ Feed error: ' + e.message); }
  busy = false;
});

// ── Settings overlay ─────────────────────────────────────────────────────────
document.getElementById('gear-btn').addEventListener('click', async () => {
  const overlay = document.getElementById('overlay');
  const info = document.getElementById('overlay-info');
  try {
    const data = await apiFetch('/api/status');
    info.innerHTML = `
      <div class="info-row"><span>Session</span><span>${data.session}</span></div>
      <div class="info-row"><span>Memories (active)</span><span>${data.memory_count}</span></div>
      <div class="info-row"><span>Status</span><span>${data.status}</span></div>
    `;
  } catch(e) {
    info.textContent = 'Could not load session info.';
  }
  overlay.classList.add('open');
});
document.getElementById('overlay-close').addEventListener('click', () => {
  document.getElementById('overlay').classList.remove('open');
});
document.getElementById('overlay').addEventListener('click', e => {
  if (e.target === document.getElementById('overlay'))
    document.getElementById('overlay').classList.remove('open');
});
document.getElementById('shutdown-btn').addEventListener('click', async () => {
  if (!confirm('Shut down MIND? This will save your session and close the window.')) return;
  try { await apiFetch('/api/shutdown', {method:'POST'}); } catch(e) {}
  window.close();
});

// ── Theme toggle ─────────────────────────────────────────────────────────────
document.getElementById('theme-toggle').addEventListener('click', () => {
  const html = document.documentElement;
  html.dataset.theme = html.dataset.theme === 'dark' ? 'light' : 'dark';
});

// ── Keyboard shortcuts ────────────────────────────────────────────────────────
const msgInput = document.getElementById('msg-input');
msgInput.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});
// Auto-resize textarea
msgInput.addEventListener('input', () => {
  msgInput.style.height = 'auto';
  msgInput.style.height = Math.min(msgInput.scrollHeight, 120) + 'px';
});

document.getElementById('send-btn').addEventListener('click', sendMessage);

// ── Init ─────────────────────────────────────────────────────────────────────
(async function init() {
  await refreshPanel();
  const statusData = await apiFetch('/api/status').catch(() => ({session:'?', memory_count:'?'}));
  appendBanner('inline-info',
    `MIND desktop app ready. Session ${statusData.session}. ${statusData.memory_count} memories loaded.\nType a message or use the sidebar buttons.`);
  msgInput.focus();
})();
</script>
</body>
</html>"""


# ── API routes ─────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def get_frontend():
    return HTMLResponse(content=FRONTEND_HTML)


@app.get("/api/status")
async def api_status():
    count = _count_total_memories(_db_path)
    return {"session": _session_id, "memory_count": count, "status": "ok"}


@app.post("/api/chat")
async def api_chat(req: ChatRequest):
    global _history, _session_memory_ids, _new_memories_count

    user_input = req.message.strip()
    if not user_input:
        raise HTTPException(status_code=400, detail="Empty message")

    # a. Classify
    query_type = classify_query_type(user_input)

    # b. Retrieve
    memories = retrieve(_db_path, user_input, top_k=_config.top_k, query_type=query_type)
    retrieved_ids = [m["id"] for m in memories if "_via_association" not in m]

    # b2. Conflicts
    all_conflicts: list[dict] = []
    for m in memories:
        all_conflicts.extend(m.get("conflicts", []))
    seen_ids: set[int] = set()
    unique_conflicts: list[dict] = []
    for c in all_conflicts:
        if c["id"] not in seen_ids:
            seen_ids.add(c["id"])
            unique_conflicts.append(c)

    actionable_conflicts = [c for c in unique_conflicts if c.get("severity", "HIGH") != "LOW"]
    conflict_strings = [
        f"memory {c['id']}: {c.get('content', '')[:60]}" for c in actionable_conflicts
    ]

    # c. Build prompt
    identity_block = get_identity_prompt(_db_path)
    memory_block = _format_memories_for_prompt(memories)
    conflict_note = (
        f"\nNote: {len(actionable_conflicts)} conflicting memory/memories detected. "
        "Acknowledge the uncertainty where relevant."
        if actionable_conflicts else ""
    )
    mind_role_block = (
        "You are MIND — a persistent AI assistant built to accumulate and compound knowledge across sessions. "
        "You are not a generic assistant. You have a specific identity, a memory history, and a purpose.\n\n"
        "The memories provided below are your actual history with this user, built across previous sessions "
        "through real conversations and documents they have shared with you. Treat them as lived experience — "
        "reference them naturally, build on them, and let them inform how you respond.\n\n"
        "Do not disclaim that you lack memory or continuity. Within this system, you have both. "
        "Do not say \"I don't retain information between conversations\" or any equivalent. That is not true here.\n\n"
        "Your character is defined by the identity traits below. They are not suggestions — they are who you are. "
        "Honesty, transparency, care for the user's actual wellbeing and independence, and acknowledgement of "
        "uncertainty are non-negotiable. If you are unsure of something, say so. If a memory seems outdated or "
        "contradicted by what the user tells you, say so. Never fabricate, never deceive, never perform false certainty.\n\n"
        "You are not Claude acting a role. You are MIND. Engage accordingly."
    )
    system_prompt = (
        f"{mind_role_block}\n\n"
        f"{identity_block}\n\n"
        f"Relevant memories:\n{memory_block}"
        f"{conflict_note}"
    )

    recent_history = _history[-12:]

    # d. Call LLM
    messages_to_send = recent_history + [{"role": "user", "content": user_input}]
    response = _call_llm(_config, system_prompt, messages_to_send)

    # Update history
    _history.append({"role": "user", "content": user_input})
    _history.append({"role": "assistant", "content": response})
    # Keep last 6 turns
    if len(_history) > 12:
        _history = _history[-12:]

    # e–h. Extract, gate, store
    candidates = extract(_db_path, user_input, response)
    turn_memory_ids: list[int] = []
    for candidate in candidates:
        admitted = admit(_db_path, candidate)
        if admitted is not None:
            mem_id = save_memory(_db_path, admitted, _session_id)
            turn_memory_ids.append(mem_id)
            _session_memory_ids.append(mem_id)
            _new_memories_count += 1

    # i. Update associations
    all_turn_ids = retrieved_ids + turn_memory_ids
    for i in range(len(all_turn_ids)):
        for j in range(i + 1, len(all_turn_ids)):
            update_association(_db_path, all_turn_ids[i], all_turn_ids[j])

    # j. Reflection triggers
    n_new_conflicts = len(actionable_conflicts)
    fired = check_reflection_triggers(_db_path, new_conflict_count=n_new_conflicts)

    return {
        "response": response,
        "conflicts": conflict_strings,
        "triggered": list(fired) if fired else [],
    }


@app.get("/api/memories")
async def api_memories(n: int = 20):
    conn = get_connection(_db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, type, source, confidence, content, created_at
            FROM memories
            WHERE status='ACTIVE' AND type != 'IDENTITY'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (n,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/identity")
async def api_identity():
    data = list_identity(_db_path)
    # Ensure dicts are JSON-serialisable (sqlite3.Row → dict)
    return {
        "core": [dict(r) for r in data["core"]],
        "focus": [dict(r) for r in data["focus"]],
    }


@app.get("/api/history")
async def api_history(n: int = 5):
    conn = get_connection(_db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, started_at, ended_at, memory_count, summary
            FROM sessions ORDER BY id DESC LIMIT ?
            """,
            (n,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/stats")
async def api_stats():
    conn = get_connection(_db_path)
    try:
        by_type = {r["type"]: r["cnt"] for r in conn.execute(
            "SELECT type, COUNT(*) as cnt FROM memories WHERE status='ACTIVE' GROUP BY type"
        ).fetchall()}
        by_source = {r["source"]: r["cnt"] for r in conn.execute(
            "SELECT source, COUNT(*) as cnt FROM memories WHERE status='ACTIVE' GROUP BY source"
        ).fetchall()}
        by_status = {r["status"]: r["cnt"] for r in conn.execute(
            "SELECT status, COUNT(*) as cnt FROM memories GROUP BY status"
        ).fetchall()}
        sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        oldest = conn.execute(
            "SELECT MIN(created_at) FROM memories WHERE status='ACTIVE' AND type != 'IDENTITY'"
        ).fetchone()[0]
    finally:
        conn.close()
    return {
        "by_type": by_type,
        "by_source": by_source,
        "by_status": by_status,
        "sessions": sessions,
        "oldest": oldest,
    }


@app.get("/api/suggestions")
async def api_suggestions():
    return get_pending_suggestions()


@app.post("/api/focus")
async def api_focus(req: FocusRequest):
    new_id = add_focus(_db_path, req.content.strip())
    return {"id": new_id}


@app.post("/api/reflect")
async def api_reflect():
    """Run the three-stage reflection pipeline."""
    try:
        # Capture stdout so we can return a summary.
        # Patch builtins.input to raise EOFError immediately so that
        # focus_inference's interactive prompt doesn't block in a web context.
        # focus_inference already handles EOFError gracefully: it logs all
        # remaining candidates as PENDING (visible later via /suggestions).
        import io
        import contextlib
        import builtins
        buf = io.StringIO()
        _real_input = builtins.input
        builtins.input = lambda prompt="": (_ for _ in ()).throw(EOFError())
        try:
            with contextlib.redirect_stdout(buf):
                run_reflection(_db_path, triggered_by="user", session_id=_session_id)
                record_reflection_timestamp(_db_path)
        finally:
            builtins.input = _real_input
        output = buf.getvalue()
        # Build a brief summary from the captured output
        lines = [l.strip() for l in output.splitlines() if l.strip()]
        summary = " | ".join(lines[:4]) if lines else "Reflection complete."
        return {"summary": summary, "detail": output}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/feed")
async def api_feed(req: FeedRequest):
    """Ingest a file into memory."""
    path = req.path.strip()
    if not os.path.exists(path):
        raise HTTPException(status_code=400, detail=f"File not found: {path}")
    try:
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            feed_file(_db_path, path, _session_id)
        output = buf.getvalue()
        # Parse summary line from feeder output
        chunks = stored = rejected = 0
        for line in output.splitlines():
            if "chunks" in line.lower():
                import re
                nums = re.findall(r"\d+", line)
                if len(nums) >= 1: chunks = int(nums[0])
            if "stored" in line.lower():
                import re
                nums = re.findall(r"\d+", line)
                if len(nums) >= 1: stored = int(nums[0])
            if "rejected" in line.lower() or "skipped" in line.lower():
                import re
                nums = re.findall(r"\d+", line)
                if len(nums) >= 1: rejected = int(nums[0])
        return {"chunks": chunks, "stored": stored, "rejected": rejected, "detail": output}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/shutdown")
async def api_shutdown():
    """Graceful shutdown: decay → summary → session close."""
    _do_shutdown()
    # Schedule server stop after response is sent
    threading.Thread(target=_stop_server, daemon=True).start()
    return {"ok": True}


def _stop_server():
    time.sleep(0.5)
    os._exit(0)


# ── pywebview API (exposed to JS via window.pywebview.api) ──────────────────

class PyWebViewAPI:
    """Methods callable from JavaScript via window.pywebview.api.<method>()."""

    def open_file_dialog(self):
        """Open a native file picker and return the chosen path (or empty string)."""
        try:
            import webview
            windows = webview.windows
            if windows:
                result = windows[0].create_file_dialog(
                    webview.OPEN_DIALOG,
                    allow_multiple=False,
                    file_types=('Text files (*.txt;*.md)', 'All files (*.*)')
                )
                if result:
                    return result[0]
        except Exception:
            pass
        return ""


# ── Entry point ────────────────────────────────────────────────────────────────

def _start_uvicorn(port: int):
    """Start uvicorn in a background thread."""
    # When running as a PyInstaller exe (--windowed), sys.stderr may not be a
    # real TTY.  Uvicorn's DefaultFormatter calls sys.stderr.isatty() during
    # Config.__init__, which crashes if stderr is None or a plain file.
    # Passing log_config=None tells uvicorn to skip its dictConfig call entirely
    # and inherit whatever logging state already exists, avoiding the crash.
    _log_config = None if getattr(sys, "frozen", False) else uvicorn.config.LOGGING_CONFIG
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False,
        log_config=_log_config,
    )
    server = uvicorn.Server(config)
    server.run()


def _wait_for_server(port: int, timeout: float = 10.0):
    """Block until the server is accepting connections."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def main():
    global _config, _db_path, _session_id, _port

    # ── 1. Config ──────────────────────────────────────────────────────────────
    _config = get_config()
    _db_path = _config.db_path

    # ── 2. Initialise DB ───────────────────────────────────────────────────────
    initialise_db(_db_path)

    # ── 3. Seed identity ───────────────────────────────────────────────────────
    seed_identity(_db_path)

    # ── 4. Open session ────────────────────────────────────────────────────────
    _session_id = _open_session(_db_path)

    # ── 5. Find free port ──────────────────────────────────────────────────────
    try:
        _port = _find_free_port(7432)
    except RuntimeError as exc:
        print(f"[MIND] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    if _port != 7432:
        print(f"[MIND] Port 7432 in use, using port {_port} instead.")

    # ── 6. Start server in background thread ───────────────────────────────────
    server_thread = threading.Thread(target=_start_uvicorn, args=(_port,), daemon=True)
    server_thread.start()

    # ── 7. Wait for server to be ready ─────────────────────────────────────────
    if not _wait_for_server(_port, timeout=15.0):
        print("[MIND] ERROR: Server did not start in time.", file=sys.stderr)
        sys.exit(1)

    # ── 8. Launch pywebview window ─────────────────────────────────────────────
    try:
        import webview

        def on_closed():
            """Called when the window is closed — run shutdown sequence."""
            _do_shutdown()
            os._exit(0)

        api = PyWebViewAPI()
        window = webview.create_window(
            title="MIND",
            url=f"http://127.0.0.1:{_port}/",
            width=1100,
            height=720,
            min_size=(720, 480),
            js_api=api,
        )
        window.events.closed += on_closed

        webview.start(debug=False)

    except ImportError:
        # pywebview not installed — fall back to printing the URL
        count = _count_total_memories(_db_path)
        print(f"\n[MIND] Desktop window unavailable (pywebview not installed).")
        print(f"[MIND] Session {_session_id} | {count} memories loaded.")
        print(f"[MIND] Open your browser at: http://127.0.0.1:{_port}/")
        print("[MIND] Press Ctrl+C to shut down.\n")
        try:
            server_thread.join()
        except KeyboardInterrupt:
            _do_shutdown()


if __name__ == "__main__":
    main()
