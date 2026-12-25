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

Only Mindful's own window is ever changed. On Windows its handle comes from the
pywebview window that app.py binds, never from searching the desktop, and every
change first checks that the handle belongs to this process. When that can't be
told, nothing happens.
"""

from __future__ import annotations

import ctypes
import math
import os
import sys
import threading

# Windows constants
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_TOPMOST = 0x00000008
_WS_EX_NOACTIVATE = 0x08000000
_LWA_ALPHA = 0x00000002
_LWA_COLORKEY = 0x00000001

# As far as the source tells, the styles of apply_overlay_styles() never reached the
# pet's window: the old search could only match windows of other programs. Now that
# the right one is found, they may be new there. If the chat box doesn't get the
# keyboard any more, NOACTIVATE is the first to suspect: MINDFUL_OVERLAY_STYLES=0.
OVERLAY_STYLES = os.environ.get("MINDFUL_OVERLAY_STYLES", "1") != "0"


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


_user32 = None


def _api():
    """user32 with the types this module needs. Its own copy, because the one in
    ctypes.windll is shared with pywebview, which may set other types."""
    global _user32
    if _user32 is None:
        from ctypes import wintypes

        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        dll.GetWindowThreadProcessId.restype = wintypes.DWORD
        # 32-bit Windows has no ...Ptr versions
        ptr = "Ptr" if ctypes.sizeof(ctypes.c_void_p) == 8 else ""
        dll.get_long, dll.set_long = getattr(dll, f"GetWindowLong{ptr}W"), getattr(dll, f"SetWindowLong{ptr}W")
        dll.get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        dll.set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        dll.get_long.restype = dll.set_long.restype = ctypes.c_ssize_t
        dll.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
        dll.SetLayeredWindowAttributes.restype = wintypes.BOOL
        for look in (dll.GetClientRect, dll.GetWindowRgnBox):
            look.argtypes, look.restype = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], ctypes.c_int
        _user32 = dll
    return _user32


def _is_ours(hwnd) -> bool:
    """Does this window exist, and did this process make it? Not knowing means no."""
    try:
        if not isinstance(hwnd, int) or hwnd <= 0:
            return False
        owner = ctypes.c_ulong()
        thread = _api().GetWindowThreadProcessId(hwnd, ctypes.byref(owner))     # 0: no such window
        return bool(thread) and owner.value == os.getpid()
    except Exception as e:
        _log(f"could not tell whose window it is: {e}")
        return False


def _native_hwnd(window) -> int | None:
    """The handle of this very pywebview window, or None."""
    try:
        form = getattr(window, "native", None)
        # Asking for the Handle of a form that has none would make one, on this thread.
        if form is None or form.IsDisposed or not form.IsHandleCreated:
            return None
        hwnd = int(form.Handle.ToInt64())
    except Exception as e:
        _log(f"no window handle: {e}")
        return None
    return hwnd if _is_ours(hwnd) else None


def _make_opaque(hwnd: int) -> bool:
    try:
        return _is_ours(hwnd) and bool(_api().SetLayeredWindowAttributes(hwnd, 0, 255, _LWA_ALPHA))
    except Exception as e:
        _log(f"opacity failed: {e}")
        return False


def _change_exstyle(hwnd: int, add: int = 0, remove: int = 0) -> bool:
    """True when the window has the wanted styles afterwards. Changes nothing when it
    has them already."""
    try:
        if not _is_ours(hwnd):
            return False
        api = _api()
        # Both calls can rightly give 0. Only the error code tells that from a failure.
        ctypes.set_last_error(0)
        current = api.get_long(hwnd, _GWL_EXSTYLE)
        if not current and ctypes.get_last_error():
            return False
        new = (current | add) & ~remove
        if new == current:
            return True
        if not _is_ours(hwnd):          # it may have gone while we read it
            return False
        ctypes.set_last_error(0)
        if not api.set_long(hwnd, _GWL_EXSTYLE, new) and ctypes.get_last_error():
            _log(f"win32 style update failed: error {ctypes.get_last_error()}")
            return False
        # A window that becomes layered can stay invisible until it gets an opacity.
        if new & ~current & _WS_EX_LAYERED and not _make_opaque(hwnd):
            _log("no opacity for the layered window, so its styles are put back")
            if _is_ours(hwnd):
                api.set_long(hwnd, _GWL_EXSTYLE, current)
            return False
        return True
    except Exception as e:
        _log(f"win32 style update failed: {e}")
        return False


def _win32_set_clickthrough(hwnd: int, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT on Mindful's own window. False on any failure.

    LAYERED belongs to click-through only, so switching it off doesn't add it."""
    if enabled:
        return _change_exstyle(hwnd, add=_WS_EX_LAYERED | _WS_EX_TRANSPARENT)
    return _change_exstyle(hwnd, remove=_WS_EX_TRANSPARENT)


def _win32_apply_overlay_styles(hwnd: int, keyboard_input: bool = False) -> bool:
    """Keep the passive overlay non-activating; allow ordinary clicks on input panels.

    This only changes eligibility for activation, never sets foreground focus.
    """
    overlay = _WS_EX_LAYERED | _WS_EX_TOOLWINDOW | _WS_EX_TOPMOST
    if keyboard_input:
        return _change_exstyle(hwnd, add=overlay, remove=_WS_EX_NOACTIVATE)
    return _change_exstyle(hwnd, add=overlay | _WS_EX_NOACTIVATE)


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
    if not _is_ours(hwnd):
        return False
    try:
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
    """Click-through for the pywebview window it is bound to (`_window`).

    Keeps the frontend-facing API boring: `controller.set(True)` /
    `controller.set(False)`. It remembers neither the handle nor what it did last:
    Windows can make the window anew, with another handle and without the styles.
    Asking again costs a few microseconds.
    """

    def __init__(self, window=None):
        self._window = window
        self._platform = sys.platform
        self._overlay = False           # wants the overlay styles
        self._keyboard_input = False    # an input panel is visible; never force focus
        self._style_lock = threading.RLock()

    # ── HWND discovery ────────────────────────────────────────────────────────

    def _resolve_hwnd(self) -> int | None:
        return _native_hwnd(self._window)

    # ── Overlay style bootstrap ───────────────────────────────────────────────

    def apply_overlay_styles(self) -> None:
        """Call once after the window is realised to apply overlay exstyles. Does
        nothing unless OVERLAY_STYLES is on; see there. `set` repeats it, for a window
        that was made anew.

        Historical note: we previously installed a Win32 LWA_COLORKEY here
        to get "real" per-pixel transparency on Windows. In practice the
        colour-key was ignored because WebView2 renders via
        DirectComposition rather than the HWND's layered-window
        compositor — the window stayed filled with the key colour instead
        of being see-through. The window is now kept small (pet-sized)
        so the residual background colour is unobtrusive, and we only
        apply the standard overlay exstyles here.
        """
        with self._style_lock:
            self._overlay = OVERLAY_STYLES
            if self._overlay and self._platform.startswith("win"):
                hwnd = self._resolve_hwnd()
                if hwnd:
                    _win32_apply_overlay_styles(hwnd, self._keyboard_input)

    def set_keyboard_input(self, enabled: bool) -> bool:
        """Allow ordinary click-to-focus while a text panel is open.
        Never force activation; the owner must click. Keep state for recreation.
        """
        with self._style_lock:
            self._keyboard_input = bool(enabled)
            if not self._platform.startswith("win") or not self._overlay:
                return True
            hwnd = self._resolve_hwnd()
            return bool(hwnd and _win32_apply_overlay_styles(hwnd, self._keyboard_input))

    def use_window_shape(self) -> None:
        """Declare that the window is shaped by `set_window_shape` (below).

        A shaped window is only as big as the pet, and Windows hit-tests it by
        its shape, so whole-window click-through must stay off or petting
        would stop working.
        """
        self._keyed = True

    # ── Runtime toggle ────────────────────────────────────────────────────────

    def set(self, enabled: bool) -> bool:
        with self._style_lock:
            return self._set(enabled)

    def _set(self, enabled: bool) -> bool:
        """Enable or disable click-through. Returns True on success, so not when the
        overlay styles are wanted and failed. The next call tries those again."""
        if getattr(self, "_keyed", False):
            # Hit-testing is per-pixel via the transparency key; making the
            # whole window click-through would only break petting.
            enabled = False

        if self._platform.startswith("win"):
            hwnd = self._resolve_hwnd()
            if not hwnd:
                return False
            styled = not self._overlay or _win32_apply_overlay_styles(hwnd, self._keyboard_input)
            switched = _win32_set_clickthrough(hwnd, enabled)      # also when the styles failed
            return styled and switched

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
        return self._resolve_hwnd()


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
    if not _is_ours(hwnd):
        return
    try:
        value = ctypes.c_int(1)  # DWMSBT_NONE
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 38, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception as e:
        _log(f"backdrop disable failed: {e}")


def _system_backdrop_disabled(hwnd: int) -> bool:
    """Only skip a periodic backdrop write when Windows confirms DWMSBT_NONE."""
    if not _is_ours(hwnd):
        return False
    try:
        value = ctypes.c_int()
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            ctypes.c_void_p(hwnd), 38, ctypes.byref(value), ctypes.sizeof(value)
        )
        return result == 0 and value.value == 1
    except Exception:
        return False  # preserve the previous setter on unsupported/failed queries


def startup_shape(width: int, height: int) -> list:
    """An egg-sized oval at the bottom centre of a ``width`` x ``height`` window.

    Used until the page has loaded and reports the pet's real outline, so that
    starting up never flashes the whole window rectangle.
    """
    rx, ry = width * 0.14, height * 0.14
    cx, cy = width / 2, height - height * 0.05 - ry
    rects = []
    for y in range(math.ceil(cy - ry), math.floor(cy + ry)):
        half = rx * math.sqrt(max(0.0, 1 - ((y + 0.5 - cy) / ry) ** 2))
        if half >= 0.5:
            rects.append([cx - half, y, cx + half, y + 1])
    return rects


def apply_startup_shape(hwnd: int) -> bool:
    """Cut the window to ``startup_shape``. Safe to call before the page loads."""
    if not _is_ours(hwnd):
        return False
    try:
        from ctypes import wintypes
        rc = wintypes.RECT()
        if not ctypes.windll.user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rc)):
            return False
        rects = startup_shape(rc.right, rc.bottom)
        return bool(rects) and set_window_shape(hwnd, rects)
    except Exception as e:
        _log(f"startup shape failed: {e}")
        return False


def _sound(rects: list, scale_x: float, scale_y: float) -> bool:
    """Whether these can be made into a region. Windows' own rectangles have 32
    bits, and ctypes cuts off what is larger without a word."""
    if not all(math.isfinite(s) and s > 0 for s in (scale_x, scale_y)):
        return False
    return all(len(r) == 4 and all(math.isfinite(v) for v in r) and r[0] < r[2] and r[1] < r[3]
               and max(abs(r[0]), abs(r[2])) * scale_x < 10 ** 6 and max(abs(r[1]), abs(r[3])) * scale_y < 10 ** 6 for r in rects)


def set_window_shape(hwnd: int, rects: list, scale_x: float = 1.0, scale_y: float = 1.0, still=lambda: True) -> bool:
    """Clip the window to the union of `rects` ([left, top, right, bottom] in
    page pixels). An empty list restores the full rectangle. Refuses a window that
    isn't Mindful's own; the caller may have kept an old handle.

    still: asked right before the change, whether it is still wanted for this handle."""
    if not _is_ours(hwnd):
        return False
    try:
        if not _sound(rects, scale_x, scale_y):
            return False
        from ctypes import wintypes

        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
        if not rects:
            return bool(still() and _is_ours(hwnd) and user32.SetWindowRgn(wintypes.HWND(hwnd), None, True))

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
            # Outwards to whole pixels; the 0.01 keeps rounding noise from
            # adding a stray one.
            rc = (math.floor(x0 * scale_x + 0.01), math.floor(y0 * scale_y + 0.01),
                  math.ceil(x1 * scale_x - 0.01), math.ceil(y1 * scale_y - 0.01))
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
        # The system owns the region after a successful SetWindowRgn, and only then.
        taken = False
        try:
            taken = still() and _is_ours(hwnd) and bool(user32.SetWindowRgn(wintypes.HWND(hwnd), rgn, True))
        finally:
            if not taken:
                gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
                gdi32.DeleteObject(rgn)
        return taken
    except Exception as e:
        _log(f"window shape failed: {e}")
        return False


class WindowShaper:
    """Keeps the pet's own window cut to its outline, also when Windows made that
    window anew. It looks up the handle at every call and keeps none to act on."""

    BACKDROP_EVERY = 200            # Windows can put the backdrop back, see disable_system_backdrop

    def __init__(self, bound):
        """bound: returns the pywebview window that is in use now, or None."""
        self._bound = bound
        self._plain = (None, None)  # the window and handle whose backdrop is off; only to compare with
        # The window that is meant to have no shape, with None. Or the window and handle
        # that seem to have none right after getting one, so that asking is no use.
        self._quiet = (None, None)
        self._calls = 0

    def shaped(self) -> bool | None:
        """False: the window lost its shape, so send it again. A window made anew has
        none, also when it got the same number. None: there is no window, it is meant
        to have no shape, or it can't be told. Then there is nothing to send."""
        if not sys.platform.startswith("win"):
            return None
        window = self._bound()
        hwnd = _native_hwnd(window)
        if hwnd is None or self._quiet[0] is window and self._quiet[1] in (None, hwnd):
            return None
        return self._has_region(hwnd)

    @staticmethod
    def _has_region(hwnd: int) -> bool | None:
        try:
            from ctypes import wintypes
            return _api().GetWindowRgnBox(hwnd, ctypes.byref(wintypes.RECT())) != 0      # 0: no region
        except Exception as e:
            _log(f"could not tell whether the window has a shape: {e}")
            return None

    def apply(self, rects: list, inner_w: float, inner_h: float) -> bool:
        """rects are in the pixels of a page of inner_w x inner_h. False: nothing was
        cut, try again later."""
        if not sys.platform.startswith("win"):
            return False
        window = self._bound()
        hwnd = _native_hwnd(window)
        if hwnd is None:
            return False

        def still() -> bool:
            return self._bound() is window and _native_hwnd(window) == hwnd

        try:
            from ctypes import wintypes
            if not all(math.isfinite(v) and v > 0 for v in (inner_w, inner_h)):
                return False
            client = wintypes.RECT()
            if not _api().GetClientRect(hwnd, ctypes.byref(client)) or client.right <= 0 or client.bottom <= 0:
                return False                # minimised, or gone
            scale_x, scale_y = client.right / inner_w, client.bottom / inner_h
            if not _sound(rects, scale_x, scale_y):
                return False
            known = self._plain[0] is window and self._plain[1] == hwnd and self._has_region(hwnd) is not False
            if not still():                 # last, because looking took a moment too
                return False
            if not known:
                disable_system_backdrop(hwnd)
            elif self._calls % self.BACKDROP_EVERY == 0:
                disabled = _system_backdrop_disabled(hwnd)
                if not still():
                    return False
                if not disabled:
                    disable_system_backdrop(hwnd)
            self._calls += 1
            done = set_window_shape(hwnd, rects, scale_x, scale_y, still)
            self._plain = (window, hwnd) if done else (None, None)
            if done:
                if not rects:
                    self._quiet = (window, None)
                elif not self._has_region(hwnd) and still():
                    self._quiet = (window, hwnd)
                else:
                    self._quiet = (None, None)
            return done
        except Exception as e:
            _log(f"window shape failed: {e}")
            return False
