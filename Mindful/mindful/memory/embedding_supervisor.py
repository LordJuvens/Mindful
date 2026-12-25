"""Model-free embedding supervisor. Transport contract is nonblocking."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Protocol


DIMENSIONS = 384
MAX_TEXT_CHARS = 16_384
MAX_RELEASES = 32

# What _fail() says, and the code that a diagnostic keeps of it.
_FAIL_REASONS = {
    "clock unavailable": "clock_unavailable",
    "resource guard blocked": "resource_guard",
    "worker startup or send failed": "start_or_send_failed",
    "embedding timed out": "timed_out",
    "stale memory generation": "stale_generation",
    "worker response failed": "response_failed",
    "invalid or stale embedding response": "invalid_response",
    "invalid embedding values": "invalid_response",
}
RELEASE_REASONS = frozenset(_FAIL_REASONS.values()) | {
    "idle_ttl", "fullscreen_guard", "explicit_close", "invalidation",
    "cancelled", "quarantine_retry", "other",
}


class EmbeddingUnavailable(RuntimeError):
    """No usable result. Never contains private request or transport details."""


@dataclass(frozen=True)
class Request:
    request_id: int
    generation: int
    text: str


@dataclass(frozen=True)
class Response:
    request_id: int
    generation: int
    vector: tuple[float, ...]


@dataclass(frozen=True)
class ReleaseAttempt:
    """One terminate() of an owned worker. Holds nothing private."""
    reason: str                     # one of RELEASE_REASONS
    idle_seconds: float | None      # None: it wasn't idle, or that isn't known
    confirmed: bool                 # False: terminate() raised


class Worker(Protocol):
    """Only an owned worker. All methods, including factory, must return promptly."""
    def send(self, request: Request) -> None: ...
    def poll(self) -> Response | None: ...
    def terminate(self) -> None:
        """Return only after owned worker is confirmed gone; otherwise raise."""
        ...


class EmbeddingSupervisor:
    """Single serialized owner; no thread, process, model, database or logging.

    The caller drives poll/tick even without UI activity. A future adapter
    must honor nonblocking I/O and bounded process startup/termination.

    diagnostics=True: remembers the last MAX_RELEASES release attempts, in memory only.
    """

    def __init__(
        self,
        factory: Callable[[], Worker],
        clock: Callable[[], float],
        safe: Callable[[], bool],
        *,
        timeout: float = 30.0,
        idle_ttl: float = 60.0,
        diagnostics: bool = False,
    ):
        for value in (timeout, idle_ttl):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("invalid timing policy")
        self.factory = factory
        self.clock = clock
        self.safe = safe
        self.timeout = float(timeout)
        self.idle_ttl = float(idle_ttl)
        self._worker: Worker | None = None
        self._pending: tuple[int, int, float] | None = None
        self._idle_since: float | None = None
        self._next_id = 0
        self._quarantined = False
        # A tuple that is replaced as a whole, so a reader needs no lock. None: off.
        self._releases: tuple[ReleaseAttempt, ...] | None = () if diagnostics is True else None

    @property
    def release_diagnostics(self) -> tuple[ReleaseAttempt, ...]:
        """The last release attempts, oldest first. Always empty when it is off."""
        return () if self._releases is None else self._releases

    @property
    def running(self) -> bool:
        """There is a worker, as far as is known. Between requests: one that answered before."""
        return self._worker is not None and not self._quarantined

    @property
    def quarantined(self) -> bool:
        return self._quarantined

    def _stop(self, reason: str, now: float | None = None) -> None:
        """reason and now are only for the diagnostics."""
        if self._quarantined:
            reason = "quarantine_retry"
        idle = None if self._releases is None else self._idle_age(now)
        owned = self._worker is not None
        self._pending = None
        self._idle_since = None
        if owned:
            try:
                self._worker.terminate()
            except Exception:
                # Do not start a second worker while death is unconfirmed.
                self._quarantined = True
                self._record(reason, idle, False)
                raise EmbeddingUnavailable("worker cleanup unconfirmed") from None
        self._worker = None
        self._quarantined = False
        if owned:
            self._record(reason, idle, True)

    def _idle_age(self, now: float | None) -> float | None:
        if now is None or self._idle_since is None:
            return None
        age = now - self._idle_since
        return age if math.isfinite(age) and age >= 0 else None

    def _record(self, reason: str, idle: float | None, confirmed: bool) -> None:
        """After the outcome is settled. Never raises: a diagnostic changes nothing."""
        if self._releases is None:
            return
        try:
            known = reason if type(reason) is str and reason in RELEASE_REASONS else "other"
            self._releases = (self._releases + (ReleaseAttempt(known, idle, confirmed),))[-MAX_RELEASES:]
        except Exception:
            pass

    def _diagnostic_now(self) -> float | None:
        """For cancel(), which has no time of its own. Not _now(): that one would end
        the worker itself when the clock fails."""
        if self._releases is None or self._worker is None or self._idle_since is None:
            return None
        try:
            now = self.clock()
            return float(now) if type(now) in (float, int) and math.isfinite(now) else None
        except Exception:
            return None

    def _fail(self, reason: str) -> None:
        self._stop(_FAIL_REASONS.get(reason, "other"))
        raise EmbeddingUnavailable(reason)

    def _now(self) -> float:
        try:
            now = self.clock()
            valid = type(now) in (float, int) and math.isfinite(now)
        except Exception:
            valid = False
        if not valid:
            self._fail("clock unavailable")
        return float(now)

    def _check(self) -> float:
        if self._quarantined:
            raise EmbeddingUnavailable("worker cleanup unconfirmed")
        try:
            allowed = self.safe() is True
        except Exception:
            allowed = False
        if not allowed:
            self._fail("resource guard blocked")
        return self._now()

    def submit(self, text: str, generation: int, may_start: bool = True) -> int:
        """may_start=False: never calls the factory, also not when the worker turns
        out to have been idle for too long just now."""
        now = self._check()
        if self._pending is not None:
            raise EmbeddingUnavailable("one embedding already pending")
        if type(text) is not str or not text or len(text) > MAX_TEXT_CHARS:
            raise EmbeddingUnavailable("invalid request")
        if type(generation) is not int or generation < 0:
            raise EmbeddingUnavailable("invalid generation")
        if self._idle_since is not None and now - self._idle_since >= self.idle_ttl:
            self._stop("idle_ttl", now)
        if self._worker is None and not may_start:
            raise EmbeddingUnavailable("there is no worker running")
        self._next_id += 1
        request = Request(self._next_id, generation, text)
        self._pending = (request.request_id, generation, now + self.timeout)
        self._idle_since = None
        try:
            if self._worker is None:
                # Factory contract: either return a fully owned handle, or
                # clean up all its partially created resources before raising.
                self._worker = self.factory()
                self._check()       # starting takes a while; what isn't wanted any more is never sent
            self._worker.send(request)
        except Exception:
            self._fail("worker startup or send failed")
        if self._check() >= now + self.timeout:
            self._fail("embedding timed out")
        return request.request_id

    def poll(self, generation: int) -> tuple[float, ...] | None:
        now = self._check()
        if self._pending is None:
            self._expire_idle(now)
            return None
        request_id, expected_generation, deadline = self._pending
        if type(generation) is not int or generation != expected_generation:
            self._fail("stale memory generation")
        if now >= deadline:
            self._fail("embedding timed out")
        try:
            result = self._worker.poll()
        except Exception:
            self._fail("worker response failed")
        now = self._check()
        if now >= deadline:
            self._fail("embedding timed out")
        if result is None:
            return None
        if (
            type(result) is not Response
            or type(result.request_id) is not int
            or result.request_id != request_id
            or type(result.generation) is not int
            or result.generation != generation
            or type(result.vector) is not tuple
            or len(result.vector) != DIMENSIONS
        ):
            self._fail("invalid or stale embedding response")
        try:
            valid = all(type(x) in (int, float) and math.isfinite(x) for x in result.vector)
        except (OverflowError, ValueError):
            valid = False
        if not valid:
            self._fail("invalid embedding values")
        vector = tuple(float(x) for x in result.vector)
        self._pending = None
        self._idle_since = now
        return vector

    def _expire_idle(self, now: float) -> None:
        if self._idle_since is not None and now - self._idle_since >= self.idle_ttl:
            self._stop("idle_ttl", now)

    def tick(self, generation: int) -> None:
        """Enforce deadlines, generation, guard and idle TTL without consuming results."""
        now = self._check()
        if self._pending is not None:
            _, expected, deadline = self._pending
            if type(generation) is not int or generation != expected:
                self._fail("stale memory generation")
            if now >= deadline:
                self._fail("embedding timed out")
        else:
            self._expire_idle(now)

    def cancel(self, reason: str = "cancelled") -> None:
        """Also usable to retry quarantined cleanup; no guard required to stop.
        reason: one of RELEASE_REASONS, only for the diagnostics."""
        self._stop(reason, self._diagnostic_now())
