"""
test_startup_grace_boot.py — Boot test for startup grace period and
sleep-pending suppression of quick reflect.

Covers:
  1. Quick reflect does NOT fire during the startup grace period
     (first STARTUP_GRACE_TICKS ticks after start())
  2. Quick reflect DOES fire on tick STARTUP_GRACE_TICKS + 1
  3. Calling start() resets the grace counter (post-sleep restart case)
  4. Quick reflect is suppressed when _sleep_requested is True
  5. start() clears _sleep_requested so reflect can fire after restart
  6. Grace + sleep-pending suppression are independent of cooldown state
  7. _ticks_since_start is reset to 0 on start(), not just __init__
  8. Suppress message logged during grace period (with tick/total)
  9. Suppress message logged when sleep_requested is True
 10. Both guards work even when cooldown has expired (not confused with cooldown)

All tests are offline — no Ollama connection required.
_decide() is patched to return EVENT_SILENT throughout (not needed here;
reflect fires from the tick() memory-count path, not _decide()).
requests.post is patched to prevent any real Ollama calls.
"""

from __future__ import annotations

import queue
import sys
import time
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

from mindful.perception.loop import (
    EVENT_REFLECT,
    EVENT_REQUEST_SLEEP,
    EVENT_SILENT,
    PerceptionLoop,
)
from mindful.core.config import STARTUP_GRACE_TICKS


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_loop(memories_since_reflect: int = 20) -> tuple[PerceptionLoop, queue.Queue]:
    """
    Return a PerceptionLoop wired to mock state/mind and a live Queue.

    memories_since_reflect is set high (20) by default so the memory threshold
    is always met — allowing the grace/sleep guards to be the deciding factor.
    """
    state = MagicMock()
    state.get.return_value = {
        "fatigue": 30,
        "is_hatched": 1,
        "name": "Echo",
        "species": "wraith",
        "mood": "curious",
    }
    state.session_minutes.return_value = 15
    state.add_fatigue = MagicMock()

    mind = MagicMock()
    mind.retrieve_recent.return_value = []
    mind.get_beliefs.return_value = []
    mind.count_since_reflect.return_value = memories_since_reflect
    # Model a healthy reflection checkpoint; the scheduler uses numeric backoff.
    mind.reflect_failures = 0

    eq: queue.Queue = queue.Queue()
    loop = PerceptionLoop(state=state, mind_bridge=mind, event_queue=eq)
    return loop, eq


def _drain(eq: queue.Queue) -> list[dict]:
    """Return all events currently in the queue without blocking."""
    events = []
    while True:
        try:
            events.append(eq.get_nowait())
        except queue.Empty:
            break
    return events


def _tick_n(loop: PerceptionLoop, n: int) -> None:
    """
    Call tick() n times, patching out all the heavyweight side-effects
    (screen capture, monologue, full perception pass) so only the quick
    reflect path runs under test conditions.
    """
    with patch.object(loop, "should_capture_screen", return_value=False), \
         patch.object(loop, "accumulate_fatigue"), \
         patch.object(loop, "_run_inner_monologue"), \
         patch.object(loop, "_run_full_perception"), \
         patch("mindful.core.gpu.gpu_busy", return_value=False), \
         patch.object(loop, "_check_curiosity"):
        for _ in range(n):
            loop.tick()


# ── Test classes ──────────────────────────────────────────────────────────────

class TestStartupGraceConstant(unittest.TestCase):
    """STARTUP_GRACE_TICKS constant and initial attribute state."""

    def test_constant_exists(self):
        """STARTUP_GRACE_TICKS must exist in config and be a positive int."""
        self.assertIsInstance(STARTUP_GRACE_TICKS, int)
        self.assertGreater(STARTUP_GRACE_TICKS, 0)

    def test_loop_has_ticks_since_start(self):
        """PerceptionLoop.__init__ must set _ticks_since_start = 0."""
        loop, _ = _make_loop()
        self.assertTrue(
            hasattr(loop, "_ticks_since_start"),
            "PerceptionLoop must have _ticks_since_start attribute",
        )
        self.assertEqual(loop._ticks_since_start, 0)

    def test_loop_has_sleep_requested(self):
        """PerceptionLoop.__init__ must set _sleep_requested = False."""
        loop, _ = _make_loop()
        self.assertTrue(
            hasattr(loop, "_sleep_requested"),
            "PerceptionLoop must have _sleep_requested attribute",
        )
        self.assertFalse(loop._sleep_requested)


class TestGracePeriodSuppression(unittest.TestCase):
    """Quick reflect must not fire during the startup grace window."""

    def test_no_reflect_during_grace(self):
        """REFLECT must NOT appear in the queue for any tick <= STARTUP_GRACE_TICKS."""
        loop, eq = _make_loop()
        # Expire the cooldown so it cannot be the suppressing factor
        loop._last_quick_reflect_time = 0.0

        _tick_n(loop, STARTUP_GRACE_TICKS)

        events = _drain(eq)
        reflect_events = [e for e in events if e.get("type") == EVENT_REFLECT]
        self.assertEqual(
            len(reflect_events), 0,
            f"REFLECT must not fire within the {STARTUP_GRACE_TICKS}-tick grace period; "
            f"got {len(reflect_events)} event(s)",
        )

    def test_reflect_fires_after_grace(self):
        """REFLECT MUST appear on tick STARTUP_GRACE_TICKS + 1."""
        loop, eq = _make_loop()
        loop._last_quick_reflect_time = 0.0

        # Tick through grace window then one more
        _tick_n(loop, STARTUP_GRACE_TICKS + 1)

        events = _drain(eq)
        reflect_events = [e for e in events if e.get("type") == EVENT_REFLECT]
        self.assertGreater(
            len(reflect_events), 0,
            f"REFLECT must fire on tick {STARTUP_GRACE_TICKS + 1} (first tick after grace)",
        )

    def test_grace_suppress_log_message(self):
        """A log message containing 'startup grace period' must be printed when suppressed."""
        loop, eq = _make_loop()
        loop._last_quick_reflect_time = 0.0

        captured = StringIO()
        with patch("sys.stdout", captured):
            _tick_n(loop, 1)

        output = captured.getvalue()
        self.assertIn("startup grace period", output)

    def test_ticks_since_start_increments(self):
        """_ticks_since_start must increment by 1 on each tick() call."""
        loop, _ = _make_loop()
        _tick_n(loop, 3)
        self.assertEqual(loop._ticks_since_start, 3)


class TestStartResetGrace(unittest.TestCase):
    """start() must reset the grace counter (covers post-sleep restart)."""

    def test_start_resets_ticks_since_start(self):
        """start() must set _ticks_since_start back to 0."""
        loop, _ = _make_loop()
        loop._ticks_since_start = 99  # simulate mid-session
        loop.start()
        self.assertEqual(loop._ticks_since_start, 0)

    def test_post_sleep_restart_suppresses_reflect(self):
        """
        After start() is called (simulating a post-sleep restart), quick reflect
        must be suppressed for the first STARTUP_GRACE_TICKS ticks.
        """
        loop, eq = _make_loop()

        # Advance past grace, allow cooldown to expire
        loop._ticks_since_start = 100
        loop._last_quick_reflect_time = 0.0

        # Simulate sleep completing and loop.start() being called
        loop.start()

        # Now tick within the fresh grace window
        _tick_n(loop, STARTUP_GRACE_TICKS)

        events = _drain(eq)
        reflect_events = [e for e in events if e.get("type") == EVENT_REFLECT]
        self.assertEqual(
            len(reflect_events), 0,
            "Post-sleep restart: grace period must suppress REFLECT in first "
            f"{STARTUP_GRACE_TICKS} ticks",
        )

    def test_post_sleep_restart_allows_reflect_after_grace(self):
        """After a post-sleep restart and grace period, reflect must fire again."""
        loop, eq = _make_loop()
        loop._last_quick_reflect_time = 0.0
        loop.start()

        _tick_n(loop, STARTUP_GRACE_TICKS + 1)

        events = _drain(eq)
        reflect_events = [e for e in events if e.get("type") == EVENT_REFLECT]
        self.assertGreater(
            len(reflect_events), 0,
            "Post-sleep restart: REFLECT must fire after grace period ends",
        )


class TestSleepPendingSuppression(unittest.TestCase):
    """Quick reflect must be suppressed while _sleep_requested is True."""

    def test_sleep_requested_suppresses_reflect(self):
        """REFLECT must NOT fire when _sleep_requested is True."""
        loop, eq = _make_loop()
        loop._ticks_since_start = 100  # well past grace
        loop._last_quick_reflect_time = 0.0  # cooldown expired
        loop._sleep_requested = True

        _tick_n(loop, 5)

        events = _drain(eq)
        reflect_events = [e for e in events if e.get("type") == EVENT_REFLECT]
        self.assertEqual(
            len(reflect_events), 0,
            "REFLECT must not fire while _sleep_requested is True",
        )

    def test_sleep_pending_log_message(self):
        """A log message containing 'REQUEST_SLEEP pending' must appear when sleep is pending."""
        loop, eq = _make_loop()
        loop._ticks_since_start = 100
        loop._last_quick_reflect_time = 0.0
        loop._sleep_requested = True

        captured = StringIO()
        with patch("sys.stdout", captured):
            _tick_n(loop, 1)

        output = captured.getvalue()
        self.assertIn("REQUEST_SLEEP pending", output)

    def test_reflect_fires_when_not_sleep_requested(self):
        """With _sleep_requested=False and past grace, REFLECT must still fire."""
        loop, eq = _make_loop()
        loop._ticks_since_start = 100
        loop._last_quick_reflect_time = 0.0
        loop._sleep_requested = False

        _tick_n(loop, 1)

        events = _drain(eq)
        reflect_events = [e for e in events if e.get("type") == EVENT_REFLECT]
        self.assertGreater(
            len(reflect_events), 0,
            "REFLECT must fire when past grace and sleep not pending",
        )


class TestStartClearsSleepFlag(unittest.TestCase):
    """start() must clear _sleep_requested so reflect resumes after loop restart."""

    def test_start_clears_sleep_requested(self):
        """start() must set _sleep_requested to False."""
        loop, _ = _make_loop()
        loop._sleep_requested = True
        loop.start()
        self.assertFalse(loop._sleep_requested)

    def test_reflect_fires_after_sleep_and_restart(self):
        """
        After a REQUEST_SLEEP followed by start() (simulating the sleep/restart
        cycle), quick reflect must eventually fire once the grace period expires.
        """
        loop, eq = _make_loop()
        loop._ticks_since_start = 100
        loop._last_quick_reflect_time = 0.0

        # Simulate REQUEST_SLEEP being pushed
        loop._sleep_requested = True

        # Simulate sleep completing: app.py calls loop.start()
        loop.start()
        # After start(), _sleep_requested is False and _ticks_since_start = 0

        # Now tick past the grace window
        _tick_n(loop, STARTUP_GRACE_TICKS + 1)

        events = _drain(eq)
        reflect_events = [e for e in events if e.get("type") == EVENT_REFLECT]
        self.assertGreater(
            len(reflect_events), 0,
            "REFLECT must fire after sleep completes, loop restarts, and grace period expires",
        )


class TestRequestSleepSetsFlag(unittest.TestCase):
    """The REQUEST_SLEEP handler in _run_full_perception() must set _sleep_requested."""

    def test_fire_request_sleep_sets_sleep_requested(self):
        """After REQUEST_SLEEP fires, _sleep_requested must be True."""
        loop, eq = _make_loop()
        with patch.object(loop, "_decide",
                          return_value=(EVENT_REQUEST_SLEEP, "need rest", "fatigue high")):
            loop._run_full_perception()

        self.assertTrue(
            loop._sleep_requested,
            "_sleep_requested must be True after REQUEST_SLEEP is pushed to queue",
        )

    def test_fire_other_events_do_not_set_sleep_requested(self):
        """Non-REQUEST_SLEEP actions must not set _sleep_requested."""
        loop, eq = _make_loop()
        with patch.object(loop, "_decide",
                          return_value=("MUSE", "a thought", "curiosity")):
            loop._run_full_perception()

        self.assertFalse(
            loop._sleep_requested,
            "_sleep_requested must remain False after non-REQUEST_SLEEP actions",
        )


class TestGuardsIndependentOfCooldown(unittest.TestCase):
    """
    Grace and sleep-pending guards are checked BEFORE the cooldown.
    Even with an expired cooldown, the earlier guards take precedence.
    """

    def test_grace_takes_precedence_over_expired_cooldown(self):
        """Even with cooldown expired, grace period blocks reflect."""
        loop, eq = _make_loop()
        loop._last_quick_reflect_time = 0.0  # cooldown expired
        loop._ticks_since_start = 1          # within grace

        _tick_n(loop, 1)

        events = _drain(eq)
        self.assertEqual(
            0,
            sum(1 for e in events if e.get("type") == EVENT_REFLECT),
            "Grace period must block reflect even when cooldown is not active",
        )

    def test_sleep_pending_takes_precedence_over_expired_cooldown(self):
        """Even with cooldown expired, sleep-pending blocks reflect."""
        loop, eq = _make_loop()
        loop._last_quick_reflect_time = 0.0
        loop._ticks_since_start = 100
        loop._sleep_requested = True

        _tick_n(loop, 1)

        events = _drain(eq)
        self.assertEqual(
            0,
            sum(1 for e in events if e.get("type") == EVENT_REFLECT),
            "Sleep-pending must block reflect even when cooldown is not active",
        )

    def test_no_threshold_no_event_regardless_of_guards(self):
        """If memories < threshold, no REFLECT fires regardless of guard state."""
        loop, eq = _make_loop(memories_since_reflect=0)  # well below threshold
        loop._ticks_since_start = 100
        loop._last_quick_reflect_time = 0.0
        loop._sleep_requested = False

        _tick_n(loop, 3)

        events = _drain(eq)
        self.assertEqual(
            0,
            sum(1 for e in events if e.get("type") == EVENT_REFLECT),
            "REFLECT must not fire when memory count is below threshold",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
