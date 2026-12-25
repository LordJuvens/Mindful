"""What Mindful made of memories, when those are erased for good: through the endpoints,
with throwaway databases and made-up times. No model.
Run: python -m pytest tests/test_derived.py"""
import json
import queue
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import test_progression_flow as flow  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from mindful.api import app as api  # noqa: E402
from mindful.companion import autonomy, planning, self_model  # noqa: E402
from mindful.core import config  # noqa: E402
from mindful.memory import derived, embedding_service  # noqa: E402
from mindful.memory.erasure import MindStore  # noqa: E402
from mindful.soma import being  # noqa: E402
from mindful.soma.being import Being  # noqa: E402
from mindful.soma.life import Life  # noqa: E402

WRONG = flow.WRONG                                  # My cat is called Max
SEED = self_model.SEED_MODEL
OTHER_WORDS = "I live with someone and their feline."


class Base(flow.Base):
    def setUp(self):
        super().setUp()
        self.own = self_model.SelfModel(self.own_db)
        self.life = Life(self.own_db)

    def memory(self, text=WRONG, day="2026-06-10"):
        number = self.remember(text)[0]
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("UPDATE memories SET created_at=? WHERE id=?", (f"{day}T12:00:00+00:00", number))
        return number

    def revise(self, day, **parts):
        self.own.apply_revision(parts, "because of the feline")
        self.sql("UPDATE self_model_revisions SET created_at=? WHERE revision=(SELECT revision FROM self_model)", f"{day}T12:00:00+00:00")

    def show(self, wrong=WRONG):
        """(the correction, what the owner is shown)"""
        made = json.loads(api.add_correction(api.CorrectionRequest(wrong=wrong)).body)["id"]
        return made, json.loads(api.correction_matches(made).body)

    def erase(self, made, shown, **more):
        request = {"ids": [m["id"] for m in shown["memories"]], "description": shown["description"], **more}
        return json.loads(api.erase_corrected(made, api.EraseRequest(**request)).body)

    def everything(self):
        """All of Mindful's own database that is about its description and diary"""
        return [self.sql(f"SELECT * FROM {table}") for table in ("self_model", "self_model_revisions", "soma_life", "soma_meta")]


class DescriptionTest(Base):
    def test_all_that_it_wrote_itself_starts_over(self):
        """Also in other words, and what seems to be older: the clock was set back, or it is a backup."""
        self.revise("2020-01-01", voice="dry")
        self.revise("2026-06-11", identity=OTHER_WORDS, goals=["feed the feline"])
        self.memory()
        made, shown = self.show()
        self.assertEqual(shown["description"], ["identity", "goals", "voice"])
        self.assertEqual(self.own.get()["identity"], OTHER_WORDS)           # looking changes nothing
        self.assertEqual(self.erase(made, shown)["status"], "done")
        now = self.own.get()
        self.assertEqual({k: now[k] for k in SEED}, SEED)
        self.assertEqual(now["revision"], 3)
        self.assertIsNone(self.own.for_review())
        for file in Path(self.own_db).parent.glob("own.db*"):
            self.assertNotIn(b"feline", file.read_bytes(), file.name)

    def test_who_was_not_told_is_asked_to_look(self):
        self.revise("2026-06-11", identity=OTHER_WORDS)
        self.memory()
        made, shown = self.show()
        for told in (None, [], ["voice"]):
            with self.subTest(told=told), self.assertRaises(HTTPException) as caught:
                self.erase(made, shown, description=told)
            self.assertEqual(caught.exception.status_code, 409)
        self.assertIn(WRONG, self.status())
        self.assertEqual(self.own.get()["identity"], OTHER_WORDS)

    def test_a_note_without_memories_takes_only_its_words(self):
        self.revise("2026-06-01", curiosities=["why Max the cat hides"], voice="dry")
        made, shown = self.show()                                           # nothing stored about it
        self.assertEqual((shown["memories"], shown["description"]), ([], ["curiosities"]))
        self.erase(made, shown)
        self.assertEqual((self.own.get()["curiosities"], self.own.get()["voice"]), (SEED["curiosities"], "dry"))

    def test_name_rank_and_choices_stay(self):
        self.apprentice()
        self.sql("UPDATE companion_state SET name='Pip', species='fennec'")
        api.set_style(api.StyleRequest(subject="tone", value="plain"))
        self.revise("2026-06-11", identity=OTHER_WORDS)
        self.memory()
        self.erase(*self.show())
        self.assertEqual(self.sql("SELECT name, species FROM companion_state"), [("Pip", "fennec")])
        self.assertEqual(self.state.progression().chapter, "apprentice_v1")
        self.assertEqual({s["id"]: s["value"] for s in json.loads(api.get_style().body)["subjects"]}["tone"], "plain")

    def test_more_than_the_owner_was_shown(self):
        """It revised itself between looking and confirming."""
        self.memory()
        made, shown = self.show()
        self.assertEqual(shown["description"], [])
        self.revise("2026-06-11", identity=OTHER_WORDS)
        before = self.everything()
        with self.assertRaises(HTTPException) as caught:
            self.erase(made, shown)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual((self.everything(), self.sql("SELECT * FROM erasure_operations")), (before, []))
        self.assertIn(WRONG, self.status())
        shown = json.loads(api.correction_matches(made).body)
        self.assertEqual(self.erase(made, shown)["status"], "done")

    def test_a_crash_leaves_all_of_it(self):
        self.revise("2026-06-11", identity=OTHER_WORDS)
        self.life.record("crash", "Max and the cat program stopped.", 0.9, -0.5)
        self.memory()
        made, shown = self.show()
        before = self.everything()
        for step in ("forget_words_within", "start_over_within"):
            with self.subTest(step=step), patch.object(self_model, step, side_effect=sqlite3.OperationalError("power cut")):
                with self.assertRaises(HTTPException):
                    self.erase(made, shown)
                self.assertEqual((self.everything(), self.sql("SELECT * FROM erasure_operations")), (before, []))
        self.assertIn(WRONG, self.status())

    def test_finishing_it_later_voids_nothing_new(self):
        self.revise("2026-06-11", identity=OTHER_WORDS)
        self.memory()
        made, shown = self.show()
        with patch.object(MindStore, "erase", side_effect=OSError("in use")):
            self.assertEqual(self.erase(made, shown, operation="operation-1")["status"], "pending")
        self.assertEqual(self.own.get()["identity"], SEED["identity"])      # already, before anything is deleted
        self.revise("2026-06-12", identity="I am calm.")
        self.assertEqual(self.erase(made, shown, operation="operation-1")["status"], "done")
        self.assertEqual(self.erase(made, shown, operation="operation-1")["status"], "done")
        self.assertEqual(self.own.get()["identity"], "I am calm.")

    def test_a_revision_that_began_before_it_is_dropped(self):
        self.memory()
        made, shown = self.show()

        def answer(url, **kwargs):
            self.erase(made, shown)
            reply = MagicMock()
            reply.json.return_value = {"response": json.dumps({"identity": OTHER_WORDS})}
            return reply

        with patch.object(self_model, "llm_post", side_effect=answer):
            self.assertIsNone(self_model.revise_during_sleep(self.own, MagicMock(), self.bridge))
        self.assertEqual(self.own.get()["identity"], SEED["identity"])

    def test_its_reason_becomes_no_memory(self):
        reply = MagicMock()
        reply.json.return_value = {"response": json.dumps({"voice": "calm", "rationale": "the feline is asleep"})}
        with patch.object(self_model, "llm_post", return_value=reply):
            self_model.revise_during_sleep(self.own, MagicMock(), self.bridge)
        self.assertEqual(list(self.status()), [embedding_service.note("During sleep I revised my sense of self (voice).")])

    def test_without_a_correction_the_file_is_cleaned_too(self):
        """As for memories that came back with a backup."""
        self.revise("2026-06-11", identity=OTHER_WORDS)
        self.assertEqual(self.bridge.erasure().start("operation-1", [self.memory()]).status, "done")
        self.assertEqual(self.own.get()["identity"], SEED["identity"])
        for file in Path(self.own_db).parent.glob("own.db*"):
            self.assertNotIn(b"feline", file.read_bytes(), file.name)

    def test_a_database_without_any_of_it(self):
        with closing(sqlite3.connect(":memory:")) as c:
            c.row_factory = sqlite3.Row
            derived.void_within(c, {1: "2026-06-10"}, None, [])


class AroundItTest(Base):
    def test_the_diary_and_the_dream(self):
        self.life.record("crash", "The program Max Cat stopped.", 0.9, -0.5)
        self.life.record("crash", "Another program stopped.", 0.9, -0.5)
        self.life.put("dream", {"t": 1, "text": "A cat, and Max is weather."})
        self.memory()
        made, shown = self.show()
        self.assertEqual(shown["diary"], 2)
        self.erase(made, shown)
        self.assertEqual([e["text"] for e in self.life.recent()], ["Another program stopped."])
        self.assertIsNone(self.life.get("dream"))

    def body(self):
        found = Being(self.own_db, events=queue.Queue(), senses=MagicMock(), look=lambda: ("editor", 0), quiet=lambda: False)
        self.swap(being, "_instance", found)
        return found

    def test_a_dream_in_other_words_goes_with_its_entry(self):
        self.life.record("crash", "The program Max Cat stopped.", 0.9, -0.5)
        self.life.record("dream", "A soft animal falls silent.", 0.3, 0.0)
        self.life.put("dream", {"t": 1, "text": "A soft animal falls silent."})
        self.memory()
        made, shown = self.show()
        self.assertEqual(shown["diary"], 3)
        self.erase(made, shown)
        self.assertEqual((self.life.recent(dreams=True), self.life.get("dream")), ([], None))

    def test_a_dream_that_began_before_it_is_dropped(self):
        body = self.body()
        body.life.record("crash", "The program Max Cat stopped.", 0.9, -0.5)
        self.memory()
        made, shown = self.show()

        def dream(seeds, feeling):
            self.assertIn("Max Cat", str(seeds))
            self.erase(made, shown)
            return "A soft animal falls silent."

        with patch.object(Being, "_dream", side_effect=dream):
            self.assertEqual(body.sleep(), "")
        self.assertEqual((self.life.recent(dreams=True), self.life.get("dream"), body.snapshot()["moments"]), ([], None, []))
        body.life.record("crash", "Another program stopped.", 0.9, -0.5)
        with patch.object(Being, "_dream", return_value="I am a river."):
            self.assertEqual(body.sleep(), "I am a river.")                 # the next one is kept
        self.assertEqual(self.life.get("dream")["text"], "I am a river.")

    def test_dreaming_waits_for_an_erasure_that_is_halfway(self):
        """It has said so already, but the diary still has everything until the commit."""
        for end, left in (("COMMIT", []), ("ROLLBACK", ["The program Max Cat stopped."])):
            with self.subTest(end=end), closing(sqlite3.connect(self.own_db, isolation_level=None)) as c:
                self.life.record("crash", "The program Max Cat stopped.", 0.9, -0.5)
                erased, found = [0], []
                c.execute("BEGIN IMMEDIATE")
                erased[0] = 1
                thread = threading.Thread(target=lambda: found.append(self.life.for_dreaming(0, lambda: erased[0])), daemon=True)
                thread.start()
                thread.join(0.3)
                self.assertEqual(found, [])
                c.execute("DELETE FROM soma_life")
                c.execute(end)
                thread.join(15)
                self.assertEqual([(said, [s["text"] for s in seeds]) for said, seeds in found], [(1, left)])

    def test_an_erasure_that_fails_at_the_end_costs_one_dream(self):
        body, real = self.body(), derived.void_within
        body.life.record("crash", "The program Max Cat stopped.", 0.9, -0.5)
        self.memory()
        made, shown = self.show()

        def fails(*args):
            real(*args)
            raise sqlite3.OperationalError("power cut")

        def dream(seeds, feeling):
            with patch.object(derived, "void_within", fails), self.assertRaises(HTTPException):
                self.erase(made, shown)
            return "A soft animal falls silent."

        with patch.object(Being, "_dream", side_effect=dream):
            self.assertEqual(body.sleep(), "")
        self.assertEqual([e["text"] for e in self.life.recent(dreams=True)], ["The program Max Cat stopped."])
        self.assertIn(WRONG, self.status())
        with patch.object(Being, "_dream", return_value="I am a river."):
            self.assertEqual(body.sleep(), "I am a river.")

    def test_what_the_body_has_at_hand_goes_without_waiting_for_it(self):
        body = self.body()
        body._moment("flinch", 0.8, "Max Cat stopped.", body._clock())
        body.affect.because = "Max Cat stopped"
        body._events.put({"type": "OBSERVE", "content": "Ow. Max Cat stopped.", "source": "body"})
        body._events.put({"type": "TRANSCRIPTION", "content": "hello"})
        self.memory()
        made, shown = self.show()
        held, go = threading.Event(), threading.Event()

        def busy():
            with body._lock:
                held.set()
                go.wait(20)

        thread = threading.Thread(target=busy, daemon=True)
        thread.start()
        self.assertTrue(held.wait(5))
        try:
            self.assertEqual(self.erase(made, shown)["status"], "done")     # would hang here otherwise
        finally:
            go.set()
            thread.join(5)
        self.assertEqual([e["type"] for e in body._events.queue], ["TRANSCRIPTION"])
        shown = body.snapshot()
        self.assertEqual((shown["moments"], shown["because"]), ([], ""))
        self.assertNotIn("Max", str(body.affect._after))

    def test_the_last_screens_go_too(self):
        loop = MagicMock(screen_buffer=["Max the cat on a photo"])
        self.swap(api, "_perception_loop", loop)
        self.memory()
        self.erase(*self.show())
        self.assertEqual(loop.screen_buffer, [])

    def test_projects_and_proposals_are_told_and_stay(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.swap(config, "PROPOSALS_DIR", folder.name)
        self.swap(autonomy, "PROPOSALS_DIR", folder.name)
        engine = autonomy.AutonomyEngine(self.own_db)
        engine.write_proposal("Be quieter", "Ask about the cat Max less often.")
        engine.write_proposal("Speak slower", "In the evening.")
        planning.get().add("A house for my cat", ["Ask how big Max is", "Build it"], self.today)
        self.memory()
        made, shown = self.show()
        self.assertEqual((shown["projects"], shown["proposals"]), (1, 1))
        self.erase(made, shown)
        self.assertEqual((len(list(Path(folder.name).glob("*.md"))), len(engine.list_proposals())), (2, 2))
        self.assertEqual(len(planning.get().projects(self.today)["projects"]), 1)

    def test_what_can_not_be_told(self):
        self.memory()
        made, _ = self.show()
        for table in ("self_model", "soma_life", "proposals"):
            self.sql(f"DROP TABLE IF EXISTS {table}")
            self.sql(f"CREATE TABLE {table} (id INTEGER)")
            if table == "self_model":
                self.sql("INSERT INTO self_model VALUES (1)")
        with patch.object(planning, "mentions", side_effect=sqlite3.OperationalError):
            shown = json.loads(api.correction_matches(made).body)
        self.assertEqual([shown[k] for k in ("description", "diary", "projects", "proposals")], [None] * 4)
        with self.assertRaises(HTTPException):              # and then it isn't done halfway
            self.erase(made, shown)
        self.assertIn(WRONG, self.status())


if __name__ == "__main__":
    unittest.main()
