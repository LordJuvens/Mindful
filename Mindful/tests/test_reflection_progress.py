"""Short sessions add up to a reflection, and nothing unread is counted as read (Y12).
MIND's real code on throwaway databases. No model, no torch, no window.
Run: python -m pytest tests/test_reflection_progress.py"""
import json
import os
import queue
import sqlite3
import sys
import threading
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_mind_calls as calls  # noqa: E402  (its Base: two databases, and a model that is made up)
from mindful.core.config import QUICK_REFLECT_COOLDOWN, QUICK_REFLECT_THRESHOLD, STARTUP_GRACE_TICKS  # noqa: E402
from mindful.core.gpu import LLMDeferred  # noqa: E402
from mindful.memory import bridge as bridge_mod, corrections, mind_calls  # noqa: E402
from mindful.memory.reflection_progress import ReflectionProgress  # noqa: E402
from mindful.perception import loop as loop_mod  # noqa: E402


class Crash(BaseException):
    """The power goes out: no except-block in the code under test may catch this."""


class Base(calls.Base):
    def setUp(self):
        super().setUp()
        self.start()

    def start(self):
        """Mindful starts: only the files are left. Gives what is waiting."""
        corrections._instance = self.book = corrections.Corrections(self.own_db)      # calls.Base puts the old one back
        with patch("dotenv.load_dotenv"):
            self.bridge = bridge_mod.MINDBridge(self.mind_db)
        return self.bridge.count_since_reflect()

    def talk(self, times=2):
        for n in range(times):
            self.bridge.store_conversation(f"I went swimming {n}", "How nice.")

    def noted(self):
        with closing(sqlite3.connect(self.own_db)) as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name='reflection_progress'").fetchone():
                return []
            return c.execute("SELECT * FROM reflection_progress ORDER BY store").fetchall()

    def copy(self, source, target):
        with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
            a.backup(b)

    def reflect(self):
        self.bridge.quick_reflect()
        return self.bridge.last_reflect_complete


class SessionsTest(Base):
    def test_three_sessions_of_four_memories(self):
        for session in range(3):
            self.assertEqual(self.start(), 4 * session)
            self.talk()
            self.assertEqual(self.bridge.count_since_reflect(), 4 * (session + 1))
        self.assertGreaterEqual(self.start(), QUICK_REFLECT_THRESHOLD)

    def test_done_stays_done(self):
        self.talk()
        self.answer = lambda prompt: json.dumps([{"belief": "The user likes water", "confidence": 0.9}])
        self.assertTrue(self.reflect())
        self.assertIn("[BELIEF] The user likes water", self.status())       # which is no reason to do it again
        self.assertEqual([self.start() for _ in range(3)], [0, 0, 0])
        self.talk(1)
        self.assertEqual(self.start(), 2)

    def test_what_reflection_makes_does_not_count(self):
        for kind in ("SCHEMA", "BELIEF", "CONTRADICTION", "PATTERN"):
            self.bridge._save(f"a {kind}", kind, "SYSTEM_INFERRED")
        self.assertEqual(self.start(), 0)
        self.bridge._save("a belief of its own", "BELIEF", "SELF_NOTED")
        self.bridge._save("How nice.", "EPISODIC", "SYSTEM_INFERRED")        # a reply counts, as before
        self.assertEqual(self.start(), 2)

    def test_what_was_corrected_does_not_count(self):
        self.remember(calls.WRONG, "I like tea")
        self.book.add(calls.WRONG)
        self.bridge.apply_corrections()
        self.assertEqual(self.start(), 1)

    def test_stored_during_a_reflection(self):
        self.talk()

        def answer(prompt):
            self.remember("I also like tea")
            return "[]"

        self.answer = answer
        self.assertTrue(self.reflect())
        self.assertEqual(self.bridge.count_since_reflect(), 1)
        self.assertEqual(self.start(), 1)

    def test_stored_just_after_it_looked_for_the_newest(self):
        self.talk()
        newest = ReflectionProgress.newest

        def look(progress):
            point = newest(progress)
            self.remember("I also like tea")
            return point

        with patch.object(ReflectionProgress, "newest", look):
            self.assertTrue(self.reflect())
        self.assertEqual(self.bridge.count_since_reflect(), 1)
        self.assertEqual(self.start(), 1)

    def test_stored_while_counting_again(self):
        self.talk()
        waiting = ReflectionProgress.waiting

        def count(progress):
            found = waiting(progress)
            self.other = threading.Thread(target=self.remember, args=("I also like tea",), daemon=True)
            self.other.start()
            self.other.join(timeout=0.3)                        # stored by now, but it has to wait to be counted
            return found

        with patch.object(ReflectionProgress, "waiting", count):
            self.bridge.recount()
        self.other.join(timeout=20)
        self.assertEqual(self.bridge.count_since_reflect(), 5)
        self.assertEqual(self.start(), 5)

    def test_no_text_is_kept(self):
        self.talk()
        self.assertTrue(self.reflect())
        with closing(sqlite3.connect(self.mind_db)) as c:
            store = "{} {}".format(*c.execute("SELECT id, started_at FROM sessions ORDER BY id LIMIT 1").fetchone())
            newest = c.execute("SELECT id, created_at FROM memories ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(self.noted(), [(store, *newest)])


class UnfinishedTest(Base):
    def assertKept(self):
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual((self.noted(), self.bridge.count_since_reflect()), ([], 4))
        self.assertEqual(self.start(), 4)

    def test_a_game_an_error_or_no_usable_answer(self):
        def reply(**how):
            answer = MagicMock()
            answer.json.configure_mock(**how)
            return {"return_value": answer}

        self.talk()
        for name, how in {"a game": {"side_effect": LLMDeferred("game")}, "no Ollama": {"side_effect": ConnectionError()},
                          "no JSON": reply(side_effect=ValueError()), "an error": reply(return_value={"error": "no such model"}),
                          "nothing": reply(return_value={"response": None}), "no answer in it": reply(return_value={}),
                          "empty": reply(return_value={"response": ""}), "only white space": reply(return_value={"response": " \n\t"}),
                          "a number": reply(return_value={"response": 5}), "a list": reply(return_value=["[]"])}.items():
            with self.subTest(name), patch.object(mind_calls, "llm_post", **how):
                self.reflect()
                self.assertEqual(self.bridge.reflect_failures, 0 if name == "a game" else 1)
                self.assertKept()
        self.assertTrue(self.reflect())
        self.assertEqual(self.start(), 0)

    def test_a_game_started_before_it_begins(self):
        """MIND isn't even called: it would compare all memories first."""
        self.talk()
        with patch("mindful.core.gpu.gaming", return_value=True), patch.object(calls.reflect, "run_reflection") as run:
            self.reflect()
        run.assert_not_called()
        self.assertEqual((self.prompts, self.bridge.reflect_failures), ([], 0))
        self.assertKept()

    def test_a_belief_that_could_not_be_stored(self):
        """MIND only prints this error, and goes on."""
        self.talk()
        self.answer = lambda prompt: json.dumps([{"belief": "The user likes water", "confidence": 0.9}])
        with patch.object(calls.reflect, "embed", side_effect=OSError):
            self.reflect()
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.bridge.reflect_failures, 1)
        self.assertKept()

    def test_an_error_that_ends_it(self):
        self.talk()
        with patch.object(calls.reflect, "run_reflection", side_effect=RuntimeError):
            for times in (1, 2):
                self.reflect()
                self.assertEqual(self.bridge.reflect_failures, times)
        self.assertEqual(self.bridge.count_since_reflect(), 4)
        self.assertTrue(self.reflect())
        self.assertEqual((self.bridge.reflect_failures, self.bridge.count_since_reflect()), (0, 0))

    def test_the_journal_becomes_unreadable_and_nothing_is_written(self):
        self.talk()

        def answer(prompt):
            with closing(sqlite3.connect(self.own_db)) as c, c:
                c.execute("DROP TABLE erased_marks")
            return "[]"

        self.answer = answer
        self.reflect()
        self.assertKept()

    def test_the_database_is_replaced_meanwhile(self):
        self.talk()

        def answer(prompt):
            with closing(sqlite3.connect(self.mind_db)) as c, c:
                c.execute("UPDATE sessions SET started_at='another start' WHERE id=1")
            return "[]"

        self.answer, state = answer, MagicMock()
        calls.sleep.quick_reflect(self.bridge, state)
        state.reduce_fatigue.assert_not_called()                # no rest for this one
        state.increment_reflect_count.assert_not_called()
        self.assertEqual(self.bridge.reflect_failures, 1)
        self.assertKept()

    def while_it_waits(self, change):
        """Reflect, while another program is writing in Mindful's database just when it
        is to be noted. change(its connection) happens before that program is done."""
        save, seen = ReflectionProgress.save, []

        def blocked(progress, *args):
            other = sqlite3.connect(self.own_db, check_same_thread=False, isolation_level=None)
            other.execute("BEGIN IMMEDIATE")

            def finish():
                try:
                    threading.Event().wait(0.2)                 # by then the reflection is waiting
                    change(other)
                    seen.append(True)
                finally:
                    if other.in_transaction:
                        other.execute("COMMIT")
                    other.close()

            thread = threading.Thread(target=finish, daemon=True)
            thread.start()
            try:
                save(progress, *args)
            finally:
                thread.join(timeout=20)

        with patch.object(ReflectionProgress, "save", blocked):
            complete = self.reflect()
        self.assertEqual(seen, [True])
        return complete

    def test_it_only_had_to_wait(self):
        self.talk()
        self.assertTrue(self.while_it_waits(lambda other: None))
        self.assertEqual((self.bridge.count_since_reflect(), len(self.noted())), (0, 1))

    def test_the_owner_erases_something_while_it_waits(self):
        """The real way: the eraser stops the reflection, and waits for it to end."""
        self.talk()
        journal, outcomes = self.bridge.erasure(), []
        ids = journal.scope([1])

        def erase(other):
            self.eraser = threading.Thread(target=lambda: outcomes.append(journal.start("operation-1", ids).status), daemon=True)
            self.eraser.start()
            for _ in range(500):
                if mind_calls._stopped:
                    return
                threading.Event().wait(0.01)

        self.assertFalse(self.while_it_waits(erase))
        self.eraser.join(timeout=20)
        self.assertEqual(outcomes, ["done"])                    # so they don't wait for each other
        self.assertEqual((self.noted(), self.bridge.count_since_reflect(), self.bridge.reflect_failures), ([], 4, 0))
        self.assertEqual(self.start(), 3)

    def test_a_correction_waits_until_it_is_noted(self):
        self.talk()
        done = []

        def correct(other):
            def change():
                with self.book.changing:
                    self.book.add("I went to Mars")
                    mind_calls.stop()
                    done.append(True)

            self.owner = threading.Thread(target=change, daemon=True)
            self.owner.start()

        self.assertTrue(self.while_it_waits(correct))
        self.owner.join(timeout=20)
        self.assertEqual((done, len(self.noted())), ([True], 1))

    def test_the_database_is_replaced_while_it_waits(self):
        self.talk()

        def replace(other):
            with closing(sqlite3.connect(self.mind_db)) as c, c:
                c.execute("UPDATE sessions SET started_at='another start' WHERE id=1")

        self.assertFalse(self.while_it_waits(replace))
        self.assertEqual(self.bridge.reflect_failures, 1)
        self.assertKept()

    def test_the_journal_becomes_unreadable_while_it_waits(self):
        self.talk()
        self.assertFalse(self.while_it_waits(lambda other: other.execute("DROP TABLE erased_marks")))
        self.assertKept()

    def test_the_journal_has_to_be_made_anew_while_it_waits(self):
        """As after a failed recover(). Making it would wait for the note itself."""
        self.talk()
        self.bridge.erasure().start("operation-1", [1])

        def forget(other):
            self.bridge._journal = (None, None)

        self.assertFalse(self.while_it_waits(forget))
        self.assertEqual((self.noted(), self.bridge.count_since_reflect()), ([], 4))
        self.assertTrue(self.reflect())
        self.assertEqual(self.bridge.count_since_reflect(), 0)

    def test_cancelled_and_then_it_cannot_be_noted(self):
        def fail(*args):
            mind_calls.stop()
            raise sqlite3.OperationalError("database is locked")

        self.talk()
        with patch.object(ReflectionProgress, "save", fail):
            self.reflect()
        self.assertEqual(self.bridge.reflect_failures, 0)       # the owner's change is no failure
        self.assertKept()

    def test_a_correction_meanwhile(self):
        self.talk()

        def answer(prompt):
            self.book.add("I went to Mars")
            mind_calls.stop()
            return "[]"

        self.answer = answer
        self.reflect()
        self.assertKept()

    def test_a_correction_just_before_it_is_noted(self):
        self.talk()
        apply, times = self.bridge.apply_corrections, []

        def last():
            apply()
            times.append(1)
            if len(times) == 2:                                 # after the last write of the reflection
                mind_calls.stop()

        with patch.object(self.bridge, "apply_corrections", last):
            self.reflect()
        self.assertEqual(len(times), 2)
        self.assertKept()

    def test_the_power_goes_out_around_noting_it(self):
        save = ReflectionProgress.save

        def after(progress, *args):
            save(progress, *args)
            raise Crash

        self.talk()
        for crash, left in ((Crash, 4), (after, 0)):
            with self.subTest(left=left), patch.object(ReflectionProgress, "save", autospec=True, side_effect=crash):
                with self.assertRaises(Crash):
                    self.reflect()
                self.assertEqual(self.start(), left)

    def test_it_cannot_be_noted(self):
        """Then it is done again, in this session or after a restart."""
        self.talk()
        with patch.object(ReflectionProgress, "save", side_effect=sqlite3.OperationalError):
            self.assertTrue(self.reflect())
        self.assertEqual((self.bridge.count_since_reflect(), self.bridge.reflect_failures), (4, 1))
        self.assertTrue(self.reflect())
        self.assertEqual((self.bridge.count_since_reflect(), self.bridge.reflect_failures), (0, 0))
        self.assertEqual(self.start(), 0)

    def test_the_note_cannot_be_read(self):
        with closing(sqlite3.connect(self.own_db)) as c, c:
            c.execute("CREATE TABLE reflection_progress (something TEXT)")
        self.talk()
        self.assertEqual(self.start(), 4)                       # when in doubt, all of it
        self.assertTrue(self.reflect())                         # everything else goes on
        self.assertEqual((self.bridge.count_since_reflect(), self.bridge.reflect_failures), (4, 1))


class AnotherCopyTest(Base):
    def setUp(self):
        super().setUp()
        self.older, self.newer = self.mind_db + "-older", self.mind_db + "-newer"

    def test_an_older_copy_with_the_numbers_given_out_again(self):
        self.talk()
        self.copy(self.mind_db, self.older)
        self.talk()
        self.assertTrue(self.reflect())
        noted = self.noted()
        self.assertEqual(noted[0][1], 8)
        self.copy(self.mind_db, self.newer)

        self.copy(self.older, self.mind_db)
        self.assertEqual(self.start(), 4)                       # when in doubt, all of it
        self.talk()                                             # numbers 5 to 8 again, at another time
        self.assertEqual(self.start(), 8)
        self.assertEqual(self.noted(), noted)                   # counting changes nothing

        self.copy(self.newer, self.mind_db)
        self.assertEqual(self.start(), 0)

    def test_after_a_reflection_on_the_older_copy(self):
        self.talk()
        self.copy(self.mind_db, self.older)
        self.talk()
        self.assertTrue(self.reflect())
        self.copy(self.mind_db, self.newer)
        self.copy(self.older, self.mind_db)
        self.start()
        self.talk(1)
        self.assertTrue(self.reflect())
        self.assertEqual(self.start(), 0)
        self.copy(self.newer, self.mind_db)                     # its number 6 is another memory
        self.assertEqual(self.start(), 8)

    def erase(self, operation, memory_id):
        journal = self.bridge.erasure()
        self.assertEqual(journal.start(operation, journal.scope([memory_id])).status, "done")

    def test_the_noted_memory_is_erased(self):
        self.talk()
        self.assertTrue(self.reflect())
        self.erase("operation-1", 2)                            # another one changes nothing
        self.assertEqual(self.start(), 0)
        self.erase("operation-2", 4)
        self.assertEqual(self.start(), 2)                       # when in doubt, all that is left
        self.assertTrue(self.reflect())
        self.assertEqual((self.start(), self.noted()[0][1]), (0, 3))

    def test_its_number_is_given_out_and_erased_again_in_an_older_copy(self):
        """Codex's case: a mark of the noted memory, and its number already used, and
        still most memories here were never looked at."""
        self.talk(1)
        self.copy(self.mind_db, self.older)
        self.talk(1)
        self.assertTrue(self.reflect())
        self.assertEqual(self.noted()[0][1], 4)
        self.erase("operation-1", 4)
        self.copy(self.older, self.mind_db)
        self.assertEqual(self.start(), 2)
        self.talk()                                             # numbers 3 to 6
        self.erase("operation-2", 4)
        self.assertEqual(self.start(), 5)

    def test_another_database(self):
        self.talk()
        self.assertTrue(self.reflect())
        first, self.mind_db = self.mind_db, self.mind_db + "-another"
        self.assertEqual(self.start(), 0)
        self.talk(1)
        self.assertEqual(self.start(), 2)
        self.assertTrue(self.reflect())
        self.assertEqual(len(self.noted()), 2)
        self.mind_db = first
        self.assertEqual(self.start(), 0)


class ReplacedWhileReflectingTest(Base):
    """Y6: MIND archives the sources of a summary by number. In another database those
    numbers can be the owner's words."""

    SEEN = ["A bookcase in the hall", "A tall bookcase against a wall", "The hall has a wooden bookcase"]
    OWNER = ["I like tea", "I live in Oslo", "My sister is called Ada"]

    def setUp(self):
        super().setUp()
        older, newer = self.mind_db + "-older", self.mind_db + "-newer"
        self.copy(self.mind_db, older)
        seen = [self.bridge._save(text, "SEMANTIC", "VISUAL_OBSERVATION") for text in self.SEEN]
        self.copy(self.mind_db, newer)
        self.copy(older, self.mind_db)
        self.assertEqual(self.remember(*self.OWNER), seen)      # the same numbers
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("UPDATE memories SET created_at='2020-01-01T00:00:00+00:00'")
        self.copy(self.mind_db, older)
        self.copy(newer, self.mind_db)
        self.older = older
        self.start()
        self.answer = lambda prompt: "There is a bookcase in the hall."

    def assertUntouched(self, texts):
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.reflect_failures, 0)
        self.assertEqual((len(self.prompts), self.noted()), (1, []))
        self.assertEqual(self.status(), dict.fromkeys(texts, "ACTIVE"))

    def test_not_replaced(self):
        self.assertTrue(self.reflect())
        self.assertEqual(sorted(self.status().values()), ["ACTIVE"] + ["ARCHIVED"] * 3)

    def test_an_older_copy_while_the_model_is_busy(self):
        def answer(prompt):
            self.copy(self.older, self.mind_db)
            return "There is a bookcase in the hall."

        self.answer = answer
        self.reflect()
        self.assertUntouched(self.OWNER)

    def just_before_writing(self, change):
        """MIND looks at the clock between the answer and the write."""
        clock, done = calls.reflect._now_iso, []

        def look():
            if self.prompts and not done:
                done.append(True)
                change()
            return clock()

        with patch.object(calls.reflect, "_now_iso", look):
            self.reflect()
        self.assertEqual(done, [True])

    def test_an_older_copy_just_before_it_writes(self):
        self.just_before_writing(lambda: self.copy(self.older, self.mind_db))
        self.assertUntouched(self.OWNER)

    def test_another_database_just_before_it_writes(self):
        def replace():
            with closing(sqlite3.connect(self.mind_db)) as c, c:
                c.execute("UPDATE sessions SET started_at='another start' WHERE id=(SELECT MIN(id) FROM sessions)")

        self.just_before_writing(replace)
        self.assertUntouched(self.SEEN)


class LoopTest(Base):
    def ticks(self, loop, count, busy=False):
        """How many reflections the real loop asks for. self.opened: how often it
        opened a database for that."""
        with patch.object(loop, "should_capture_screen", return_value=False), patch.object(loop, "_maybe_emerge", return_value=False), \
                patch.object(loop, "accumulate_fatigue"), patch.object(loop, "_refresh_window_line"), \
                patch("mindful.core.gpu.gpu_busy", return_value=busy), \
                patch("sqlite3.connect", side_effect=sqlite3.connect) as connect:
            for _ in range(count):
                loop.tick()
        self.opened = connect.call_count
        found = []
        while not loop.event_queue.empty():
            found.append(loop.event_queue.get_nowait()["type"])
        return found.count(loop_mod.EVENT_REFLECT)

    def loop(self):
        state = MagicMock()
        state.get.return_value = {"fatigue": 0, "is_hatched": 1, "mood": "content", "xp_total": 0}
        return loop_mod.PerceptionLoop(state=state, mind_bridge=self.bridge, event_queue=queue.Queue())

    def test_what_was_left_waits_for_the_start_and_for_a_game(self):
        self.talk(6)
        self.assertEqual(self.start(), 12)
        loop = self.loop()
        self.assertEqual((self.ticks(loop, STARTUP_GRACE_TICKS), self.opened), (0, 0))
        self.assertEqual((self.ticks(loop, 1, busy=True), self.opened), (0, 0))
        self.assertEqual(self.ticks(loop, 1), 1)
        self.assertGreater(self.opened, 0)                      # only when it is about to ask
        self.assertEqual((self.ticks(loop, 2), self.opened), (0, 0))
        self.assertTrue(self.reflect())
        self.assertEqual(self.start(), 0)
        self.assertEqual((self.ticks(self.loop(), STARTUP_GRACE_TICKS + 3), self.opened), (0, 0))       # idle: no work again

    def test_erased_since_so_there_is_too_little(self):
        self.talk(6)
        loop = self.loop()
        loop._ticks_since_start = STARTUP_GRACE_TICKS
        journal = self.bridge.erasure()
        self.assertEqual(journal.start("operation-1", journal.scope([1])).status, "done")
        self.assertEqual(self.bridge.count_since_reflect(), 12)
        self.assertEqual(self.ticks(loop, 1), 0)
        self.assertEqual(self.bridge.count_since_reflect(), 11)
        self.assertEqual((self.ticks(loop, 1), self.opened), (0, 0))
        self.remember("I like tea")                             # and that didn't start the cooldown
        self.assertEqual(self.ticks(loop, 1), 1)

    def test_it_waits_longer_after_every_failure(self):
        self.talk(6)
        for failures, times in ((0, 1), (1, 1), (2, 2), (3, 4), (5, 16), (50, 16)):
            clock = SimpleNamespace(now=1_000_000.0)
            with self.subTest(failures=failures), patch.object(loop_mod, "time", SimpleNamespace(time=lambda: clock.now, monotonic=lambda: clock.now)):
                loop = self.loop()
                loop._ticks_since_start = STARTUP_GRACE_TICKS
                self.bridge.reflect_failures = failures
                self.assertEqual(self.ticks(loop, 1), 1)
                clock.now += QUICK_REFLECT_COOLDOWN * times - 1
                self.assertEqual(self.ticks(loop, 1), 0)
                clock.now += 1
                self.assertEqual(self.ticks(loop, 1), 1)


if __name__ == "__main__":
    unittest.main()
