"""
geometry.py — Detect primary display geometry for Mindful's overlay window.

Mindful renders as a wide, thin strip docked to the bottom of the primary
display. To position it we need:

  width   → full width of the primary monitor
  height  → fixed (DEFAULT_HEIGHT, configurable via env)
  x, y    → bottom-left of the primary work area

The work area excludes the Windows taskbar / macOS dock where possible, so
the pet sits above rather than behind the shelf.

Every function returns sensible fallbacks if the native query fails — the
overlay will still appear, just on a 1920×1080 rectangle instead of the
actual monitor.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass

# ── Defaults ──────────────────────────────────────────────────────────────────

_FALLBACK_WIDTH = 1920
_FALLBACK_HEIGHT = 1080

# Overlay band height (px) — sized to fit sprite + speech bubble comfortably.
# Only used when neither PET_MODE nor FULLSCREEN_OVERLAY are on.
DEFAULT_OVERLAY_HEIGHT = int(os.environ.get("MINDFUL_OVERLAY_HEIGHT", "240"))

# Pet mode — a small floating window that only contains the sprite plus a
# little headroom for the speech bubble. This is now the default because:
#
#   • WebView2 on Windows won't honour per-pixel alpha OR the Win32
#     colour-key trick (it composites via DirectComposition, bypassing
#     the HWND's layered-window path). Every "transparent" overlay ends
#     up showing a visible rectangle — and a fullscreen rectangle is
#     catastrophic, covering the whole desktop.
#   • A small pet-sized rectangle sits unobtrusively at the bottom of
#     the screen. Even if WebView2 paints an opaque background, the user
#     only sees a small card, not a wall across the monitor.
#   • The window grows to chat-panel size only when the user clicks the
#     sprite (via ``/api/window/resize``), then shrinks back on close.
PET_MODE = os.environ.get("MINDFUL_OVERLAY_PET", "1") == "1"

# Collapsed "just the egg" window size. Tall enough that the speech bubble
# above the 128 px sprite has some room to land. The window is cut to the pet's
# outline, so the spare room is neither visible nor in the way of clicks. Keep
# the width at 320 or less: the page takes anything wider for the chat window.
PET_WIDTH  = int(os.environ.get("MINDFUL_PET_WIDTH",  "260"))
PET_HEIGHT = int(os.environ.get("MINDFUL_PET_HEIGHT", "340"))

# Expanded size used while the chat panel is open.
EXPANDED_WIDTH  = int(os.environ.get("MINDFUL_EXPANDED_WIDTH",  "460"))
EXPANDED_HEIGHT = int(os.environ.get("MINDFUL_EXPANDED_HEIGHT", "640"))

# Legacy fullscreen mode. Off by default now that pet mode is the norm;
# flip MINDFUL_OVERLAY_FULLSCREEN=1 to get the old behaviour back.
FULLSCREEN_OVERLAY = os.environ.get("MINDFUL_OVERLAY_FULLSCREEN", "0") == "1"


@dataclass(frozen=True)
class OverlayGeometry:
    """Final computed geometry for the overlay window."""

    x: int
    y: int
    width: int
    height: int
    screen_width: int
    screen_height: int


# ── Native queries ────────────────────────────────────────────────────────────


def _windows_work_area() -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) of the primary monitor work area.

    Work area excludes the taskbar on Windows, so the pet sits above it.
    Returns None if pywin32/ctypes fails.
    """
    try:
        import ctypes
        from ctypes import wintypes

        # SPI_GETWORKAREA = 0x0030
        rect = wintypes.RECT()
        ok = ctypes.windll.user32.SystemParametersInfoW(
            0x0030, 0, ctypes.byref(rect), 0
        )
        if not ok:
            return None
        return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        return None


def _windows_primary_size() -> tuple[int, int] | None:
    """Return (width, height) of the primary monitor via GetSystemMetrics."""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        # SM_CXSCREEN=0, SM_CYSCREEN=1
        try:
            user32.SetProcessDPIAware()  # best-effort, safe to ignore errors
        except Exception:
            pass
        w = user32.GetSystemMetrics(0)
        h = user32.GetSystemMetrics(1)
        if w and h:
            return int(w), int(h)
    except Exception:
        pass
    return None


def _macos_primary_size() -> tuple[int, int] | None:
    """Return (width, height) of the main display on macOS via Quartz."""
    try:
        from AppKit import NSScreen  # type: ignore

        main = NSScreen.mainScreen()
        if main is None:
            return None
        frame = main.frame()
        return int(frame.size.width), int(frame.size.height)
    except Exception:
        pass

    try:
        # Fallback via Quartz
        from Quartz import CGDisplayPixelsWide, CGDisplayPixelsHigh, CGMainDisplayID  # type: ignore

        did = CGMainDisplayID()
        return int(CGDisplayPixelsWide(did)), int(CGDisplayPixelsHigh(did))
    except Exception:
        return None


def _linux_primary_size() -> tuple[int, int] | None:
    """Best-effort primary screen size on Linux via tkinter."""
    try:
        import tkinter

        root = tkinter.Tk()
        try:
            root.withdraw()
            w = root.winfo_screenwidth()
            h = root.winfo_screenheight()
            return int(w), int(h)
        finally:
            try:
                root.destroy()
            except Exception:
                pass
    except Exception:
        return None


# ── Public helpers ────────────────────────────────────────────────────────────


def primary_screen_size() -> tuple[int, int]:
    """Return (width, height) of the primary monitor.

    Falls back to 1920×1080 if native queries fail.
    """
    if sys.platform.startswith("win"):
        size = _windows_primary_size()
        if size:
            return size
    elif sys.platform == "darwin":
        size = _macos_primary_size()
        if size:
            return size
    else:
        size = _linux_primary_size()
        if size:
            return size
    return _FALLBACK_WIDTH, _FALLBACK_HEIGHT


def _bottom_center(width: int, height: int) -> tuple[int, int]:
    """Return (x, y) that centres a (width, height) rect at the bottom.

    Prefers Windows work-area so the window lands above the taskbar; falls
    back to the raw primary-display height otherwise.
    """
    screen_w, screen_h = primary_screen_size()
    bottom = screen_h

    if sys.platform.startswith("win"):
        work = _windows_work_area()
        if work:
            _, _, right, work_bottom = work
            screen_w = right  # respect the primary monitor's right edge
            bottom = work_bottom

    x = max(0, (screen_w - width) // 2)
    # Leave a 12px gap so the window floats just above the taskbar edge.
    y = max(0, bottom - height - 12)
    return x, y


def overlay_geometry(
    height: int | None = None,
    fullscreen: bool | None = None,
    pet: bool | None = None,
) -> OverlayGeometry:
    """Compute the overlay window geometry.

    Three modes, in the order we try them:

      • Pet (default): a small floating rectangle anchored at the bottom
        centre of the primary monitor. Just big enough for the sprite
        plus a little room for the speech bubble above. The window grows
        to ``EXPANDED_WIDTH`` × ``EXPANDED_HEIGHT`` when the user opens
        the chat panel (see ``/api/window/resize``) and shrinks back on
        close.

      • Fullscreen (legacy): the whole primary monitor. Only useful on
        platforms that support real per-pixel alpha — otherwise this
        paints a visible rectangle across the entire desktop.

      • Band (legacy): a thin horizontal strip across the bottom of the
        work area.

    Args:
        height:      Band height in px. Ignored in pet / fullscreen modes.
        fullscreen:  Force fullscreen mode. Defaults to ``FULLSCREEN_OVERLAY``.
        pet:         Force pet mode. Defaults to ``PET_MODE``. Pet wins over
                     fullscreen when both are set.

    Returns:
        OverlayGeometry with x, y, width, height (plus screen dims for debug).
    """
    if pet is None:
        pet = PET_MODE
    if fullscreen is None:
        fullscreen = FULLSCREEN_OVERLAY
    if height is None:
        height = DEFAULT_OVERLAY_HEIGHT

    screen_w, screen_h = primary_screen_size()

    if pet:
        # Small rectangle, centred along the bottom — the "sleeping egg"
        # posture. Grows on chat-panel open via the resize API.
        x, y = _bottom_center(PET_WIDTH, PET_HEIGHT)
        return OverlayGeometry(
            x=x,
            y=y,
            width=PET_WIDTH,
            height=PET_HEIGHT,
            screen_width=screen_w,
            screen_height=screen_h,
        )

    if fullscreen:
        # Cover the entire screen. Only advisable when per-pixel alpha is
        # actually working on the host platform.
        return OverlayGeometry(
            x=0,
            y=0,
            width=screen_w,
            height=screen_h,
            screen_width=screen_w,
            screen_height=screen_h,
        )

    # Band mode: full width, band height, anchored to bottom of full screen.
    # On Windows we prefer the work-area bottom (excludes taskbar).
    x = 0
    y = screen_h - height
    width = screen_w

    if sys.platform.startswith("win"):
        work = _windows_work_area()
        if work:
            left, top, right, bottom = work
            x = left
            y = bottom - height
            width = right - left

    return OverlayGeometry(
        x=x,
        y=y,
        width=width,
        height=height,
        screen_width=screen_w,
        screen_height=screen_h,
    )


def expanded_geometry() -> OverlayGeometry:
    """Return the expanded (chat-panel open) window rectangle.

    Bottom-centre anchored just like pet mode, but taller and wider so the
    chat transcript has room to breathe.
    """
    screen_w, screen_h = primary_screen_size()
    x, y = _bottom_center(EXPANDED_WIDTH, EXPANDED_HEIGHT)
    return OverlayGeometry(
        x=x,
        y=y,
        width=EXPANDED_WIDTH,
        height=EXPANDED_HEIGHT,
        screen_width=screen_w,
        screen_height=screen_h,
    )


def pet_geometry() -> OverlayGeometry:
    """Return the collapsed (pet-only) window rectangle. Same as the
    default ``overlay_geometry()`` when ``PET_MODE`` is enabled."""
    screen_w, screen_h = primary_screen_size()
    x, y = _bottom_center(PET_WIDTH, PET_HEIGHT)
    return OverlayGeometry(
        x=x,
        y=y,
        width=PET_WIDTH,
        height=PET_HEIGHT,
        screen_width=screen_w,
        screen_height=screen_h,
    )
