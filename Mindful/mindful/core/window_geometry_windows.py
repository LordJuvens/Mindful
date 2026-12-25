"""
window_geometry_windows.py: reads from Windows what is in front and what runs.

For two users: tools/model_quality_live.py, which loads this file by its path because the
offline builder runs in no process that has imported Mindful, and desktop_session.py. So
nothing of Mindful is imported here, and window_geometry.py is handed in as `geometry`.

Importing it reads nothing. It never reads a title, a picture, or the arguments of a
process, and writes nothing down. What it returns is private: names, PIDs and window
handles may not get into a log or a report. It decides nothing either.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

SHELL_CLASSES = frozenset(("Progman", "WorkerW", "Shell_TrayWnd"))
MAX_PROCESSES = 20_000
MAX_STARTED = 1e11                  # as in window_geometry.py
# (Toolhelp32, psutil): two names for the same thing, not an exemption. Both are still
# compared with the watched games.
SAME_PROCESS = frozenset((("[system process]", "system idle process"), ("memory compression", "memcompression")))


class Unknown(Exception):
    """Windows didn't tell, or not all of it. Fixed words only."""

    def __init__(self, message="", code=None):
        super().__init__(message)
        self.reason_code = code


# ── What runs ────────────────────────────────────────────────────────────────

class ProcessEntry(ctypes.Structure):
    """PROCESSENTRY32W, as documented by Microsoft."""
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


def toolhelp_kernel():
    """kernel32.dll with what read_toolhelp() needs."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for step in (kernel.Process32FirstW, kernel.Process32NextW):
        step.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        step.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def read_toolhelp(kernel, last_error, fail=Unknown) -> dict:
    """{pid: name} of one Toolhelp32 snapshot. It needs no access to the processes
    themselves, so protected ones have a name too. Anything odd raises fail(message, code)."""
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)      # TH32CS_SNAPPROCESS
    if snapshot in (None, 0, ctypes.c_void_p(-1).value):
        raise fail("native process inventory unavailable", "native_probe_unavailable")
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        found = {}
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            pid, name = entry.th32ProcessID, entry.szExeFile
            if pid in found or not name or len(found) >= MAX_PROCESSES:
                raise fail("native process inventory malformed", "incomplete_inventory")
            found[pid] = name
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        if last_error() != 18 or not found:     # ERROR_NO_MORE_FILES: the only good end
            raise fail("native process inventory incomplete", "incomplete_inventory")
        return found
    finally:
        kernel.CloseHandle(snapshot)


def process_rows(psutil, who) -> list:
    """(pid, name, started) of every process. who(pid) has to look anew each time."""
    found = []
    for pid in psutil.pids():
        try:
            name, started = who(pid)
        except psutil.NoSuchProcess:
            continue                            # then the PIDs don't agree
        except psutil.AccessDenied:
            name = started = None
        found.append((pid, name, started))
    return found


@dataclass(frozen=True)
class Inventory:
    """names: every name seen in any of the looks, also when they don't agree, so
    that a game is never lost with a discarded try. identities: (pid, started, name)
    of all readable processes, or None when the looks don't agree on every PID."""
    names: list
    identities: frozenset | None
    # In ordinary mode only: exact readable identities shared by both complete
    # native snapshots, after reconciling all observed process names. This is
    # NOT a complete process identity set and is never used for GPU attribution.
    ordinary_identities: frozenset | None = None


def _started(value) -> bool:
    return type(value) in (int, float) and 0 <= value <= MAX_STARTED


def ordinary_inventory_identities(before, rows, after):
    """Known-name reconciliation despite unrelated PID churn. No snapshot retry.
    Native readers must have completed; every snapshot must have named entries.
    A foreground identity must still be readable and shared by all three looks."""
    if not before or not after or not rows:
        return None
    if any(type(pid) is not int or pid < 0 or type(name) is not str or not name.strip()
           for snapshot in (before, after) for pid, name in snapshot.items()):
        return None
    shared = before.keys() & after.keys()
    if any(before[pid].casefold() != after[pid].casefold() for pid in shared):
        return None
    pids = [row[0] for row in rows]
    if any(type(pid) is not int or pid < 0 for pid in pids) or len(set(pids)) != len(pids):
        return None
    identities = set()
    for pid, name, started in rows:
        native = [snapshot[pid] for snapshot in (before, after) if pid in snapshot]
        if name is None or (type(name) is str and name == ""):
            # Protected process name can only be supplied by both agreeing native snapshots.
            if pid not in shared:
                return None
            continue
        if type(name) is not str or not name.strip():
            return None
        name = name.casefold()
        for value in native:
            pair = (value.casefold(), name)
            if pair[0] != pair[1] and pair not in SAME_PROCESS:
                return None
        if pid not in shared and not _started(started):
            return None                         # any transient psutil row needs a known readable identity
        if pid in shared and _started(started):
            identities.add((pid, started, name))
    return frozenset(identities)


def merge_inventory(before, rows, after, normal_desktop=False) -> Inventory:
    """before/after: Toolhelp32 snapshots around rows, the (pid, name, started) of
    psutil, where None or "" is an unreadable name. Such a name comes from Toolhelp32,
    and only when both snapshots give the same. A PID that came, went or changed its
    name meanwhile, or that only one side knows, makes everything unknown."""
    names = [n for n in (*before.values(), *(row[1] for row in rows), *after.values()) if isinstance(n, str) and n]
    unknown = Inventory(names, None)
    pids = [row[0] for row in rows]
    if not pids or len(set(pids)) != len(pids) or not before.keys() == after.keys() == set(pids):
        if normal_desktop is True:
            return Inventory(names, None, ordinary_inventory_identities(before, rows, after))
        return unknown
    identities = set()
    for pid, name, started in rows:
        native = before[pid]
        if not isinstance(native, str) or not native or not isinstance(after[pid], str) or native.casefold() != after[pid].casefold():
            return unknown
        if name is not None and not isinstance(name, str):
            return unknown
        if name:
            pair = (native.casefold(), name.casefold())
            if pair[0] != pair[1] and pair not in SAME_PROCESS:
                return unknown
            if _started(started):
                identities.add((pid, started, name.casefold()))
    return Inventory(names, frozenset(identities))


# ── What is in front ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class FrameCalls:
    """What pywin32 doesn't have. Both raise when Windows can't tell."""
    frame_bounds: object            # hwnd -> (left, top, right, bottom) as the compositor draws it
    dpi: object                     # hwnd -> int


def frame_calls(dwm, user) -> FrameCalls:
    """FrameCalls of dwmapi.dll and user32.dll."""
    dwm.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    dwm.DwmGetWindowAttribute.restype = ctypes.c_long       # HRESULT
    user.GetDpiForWindow.argtypes = (wintypes.HWND,)
    user.GetDpiForWindow.restype = wintypes.UINT

    def frame_bounds(hwnd):
        rect = wintypes.RECT()
        if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:    # DWMWA_EXTENDED_FRAME_BOUNDS
            raise OSError("frame bounds unavailable")
        return rect.left, rect.top, rect.right, rect.bottom

    return FrameCalls(frame_bounds, user.GetDpiForWindow)   # 0 for no window, which is no valid DPI


def windows_frame_calls() -> FrameCalls | None:
    """None when this Windows doesn't have them. Then a covering window stays fullscreen."""
    try:
        return frame_calls(ctypes.WinDLL("dwmapi"), ctypes.WinDLL("user32"))
    except (OSError, AttributeError):
        return None


def read_frame(geometry, gui, api, process, calls, hwnd, started):
    """One look at the shape of a window. Reads no title and no content."""
    left, top, right, bottom = gui.GetClientRect(hwnd)
    info = api.GetMonitorInfo(api.MonitorFromWindow(hwnd))
    return geometry.WindowFrame(
        hwnd=hwnd, pid=process.GetWindowThreadProcessId(hwnd)[1], started=started, cls=gui.GetClassName(hwnd),
        style=gui.GetWindowLong(hwnd, -16) & 0xFFFFFFFF,    # GWL_STYLE, which pywin32 gives with a sign
        show=gui.GetWindowPlacement(hwnd)[1], raw=tuple(gui.GetWindowRect(hwnd)),
        client=(*gui.ClientToScreen(hwnd, (left, top)), *gui.ClientToScreen(hwnd, (right, bottom))),
        frame=tuple(calls.frame_bounds(hwnd)), monitor=tuple(info["Monitor"]), work=tuple(info["Work"]), dpi=calls.dpi(hwnd))


def framed_window(geometry, gui, api, process, calls, hwnd, started):
    """The frame when two looks agree that it is an ordinary maximized window. Anything
    else, also any failure, is None, and then the window stays fullscreen."""
    try:
        first, second = (read_frame(geometry, gui, api, process, calls, hwnd, started) for _ in range(2))
        return second if geometry.steady(first, second) else None
    except Exception:
        return None


@dataclass(frozen=True)
class Foreground:
    """For the evaluation, which allows by name and class."""
    cls: str
    name: str
    fullscreen: bool
    pid: int
    started: float
    stable: bool = True     # False: it changed or failed while reading. Then it can only be a reason to stop.
    later: str = ""         # another name that the same PID had at the end
    # In ordinary mode only, of a window that covers its monitor: geometry.WindowFrame, when
    # two looks agreed. fullscreen stays what the rectangle alone says. None is no evidence.
    frame: object = None


def read_foreground(geometry, gui, api, process, who, errors=(), calls=None) -> Foreground | None:
    """None only without a window. It is stable when it was one and the same window
    and process from beginning to end. Otherwise, also after one of these errors, it
    still tells what was seen: a game that just left must not be forgotten.
    who(pid) gives a name and starting time. Reads no title. calls: FrameCalls, for
    ordinary mode only; without it nothing more than the rectangle is looked at."""
    hwnd = gui.GetForegroundWindow()
    if not hwnd:
        return None
    cls = name = later = ""
    covers = stable = False
    pid, started, frame = 0, 0.0, None
    try:
        cls = gui.GetClassName(hwnd)
        raw = tuple(gui.GetWindowRect(hwnd))
        monitor = tuple(api.GetMonitorInfo(api.MonitorFromWindow(hwnd))["Monitor"])
        if not geometry._rect(raw) or not geometry._rect(monitor):
            return Foreground(cls, "", True, 0, 0.0, False)
        covers = geometry.covers(raw, monitor)
        _, pid = process.GetWindowThreadProcessId(hwnd)
        name, started = who(pid)
        if covers and calls is not None:
            frame = framed_window(geometry, gui, api, process, calls, hwnd, started)
        again = who(pid)
        if again[0] != name:
            later = again[0]
        stable = (again == (name, started) and process.GetWindowThreadProcessId(hwnd)[1] == pid
                  and gui.GetForegroundWindow() == hwnd)
    except errors:
        pass
    # The desktop itself covers the screen too. Without a name it is no evidence yet.
    full = covers and not (cls in SHELL_CLASSES and name.casefold() in ("", "explorer.exe"))
    return Foreground(cls, name, full, pid, started, stable, later, frame)


@dataclass(frozen=True, repr=False)
class Sample:
    """For a session: the whole window in front, whatever its shape, and its program."""
    frame: object           # geometry.WindowFrame, or None unless two looks agreed on everything
    image: object           # what image() gave, or None likewise
    names: tuple            # every name seen, also when the looks didn't agree


def read_sample(geometry, gui, api, process, calls, who, image) -> Sample:
    """Two looks at the window in front. Which process it is, when that started and which
    file it runs are read anew in both. who(pid): name and starting time. image(pid): the
    file. Never raises: whatever fails or differs gives a Sample without a frame."""
    names = []
    try:
        hwnd = gui.GetForegroundWindow()
        looks = []
        for _ in range(2 if hwnd else 0):
            pid = process.GetWindowThreadProcessId(hwnd)[1]
            name, started = who(pid)
            names.append(name)
            file = image(pid)
            frame = read_frame(geometry, gui, api, process, calls, hwnd, started)
            if frame.pid != pid or not geometry.known(frame):
                break
            looks.append((frame, name, file))
        if len(looks) == 2 and looks[0] == looks[1] and gui.GetForegroundWindow() == hwnd:
            final_pid = process.GetWindowThreadProcessId(hwnd)[1]
            final_name, final_started = who(final_pid)
            names.append(final_name)
            final_image = image(final_pid)
            if (type(final_pid) is int and final_pid == frame.pid and _started(final_started)
                    and type(final_name) is str and (final_name, final_started) == (name, started)
                    and final_image == file and final_name.casefold() == file.name.casefold()
                    and gui.GetClassName(hwnd) == frame.cls and gui.GetForegroundWindow() == hwnd
                    and process.GetWindowThreadProcessId(hwnd)[1] == final_pid):
                return Sample(frame, file, tuple(names))
    except Exception:
        pass
    return Sample(None, None, tuple(names))
