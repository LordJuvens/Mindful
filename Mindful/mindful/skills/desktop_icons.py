"""
desktop_icons.py — Learning to pick up and move real desktop icons.

This is the being's first skill that reaches out and touches the user's actual
world: it can gently pick up a desktop icon and set it down a little way off,
and — crucially — put it back exactly where it was. It is the literal "pick
them up and move them around" ability, made safe.

How it stays safe (this is the whole design):

  • Permission first. Nothing real happens until the user grants the
    `desktop_icons` permission. Before that, "practice" means *observing* the
    layout (read-only) — the being learns where icons are without moving any.

  • Never move what it can't put back. A real move only happens if the icon's
    original position was successfully read first. The original position is
    returned as an undo token and logged by the SkillManager, so every move is
    reversible — and the UI offers a one-click "put everything back".

  • Gentle and bounded. Moves are small nudges (a few dozen pixels), one icon
    at a time, scaled by proficiency. No mass rearrangement, no deletion, no
    renaming — it can only change *where an icon sits*.

  • Degrades to imagination. Off Windows, or if the desktop list-view can't be
    reached, practice falls back to a harmless simulated rep so the skill still
    exists and the being still "plays" — it just doesn't move anything real.

The Windows implementation talks to the desktop's SysListView32 via the Win32
messaging API (LVM_GETITEMPOSITION / LVM_SETITEMPOSITION). Reading an icon's
position is a cross-process operation, so it allocates a POINT in Explorer's
address space, asks for the position, and reads it back. Setting a position is
a direct message. Everything is wrapped so a failure anywhere falls back to
simulation rather than raising.
"""

from __future__ import annotations

import random
import sys
from typing import Optional

from mindful.skills.base import PracticeContext, PracticeResult, Skill


# ── Win32 desktop backend ───────────────────────────────────────────────────


class _DesktopBackend:
    """Thin, defensive wrapper over the Win32 desktop list-view.

    Every method returns None / False rather than raising, so callers can treat
    "the desktop isn't reachable" and "this isn't Windows" identically: as a
    cue to fall back to simulation.
    """

    def __init__(self):
        self.available = False
        self._lv = None
        self._k32 = None
        self._u32 = None
        if sys.platform.startswith("win"):
            try:
                self._setup()
            except Exception as e:  # pragma: no cover - platform specific
                print(f"[desktop_icons] backend unavailable: {e}")

    def _setup(self) -> None:  # pragma: no cover - Windows only
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._u32 = ctypes.windll.user32
        self._k32 = ctypes.windll.kernel32

        self._lv = self._find_desktop_listview()
        self.available = self._lv is not None

    # -- window discovery --
    def _find_desktop_listview(self):  # pragma: no cover - Windows only
        ctypes = self._ctypes
        u32 = self._u32
        FindWindowW = u32.FindWindowW
        FindWindowExW = u32.FindWindowExW

        # The icons live in a SysListView32 under SHELLDLL_DefView, which is a
        # child either of Progman or of one of the WorkerW windows (the layout
        # differs across Windows versions and wallpaper-slideshow settings).
        progman = FindWindowW("Progman", None)
        defview = FindWindowExW(progman, 0, "SHELLDLL_DefView", None) if progman else 0
        if not defview:
            # Walk WorkerW siblings looking for the one hosting SHELLDLL_DefView.
            worker = 0
            while True:
                worker = FindWindowExW(0, worker, "WorkerW", None)
                if not worker:
                    break
                cand = FindWindowExW(worker, 0, "SHELLDLL_DefView", None)
                if cand:
                    defview = cand
                    break
        if not defview:
            return None
        lv = FindWindowExW(defview, 0, "SysListView32", None)
        return lv or None

    # -- primitives --
    def count(self) -> Optional[int]:  # pragma: no cover - Windows only
        if not self.available:
            return None
        LVM_GETITEMCOUNT = 0x1000 + 4
        try:
            return int(self._u32.SendMessageW(self._lv, LVM_GETITEMCOUNT, 0, 0))
        except Exception:
            return None

    def get_position(self, index: int):  # pragma: no cover - Windows only
        """Return (x, y) of icon `index`, or None. Cross-process read."""
        if not self.available:
            return None
        ctypes = self._ctypes
        wintypes = self._wintypes
        u32, k32 = self._u32, self._k32

        LVM_GETITEMPOSITION = 0x1000 + 16
        PROCESS_VM = 0x0008 | 0x0010 | 0x0020  # OPERATION | READ | WRITE
        MEM_COMMIT = 0x1000
        MEM_RESERVE = 0x2000
        PAGE_RW = 0x04
        MEM_RELEASE = 0x8000

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(self._lv, ctypes.byref(pid))
        if not pid.value:
            return None
        h = k32.OpenProcess(PROCESS_VM, False, pid.value)
        if not h:
            return None
        remote = None
        try:
            remote = k32.VirtualAllocEx(
                h, None, ctypes.sizeof(POINT), MEM_COMMIT | MEM_RESERVE, PAGE_RW
            )
            if not remote:
                return None
            ok = u32.SendMessageW(self._lv, LVM_GETITEMPOSITION, index, remote)
            if not ok:
                return None
            local = POINT()
            read = ctypes.c_size_t(0)
            if not k32.ReadProcessMemory(
                h, remote, ctypes.byref(local), ctypes.sizeof(POINT), ctypes.byref(read)
            ):
                return None
            return (int(local.x), int(local.y))
        except Exception:
            return None
        finally:
            try:
                if remote:
                    k32.VirtualFreeEx(h, remote, 0, MEM_RELEASE)
                k32.CloseHandle(h)
            except Exception:
                pass

    def set_position(self, index: int, x: int, y: int) -> bool:  # pragma: no cover
        """Move icon `index` to (x, y). Direct message — no cross-process memory."""
        if not self.available:
            return False
        LVM_SETITEMPOSITION = 0x1000 + 15
        try:
            # lParam packs x in the low word, y in the high word.
            x = max(0, min(0xFFFF, int(x)))
            y = max(0, min(0xFFFF, int(y)))
            lparam = (y << 16) | (x & 0xFFFF)
            self._u32.SendMessageW(self._lv, LVM_SETITEMPOSITION, index, lparam)
            return True
        except Exception:
            return False


# Lazily-created shared backend (constructing it pokes Win32 once).
_BACKEND: Optional[_DesktopBackend] = None


def _backend() -> _DesktopBackend:
    global _BACKEND
    if _BACKEND is None:
        _BACKEND = _DesktopBackend()
    return _BACKEND


# ── The skill ────────────────────────────────────────────────────────────────


class DesktopIconsSkill(Skill):
    """Pick up and gently reposition a real desktop icon — reversibly."""

    key = "desktop_icons"
    label = "Move desktop icons"
    description = (
        "Gently pick up a desktop icon and set it down nearby — always "
        "remembering where it was, so every move can be undone."
    )
    needs_permission = True
    interactive = False

    # Maximum nudge distance in pixels, scaled by proficiency.
    _MAX_NUDGE = 90

    def can_practice(self, ctx: PracticeContext) -> bool:
        # Always practisable: without permission it's read-only observation,
        # which is safe and still teaches the being the layout.
        return True

    def practice(self, ctx: PracticeContext) -> PracticeResult:
        be = _backend()

        # ── No real desktop reachable → practise in imagination ──────────────
        if not be.available:
            return PracticeResult(
                ok=True,
                detail="imagined rearranging icons (no reachable desktop)",
                real=False,
            )

        count = be.count() or 0
        if count <= 0:
            return PracticeResult(
                ok=True, detail="looked at an empty desktop", real=False
            )

        # ── Without permission → observe only (read-only, safe) ──────────────
        if not ctx.permission_granted:
            idx = random.randrange(count)
            pos = be.get_position(idx)
            where = f"icon {idx} sits at {pos}" if pos else f"noted {count} icons"
            return PracticeResult(
                ok=True,
                detail=f"studied the layout — {where} (no permission to move)",
                real=False,
            )

        # ── With permission → a gentle, reversible nudge ─────────────────────
        idx = random.randrange(count)
        original = be.get_position(idx)
        if original is None:
            # Covenant rule: never move what we can't put back. If we couldn't
            # read the original position, we refuse to move it.
            return PracticeResult(
                ok=True,
                detail="declined to move an icon I couldn't first locate (so I could undo it)",
                real=False,
            )

        ox, oy = original
        reach = int(self._MAX_NUDGE * (0.3 + 0.7 * ctx.proficiency))
        dx = random.randint(-reach, reach)
        dy = random.randint(-reach, reach)
        nx, ny = max(0, ox + dx), max(0, oy + dy)

        if not ctx.still_allowed():
            return PracticeResult(ok=False, detail="left the icons alone (a game, can't tell if there is one, or no permission any more)", real=False)

        moved = be.set_position(idx, nx, ny)
        if not moved:
            return PracticeResult(
                ok=True, detail="tried to move an icon but couldn't", real=False
            )

        token = {"index": idx, "from": [ox, oy], "to": [nx, ny]}
        ctx.announce({
            "type": "SKILL_PRACTICE",
            "skill": self.key,
            "content": "",
            "detail": f"nudged an icon {dx:+d},{dy:+d}px",
        })
        return PracticeResult(
            ok=True,
            detail=f"picked up icon {idx} and set it down {dx:+d},{dy:+d}px away",
            real=True,
            undo_token=token,
        )

    def undo(self, token: dict, ctx: PracticeContext) -> bool:
        """Put an icon back where it was, using a logged undo token."""
        be = _backend()
        if not be.available or not token:
            return False
        try:
            idx = int(token.get("index"))
            ox, oy = token.get("from", [None, None])
            if ox is None:
                return False
            return be.set_position(idx, int(ox), int(oy))
        except Exception:
            return False
