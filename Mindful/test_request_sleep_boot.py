"""Offline regression for quiet autonomous rest, replacing the obsolete request-to-owner contract."""
from __future__ import annotations

import queue
import unittest
from unittest.mock import MagicMock, patch

from mindful.perception import loop as mod
from mindful.companion import reflect


class QuietRestTest(unittest.TestCase):
    def setUp(self):
        self.state, self.mind, self.events = MagicMock(), MagicMock(), queue.Queue()
        self.state.get.return_value = {"fatigue": 70, "xp_total": 0, "is_hatched": 1, "name": "Echo", "species": "wraith", "mood": "tired"}
        self.loop = mod.PerceptionLoop(self.state, self.mind, self.events)
        self.loop.running = True
        self.loop._ticks_since_start = mod.STARTUP_GRACE_TICKS + 1
        self.now, self.wall = 100.0, 10000.0
        self.loop.last_conversation_time = self.wall - mod.CHAT_GRACE - 1
        for change in (patch.object(mod.time, "monotonic", side_effect=lambda: self.now),
                       patch.object(mod.time, "time", side_effect=lambda: self.wall),
                       patch.object(mod, "_conversation_active", MagicMock(**{"is_set.return_value": False})),
                       patch.object(mod, "_memory_revision", return_value=1)):
            change.start()
            self.addCleanup(change.stop)

    def fire(self, action, content="You need to rest."):
        with patch.object(self.loop, "_decide", return_value=(action, content, "synthetic")):
            self.loop._run_full_perception()

    def test_legacy_constants_still_distinct(self):
        self.assertEqual(mod.EVENT_REQUEST_SLEEP, "REQUEST_SLEEP")
        self.assertEqual(len({mod.EVENT_SILENT, mod.EVENT_OBSERVE, mod.EVENT_MUSE, *mod._REST_ACTIONS, mod.EVENT_DEEP_REFLECT}), 7)

    def test_legacy_model_rest_actions_never_speak_or_wait(self):
        for action in mod._REST_ACTIONS:
            self.fire(action)
            self.fire(action, "")
        self.assertTrue(self.events.empty())
        self.assertFalse(self.loop._sleep_requested)
        self.assertIsNone(self.loop._rest_started)
        self.assertEqual(self.loop._last_request_sleep_time, 0.0)

    def test_owner_fatigue_projection_is_not_an_observation(self):
        for content in ("You should rest.", "You deserve a break.", "You look tired.", "You're really exhausted.", "You need to go to bed.", "You would be tired.", "Are you tired?", "I need to rest."):
            self.fire(mod.EVENT_OBSERVE, content)
            self.fire(mod.EVENT_MUSE, content)
            self.fire(mod.EVENT_DEEP_REFLECT, content)
        self.assertTrue(self.events.empty())
        self.fire(mod.EVENT_OBSERVE, "The colors on that painting look beautiful.")
        self.assertEqual(self.events.get_nowait()["content"], "The colors on that painting look beautiful.")

    def test_still_can_reflect_without_repeat(self):
        self.fire(mod.EVENT_REQUEST_SLEEP)
        self.fire(mod.EVENT_DEEP_REFLECT, "Consolidating memories.")
        self.assertEqual(self.events.get_nowait()["type"], mod.EVENT_DEEP_REFLECT)
        self.fire(mod.EVENT_DEEP_REFLECT, "Again.")
        self.assertTrue(self.events.empty())

    def test_threshold_uses_own_energy_not_model(self):
        self.assertFalse(self.loop._quiet_rest_tick(mod.FATIGUE_SLEEP_SUGGESTION - 1))
        self.assertTrue(self.loop._quiet_rest_tick(mod.FATIGUE_SLEEP_SUGGESTION))
        self.assertTrue(self.loop.resting())
        self.assertTrue(self.events.empty())
        self.state.reduce_fatigue.assert_not_called()

    def test_skip_all_background_during_rest(self):
        self.assertTrue(self.loop._quiet_rest_tick(70))
        with patch.object(self.loop, "_maybe_emerge", side_effect=AssertionError), patch.object(self.loop, "_refresh_window_line", side_effect=AssertionError), patch.object(self.loop, "_check_curiosity", side_effect=AssertionError), patch.object(self.loop, "_run_full_perception", side_effect=AssertionError), patch.object(self.loop, "_run_inner_monologue", side_effect=AssertionError):
            self.loop.tick()
        self.mind.count_since_reflect.assert_not_called()
        self.state.add_fatigue.assert_not_called()
        self.assertTrue(self.events.empty())

    def test_completes_once_without_progress_credit_and_cooldown(self):
        self.loop._quiet_rest_tick(100)
        self.now += mod.QUIET_REST_SECONDS - 1
        self.assertTrue(self.loop._quiet_rest_tick(100))
        self.state.reduce_fatigue.assert_not_called()
        self.now += 1
        self.assertTrue(self.loop._quiet_rest_tick(100))
        self.state.reduce_fatigue.assert_called_once_with(mod.QUIET_REST_RELIEF)
        self.assertFalse(self.loop.resting())
        self.assertFalse(self.loop._quiet_rest_tick(100))
        self.state.increment_reflect_count.assert_not_called()
        self.state.add_xp.assert_not_called()
        self.fire(mod.EVENT_DEEP_REFLECT, "Must rest again.")
        self.assertTrue(self.events.empty())
        self.now += mod.SELF_REFLECT_COOLDOWN
        self.assertTrue(self.loop._quiet_rest_tick(100))

    def test_owner_chat_wakes_immediately_without_fake_relief(self):
        self.loop._quiet_rest_tick(70)
        self.loop.record_conversation()
        self.assertFalse(self.loop.resting())
        self.now += mod.QUIET_REST_SECONDS
        self.assertFalse(self.loop._quiet_rest_tick(70))
        self.state.reduce_fatigue.assert_not_called()
        self.assertTrue(self.events.empty())

    def test_recent_or_active_chat_and_startup_grace_prevent_rest(self):
        self.loop.last_conversation_time = self.wall
        self.assertFalse(self.loop._quiet_rest_tick(100))
        self.loop.last_conversation_time -= mod.CHAT_GRACE + 1
        mod._conversation_active.is_set.return_value = True
        self.assertFalse(self.loop._quiet_rest_tick(100))
        mod._conversation_active.is_set.return_value = False
        self.loop._ticks_since_start = mod.STARTUP_GRACE_TICKS
        self.assertFalse(self.loop._quiet_rest_tick(100))

    def test_clock_rollback_and_stop_are_not_completed_rest(self):
        self.loop._quiet_rest_tick(70)
        self.now -= 1
        self.assertTrue(self.loop._quiet_rest_tick(70))
        self.assertFalse(self.loop.resting())
        self.state.reduce_fatigue.assert_not_called()
        self.now += mod.SELF_REFLECT_COOLDOWN + 1
        self.loop._quiet_rest_tick(70)
        self.loop.stop()
        self.assertFalse(self.loop.resting())
        self.state.reduce_fatigue.assert_not_called()

    def test_manual_sleep_restart_suppresses_immediate_deep_rest(self):
        self.loop._thread = MagicMock()
        with patch.object(mod.threading, "Thread"):
            self.loop.start()
        self.loop._ticks_since_start = mod.STARTUP_GRACE_TICKS + 1
        self.assertFalse(self.loop._quiet_rest_tick(100))
        self.fire(mod.EVENT_DEEP_REFLECT)
        self.assertTrue(self.events.empty())

    def test_incomplete_manual_reflection_wake_is_truthful(self):
        self.state.is_hatched = True
        self.mind.last_reflect_complete = False
        with patch.object(reflect, "_run_growth_work"), patch.object(reflect, "_generate_sleep_wake_message", side_effect=AssertionError), patch("mindful.soma.being.get", return_value=None), patch("mindful.companion.personality.clear_history"):
            message = reflect.begin_deep_sleep(self.mind, self.state, self.events)
        self.assertIn("reflection was interrupted", message)
        self.state.set_fatigue.assert_not_called()
        self.state.increment_reflect_count.assert_not_called()
        self.state.reduce_fatigue.assert_called_once_with(reflect.FATIGUE_QUICK_REFLECT_REDUCTION)


if __name__ == "__main__":
    unittest.main()
