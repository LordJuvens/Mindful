"""
bridge_api.py — JS ↔ Python bridge exposed to the pywebview window.

The frontend calls these methods via `window.pywebview.api.<name>(...)`.
Everything here is deliberately side-effectful and UI-shaped — no business
logic lives in this file. Each method either flips a platform flag or
forwards to the FastAPI layer for heavier work.

Exposed methods:

  set_clickthrough(enabled: bool) -> bool
      Toggle the overlay's click-through state. Called on sprite/chat
      mouseenter (False) and mouseleave (True). Returns the new state.

  quit() -> None
      Close the overlay gracefully (equivalent to the user clicking the
      window close button).

  open_url(url: str) -> None
      Open a URL in the system browser (e.g. GitHub link from the help bubble).
"""

from __future__ import annotations

import webbrowser
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mindful.platform.clickthrough import ClickthroughController


class MindfulJSAPI:
    """JS-callable surface attached to the pywebview window.

    Instances are created by app.py and passed into
    `webview.create_window(..., js_api=instance)`.
    """

    def __init__(self, clickthrough: "ClickthroughController"):
        self._clickthrough = clickthrough
        self._window = None  # set after window creation

    def bind_window(self, window) -> None:
        """Store a reference to the pywebview window for quit()."""
        self._window = window
        # Also give the clickthrough controller the window ref (macOS path)
        if self._clickthrough is not None:
            self._clickthrough._window = window

    # ── JS-exposed methods ────────────────────────────────────────────────────

    def set_clickthrough(self, enabled: bool) -> bool:
        """Toggle click-through. True = ignore mouse (transparent to clicks)."""
        try:
            ok = self._clickthrough.set(bool(enabled))
            return bool(ok)
        except Exception as e:
            print(f"[js-api] set_clickthrough error: {e}")
            return False

    def set_keyboard_input(self, enabled: bool) -> bool:
        """Permit input-panel clicks to activate the overlay, without forcing focus."""
        try:
            return bool(self._clickthrough.set_keyboard_input(bool(enabled)))
        except Exception as e:
            print(f"[js-api] keyboard input mode failed: {e}")
            return False

    def ping(self) -> str:
        """Simple liveness check used by the frontend on load."""
        return "pong"

    def quit(self) -> None:
        """Close the overlay window."""
        try:
            if self._window is not None:
                self._window.destroy()
        except Exception as e:
            print(f"[js-api] quit error: {e}")

    def open_url(self, url: str) -> None:
        """Open `url` in the user's default browser."""
        try:
            if url and isinstance(url, str):
                webbrowser.open(url)
        except Exception as e:
            print(f"[js-api] open_url error: {e}")
