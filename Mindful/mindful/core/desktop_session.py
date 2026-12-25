"""
desktop_session.py: a session in which the owner vouches for one maximized window.

Nothing in Mindful calls this. It is for a controlled run that somebody starts on purpose:

    reader = Reader(windows_natives())
    policy = grant(reader, watched, owner_says, seconds=900, limits=desktop_policy.QUALIFICATION)
    embedding_service.start(idle_retention=policy)
    ...
    policy.revoke()

The window is found by what is in front, never by the name of a program. It has to be a
framed maximized one, and the owner has to say yes to exactly that one. From then on every
look reads anew which window, process and file it is (desktop_policy.py decides).

All of it is only in memory. Nothing is saved, and no name, path, PID or window handle is
printed or put in an error. It reads no title, no picture and no arguments of a process, and
of files only which one the program in front is, not what is in it.
"""

from __future__ import annotations

import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from mindful.core import desktop_policy as policy, window_geometry as geometry, window_geometry_windows as native

INVENTORY_TRIES = 3                 # programs start and end all the time
CPU_SECONDS = 0.15                  # measured on the spot. Without an interval the first reading of psutil says 0


class Refused(Exception):
    """No session. reason: one of the words of desktop_policy, and nothing else."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _drive_is_fixed(anchor: str) -> bool:
    import ctypes
    from ctypes import wintypes
    call = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
    call.argtypes, call.restype = (wintypes.LPCWSTR,), wintypes.UINT
    return call(anchor) == 3   # DRIVE_FIXED; mapped network drives are DRIVE_REMOTE


def read_image(path) -> policy.Image:
    """Which file this is, without opening what is in it. A program that runs can't be
    overwritten, so together with its process this stays true until it ends."""
    original = Path(path)
    if not original.is_absolute() or not _drive_is_fixed(original.anchor):
        raise native.Unknown("not on a fixed local disk")
    real = original.resolve(strict=True)
    if not re.match(r"[A-Za-z]:[\\/]", str(real)) or not _drive_is_fixed(real.anchor):
        raise native.Unknown("not on a fixed local disk")
    info = os.stat(real)
    if not stat.S_ISREG(info.st_mode):
        raise native.Unknown("not a regular file")
    return policy.Image(str(real), real.name, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))


@dataclass(frozen=True)
class Natives:
    """Everything that is read. Tests give made-up ones."""
    sample: object                  # -> native.Sample of the window in front
    inventory: object               # -> native.Inventory
    cpu: object                     # -> %
    ram_free_mib: object


def windows_natives() -> Natives:
    """The real ones. Raises when something is missing. Reads nothing by itself."""
    import ctypes

    import psutil
    import win32api
    import win32gui
    import win32process

    calls = native.windows_frame_calls()
    if calls is None:
        raise native.Unknown("this Windows can't tell the frame of a window")
    kernel = native.toolhelp_kernel()

    def who(pid):
        # A new Process each time: an old one keeps its name and time after the PID was reused.
        process = psutil.Process(pid)
        return process.name(), process.create_time()

    def snapshot():
        return native.read_toolhelp(kernel, ctypes.get_last_error)

    return Natives(
        lambda: native.read_sample(geometry, win32gui, win32api, win32process, calls, who, lambda pid: read_image(psutil.Process(pid).exe())),
        lambda: native.merge_inventory(snapshot(), native.process_rows(psutil, who), snapshot(), normal_desktop=True),
        lambda: psutil.cpu_percent(interval=CPU_SECONDS),
        lambda: psutil.virtual_memory().available / 2**20)


class Reader:
    def __init__(self, natives: Natives, clock=time.monotonic):
        self.natives, self.clock = natives, clock

    def look(self) -> policy.Look:
        """What is in front, then what runs, then again what is in front. An inventory that
        doesn't agree is made again, but its names count too. The front gets no second
        chance: a window that changed is a reason to stop."""
        at = self.clock()
        cpu, ram = self.natives.cpu(), self.natives.ram_free_mib()
        before = self.natives.sample()
        names, complete = [*before.names], False
        for _ in range(INVENTORY_TRIES):
            try:
                seen = self.natives.inventory()
            except native.Unknown:
                # An incomplete native snapshot may have hidden a watched game.
                # Never turn that uncertainty into clearance with another snapshot.
                break
            names += seen.names
            if complete := self._has(seen, before):
                break
        after = self.natives.sample()
        names += after.names
        return policy.Look(at, before.frame, after.frame, before.image, after.image, tuple(names), complete, cpu, ram)

    @staticmethod
    def _has(seen, front) -> bool:
        """Whether the inventory is complete and has exactly the process in front."""
        known = seen.ordinary_identities if seen.identities is None else seen.identities
        return (known is not None and front.frame is not None
                and (front.frame.pid, front.frame.started, front.image.name.casefold()) in known)


def grant(reader: Reader, watched, owner_says, seconds: float, limits=policy.LIMITS) -> policy.Retention:
    """A session for the window that is in front now, or Refused.

    owner_says(frame, image): asks the owner about exactly this window, and is True only
    after a clear yes. It gets private data, so it may show that to the owner but not write
    it down. When it asks in another window, it has to wait until this one is in front
    again: the same window is looked at once more afterwards, and nothing may differ."""
    def attest() -> policy.Attestation:
        try:
            look, now = reader.look(), reader.clock()
            said = policy.Attestation(look.before, look.before_image, now, now + seconds)
            reason = policy.judge(look, watched, said, now, limits)
        except Exception:
            reason = policy.FAILED
        if reason != policy.ATTESTED_MAXIMIZED:
            raise Refused(reason) from None
        return said

    first = attest()
    try:
        yes = owner_says(first.frame, first.image) is True
    except Exception:
        yes = False
    if not yes:
        raise Refused(policy.NOT_ATTESTED)
    second = attest()
    if (second.frame, second.image) != (first.frame, first.image):
        raise Refused(policy.UNSTABLE)
    return policy.Retention._from_grant(reader.look, watched, second, reader.clock, limits)
