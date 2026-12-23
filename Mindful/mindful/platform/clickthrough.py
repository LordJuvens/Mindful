"""
clickthrough.py — Toggle the overlay window's click-through state.

The Mindful overlay spans the full width of the primary display. Most of
that rectangle is transparent and must pass mouse clicks through to the
windows underneath; only the sprite (and the chat panel when open) should
actually receive input.

Two-state design:

  clickthrough ON  (default)  — the entire window ignores input. Desktop
                                clicks, drags, and scrolls fall through to
                                whatever is behind Mindful.

  clickthrough OFF (hover)    — the window receives input normally. We
                                enter this state while the cursor is over
                                the sprite or the chat panel, and leave it
                                again on mouseleave.

The frontend reports enter/leave events via a pywebview JS API bridge
(see app.py's ClickthroughAPI). This module only knows how to flip the
flag on the native window handle.

Supported:
  Windows  — pywin32 (or ctypes fallback): WS_EX_LAYERED | WS_EX_TRANSPARENT
  macOS    — pyobjc: NSWindow.setIgnoresMouseEvents_
  Linux    — best-effort (wayland/X11 support varies); degrades to no-op

Nothing raises — click-through is a polish feature and an overlay that
always receives input is still perfectly usable.
"""

from __future__ import annotations

import os
import sys

# Windows constants
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_TOPMOST = 0x00000008
_WS_EX_NOACTIVATE = 0x08000000
_LWA_ALPHA = 0x00000002
_LWA_COLORKEY = 0x00000001


# ── Colour-key transparency ───────────────────────────────────────────────────
#
# WebView2 on Windows does not honour per-pixel alpha transparency even
# when pywebview is started with ``transparent=True``. The classic
# Win32 workaround is SetLayeredWindowAttributes with LWA_COLORKEY:
# every pixel drawn in a chosen "magic colour" becomes fully transparent
# (both visually AND for hit-testing — clicks fall straight through).
#
# We pick near-magenta because nothing in the UI uses it. Users can
# override via ``MINDFUL_TRANSPARENT_KEY`` if the sprite ever needs
# exactly this colour for some reason.
TRANSPARENT_KEY_HEX = os.environ.get("MINDFUL_TRANSPARENT_KEY", "#ff00fe").lower()


def _hex_to_colorref(hex_str: str) -> int:
    """Convert '#rrggbb' to a Win32 COLORREF (0x00BBGGRR)."""
    h = hex_str.lstrip("#")
    if len(h) != 6:
        h = "ff00fe"
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def _log(msg: str) -> None:
    print(f"[clickthrough] {msg}")


# ── Windows ───────────────────────────────────────────────────────────────────


def _win32_set_clickthrough(hwnd: int, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT on the given HWND.

    Returns True if the flag was updated, False on any failure.
    """
    try:
        import ctypes
        from ctypes import wintypes
    except Exception as e:
        _log(f"ctypes unavailable: {e}")
        return False

    user32 = ctypes.windll.user32

    # 64-bit Windows needs GetWindowLongPtr / SetWindowLongPtr
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        get_long = user32.GetWindowLongPtrW
        set_long = user32.SetWindowLongPtrW
        get_long.restype = ctypes.c_long
        set_long.restype = ctypes.c_long
    else:
        get_long = user32.GetWindowLongW
        set_long = user32.SetWindowLongW
        get_long.restype = ctypes.c_long
        set_long.restype = ctypes.c_long

    try:
        current = get_long(wintypes.HWND(hwnd), _GWL_EXSTYLE)
        # Always ensure WS_EX_LAYERED so the window can be transparent
        new = current | _WS_EX_LAYERED
        if enabled:
            new |= _WS_EX_TRANSPARENT
        else:
            new &= ~_WS_EX_TRANSPARENT
        set_long(wintypes.HWND(hwnd), _GWL_EXSTYLE, new)
        return True
    except Exception as e:
        _log(f"win32 flag update failed: {e}")
        return False


def _win32_apply_overlay_styles(hwnd: int) -> None:
    """Apply the one-time overlay exstyles: layered, toolwindow, noactivate.

    TOOLWINDOW hides the window from the taskbar + alt-tab list.
    NOACTIVATE stops focus-stealing when the sprite is clicked.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            get_long = user32.GetWindowLongPtrW
            set_long = user32.SetWindowLongPtrW
        else:
            get_long = user32.GetWindowLongW
            set_long = user32.SetWindowLongW

        current = get_long(wintypes.HWND(hwnd), _GWL_EXSTYLE)
        new = (
            current
            | _WS_EX_LAYERED
            | _WS_EX_TOOLWINDOW
            | _WS_EX_NOACTIVATE
            | _WS_EX_TOPMOST
        )
        set_long(wintypes.HWND(hwnd), _GWL_EXSTYLE, new)
    except Exception as e:
        _log(f"win32 overlay style apply failed: {e}")


def _win32_apply_color_key(hwnd: int, colorref: int) -> bool:
    """Install a Win32 colour-key on the layered window.

    Every pixel drawn in ``colorref`` becomes fully transparent — both
    visually and for mouse hit-testing. This is the only reliable way to
    get real transparency with WebView2, which ignores per-pixel alpha.

    Args:
        hwnd:      HWND of the window (must already have WS_EX_LAYERED).
        colorref:  Win32 COLORREF (0x00BBGGRR) — use ``_hex_to_colorref``.

    Returns:
        True if the call succeeded, False otherwise.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        # SetLayeredWindowAttributes(HWND, COLORREF, BYTE, DWORD)
        user32.SetLayeredWindowAttributes.argtypes = [
            wintypes.HWND,
            wintypes.COLORREF,
            wintypes.BYTE,
            wintypes.DWORD,
        ]
        user32.SetLayeredWindowAttributes.restype = wintypes.BOOL

        ok = user32.SetLayeredWindowAttributes(
            wintypes.HWND(hwnd),
            wintypes.COLORREF(colorref),
            0,  # alpha byte (ignored when LWA_COLORKEY is set)
            _LWA_COLORKEY,
        )
        if not ok:
            _log("SetLayeredWindowAttributes returned 0")
            return False
        return True
    except Exception as e:
        _log(f"win32 color-key apply failed: {e}")
        return False


def _find_pywebview_hwnd() -> int | None:
    """Return the HWND of the single pywebview window, if findable.

    pywebview stores platform backends in `webview.platforms.<name>`; the
    Windows backend exposes a `.hwnd` attribute once the window is realised.
    This helper tries multiple attribute paths so a backend version bump
    doesn't silently break click-through.
    """
    try:
        import webview  # type: ignore

        # Iterate known windows
        windows = getattr(webview, "windows", None) or []
        for win in windows:
            # pywebview 4.x+: win.native_handle may expose the HWND
            for attr in ("native_handle", "native", "_native", "hwnd"):
                val = getattr(win, attr, None)
                if isinstance(val, int) and val != 0:
                    return val
                if val is not None:
                    sub = getattr(val, "hwnd", None)
                    if isinstance(sub, int) and sub != 0:
                        return sub
    except Exception as e:
        _log(f"hwnd lookup failed: {e}")
    return None


def _enum_pywebview_hwnd() -> int | None:
    """Fallback: enumerate top-level windows and match by class name."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        found = {"hwnd": None}

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def _enum(hwnd, _):
            try:
                buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, buf, 256)
                cls = buf.value or ""
                # pywebview uses a WebView2 host — top-level class varies by
                # version, so we match on common substrings.
                if "Chrome_WidgetWin" in cls or "pywebview" in cls.lower():
                    title_buf = ctypes.create_unicode_buffer(256)
                    user32.GetWindowTextW(hwnd, title_buf, 256)
                    if title_buf.value and "Mindful" in title_buf.value:
                        found["hwnd"] = hwnd
                        return False  # stop enumeration
            except Exception:
                pass
            return True

        user32.EnumWindows(_enum, 0)
        return found["hwnd"]
    except Exception as e:
        _log(f"hwnd enum fallback failed: {e}")
        return None


# ── macOS ─────────────────────────────────────────────────────────────────────


def _macos_set_clickthrough(window, enabled: bool) -> bool:
    """Toggle setIgnoresMouseEvents on the underlying NSWindow.

    pywebview on macOS uses pyobjc; the NSWindow reference lives on the
    backend under .Cocoa.BrowserView's window.
    """
    try:
        # pywebview 4.x exposes a .webview attribute that is the NSWindow-owner
        # but the exact attribute is version-dependent. Try several fallbacks.
        ns_window = None
        candidates = (
            "window",  # many backends expose window directly
            "webview",  # pywebview Cocoa backend
            "native",  # occasionally used
        )
        for attr in candidates:
            obj = getattr(window, attr, None)
            if obj is None:
                continue
            inner = getattr(obj, "window", None) or obj
            if hasattr(inner, "setIgnoresMouseEvents_"):
                ns_window = inner
                break

        if ns_window is None:
            _log("macOS NSWindow lookup failed")
            return False

        ns_window.setIgnoresMouseEvents_(bool(enabled))
        return True
    except Exception as e:
        _log(f"macOS setIgnoresMouseEvents failed: {e}")
        return False


# ── Public API ────────────────────────────────────────────────────────────────


class ClickthroughController:
    """Stateful controller that remembers the platform window handle.

    Acquired once when the overlay window is realised, then used for
    every subsequent enable/disable call. Keeps the frontend-facing API
    boring: `controller.set(True)` / `controller.set(False)`.
    """

    def __init__(self, window=None):
        self._window = window
        self._hwnd: int | None = None
        self._platform = sys.platform
        self._last_state: bool | None = None

    # ── HWND discovery ────────────────────────────────────────────────────────

    def _resolve_hwnd(self) -> int | None:
        if self._hwnd is not None:
            return self._hwnd
        hwnd = _find_pywebview_hwnd() or _enum_pywebview_hwnd()
        if hwnd:
            self._hwnd = hwnd
            _log(f"HWND resolved: {hwnd}")
        return hwnd

    # ── Overlay style bootstrap ───────────────────────────────────────────────

    def apply_overlay_styles(self) -> None:
        """Call once after the window is realised to apply overlay exstyles.

        Historical note: we previously installed a Win32 LWA_COLORKEY here
        to get "real" per-pixel transparency on Windows. In practice the
        colour-key was ignored because WebView2 renders via
        DirectComposition rather than the HWND's layered-window
        compositor — the window stayed filled with the key colour instead
        of being see-through. The window is now kept small (pet-sized)
        so the residual background colour is unobtrusive, and we only
        apply the standard overlay exstyles here.
        """
        if self._platform.startswith("win"):
            hwnd = self._resolve_hwnd()
            if hwnd:
                _win32_apply_overlay_styles(hwnd)

    def use_window_shape(self) -> None:
        """Declare that the window is shaped by `set_window_shape` (below).

        A shaped window is only as big as the pet, and Windows hit-tests it by
        its shape, so whole-window click-through must stay off or petting
        would stop working.
        """
        self._keyed = True

    # ── Runtime toggle ────────────────────────────────────────────────────────

    def set(self, enabled: bool) -> bool:
        """Enable or disable click-through. Returns True on success."""
        if getattr(self, "_keyed", False):
            # Hit-testing is per-pixel via the transparency key; making the
            # whole window click-through would only break petting.
            enabled = False
        if self._last_state == enabled:
            return True
        self._last_state = enabled

        if self._platform.startswith("win"):
            hwnd = self._resolve_hwnd()
            if not hwnd:
                return False
            return _win32_set_clickthrough(hwnd, enabled)

        if self._platform == "darwin":
            if self._window is None:
                return False
            return _macos_set_clickthrough(self._window, enabled)

        # Linux: no portable click-through; we simply no-op.
        return False

    # ── State query ───────────────────────────────────────────────────────────

    @property
    def platform(self) -> str:
        return self._platform

    @property
    def hwnd(self) -> int | None:
        return self._hwnd


# ── Window shape ──────────────────────────────────────────────────────────────
#
# WebView2 cannot give a window per-pixel transparency, and colour keys do not
# apply to what it draws. What always works is the oldest trick there is: a
# window REGION. The frontend reports the pet's silhouette (plus any bubbles /
# panels currently showing) as a list of rectangles; we hand that to
# SetWindowRgn and Windows clips both drawing and mouse hit-testing to it.
# Result: no box around the pet, and clicks beside it reach the desktop.


def disable_system_backdrop(hwnd: int) -> None:
    """Turn off the Windows 11 Mica backdrop for this window.

    pywebview switches Mica on in dark mode (DWMWA_SYSTEMBACKDROP_TYPE = 2).
    DWM paints that backdrop over the whole window rectangle, ignoring the
    window region, which shows up as a solid dark box behind the pet. It also
    re-applies it whenever the system theme changes, so callers repeat this.
    """
    try:
        import ctypes
        value = ctypes.c_int(1)  # DWMSBT_NONE
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 38, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception as e:
        _log(f"backdrop disable failed: {e}")


def set_window_shape(hwnd: int, rects: list, scale_x: float = 1.0, scale_y: float = 1.0) -> bool:
    """Clip the window to the union of `rects` ([left, top, right, bottom] in
    page pixels). An empty list restores the full rectangle."""
    try:
        import ctypes
        from ctypes import wintypes

        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
        if not rects:
            user32.SetWindowRgn(wintypes.HWND(hwnd), None, True)
            return True

        class RGNDATAHEADER(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("iType", wintypes.DWORD),
                        ("nCount", wintypes.DWORD), ("nRgnSize", wintypes.DWORD),
                        ("rcBound", wintypes.RECT)]

        n = len(rects)
        buf = ctypes.create_string_buffer(ctypes.sizeof(RGNDATAHEADER) + n * ctypes.sizeof(wintypes.RECT))
        hdr = RGNDATAHEADER.from_buffer(buf)
        arr = (wintypes.RECT * n).from_buffer(buf, ctypes.sizeof(RGNDATAHEADER))
        l = t = 10 ** 6
        r = b = -(10 ** 6)
        for i, (x0, y0, x1, y1) in enumerate(rects):
            rc = (int(x0 * scale_x), int(y0 * scale_y),
                  int(round(x1 * scale_x + 0.49)), int(round(y1 * scale_y + 0.49)))
            arr[i] = wintypes.RECT(*rc)
            l, t, r, b = min(l, rc[0]), min(t, rc[1]), max(r, rc[2]), max(b, rc[3])
        hdr.dwSize = ctypes.sizeof(RGNDATAHEADER)
        hdr.iType = 1  # RDH_RECTANGLES
        hdr.nCount = n
        hdr.nRgnSize = 0
        hdr.rcBound = wintypes.RECT(l, t, r, b)
        gdi32.ExtCreateRegion.restype = wintypes.HANDLE
        gdi32.ExtCreateRegion.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        rgn = gdi32.ExtCreateRegion(None, len(buf), buf)
        if not rgn:
            return False
        # The system owns the region after a successful SetWindowRgn.
        return bool(user32.SetWindowRgn(wintypes.HWND(hwnd), rgn, True))
    except Exception as e:
        _log(f"window shape failed: {e}")
        return False
