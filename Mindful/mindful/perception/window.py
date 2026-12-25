"""
window.py — cheap perception: what the user is doing, without a model.

A background thread samples, every few seconds:
    * the foreground application (exe name) and window title
    * how long since the last keyboard / mouse input
    * where the cursor is on screen

That costs microseconds and no GPU, and it is enough for most of what makes
the pet feel present: it knows when you switch apps, when you walk away, when
you come back, and — accumulated over weeks in the `app_usage` table — what
your days usually look like.

Windows-only for now; elsewhere every probe quietly returns "unknown".
"""

from __future__ import annotations

import ctypes
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime

from mindful.core.config import DB_PATH

SAMPLE_S = 5
FLUSH_S = 60
AWAY_AFTER_S = 300
FRESH_S = 4 * SAMPLE_S          # an older sample says nothing about now, see present

_FRIENDLY = {
    "code": "VS Code", "chrome": "Chrome", "firefox": "Firefox", "msedge": "Edge",
    "explorer": "File Explorer", "discord": "Discord", "steam": "Steam",
    "spotify": "Spotify", "windowsterminal": "Terminal", "ksp_x64": "Kerbal Space Program",
    "godot": "Godot", "obs64": "OBS", "claude": "Claude",
}
_DAYPARTS = [(5, "morning"), (12, "afternoon"), (18, "evening"), (23, "night")]


def _daypart(hour: int) -> str:
    name = "night"
    for start, label in _DAYPARTS:
        if hour >= start:
            name = label
    return name


def friendly(exe: str) -> str:
    base = exe.lower().removesuffix(".exe")
    if base in _FRIENDLY:
        return _FRIENDLY[base]
    return base.replace("_", " ").replace("-", " ").title() if base else "unknown"


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


class UnknownIdle(float):
    """0.0, for who only wants a number. Its type tells that it couldn't be measured."""


def idle_seconds() -> float:
    try:
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return UnknownIdle()
        # Both count milliseconds in 32 bits, and ctypes gives the first one with a
        # sign: after 25 days it would be negative, and look as if someone is there.
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return UnknownIdle()


def cursor_pos() -> tuple[int, int] | None:
    try:
        import win32api
        return win32api.GetCursorPos()
    except Exception:
        return None


def foreground() -> tuple[str, str]:
    """(exe name, window title) of the foreground window; ('', '') if unknown."""
    try:
        import win32api
        import win32con
        import win32gui
        import win32process

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return "", ""
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid == os.getpid():
            return "mindful", ""
        title = win32gui.GetWindowText(hwnd) or ""
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            exe = os.path.basename(win32process.GetModuleFileNameEx(handle, 0))
        finally:
            win32api.CloseHandle(handle)
        return exe, title
    except Exception:
        return "", ""


class WindowWatcher:
    def __init__(self, db_path: str = DB_PATH):
        self._db = db_path
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._pending: dict[tuple[str, int], float] = {}
        self.app = ""
        self.title = ""
        self.since = time.time()        # when the current app came to the front
        self.idle = 0.0
        self._idle_at: float | None = None      # when idle was really measured, or None
        self.switches = 0              # app switches since start
        with closing(sqlite3.connect(self._db)) as c, c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS app_usage ("
                "app TEXT, hour INTEGER, seconds REAL, PRIMARY KEY (app, hour))"
            )

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="window-watcher").start()

    def stop(self) -> None:
        self._stop.set()
        self._flush()

    def _run(self) -> None:
        last_flush = time.time()
        while not self._stop.wait(SAMPLE_S):
            try:
                self._sample()
                if time.time() - last_flush >= FLUSH_S:
                    self._flush()
                    last_flush = time.time()
            except Exception as e:
                print(f"[window] sample failed (non-fatal): {e}")

    def _sample(self) -> None:
        exe, title = foreground()
        idle = idle_seconds()
        with self._lock:
            self.idle = idle
            self._idle_at = None if isinstance(idle, UnknownIdle) else time.monotonic()
            if exe and exe != "mindful":
                if exe != self.app:
                    self.app, self.since = exe, time.time()
                    self.switches += 1
                self.title = title
                if idle < AWAY_AFTER_S:
                    key = (friendly(exe), datetime.now().hour)
                    self._pending[key] = self._pending.get(key, 0.0) + SAMPLE_S

    def _flush(self) -> None:
        with self._lock:
            pending, self._pending = self._pending, {}
        if not pending:
            return
        with closing(sqlite3.connect(self._db)) as c, c:
            for (app, hour), secs in pending.items():
                c.execute(
                    "INSERT INTO app_usage VALUES (?,?,?) "
                    "ON CONFLICT(app, hour) DO UPDATE SET seconds = seconds + excluded.seconds",
                    (app, hour, secs),
                )

    # ── Read side ────────────────────────────────────────────────────────────

    @property
    def away(self) -> bool:
        return self.idle >= AWAY_AFTER_S

    @property
    def present(self) -> bool:
        """Surely there: measured, and not long ago. Not the opposite of away, which is
        also False when nothing is known."""
        with self._lock:
            if self._idle_at is None:
                return False
            age = time.monotonic() - self._idle_at
            return 0 <= age <= FRESH_S and self.idle + age < AWAY_AFTER_S

    def current(self) -> dict:
        with self._lock:
            return {
                "app": friendly(self.app) if self.app else None,
                "title": self.title[:120],
                "minutes_in_app": int((time.time() - self.since) / 60),
                "idle_s": int(self.idle),
                "away": self.idle >= AWAY_AFTER_S,
            }

    def line(self) -> str:
        """One sentence of context for prompts. Empty when nothing is known."""
        cur = self.current()
        if not cur["app"]:
            return ""
        if cur["away"]:
            return f"[now] The user has been away from the computer for {cur['idle_s'] // 60} minutes."
        title = f" (window: \"{cur['title']}\")" if cur["title"] else ""
        mins = cur["minutes_in_app"]
        dur = f" for {mins} minutes" if mins >= 2 else ""
        return f"[now] The user is in {cur['app']}{title}{dur}."

    def routines(self, top: int = 5) -> dict:
        """What the pet has learned about the user's habits, in plain numbers."""
        self._flush()
        with closing(sqlite3.connect(self._db)) as c, c:
            rows = c.execute("SELECT app, hour, seconds FROM app_usage").fetchall()
        apps: dict[str, float] = {}
        parts: dict[str, dict[str, float]] = {}
        hours: dict[int, float] = {}
        for app, hour, secs in rows:
            apps[app] = apps.get(app, 0.0) + secs
            hours[hour] = hours.get(hour, 0.0) + secs
            part = parts.setdefault(_daypart(hour), {})
            part[app] = part.get(app, 0.0) + secs
        total = sum(apps.values())
        facts: list[str] = []
        if total >= 1800:
            fav = max(apps, key=apps.get)
            facts.append(f"You spend most of your time in {fav}.")
            peak = max(hours, key=hours.get)
            facts.append(f"You are usually most active around {peak:02d}:00.")
            for part, usage in parts.items():
                best = max(usage, key=usage.get)
                if usage[best] >= 900 and best != fav:
                    facts.append(f"In the {part} it is mostly {best}.")
        return {
            "hours_observed": round(total / 3600, 1),
            "top_apps": [
                {"app": a, "hours": round(s / 3600, 1)}
                for a, s in sorted(apps.items(), key=lambda kv: -kv[1])[:top]
            ],
            "facts": facts,
        }


_instance: "WindowWatcher | None" = None


def init() -> WindowWatcher:
    global _instance
    _instance = WindowWatcher()
    _instance.start()
    return _instance


def get() -> "WindowWatcher | None":
    return _instance
