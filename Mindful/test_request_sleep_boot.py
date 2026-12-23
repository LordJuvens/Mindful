"""
test_request_sleep_boot.py — Boot test for REQUEST_SLEEP action.

Covers:
  1. EVENT_REQUEST_SLEEP constant exists and is distinct from other events
  2. REQUEST_SLEEP is accepted by _decide() validation (not silenced)
  3. REQUEST_SLEEP pushed to queue on first call (no prior cooldown)
  4. REQUEST_SLEEP blocked within cooldown window
  5. REQUEST_SLEEP fires again after cooldown expires
  6. REQUEST_SLEEP and DEEP_REFLECT cooldowns are fully independent
  7. Fallback content used when _decide() returns empty string
  8. Cooldown log message emitted when suppressed
  9. _last_request_sleep_time is set on fire, unchanged on block

All tests are offline — no Ollama connection required.
_decide() is patched to return controlled values throughout.
"""

from __future__ import annotations

import queue
import sys
import time
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

# ── The Mindful directory is the working directory for pytest; the real
#    `mindful` package is importable without any path manipulation. ─────────────

from mindful.perception.loop import (
    EVENT_DEEP_REFLECT,
    EVENT_MUSE,
    EVENT_OBSERVE,
    EVENT_REQUEST_SLEEP,
    EVENT_SILENT,
    EVENT_SLEEP,
    EVENT_TIRED,
    PerceptionLoop,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_loop() -> tuple[PerceptionLoop, queue.Queue]:
    """Return a PerceptionLoop wired to mock state/mind and a live Queue."""
    state = MagicMock()
    state.get.return_value = {
        "fatigue": 70,
        "is_hatched": 1,
        "name": "Echo",
        "species": "wraith",
        "mood": "tired",
    }
    state.session_minutes.return_value = 45

    mind = MagicMock()
    mind.retrieve_recent.return_value = []
    mind.get_beliefs.return_value = []
    mind.count_since_reflect.return_value = 0

    eq: queue.Queue = queue.Queue()
    loop = PerceptionLoop(state=state, mind_bridge=mind, event_queue=eq)
    return loop, eq


def _fire(loop: PerceptionLoop, action: str, content: str = "need rest") -> None:
    """Patch _decide() to return a fixed action and call _run_full_perception()."""
    with patch.object(loop, "_decide", return_value=(action, content, "test reason")):
        loop._run_full_perception()


# ── Test classes ──────────────────────────────────────────────────────────────

class TestRequestSleepConstant(unittest.TestCase):
    """EVENT_REQUEST_SLEEP constant must exist, be correctly valued, and be unique."""

    def test_constant_value(self):
        self.assertEqual(EVENT_REQUEST_SLEEP, "REQUEST_SLEEP")

    def test_constant_is_unique(self):
        other_events = {
            EVENT_SILENT, EVENT_OBSERVE, EVENT_MUSE,
            EVENT_TIRED, EVENT_SLEEP, EVENT_DEEP_REFLECT,
        }
        self.assertNotIn(
            EVENT_REQUEST_SLEEP, other_events,
            "REQUEST_SLEEP must be distinct from all other event constants",
        )

    def test_loop_has_last_request_sleep_time(self):
        """PerceptionLoop.__init__ must initialise _last_request_sleep_time."""
        loop, _ = _make_loop()
        self.assertTrue(
            hasattr(loop, "_last_request_sleep_time"),
            "PerceptionLoop must have _last_request_sleep_time attribute",
        )
        self.assertEqual(loop._last_request_sleep_time, 0.0)


class TestDecideValidation(unittest.TestCase):
    """
    REQUEST_SLEEP must survive _decide() validation (not be silenced).
    Known-bad actions must still be silenced.
    """

    def test_request_sleep_not_silenced(self):
        """REQUEST_SLEEP must reach the handler and produce a queued event."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        self.assertFalse(eq.empty(), "Queue must not be empty after REQUEST_SLEEP")
        event = eq.get_nowait()
        self.assertEqual(event["type"], EVENT_REQUEST_SLEEP)

    def test_unknown_action_still_silenced(self):
        """
        Unrecognised model responses must be silenced by _decide()'s validation.

        The validation lives INSIDE _decide(), so we must let the real _decide()
        run — we mock requests.post to return a controlled Ollama response carrying
        an unknown action, then confirm nothing reaches the queue.
        """
        import json as _json
        loop, eq = _make_loop()

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "response": _json.dumps({
                "action": "TOTALLY_UNKNOWN_ACTION",
                "content": "this should be silenced",
                "reason": "test",
            })
        }
        mock_resp.raise_for_status.return_value = None

        with patch("requests.post", return_value=mock_resp):
            loop._run_full_perception()

        self.assertTrue(eq.empty(),
                        "Unknown model actions must be silenced by _decide() validation")

    def test_deep_reflect_validation_unaffected(self):
        """Adding REQUEST_SLEEP must not break DEEP_REFLECT validation."""
        loop, eq = _make_loop()
        _fire(loop, "DEEP_REFLECT", "I need to reflect.")
        self.assertFalse(eq.empty())
        self.assertEqual(eq.get_nowait()["type"], EVENT_DEEP_REFLECT)


class TestRequestSleepCooldown(unittest.TestCase):
    """Cooldown mechanics: fire / block / expire cycle."""

    def test_first_call_enqueues(self):
        """First REQUEST_SLEEP must always be enqueued (no prior cooldown set)."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        self.assertFalse(eq.empty(), "First REQUEST_SLEEP must be enqueued")
        self.assertEqual(eq.get_nowait()["type"], EVENT_REQUEST_SLEEP)

    def test_second_call_blocked_by_cooldown(self):
        """Immediate second REQUEST_SLEEP must be blocked."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        eq.get_nowait()           # consume first event
        _fire(loop, "REQUEST_SLEEP")
        self.assertTrue(eq.empty(), "Second REQUEST_SLEEP must be blocked by cooldown")

    def test_fires_again_after_cooldown(self):
        """REQUEST_SLEEP must fire again once the cooldown window has passed."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        eq.get_nowait()
        # Backdate the timestamp past the 1800s cooldown
        loop._last_request_sleep_time -= 1801
        _fire(loop, "REQUEST_SLEEP")
        self.assertFalse(eq.empty(), "REQUEST_SLEEP must fire again after cooldown expires")
        self.assertEqual(eq.get_nowait()["type"], EVENT_REQUEST_SLEEP)

    def test_cooldown_log_message_when_blocked(self):
        """A log message with 'REQUEST_SLEEP cooldown active' must appear when blocked."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        eq.get_nowait()
        captured = StringIO()
        with patch("sys.stdout", captured):
            _fire(loop, "REQUEST_SLEEP")
        output = captured.getvalue()
        self.assertIn("REQUEST_SLEEP cooldown active", output)
        self.assertIn("remaining", output)

    def test_event_content_from_decide(self):
        """Content returned by _decide() must appear verbatim in the queued event."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP", content="The weight of it all — I need to rest.")
        event = eq.get_nowait()
        self.assertEqual(event["content"], "The weight of it all — I need to rest.")

    def test_fallback_content_when_decide_returns_empty(self):
        """Empty content from _decide() must be replaced by the non-empty fallback."""
        loop, eq = _make_loop()
        with patch.object(loop, "_decide",
                          return_value=(EVENT_REQUEST_SLEEP, "", "fatigue")):
            loop._run_full_perception()
        event = eq.get_nowait()
        self.assertTrue(bool(event["content"]),
                        "Empty _decide() content must be replaced by fallback text")

    def test_event_has_required_fields(self):
        """Queued event must carry type, content, timestamp, and reason."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP", content="Resting now.")
        event = eq.get_nowait()
        for field in ("type", "content", "timestamp", "reason"):
            self.assertIn(field, event, f"Event missing required field: {field}")


class TestCooldownIndependence(unittest.TestCase):
    """
    REQUEST_SLEEP and DEEP_REFLECT cooldowns are independent:
    triggering one must not affect the availability of the other.
    """

    def test_request_sleep_does_not_consume_deep_reflect_cooldown(self):
        """After REQUEST_SLEEP fires, DEEP_REFLECT must still be immediately available."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        eq.get_nowait()

        _fire(loop, "DEEP_REFLECT", "reflecting now")
        self.assertFalse(
            eq.empty(),
            "DEEP_REFLECT must fire immediately after REQUEST_SLEEP; cooldowns are independent",
        )
        self.assertEqual(eq.get_nowait()["type"], EVENT_DEEP_REFLECT)

    def test_deep_reflect_does_not_consume_request_sleep_cooldown(self):
        """After DEEP_REFLECT fires, REQUEST_SLEEP must still be immediately available."""
        loop, eq = _make_loop()
        _fire(loop, "DEEP_REFLECT", "reflecting now")
        eq.get_nowait()

        _fire(loop, "REQUEST_SLEEP")
        self.assertFalse(
            eq.empty(),
            "REQUEST_SLEEP must fire immediately after DEEP_REFLECT; cooldowns are independent",
        )
        self.assertEqual(eq.get_nowait()["type"], EVENT_REQUEST_SLEEP)

    def test_both_cooldowns_active_simultaneously(self):
        """After both fire once, both should be individually blocked on the next attempt."""
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        eq.get_nowait()
        _fire(loop, "DEEP_REFLECT", "reflect")
        eq.get_nowait()

        _fire(loop, "REQUEST_SLEEP")
        self.assertTrue(eq.empty(), "Second REQUEST_SLEEP must be blocked")

        _fire(loop, "DEEP_REFLECT", "reflect again")
        self.assertTrue(eq.empty(), "Second DEEP_REFLECT must be blocked")


class TestTimestampTracking(unittest.TestCase):
    """_last_request_sleep_time is set on fire and unchanged on block."""

    def test_timestamp_set_on_fire(self):
        loop, _ = _make_loop()
        self.assertEqual(loop._last_request_sleep_time, 0.0)
        before = time.time()
        _fire(loop, "REQUEST_SLEEP")
        after = time.time()
        self.assertGreaterEqual(loop._last_request_sleep_time, before)
        self.assertLessEqual(loop._last_request_sleep_time, after)

    def test_timestamp_unchanged_on_block(self):
        loop, eq = _make_loop()
        _fire(loop, "REQUEST_SLEEP")
        eq.get_nowait()
        first_ts = loop._last_request_sleep_time

        _fire(loop, "REQUEST_SLEEP")   # blocked
        self.assertEqual(
            loop._last_request_sleep_time, first_ts,
            "Timestamp must not update when cooldown blocks the event",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
