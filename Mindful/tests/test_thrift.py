"""Thinking only when it is useful, and saying things once. No Ollama needed.
Run: python tests/test_thrift.py"""
import os
import queue
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mindful.companion import personality as p  # noqa: E402
from mindful.core import gpu  # noqa: E402
from mindful.perception import loop as loop_mod, window  # noqa: E402


class SummaryTest(unittest.TestCase):
    def setUp(self):
        p.clear_history()
        self.addCleanup(p.clear_history)

    def chat(self, turns, ask, start=0):
        """Talk for some turns, and return the context used for the last reply."""
        out = None
        with patch.object(p, "_call_ollama_simple", side_effect=ask):
            for i in range(start, start + turns):
                out = p._manage_conversation_context(p._conversation_history)
                p._push_history("user", f"u{i}")
                p._push_history("assistant", f"a{i}")
        return out

    def test_long_chat_is_summarised_now_and_then(self):
        prompts = []

        def ask(prompt, max_tokens=0):
            prompts.append(prompt)
            return f"summary {len(prompts)}"

        summary, recent = self.chat(60, ask)
        # Once per message would be 43 calls here.
        self.assertLessEqual(len(prompts), 6)
        self.assertEqual(summary, f"summary {len(prompts)}")
        self.assertIn(f"summary {len(prompts) - 1}", prompts[-1])      # it builds on the one before
        self.assertEqual(recent[-1]["content"], "a58")
        self.assertGreaterEqual(len(recent), p.CONTEXT_VERBATIM_TURNS * 2)
        self.assertLessEqual(len(recent), p.CONTEXT_SUMMARY_THRESHOLD * 2)

    def test_every_message_is_summarised_or_shown(self):
        seen = []
        self.chat(60, lambda prompt, max_tokens=0: seen.append(prompt) or "s")
        _, recent = p._manage_conversation_context(p._conversation_history)
        text = "\n".join(seen) + "\n" + "\n".join(f"User: {m['content']}\n" for m in recent)
        for i in range(60):
            self.assertIn(f"User: u{i}\n", text)

    def test_failed_summary_keeps_the_old_one(self):
        self.chat(18, lambda prompt, max_tokens=0: "old")

        def fail(prompt, max_tokens=0):
            raise ConnectionError

        summary, recent = self.chat(12, fail, start=18)
        self.assertEqual(summary, "old")
        self.assertEqual(recent[-1]["content"], "a28")


class MemoryTest(unittest.TestCase):
    def test_what_was_just_said_is_not_repeated_as_a_memory(self):
        told = {"I like tea"}
        kept = p._untold([{"content": "2026-12-23 10:00 [user] I like tea"}, {"content": "2026-12-01 09:00 [user] My cat is Bo"},
                          {"content": "2026-12-01 09:00 [user] My cat is Bo"}, {"content": "[inner] It is quiet."}], told)
        self.assertEqual([m["content"][-12:] for m in kept], ["My cat is Bo", "It is quiet."])


class EventTest(unittest.TestCase):
    def setUp(self):
        self.loop = loop_mod.PerceptionLoop(state=MagicMock(), mind_bridge=MagicMock(), event_queue=queue.Queue())
        self.watcher = SimpleNamespace(switches=0, away=False)
        self.busy = False
        self.clock = 10_000.0
        for target in (patch.object(window, "get", lambda: self.watcher), patch.object(gpu, "gpu_busy", lambda: self.busy),
                       patch.object(loop_mod.time, "time", lambda: self.clock)):
            target.start()
            self.addCleanup(target.stop)

    def think(self, mood="content"):
        self.clock += 90
        return self.loop._worth_thinking("monologue", mood)

    def test_quiet_hour_costs_a_few_thoughts(self):
        self.assertEqual(sum(self.think() for _ in range(40)), 4)

    def test_something_new_is_worth_a_thought(self):
        self.think()
        self.assertFalse(self.think())
        self.watcher.switches += 1
        self.assertTrue(self.think())
        self.assertTrue(self.think("lonely"))
        self.loop.last_conversation_time = 1.0
        self.assertTrue(self.think("lonely"))
        self.assertFalse(self.think("lonely"))

    def test_nothing_new_matters_while_the_user_is_away(self):
        self.think()
        self.watcher.away = True
        self.assertFalse(self.think("lonely"))

    def test_an_event_during_a_game_is_kept_for_later(self):
        self.think()
        self.watcher.switches += 1
        self.busy = True
        self.assertFalse(self.think())
        self.busy = False
        self.assertTrue(self.think())

    def test_zero_turns_it_off(self):
        with patch.object(loop_mod, "THOUGHT_HEARTBEAT", 0):
            self.assertTrue(all(self.think() for _ in range(5)))


class UsageTest(unittest.TestCase):
    def test_counts_per_purpose_without_any_text(self):
        reply = {"response": "secret", "prompt_eval_count": 900, "eval_count": 40, "total_duration": 2_000_000_000}
        with patch.object(gpu, "_usage", {}), patch.object(gpu, "gpu_busy", return_value=False), \
                patch.object(gpu, "_maybe_on_cpu", False), patch.object(gpu.requests, "post") as post:
            post.return_value.json.return_value = reply

            def _dream():
                gpu.llm_post("http://localhost/api/generate", json={"model": "m", "prompt": "secret"})

            _dream()
            _dream()
            out = gpu.usage()
        self.assertEqual(out["dream"]["calls"], 2)
        self.assertEqual(out["dream"]["largest_prompt"], 900)
        self.assertEqual(out["dream"]["seconds"], 4.0)
        self.assertNotIn("secret", repr(out))


if __name__ == "__main__":
    unittest.main()
