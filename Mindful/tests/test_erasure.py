"""Erasing that is interrupted, on throwaway databases. I01 to I26 are Codex's cases.
No model, no window. Run: python -m pytest tests/test_erasure.py"""
import io
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from mindful.memory import bridge, corrections, erasure  # noqa: E402,F401  (bridge makes MIND importable)
from mindful.memory.erasure import Erasure, JournalUnavailable, MindStore, OperationConflict  # noqa: E402
from mindful.memory.preferences import DAY, Moment, Preferences  # noqa: E402
from mind.core import schema  # noqa: E402

NOON = time.mktime((2026, 3, 2, 12, 0, 0, 0, 0, -1))
WRONG = "My cat is called Max"


class Crash(BaseException):
    """The power goes out: no except-block in the code under test may catch this."""


class FakeStore:
    """Stands in for MIND: number -> (text, time stored)."""

    def __init__(self, step):
        self.memories, self.step, self.looks = {}, step, 0
        self.stubborn, self.breaks, self.blind, self.busy, self.calls = set(), False, False, False, 0
        self.name, self.archived, self.clean_breaks = "this one", set(), False
        self.summaries = {}                                              # number -> every summary it ended up in

    def identity(self):
        return self.name

    def active(self, ids):
        return {i for i in ids if i in self.memories and i not in self.archived}

    def summaries_of(self, ids):
        return {s for i in ids for s in self.summaries.get(i, ()) if s in self.memories}

    def look(self, ids):
        self.looks += 1
        if self.blind:
            raise sqlite3.OperationalError("cannot read about Max")
        return self.name, {i: self.memories[i][1] for i in ids if i in self.memories}

    def erase(self, memories, store):
        self.step("before erase")
        if store != self.name:
            raise erasure.AnotherStore
        self.calls += 1
        for i, stamp in memories.items():
            if i not in self.stubborn and i in self.memories and self.memories[i][1] == stamp:
                del self.memories[i]
                self.archived -= {source for source, made in self.summaries.items() if i in made}
        if self.breaks:
            raise OSError("cannot delete Max")
        self.step("after erase")

    def clean(self, store):
        self.step("before clean")
        if store != self.name:
            raise erasure.AnotherStore
        if self.clean_breaks:
            raise OSError("no room to clean up after Max")
        return not self.busy


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = os.path.join(folder.name, "own.db")
        self.now, self.crash_at, self.steps, self.protects = NOON, None, [], True
        self.store = FakeStore(self.step)
        self.restart()

    def step(self, name):
        self.steps.append(name)
        if name == self.crash_at:
            self.crash_at = None
            raise Crash(name)

    def restart(self):
        """Everything in memory is new; only the files are the same."""
        self.book = corrections.Corrections(self.db)
        for name, point in (("scrub_within", "scrub"), ("reload", "reload"), ("clean_up", "own clean")):
            setattr(self.book, name, self.stepped(getattr(self.book, name), point))
        self.prefs = Preferences(self.book, self.db, clock=lambda: self.now, moment=lambda: Moment(in_conversation=True),
                                 usable=lambda i: self.erasure.usable(i), marks=lambda ids: self.erasure.marks(ids))
        self.erasure = self.worker(self.book)

    def stepped(self, call, point):
        def run(*args):
            self.step(f"before {point}")
            result = call(*args)
            self.step(f"after {point}")
            return result

        return run

    def worker(self, book=None, wait=10):
        """Without a book: as if it runs in another process."""
        return Erasure(book or corrections.Corrections(self.db), self.store, self.db, within=self.within, release=self.release, matches=self.matches,
                       before_scrub=lambda: self.step("before release"), protect=self.protect, clock=lambda: self.now, wait=wait)

    def protect(self):
        if self.protects:
            self.store.archived |= {i for i, (text, _) in self.store.memories.items() if self.book.hides(text)}

    def within(self, c, marks):
        self.prefs.erase_within(c, marks)
        self.step("in first transaction")

    def release(self, c, correction_id):
        self.prefs.release_within(c, correction_id)
        self.step("after letting go")

    def matches(self, correction_id):
        return [i for i, (text, _) in self.store.memories.items() if self.book.is_about(correction_id, text)]

    def remember(self, *texts):
        for text in texts:
            i = max([0, *self.store.memories]) + 1
            self.store.memories[i] = (text, f"stored {i}")

    def shown(self):
        rows = [{"id": i, "content": text, "created_at": stamp} for i, (text, stamp) in self.store.memories.items()]
        return [m["id"] for m in self.erasure.visible(self.book.visible(rows))]

    def learn(self, *memory_ids):
        """One observation a day, each from its own memory."""
        self.prefs.set_consent("talk", True)
        for i in memory_ids:
            self.now += DAY
            self.assertEqual(self.prefs.observe(self.prefs.ticket("talk"), "reply_length", "short", source="USER_STATED",
                                                activity=f"chat {i}", event=f"message {i}", memory_id=i), "counted")

    def value(self):
        choice = self.prefs.choose("reply_length")
        return choice.value, choice.why

    def journal(self):
        with closing(sqlite3.connect(self.db)) as c:
            return [c.execute(f"SELECT * FROM {t}").fetchall() for t in ("erasure_operations", "erasure_memories")]


class LookUpTest(Base):
    """I56: holds() with numbers gives for those what it gives without, and doesn't read the rest."""

    STATES = {2: erasure.RETURNED, 3: erasure.ERASED, 5: erasure.ERASING, 6: erasure.ERASING, 7: erasure.RETURNED, 8: erasure.ERASED}

    def setUp(self):
        super().setUp()
        self.remember(*(f"memory {i}" for i in range(1, 9)))
        self.rows = [{"id": i, "created_at": stamp} for i, (_, stamp) in self.store.memories.items()]
        del self.store.memories[8]                                       # read just before it was erased

        def mark(i, stamp=None):
            return erasure._mark("this one", i, stamp or f"stored {i}")

        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("INSERT INTO erasure_operations (id, store, started_at) VALUES ('open', 'this one', 0)")
            c.execute("INSERT INTO erasure_operations (id, state, store, started_at) VALUES ('ended', 'done', 'this one', 0)")
            c.executemany("INSERT INTO erasure_memories (operation, memory_id, stamp, gone) VALUES (?,?,?,?)",
                          [("open", 5, "stored 5", 0), ("open", 6, "stored 6", 1), ("ended", 1, "", 1)])
            c.executemany("INSERT INTO erased_marks (memory_id, mark, back) VALUES (?,?,?)",
                          [(2, mark(2), 1), (3, mark(3, "another time"), 0),      # 3 is another memory now
                           (5, mark(5, "another time"), 0), (7, mark(7), 1), (7, mark(7, "another time"), 0), (8, mark(8), 0)])

    def asked(self, call):
        """(what it gives, the questions, how many lines each one gave)"""
        questions, sizes, ask = [], [], self.erasure._ask

        def counted(question, values=()):
            lines = ask(question, values)
            questions.append((question, values))
            sizes.append(len(lines))
            return lines

        with patch.object(self.erasure, "_ask", counted):
            return call(), questions, sizes

    def both(self, rows):
        """visible(), looking up and reading everything, each without what was remembered."""
        found, holds = [], self.erasure.holds
        for how in (holds, lambda ids=None: holds()):
            self.erasure._others = set()
            with patch.object(self.erasure, "holds", how):
                found.append(self.erasure.visible(rows))
        self.assertEqual(found[0], found[1])
        return found[0]

    def test_the_same_for_every_state(self):
        self.assertEqual(self.erasure.holds(), self.STATES)
        for ids in ([], [1], [2, 1], [3], [5, 6], [7, 7], [8, 99, -1], list(range(1, 9))):
            with self.subTest(ids=ids):
                self.assertEqual(self.erasure.holds(ids), {i: how for i, how in self.STATES.items() if i in ids})

    def test_the_same_is_visible(self):
        self.assertEqual([m["id"] for m in self.both(self.rows)], [1, 3, 4])
        for row in self.rows:
            self.both([row])
        self.assertEqual(self.both([]), [])
        self.assertEqual(self.both([{"content": "no number"}, self.rows[0]]), [self.rows[0]])    # it could be any of them

    def test_what_cannot_be_looked_up_reads_everything(self):
        many = list(range(1, erasure.LOOK_UP + 1))
        for ids, everything in ((many, False), (many + [1000], True), ([1, None], True), (["2"], True), ([2.0], True), ([True], True), ([2 ** 63], True)):
            with self.subTest(size=len(ids), last=ids[-1]):
                found, questions, _ = self.asked(lambda: self.erasure.holds(ids))
                self.assertEqual((len(questions), len(questions[0][1]) == 0), (1, everything))
                self.assertEqual(found, self.STATES)
        rows = self.rows + [{"id": i, "created_at": "x"} for i in range(100, 100 + erasure.LOOK_UP)]
        self.assertEqual([m["id"] for m in self.both(rows)][:4], [1, 3, 4, 100])

    def test_many_other_marks_are_not_read(self):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.executemany("INSERT INTO erased_marks (memory_id, mark, back) VALUES (?,?,0)", [(1000 + n, f"mark {n}") for n in range(10_000)])
        rows = [{"id": i, "created_at": "x"} for i in range(20, 28)]
        found, questions, sizes = self.asked(lambda: self.erasure.visible(rows))
        self.assertEqual((found, sizes), (rows, [0]))                    # one question, and no line came back
        with closing(sqlite3.connect(self.db)) as c:
            plan = " / ".join(line[3] for line in c.execute("EXPLAIN QUERY PLAN " + questions[0][0], questions[0][1]))
        self.assertRegex(plan, "SEARCH (TABLE )?erased_marks")
        self.assertNotRegex(plan, "SCAN (TABLE )?erased_marks")

    def test_no_gap_while_it_goes_from_one_to_the_other(self):
        """As I36, with another connection that really does it: being erased, or back, and never neither."""
        ended, wrong, seen = threading.Event(), [], set()

        def look():
            try:
                while not ended.is_set():
                    how = self.erasure.holds([5]).get(5)
                    seen.add(how)
                    if how not in (erasure.ERASING, erasure.RETURNED):
                        wrong.append(how)
            except Exception as e:
                wrong.append(e)

        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("DELETE FROM erased_marks WHERE memory_id=5")
        reader = threading.Thread(target=look, daemon=True)
        reader.start()
        try:
            with closing(sqlite3.connect(self.db, timeout=10)) as c:
                for n in range(40):
                    with c:
                        c.execute("BEGIN IMMEDIATE")
                        if n % 2:
                            c.execute("DELETE FROM erased_marks WHERE memory_id=5")
                            c.execute("UPDATE erasure_operations SET state='pending' WHERE id='open'")
                        else:
                            c.execute("UPDATE erasure_operations SET state='done' WHERE id='open'")
                            c.execute("INSERT INTO erased_marks (memory_id, mark, back) VALUES (5, 'x', 1)")
        finally:
            ended.set()
            reader.join(timeout=20)
        self.assertFalse(reader.is_alive())
        self.assertEqual(wrong, [])
        self.assertTrue(seen)                                            # it did look

    def test_a_journal_that_cannot_be_read(self):
        """Nothing is remembered from before: the next read fails, whatever it is about."""
        self.both(self.rows)
        for table in ("erased_marks", "erasure_memories"):
            with self.subTest(table=table):
                with closing(sqlite3.connect(self.db)) as c, c:
                    c.execute(f"ALTER TABLE {table} RENAME TO away")
                for rows in ([], [{"id": 1, "created_at": "stored 1"}], self.rows):
                    with self.assertRaises(JournalUnavailable):
                        self.erasure.visible(rows)
                with closing(sqlite3.connect(self.db)) as c, c:
                    c.execute(f"ALTER TABLE away RENAME TO {table}")


class CrashTest(Base):
    def test_a_crash_at_any_point_ends_the_same(self):
        """I01, I02"""
        still_open = ("before erase", "after erase", "before release", "before scrub", "after scrub", "after letting go")
        closed = ("before reload", "after reload", "before own clean", "after own clean", "before clean")    # by then only old bytes are left
        for point in still_open + closed:
            with self.subTest(point=point):
                self.setUp()
                self.remember(WRONG, "Max my cat sleeps", "I like tea")
                self.learn(1, 2, 3)
                self.assertEqual(self.value(), ("short", "provisional"))
                made = self.book.add(WRONG)
                self.prefs.correct("tone", "warm", correction_id=made["id"])
                self.crash_at = point
                with self.assertRaises(Crash):
                    self.erasure.start("op", [1, 2], made["id"])
                self.restart()
                self.assertEqual(self.erasure.blocked(), point in still_open)
                self.assertEqual(len(self.book.all()), int(point in still_open))     # together, or not at all
                with closing(sqlite3.connect(self.db)) as c:
                    self.assertEqual(c.execute("SELECT correction_id FROM preferences").fetchall(), [(made["id"] if point in still_open else None,)])
                self.assertEqual(self.shown(), [3])
                self.assertEqual(self.value(), ("normal", "default"))        # what rested on it is gone already
                self.assertEqual([o.status for o in self.erasure.reconcile()], ["done"])
                self.assertFalse(self.erasure.blocked())
                self.assertEqual(list(self.store.memories), [3])
                self.assertEqual(self.book.all(), [])
                self.assertEqual(self.value(), ("normal", "default"))
                self.assertEqual(self.prefs.choose("tone").value, "playful") # the owner's own statement holds
                self.assertEqual(self.erasure.reconcile(), [])
                self.assertNotIn(b"Max", Path(self.db).read_bytes())

    def test_a_crash_in_the_first_transaction_leaves_everything(self):
        self.remember(WRONG, "a cat Max", "Max, a fine cat")
        self.learn(1, 2, 3)
        made = self.book.add(WRONG)
        self.crash_at = "in first transaction"
        with self.assertRaises(Crash):
            self.erasure.start("op", [1, 2, 3], made["id"])
        self.restart()
        self.assertEqual(self.journal(), [[], []])
        self.assertEqual(self.value(), ("short", "provisional"))
        self.assertEqual(len(self.store.memories), 3)
        self.assertEqual(len(self.book.all()), 1)

    def test_a_crash_during_recovery(self):
        self.remember(WRONG)
        made = self.book.add(WRONG)
        for point in ("before erase", "after erase", "after scrub"):
            self.crash_at = point
            with self.assertRaises(Crash):
                self.erasure.reconcile() if self.journal()[0] else self.erasure.start("op", [1], made["id"])
            self.restart()
            self.assertTrue(self.erasure.blocked())
        self.assertEqual(self.erasure.start("op", [1], made["id"]).status, "done")     # asking again works as well

    def test_an_exclusion_needs_no_correction(self):
        self.remember("I like tea", "I like rain")
        self.crash_at = "before erase"
        with self.assertRaises(Crash):
            self.erasure.start("op", [1])
        self.restart()
        self.assertEqual(self.shown(), [2])
        self.assertEqual(self.erasure.visible([{"content": "no number"}]), [])


class FailureTest(Base):
    def test_only_part_of_it_is_deleted(self):
        """I03"""
        self.remember(WRONG, "Max my cat sleeps", "I like tea")
        made = self.book.add(WRONG)
        self.store.stubborn = {2}
        outcome = self.erasure.start("op", [1, 2], made["id"])
        self.assertEqual((outcome.status, outcome.erased, outcome.remaining, outcome.reason), ("pending", 1, 1, "still there"))
        self.assertEqual(len(self.book.all()), 1)                        # the correction still protects
        self.book.undo(made["id"])
        self.assertEqual(self.shown(), [3])                              # and so does the journal by itself
        self.restart()
        self.assertEqual(self.erasure.reconcile()[0].status, "pending")
        self.store.stubborn = set()
        self.assertEqual([(o.status, o.erased) for o in self.erasure.reconcile()], [("done", 2)])
        self.assertEqual(self.shown(), [3])
        self.assertNotIn(b"Max", Path(self.db).read_bytes())             # an undone correction is scrubbed too

    def test_an_error_after_deleting(self):
        self.remember("my cat Max")
        self.store.breaks = True
        self.assertEqual(self.erasure.start("op", [1]).status, "done")   # it looks for itself

    def test_an_error_says_what_kind_and_no_more(self):
        self.remember("my cat Max")
        self.store.breaks, self.store.stubborn = True, {1}
        outcome = self.erasure.start("op", [1])
        self.assertEqual((outcome.status, outcome.reason), ("pending", "OSError"))
        self.assertNotIn("Max", repr(self.journal()) + repr(outcome))

    def test_when_the_result_cannot_be_seen(self):
        self.remember("my cat Max", "I like tea")

        def blind_after(name):
            self.store.blind = name == "after erase"

        self.store.step = blind_after
        outcome = self.erasure.start("op", [1])
        self.assertEqual((outcome.status, outcome.erased, outcome.remaining), ("pending", 0, 1))
        self.store.blind, self.store.step = False, self.step
        self.assertEqual(self.erasure.reconcile()[0].status, "done")

    def test_one_that_fails_does_not_stop_the_others(self):
        self.remember("one", "two")
        self.store.stubborn = {1, 2}
        self.erasure.start("a", [1])
        self.erasure.start("b", [2])
        self.store.stubborn = {1}
        self.assertEqual([(o.operation, o.status) for o in self.erasure.reconcile()], [("a", "pending"), ("b", "done")])

    def test_not_started(self):
        self.remember(WRONG, "I like tea")
        self.learn(1)
        made = self.book.add(WRONG)
        revision = self.book.revision

        @contextmanager
        def busy():
            raise TimeoutError("still thinking about Max")
            yield

        self.assertEqual(self.erasure.start("a", [1], 99).reason, "no such correction")
        self.assertEqual(self.erasure.start("b", [1, 2], made["id"]).reason, "the memories changed")
        self.store.blind = True
        self.assertEqual(self.erasure.start("c", [1]).reason, "OperationalError")
        self.store.blind, self.store.name = False, ""
        self.assertEqual(self.erasure.start("f", [1]).reason, "unknown store")
        self.store.name = "this one"
        with patch.object(self.erasure, "_exclusive", busy):
            outcome = self.erasure.start("d", [1], made["id"])
        self.assertEqual((outcome.status, outcome.reason), ("not_started", "TimeoutError"))
        self.assertEqual((self.journal(), self.store.calls, self.book.revision), ([[], []], 0, revision))
        with self.assertRaises(ValueError):
            self.erasure.start("e", [])

    def test_recovery_waits_for_reflection(self):
        self.remember("one")
        self.store.stubborn = {1}
        self.erasure.start("op", [1])

        @contextmanager
        def busy():
            raise TimeoutError
            yield

        with patch.object(self.erasure, "_exclusive", busy):
            self.assertEqual([(o.status, o.reason) for o in self.erasure.reconcile()], [("pending", "TimeoutError")])

    def test_a_file_in_use_is_cleaned_later(self):
        self.remember("one", "two")
        self.store.busy = True
        self.assertEqual(self.erasure.start("op", [1]).status, "unclean")
        self.assertFalse(self.erasure.blocked())                         # the memory itself is gone
        self.store.busy = False
        self.restart()
        self.assertEqual(self.erasure.reconcile()[0].status, "done")

    def test_an_error_while_cleaning_does_not_delete_again(self):
        """I16"""
        self.remember(WRONG)
        made = self.book.add(WRONG)
        self.store.clean_breaks = True
        outcome = self.erasure.start("op", [1], made["id"])
        self.assertEqual((outcome.status, outcome.erased, outcome.reason), ("unclean", 1, "OSError"))
        self.assertFalse(self.erasure.blocked())
        self.restart()
        self.store.clean_breaks = False
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual(self.store.calls, 1)

    def test_no_text_in_the_journal_outcomes_or_output(self):
        """I18"""
        self.remember(WRONG)
        made = self.book.add(WRONG)
        output, outcomes = io.StringIO(), []
        with redirect_stdout(output):
            self.store.breaks, self.store.stubborn = True, {1}
            outcomes.append(self.erasure.start("op", [1], made["id"]))
            self.store.blind = True
            outcomes += self.erasure.reconcile()
            self.store.blind, self.store.stubborn, self.store.clean_breaks = False, set(), True
            outcomes += self.erasure.reconcile()
        self.assertEqual([o.status for o in outcomes], ["pending", "pending", "unclean"])
        for kept in (repr(self.journal()), repr(outcomes), output.getvalue()):
            self.assertNotIn("max", kept.lower())

    def test_an_unreadable_journal_is_not_an_empty_memory(self):
        """I17"""
        self.remember("I like tea")
        self.assertEqual(self.erasure.condition(), "clear")
        self.assertTrue(self.erasure.usable(1))
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("DROP TABLE erasure_memories")
            c.execute("DROP TABLE erasure_operations")
        with self.assertRaises(JournalUnavailable):
            self.shown()
        self.assertEqual(self.erasure.condition(), "unavailable")
        self.assertFalse(self.erasure.usable(1))
        self.assertTrue(self.erasure.blocked())
        self.assertEqual(self.erasure.start("op", [1]).status, "unknown")
        self.assertEqual(self.erasure.reconcile()[0].status, "unknown")
        self.assertEqual(self.store.calls, 0)


class TablesTest(Base):
    """I29"""

    def tables(self):
        with closing(sqlite3.connect(self.db)) as c:
            return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'eras%'")}

    def test_all_of_them_or_none(self):
        self.assertEqual(self.tables(), set(erasure._TABLES))
        with closing(sqlite3.connect(self.db)) as c, c:
            for name in erasure._TABLES:
                c.execute(f"DROP TABLE {name}")
        with patch.dict(erasure._TABLES, {"erased_marks": ("mark", "not a table (")}), self.assertRaises(JournalUnavailable):
            self.worker()                                                # interrupted at the last one
        self.assertEqual(self.tables(), set())
        self.assertEqual(self.worker().condition(), "clear")

    def test_a_part_of_them_is_not_filled_up(self):
        for damage in ("DROP TABLE erased_marks", "ALTER TABLE erasure_memories RENAME COLUMN gone TO went"):
            with self.subTest(damage=damage):
                self.setUp()
                with closing(sqlite3.connect(self.db)) as c, c:
                    c.execute(damage)
                before = self.tables()
                with self.assertRaises(JournalUnavailable):
                    self.worker()
                self.assertEqual(self.tables(), before)
                self.assertEqual(self.erasure.condition(), "unavailable")
                self.assertFalse(self.erasure.usable(1))


class RestoredTest(Base):
    """I32"""

    def test_a_mark_says_nothing_and_outlives_the_operation(self):
        self.remember(WRONG, "I like tea", "I like rain")
        copy = dict(self.store.memories)
        self.erasure.start("op", [1])
        self.now += (erasure.KEEP_DAYS + 1) * DAY
        self.erasure.start("later", [3])                                 # clears away the first operation
        with closing(sqlite3.connect(self.db)) as c:
            marks = c.execute("SELECT * FROM erased_marks").fetchall()
        self.assertEqual([(i, len(mark), back) for i, mark, back in marks], [(1, 32, 0), (3, 32, 0)])
        self.assertNotIn("stored 1", repr(marks))
        self.store.memories = copy
        self.restart()                                                   # it looks by itself
        self.assertEqual(self.erasure.returned(), {1, 3})
        self.assertEqual(self.shown(), [2])
        self.assertEqual([self.erasure.usable(i) for i in (1, 2)], [False, True])
        self.assertFalse(self.erasure.blocked())
        self.assertEqual(list(self.store.memories), [1, 2, 3])           # nothing is deleted for the owner

    def test_when_it_cannot_be_told(self):
        self.remember("one", "two")
        self.erasure.start("op", [1])
        self.store.name = ""
        with self.assertRaises(JournalUnavailable):
            self.erasure.check_restored()
        self.store.name = "this one"
        self.store.blind = True
        with self.assertRaises(JournalUnavailable):
            self.worker()

    def test_the_same_numbers_in_another_database(self):
        self.remember("one", "two")
        copy = dict(self.store.memories)
        self.erasure.start("op", [1])
        self.store.memories, self.store.name = copy, "another one"
        self.assertEqual(self.erasure.check_restored(), set())
        self.assertEqual(self.shown(), [1, 2])


class ReplacedTest(Base):
    """MIND's database is replaced at the worst moment. I33 to I44 are Codex's cases."""

    def setUp(self):
        super().setUp()
        self.remember("one", "two", "three")
        self.whole = dict(self.store.memories)

    def replace_at(self, moment, name, memories):
        def step(reached):
            if reached == moment:
                self.store.name, self.store.memories = name, memories

        self.store.step = step

    def test_just_before_deleting(self):
        """I33"""
        self.replace_at("before erase", "another one", dict(self.whole))
        outcome = self.erasure.start("op", [1])
        self.assertEqual((outcome.status, outcome.erased, outcome.reason), ("pending", 0, "another store"))
        self.assertEqual((list(self.store.memories), self.store.calls), ([1, 2, 3], 0))

    def test_by_an_empty_one_before_the_check(self):
        """I34: there everything is missing."""
        for name in ("", "another one"):
            with self.subTest(name=name):
                self.setUp()
                self.replace_at("after erase", name, {})
                outcome = self.erasure.start("op", [1])
                self.assertEqual((outcome.status, outcome.erased, outcome.reason), ("pending", 0, "another store"))
                self.store.name, self.store.memories, self.store.step = "this one", dict(self.whole), self.step
                self.assertEqual([(o.status, o.erased) for o in self.erasure.reconcile()], [("done", 1)])
                self.assertEqual(list(self.store.memories), [2, 3])

    def test_when_nothing_is_left_to_delete(self):
        with patch.object(self.erasure, "_protect", side_effect=OSError):
            self.assertEqual(self.erasure.start("op", [1]).status, "pending")
        self.store.name = "another one"
        self.assertEqual([(o.status, o.reason) for o in self.erasure.reconcile()], [("pending", "another store")])

    def test_between_the_list_and_the_start(self):
        look = self.store.look

        def replaced(ids):
            self.store.name = "another one"
            return look(ids)

        with patch.object(self.store, "look", replaced):
            self.assertEqual(self.erasure.start("op", [1]).reason, "the memories changed")
        self.assertEqual(self.erasure.start("op", [1, 9]).reason, "the memories changed")      # 9 was never there
        self.assertEqual((self.journal(), self.store.calls), ([[], []], 0))

    def test_a_part_comes_back_before_it_is_finished(self):
        """I35: 1 is gone, 2 isn't yet, and then an older copy is put back."""
        self.store.stubborn = {2}
        self.assertEqual(self.erasure.start("op", [1, 2]).erased, 1)
        self.store.memories = dict(self.whole)
        self.assertEqual(self.shown(), [3])
        self.assertEqual(self.erasure.reconcile()[0].status, "pending")
        self.assertEqual(self.shown(), [3])
        self.store.stubborn = set()
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual((self.shown(), self.erasure.returned()), ([3], {1}))       # its mark took over
        self.assertEqual(list(self.store.memories), [1, 3])

    def test_no_gap_between_being_erased_and_being_back(self):
        """I36: whatever happens while it reads, one question sees one moment."""
        with patch.object(self.erasure, "_ask", side_effect=self.erasure._ask) as ask:
            self.erasure.holds()
        self.assertEqual(ask.call_count, 1)

    def test_an_ordinary_read_does_not_look_through_everything(self):
        """I44"""
        self.erasure.start("op", [1])
        before = self.store.looks
        for _ in range(5):
            self.assertEqual(self.shown(), [2, 3])
        self.assertEqual(self.store.looks, before)
        self.store.memories = dict(self.whole)                           # replaced while Mindful runs
        self.assertEqual(self.shown(), [2, 3])
        self.assertEqual(self.erasure.returned(), {1})
        before = self.store.looks
        self.shown()
        self.assertEqual(self.store.looks, before)

    def test_another_memory_with_an_erased_number_is_looked_up_once(self):
        self.erasure.start("op", [1])
        self.store.memories = {1: ("I like rain", "stored later"), 2: self.whole[2]}
        self.assertEqual(self.shown(), [1, 2])
        before = self.store.looks
        self.assertEqual(self.shown(), [1, 2])
        self.assertEqual(self.store.looks, before)

    def test_a_row_that_was_read_just_before_it_was_erased(self):
        row = {"id": 1, "content": "one", "created_at": "stored 1"}
        self.erasure.start("op", [1])
        self.assertEqual(self.erasure.visible([row, {"id": 2, "created_at": "stored 2"}]), [{"id": 2, "created_at": "stored 2"}])

    def test_a_row_from_before_the_database_was_replaced(self):
        """I45, I46: only what is there now, told by its own time."""
        self.erasure.start("op", [1])
        self.store.memories = {1: ("I like rain", "stored later")}
        old, now, untold = {"id": 1, "created_at": "stored 1"}, {"id": 1, "created_at": "stored later"}, {"id": 1}
        for _ in range(2):                                               # also when it is known already
            self.assertEqual(self.erasure.visible([old, now, untold]), [now])

    def test_it_comes_back_right_after_the_look(self):
        """I45: the row was read before the erasing, and a backup is put back halfway through the check."""
        self.erasure.start("op", [1])
        look = self.store.look

        def then_replaced(ids):
            found = look(ids)
            self.store.memories = dict(self.whole)
            return found

        row = {"id": 1, "created_at": "stored 1"}
        with patch.object(self.store, "look", then_replaced):
            self.assertEqual(self.erasure.visible([row]), [])
        self.assertEqual(self.erasure.visible([row]), [])
        self.assertEqual(self.erasure.returned(), {1})

    def test_another_memory_with_an_erased_number_is_erased_too(self):
        self.erasure.start("op", [1])
        later = {1: ("I like rain", "stored later")}
        self.store.memories = dict(later)
        self.assertEqual(self.shown(), [1])
        self.assertEqual(self.erasure.start("op 2", [1]).status, "done")
        self.store.memories = dict(later)                                # and that one comes back
        self.assertEqual((self.shown(), self.erasure.returned()), ([], {1}))

    def test_keeping_one_says_nothing_about_another_with_that_number(self):
        """I55"""
        later = {**self.whole, 1: ("I like rain", "stored later")}
        self.erasure.start("op", [1])
        self.store.memories = dict(later)
        self.assertEqual(self.shown(), [1, 2, 3])
        self.erasure.start("op 2", [1])
        self.store.memories = dict(later)
        self.assertEqual(self.shown(), [2, 3])
        self.assertTrue(self.erasure.keep([1]))
        self.assertEqual((self.shown(), self.erasure.returned()), ([1, 2, 3], set()))
        self.store.memories = dict(self.whole)                           # the first one, which nobody kept
        self.assertEqual((self.shown(), self.erasure.returned()), ([2, 3], {1}))

    def test_it_comes_back_just_before_or_after_closing(self):
        """I47: the last check has been done, but its mark is there."""
        def replace(*args):
            self.store.memories = dict(self.whole)
            return True

        for step in ("_protect", "clean"):
            with self.subTest(during=step):
                self.setUp()
                with patch.object(self.erasure if step == "_protect" else self.store, step, side_effect=replace):
                    self.assertEqual(self.erasure.start("op", [1]).status, "done")
                self.assertEqual(list(self.store.memories), [1, 2, 3])
                self.assertEqual((self.shown(), self.erasure.returned()), ([2, 3], {1}))

    def test_another_database_just_before_the_correction_goes(self):
        """I47: nothing to hide there, but that is no reason to drop it."""
        self.store.memories[1] = (WRONG, "stored 1")
        made, own = self.book.add(WRONG), {}

        def replace():
            own.update(self.store.memories)
            self.store.name, self.store.memories = "another one", {}

        with patch.object(self.erasure, "_before_scrub", side_effect=replace):
            outcome = self.erasure.start("op", [1], made["id"])
        self.assertEqual((outcome.status, outcome.reason, len(self.book.all())), ("pending", "another store", 1))
        self.store.name, self.store.memories = "this one", own
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual((self.book.all(), self.shown()), ([], [2, 3]))

    def test_what_is_known_of_one_database_says_nothing_about_another(self):
        """D13: the same number and time is another memory here, and an erased one there."""
        there = dict(self.whole)
        self.store.name = "another one"
        self.assertEqual(self.erasure.start("op", [1]).status, "done")
        self.store.name, self.store.memories = "this one", dict(self.whole)
        self.assertEqual(self.shown(), [1, 2, 3])                        # not erased here, and remembered
        self.store.name, self.store.memories = "another one", there
        self.assertEqual((self.shown(), self.erasure.returned()), ([2, 3], {1}))
        self.store.name = "this one"
        self.assertEqual(self.shown(), [2, 3])                           # rather too much than too little, until it looks again
        self.assertEqual((self.erasure.check_restored(), self.shown()), (set(), [1, 2, 3]))

    def test_which_database_it_is_cannot_be_told(self):
        """D13: then what was remembered isn't used either. Reads without an erased number don't ask."""
        self.erasure.start("op", [1])
        self.store.memories[1] = ("I like rain", "stored later")
        self.assertEqual(self.shown(), [2, 3, 1])
        with patch.object(self.store, "identity", side_effect=sqlite3.OperationalError):
            with self.assertRaises(JournalUnavailable):
                self.shown()
            del self.store.memories[1]
            self.assertEqual(self.shown(), [2, 3])

    def back(self):
        self.erasure.start("op", [1])
        self.store.memories = dict(self.whole)
        self.assertEqual(self.erasure.check_restored(), {1})

    def test_keeping_while_another_one_looks(self):
        """I37: the look and its note are one step for the journal."""
        self.back()
        other, look, kept = self.worker(), self.store.look, []

        def slow(ids):
            found = look(ids)
            if not kept:
                kept.append(None)
                self.keeper = threading.Thread(target=lambda: kept.append(other.keep([1])), daemon=True)
                self.keeper.start()
                self.keeper.join(timeout=0.3)
                self.assertTrue(self.keeper.is_alive())
            return found

        with patch.object(self.store, "look", slow):
            self.assertEqual(self.erasure.check_restored(), {1})
            self.keeper.join(timeout=20)
        self.assertEqual(kept, [None, True])
        self.assertEqual((self.erasure.returned(), self.shown()), (set(), [1, 2, 3]))

    def test_an_old_request_to_keep(self):
        """I38"""
        self.back()
        self.store.stubborn = {1}
        self.assertEqual(self.erasure.start("again", [1], restored=True).status, "pending")
        self.assertFalse(self.erasure.keep([1]))
        self.assertEqual(self.shown(), [2, 3])

    def test_a_crash_while_keeping(self):
        """I39: either nothing was decided, or all of it."""
        self.back()
        with patch.object(self.book, "note_set_aside", side_effect=Crash), self.assertRaises(Crash):
            self.erasure.keep([1])
        self.restart()
        self.assertEqual((self.erasure.returned(), self.book.set_aside()), ({1}, []))
        with patch.object(self.erasure, "_protect", side_effect=Crash), self.assertRaises(Crash):
            self.erasure.keep([1])
        self.restart()
        self.assertEqual((self.erasure.returned(), self.book.set_aside()), (set(), [1]))       # the next start brings it back

    def test_numbers_that_mean_something_else_by_now(self):
        self.back()
        self.store.memories[1] = ("I like rain", "stored later")
        self.assertEqual(self.erasure.start("again", [1], restored=True).reason, "the memories changed")
        self.assertFalse(self.erasure.keep([1]))
        self.assertEqual(list(self.store.memories), [1, 2, 3])


class OperationTest(Base):
    def test_the_same_request_twice(self):
        self.remember("one", "two")
        first = self.erasure.start("op", [1])
        self.assertEqual(self.erasure.start("op", [1]), first)
        self.assertEqual((first.status, first.erased, self.store.calls), ("done", 1, 1))
        for ids, correction in (([2], None), ([1, 2], None), ([1], 5)):  # I24
            with self.assertRaises(OperationConflict):
                self.erasure.start("op", ids, correction)
        self.assertEqual(list(self.store.memories), [2])

    def test_the_same_request_at_the_same_time(self):
        self.remember("one", "two")
        start, outcomes = threading.Barrier(2), []

        def click():
            start.wait(timeout=10)
            outcomes.append(self.erasure.start("op", [1]).status)

        clicks = [threading.Thread(target=click, daemon=True) for _ in range(2)]
        for thread in clicks:
            thread.start()
        for thread in clicks:
            thread.join(timeout=20)
        self.assertEqual((outcomes, self.store.calls), (["done", "done"], 1))

    def test_another_memory_with_the_same_number_is_left_alone(self):
        self.remember("my cat Max")
        self.crash_at = "before erase"
        with self.assertRaises(Crash):
            self.erasure.start("op", [1])
        self.store.memories = {1: ("I like tea", "stored later")}        # MIND's database was replaced
        self.restart()
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual(self.shown(), [1])

    def test_something_new_that_the_correction_hides(self):
        self.remember(WRONG)
        made = self.book.add(WRONG)
        self.crash_at = "after erase"
        with self.assertRaises(Crash):
            self.erasure.start("op", [1], made["id"])
        self.restart()
        self.store.memories[2] = ("Max the cat was here", "stored 2")
        self.protects = False                                            # I14: reflection could still read it
        outcome = self.erasure.reconcile()[0]
        self.assertEqual((outcome.status, outcome.remaining, outcome.reason), ("pending", 0, "not set aside"))
        self.assertTrue(self.erasure.blocked())
        self.protects = True
        self.assertEqual(self.erasure.reconcile()[0].status, "review")
        self.assertFalse(self.erasure.blocked())
        self.assertEqual(self.store.active([2]), set())
        self.assertEqual(self.shown(), [])                               # still hidden, not suddenly back
        self.assertEqual(self.erasure.start("op 2", [2], made["id"]).status, "done")
        self.assertEqual(self.book.all(), [])

    def test_two_corrections_about_the_same_memory(self):
        """I05"""
        self.remember("Max the cat sleeps", "my cat Max")
        first, second = self.book.add(WRONG), self.book.add("Max the cat sleeps")
        self.prefs.correct("tone", "warm", correction_id=second["id"])
        self.assertEqual(self.erasure.start("op", [1, 2], first["id"]).status, "done")
        self.assertEqual([r["id"] for r in self.book.all()], [second["id"]])
        self.assertTrue(self.book.hides("the cat Max sleeps again"))
        self.assertFalse(self.book.hides("my cat Max"))
        self.assertNotEqual(self.prefs.choose("tone").value, "warm")
        self.book.undo(second["id"])                                     # still tied to its own correction
        self.assertEqual(self.prefs.choose("tone").value, "warm")

    def test_two_operations_on_the_same_memory(self):
        self.remember("one", "two", "three")
        self.store.stubborn = {1}
        self.erasure.start("a", [1])
        self.erasure.start("b", [1, 2])
        self.assertEqual(self.shown(), [3])
        self.store.stubborn = set()
        self.assertEqual([o.status for o in self.erasure.reconcile()], ["done", "done"])

    def test_old_operations_are_cleared_away_but_not_open_ones(self):
        self.remember("one", "two", "three")
        self.erasure.start("old", [1])
        self.store.stubborn = {2}
        self.erasure.start("open", [2])
        self.now += (erasure.KEEP_DAYS + 1) * DAY
        self.erasure.start("new", [3])
        self.assertEqual({r[0] for r in self.journal()[0]}, {"open", "new"})


class SummaryTest(Base):
    def test_summaries_are_part_of_what_the_owner_confirms(self):
        """I07"""
        self.remember(WRONG, "I like tea", "has a pet", "is an animal person")
        self.store.summaries = {1: {3, 4}, 3: {4}}
        made = self.book.add(WRONG)
        self.assertEqual(self.erasure.scope(correction_id=made["id"]), {1, 3, 4})
        self.assertEqual(self.erasure.scope([3]), {3, 4})
        for ids, correction in (([1], made["id"]), ([1], None), ([1, 3], None)):
            self.assertEqual(self.erasure.start("too little", ids, correction).reason, "the memories changed")
        self.assertEqual(self.store.calls, 0)
        self.assertEqual(self.erasure.start("op", [1, 3, 4], made["id"]).status, "done")
        self.assertEqual(self.shown(), [2])

    def test_what_comes_back_into_use_can_be_hidden_by_another_correction(self):
        """I08"""
        self.remember("I like tea", "my cat Max", "I like rain", "a summary")
        self.store.summaries = {1: {4}, 2: {4}, 3: {4}}
        self.store.archived = {1, 2, 3}
        self.book.add(WRONG)
        self.assertEqual(self.erasure.start("op", [1, 4]).status, "done")
        self.assertEqual(self.store.active([2, 3]), {3})
        self.assertEqual(self.shown(), [3])


    def test_a_summary_made_after_the_owner_looked(self):
        """I25"""
        self.remember(WRONG, "I like tea")
        made = self.book.add(WRONG)
        seen = self.erasure.scope(correction_id=made["id"])
        self.remember("has a pet")
        self.store.summaries = {1: {3}}
        self.assertEqual(self.erasure.start("op", seen, made["id"]).reason, "the memories changed")
        self.assertEqual((self.journal(), self.store.calls), ([[], []], 0))
        self.assertEqual(self.erasure.start("op", self.erasure.scope(correction_id=made["id"]), made["id"]).status, "done")
        self.assertEqual(self.shown(), [2])


class ProtectTest(Base):
    def setUp(self):
        super().setUp()
        self.remember(WRONG, "the dog Rex barks")
        self.made, self.other = self.book.add(WRONG), self.book.add("dog Rex barks")
        self.protect()
        self.assertEqual(self.store.active([1, 2]), set())

    def test_the_callback_brings_something_back(self):
        """I19"""
        self.step = lambda name: self.store.archived.clear() if name == "before release" else None
        self.assertEqual(self.erasure.start("op", [1], self.made["id"]).status, "done")
        self.assertEqual(self.store.active([2]), set())

    def test_protecting_fails_halfway(self):
        """I20"""
        def half():
            self.store.archived.clear()
            raise OSError("cannot set Max aside")

        with patch.object(self.erasure, "_protect", half):
            outcome = self.erasure.start("op", [1], self.made["id"])
        self.assertEqual((outcome.status, outcome.erased, outcome.reason), ("pending", 1, "OSError"))
        self.assertTrue(self.erasure.blocked())
        self.assertEqual(len(self.book.all()), 2)
        self.restart()
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual((self.store.active([2]), self.store.calls), (set(), 1))

    def test_an_undo_meanwhile(self):
        """I21"""
        self.step = lambda name: self.book.undo(self.made["id"]) if name == "before release" else None
        self.assertEqual(self.erasure.start("op", [1], self.made["id"]).status, "done")
        self.assertEqual([r["id"] for r in self.book.all()], [self.other["id"]])
        self.assertEqual(self.store.active([2]), set())
        self.assertNotIn(b"Max", Path(self.db).read_bytes())


class WorkerTest(Base):
    def test_two_recover_at_the_same_time(self):
        """I10"""
        self.remember("one", "two")
        self.crash_at = "before erase"
        with self.assertRaises(Crash):
            self.erasure.start("op", [1])
        workers, together, statuses = [self.worker(), self.worker()], threading.Barrier(2), []

        def recover(worker):
            together.wait(timeout=10)
            statuses.extend(o.status for o in worker.reconcile())        # nothing, when the other was already done

        threads = [threading.Thread(target=recover, args=(w,), daemon=True) for w in workers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual((set(statuses), self.store.calls), ({"done"}, 1))

    def test_nobody_takes_over_from_a_slow_one(self):
        """I11"""
        self.remember("one", "two")
        reached, go, outcomes = threading.Event(), threading.Event(), []

        def hold(name):
            if name == "before erase":
                reached.set()
                go.wait(timeout=20)

        self.store.step = hold
        slow = threading.Thread(target=lambda: outcomes.append(self.erasure.start("op", [1])), daemon=True)
        other = self.worker(wait=0.1)
        slow.start()
        try:
            self.assertTrue(reached.wait(timeout=10))
            self.assertEqual([(o.status, o.reason) for o in other.reconcile()], [("pending", "OperationalError")])
            self.assertEqual(other.start("op 2", [2]).status, "not_started")     # I23
            self.assertEqual(other.visible([{"id": 1}, {"id": 2}]), [{"id": 2}])
        finally:
            go.set()
            slow.join(timeout=20)
        self.assertEqual([o.status for o in outcomes], ["done"])
        self.assertEqual((other.reconcile(), self.store.calls), ([], 1))
        self.assertEqual(list(self.store.memories), [2])


class OtherStoreTest(Base):
    """I13"""

    def setUp(self):
        super().setUp()
        self.remember(WRONG)
        self.made = self.book.add(WRONG)
        self.crash_at = "before erase"
        with self.assertRaises(Crash):
            self.erasure.start("op", [1], self.made["id"])
        self.restart()

    def test_it_waits_for_its_own_database(self):
        self.store.name = "another one"
        outcome = self.erasure.reconcile()[0]
        self.assertEqual((outcome.status, outcome.erased, outcome.reason), ("pending", 0, "another store"))
        self.assertEqual((self.store.calls, list(self.store.memories), len(self.book.all())), (0, [1], 1))
        self.assertTrue(self.erasure.blocked())
        self.store.name = "this one"
        self.assertEqual(self.erasure.reconcile()[0].status, "done")

    def test_the_owner_can_give_it_up(self):
        self.assertFalse(self.erasure.abandon("op"))                     # its database is here
        self.store.name = ""
        self.assertFalse(self.erasure.abandon("op"))                     # can't be told
        self.store.name = "another one"
        self.assertFalse(self.erasure.abandon("unheard of"))
        self.assertTrue(self.erasure.abandon("op"))
        self.assertFalse(self.erasure.blocked())
        self.assertEqual((self.store.calls, self.erasure.reconcile()), (0, []))
        self.assertEqual(self.shown(), [])                               # the correction stays in force
        self.assertEqual(self.erasure.start("op", [1], self.made["id"]).status, "abandoned")


class CompletionTest(Base):
    """The last step: the correction, what is tied to it and the operation go in one transaction."""

    def setUp(self):
        super().setUp()
        self.remember(WRONG, "I like tea")

    def correct(self, right=""):
        """A correction with a preference tied to it: not warm, so playful, as long as it is in force."""
        self.made = self.book.add(WRONG, right)["id"]
        self.prefs.correct("tone", "warm", correction_id=self.made)
        self.assertEqual(self.tone(), "playful")
        return self.made

    def tone(self):
        return self.prefs.choose("tone").value

    def interrupted(self, point):
        self.crash_at = point
        with self.assertRaises(Crash):
            self.erasure.start("op", [1], self.made)
        self.restart()

    def test_a_correction_that_has_to_stay(self):
        """D01: after a review the owner can still undo it, preference and all."""
        self.correct()
        self.interrupted("after erase")
        self.store.memories[3] = ("Max the cat was here", "stored 3")
        self.assertEqual(self.erasure.reconcile()[0].status, "review")
        self.assertEqual((self.tone(), len(self.book.all())), ("playful", 1))
        self.book.undo(self.made)
        self.assertEqual(self.tone(), "warm")

    def test_an_operation_that_is_given_up(self):
        """D02"""
        self.correct()
        self.interrupted("before erase")
        self.store.name = "another one"
        self.assertTrue(self.erasure.abandon("op"))
        self.assertEqual(self.tone(), "playful")
        self.book.undo(self.made)
        self.assertEqual(self.tone(), "warm")

    def test_undone_before_the_last_step(self):
        """D03: here, or by another process, which this one doesn't hear about."""
        for other in (False, True):
            with self.subTest(other_process=other):
                self.setUp()
                self.correct()

                def undo(name):
                    if name == "before release":
                        (corrections.Corrections(self.db) if other else self.book).undo(self.made)

                self.step = undo
                self.assertEqual(self.erasure.start("op", [1], self.made).status, "done")
                self.assertEqual((self.tone(), self.book.all()), ("warm", []))
                del self.step
                self.restart()
                self.assertEqual(self.tone(), "warm")
                self.assertNotIn(b"Max", Path(self.db).read_bytes())

    def test_a_correction_with_a_right_version(self):
        """D04: that stays in force, so what is tied to it stays tied."""
        self.correct("My cat is called Tom")
        self.assertEqual(self.erasure.start("op", [1], self.made).status, "done")
        self.assertEqual([(r["wrong"], r["right"]) for r in self.book.all()], [("", "My cat is called Tom")])
        self.assertEqual(self.tone(), "playful")
        self.assertNotIn(b"Max", Path(self.db).read_bytes())
        self.book.undo(self.made)
        self.assertEqual(self.tone(), "warm")

    def test_a_failure_in_the_last_transaction(self):
        """D05: nothing of it holds, and it is tried again."""
        self.correct()
        with patch.object(self.prefs, "release_within", side_effect=sqlite3.OperationalError("about Max")):
            outcome = self.erasure.start("op", [1], self.made)
        self.assertEqual((outcome.status, outcome.erased, outcome.reason), ("pending", 1, "OperationalError"))
        self.restart()
        self.assertEqual((len(self.book.all()), self.tone(), self.erasure.blocked()), (1, "playful", True))
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual((self.book.all(), self.tone(), self.store.calls), ([], "playful", 1))

    def test_only_the_cleaning_is_done_again(self):
        """D06: also when the owner has corrected the same thing once more since."""
        self.correct()
        with patch.object(self.book, "clean_up", return_value=False):
            self.assertEqual(self.erasure.start("op", [1], self.made).status, "unclean")
            self.assertEqual((self.erasure.blocked(), self.book.all(), self.tone()), (False, [], "playful"))
            again = self.book.add(WRONG)
            self.assertEqual(self.erasure.reconcile()[0].status, "unclean")
        with patch.object(self.book, "scrub_within", side_effect=AssertionError("done already")), \
                patch.object(self.store, "erase", side_effect=AssertionError("done already")):
            self.assertEqual(self.erasure.reconcile()[0].status, "done")
            self.assertEqual(self.erasure.start("op", [1], self.made).status, "done")
        self.assertEqual([r["id"] for r in self.book.all()], [again["id"]])

    def test_reading_the_corrections_again_fails(self):
        """D07: it is closed, and until then the old correction hides too much, not too little."""
        self.correct()
        with patch.object(self.book, "reload", side_effect=sqlite3.OperationalError):
            self.assertEqual(self.erasure.start("op", [1], self.made).status, "unclean")
        self.assertEqual((len(self.book.all()), self.erasure.blocked()), (1, False))
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual(self.book.all(), [])

    def test_a_correction_that_is_gone_already(self):
        """D08: an older version could stop between dropping it and closing."""
        self.correct()
        self.interrupted("before scrub")
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("DELETE FROM memory_corrections")
        self.restart()
        self.assertEqual(self.erasure.reconcile()[0].status, "done")

    def test_only_its_own_database_is_cleaned(self):
        """D16: rebuilding another one says nothing about the old text in ours."""
        self.correct()
        self.store.clean_breaks = True
        self.assertEqual(self.erasure.start("op", [1], self.made).status, "unclean")
        self.store.clean_breaks, self.store.name = False, "another one"
        self.restart()
        outcome = self.erasure.reconcile()[0]
        self.assertEqual((outcome.status, outcome.reason), ("unclean", "another store"))
        self.assertFalse(self.erasure.blocked())
        self.store.name = "this one"
        self.assertEqual([o.status for o in self.erasure.reconcile()], ["done"])
        self.assertEqual((self.erasure.reconcile(), self.store.calls), ([], 1))

    def test_our_own_file_is_not_rebuilt_each_time(self):
        """D16: while MIND's file stays in use, this one is done already."""
        self.correct()
        self.store.busy = True
        self.assertEqual(self.erasure.start("op", [1], self.made).status, "unclean")
        self.restart()
        self.steps.clear()
        self.assertEqual(self.erasure.reconcile()[0].status, "unclean")
        self.assertEqual(self.steps, ["before clean"])
        self.store.busy = False
        self.assertEqual(self.erasure.reconcile()[0].status, "done")

    def test_undone_and_then_cleaned_later(self):
        """D17: cleaning again doesn't bring back what ended with the undo."""
        self.correct()
        self.step = lambda name: self.book.undo(self.made) if name == "before release" else None
        self.store.busy = True
        self.assertEqual(self.erasure.start("op", [1], self.made).status, "unclean")
        self.assertEqual((self.tone(), self.book.all()), ("warm", []))
        del self.step
        self.restart()
        self.store.busy = False
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual((self.tone(), self.book.all()), ("warm", []))
        with closing(sqlite3.connect(self.db)) as c:
            self.assertEqual(c.execute("SELECT correction_id FROM preferences").fetchall(), [(self.made,)])

    def test_undone_while_it_is_cleaned_again(self):
        """D17: a correction with a right version is still there to be undone."""
        self.correct("My cat is called Tom")
        with patch.object(self.book, "clean_up", return_value=False):
            self.assertEqual(self.erasure.start("op", [1], self.made).status, "unclean")
        self.assertEqual(self.tone(), "playful")
        self.step = lambda name: self.book.undo(self.made) if name == "before own clean" else None
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        del self.step
        self.restart()
        self.assertEqual((self.tone(), self.book.all()), ("warm", []))

    def test_giving_up_is_all_or_nothing(self):
        """D09: with half of it, a memory that is still there would count as gone."""
        self.correct()
        self.interrupted("before erase")
        self.store.name = "another one"
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("CREATE TRIGGER fails BEFORE UPDATE ON erasure_operations BEGIN SELECT RAISE(ABORT, 'no'); END")
        before = self.journal()
        with self.assertRaises(sqlite3.Error):
            self.erasure.abandon("op")
        self.assertEqual(self.journal(), before)
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("DROP TRIGGER fails")
        self.store.name = "this one"
        self.assertEqual([(o.status, o.erased) for o in self.erasure.reconcile()], [("done", 1)])
        self.assertEqual(list(self.store.memories), [2])


class LearningTest(Base):
    def evidence(self, columns):
        with closing(sqlite3.connect(self.db)) as c:
            return c.execute(f"SELECT {columns} FROM learning_evidence ORDER BY id").fetchall()

    def test_nothing_readable_stays_of_erased_evidence(self):
        """D10: only what stops the same event from being counted again."""
        self.remember("one", "two")
        self.learn(1)
        self.now += 3 * DAY
        self.erasure.start("op", [1])
        self.assertEqual(self.evidence("activity, context, value, source, memory_id, mark, day, void, at"),
                         [("", "", "", "", None, None, 0, 1, self.now)])
        self.assertEqual(self.prefs.observe(self.prefs.ticket("talk"), "reply_length", "short", source="USER_STATED",
                                            activity="chat 1", event="message 1", memory_id=2), "repeated")

    def test_the_same_number_in_another_database(self):
        """D11: erasing there says nothing about what was learned from this one."""
        self.remember("one")
        self.learn(1)
        self.store.name, self.store.memories = "another one", {1: ("I like rain", "stored 1")}
        self.assertEqual(self.prefs.observe(self.prefs.ticket("talk"), "reply_length", "short", source="USER_STATED",
                                            activity="there", event="there", memory_id=1), "counted")
        self.assertEqual(self.erasure.start("op", [1]).status, "done")
        self.assertEqual(self.evidence("memory_id, void"), [(1, 0), (None, 1)])

    def test_a_backup_brings_no_evidence_back(self):
        """D12: not even when the owner keeps the memory."""
        self.remember("one", "two", "three")
        self.learn(1, 2, 3)
        copy = dict(self.store.memories)
        self.assertEqual(self.value(), ("short", "provisional"))
        self.erasure.start("op", [2])
        self.store.memories = copy
        self.restart()
        self.assertEqual((self.erasure.returned(), self.value()), ({2}, ("normal", "default")))
        self.assertTrue(self.erasure.keep([2]))
        self.assertEqual((self.shown(), self.value()), ([1, 2, 3], ("normal", "default")))

    def test_evidence_from_a_database_that_was_replaced(self):
        """D15: it stops counting, and counts again when its own database is back."""
        self.remember("one", "two", "three")
        self.learn(1, 2, 3)
        self.assertEqual(self.value(), ("short", "provisional"))
        own = dict(self.store.memories)
        for name, memories in (("another one", own), ("this one", {i: ("else", "stored later") for i in own}), ("this one", {}), ("", own)):
            with self.subTest(name=name, memories=len(memories)):
                self.store.name, self.store.memories = name, memories
                self.assertEqual(self.value(), ("normal", "default"))
                self.assertEqual(self.prefs.overview()["learned"], [])
        self.store.name, self.store.memories = "this one", own
        self.store.blind = True
        self.assertEqual(self.value(), ("normal", "default"))            # it can't be told
        self.store.blind = False
        self.store.archived = {1, 2, 3}                                  # MIND made a summary of them
        self.assertEqual(self.value(), ("short", "provisional"))

    def test_a_question_about_a_database_that_was_replaced(self):
        """D15: it isn't asked, and a yes to it is refused."""
        self.remember("one", "two", "three", "four", "five")
        self.learn(1, 2, 3, 4, 5)
        question = self.prefs.next_question()
        self.store.name = "another one"
        self.assertIsNone(self.prefs.next_question())
        self.assertIsNone(self.prefs.deliver(question))
        self.store.name = "this one"
        question = self.prefs.deliver(question)
        self.store.name = "another one"
        self.assertFalse(self.prefs.answer(question.id, "yes"))
        self.store.name = "this one"
        self.assertEqual(self.value(), ("short", "provisional"))         # not accepted, and nothing is lost

    def test_one_look_for_all_evidence(self):
        """D15: not one for each observation."""
        self.remember("one", "two", "three")
        self.learn(1, 2, 3)
        before = self.store.looks
        self.value()
        self.assertEqual(self.store.looks, before + 1)
        self.prefs.choose("tone")                                        # nothing was observed about it
        self.assertEqual(self.store.looks, before + 1)

    def old_table(self):
        """As an earlier version made it: without marks, and an erased row that kept more than it should."""
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("ALTER TABLE learning_evidence DROP COLUMN mark")
            c.execute("UPDATE learning_evidence SET void=1, memory_id=NULL WHERE memory_id=1")

    def test_a_table_from_before_there_were_marks(self):
        """D14: evidence without a known database goes, what the owner agreed to stays."""
        self.remember("one", "two", "three", "four", "five")
        self.learn(1, 2, 3, 4, 5)
        self.assertEqual(self.prefs.observe(self.prefs.ticket("talk"), "tone", "playful", source="OWNER_ACTION",
                                            activity="a click", event="a click"), "counted")
        question = self.prefs.deliver(self.prefs.next_question())
        self.assertTrue(self.prefs.answer(question.id, "yes"))
        self.old_table()
        for _ in range(2):                                               # the second time there is nothing to do
            self.restart()
            rows = self.evidence("value, source, memory_id, mark, void")
            self.assertEqual(rows, [("", "", None, None, 1)] * 5 + [("playful", "OWNER_ACTION", None, None, 0)])
            self.assertEqual(self.value(), ("short", "accepted"))
            self.assertIsNone(self.prefs.overview()["said"][0]["days"])
        self.assertEqual(self.prefs.observe(self.prefs.ticket("talk"), "reply_length", "short", source="USER_STATED",
                                            activity="chat 2", event="message 2", memory_id=2), "repeated")

    def test_the_change_of_the_table_is_all_or_nothing(self):
        """D14"""
        self.remember("one", "two")
        self.learn(1, 2)
        self.old_table()
        with patch.object(Preferences, "erase_within", side_effect=Crash), self.assertRaises(Crash):
            self.restart()
        with closing(sqlite3.connect(self.db)) as c:
            self.assertNotIn("mark", [r[1] for r in c.execute("PRAGMA table_info(learning_evidence)")])
        self.restart()
        self.assertEqual(self.evidence("memory_id, mark, void"), [(None, None, 1)] * 2)

    def test_a_new_ticket_does_not_bring_back_an_old_memory(self):
        """I09"""
        self.remember("one", "two")
        self.prefs.set_consent("talk", True)

        def observe(memory_id):
            return self.prefs.observe(self.prefs.ticket("talk"), "reply_length", "short", source="USER_STATED",
                                      activity=f"chat {memory_id}", event=f"message {memory_id}", memory_id=memory_id)

        self.store.stubborn = {1}
        self.erasure.start("op", [1])
        self.assertEqual(observe(1), "source gone")                      # still there, but on its way out
        self.store.stubborn = set()
        self.erasure.reconcile()
        self.assertEqual(observe(1), "source gone")
        self.assertEqual(observe(2), "counted")

    def test_an_observation_from_before_the_erasing(self):
        """I04"""
        self.remember("one")
        self.prefs.set_consent("talk", True)
        ticket = self.prefs.ticket("talk")
        self.erasure.start("op", [1])
        self.assertEqual(self.prefs.observe(ticket, "reply_length", "short", source="USER_STATED", activity="a", event="e",
                                            memory_id=1), "outdated")

    def test_withdrawing_consent_does_not_stop_an_erase(self):
        """C05"""
        self.remember("one", "two")
        self.learn(1)
        self.store.stubborn = {1}
        self.erasure.start("op", [1])
        self.prefs.set_consent("talk", False)
        self.assertTrue(self.erasure.blocked())
        self.store.stubborn = set()
        self.assertEqual(self.erasure.reconcile()[0].status, "done")
        self.assertEqual(list(self.store.memories), [2])

    def test_an_accepted_preference_outlives_its_evidence(self):
        """I06"""
        self.remember("one", "two", "three", "four", "five")
        self.learn(1, 2, 3, 4, 5)
        question = self.prefs.deliver(self.prefs.next_question())
        self.assertTrue(self.prefs.answer(question.id, "yes"))
        self.crash_at = "after erase"
        with self.assertRaises(Crash):
            self.erasure.start("op", [2])
        self.restart()
        self.erasure.reconcile()
        self.assertEqual(self.value(), ("short", "accepted"))
        overview = self.prefs.overview()
        self.assertIsNone(overview["said"][0]["days"])
        self.assertNotIn(2, [e["memory_id"] for p in overview["learned"] for e in p["evidence"]])


class MindStoreTest(unittest.TestCase):
    """The adapter, on MIND's real tables."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "it's mine", "mind.db")
        schema.initialise_db(self.path)
        with closing(schema.get_connection(self.path)) as c, c:
            c.execute("INSERT INTO sessions (started_at) VALUES ('s1')")
            for i, text in enumerate(("my cat Max", "Max sleeps", "I like tea", "a summary"), 1):
                c.execute("INSERT INTO memories (id, type, source, content, created_at, last_accessed) VALUES (?,?,?,?,?,?)",
                          (i, "EPISODIC", "USER_STATED", text, f"t{i}", "t"))
                c.execute("INSERT INTO memory_embeddings VALUES (?,?)", (i, "[1.0]"))
            c.executemany("INSERT INTO associations (memory_id_a, memory_id_b) VALUES (?,?)", [(1, 3), (3, 4)])
            c.executemany("INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
                          [("ARCHIVED", 1, "consolidated into schema 4", "t"), ("ARCHIVED", 2, "consolidated into schema 9", "t"),
                           ("ARCHIVED", 3, "owner correction", "t")])
        self.store = MindStore(self.path)

    def test_erase_and_look(self):
        self.assertEqual(self.store.look([1, 2, 7]), ("1 s1", {1: "t1", 2: "t2"}))
        self.store.erase({1: "t1", 2: "another time"}, "1 s1")
        self.store.erase({1: "t1"}, "1 s1")                              # twice does no harm
        self.assertEqual(self.store.look([1, 2, 3])[1], {2: "t2", 3: "t3"})
        with closing(sqlite3.connect(self.path)) as c:
            self.assertEqual(c.execute("SELECT memory_id_a, memory_id_b FROM associations").fetchall(), [(3, 4)])
            self.assertEqual(c.execute("SELECT COUNT(*) FROM memory_embeddings").fetchone()[0], 3)
        self.assertTrue(self.store.clean("1 s1"))
        for file in Path(self.path).parent.iterdir():
            self.assertNotIn(b"my cat Max", file.read_bytes(), file.name)

    def test_summaries_made_of_them(self):
        self.assertEqual(self.store.summaries_of([1, 2, 3]), {4})        # 9 is gone already
        self.change("INSERT INTO memories (id, type, source, content, created_at, last_accessed) "
                    "VALUES (5, 'SCHEMA', 'SYSTEM_INFERRED', 'a summary of that', 't5', 't')",
                    "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES ('ARCHIVED', 4, 'consolidated into schema 5', 't')")
        self.assertEqual(self.store.summaries_of([1]), {4, 5})

    def change(self, *statements):
        with closing(schema.get_connection(self.path)) as c, c:
            for statement in statements:
                c.execute(statement)

    def test_the_rest_of_a_mixed_summary_comes_back_into_use(self):
        """I08"""
        self.change("UPDATE memories SET status='ARCHIVED' WHERE id IN (1, 2, 3)",
                    "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES ('ARCHIVED', 3, 'consolidated into schema 4', 't')")
        self.assertEqual(self.store.active([1, 2, 3, 4]), {4})
        self.store.erase({1: "t1", 4: "another time"}, "1 s1")
        self.assertEqual(self.store.active([1, 2, 3, 4]), {4})           # the summary is still there
        self.store.erase({4: "t4"}, "1 s1")
        self.assertEqual(self.store.active([1, 2, 3, 4]), {3})           # 2 was archived for another reason
        self.assertEqual(self.store.look([1, 2, 3, 4])[1], {2: "t2", 3: "t3"})
        self.change("UPDATE memories SET status='ARCHIVED' WHERE id=3")  # a correction set it aside since
        self.store.erase({4: "t4"}, "1 s1")                              # I22: another operation with the same summary
        self.assertEqual(self.store.active([3]), set())

    def test_a_circle_of_summaries(self):
        """I26"""
        self.change("INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES ('ARCHIVED', 4, 'consolidated into schema 3', 't')",
                    "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES ('ARCHIVED', 3, 'consolidated into schema 1', 't')")
        self.assertEqual(self.store.summaries_of([1]), {1, 3, 4})

    def test_only_in_its_own_database(self):
        """I33: checked in the same transaction as the deleting."""
        with self.assertRaises(erasure.AnotherStore):
            self.store.erase({1: "t1", 2: "t2"}, "1 another start")
        self.assertEqual(set(self.store.look([1, 2, 3, 4])[1]), {1, 2, 3, 4})

    def test_cleaning_only_its_own_database(self):
        """D16: also when it is replaced while the file is rebuilt."""
        def replaced(c):
            c.execute("UPDATE sessions SET started_at='another start'")
            return True

        with patch.object(erasure, "clean_file", side_effect=AssertionError("not this one")), self.assertRaises(erasure.AnotherStore):
            self.store.clean("1 another start")
        with patch.object(erasure, "clean_file", replaced), self.assertRaises(erasure.AnotherStore):
            self.store.clean("1 s1")

    def test_more_than_fit_in_one_question(self):
        """D15"""
        self.change("WITH RECURSIVE n(i) AS (SELECT 10 UNION ALL SELECT i+1 FROM n WHERE i<1210) INSERT INTO memories "
                    "(id, type, source, content, created_at, last_accessed) SELECT i, 'EPISODIC', 'USER_STATED', 'x', 't'||i, 't' FROM n")
        found = self.store.look(range(1, 2000))[1]
        self.assertEqual((len(found), found[4], found[510], found[1210]), (1205, "t4", "t510", "t1210"))
        self.assertEqual(self.store.look([]), ("1 s1", {}))

    def test_which_database_it_is(self):
        first = self.store.identity()
        self.change("INSERT INTO sessions (started_at) VALUES ('s2')")
        self.assertEqual(self.store.identity(), first)                   # a new start changes nothing
        self.change("DELETE FROM sessions")
        self.assertEqual(self.store.identity(), "")
        self.change("INSERT INTO sessions (started_at) VALUES ('s3')")
        self.assertNotIn(self.store.identity(), ("", first))

    def test_a_missing_file_is_not_an_empty_one(self):
        gone = os.path.join(os.path.dirname(self.path), "other.db")
        for look in (lambda: MindStore(gone).look([1]), lambda: MindStore(gone).erase({1: "t1"}, "1 s1")):
            with self.assertRaises(sqlite3.OperationalError):
                look()
        self.assertFalse(os.path.exists(gone))


if __name__ == "__main__":
    unittest.main()
