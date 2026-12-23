"""
gpu.py — the "polite guest" policy for the GPU.

Mindful should never get in the way of whatever else the PC is doing. Every
Ollama call in the project goes through `llm_post`, which enforces:

  * Nothing stays loaded. Each request carries a short `keep_alive`, so the
    model leaves VRAM shortly after the last use.
  * Background thinking (perception, monologue, reflection, vision) is
    DEFERRED while the GPU is busy — a fullscreen app in the foreground or
    GPU utilisation above a threshold. The caller sees an exception and
    simply tries again on a later tick.
  * Foreground calls (the user is talking to the pet) always go through, but
    on the CPU while the GPU is busy, using a tiny fallback model when one is
    installed.

Everything here is best-effort: if a probe fails we assume "not busy" so the
pet keeps working on machines without an NVIDIA card or without pywin32.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time

import requests

from mindful.core.config import OLLAMA_BASE_URL

POLITE: bool = os.environ.get("MINDFUL_GPU_POLITE", "1") == "1"
KEEP_ALIVE: str = os.environ.get("MINDFUL_KEEP_ALIVE", "90s")
UTIL_BUSY_PCT: int = int(os.environ.get("MINDFUL_GPU_BUSY_PCT", "40"))
FULLSCREEN_BLOCKS: bool = os.environ.get("MINDFUL_GPU_FULLSCREEN_BLOCKS", "1") == "1"
NUM_CTX: int = int(os.environ.get("MINDFUL_NUM_CTX", "4096"))
CPU_FALLBACK_MODEL: str = os.environ.get("MINDFUL_CPU_MODEL", "gemma3:1b")

_PROBE_TTL = 4.0          # seconds a busy/not-busy verdict is reused
_OWN_CALL_GRACE = 3.0     # ignore utilisation right after our own inference

_lock = threading.Lock()
_inflight = 0
_last_own_call_end = 0.0
_cache = {"at": 0.0, "busy": False, "reason": "", "util": None}
_stats = {"deferred": 0, "cpu_calls": 0, "gpu_calls": 0}
_fallback_ok: bool | None = None
_maybe_on_cpu = True       # also at start: an earlier run may have left the model there


class LLMDeferred(requests.exceptions.ConnectionError):
    """Raised for background calls skipped because the GPU is busy."""


def _gpu_utilisation() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return max(int(x) for x in out.stdout.split())
    except Exception:
        return None


def _fullscreen_foreground() -> str | None:
    """Name of a foreground window that covers its whole monitor, else None."""
    try:
        import win32api
        import win32gui
        import win32process

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None
        if win32gui.GetClassName(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid == os.getpid():
            return None
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        mon = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd))["Monitor"]
        if left <= mon[0] and top <= mon[1] and right >= mon[2] and bottom >= mon[3]:
            return win32gui.GetWindowText(hwnd) or "fullscreen app"
    except Exception:
        return None
    return None


def gpu_busy() -> bool:
    """True when something other than Mindful is using the GPU right now."""
    if not POLITE:
        return False
    now = time.time()
    with _lock:
        if _inflight > 0 or now - _last_own_call_end < _OWN_CALL_GRACE:
            return _cache["busy"] if _cache["reason"].startswith("fullscreen") else False
        if now - _cache["at"] < _PROBE_TTL:
            return _cache["busy"]
    busy, reason = False, ""
    full = _fullscreen_foreground() if FULLSCREEN_BLOCKS else None
    util = _gpu_utilisation()
    if full:
        busy, reason = True, f"fullscreen: {full[:40]}"
    elif util is not None and util >= UTIL_BUSY_PCT:
        busy, reason = True, f"gpu at {util}%"
    with _lock:
        _cache.update(at=now, busy=busy, reason=reason, util=util)
    return busy


def _fallback_available() -> bool:
    global _fallback_ok
    if _fallback_ok is None:
        try:
            tags = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3).json()
            names = [m["name"] for m in tags.get("models", [])]
            _fallback_ok = any(n.startswith(CPU_FALLBACK_MODEL) for n in names)
        except Exception:
            return False
    return bool(_fallback_ok)


def _system_into_messages(payload: dict) -> None:
    """/api/chat ignores a top-level "system" field (only /api/generate reads it).

    Moves it into the message list, joined with any system notes already there,
    so the model gets exactly one system message and it comes first.
    """
    system = payload.pop("system", None)
    if not system:
        return
    messages = payload.get("messages") or []
    notes = [m["content"] for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    payload["messages"] = [{"role": "system", "content": "\n\n".join([system, *notes])}, *rest]


def _back_to_gpu(model: str) -> None:
    """Ollama keeps reusing a copy it once loaded for the processor, even when the
    card is free again. Unload that copy so that the next call loads it properly.
    Tried once after each spell on the processor, so a PC without a usable card
    does not reload for every call."""
    global _maybe_on_cpu
    _maybe_on_cpu = False
    try:
        loaded = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=2).json().get("models", [])
        if any(m.get("name") == model and not m.get("size_vram") for m in loaded):
            requests.post(f"{OLLAMA_BASE_URL}/api/generate", json={"model": model, "keep_alive": 0}, timeout=10)
    except Exception:
        pass


def llm_post(url: str, *, json: dict, foreground: bool = False, **kwargs):
    """Drop-in replacement for requests.post on Ollama endpoints."""
    global _inflight, _last_own_call_end, _maybe_on_cpu
    payload = dict(json)
    payload.setdefault("keep_alive", KEEP_ALIVE)
    # Thinking models (Qwen 3.5, Gemma 4) would spend the whole reply budget on
    # hidden reasoning. Models without that ability accept the flag too.
    payload.setdefault("think", False)
    if url.endswith("/api/chat"):
        _system_into_messages(payload)
    # A modest context keeps the model small in VRAM (Ollama may otherwise
    # allocate a huge default window and spill onto the CPU).
    base_opts = dict(payload.get("options") or {})
    base_opts.setdefault("num_ctx", NUM_CTX)
    payload["options"] = base_opts
    busy = gpu_busy()
    if busy:
        if not foreground:
            _stats["deferred"] += 1
            raise LLMDeferred(f"GPU busy ({_cache['reason']}) — background thought deferred")
        opts = dict(payload.get("options") or {})
        opts["num_gpu"] = 0
        payload["options"] = opts
        if not payload.get("images") and _fallback_available():
            payload["model"] = CPU_FALLBACK_MODEL
        _stats["cpu_calls"] += 1
        _maybe_on_cpu = True
    else:
        if _maybe_on_cpu:
            _back_to_gpu(payload.get("model", ""))
        _stats["gpu_calls"] += 1
    with _lock:
        _inflight += 1
    try:
        return requests.post(url, json=payload, **kwargs)
    finally:
        with _lock:
            _inflight -= 1
            _last_own_call_end = time.time()


def status() -> dict:
    """Snapshot for the UI: what the pet is (not) doing with the GPU."""
    busy = gpu_busy()
    return {
        "polite": POLITE,
        "busy": busy,
        "reason": _cache["reason"] if busy else "",
        "utilisation": _cache["util"],
        "thinking": _inflight > 0,
        "keep_alive": KEEP_ALIVE,
        **_stats,
    }
