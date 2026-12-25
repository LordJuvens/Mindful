"""
desktop_policy.py: may an idle embedding worker stay while a maximized window is in front?

Mindful itself doesn't use this: embedding_service.start() takes a Retention only from
somebody who calls it with one, after the owner agreed (desktop_session.grant), and
without one it keeps to gpu._fullscreen_foreground. There is no setting for it.

It answers that one question only. It never starts a worker, refuses a text, allows a
model, or says anything about speaking up or touching the desktop: gpu.gaming(),
gpu.gpu_busy() and gpu.surely_no_game() don't know it. The worker computes on the
processor, so only that and memory are looked at here. The graphics card has its own gate.
"""

from __future__ import annotations

import ntpath
import threading
import time
from dataclasses import dataclass

from mindful.core import window_geometry as geometry

CPU_LIMIT = 65.0                    # %, the same as before a benchmark request
RAM_FREE_MIB = 4096.0
MAX_AGE = 2.0                       # seconds, of a Look, also when its answer is used
MAX_SESSION = 3600.0                # seconds, of an Attestation
MAX_TIME = 1e12                     # of a clock, so that no sum or difference can overflow

# Every answer. Fixed words: never a name, title, path or number of a program.
NOT_COVERING = "not_covering"
ATTESTED_MAXIMIZED = "attested_framed_maximized"
KEEP = frozenset((NOT_COVERING, ATTESTED_MAXIMIZED))
NO_WATCHLIST = "no_watchlist"
WATCHED_GAME = "watched_game"
INCOMPLETE_INVENTORY = "incomplete_inventory"
STALE = "stale_look"
PRESSURE = "cpu_or_ram_pressure"
PRESSURE_UNKNOWN = "cpu_or_ram_unknown"
UNSTABLE = "unstable_foreground"
COVERING = "covering_window"
NOT_ATTESTED = "not_attested"       # another window, too late, taken back, or the session broke before
FAILED = "probe_failed"


@dataclass(frozen=True)
class Limits:
    """May only be stricter than the usual ones."""
    cpu: float = CPU_LIMIT
    ram_free_mib: float = RAM_FREE_MIB


LIMITS = Limits()
QUALIFICATION = Limits(40.0, 6144.0)    # for the controlled trial


@dataclass(frozen=True, repr=False)
class Image:
    """The file that a process runs. It is that file and not just one of that name."""
    path: str                       # resolved, on a local disk
    name: str
    mark: tuple                     # volume, file index, size, time of the last change


@dataclass(frozen=True, repr=False)
class Attestation:
    """The owner says that exactly this window, of this process, of this file, in this
    place and shape, is an ordinary program, for a limited time."""
    frame: object                   # geometry.WindowFrame
    image: object
    granted: float                  # both on the clock that Retention uses
    expires: float


@dataclass(frozen=True, repr=False)
class Look:
    at: float                       # when looking began
    before: object                  # geometry.WindowFrame, before the inventory
    after: object                   # and after it
    before_image: object            # the Image of that process, read anew both times
    after_image: object
    names: tuple                    # every process name of every snapshot, also of one that didn't agree
    complete: bool                  # the snapshots agreed, none is without a name, and the process in front is in them
    cpu: float                      # %
    ram_free_mib: float


def _number(value, low, high) -> bool:
    """Never raises. NaN and infinity are outside every pair of limits, and so is a whole
    number that is too big for a float."""
    return type(value) in (int, float) and low <= value <= high


def _limits(value) -> bool:
    return type(value) is Limits and _number(value.cpu, 0, CPU_LIMIT) and _number(value.ram_free_mib, RAM_FREE_MIB, 1e8)


def _image(value) -> bool:
    return (type(value) is Image and type(value.path) is str and type(value.name) is str and bool(value.name.strip())
            and ntpath.isabs(value.path) and ntpath.basename(value.path).casefold() == value.name.casefold()
            and type(value.mark) is tuple and len(value.mark) == 4 and all(type(m) is int and m >= 0 for m in value.mark)
            and value.mark[1] > 0)


def _who(window) -> tuple:
    return window.hwnd, window.pid, window.started, window.cls


def _fresh(at, now) -> bool:
    return _number(at, -MAX_TIME, MAX_TIME) and _number(now, -MAX_TIME, MAX_TIME) and 0 <= now - at < MAX_AGE


def _current(given, now) -> bool:
    return (type(given) is Attestation and all(_number(t, -MAX_TIME, MAX_TIME) for t in (given.granted, given.expires, now))
            and given.granted <= now < given.expires and given.expires - given.granted <= MAX_SESSION)


def _attested(look, given, now) -> bool:
    return (_current(given, now) and _image(given.image) and given.image == look.before_image
            and geometry.steady(given.frame, look.before))


def _watchlist(watched) -> bool:
    return (type(watched) is frozenset and bool(watched) and all(
        type(n) is str and n == n.strip() and len(n) > 4 and n.casefold().endswith(".exe")
        and not any(ch in n for ch in "/\\:") for n in watched))


def judge(look, watched, attestation, now, limits=LIMITS) -> str:
    """One of the words above. Only those in KEEP let the worker stay. A watched game goes
    before everything else, also when the rest of the look can't be used."""
    if not _watchlist(watched):
        return NO_WATCHLIST
    if type(look) is not Look or type(look.names) is not tuple:
        return INCOMPLETE_INVENTORY
    if {n.casefold() for n in watched} & {n.casefold() for n in look.names if type(n) is str}:
        return WATCHED_GAME
    if look.complete is not True or not look.names or any(type(n) is not str or not n.strip() for n in look.names):
        return INCOMPLETE_INVENTORY
    if not _fresh(look.at, now):
        return STALE
    if not _limits(limits) or not _number(look.cpu, 0, 100) or not _number(look.ram_free_mib, 0, 1e8):
        return PRESSURE_UNKNOWN
    if look.cpu >= limits.cpu or look.ram_free_mib < limits.ram_free_mib:
        return PRESSURE
    before, after = look.before, look.after
    if not geometry.known(before) or not geometry.known(after) or _who(before) != _who(after):
        return UNSTABLE
    if not _image(look.before_image) or not _image(look.after_image) or look.before_image != look.after_image:
        return UNSTABLE
    if look.before_image.name.casefold() not in {n.casefold() for n in look.names}:
        return INCOMPLETE_INVENTORY
    if geometry.classify(before) == geometry.classify(after) == geometry.NONCOVERING:
        if before != after:
            return UNSTABLE
        return NOT_COVERING if attestation is None else NOT_ATTESTED    # a session is about one window only
    if not geometry.steady(before, after):
        return COVERING
    return ATTESTED_MAXIMIZED if _attested(look, attestation, now) else NOT_ATTESTED


class Retention:
    """For the game= of EmbeddingService: true means that the idle worker has to end.
    EmbeddingService takes an exception for "no game", so none may get out of here.

    With an attestation it is a session, and the first answer that isn't in KEEP ends that
    for good: the same window coming back changes nothing, the owner has to agree again.
    Afterwards nothing is read any more, and every idle worker is ended at the next look."""

    def __init__(self, look, watched, attestation=None, clock=time.monotonic, limits=LIMITS):
        """look: gives a Look. Without an attestation every covering window ends the worker, as today."""
        if not _limits(limits):
            raise ValueError("the limits can only be stricter")
        self._look, self._watched, self._clock, self._limits = look, watched, clock, limits
        self._attestation = attestation
        self._mutex = threading.Lock()      # never held while looking
        self._over = False
        self._issued = False       # only the owner-verified grant factory sets this
        self._ahead = None                  # (answer, when its look began), from prepare()
        self.reason = None                  # the last answer, one of the words above

    @classmethod
    def _from_grant(cls, look, watched, attestation, clock, limits):
        """Internal factory, after desktop_session.grant has verified both looks and assent.
        This is an API contract for trusted local code, not a Python security boundary."""
        value = cls(look, watched, attestation, clock, limits)
        value._issued = True
        return value

    def discard_prepared(self) -> None:
        with self._mutex:
            self._ahead = None

    def revoke(self) -> None:
        """Also counts for a look that is under way."""
        with self._mutex:
            self._over = True

    def active(self) -> bool:
        """Whether this is a session that is still going on."""
        try:
            now = self._clock()
            with self._mutex:
                return (not self._over and _current(self._attestation, now)
                        and _watchlist(self._watched) and _limits(self._limits)
                        and _image(self._attestation.image)
                        and geometry.classify(self._attestation.frame) == geometry.COVERING_FRAMED_MAXIMIZED)
        except Exception:
            return False

    def prepare(self) -> None:
        """Look now, for the next call. This reads the desktop, which takes a while, so not
        while holding a lock that somebody else may wait for."""
        answer = self._ask()
        with self._mutex:
            self._ahead = answer

    def _ask(self) -> tuple:
        at = None
        with self._mutex:
            over = self._over
        if over:
            return NOT_ATTESTED, None
        try:
            look = self._look()
            reason = judge(look, self._watched, self._attestation, self._clock(), self._limits)
            at = look.at if reason in KEEP else None
        except Exception:
            reason = FAILED
        self._note(reason)
        return reason, at

    def _note(self, reason) -> None:
        if reason not in KEEP and self._attestation is not None:
            self.revoke()

    def __call__(self) -> bool:
        with self._mutex:
            ahead, self._ahead = self._ahead, None
        reason, at = ahead or self._ask()
        if reason in KEEP:                  # a prepared answer may have become too old meanwhile
            try:
                now = self._clock()
                if not _fresh(at, now):
                    reason = STALE
                elif self._attestation is not None and not _current(self._attestation, now):
                    reason = NOT_ATTESTED
            except Exception:
                reason = FAILED
            self._note(reason)
        with self._mutex:
            if self._over and reason in KEEP:
                reason = NOT_ATTESTED
            self.reason = reason
        return reason not in KEEP


def usable(value) -> bool:
    """Whether embedding_service.start() may take it: a session, and nothing that only looks
    like one. type(): a subclass could answer anything."""
    return type(value) is Retention and value._issued is True and value.active()
