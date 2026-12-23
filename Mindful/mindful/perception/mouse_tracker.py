"""
mouse_tracker.py — Passive mouse activity sensor.

Mindful wants to know *that* the user is active without knowing *where*
they are on screen. This module runs a background pynput listener that
counts raw mouse events (moves, clicks, scrolls) within rolling windows
and exposes a normalised 0–100 "activity level" that the perception
loop can fold into its context.

Privacy contract:
    We deliberately throw away every pixel coordinate the listener
    sees. What stays in memory is:
      • counts of moves / clicks / scrolls within the last ~60s
      • the timestamp of the last observed event
      • an EMA-smoothed activity level
    Nothing position-shaped, nothing content-shaped, nothing persisted.

Graceful degradation:
    pynput is an optional dependency. If it fails to import (headless
    Linux without an X display, missing system libs, etc.), the tracker
    still constructs successfully and simply reports zero activity
    forever. Callers never have to check a feature flag.

Usage:
    tracker = MouseActivityTracker()
    tracker.start()
    ...
    level = tracker.activity_level()     # 0–100
    snap  = tracker.snapshot()           # dict of counters + level
    ...
    tracker.stop()
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Optional


# Window over which we count events, in seconds. 60s matches one
# perception-loop period nicely — activity_level() always reflects
# roughly what happened in the last tick.
_WINDOW_SECONDS = 60.0

# Events per minute that count as "maximally active". Calibrated from
# a couple of minutes of mixed browsing + typing — feels right without
# requiring frantic input to saturate the meter.
_SATURATION_EVENTS_PER_MIN = 240.0

# EMA smoothing factor. Higher = snappier, lower = smoother.
_EMA_ALPHA = 0.35


class MouseActivityTracker:
    """Passive mouse event counter with an EMA-smoothed activity level.

    Thread-safe: all mutation happens under ``self._lock``. Readers
    (``activity_level``, ``snapshot``) acquire the same lock briefly.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._listener = None
        self._running = False

        # Rolling-window event timestamps. Only the count matters; we
        # drop the timestamps themselves on every read.
        self._moves: deque = deque()
        self._clicks: deque = deque()
        self._scrolls: deque = deque()

        # Smoothed activity level (0–100).
        self._ema: float = 0.0

        # Last event timestamp (any kind). Used for "idle for N seconds"
        # questions without requiring a full snapshot call.
        self._last_event_ts: float = 0.0

        # Lifetime counters — handy for debug endpoints; never exposed
        # to models or memories.
        self._lifetime_moves: int = 0
        self._lifetime_clicks: int = 0
        self._lifetime_scrolls: int = 0

    # ── Lifecycle ────────────────────────────────────────────────────────────

    def start(self) -> bool:
        """Begin listening. Returns True iff the listener actually started."""
        with self._lock:
            if self._running:
                return True
            try:
                from pynput import mouse  # type: ignore
            except Exception as e:
                print(f"[mouse-tracker] pynput unavailable, running idle: {e}")
                return False

            def _on_move(x, y):
                # Coordinates are deliberately dropped on the floor.
                self._record("move")

            def _on_click(x, y, button, pressed):
                if pressed:
                    self._record("click")

            def _on_scroll(x, y, dx, dy):
                self._record("scroll")

            try:
                self._listener = mouse.Listener(
                    on_move=_on_move,
                    on_click=_on_click,
                    on_scroll=_on_scroll,
                )
                self._listener.daemon = True
                self._listener.start()
                self._running = True
                print("[mouse-tracker] listener started")
                return True
            except Exception as e:
                print(f"[mouse-tracker] start failed: {e}")
                self._listener = None
                return False

    def stop(self) -> None:
        """Stop listening. Safe to call from any thread, repeatedly."""
        with self._lock:
            self._running = False
            if self._listener is not None:
                try:
                    self._listener.stop()
                except Exception:
                    pass
                self._listener = None

    # ── Event recording ──────────────────────────────────────────────────────

    def _record(self, kind: str) -> None:
        """Record an event. Called from the pynput listener thread."""
        now = time.time()
        with self._lock:
            if kind == "move":
                self._moves.append(now)
                self._lifetime_moves += 1
            elif kind == "click":
                self._clicks.append(now)
                self._lifetime_clicks += 1
            elif kind == "scroll":
                self._scrolls.append(now)
                self._lifetime_scrolls += 1
            else:
                return
            self._last_event_ts = now

    def _prune(self, now: float) -> None:
        """Drop timestamps outside the rolling window."""
        cutoff = now - _WINDOW_SECONDS
        for dq in (self._moves, self._clicks, self._scrolls):
            while dq and dq[0] < cutoff:
                dq.popleft()

    # ── Readers ──────────────────────────────────────────────────────────────

    def activity_level(self) -> int:
        """Return EMA-smoothed activity level in [0, 100]."""
        now = time.time()
        with self._lock:
            self._prune(now)
            total = len(self._moves) + len(self._clicks) * 4 + len(self._scrolls) * 2
            # Scale to events/min, then to 0..1 relative to saturation.
            per_min = total * (60.0 / _WINDOW_SECONDS)
            instant = max(0.0, min(1.0, per_min / _SATURATION_EVENTS_PER_MIN))
            self._ema = (_EMA_ALPHA * instant) + ((1.0 - _EMA_ALPHA) * self._ema)
            return int(round(self._ema * 100))

    def seconds_since_last_event(self) -> Optional[float]:
        """Return seconds since the last observed event, or None."""
        with self._lock:
            if self._last_event_ts <= 0:
                return None
            return max(0.0, time.time() - self._last_event_ts)

    def snapshot(self) -> dict:
        """Return a dict snapshot suitable for /api/debug or perception context.

        Shape:
            {
              "running": bool,
              "activity": int,              # 0–100, EMA-smoothed
              "moves_window": int,          # events in the last ~60s
              "clicks_window": int,
              "scrolls_window": int,
              "seconds_since_last_event": float | None,
              "lifetime_moves": int,
              "lifetime_clicks": int,
              "lifetime_scrolls": int,
            }
        """
        level = self.activity_level()  # also prunes
        with self._lock:
            idle = None
            if self._last_event_ts > 0:
                idle = round(time.time() - self._last_event_ts, 2)
            return {
                "running": self._running,
                "activity": level,
                "moves_window": len(self._moves),
                "clicks_window": len(self._clicks),
                "scrolls_window": len(self._scrolls),
                "seconds_since_last_event": idle,
                "lifetime_moves": self._lifetime_moves,
                "lifetime_clicks": self._lifetime_clicks,
                "lifetime_scrolls": self._lifetime_scrolls,
            }


# ── Module-level singleton convenience ────────────────────────────────────────
# app.py creates its own tracker explicitly, but short scripts and tests
# can reach for this shared instance.

_default_tracker: Optional[MouseActivityTracker] = None


def get_default_tracker() -> MouseActivityTracker:
    """Return a lazy module-level tracker (not started)."""
    global _default_tracker
    if _default_tracker is None:
        _default_tracker = MouseActivityTracker()
    return _default_tracker
