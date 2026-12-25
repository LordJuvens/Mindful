"""
window_geometry.py: is a window that covers its monitor just an ordinary maximized one?

A framed window that is maximized on a monitor without a taskbar reaches a few pixels
over every edge, because Windows puts its resize border outside. By its rectangle alone
it looks like a fullscreen game. classify() tells the two apart, from values that were
read by somebody else (window_geometry_windows.py). It looks at nothing itself and imports
nothing of Mindful: tools/model_quality_live.py loads this file by its path.

The answer is about the shape of a window only. It never means that no game runs, and
nothing may be allowed because of it alone. Whatever is missing, malformed or doesn't
agree is COVERING_UNRESOLVED, which counts as fullscreen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

NONCOVERING = "noncovering"
COVERING_FRAMED_MAXIMIZED = "covering_framed_maximized"     # the only covering one that may be ordinary
COVERING_UNRESOLVED = "covering_unresolved"
COVERING_BORDERLESS = "covering_borderless"

WS_POPUP = 0x80000000               # what a borderless game has. An ordinary framed window doesn't
WS_CHILD = 0x40000000
WS_MINIMIZE = 0x20000000
WS_MAXIMIZE = 0x01000000
WS_CAPTION = 0x00C00000             # two bits, WS_BORDER and WS_DLGFRAME. One of them is no caption
WS_THICKFRAME = 0x00040000
SW_SHOWMAXIMIZED = 3

BASE_DPI = 96
MAX_DPI = 960
FRAME = 8                           # px at 96 dpi that Windows puts outside: resize frame 4 and padding 4
MAX_STARTED = 1e11                  # seconds since 1970, far beyond any real process


@dataclass(frozen=True, repr=False)     # no repr: it would show which window it is
class WindowFrame:
    """One look at one window. Rectangles are (left, top, right, bottom) in physical
    pixels of the virtual desktop, so they can be negative. What couldn't be read is None."""
    hwnd: object
    pid: object
    started: object
    cls: object
    style: object                   # GWL_STYLE, unsigned
    show: object                    # showCmd of GetWindowPlacement
    raw: object                     # GetWindowRect
    client: object                  # GetClientRect, on the screen
    frame: object                   # DWMWA_EXTENDED_FRAME_BOUNDS
    monitor: object
    work: object                    # the monitor without the taskbar
    dpi: object


def _whole(value, low, high) -> bool:
    return type(value) is int and low <= value <= high


def _rect(value) -> bool:
    return (type(value) is tuple and len(value) == 4 and all(_whole(v, -2**31, 2**31 - 1) for v in value)
            and value[0] < value[2] and value[1] < value[3])


def _beyond(outer, inner) -> tuple:
    """How far outer reaches over each edge of inner. Negative where it doesn't."""
    return inner[0] - outer[0], inner[1] - outer[1], outer[2] - inner[2], outer[3] - inner[3]


def covers(raw, monitor) -> bool:
    return all(edge >= 0 for edge in _beyond(raw, monitor))


def overscan_limit(dpi: int) -> int:
    """The most that an ordinary border puts outside, with 1 px for rounding."""
    return math.ceil(FRAME * dpi / BASE_DPI) + 1


def tolerance(dpi: int) -> int:
    return math.ceil(dpi / BASE_DPI)


def known(w) -> bool:
    """Whether it says which window of which process it is. Never raises: comparing also
    works for a whole number that is too big for a float, and is false for NaN."""
    return (type(w) is WindowFrame and _whole(w.hwnd, 1, 2**64 - 1) and _whole(w.pid, 1, 2**32 - 1)
            and type(w.started) in (int, float) and 0 <= w.started <= MAX_STARTED
            and type(w.cls) is str and bool(w.cls.strip()))


def classify(window) -> str:
    """One of the four words above."""
    if type(window) is not WindowFrame or not _rect(window.raw) or not _rect(window.monitor):
        return COVERING_UNRESOLVED          # it may cover the screen
    if not covers(window.raw, window.monitor):
        return NONCOVERING
    style = window.style
    if not _whole(style, 1, 2**32 - 1):
        return COVERING_UNRESOLVED
    if not style & (WS_CAPTION | WS_THICKFRAME):
        return COVERING_BORDERLESS          # also when it is maximized
    if (style & WS_CAPTION != WS_CAPTION or not style & WS_THICKFRAME or not style & WS_MAXIMIZE
            or style & (WS_POPUP | WS_MINIMIZE | WS_CHILD) or type(window.show) is not int or window.show != SW_SHOWMAXIMIZED):
        return COVERING_UNRESOLVED
    if (not known(window) or not _whole(window.dpi, BASE_DPI, MAX_DPI)
            or not all(map(_rect, (window.client, window.frame, window.work)))):
        return COVERING_UNRESOLVED
    if min(_beyond(window.monitor, window.work)) < 0:
        return COVERING_UNRESOLVED          # a work area outside its own monitor
    # What is drawn ends where the work area does, and only the border is outside it.
    if any(abs(edge) > tolerance(window.dpi) for shown in (window.client, window.frame) for edge in _beyond(shown, window.work)):
        return COVERING_UNRESOLVED
    if not all(1 <= edge <= overscan_limit(window.dpi) for edge in _beyond(window.raw, window.work)):
        return COVERING_UNRESOLVED
    return COVERING_FRAMED_MAXIMIZED


def steady(first, second) -> bool:
    """Two looks at exactly the same window, unchanged, and both ordinary maximized."""
    return (type(first) is WindowFrame and type(second) is WindowFrame and first == second
            and classify(first) == classify(second) == COVERING_FRAMED_MAXIMIZED)
