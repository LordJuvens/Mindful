"""recall.py against MIND's own search: the same database twice, the same question,
and everything that comes out or is written down has to be equal. No model,
throwaway databases. S numbers: see "Searching" in docs/architecture.md.
Run: python -m pytest tests/test_recall.py"""
import io
import itertools
import json
import math
import os
import random
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import recall_bench as bench  # noqa: E402  (also makes MIND importable)
from mindful.memory import recall  # noqa: E402
from mindful.memory.erasure import ERASED, RETURNED, JournalUnavailable  # noqa: E402
from mind.core import schema  # noqa: E402
from mind.retrieval import retriever  # noqa: E402

TYPES = ("EPISODIC", "SEMANTIC", "SCHEMA", "BELIEF")
SOURCES = ("USER_STATED", "DOC_EXTRACTED", "SYSTEM_INFERRED")


def direction(chance, size=384):
    numbers = [chance.gauss(0, 1) for _ in range(size)]
    length = math.sqrt(sum(n * n for n in numbers))
    return [n / length for n in numbers]


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        recall.forget()
        self.addCleanup(recall.forget)

    def database(self, name, vectors, links=()):
        """vectors: a list of numbers, or the text itself. Types and sources take turns."""
        path = os.path.join(self.folder, name + ".db")
        schema.initialise_db(path)
        with closing(schema.get_connection(path)) as c, c:
            for i, vector in enumerate(vectors, 1):
                c.execute("INSERT INTO memories (id, type, source, content, created_at, last_accessed) VALUES (?,?,?,?,?,?)",
                          (i, TYPES[i % len(TYPES)], SOURCES[i % len(SOURCES)], f"memory {i}", f"time {i}", "never"))
                c.execute("INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)",
                          (i, vector if isinstance(vector, str) else json.dumps(vector)))
            c.executemany("INSERT INTO associations (memory_id_a, memory_id_b, strength) VALUES (?,?,?)", links)
        return path

    def change(self, path, statement, *values):
        with closing(schema.get_connection(path)) as c, c:
            c.execute(statement, values)

    def of_mind(self, path, question, k=8, kind="GENERAL"):
        with patch.object(retriever, "embed", lambda text: question):
            return retriever.retrieve(path, "question", top_k=k, query_type=kind, check_conflicts=False)

    def of_recall(self, path, question, k=8, kind="GENERAL"):
        """Fails when the work is left to MIND, or it would be compared with itself."""
        with patch.object(retriever, "embed", lambda text: question), \
                patch.object(retriever, "retrieve", side_effect=AssertionError("left to MIND")):
            return recall.retrieve(path, "question", top_k=k, query_type=kind)

    @staticmethod
    def plain(rows):
        """Without the moment of the last use, which can't be equal."""
        return [{k: v for k, v in row.items() if k != "last_accessed"} for row in rows]

    def written(self, path):
        with closing(schema.get_connection(path)) as c:
            return ([tuple(r) for r in c.execute("SELECT event_type, memory_id, detail FROM audit_log ORDER BY id")],
                    [tuple(r) for r in c.execute("SELECT id, access_count, status, last_accessed='never' FROM memories ORDER BY id")])

    def same(self, vectors, questions, links=(), prepare=None, **how):
        """Ask both everything, and compare. Gives the last answer."""
        a, b = self.database("mind", vectors, links), self.database("recall", vectors, links)
        for path in (a, b):
            if prepare:
                prepare(path)
        mine = []
        for question in questions:
            theirs, mine = self.of_mind(a, question, **how), self.of_recall(b, question, **how)
            self.assertEqual(self.plain(mine), self.plain(theirs))
        self.assertEqual(self.written(b), self.written(a))
        return mine


class ParityTest(Base):
    def test_every_kind_of_question(self):
        """S01, S05"""
        for kind in ("GENERAL", "CREATIVE", "FACTUAL", "REFLECTIVE", "something else"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as self.folder:
                chance = random.Random(1)
                vectors = [direction(chance) for _ in range(300)]
                found = self.same(vectors, [direction(chance) for _ in range(12)], [(1, 2, 0.5), (3, 4, 0.9)], kind=kind)
                self.assertGreaterEqual(len(found), 8)

    def test_what_was_noted_before_this_use(self):
        """S05: the row is from before its own count went up."""
        path = self.database("one", [[1.0, 0.0]])
        self.assertEqual([self.of_recall(path, [1.0, 0.0])[0]["access_count"] for _ in range(3)], [0, 1, 2])

    def test_past_the_ends(self):
        """S02: below 0 and above 1 is cut off first, and only then weighed."""
        chance = random.Random(2)
        vectors = [[n * size for n in direction(chance, 16)] for size in (3, 1, -2, 0.1, 0) for _ in range(10)]
        question = direction(chance, 16)
        vectors += [[-n for n in question], question, [2 * n for n in question], [1.5 * n for n in question]]
        for kind in ("GENERAL", "CREATIVE"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as self.folder:
                self.same(vectors, [question, direction(chance, 16)], kind=kind, k=20)

    def test_fewer_than_asked_for(self):
        self.assertEqual(len(self.same([[1.0, 0.0], [-1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0]])), 3)

    def test_nothing_there(self):
        self.assertEqual(self.same([], [[1.0, 0.0]]), [])

    def test_equal_scores(self):
        """S03: the lowest number first, also when far more are equal than fit."""
        chance = random.Random(3)
        one, other = direction(chance), direction(chance)
        found = self.same([other] * 30 + [one] * 200, [one])
        self.assertEqual([m["id"] for m in found], list(range(31, 39)))

    def test_almost_equal_scores(self):
        """S03: differences far too small for 32 bits still decide."""
        chance = random.Random(4)
        question = direction(chance)
        vectors = []
        for _ in range(60):
            vector = list(question)
            vector[chance.randrange(384)] += chance.uniform(-1, 1) * 1e-12
            vectors.append([0.5 * n for n in vector])
        found = self.same(vectors, [question])
        self.assertNotEqual([m["id"] for m in found], sorted(m["id"] for m in found))

    def test_associations(self):
        """S04: archived neighbours, some that are found already, one that is linked twice, more than ten."""
        chance = random.Random(5)
        vectors = [[math.cos(i / 40), math.sin(i / 40)] for i in range(40)]
        links = [(1, i, chance.uniform(0, 0.9)) for i in range(2, 30)] + [(35, 1, 0.99), (1, 35, 0.98), (36, 1, 0.97), (1, 37, 0.96), (1, 38, 0.95)]

        def archive(path):
            self.change(path, "UPDATE memories SET status='ARCHIVED' WHERE id IN (36, 12, 3)")

        found = self.same(vectors, [[1.0, 0.0]], links, archive)
        self.assertEqual([m["id"] for m in found if m.get("_via_association")], [35, 35, 37])


class ChangeTest(Base):
    """What was kept may never decide over what is there now."""

    vectors = [[1.0, 0.0], [0.8, 0.6], [0.6, 0.8], [0.0, 1.0]]

    def ids(self, path, question=(1.0, 0.0), k=2):
        return [m["id"] for m in self.of_recall(path, list(question), k)]

    def between(self, change, every=False):
        """Do this right after comparing, before fetching: the first time, or every
        time. Gives how often it came that far."""
        real, times = recall._take, []

        def take(*args, **kwargs):
            times.append(1)
            if every or len(times) == 1:
                change()
            return real(*args, **kwargs)

        changed = patch.object(recall, "_take", take)
        changed.start()
        self.addCleanup(changed.stop)
        return times

    def test_gone_in_between(self):
        """S06"""
        path = self.database("a", self.vectors)

        def erase():
            self.change(path, "DELETE FROM memory_embeddings WHERE memory_id=1")
            self.change(path, "DELETE FROM memories WHERE id=1")

        times = self.between(erase)
        self.assertEqual((self.ids(path), len(times)), ([2, 3], 2))
        self.assertEqual({line[1] for line in self.written(path)[0]}, {2, 3})        # nothing noted for the one that is gone

    def test_archived_in_between(self):
        """S06"""
        path = self.database("a", self.vectors)
        times = self.between(lambda: self.change(path, "UPDATE memories SET status='ARCHIVED' WHERE id=1"))
        self.assertEqual((self.ids(path), len(times)), ([2, 3], 2))

    def test_something_changes_every_time(self):
        """S11: the last time nobody else can write, so it ends, and with the right answer."""
        path = self.database("a", self.vectors * 5)
        best = [1, 5, 9, 13, 17]

        def archive():
            with closing(sqlite3.connect(path, timeout=0)) as c, c:
                c.execute("UPDATE memories SET status='ARCHIVED' WHERE id=?", (best[len(times) - 1],))

        def change():
            if len(times) < recall.TRIES:
                archive()
            else:
                self.assertRaises(sqlite3.OperationalError, archive)

        times = self.between(change, every=True)
        self.assertEqual((self.ids(path, k=3), len(times)), ([9, 13, 17], recall.TRIES))
        self.assertEqual([line[1] for line in self.written(path)[0]], [9, 13, 17])      # each noted once, not for every try

    def test_another_one_becomes_the_best(self):
        """S20: the ones that were chosen didn't change, and still the choice is no longer right."""
        path = self.database("a", self.vectors)
        times = self.between(lambda: self.change(path, "UPDATE memory_embeddings SET embedding='[1.0, 0.0]' WHERE memory_id=4"))
        self.assertEqual((self.ids(path), len(times)), ([1, 4], 2))

    def test_the_last_one_disappears(self):
        """S21"""
        path = self.database("a", self.vectors)
        self.ids(path)
        self.assertIsNotNone(recall._kept)
        self.change(path, "UPDATE memories SET status='ARCHIVED'")
        self.assertEqual(self.ids(path), [])
        self.assertIsNone(recall._kept)

    def test_another_vector(self):
        """S07: replaced between two searches, and between comparing and fetching."""
        path = self.database("a", self.vectors)
        self.assertEqual(self.ids(path), [1, 2])

        def swap():
            self.change(path, "UPDATE memory_embeddings SET embedding='[-1.0, 0.0]' WHERE memory_id=1")

        with closing(schema.get_connection(path)) as c, c:
            c.execute("UPDATE memory_embeddings SET embedding='[1.0, 0.0]' WHERE memory_id=4")
        self.assertEqual(self.ids(path), [1, 4])
        times = self.between(swap)
        self.assertEqual((self.ids(path), len(times)), ([4, 2], 2))

    def test_another_database_with_the_same_numbers(self):
        """S08"""
        path = self.database("a", self.vectors)
        self.assertEqual(self.ids(path), [1, 2])
        other = self.database("b", self.vectors[::-1])
        for end in ("-wal", "-shm"):
            self.assertFalse(os.path.exists(other + end))           # so the file is all there is
        os.replace(other, path)
        self.assertEqual(self.ids(path), [4, 3])

    def test_another_memory_with_the_same_number_and_vector(self):
        """S13"""
        path = self.database("a", self.vectors)
        times = self.between(lambda: self.change(path, "UPDATE memories SET created_at='later', content='another' WHERE id=1"))
        found = self.of_recall(path, [1.0, 0.0], 2)
        self.assertEqual(([(m["id"], m["content"]) for m in found], len(times)), ([(1, "another"), (2, "memory 2")], 2))

    def test_another_type_or_source_in_between(self):
        """S14: weighed again, so the second one wins now."""
        path = self.database("a", self.vectors)
        self.assertEqual([m["id"] for m in self.of_recall(path, [1.0, 0.0], 2, "FACTUAL")], [1, 2])
        times = self.between(lambda: self.change(
            path, "UPDATE memories SET source=CASE id WHEN 1 THEN 'SYSTEM_INFERRED' ELSE 'USER_STATED' END WHERE id < 3"))
        found = self.of_recall(path, [1.0, 0.0], 2, "FACTUAL")
        self.assertEqual(([(m["id"], m["_score"]) for m in found], len(times)), ([(2, 0.8 * 1.3), (1, 1.0)], 2))

    def test_the_database_is_replaced_in_between(self):
        """S17: what the file holds changes, as when a backup is put back with SQLite."""
        path, other = self.database("a", self.vectors), self.database("b", self.vectors[::-1])
        self.change(other, "UPDATE memories SET content='from the other'")

        def put_back():
            with closing(sqlite3.connect(other)) as a, closing(sqlite3.connect(path)) as b:
                a.backup(b)

        times = self.between(put_back)
        found = self.of_recall(path, [1.0, 0.0], 2)
        self.assertEqual(([(m["id"], m["content"]) for m in found], len(times)), ([(4, "from the other"), (3, "from the other")], 2))

    def test_another_file_takes_its_place(self):
        """S17: Windows doesn't allow that while it is open, so here it is made up."""
        path = self.database("a", self.vectors)
        times = self.between(lambda: None)
        # It is asked before opening, after comparing and before fetching.
        with patch.object(recall, "_file", side_effect=["old", "old", "new", "new", "new", "new"]):
            self.assertEqual((self.ids(path), len(times)), ([1, 2], 2))
        with patch.object(recall, "_file", side_effect=["old", "new", "new", "new", "new"]):
            self.assertEqual((self.ids(path), len(times)), ([1, 2], 3))
        before = self.written(path)
        with patch.object(recall, "_file", side_effect=itertools.count()), self.assertRaises(OSError):      # another one every time
            self.ids(path)
        self.assertEqual((self.written(path), len(times)), (before, 3))
        self.assertIsNone(recall._kept)                              # nothing stays of a database that was refused

    def test_a_file_that_cannot_be_told(self):
        """S19: unknown twice is not the same twice. Nothing is read, kept or noted."""
        path = self.database("a", self.vectors)
        self.ids(path)                                               # so that there is something to let go of
        before = self.written(path)
        with patch.object(recall, "_file", return_value=None), patch.object(retriever, "get_connection") as opened, \
                self.assertRaises(OSError):
            self.ids(path)
        opened.assert_not_called()
        self.assertIsNone(recall._kept)
        for answers in (["a", None] * 3, ["a", "a", None] * 3):         # known at first
            with patch.object(recall, "_file", side_effect=answers), self.assertRaises(OSError):
                self.ids(path)
            self.assertIsNone(recall._kept)
        self.assertEqual(self.written(path), before)

    def test_a_database_that_is_missing(self):
        """An error, and no empty one is made in its place."""
        path = os.path.join(self.folder, "missing.db")
        with self.assertRaises(OSError):
            self.ids(path)
        self.assertFalse(os.path.exists(path))

    def test_erased_for_real_during_a_search(self):
        """S16: with Mindful's own journal. Also when it is one that would not have been found anyway."""
        texts = [(1, "one", [1.0, 0.0]), (2, "two", [0.6, 0.8]), (3, "three", [0.0, 1.0])]
        for erased, k, expected in ((1, 8, [2, 3]), (3, 1, [1])):
            with self.subTest(erased=erased), bench.world() as w:
                w.remember(texts)
                gone, done, take = recall._print(json.dumps(texts[erased - 1][2]).encode()), [], recall._take

                def erasing(*args, **kwargs):
                    self.assertTrue(done or gone in recall._kept.prints)
                    if not done:
                        done.append(w.bridge.erasure().start("x", [erased]).status)
                    return take(*args, **kwargs)

                with patch.object(recall, "_take", erasing):
                    self.assertEqual(w.search("question", [1.0, 0.0], k), expected)
                self.assertIn(done[0], ("done", "unclean"))
                self.assertNotIn(gone, recall._kept.prints if recall._kept else [])

    def test_a_mix_of_kept_and_new(self):
        """S07, S11: some known, some new, some gone, in every order."""
        chance = random.Random(6)
        vectors = [direction(chance, 32) for _ in range(80)]
        a, b = self.database("mind", vectors), self.database("recall", vectors)
        for _ in range(25):
            question, i = direction(chance, 32), chance.randint(1, 80)
            self.assertEqual(self.plain(self.of_recall(b, question)), self.plain(self.of_mind(a, question)))
            new, state, j = json.dumps(direction(chance, 32)), chance.choice(("ACTIVE", "ARCHIVED")), chance.randint(1, 80)
            for path in (a, b):
                self.change(path, "UPDATE memory_embeddings SET embedding=? WHERE memory_id=?", new, i)
                self.change(path, "UPDATE memories SET status=? WHERE id=?", state, j)

    def test_corrected_or_erased_in_between(self):
        """S10, S06, with everything Mindful does around a search."""
        texts = [(1, "My boat is painted green.", [1.0, 0.0]), (2, "My boat is painted white.", [0.6, 0.8])]
        for name in ("corrected", "erased", "corrected after fetching"):
            with self.subTest(how=name), bench.world() as w:
                w.remember(texts)
                done, take = [], recall._take

                def change():
                    if not done:
                        done.append(1)
                        if name == "erased":
                            self.assertIn(w.erasure.start("x", [1]).status, ("done", "unclean"))
                        else:
                            w.book.add("My boat is painted green.", "My boat is painted white.")

                def changing(*args, **kwargs):
                    if name != "corrected after fetching":
                        change()
                    rows = take(*args, **kwargs)
                    change()
                    return rows

                with patch.object(recall, "_take", changing):
                    self.assertEqual(w.search("question", [1.0, 0.0], 8), [2])


class OnceTest(Base):
    """Y13: with standing, what was said more than once takes one place. D numbers:
    see "Each thing once" in docs/architecture.md."""

    def said(self, rows, links=()):
        """rows: (text, vector, day or None when the time can't be read, type, source); the last two may be left out."""
        path = self.database("said", [row[1] for row in rows], links)
        with closing(schema.get_connection(path)) as c, c:
            for i, (text, _, day, *kind) in enumerate(rows, 1):
                stamp = "some day" if day is None else f"2026-01-{day:02} 10:00:00+00:00"
                c.execute("UPDATE memories SET content=?, created_at=?, type=?, source=? WHERE id=?",
                          (text, stamp, *(kind or ("EPISODIC", "USER_STATED")), i))
        return path

    def once(self, path, k=2, question=(1.0, 0.0), kind="GENERAL", standing=lambda number, text: None):
        with patch.object(retriever, "embed", lambda text: list(question)), \
                patch.object(retriever, "retrieve", side_effect=AssertionError("left to MIND")):
            return recall.retrieve(path, "question", top_k=k, query_type=kind, standing=standing)

    def ids(self, *args, **kwargs):
        return [m["id"] for m in self.once(*args, **kwargs)]

    def test_repeats_at_other_times_with_other_vectors(self):
        """D01: one place, for the newest, with the best score, and only that one is noted as used."""
        path = self.said([(f"2026-01-0{day} 09:1{day} [user] I like  my kettle", bench.vector(0.9 - day / 100), day) for day in (1, 3, 2)]
                         + [("2026-01-04 09:00 [user] My knee hurts", bench.vector(0.5), 4)])
        found = self.once(path)
        self.assertEqual([m["id"] for m in found], [2, 4])
        self.assertAlmostEqual(found[0]["_score"], 0.89)
        self.assertEqual([line[1] for line in self.written(path)[0]], [2, 4])
        self.assertEqual([line[1] for line in self.written(path)[1]], [0, 1, 0, 1])

    def test_without_asking_for_it_repeats_stay(self):
        """D02: MIND's own answer."""
        path = self.said([("the same", [1.0, 0.0], 1), ("the same", [1.0, 0.0], 2), ("other", [0.6, 0.8], 3)])
        self.assertEqual([m["id"] for m in self.of_recall(path, [1.0, 0.0], 2)], [1, 2])
        self.assertEqual(self.ids(path), [2, 3])

    def test_what_only_looks_the_same(self):
        """D03: one vector for all, and still each of them is something else."""
        user, companion = ("EPISODIC", "USER_STATED"), ("EPISODIC", "SYSTEM_INFERRED")
        texts = [("I have 2 cats", *user), ("I have 3 cats", *user), ("I like Polish", *user), ("I like polish", *user), ("Do I like polish?", *user),
                 ("I like polish", *companion), ("I like polish", "SEMANTIC", "USER_STATED"),
                 ("[companion] I like polish", *user),                                      # the speaker doesn't fit the source
                 ("2026-99-99 10:00 [user] I like polish", *user),                          # no real time
                 ("2026-01-01 10:00 dentist", *user), ("2026-01-08 10:00 dentist", *user),  # what it is about
                 ("", *user), ("", *user)]
        path = self.said([(text, [1.0, 0.0], 1, *kind) for text, *kind in texts])
        self.assertEqual(self.ids(path, k=20), list(range(1, len(texts) + 1)))

    def test_the_prefix_the_bridge_writes(self):
        """D03"""
        for source, name in (("USER_STATED", "user"), ("SYSTEM_INFERRED", "companion"), ("INNER_MONOLOGUE", "inner")):
            for text in ("Hello there", f"[{name}] Hello there", f"2026-01-02 10:00 [{name}] Hello \n there "):
                self.assertEqual(recall._bare(text, source), "Hello there")

    def test_the_same_as_going_through_all_of_them(self):
        """D04: against MIND's complete list, of which each text is used once."""
        chance = random.Random(9)
        for size, kinds, kind in ((60, 5, "GENERAL"), (300, 40, "GENERAL"), (300, 40, "FACTUAL")):
            with self.subTest(size=size, kind=kind), tempfile.TemporaryDirectory() as self.folder:
                rows = [(f"text {chance.randrange(kinds)}", direction(chance, 32), None, TYPES[i % 2], SOURCES[i % 3]) for i in range(size)]
                path = self.said(rows)
                for _ in range(5):
                    question, expected, known = direction(chance, 32), [], set()
                    for m in self.of_mind(path, question, size, kind):
                        if (what := (m["type"], m["source"], m["content"])) not in known:
                            known.add(what)
                            expected.append((m["id"], m["_score"]))
                    self.assertEqual([(m["id"], m["_score"]) for m in self.once(path, 8, question, kind)], expected[:8])

    def test_a_time_that_cannot_be_read(self):
        """D05: then which one is newer isn't known, and the best match stays."""
        path = self.said([("the same", [1.0, 0.0], 1), ("the same", [0.8, 0.6], None), ("the same", [0.6, 0.8], 9)])
        self.assertEqual(self.ids(path), [1])

    def test_very_many_repeats(self):
        """D06: it looks through a limited number, and rather gives fewer than a repeat."""
        for repeats, expected in ((recall.MOST - 1, 2), (recall.MOST, 1)):
            with self.subTest(repeats=repeats), tempfile.TemporaryDirectory() as self.folder:
                asked = []
                path = self.said([("the same", [1.0, 0.0], 1)] * repeats + [("other", [0.6, 0.8], 1)] * 2)
                self.assertEqual(len(self.once(path, standing=lambda number, text: asked.append(number))), expected)
                self.assertEqual(len(set(asked)), recall.MOST)               # some once more, to note their use

    def test_asked_for_more_than_it_reads(self):
        """D06: the limit also holds then. Without standing there is none."""
        many, asked = recall.MOST + 10, []
        path = self.said([(f"text {i}", [1.0, 0.0], 1) for i in range(many)])
        found = self.ids(path, k=many, standing=lambda number, text: asked.append(number))
        self.assertEqual((found, len(set(asked))), (list(range(1, recall.MOST + 1)), recall.MOST))
        self.assertEqual(len(self.of_recall(path, [1.0, 0.0], many)), many)

    def test_hidden_ones_take_no_more_places_than_before(self):
        """D10: a hidden memory still takes a place, until the bridge has set it
        aside and searched again. Its repeats don't take more."""
        with bench.world() as w:
            w.remember([(i, "My boat is painted green", [1.0, 0.0]) for i in range(1, 10)]
                       + [(10, "My boat is painted white", [0.8, 0.6]), (11, "My knee hurts", [0.6, 0.8])])
            w.book.add("My boat is painted green")
            with patch.object(w.bridge, "apply_corrections", side_effect=OSError("busy")):
                self.assertEqual(w.search("question", [1.0, 0.0], 2), [10])
            self.assertEqual(w.search("question", [1.0, 0.0], 2), [10, 11])

    def test_no_more_exact_comparisons_than_needed(self):
        """D07: a repeat that can't be the best of its kind isn't calculated exactly."""
        path = self.said([("the same", bench.vector(0.9 - i / 1000), 1) for i in range(200)] + [("other", bench.vector(0.3), 1)])
        with patch.object(retriever, "cosine_similarity", wraps=retriever.cosine_similarity) as exact:
            self.assertEqual(self.ids(path), [200, 201])
        self.assertEqual(exact.call_count, 2)

    def test_linked_memories_come_with_the_one_that_is_shown(self):
        """D08"""
        path = self.said([("the same", [1.0, 0.0], 1), ("the same", [0.9, 0.1], 2), ("other", [0.6, 0.8], 1), ("linked", [0.0, 1.0], 1)], [(2, 4, 0.9)])
        self.assertEqual([(m["id"], m.get("_via_association")) for m in self.once(path)], [(2, None), (3, None), (4, True)])

    def test_changed_in_between(self):
        """D09: archived, or no longer the same words, right after comparing."""
        for change, expected in (("UPDATE memories SET status='ARCHIVED' WHERE id=2", [1, 3]), ("UPDATE memories SET content='new' WHERE id=2", [1, 2])):
            with self.subTest(change), tempfile.TemporaryDirectory() as self.folder:
                path = self.said([("the same", [1.0, 0.0], 1), ("the same", [0.8, 0.6], 2), ("other", [0.6, 0.8], 1)])
                real, times = recall._take, []

                def take(*args, **kwargs):
                    times.append(1)
                    if len(times) == 1:
                        self.change(path, change)
                    return real(*args, **kwargs)

                with patch.object(recall, "_take", take):
                    self.assertEqual((self.ids(path), len(times)), (expected, 2))
                self.assertEqual([line[1] for line in self.written(path)[0]], expected)

    def test_only_equal_standing_is_put_together(self):
        """D10: the newest may not be used, so it doesn't stand for the others."""
        path = self.said([("the same", [1.0, 0.0], day) for day in (1, 2, 3)])
        self.assertEqual(self.ids(path, standing=lambda number, text: number == 3), [2, 3])

    def dated(self, w, *days):
        w.change("UPDATE memories SET created_at=? WHERE id=?", [(f"2026-01-{day:02}T10:00:00+00:00", i) for i, day in enumerate(days, 1)])

    def test_through_the_bridge(self):
        """D11: nine repeats took all eight places."""
        with bench.world() as w:
            w.remember([(i, f"2026-01-0{i} 10:00 [user] I like my kettle", [1.0, 0.0]) for i in range(1, 10)]
                       + [(10, "2026-01-01 10:00 [user] My knee hurts", [0.6, 0.8])])
            self.dated(w, *range(1, 10), 1)
            self.assertEqual(w.search("question", [1.0, 0.0], 8), [9, 10])

    def test_a_correction_that_hides_only_one_of_them(self):
        """D10: by a word of its time. The other one says the same and may be seen."""
        with bench.world() as w:
            w.remember([(1, "2026-01-01 10:00 [user] I like my kettle", [1.0, 0.0]), (2, "2026-01-02 11:37 [user] I like my kettle", [1.0, 0.0])])
            self.dated(w, 1, 2)
            w.book.add("kettle 37")
            with patch.object(w.bridge, "apply_corrections", side_effect=OSError("busy")):
                self.assertEqual(w.search("question", [1.0, 0.0], 8), [1])

    def test_erased_ones_do_not_stand_for_others(self):
        """D10: being erased, or erased and there again. What is erased never shows, and the one that isn't does."""
        with bench.world() as w:
            w.remember([(1, "I like my kettle", [0.8, 0.6]), (2, "I like my kettle", [1.0, 0.0])])
            self.dated(w, 1, 2)
            with patch.object(bench.MindStore, "erase", side_effect=OSError("busy")):
                self.assertEqual(w.bridge.erasure().start("x", [2]).status, "pending")
            self.assertEqual(w.search("question", [1.0, 0.0], 8), [1])
        for how in (ERASED, RETURNED):
            with self.subTest(how=how), bench.world() as w:
                w.remember([(1, "I like my kettle", [0.8, 0.6]), (2, "I like my kettle", [1.0, 0.0])])
                self.dated(w, 1, 2)
                journal = w.bridge.erasure()
                with patch.object(journal, "holds", lambda: {2: how}), \
                        patch.object(journal, "visible", lambda rows: [m for m in rows if m["id"] != 2]):
                    self.assertEqual(w.search("question", [1.0, 0.0], 8), [1])

    def noted(self, w):
        """(the numbers in MIND's log of searches, number -> count of use for those above 0)"""
        log, rows = self.written(w.mind)
        return [line[1] for line in log if line[0] == "RETRIEVED"], {row[0]: row[1] for row in rows if row[1]}

    def with_a_hidden_one(self, w):
        """The third place only comes in reach because the first two are one."""
        w.remember([(1, "I like my kettle", [1.0, 0.0]), (2, "I like my kettle", [1.0, 0.0]),
                    (3, "My boat is painted green", [0.8, 0.6]), (4, "My knee hurts", [0.6, 0.8]), (5, "My boat, painted green", [0.0, 1.0])])
        self.dated(w, 1, 2, 3, 4, 5)
        w.change("INSERT INTO associations (memory_id_a, memory_id_b, strength) VALUES (?,?,?)", [(2, 5, 0.9)])

    def test_the_use_of_a_corrected_one_is_not_noted(self):
        """D12: also not of a linked one. And after setting them aside, the second search counts nothing twice."""
        for busy in (True, False):
            with self.subTest(busy=busy), bench.world() as w:
                self.with_a_hidden_one(w)
                w.book.add("My boat is painted green")
                with patch.object(w.bridge, "apply_corrections", side_effect=OSError("busy") if busy else w.bridge.apply_corrections):
                    self.assertEqual(w.search("question", [1.0, 0.0], 2), [2] if busy else [2, 4])
                self.assertEqual(self.noted(w), ([2], {2: 1}) if busy else ([2, 4], {2: 1, 4: 1}))
                if not busy:                                         # another question is another use
                    w.search("question", [1.0, 0.0], 2)
                    self.assertEqual(self.noted(w)[1], {2: 2, 4: 2})

    def test_what_came_along_with_a_hidden_one_is_not_noted(self):
        """D12: the best match is hidden, and linked to one that isn't found by itself."""
        for busy in (True, False):
            with self.subTest(busy=busy), bench.world() as w:
                w.remember([(1, "My boat is painted green", [1.0, 0.0]), (2, "I like my kettle", [0.8, 0.6]),
                            (3, "My knee hurts", [0.6, 0.8]), (4, "The harbour is quiet", [0.0, 1.0])])
                w.change("INSERT INTO associations (memory_id_a, memory_id_b, strength) VALUES (?,?,?)", [(1, 4, 0.9)])
                w.book.add("My boat is painted green")
                with patch.object(w.bridge, "apply_corrections", side_effect=OSError("busy") if busy else w.bridge.apply_corrections):
                    self.assertEqual(w.search("question", [1.0, 0.0], 2), [2, 4] if busy else [2, 3])
                self.assertEqual(self.noted(w), ([2], {2: 1}) if busy else ([2, 3], {2: 1, 3: 1}))

    def test_the_use_of_one_being_erased_is_not_noted(self):
        """D12"""
        with bench.world() as w:
            self.with_a_hidden_one(w)
            with patch.object(bench.MindStore, "erase", side_effect=OSError("busy")):
                self.assertEqual(w.bridge.erasure().start("x", [3, 5]).status, "pending")
            self.assertEqual(w.search("question", [1.0, 0.0], 2), [2])
            self.assertEqual(self.noted(w), ([2], {2: 1}))

    def test_all_marks_are_read_once_for_a_search(self):
        """D13: before it. The filter after it only asks about what was found."""
        with bench.world() as w:
            w.remember([(1, "I like my kettle", [1.0, 0.0]), (2, "My knee hurts", [0.6, 0.8])])
            journal = w.bridge.erasure()
            with patch.object(journal, "holds", wraps=journal.holds) as holds:
                self.assertEqual(w.search("question", [1.0, 0.0], 8), [1, 2])
            self.assertEqual([call.args for call in holds.call_args_list], [(), ([1, 2],)])

    def test_a_journal_that_cannot_be_read(self):
        """D10: then nothing is used, and nothing is noted as used."""
        with bench.world() as w:
            w.remember([(1, "I like my kettle", [1.0, 0.0])])
            with patch.object(w.bridge.erasure(), "holds", side_effect=JournalUnavailable("x")), redirect_stdout(io.StringIO()), \
                    patch.object(retriever, "embed", lambda text: [1.0, 0.0]):
                self.assertEqual(w.bridge.retrieve_for_context("question"), [])
            self.assertEqual(self.written(w.mind)[0], [])


class TrustTest(Base):
    """S09, S15: what can't be right is left out, and another version of MIND searches by itself."""

    def left_to_mind(self, vectors, question=(1.0, 0.0)):
        """Both have to give the same, or fail in the same way."""
        def outcome(search, name):
            path = self.database(name, vectors)
            try:
                with patch.object(retriever, "embed", lambda text: list(question)), redirect_stdout(io.StringIO()):
                    return repr(self.plain(search(path)))
            except Exception as e:
                return type(e)

        theirs = outcome(lambda path: retriever.retrieve(path, "q", top_k=8, check_conflicts=False), "mind")
        with patch.object(retriever, "retrieve", wraps=retriever.retrieve) as asked:
            mine = outcome(lambda path: recall.retrieve(path, "q", top_k=8), "recall")
        self.assertEqual((mine, asked.call_count), (theirs, 1))
        return mine

    def test_vectors_that_make_no_sense(self):
        """S09, S15: that memory isn't found, the others are, and it never counts as a perfect match."""
        for name, wrong in (("no list", '{"a": 1, "b": 2}'), ("not json", "[1.0, 0"), ("too short", "[1.0]"), ("too long", "[1.0, 0.0, 0.0]"),
                            ("not a number", "[NaN, 0.0]"), ("endless", "[Infinity, 0.0]"), ("words", '["1", "0"]'), ("yes", "[true, false]"),
                            ("too large", "[1e300, 0.0]"), ("too large and whole", f"[1{'0' * 400}, 0]"), ("empty", "")):
            with self.subTest(name), tempfile.TemporaryDirectory() as self.folder, redirect_stdout(io.StringIO()):
                path = self.database("a", [[0.6, 0.8], wrong, [0.8, 0.6]])
                for _ in range(2):                                   # also when the others are known already
                    self.assertEqual([m["id"] for m in self.of_recall(path, [1.0, 0.0])], [3, 1])
                self.assertEqual(recall._kept.matrix.shape, (2, 2))
                self.assertEqual({line[1] for line in self.written(path)[0]}, {1, 3})

    def test_a_linked_memory_with_such_a_vector(self):
        """S22: not found by meaning, but it does come along with the one it is linked to, unless it is archived."""
        path = self.database("a", [[1.0, 0.0], "[NaN, 0.0]", "nonsense"], [(1, 2, 0.9), (1, 3, 0.8)])
        self.change(path, "UPDATE memories SET status='ARCHIVED' WHERE id=3")
        with redirect_stdout(io.StringIO()):
            found = self.of_recall(path, [1.0, 0.0])
        self.assertEqual([(m["id"], m["_score"], m.get("_via_association")) for m in found], [(1, 1.0, None), (2, 0.0, True)])

    def test_no_vector_that_can_be_used(self):
        """An error, as before. Finding nothing would look as if there is nothing."""
        path = self.database("a", ["[NaN, 0.0]", "[1.0]"])
        with self.assertRaises(ValueError):
            self.of_recall(path, [1.0, 0.0])

    def test_a_question_that_makes_no_sense(self):
        path = self.database("a", [[0.6, 0.8]])
        for question in ([float("nan"), 0.0], [float("inf"), 0.0], [1.0, 0.0, 0.0], [], (1.0, 0.0)):
            with self.subTest(question), self.assertRaises(ValueError):
                self.of_recall(path, question)

    def test_another_version_of_mind(self):
        """Also: this is the version it was written for. When this fails, MIND's
        search changed: compare them again before changing recall._KNOWN."""
        with patch.object(recall, "_checked", (None, "")):
            recall._check_version(retriever)
        for name in recall._KNOWN:
            with self.subTest(name), tempfile.TemporaryDirectory() as self.folder, \
                    patch.object(recall, "_checked", (None, "")), patch.dict(recall._KNOWN, {name: "another"}):
                self.left_to_mind([[0.6, 0.8]])

    def test_version_gate_normalizes_only_crlf(self):
        original_read = recall.Path.read_bytes

        for newline in (b"\n", b"\r\n"):
            def read(path):
                return original_read(path).replace(b"\r\n", b"\n").replace(b"\n", newline)

            with self.subTest(newline=newline), patch.object(recall, "_checked", (None, "")), \
                    patch.object(recall.Path, "read_bytes", read):
                recall._check_version(retriever)

        def changed(path):
            source = original_read(path).replace(b"\r\n", b"\n")
            return source + b"\n# source modification\n" if path.name == "retriever.py" else source

        with patch.object(recall, "_checked", (None, "")), patch.object(recall.Path, "read_bytes", changed):
            with self.assertRaises(recall.Unsupported):
                recall._check_version(retriever)

    def test_without_numpy(self):
        with patch.dict(sys.modules, {"numpy": None}):
            self.left_to_mind([[0.6, 0.8]])

    def test_an_error_of_the_database_is_passed_on(self):
        path = self.database("a", [[1.0]])
        with patch.object(retriever, "embed", lambda text: [1.0]), patch.object(retriever, "retrieve") as asked, \
                patch.object(retriever, "get_connection", side_effect=OSError("broken")), self.assertRaisesRegex(OSError, "broken"):
            recall.retrieve(path, "q")
        asked.assert_not_called()

    def test_it_says_so_once_and_quotes_nothing(self):
        path, output = self.database("a", ['["my secret", 0]', [1.0, 0.0]]), io.StringIO()
        with patch.object(recall, "_said", set()), redirect_stdout(output):
            for _ in range(3):
                self.assertEqual([m["id"] for m in self.of_recall(path, [1.0, 0.0])], [2])
        self.assertEqual(output.getvalue().count("[recall]"), 1)
        self.assertNotIn("secret", output.getvalue())


class KeptTest(Base):
    def test_the_second_time_nothing_is_decoded(self):
        """S11, S12"""
        chance = random.Random(7)
        path = self.database("a", [direction(chance) for _ in range(50)])
        self.of_recall(path, direction(chance))
        kept = recall._kept
        with patch.object(recall, "_decode", side_effect=AssertionError("decoded again")):
            for _ in range(5):
                self.of_recall(path, direction(chance))
        self.assertIs(recall._kept, kept)
        self.assertEqual(kept.matrix.nbytes, 50 * 384 * 4)

    def test_no_more_than_allowed(self):
        """S18: 20 are kept, the other 43 compared in blocks of 7, with equal ones in several blocks."""
        chance = random.Random(8)
        vectors = [direction(chance, 32) for _ in range(60)]
        vectors += [vectors[5], vectors[30], vectors[30]]
        with patch.object(recall, "KEEP_BYTES", 20 * 32 * 4), patch.object(recall, "BLOCK", 7):
            self.same(vectors, [vectors[30], vectors[5]])
            recall.forget()
            self.folder = tempfile.mkdtemp(dir=self.folder)
            self.same(vectors, [direction(chance, 32) for _ in range(10)])
            self.assertEqual((len(recall._kept.prints), recall._kept.matrix.nbytes), (20, 20 * 32 * 4))
            self.assertIsNone(recall._kept.matrix.base)              # a copy, that doesn't hold on to all of them

    def test_erasing_lets_go_of_them(self):
        with bench.world() as w:
            w.remember([(1, "one", [1.0, 0.0]), (2, "two", [0.6, 0.8])])
            w.search("question", [1.0, 0.0], 8)
            self.assertIsNotNone(recall._kept)
            self.assertIn(w.bridge.erasure().start("x", [1]).status, ("done", "unclean"))
            self.assertIsNone(recall._kept)

    def test_a_running_search_does_not_bring_them_back(self):
        path, decode = self.database("a", [[1.0, 0.0]]), recall._decode

        def erased_meanwhile(*args):
            recall.forget()
            return decode(*args)

        with patch.object(recall, "_decode", erased_meanwhile):
            self.assertEqual(len(self.of_recall(path, [1.0, 0.0])), 1)
        self.assertIsNone(recall._kept)

    def test_the_benchmark_as_it_is_uses_it(self):
        """S12: through the bridge, with the question's vector the benchmark gives, and without a model."""
        with bench.world() as w, patch.object(recall, "_best", wraps=recall._best) as used:
            w.remember([(1, "one", [1.0, 0.0]), (2, "two", [0.6, 0.8])])
            self.assertEqual(w.search("question", [0.0, 1.0], 8), [2, 1])
        self.assertEqual((used.call_count, w.looks), (1, 0))


if __name__ == "__main__":
    unittest.main()
