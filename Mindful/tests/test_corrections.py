"""What the owner corrects stays corrected. No Ollama and no MIND database needed.
Run: python tests/test_corrections.py"""
import os
import queue
import sys
import tempfile
import unittest
from types import ModuleType
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mindful.companion import personality as p  # noqa: E402
from mindful.core.config import QUICK_REFLECT_THRESHOLD, STARTUP_GRACE_TICKS  # noqa: E402
from mindful.memory import corrections  # noqa: E402
from mindful.memory.bridge import MINDBridge  # noqa: E402
from mindful.perception import loop as loop_mod  # noqa: E402

WRONG = "My cat is called Max"


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = os.path.join(folder.name, "test.db")
        self.book = corrections.Corrections(self.db)
        patcher = patch.object(corrections, "_instance", self.book)
        patcher.start()
        self.addCleanup(patcher.stop)
        p.clear_history()
        self.addCleanup(p.clear_history)


class RuleTest(Base):
    def test_hides_the_memory_and_what_was_made_of_it(self):
        self.book.add(WRONG, "The cat is called Bo")
        self.assertTrue(self.book.hides("2026-12-01 09:00 [user] my cat is called Max!"))
        self.assertTrue(self.book.hides("[BELIEF] The user's cat, Max, matters to them"))   # written later by MIND
        self.assertFalse(self.book.hides("The user has a cat"))
        self.assertFalse(self.book.hides("Max is a colleague"))

    def test_survives_a_restart(self):
        self.book.add(WRONG, "The cat is called Bo")
        again = corrections.Corrections(self.db)
        self.assertTrue(again.hides(WRONG))
        self.assertIn("Bo", again.prompt_text())

    def test_newest_correction_comes_first(self):
        self.book.add(WRONG, "The cat is called Bo")
        self.book.add("The cat is called Bo", "The cat is called Kit")
        self.book.add("I live in Oslo", "I live in Bergen")
        text = self.book.prompt_text()
        self.assertIn("Bergen", text.splitlines()[0])
        self.assertIn("Kit", text)
        self.assertNotIn("Bo", text)                  # replaced by a newer correction

    def test_one_word_hides_nothing_but_the_right_version_counts(self):
        self.book.add("My name is Max", "My name is Robin")
        self.assertFalse(self.book.hides("Max is a colleague"))
        self.assertIn("Robin", self.book.prompt_text())

    def test_forgetting_does_not_name_the_thing(self):
        self.book.add(WRONG)
        self.assertEqual(self.book.prompt_text(), "")

    def test_undo(self):
        row = self.book.add(WRONG)
        self.assertTrue(self.book.undo(row["id"]))
        self.assertFalse(self.book.undo(row["id"]))
        self.assertFalse(self.book.hides(WRONG))

    def test_too_vague(self):
        for text in ("", "Max", "my name is Max"):
            with self.assertRaises(ValueError):
                self.book.add(text)

    def test_prompt_stays_small(self):
        for i in range(30):
            self.book.add(f"wrong thing {i}", "x" * 500)
        self.assertLessEqual(len(self.book.prompt_text()), corrections.MAX_IN_PROMPT * (corrections.MAX_CHARS + 6))


    def clutter(self):
        for n in range(12):
            self.book.add(f"Door {n} was painted crimson", f"Door {n} is painted green")

    def test_old_correction_survives_unrelated_clutter(self):
        self.book.add("The cat is called Moxley", "Their cat is called Tom")
        self.clutter()
        text = self.book.prompt_text("What is the name of the cat?")
        self.assertIn("called Tom", text)
        self.assertNotIn("Moxley", text)
        self.assertEqual(len(text.splitlines()), corrections.MAX_IN_PROMPT)
        self.assertNotIn("called Tom", self.book.prompt_text())

    def test_original_subject_finds_corrected_replacement(self):
        self.book.add("I own a wooden boat named Heron", "I own a small canoe named Otter")
        self.clutter()
        text = self.book.prompt_text("Which boat is mine?")
        self.assertIn("canoe named Otter", text)
        self.assertNotIn("Heron", text)
        self.assertNotIn("wooden boat", text)
        self.assertEqual(text, corrections.Corrections(self.db).prompt_text("Which boat is mine?"))

    def test_unrelated_or_empty_query_keeps_order(self):
        self.clutter()
        self.assertEqual(self.book.prompt_text("What about astronomy?"), self.book.prompt_text())
        self.assertEqual(self.book.prompt_text("Which one?"), self.book.prompt_text())
        self.assertEqual(self.book.prompt_text("Which door?"), self.book.prompt_text())

    def test_query_cannot_resurrect_a_superseded_or_forgotten_fact(self):
        self.book.add("The cat is called Moxley", "The cat is called Tom")
        self.book.add("The cat is called Tom", "The cat is called Kit")
        self.book.add("Secret code Violet")
        self.clutter()
        text = self.book.prompt_text("Cat Tom, secret code Violet")
        self.assertIn("called Kit", text)
        self.assertNotIn("called Tom", text)
        self.assertNotIn("Moxley", text)
        self.assertNotIn("Violet", text)

    def test_undone_correction_is_not_eligible(self):
        row = self.book.add("The cat is called Moxley", "The cat is called Tom")
        self.clutter()
        self.assertIn("called Tom", self.book.prompt_text("cat"))
        self.book.undo(row["id"])
        self.assertNotIn("called Tom", self.book.prompt_text("cat"))

    def test_query_keeps_the_character_budget(self):
        for i in range(30):
            self.book.add(f"wrong item {i}", f"topic {i} " + "x" * 500)
        text = self.book.prompt_text("topic 2")
        self.assertLessEqual(len(text), corrections.MAX_IN_PROMPT * (corrections.MAX_CHARS + 6))
        self.assertEqual(len(text.splitlines()), corrections.MAX_IN_PROMPT)

class BridgeTest(Base):
    def test_every_way_of_reading_is_filtered(self):
        def rows(*args, **kwargs):
            return [{"content": WRONG}, {"content": "The user likes tea"}]

        store, retriever = ModuleType("mind.memory.store"), ModuleType("mind.retrieval.retriever")
        for name in ("get_active_memories", "get_beliefs", "get_contradictions", "get_patterns", "get_inner_monologue_memories"):
            setattr(store, name, rows)
        retriever.retrieve = rows
        fakes = {"mind": ModuleType("mind"), "mind.memory": ModuleType("mind.memory"), "mind.memory.store": store,
                 "mind.retrieval": ModuleType("mind.retrieval"), "mind.retrieval.retriever": retriever}
        bridge = MINDBridge.__new__(MINDBridge)
        bridge._db_path = "unused"
        self.book.add(WRONG)
        for busy in (None, OSError("busy")):                 # also when MIND's database can't be changed now
            bridge.apply_corrections = MagicMock(side_effect=busy)
            with patch.dict(sys.modules, fakes):
                for read in (lambda: bridge.retrieve_for_context("cat"), bridge.retrieve_recent, bridge.get_all_memories, bridge.get_beliefs,
                             bridge.get_contradictions, bridge.get_patterns, bridge.get_inner_monologue):
                    self.assertEqual([m["content"] for m in read()], ["The user likes tea"])
            self.assertEqual(bridge.apply_corrections.call_count, 4)      # those with a limit, once each


class SessionTest(Base):
    def talk(self, turns):
        for i in range(turns):
            p._push_history("user", WRONG if i == 0 else f"message {i}")
            p._push_history("assistant", f"answer {i}")

    def test_the_cached_summary_does_not_bring_it_back(self):
        self.talk(17)
        with patch.object(p, "_call_ollama_simple", return_value="They have a cat, Max."):
            self.assertIn("Max", p._manage_conversation_context(p._conversation_history)[0])
        self.book.add(WRONG)
        p.apply_corrections()
        prompts = []
        with patch.object(p, "_call_ollama_simple", side_effect=lambda prompt, max_tokens=0: prompts.append(prompt) or "new"):
            summary, recent = p._manage_conversation_context(p._conversation_history)
        self.assertNotIn("Max", summary + repr(recent) + "".join(prompts))

    def test_a_summary_being_written_meanwhile_is_dropped(self):
        self.talk(17)

        def slow(prompt, max_tokens=0):
            self.book.add(WRONG)
            p.apply_corrections()
            return "They have a cat, Max."

        with patch.object(p, "_call_ollama_simple", side_effect=slow):
            summary, _ = p._manage_conversation_context(p._conversation_history)
        self.assertEqual(summary, "")
        self.assertEqual(p._summary["text"], "")


class GamingTest(unittest.TestCase):
    def test_no_reflection_while_the_gpu_is_busy(self):
        events, state, mind = queue.Queue(), MagicMock(), MagicMock()
        state.get.return_value = {"fatigue": 0, "is_hatched": 1, "mood": "content"}
        mind.count_since_reflect.return_value = QUICK_REFLECT_THRESHOLD
        mind.reflect_failures = 0
        loop = loop_mod.PerceptionLoop(state=state, mind_bridge=mind, event_queue=events)
        loop._ticks_since_start = STARTUP_GRACE_TICKS + 1
        with patch.object(loop, "should_capture_screen", return_value=False), patch.object(loop, "_maybe_emerge", return_value=False):
            with patch("mindful.core.gpu.gpu_busy", return_value=True):
                loop.tick()
            self.assertTrue(events.empty())
            with patch("mindful.core.gpu.gpu_busy", return_value=False):
                loop.tick()
        self.assertEqual(events.get_nowait()["type"], loop_mod.EVENT_REFLECT)


if __name__ == "__main__":
    unittest.main()
