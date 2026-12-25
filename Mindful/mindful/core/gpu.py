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
  * Background thinking also never runs next to another call of Mindful's own.
    It is refused at once, not queued. A streamed reply counts until it is
    closed. Calls already sent are not stopped, so a chat can still overlap
    with one of them. Other programs that use Ollama only show in the load.
  * Foreground calls (the user is talking to the pet) always go through, but
    on the CPU while the GPU is busy, using a tiny fallback model when one is
    installed.

Everything here is best-effort: if a probe fails we assume "not busy" so the
pet keeps working on machines without an NVIDIA card or without pywin32.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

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
_this_thread = threading.local()


# What thinking costs, per purpose (the name of the function that asked). Only
# counts and times are kept, in memory: never a prompt or a reply. MIND's own
# calls pass through here too, as "memory_reflection" (memory/mind_calls.py).
_usage: dict[str, dict] = {}


def note_usage(purpose: str, reply) -> None:
    """Add the counters Ollama puts in a finished reply. For a streamed reply,
    call this with the last chunk."""
    global _last_own_call_end
    if not isinstance(reply, dict):
        return

    def count(key: str) -> int:
        value = reply.get(key)
        return value if isinstance(value, int) else 0

    prompt = count("prompt_eval_count")
    with _lock:
        u = _usage.setdefault(purpose, {
            "calls": 0, "prompt_tokens": 0, "reply_tokens": 0, "largest_prompt": 0, "seconds": 0.0, "load_seconds": 0.0})
        u["calls"] += 1
        u["prompt_tokens"] += prompt
        u["reply_tokens"] += count("eval_count")
        u["largest_prompt"] = max(u["largest_prompt"], prompt)
        u["seconds"] += count("total_duration") / 1e9
        u["load_seconds"] += count("load_duration") / 1e9
        _last_own_call_end = time.time()


def usage() -> dict:
    """Totals per purpose since start, the most expensive first."""
    with _lock:
        rows = [(k, {**v, "seconds": round(v["seconds"], 1), "load_seconds": round(v["load_seconds"], 1)}) for k, v in _usage.items()]
    return dict(sorted(rows, key=lambda kv: -kv[1]["seconds"]))


class LLMDeferred(requests.exceptions.ConnectionError):
    """Raised for background calls skipped because the GPU, or Mindful itself, is busy."""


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


def _find_fullscreen() -> str | None:
    """Name of a foreground window that covers its whole monitor, else None.
    Raises when that can't be found out."""
    import win32gui

    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:                    # while the front changes, or on the lock screen: it can be anything
        raise OSError("no window is in front")
    name = _fullscreen_name(hwnd)
    if name is None and win32gui.GetForegroundWindow() != hwnd:
        raise OSError("another window came in front meanwhile")
    return name


def _fullscreen_name(hwnd) -> str | None:
    import win32api
    import win32gui
    import win32process

    if win32gui.GetClassName(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return None
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    if pid == os.getpid():
        return None
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    mon = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd))["Monitor"]
    if left <= mon[0] and top <= mon[1] and right >= mon[2] and bottom >= mon[3]:
        return win32gui.GetWindowText(hwnd) or "fullscreen app"
    return None


def _fullscreen_foreground() -> str | None:
    """The same, but not knowing counts as none."""
    try:
        return _find_fullscreen()
    except Exception:
        return None


def _own_work_shows() -> bool:
    """Mindful itself is, or just was, using the model. Hold _lock."""
    # Below 0 when the computer's clock was set back: then don't wait for it to catch up.
    return _inflight > 0 or 0 <= time.time() - _last_own_call_end < _OWN_CALL_GRACE


def _busy_during_own_work() -> bool:
    """The load says nothing now. But when our last call had to go to the
    processor, the load found before it was not ours, so it still counts."""
    return _cache["busy"] and _maybe_on_cpu


def gpu_busy() -> bool:
    """True when something other than Mindful is using the GPU right now.

    A fullscreen app is looked for every time: that is cheap, and Mindful's own
    work can't be mistaken for it. The load can, so it is not looked at during
    and right after an own call. See wait_for_own_load."""
    if not POLITE:
        return False
    full = _fullscreen_foreground() if FULLSCREEN_BLOCKS else None
    if full:
        with _lock:
            _cache.update(at=time.time(), busy=True, reason=f"fullscreen: {full[:40]}")
        return True
    with _lock:
        if _own_work_shows():
            return _busy_during_own_work()
        if (0 <= time.time() - _cache["at"] < _PROBE_TTL and _cache["at"] > _last_own_call_end
                and not _cache["reason"].startswith("fullscreen")):
            return _cache["busy"]
    util = _gpu_utilisation()
    busy = util is not None and util >= UTIL_BUSY_PCT
    with _lock:
        if _own_work_shows():           # begun while we looked, so that load may be ours
            return _busy_during_own_work()
        _cache.update(at=time.time(), busy=busy, reason=f"gpu at {util}%" if busy else "", util=util)
    return busy


def gaming() -> bool:
    """For what would disturb the owner rather than the graphics card: speaking up,
    playing, touching the desktop. Holds whatever the settings above say about
    sharing the card. May take a few seconds; not for the server's event loop."""
    return bool(_fullscreen_foreground()) or gpu_busy()


def surely_no_game() -> bool:
    """For touching the desktop or files unasked. Not knowing means no: when the
    window in front can't be seen, the load can't be measured, or that load may be
    Mindful's own. So a PC without an NVIDIA card never does it. Looks anew every
    time, whatever the settings say about sharing the card."""
    with _lock:
        if _own_work_shows():
            return False
    util = _gpu_utilisation()
    if util is None or util >= UTIL_BUSY_PCT:
        return False
    with _lock:
        if _own_work_shows():           # begun while we measured
            return False
    try:
        return not _find_fullscreen()       # last, because measuring the load can take seconds
    except Exception:
        return False


def wait_for_own_load(stopped, limit: float = 60.0) -> None:
    """Between background calls that follow each other closely: wait until our own
    work no longer shows on the card. Only then can a game in a window be told
    from it. Returns early when stopped() is true. Raises LLMDeferred when it
    takes too long, for example because the owner keeps talking."""
    if not POLITE:
        return
    began = time.monotonic()
    while not stopped():
        with _lock:
            if not _own_work_shows():
                return
        if time.monotonic() - began > limit:
            raise LLMDeferred("Mindful itself is busy: background thought deferred")
        time.sleep(0.2)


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


@contextmanager
def part_of_chat():
    """The small calls that belong to a chat (its summary, what to remember of it)
    are background calls too, but may run next to another one: refusing them would
    lose something for good. They are still put off during a game. Holds for this
    thread, so never yield from a generator inside it."""
    before = getattr(_this_thread, "chatting", False)
    _this_thread.chatting = True
    try:
        yield
    finally:
        _this_thread.chatting = before


def _admit(foreground: bool, on_cpu: bool):
    """Count a call as under way, and return what ends that. Looking and counting
    happen under one lock, so two background calls can't both get in."""
    global _inflight, _maybe_on_cpu
    with _lock:
        if POLITE and _inflight and not foreground and not getattr(_this_thread, "chatting", False):
            _stats["deferred"] += 1
            raise LLMDeferred("Mindful itself is busy: background thought deferred")
        _inflight += 1
        if on_cpu:
            _maybe_on_cpu = True
    ended = False

    def end() -> None:
        nonlocal ended
        global _inflight, _last_own_call_end
        with _lock:
            if ended:
                return
            ended = True
            _inflight -= 1
            _last_own_call_end = time.time()

    return end


def _end_when_closed(response, end) -> None:
    close = response.close

    def close_and_end():
        try:
            close()
        finally:
            end()

    response.close = close_and_end


def llm_post(url: str, *, json: dict, foreground: bool = False, **kwargs):
    """Drop-in replacement for requests.post on Ollama endpoints. With stream=True
    the caller must close the response (use "with"): until then the call counts as
    under way, and no background call is let in."""
    purpose = sys._getframe(1).f_code.co_name.lstrip("_")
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
    if busy and not foreground:
        _stats["deferred"] += 1
        raise LLMDeferred(f"GPU busy ({_cache['reason']}): background thought deferred")
    end = _admit(foreground, on_cpu=busy)
    still_open = False
    try:
        if busy:
            opts = dict(payload.get("options") or {})
            opts["num_gpu"] = 0
            payload["options"] = opts
            if not payload.get("images") and _fallback_available():
                payload["model"] = CPU_FALLBACK_MODEL
            _stats["cpu_calls"] += 1
        else:
            if _maybe_on_cpu:
                _back_to_gpu(payload.get("model", ""))
            _stats["gpu_calls"] += 1
        response = requests.post(url, json=payload, **kwargs)
        if kwargs.get("stream"):
            _end_when_closed(response, end)
            still_open = True
        else:
            try:
                note_usage(purpose, response.json())
            except Exception:
                pass                    # an error page, not a reply
        return response
    finally:
        if not still_open:
            end()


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
        "num_ctx": NUM_CTX,
        "usage": usage(),
        **_stats,
    }
