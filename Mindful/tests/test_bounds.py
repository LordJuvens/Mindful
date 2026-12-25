"""Histories keep their newest rows (core/bounded.py), and what must stay stays.
Throwaway databases and folders, small limits, no model.
Run: python -m pytest tests/test_bounds.py"""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mindful.companion import autonomy, self_model  # noqa: E402
from mindful.core import bounded  # noqa: E402
from mindful.core.state import CompanionState  # noqa: E402
from mindful.skills.base import PracticeResult  # noqa: E402
from mindful.skills.registry import SkillManager  # noqa: E402
from mindful.soma import life as life_mod  # noqa: E402


class BoundsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.db = str(self.folder / "own.db")

    def limit(self, name, rows, where=bounded):
        change = patch.object(where, name, rows)
        change.start()
        self.addCleanup(change.stop)

    def sql(self, text, *values):
        with closing(sqlite3.connect(self.db)) as c, c:
            return c.execute(text, values).fetchall()

    def test_only_the_oldest_that_count(self):
        self.sql("CREATE TABLE t (id INTEGER PRIMARY KEY, keep INTEGER)")
        for number in range(1, 9):
            self.sql("INSERT INTO t VALUES (?,?)", number, number in (1, 4))
        for rows, left in ((6, [1, 2, 3, 4, 5, 6, 7, 8]), (2, [1, 4, 7, 8]), (2, [1, 4, 7, 8])):
            with closing(sqlite3.connect(self.db)) as c, c:
                bounded.keep_newest(c, "t", rows, "keep=0")
            self.assertEqual([r[0] for r in self.sql("SELECT id FROM t ORDER BY id")], left)

    def test_its_self_description(self):
        self.limit("REVISIONS", 6)
        own = self_model.SelfModel(self.db)
        for number in range(10):
            own.apply_revision({"identity": f"I am calm {number}.", "voice": f"plain {number}"})
        self.assertEqual([r["revision"] for r in own.revisions()], [10, 10, 9, 9, 8, 8])
        self.assertEqual(own.for_review(), {"revision": 10, "fields": ["identity", "voice"]})
        self.assertTrue(own.decide(10, keep=False))                 # still possible for all of its parts
        self.assertEqual((own.get()["identity"], own.get()["voice"]),
                         (self_model.SEED_MODEL["identity"], self_model.SEED_MODEL["voice"]))
        self.assertEqual([r["revision"] for r in own.revisions()], [11, 11, 10, 10, 9, 9])
        with closing(sqlite3.connect(self.db)) as c, c:             # as an erasure does
            self_model.start_over_within(c, ["identity", "voice"])
        self.assertEqual([r["revision"] for r in own.revisions()], [12, 12, 11, 11, 10, 10])

    def test_one_revision_always_fits(self):
        """Its owner decides about the parts that the log names."""
        self.assertGreaterEqual(bounded.REVISIONS, len(self_model.SelfModel._COLUMNS))

    def test_its_settings(self):
        self.limit("TUNINGS", 3)
        engine = autonomy.AutonomyEngine(self.db)
        low, high, _ = autonomy.SELF_TUNE_BOUNDS["curiosity_threshold"]
        for number in range(8):
            engine._set_param("curiosity_threshold", high if number % 2 else low, f"reason {number}")
        self.assertEqual([r["rationale"] for r in engine.tuning_log()], ["reason 7", "reason 6", "reason 5"])
        self.assertEqual(engine.get_param("curiosity_threshold"), high)

    def test_the_list_of_proposals_and_not_the_files(self):
        self.limit("PROPOSALS", 3)
        self.limit("PROPOSALS_DIR", str(self.folder / "proposals"), autonomy)
        engine = autonomy.AutonomyEngine(self.db)
        for number in range(5):
            self.assertIsNotNone(engine.write_proposal(f"Idea {number}", "Speak a little slower."))
        self.assertEqual([p["title"] for p in engine.list_proposals()], ["Idea 4", "Idea 3", "Idea 2"])
        self.assertEqual(len(list((self.folder / "proposals").glob("*.md"))), 5)

    def test_no_new_proposal_while_many_are_waiting(self):
        self.limit("WAITING", 2)
        place = self.folder / "proposals"
        self.limit("PROPOSALS_DIR", str(place), autonomy)
        engine, reply = autonomy.AutonomyEngine(self.db), MagicMock()
        reply.json.return_value = {"response": '{"propose": false}'}
        with patch.object(autonomy, "llm_post", return_value=reply) as model:
            autonomy.draft_proposals_during_sleep(engine, MagicMock(), MagicMock())
            self.assertEqual(model.call_count, 1)                   # also when there is no folder yet
            place.mkdir()
            for name in ("one.md", "two.md"):
                (place / name).write_text("x")
            self.assertEqual(autonomy.draft_proposals_during_sleep(engine, MagicMock(), MagicMock()), [])
            self.assertEqual(model.call_count, 1)
            (place / "one.md").unlink()                             # the owner has read it
            autonomy.draft_proposals_during_sleep(engine, MagicMock(), MagicMock())
            self.assertEqual(model.call_count, 2)

    def test_practice_and_not_what_can_be_put_back(self):
        self.limit("PRACTICES", 3)
        manager = SkillManager(MagicMock(), db_path=self.db)
        manager.stage_allows = lambda key: True
        skill = manager._registry["wander"] = MagicMock(needs_permission=False)
        skill.practice.return_value = PracticeResult(ok=True, detail="moved", real=True, undo_token={"from": 1})
        manager.practice("wander")
        skill.practice.return_value = PracticeResult(ok=True, detail="walked", real=False)
        for _ in range(6):
            manager.practice("wander")
        self.assertEqual([r[0] for r in self.sql("SELECT detail FROM skill_log ORDER BY id")], ["moved"] + ["walked"] * 3)
        skill.undo.return_value = True
        self.assertEqual(manager.undo_all_real(), 1)
        manager.practice("wander")                                  # put back, so now it counts and is the oldest
        self.assertEqual([r[0] for r in self.sql("SELECT detail FROM skill_log")], ["walked"] * 3)
        self.assertEqual(manager._row("wander")["practice_count"], 8)

    def test_sessions(self):
        self.limit("SESSIONS", 3)
        state = CompanionState(self.db)
        for _ in range(5):
            state.increment_session()
        self.assertEqual((len(self.sql("SELECT id FROM session_log")), state.get()["session_count"]), (3, 5))
        state.close_session()
        self.assertIsNotNone(self.sql("SELECT end_time FROM session_log ORDER BY id DESC LIMIT 1")[0][0])

    def test_the_diary_of_its_body(self):
        self.limit("MILESTONES", 3, life_mod)
        life = life_mod.Life(self.db)
        life.record("birth", "born", 1.0, 0.8, 1)
        life.record("nap", "light", 0.2, 0.1, 2)
        for t in range(3, 9):
            life.record("crash", f"heavy {t}", 0.9, -0.5, t)
        self.assertEqual([e["text"] for e in life.recent(20)], ["heavy 8", "heavy 7", "heavy 6", "light", "born"])


if __name__ == "__main__":
    unittest.main()
