"""How the chapters after adolescence are kept. Only made-up companions in temporary
folders, on made-up days. Run: python -m pytest tests/test_progression_store.py"""
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import fresh_start  # noqa: E402
from mindful.core import growth, progression as p, progression_store as store, state as state_mod  # noqa: E402
from mindful.core.state import CompanionState  # noqa: E402
from mindful.memory import corrections, erasure, reflection_progress  # noqa: E402

START = date(2027, 1, 1)
ADOLESCENT = growth.STAGES[3].min_xp_total


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.today, self.saves = Path(folder.name), START, 0
        # Also when the companion began (created_at), or its age would depend on the real day.
        for clock in (patch.object(store, "utc_today", lambda: self.today),
                      patch.object(state_mod, "_now_iso", lambda: f"{self.today}T12:00:00+00:00")):
            clock.start()
            self.addCleanup(clock.stop)
        self.new_save()

    def new_save(self):
        self.saves, self.today = self.saves + 1, START
        self.db = str(self.folder / f"{self.saves}.db")

    def sql(self, text, *values):
        with closing(sqlite3.connect(self.db)) as c, c:
            return c.execute(text, values).fetchall()

    def row(self):
        return self.sql(f"SELECT * FROM {store.TABLE}")

    def old_save(self, xp=0, created="2024-05-01T12:00:00+00:00"):
        """As it was before the chapters, with only the first columns and the XP."""
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute(state_mod._CREATE_COMPANION_STATE)
            c.execute("ALTER TABLE companion_state ADD COLUMN xp_total INTEGER DEFAULT 0")
            c.execute("INSERT INTO companion_state (id, species, name, is_hatched, session_count, created_at, xp_total) "
                      "VALUES (1, 'owl', 'Robin', 1, 900, ?, ?)", (created, xp))
        return CompanionState(self.db)

    def grown(self):
        """An adolescent that began today."""
        state = CompanionState(self.db)
        state.add_xp(ADOLESCENT)
        return state

    def complete(self, state, kind=p.Kind.CONVERSATION, generation=None, day=None):
        return state.record_completion(p.Completion(
            generation or state.progression().generation, day or self.today, kind, p.Outcome.COMPLETE))

    def main(self, shown):
        return {key: value for key, value in shown.items() if key not in ("track", "next", "milestones")}

    def apprentice(self):
        state = self.grown()
        for day in (*range(11), 30):
            self.today = START + timedelta(days=day)
            result = self.complete(state)
        self.assertEqual((result.chapters_gained, result.eligible_gained), (("apprentice_v1",), ("chronicle_v1",)))
        return state


class SaveTest(Base):
    def test_an_old_save_keeps_everything_and_has_earned_nothing(self):
        for stage in growth.STAGES:
            with self.subTest(stage=stage.key):
                self.new_save()
                state = self.old_save(stage.min_xp_total)
                kept = state.get()
                self.assertEqual((kept["species"], kept["name"], kept["stage"], kept["session_count"]), ("owl", "Robin", stage.key, 900))
                now = state.progression()
                self.assertEqual((now.legacy_index, now.origin, now.last_day), (stage.index, date(2024, 5, 1), START))
                self.assertEqual((now.meaningful_days, now.chapter, now.eligible), (0, None, ()))
                shown = state.growth_snapshot()
                self.assertEqual(self.main(shown["progression"]), {
                    "available": True, "version": 1, "title": stage.label, "chapter": None, "chapter_label": None,
                    "meaningful_days": 0, "eligible": [], "started": stage.index >= 3})
                self.assertFalse(any(c["reached"] for c in shown["progression"]["track"]))
                self.assertFalse(any(m["earned"] for m in shown["progression"]["milestones"]))
                for key, value in growth.growth_snapshot(stage.min_xp_total, state.level).items():
                    self.assertEqual(shown[key], value)

    def test_a_beginning_that_cannot_be_right_counts_from_today(self):
        for created in ("nonsense", "2031-01-01T00:00:00+00:00"):
            with self.subTest(created=created):
                self.new_save()
                self.assertEqual(self.old_save(created=created).progression().origin, START)

    def test_a_restart_changes_nothing(self):
        before = self.apprentice().progression()
        row = self.row()
        for _ in range(2):
            self.assertEqual(CompanionState(self.db).progression(), before)
        self.assertEqual(self.row(), row)

    def test_xp_alone_earns_nothing(self):
        state = CompanionState(self.db)
        state.add_xp(growth.STAGES[5].min_xp_total)
        self.today += timedelta(days=4000)
        for state in (state, CompanionState(self.db)):
            shown = state.growth_snapshot()["progression"]
            self.assertEqual((shown["title"], shown["chapter"], shown["eligible"]), ("Elder", None, []))
        self.assertEqual(self.sql(f"SELECT legacy_index FROM {store.TABLE}"), [(5,)])
        state._update(xp_total=0)                   # a stage once reached is not lost here
        self.assertEqual(CompanionState(self.db).progression().legacy_index, 5)

    def test_showing_it_writes_nothing_and_gives_no_token_away(self):
        state = self.grown()
        row = self.row()
        self.assertNotIn(state.progression().generation, json.dumps(state.growth_snapshot()))
        self.assertEqual(self.row(), row)


class CompletionTest(Base):
    def test_what_is_earned_lasts_and_unlocks_nothing_else(self):
        state = self.grown()
        before = state.growth_snapshot()
        state = self.apprentice()
        after = CompanionState(self.db).growth_snapshot()
        self.assertEqual(self.main(after["progression"]), {
            "available": True, "version": 1, "title": "Apprentice", "chapter": "apprentice_v1", "chapter_label": "Apprentice",
            "meaningful_days": 12, "eligible": ["chronicle_v1"], "started": True})
        self.assertEqual([c["id"] for c in after["progression"]["track"] if c["reached"]], ["apprentice_v1"])
        self.assertEqual([m["id"] for m in after["progression"]["milestones"] if m["earned"]], ["chronicle_v1"])
        self.assertEqual(after["progression"]["next"], {
            "id": "adept_v1", "label": "Adept", "age_days": {"have": 30, "need": 90}, "meaningful_days": {"have": 12, "need": 30},
            "kinds": {"have": 1, "need": 2}, "talked": True, "possible": True})
        for key in ("stage", "capabilities", "skills"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='skills'"), [])

    def test_refused_completions_leave_the_row_alone(self):
        state = self.grown()
        self.assertTrue(self.complete(state).accepted)
        row = self.row()
        again = CompanionState(self.db)
        self.assertEqual(self.complete(again).reason, "duplicate_category_day")
        self.assertEqual(self.complete(again, p.Kind.PREFERENCE, generation="ab" * 16).reason, "wrong_generation")
        self.assertEqual(self.complete(again, p.Kind.PREFERENCE, day=START - timedelta(days=1)).reason, "not_current_day")
        self.today -= timedelta(days=1)
        self.assertEqual(self.complete(again, p.Kind.PREFERENCE).reason, "clock_rollback")
        self.assertEqual(self.row(), row)

    def test_the_same_completion_twice_at_once(self):
        """Two objects, so without a lock in common."""
        self.grown()
        both, results = threading.Barrier(2, timeout=10), []
        states = [CompanionState(self.db) for _ in range(2)]
        event = p.Completion(states[0].progression().generation, self.today, p.Kind.CONVERSATION, p.Outcome.COMPLETE)

        def run(state):
            both.wait()
            results.append(state.record_completion(event).accepted)

        threads = [threading.Thread(target=run, args=(s,), daemon=True) for s in states]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(states[0].progression().meaningful_days, 1)

    def broken_off(self):
        """It stops right after the row was written, before the commit."""
        real = store._save

        def save(*args):
            real(*args)
            raise sqlite3.OperationalError("power cut")
        return patch.object(store, "_save", save)

    def test_a_completion_that_breaks_off_did_not_happen(self):
        state = self.grown()
        row = self.row()
        with self.broken_off(), self.assertRaises(sqlite3.OperationalError):
            self.complete(state)
        self.assertEqual(self.row(), row)
        self.assertTrue(self.complete(state).accepted)

    def test_a_first_start_that_breaks_off_is_done_again(self):
        with self.broken_off():
            state = CompanionState(self.db)
        self.assertFalse(state.growth_snapshot()["progression"]["available"])
        self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name=?", store.TABLE), [])
        self.assertIsNotNone(CompanionState(self.db).progression())


class DamageTest(Base):
    def refuses(self):
        """It starts, shows nothing, counts nothing, and leaves the table as it is."""
        rows = self.row()
        state = CompanionState(self.db)
        self.assertEqual(state.stage, "adolescent")
        self.assertIsNone(state.progression())
        shown = state.growth_snapshot()["progression"]
        self.assertEqual((shown["available"], shown["chapter"], shown["eligible"]), (False, None, []))
        with self.assertRaises(store.Unavailable):
            self.complete(state, generation="ab" * 16)
        with self.assertRaises(store.Unavailable):
            state.forget_progression_evidence()
        self.assertEqual(self.row(), rows)

    def test_values_that_cannot_be_right(self):
        for column, value in (("version", 2), ("generation", "x"), ("companion", "another"), ("origin", "20270101"),
                              ("last_day", "2020-01-01"), ("last_day", "soon"), ("legacy_index", 9), ("legacy_index", "many"),
                              ("meaningful_days", 5), ("day_bits", 64), ("day_bits", 1), ("chapter", "made_up"),
                              ("category_days", "[0, 0, 0, 0, 0, 0]"), ("category_days", "[0,0,0,0,0]"),
                              ("category_days", "[true,0,0,0,0,0]"), ("category_days", "[" * 150), ("category_days", "x" * 5000),
                              ("eligible", '["legacy_export_v1"]'), ("eligible", '["real_desktop_access"]'), ("eligible", "{}")):
            with self.subTest(column=column, value=value[:20] if isinstance(value, str) else value):
                self.new_save()
                self.grown()
                self.sql(f"UPDATE {store.TABLE} SET {column}=?", value)
                self.refuses()

    def test_a_table_of_another_shape(self):
        self.grown()
        self.sql(f"ALTER TABLE {store.TABLE} ADD COLUMN extra TEXT")
        self.refuses()

    def remake(self, old, new, *changes):
        """The same row in a table that was made a little differently."""
        self.new_save()
        self.grown()
        (row,) = self.row()
        self.assertIn(old, store._CREATE)
        self.sql(f"DROP TABLE {store.TABLE}")
        self.sql(store._CREATE.replace(old, new))
        for change in ({}, *changes):
            values = {**dict(zip(store.COLUMNS, row)), **change}
            self.sql(f"INSERT INTO {store.TABLE} VALUES ({','.join('?' * len(row))})", *values.values())

    def test_a_table_without_our_constraints(self):
        for old, new, *changes in ((" PRIMARY KEY CHECK (id = 1)", ""), ("version         INTEGER NOT NULL", "version INTEGER"),
                                   ("origin          TEXT", "origin BLOB"), (" PRIMARY KEY CHECK (id = 1)", "", {}),
                                   (" CHECK (id = 1)", "", {"id": 2})):
            with self.subTest(old=old, rows=1 + len(changes)):
                self.remake(old, new, *changes)
                self.refuses()

    def test_one_row_with_another_number(self):
        self.remake(" CHECK (id = 1)", "")
        self.sql(f"UPDATE {store.TABLE} SET id=2")
        self.refuses()


class ErasureTest(Base):
    def test_pending_evidence_goes_and_what_was_earned_stays(self):
        state = self.apprentice()
        before = state.progression()
        state.forget_progression_evidence()
        after = CompanionState(self.db).progression()
        self.assertEqual(after, p.forget_experience(before, today=self.today))
        self.assertEqual((after.chapter, after.eligible, after.meaningful_days), ("apprentice_v1", ("chronicle_v1",), 0))
        self.assertFalse(self.complete(state, p.Kind.PREFERENCE).accepted)
        self.today += timedelta(days=1)
        self.assertTrue(self.complete(state).accepted)

    def test_also_when_the_clock_was_set_back(self):
        state = self.apprentice()
        last = self.today
        self.today -= timedelta(days=20)
        state.forget_progression_evidence()
        self.assertEqual((state.progression().meaningful_days, state.progression().last_day), (0, last))

    def wipe(self, keep):
        fresh_start.wipe(Path(self.db), keep)

    def test_damaged_chapters_stop_option_1_before_anything_is_erased(self):
        for column, value in (("version", 2), ("eligible", '["real_desktop_access"]')):
            with self.subTest(column=column):
                self.new_save()
                self.apprentice()
                self.sql("INSERT INTO session_log (start_time) VALUES ('then')")
                self.sql(f"UPDATE {store.TABLE} SET {column}=?", value)
                rows, answers = self.row(), iter(("1", "ERASE"))
                own, mind, log = Path(self.db), self.folder / "mind.db", self.folder / "suggestions.log"
                there = ((1,), (1,), (None,))
                with patch.object(fresh_start, "locate", return_value=(own, mind, log, 1)), \
                        patch.object(fresh_start, "running", return_value=False), \
                        patch.object(fresh_start, "_preflight", return_value=there), \
                        patch.object(fresh_start, "wipe") as wipe, patch("builtins.input", lambda _: next(answers)), \
                        contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(fresh_start.main(), 1)
                wipe.assert_not_called()                                    # not even MIND's database
                self.assertIn("Nothing was changed", said.getvalue())
                with self.assertRaises(ValueError):                         # and the last step checks again
                    self.wipe(fresh_start.PERMISSIONS | fresh_start.COMPANION)
                self.assertEqual(self.row(), rows)
                self.assertEqual(self.sql("SELECT start_time FROM session_log"), [("then",)])
                self.wipe(fresh_start.PERMISSIONS)                          # a new egg needs none of it
                self.assertEqual(CompanionState(self.db).progression().eligible, ())

    def test_forgetting_everything_but_keeping_the_companion(self):
        before = self.apprentice().progression()
        self.today += timedelta(days=1)
        self.wipe(fresh_start.PERMISSIONS | fresh_start.COMPANION)
        self.assertEqual(CompanionState(self.db).progression(), p.forget_experience(before, today=self.today))

    def test_a_new_egg_starts_from_nothing(self):
        old = self.apprentice().progression()
        self.wipe(fresh_start.PERMISSIONS)
        self.assertEqual(self.row(), [])
        egg = CompanionState(self.db)
        new = egg.progression()
        self.assertNotEqual(new.generation, old.generation)
        self.assertEqual((new.legacy_index, new.meaningful_days, new.chapter, new.eligible), (0, 0, None, ()))
        egg.add_xp(ADOLESCENT)
        self.assertEqual(self.complete(egg, generation=old.generation).reason, "wrong_generation")

    def test_a_row_left_behind_does_not_become_the_new_eggs(self):
        self.apprentice()
        self.sql("DELETE FROM companion_state")
        egg = CompanionState(self.db)
        self.assertIsNone(egg.progression())
        self.assertEqual(egg.stage, "embryo")

    def test_the_reset_tool_knows_exactly_this_table(self):
        self.assertEqual(fresh_start._EXACT["own"][store.TABLE], store.COLUMNS)
        self.grown()
        with closing(sqlite3.connect(self.db)) as c:
            fresh_start._verify_schema(c, "own")
            c.execute(f"ALTER TABLE {store.TABLE} ADD COLUMN extra TEXT")
            with self.assertRaises(ValueError):
                fresh_start._verify_schema(c, "own")
            c.execute(f"DROP TABLE {store.TABLE}")          # an older save
            fresh_start._verify_schema(c, "own")

    def test_the_reset_tool_knows_the_erasure_journal_and_the_reflection_note(self):
        """Made by the real code, so that a changed column is noticed here."""
        self.apprentice()
        book = corrections.Corrections(self.db)
        mind = MagicMock(identity=lambda: "one", look=lambda ids: ("one", {}))
        erasure.Erasure(book, mind, self.db)
        point = reflection_progress.Point("one", 1, "then")
        with patch.object(reflection_progress.ReflectionProgress, "_is_there", return_value=True):
            reflection_progress.ReflectionProgress(self.db, "unused").save(point, lambda: True)
        self.sql("INSERT INTO erasure_operations (id, store, started_at) VALUES ('operation-1', 'one', 1)")
        self.sql("INSERT INTO erasure_memories (operation, memory_id, stamp) VALUES ('operation-1', 1, 'then')")
        self.sql("INSERT INTO erased_marks (memory_id, mark) VALUES (2, 'x')")
        tables = ("erasure_operations", "erasure_memories", "erased_marks", "reflection_progress")
        with closing(sqlite3.connect(self.db)) as c:
            fresh_start._verify_schema(c, "own")
        self.wipe(fresh_start.PERMISSIONS | fresh_start.COMPANION)
        for table in tables:
            self.assertEqual(self.sql(f"SELECT * FROM {table}"), [], table)
        self.assertEqual(CompanionState(self.db).progression().chapter, "apprentice_v1")
        with closing(sqlite3.connect(self.db, isolation_level=None)) as c:
            for change in ("ALTER TABLE {} ADD COLUMN extra TEXT", "DROP TABLE {}"):
                for table in tables:
                    if change.startswith("DROP") and table == "reflection_progress":
                        continue                        # made at the first reflection, so it may be missing
                    with self.subTest(change=change, table=table):
                        c.execute("BEGIN")
                        c.execute(change.format(table))
                        with self.assertRaises(ValueError):
                            fresh_start._verify_schema(c, "own")
                        c.execute("ROLLBACK")
            fresh_start._verify_schema(c, "own")


if __name__ == "__main__":
    unittest.main()
