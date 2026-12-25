"""Corrections, reflection and erasing on MIND's real code, with a throwaway database.
The model and the embeddings are faked: no Ollama, no torch.
Run: python tests/test_mind_calls.py"""
import json
import os
import queue
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import fresh_start  # noqa: E402
from mindful.api import app as api  # noqa: E402
from mindful.companion import actions, personality as p, reflect as sleep, self_model  # noqa: E402
from mindful.core import growth  # noqa: E402
from mindful.core.gpu import LLMDeferred  # noqa: E402
from mindful.core.species import get_species_data  # noqa: E402
from mindful.memory import bridge as bridge_mod, corrections, mind_calls  # noqa: E402
from mindful.memory.erasure import SUMMARISED, MindStore  # noqa: E402
from mind.core import local_model, schema  # noqa: E402
from mind.memory import reflect, store, suggestions  # noqa: E402

WRONG = "My cat is called Max"


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mind_db = os.path.join(folder.name, "mind.db")
        self.own_db = os.path.join(folder.name, "own.db")
        schema.initialise_db(self.mind_db)
        self.book = corrections.Corrections(self.own_db)
        self.prompts = []
        self.answer = lambda prompt: "[]"

        def model(url, *, json, **kwargs):
            self.prompts.append(json["prompt"])
            reply = MagicMock()
            reply.json.return_value = {"response": self.answer(json["prompt"])}
            return reply

        def embed(text):
            return [1.0, 0.0]

        for p in (patch.object(corrections, "_instance", self.book), patch.object(mind_calls, "llm_post", side_effect=model),
                  patch.object(store, "embed", embed), patch.object(reflect, "embed", embed),
                  patch("mindful.core.gpu.gaming", return_value=False),     # whatever runs on this PC now
                  # install() replaces these for good; put MIND back after each test.
                  patch.object(local_model, "requests", local_model.requests),
                  patch.object(reflect, "_suggest_focus", reflect._suggest_focus),
                  patch.object(reflect, "get_connection", reflect.get_connection),
                  patch.object(suggestions, "append_suggestion", suggestions.append_suggestion)):
            p.start()
            self.addCleanup(p.stop)
        self.bridge = bridge_mod.MINDBridge.__new__(bridge_mod.MINDBridge)
        self.bridge._db_path = self.mind_db
        self.bridge._session_id = None
        self.bridge._memories_since_reflect = 0
        with closing(schema.get_connection(self.mind_db)) as c, c:
            c.execute("INSERT INTO sessions (id, started_at) VALUES (1, 'now')")
        self.bridge._session_id = 1

    def remember(self, *texts):
        return [self.bridge._save(t, "EPISODIC", "USER_STATED") for t in texts]

    def status(self):
        with closing(sqlite3.connect(self.mind_db)) as c:
            return dict(c.execute("SELECT content, status FROM memories"))


class ReflectionTest(Base):
    def test_minds_calls_go_through_mindful(self):
        self.remember("I like tea")
        with patch.object(local_model.requests, "post", side_effect=AssertionError("went past Mindful")):
            self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 0)
        self.assertEqual(len(self.prompts), 1)                       # beliefs only, no focus call

    def test_a_game_cuts_it_short_and_it_is_tried_again(self):
        self.remember("I like tea", "I like cake")
        state = MagicMock()
        with patch.object(mind_calls, "llm_post", side_effect=LLMDeferred("game")) as post:
            sleep.quick_reflect(self.bridge, state)
        self.assertEqual(post.call_count, 1)
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 2)
        state.reduce_fatigue.assert_not_called()
        sleep.quick_reflect(self.bridge, state)                       # the game is over
        self.assertTrue(self.bridge.last_reflect_complete)
        state.reduce_fatigue.assert_called_once()

    def test_after_one_failure_no_further_calls(self):
        with patch.object(mind_calls, "llm_post", side_effect=ConnectionError) as post, patch.object(mind_calls, "_cut_short", False):
            for _ in range(3):
                with self.assertRaises(OSError):
                    mind_calls.memory_reflection("url", json={})
        self.assertEqual(post.call_count, 1)

    def test_giving_up_the_wait_is_no_success(self):
        """The owner kept talking, so it could not look for a game."""
        self.remember("I like tea", "I like cake")
        state = MagicMock()
        with patch.object(mind_calls, "wait_for_own_load", side_effect=LLMDeferred("busy")):
            sleep.quick_reflect(self.bridge, state)
        self.assertEqual(self.prompts, [])
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 2)
        state.reduce_fatigue.assert_not_called()
        state.increment_reflect_count.assert_not_called()

    def test_a_wrong_fact_told_again_during_a_reflection(self):
        """R25: it may have been read just before it was set aside."""
        self.remember("I like tea")
        self.book.add(WRONG)

        def answer(prompt):
            self.remember("Max the cat, again")
            return json.dumps([{"belief": "The user shares a home with a feline", "confidence": 0.9}])

        self.answer = answer
        self.bridge.quick_reflect()
        self.assertEqual(self.status(), {"I like tea": "ACTIVE", "Max the cat, again": "ARCHIVED"})
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 2)       # so it is done again later
        self.answer = lambda prompt: "[]"
        self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertNotIn("Max", self.prompts[-1])

    def test_a_corrected_fact_is_not_learned_again(self):
        self.remember(WRONG, "I like tea")
        self.book.add(WRONG)
        # A model that comes up with it all the same.
        self.answer = lambda prompt: json.dumps([{"belief": "The user's cat Max matters to them", "confidence": 0.9},
                                                 {"belief": "The user likes tea", "confidence": 0.9}])
        self.bridge.quick_reflect()
        self.assertIn("I like tea", self.prompts[0])
        self.assertNotIn("Max", self.prompts[0])
        self.assertEqual([b["content"] for b in self.bridge.get_beliefs()], ["[BELIEF] The user likes tea"])
        self.assertEqual(self.status()["[BELIEF] The user's cat Max matters to them"], "ARCHIVED")


class OwnerEvidenceTest(Base):
    """Y3: the model sees owner episodic evidence, not its own earlier guesses."""

    def evidence(self, prompt):
        if prompt.startswith("You are extracting belief"):
            return prompt.split("Recent memories:\n",1)[1].split("Already known beliefs",1)[0].split("Extract up to",1)[0]
        if prompt.startswith("You are a pattern analyst"):
            return prompt.split("Memory entries (chronological):\n",1)[1].split("Already known patterns",1)[0].split("Identify up to",1)[0]
        self.fail("unexpected reflection model prompt")

    def test_owner_source_filter_keeps_legitimate_rows_order_and_metadata(self):
        import copy
        good1=dict(type="EPISODIC",source="USER_STATED",status="ACTIVE",content="I love gardening",id=4)
        good2=dict(type="EPISODIC",source="USER_STATED",content="2026-01-01 12:00 [user] I like tea",id=9)
        rows=[good1,
              dict(type="EPISODIC",source="SYSTEM_INFERRED",content="my own guess"),
              dict(type="EPISODIC",source="INNER_MONOLOGUE",content="my own thought"),
              dict(type="EPISODIC",source="VISUAL_OBSERVATION",content="what I saw"),
              dict(type="EPISODIC",source="SELF_NOTED",content="my own note"),
              dict(type="EPISODIC",source="DOC_EXTRACTED",content="a document"),
              dict(type="EPISODIC",content="source missing"),
              dict(type="EPISODIC",source=None,content="source unknown"),
              dict(type="EPISODIC",source=["USER_STATED"],content="malformed source"),
              dict(type="BELIEF",source="USER_STATED",content="wrong type"),
              dict(type="EPISODIC",source="USER_STATED",status="ARCHIVED",content="not active"),
              dict(type="EPISODIC",source="USER_STATED",content=""),
              dict(type="EPISODIC",source="USER_STATED",content=None),
              dict(type="EPISODIC",source="USER_STATED",content="[inner] mislabeled thought"),
              dict(type="EPISODIC",source="USER_STATED",content="2026-01-01 12:00 [companion] mislabeled reply"),
              dict(type="EPISODIC",source="USER_STATED",content="[BELIEF] mislabeled belief"),
              dict(type="EPISODIC",source="USER_STATED",content="[PATTERN] mislabeled pattern"),
              None, "malformed row",good2]
        before=copy.deepcopy(rows)
        got=mind_calls._owner_episodic(rows)
        self.assertEqual(got,[good1,good2])
        self.assertIs(got[0],good1);self.assertIs(got[1],good2)
        self.assertEqual(rows,before)
        self.assertEqual(mind_calls._owner_episodic(None),[])

    def test_real_belief_extraction_owner_only_no_source_rows_removed(self):
        self.bridge.store_conversation("I enjoy growing roses", "REPLY_GUESS")
        self.bridge.store_inner_thought("INNER_GUESS")
        self.bridge._save("VISUAL_GUESS","EPISODIC","VISUAL_OBSERVATION")
        self.bridge._save("SELF_GUESS","EPISODIC","SELF_NOTED")
        self.bridge._save("UNKNOWN_GUESS","EPISODIC","unknown")
        self.bridge._save("2026-01-01 12:00 [companion] LEGACY_GUESS","EPISODIC","USER_STATED")
        self.bridge._save("[BELIEF] PREVIOUS_BELIEF","BELIEF","SYSTEM_INFERRED")
        before=self.status()
        self.assertEqual(self.bridge.quick_reflect(),"Memory consolidation complete.")
        self.assertEqual(len(self.prompts),1)
        evidence=self.evidence(self.prompts[0])
        self.assertIn("I enjoy growing roses",evidence)
        for marker in ("REPLY_GUESS","INNER_GUESS","VISUAL_GUESS","SELF_GUESS","UNKNOWN_GUESS","LEGACY_GUESS","PREVIOUS_BELIEF"):
            self.assertNotIn(marker,evidence)
        # Existing beliefs still have their original deduplication section,
        # not a place in the new evidence. No memory rows are deleted/archived.
        self.assertIn("Already known beliefs (do NOT repeat these):\n- PREVIOUS_BELIEF",self.prompts[0])
        self.assertEqual(self.status(),before)
        self.assertTrue(any("REPLY_GUESS" in m["content"] for m in self.bridge.get_all_memories()))

    def test_no_owner_evidence_means_no_belief_or_pattern_model_request(self):
        for i in range(6):
            self.bridge._save(f"OWN_GUESS_{i}","EPISODIC","SYSTEM_INFERRED")
        self.bridge.store_inner_thought("inner guess")
        before=self.status()
        self.assertEqual(self.bridge.deep_reflect(),"Deep reflection complete.")
        self.assertEqual(self.prompts,[])
        self.assertEqual(self.status(),before)
        self.assertEqual(self.bridge.get_beliefs(),[])
        self.assertEqual(self.bridge.get_patterns(),[])

    def test_pattern_threshold_counts_only_owner_evidence(self):
        for i in range(3):
            self.bridge.store_conversation(f"owner says {i}",f"COMPANION_GUESS_{i}")
        self.assertEqual(self.bridge.deep_reflect(),"Deep reflection complete.")
        self.assertEqual(len(self.prompts),1)
        self.assertTrue(self.prompts[0].startswith("You are extracting belief"))
        self.assertNotIn("COMPANION_GUESS",self.evidence(self.prompts[0]))
        self.prompts.clear()
        for i in range(3,6):
            self.bridge.store_conversation(f"owner says {i}",f"COMPANION_GUESS_{i}")
        self.bridge._save("[PATTERN] PREVIOUS_PATTERN","PATTERN","SYSTEM_INFERRED")
        self.assertEqual(self.bridge.deep_reflect(),"Deep reflection complete.")
        self.assertEqual(len(self.prompts),2)
        self.assertTrue(self.prompts[1].startswith("You are a pattern analyst"))
        for prompt in self.prompts:
            evidence=self.evidence(prompt)
            for i in range(6):self.assertIn(f"owner says {i}",evidence)
            self.assertNotIn("COMPANION_GUESS",evidence)
            self.assertNotIn("PREVIOUS_PATTERN",evidence)
        self.assertIn("Already known patterns (do NOT repeat):\n- PREVIOUS_PATTERN",self.prompts[1])

    def test_wrappers_restore_exact_originals_on_success_and_exception(self):
        import inspect
        originals=(reflect.extract_beliefs,reflect.extract_patterns)
        for fail in (False,True,False):
            def run():
                with mind_calls.reflecting():
                    wrapped=(reflect.extract_beliefs,reflect.extract_patterns)
                    for original,adapter in zip(originals,wrapped):
                        self.assertIsNot(original,adapter)
                        self.assertEqual(inspect.signature(original),inspect.signature(adapter))
                    # Keyword signatures must work, and empty input must not
                    # generate anything even if the existing list is nonempty.
                    self.assertEqual(reflect.extract_beliefs(memories=[],existing_beliefs=[{"content":"old"}]),[])
                    self.assertEqual(reflect.extract_patterns(episodic_memories=[],existing_patterns=[{"content":"old"}]),[])
                    if fail:raise RuntimeError("intentional reflection failure")
            if fail:
                with self.assertRaisesRegex(RuntimeError,"intentional reflection failure"):run()
            else:run()
            self.assertIs(reflect.extract_beliefs,originals[0])
            self.assertIs(reflect.extract_patterns,originals[1])
        self.assertEqual(self.prompts,[])


class CorrectionTest(Base):
    def test_set_aside_and_undo(self):
        _, _, archived = self.remember(WRONG, "I like tea", "Max the cat sleeps")
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("UPDATE memories SET status='ARCHIVED' WHERE id=?", (archived,))      # by MIND itself
        first = self.book.add(WRONG)
        self.assertEqual(self.bridge.apply_corrections(), 1)
        self.assertEqual(self.status()[WRONG], "ARCHIVED")
        second = self.book.add("the cat Max")
        self.book.undo(first["id"])
        self.bridge.apply_corrections()
        self.assertEqual(self.status()[WRONG], "ARCHIVED")            # the second one still hides it
        self.book.undo(second["id"])
        self.bridge.apply_corrections()
        self.assertEqual(self.status(), {WRONG: "ACTIVE", "I like tea": "ACTIVE", "Max the cat sleeps": "ARCHIVED"})

    def log(self, memory_id, event, detail, status):
        """What MIND does to a memory by itself."""
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("UPDATE memories SET status=? WHERE id=?", (status, memory_id))
            c.execute("INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,'now')", (event, memory_id, detail))

    def test_told_again_after_the_correction(self):
        first, second = self.book.add(WRONG), self.book.add("the cat Max")
        said = self.remember("As I said, my cat is called Max", "I like tea")
        self.assertEqual(self.status(), {"As I said, my cat is called Max": "ARCHIVED", "I like tea": "ACTIVE"})
        self.assertEqual(self.book.set_aside(), said[:1])
        self.book.undo(first["id"])
        self.assertEqual(self.bridge.apply_corrections(), 0)
        self.assertEqual(self.status()["As I said, my cat is called Max"], "ARCHIVED")     # the second one hides it too
        self.book.undo(second["id"])
        self.bridge.apply_corrections()
        self.assertEqual(self.status()["As I said, my cat is called Max"], "ACTIVE")
        self.assertEqual(self.book.set_aside(), [])

    def test_a_correction_during_the_save(self):
        save = store.save_memory

        def slow(*args):
            memory_id = save(*args)
            self.book.add(WRONG)                      # its own look at MIND is still to come
            return memory_id

        with patch.object(store, "save_memory", slow):
            self.remember(WRONG)
        self.assertEqual(self.status(), {WRONG: "ARCHIVED"})

    def test_undo_leaves_what_mind_put_away(self):
        dropped, summarised, hidden = self.remember("Max the cat, one", "Max the cat, two", "Max the cat, three")
        row = self.book.add("the cat Max")
        self.bridge.apply_corrections()
        self.log(dropped, "DELETED", "decay_score=0.05 < 0.1", "DELETED")
        self.log(summarised, "ARCHIVED", "consolidated into schema 9", "ARCHIVED")
        self.book.undo(row["id"])
        self.bridge.apply_corrections()
        self.assertEqual(self.status(), {"Max the cat, one": "DELETED", "Max the cat, two": "ARCHIVED", "Max the cat, three": "ACTIVE"})
        self.assertEqual(self.book.set_aside(), [])
        self.bridge.apply_corrections()               # nothing is left to change its mind about
        self.assertEqual(self.status()["Max the cat, two"], "ARCHIVED")

    def test_undone_between_the_search_and_the_sorting(self):
        """R23"""
        self.remember(WRONG)
        row, sort = self.book.add(WRONG), self.bridge.apply_corrections

        def late():
            self.book.undo(row["id"])
            return sort()

        with patch.object(self.bridge, "apply_corrections", late):
            self.assertEqual([m["content"] for m in self.bridge.retrieve_recent(5)], [WRONG])
        self.assertEqual(self.status(), {WRONG: "ACTIVE"})
        self.assertEqual(self.book.set_aside(), [])

    def test_mind_archives_it_just_before_mindful_does(self):
        """R24: then MIND's reason stands, also after an undo."""
        memory_id, = self.remember(WRONG)
        row, note = self.book.add(WRONG), self.book.note_set_aside

        def slow(ids, c=None):
            if c is not None:
                return note(ids, c)
            note(ids)
            self.log(memory_id, "ARCHIVED", "consolidated into schema 9", "ARCHIVED")

        with patch.object(self.book, "note_set_aside", slow):
            self.bridge.apply_corrections()
        self.assertEqual(self.reasons(), ["consolidated into schema 9"])
        self.book.undo(row["id"])
        self.bridge.apply_corrections()
        self.assertEqual(self.status(), {WRONG: "ARCHIVED"})

    def test_undo_without_a_known_reason(self):
        """R26"""
        self.remember(WRONG)
        row = self.book.add(WRONG)
        self.bridge.apply_corrections()
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("DELETE FROM audit_log")
        self.book.undo(row["id"])
        self.bridge.apply_corrections()
        self.assertEqual(self.status(), {WRONG: "ARCHIVED"})

    def test_sorting_twice_changes_nothing_more(self):
        """R28: as at two starts in a row."""
        ids = self.remember(WRONG, "I like tea")
        self.book.add(WRONG)
        self.assertEqual([self.bridge.apply_corrections(), self.bridge.apply_corrections()], [1, 0])
        self.assertEqual(self.reasons(), ["owner correction"])
        self.assertEqual(self.book.set_aside(), ids[:1])

    def reasons(self):
        with closing(sqlite3.connect(self.mind_db)) as c:
            return [r[0] for r in c.execute("SELECT detail FROM audit_log WHERE event_type='ARCHIVED' ORDER BY id")]

    def test_old_memories_are_sorted_when_they_get_in_the_way(self):
        self.remember("I like tea")
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("UPDATE memories SET created_at='2020'")             # certainly the oldest
        self.book.add(WRONG)
        with patch.object(self.bridge, "_sort_new_memory"):                # as it was before
            self.remember("Max the cat, one", "Max the cat, two")
        with patch.object(store, "get_active_memories", side_effect=store.get_active_memories) as search:
            self.assertEqual([m["content"] for m in self.bridge.retrieve_recent(1)], ["I like tea"])
            self.assertEqual(search.call_count, 2)
            self.bridge.retrieve_recent(1)
            self.assertEqual(search.call_count, 3)                         # sorted for good
        self.assertEqual(sorted(self.status().values()), ["ACTIVE", "ARCHIVED", "ARCHIVED"])

    def test_a_memory_that_can_not_be_set_aside_yet(self):
        self.book.add(WRONG)
        with patch.object(self.bridge, "_set_aside", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertIsNotNone(self.remember(WRONG)[0])
            with patch.object(store, "get_active_memories", side_effect=store.get_active_memories) as search:
                self.assertEqual(self.bridge.retrieve_recent(5), [])       # hidden all the same
            self.assertEqual(search.call_count, 1)                         # R27: and it doesn't keep trying
        self.assertEqual(self.status(), {WRONG: "ACTIVE"})
        self.assertEqual(self.bridge.apply_corrections(), 1)
        self.assertEqual(self.status(), {WRONG: "ARCHIVED"})

    def test_erase_for_good(self):
        ids = self.remember(WRONG, "I like tea")
        store.update_association(self.mind_db, *ids)
        row = self.book.add(WRONG, "The cat is called Bo")
        self.bridge.apply_corrections()
        found = self.bridge.memories_matching(row["id"])
        self.assertEqual([m["content"] for m in found], [WRONG])
        self.assertEqual(self.bridge.erasure().start("op", [m["id"] for m in found], row["id"]).status, "done")
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
        self.assertIn("Bo", self.book.prompt_text())
        for file in Path(self.mind_db).parent.iterdir():
            self.assertNotIn(b"Max", file.read_bytes(), file.name)

    def test_self_description_loses_only_the_wrong_line(self):
        self.book.add(WRONG)
        self.assertEqual(self.book.clean("I am calm.\nTheir cat Max likes me.\nI like rain."), "I am calm.\nI like rain.")


class ApiTest(Base):
    def test_only_what_was_shown_is_erased(self):
        from fastapi import HTTPException
        from mindful.api import app as api
        self.remember(WRONG, "I like tea")
        with patch.object(api, "_mind_bridge", self.bridge):
            made = json.loads(api.add_correction(api.CorrectionRequest(wrong=WRONG)).body)
            self.assertEqual(made["hidden"], 1)
            shown = [m["id"] for m in json.loads(api.correction_matches(made["id"]).body)["memories"]]
            self.remember("Max, my cat, is ill")
            with self.assertRaises(HTTPException) as caught:
                api.erase_corrected(made["id"], api.EraseRequest(ids=shown))
            self.assertEqual(caught.exception.status_code, 409)
            self.assertIn(WRONG, self.status())
            shown = [m["id"] for m in json.loads(api.correction_matches(made["id"]).body)["memories"]]
            self.assertEqual(json.loads(api.erase_corrected(made["id"], api.EraseRequest(ids=shown)).body)["erased"], 2)
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
        self.assertEqual(self.book.all(), [])

    def test_erasing_during_a_reflection_sticks(self):
        """The model has already read the fact when the owner erases it, and then
        answers in words that no correction would recognise."""
        from mindful.api import app as api
        self.remember(WRONG, "I like tea")
        erased = []

        def erase(correction_id, ids):
            erased.append(json.loads(api.erase_corrected(correction_id, api.EraseRequest(ids=ids)).body))

        def answer(prompt):
            self.assertIn("Max", prompt)
            made = json.loads(api.add_correction(api.CorrectionRequest(wrong=WRONG)).body)
            ids = [m["id"] for m in json.loads(api.correction_matches(made["id"]).body)["memories"]]
            self.eraser = threading.Thread(target=erase, args=(made["id"], ids), daemon=True)
            self.eraser.start()                       # has to wait for this reflection
            return json.dumps([{"belief": "The user shares a home with a feline", "confidence": 0.9}])

        self.answer = answer
        with patch.object(api, "_mind_bridge", self.bridge):
            self.bridge.quick_reflect()
            self.eraser.join(timeout=20)
        self.assertEqual([e["erased"] for e in erased], [1])
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
        self.assertEqual(self.book.all(), [])
        self.assertEqual(self.bridge.count_since_reflect(), 2)         # so it is done again later

        self.answer = lambda prompt: "[]"
        self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertNotIn("Max", self.prompts[-1])


class LastMomentTest(Base):
    """The model has answered, and MIND is about to write it down."""

    def setUp(self):
        super().setUp()
        self.answer = lambda prompt: json.dumps([{"belief": "The user shares a home with a feline", "confidence": 0.9}])

    def just_before_writing(self, change):
        """MIND looks at the clock between the answer and the write."""
        clock = reflect._now_iso

        def look():
            if self.prompts and not self.changed:
                self.changed = True
                change()
            return clock()

        self.changed = False
        return patch.object(reflect, "_now_iso", look)

    def correct(self):
        with patch.object(api, "_mind_bridge", self.bridge):
            api.add_correction(api.CorrectionRequest(wrong=WRONG))

    def free(self):
        """Whether another thread can make a change."""
        got = []

        def take():
            if self.book.changing.acquire(timeout=5):
                self.book.changing.release()
                got.append(True)

        thread = threading.Thread(target=take, daemon=True)
        thread.start()
        thread.join(timeout=10)
        return bool(got)

    def test_a_belief_is_not_written_after_a_correction(self):
        self.remember(WRONG, "I like tea")
        with self.just_before_writing(self.correct):
            self.bridge.quick_reflect()
        self.assertTrue(self.changed)
        self.assertEqual(self.status(), {WRONG: "ARCHIVED", "I like tea": "ACTIVE"})
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 2)
        self.assertTrue(self.free())

    def test_a_summary_is_not_written_and_its_sources_stay(self):
        """MIND doesn't catch this one, so it ends the whole reflection."""
        texts = ["The cat Max sleeps, called that", "My cat is called Max", "I like tea"]
        for text in texts:
            self.bridge._save(text, "SEMANTIC", "VISUAL_OBSERVATION")       # the owner's words are never in one (Y6)
        self.answer = lambda prompt: "They share a home with a feline."
        with self.just_before_writing(self.correct):
            self.assertIn("halfway", self.bridge.quick_reflect())
        self.assertTrue(self.changed)
        self.assertEqual(self.status(), dict(zip(texts, ("ARCHIVED", "ARCHIVED", "ACTIVE"))))
        with closing(sqlite3.connect(self.mind_db)) as c:           # by the correction, not by MIND
            self.assertEqual(c.execute("SELECT DISTINCT detail FROM audit_log WHERE event_type='ARCHIVED'").fetchall(), [("owner correction",)])
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertTrue(self.free())

    def test_a_game_does_not_throw_away_what_was_already_answered(self):
        self.remember("I like tea")

        def game():
            mind_calls._cut_short = True

        with self.just_before_writing(game):
            self.bridge.quick_reflect()
        self.assertEqual(len(self.bridge.get_beliefs()), 1)
        self.assertFalse(self.bridge.last_reflect_complete)

    def test_the_lock_is_free_after_every_failure(self):
        """I40"""
        class Broken:
            def __init__(self, at):
                self.at = at

            def __enter__(self):
                if self.at == "enter":
                    raise OSError

            def __exit__(self, *error):
                if self.at == "commit":
                    raise OSError

        def unsure():
            raise OSError

        for at, may_write in (("enter", lambda: True), ("commit", lambda: True), ("inside", lambda: True), ("", unsure), ("", lambda: False)):
            with self.subTest(at=at), mind_calls.reflecting(may_write):
                with self.assertRaises(OSError):                         # LLMDeferred is one too
                    with mind_calls._Writes(Broken(at)):
                        if at == "inside":
                            raise OSError                                # as when the embedding fails
                self.assertTrue(self.free())

    def test_erasing_exactly_when_it_writes(self):
        """I41: the eraser waits for the reflection, and the reflection for no one."""
        ids = self.remember(WRONG, "I like tea")
        row, outcomes = self.book.add(WRONG), []

        def erase():
            self.eraser = threading.Thread(target=lambda: outcomes.append(self.bridge.erasure().start("operation-1", ids[:1], row["id"]).status), daemon=True)
            self.eraser.start()
            for _ in range(1000):
                if mind_calls._stopped:
                    return
                threading.Event().wait(0.01)

        with self.just_before_writing(erase):
            self.bridge.quick_reflect()
        self.eraser.join(timeout=20)
        self.assertEqual(outcomes, ["done"])
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertTrue(self.free())

    def test_a_correction_waits_for_a_write_that_has_begun(self):
        """And then finds what was written."""
        self.remember(WRONG)
        self.answer = lambda prompt: json.dumps([{"belief": "The user's cat Max matters to them", "confidence": 0.9}])
        waited = []

        def embed(text):
            if not waited:
                self.owner = threading.Thread(target=self.correct, daemon=True)
                self.owner.start()
                self.owner.join(timeout=0.3)
                waited.append(self.owner.is_alive())
            return [1.0, 0.0]

        with patch.object(reflect, "embed", embed):
            self.bridge.quick_reflect()
            self.owner.join(timeout=20)
        self.assertEqual(waited, [True])
        self.assertEqual(self.status(), {WRONG: "ARCHIVED", "[BELIEF] The user's cat Max matters to them": "ARCHIVED"})


class SummaryTest(Base):
    """Y6: MIND makes one summary of memories that are alike, and archives them. The
    owner's own words stay out of that. All vectors here are the same, so all are alike."""

    OWNER = "My father built the bookcase in the hall"
    SEEN = ["A bookcase in the hall", "A tall bookcase against a wall", "The hall has a wooden bookcase"]
    SUMMARY = "There is a bookcase in the hall."
    REPLACED = ("extract_beliefs", "extract_patterns", "_build_clusters", "load_embedding", "cosine_similarity")

    def setUp(self):
        super().setUp()
        self.answer = lambda prompt: self.SUMMARY

    def save(self, source, *texts):
        return [self.bridge._save(text, "SEMANTIC", source) for text in texts]

    def archived(self):
        with closing(sqlite3.connect(self.mind_db)) as c:
            return dict(c.execute("SELECT memory_id, detail FROM audit_log WHERE event_type='ARCHIVED'"))

    def originals(self):
        return [getattr(reflect, name) for name in self.REPLACED]

    def assertNothingChanged(self, *texts):
        self.assertEqual(self.status(), dict.fromkeys(texts, "ACTIVE"))
        self.assertEqual(self.archived(), {})

    def test_a_fact_of_the_owner_and_two_observations(self):
        """Without the owner's there are too few for a summary."""
        self.save("USER_STATED", self.OWNER)
        self.save("VISUAL_OBSERVATION", *self.SEEN[:2])
        self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertEqual(self.prompts, [])
        self.assertNothingChanged(self.OWNER, *self.SEEN[:2])

    def test_the_others_are_still_summarised(self):
        first = self.save("VISUAL_OBSERVATION", self.SEEN[0])
        owner = self.save("USER_STATED", self.OWNER)
        seen = first + self.save("SELF_NOTED", self.SEEN[1]) + self.save("SYSTEM_INFERRED", self.SEEN[2])
        self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertEqual(len(self.prompts), 1)
        self.assertNotIn(self.OWNER, self.prompts[0])
        for text in self.SEEN:
            self.assertIn(text, self.prompts[0])
        after = {self.OWNER: "ACTIVE", self.SUMMARY: "ACTIVE", **dict.fromkeys(self.SEEN, "ARCHIVED")}
        self.assertEqual(self.status(), after)
        summary, = MindStore(self.mind_db).summaries_of(seen)
        self.assertEqual(self.archived(), dict.fromkeys(seen, f"{SUMMARISED}{summary}"))
        self.assertEqual(MindStore(self.mind_db).summaries_of(owner), set())

        self.bridge.quick_reflect()                             # and not once more
        self.assertEqual((len(self.prompts), self.status()), (1, after))

        journal = self.bridge.erasure()                         # erasing one still finds the summary
        ids = journal.scope(seen[:1])
        self.assertEqual(ids, {seen[0], summary})
        self.assertEqual(journal.start("operation-1", ids).status, "done")
        self.assertEqual(self.status(), dict.fromkeys([self.OWNER, *self.SEEN[1:]], "ACTIVE"))

    def test_in_doubt_it_stays(self):
        """Three alike of each kind, so each would be summarised if it could."""
        texts = []
        for source in ("USER_STATED", "DOCUMENT_FED", "DOC_EXTRACTED", "SOMETHING_NEW", "unknown", "visual_observation", ""):
            texts += [f"{source} {n}" for n in range(3)]
            self.save(source, *texts[-3:])
        for text in ("[companion] said {}", "[inner] thought {}"):                      # a wrong label
            texts += [text.format(n) for n in range(3)]
            self.save("USER_STATED", *texts[-3:])
        for text in ("2026-01-01 12:00 [user] {}", "[Owner] {}", "noted: [ USER ] {}"):  # a wrong source
            texts += [text.format(n) for n in range(3)]
            self.save("SYSTEM_INFERRED", *texts[-3:])
        self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertEqual(self.prompts, [])
        self.assertNothingChanged(*texts)

    def test_rows_that_make_no_sense(self):
        import copy
        def row(**other):
            return {"type": "SEMANTIC", "source": "VISUAL_OBSERVATION", "status": "ACTIVE", "content": "a", "_vec": [1.0, 0.0], **other}

        good = [row(id=1), row(id=2, source="SELF_NOTED"), row(id=3, source="SYSTEM_INFERRED")]
        del good[1]["status"]
        bad = [None, "text", {}, row(source=None), row(source=["VISUAL_OBSERVATION"]), row(source={}), row(source=5), row(content=None),
               row(content=" \n"), row(content=5), row(type="EPISODIC"), row(type=None), row(status="ARCHIVED"), row(status=None)]
        missing = row()
        del missing["source"]
        rows = [good[0], *bad, good[1], missing, good[2]]
        before = copy.deepcopy(rows)
        with mind_calls.reflecting():
            cluster, = reflect._build_clusters(memories=rows)
            self.assertEqual(reflect._build_clusters(bad), [])
            self.assertEqual(reflect._build_clusters([]), [])
        self.assertEqual([id(m) for m in cluster], [id(m) for m in good])       # the same ones, in the same order
        self.assertEqual(rows, before)

    def test_mind_is_put_back(self):
        import inspect
        before = self.originals()
        for error in (None, RuntimeError, LLMDeferred, KeyboardInterrupt):
            with self.subTest(error=error):
                try:
                    with mind_calls.reflecting():
                        now = self.originals()
                        self.assertEqual([a is b for a, b in zip(before, now)], [False] * 4 + [True])
                        self.assertEqual([inspect.signature(f) for f in now], [inspect.signature(f) for f in before])
                        if error:
                            raise error
                except (RuntimeError, LLMDeferred, KeyboardInterrupt) as e:
                    self.assertIsInstance(e, error)
                self.assertEqual(self.originals(), before)

    def test_mind_is_put_back_after_an_error_while_comparing(self):
        self.save("VISUAL_OBSERVATION", *self.SEEN)
        with patch.object(reflect, "cosine_similarity", side_effect=ValueError) as compare:
            before = self.originals()
            with mind_calls.reflecting():
                with self.assertRaises(ValueError):
                    reflect._build_clusters([{"type": "SEMANTIC", "source": "SELF_NOTED", "content": "a", "_vec": []}] * 2)
                self.assertIs(reflect.cosine_similarity, compare)       # also before the reflection is over
            self.bridge.quick_reflect()
            self.assertEqual(self.originals(), before)
        self.assertEqual((self.bridge.last_reflect_complete, self.bridge.reflect_failures), (False, 1))
        self.assertNothingChanged(*self.SEEN)

    def test_a_version_of_mind_without_it(self):
        """Then there is no reflection, rather than one without this protection."""
        self.save("USER_STATED", *self.SEEN)
        before = self.originals()
        with patch.object(reflect, "_build_clusters"):
            del reflect._build_clusters
            self.bridge.quick_reflect()
        self.assertEqual(self.originals(), before)
        self.assertEqual((self.bridge.last_reflect_complete, self.bridge.reflect_failures), (False, 1))
        self.assertFalse(mind_calls._running.locked())
        self.assertEqual(self.prompts, [])
        self.assertNothingChanged(*self.SEEN)

    def test_a_summary_that_cannot_be_stored(self):
        """All of it is taken back."""
        class NoCommit:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def __enter__(self):
                return self._conn.__enter__()

            def __exit__(self, *error):
                self._conn.rollback()
                raise sqlite3.OperationalError("disk is full")

        self.save("VISUAL_OBSERVATION", *self.SEEN)
        self.save("USER_STATED", self.OWNER)
        before = self.originals()
        for times, broken in enumerate((patch.object(reflect, "embed", side_effect=OSError),
                                        patch.object(mind_calls, "_get_connection", lambda path: mind_calls._Writes(NoCommit(schema.get_connection(path))))), 1):
            with self.subTest(times=times), broken:
                self.bridge.quick_reflect()
            self.assertEqual((len(self.prompts), self.bridge.reflect_failures), (times, times))
            self.assertFalse(self.bridge.last_reflect_complete)
            self.assertNothingChanged(*self.SEEN, self.OWNER)
            self.assertEqual(self.originals(), before)
        self.bridge.quick_reflect()
        self.assertEqual((self.status()[self.SUMMARY], self.status()[self.OWNER]), ("ACTIVE", "ACTIVE"))

    def during(self, name, change):
        """change() happens at MIND's first call of this function."""
        original, self.calls = getattr(reflect, name), 0

        def call(*args):
            self.calls += 1
            if self.calls == 1:
                change()
            return original(*args)

        return patch.object(reflect, name, call)

    def test_stopped_while_it_compares(self):
        """At the next step, not after all of them."""
        self.save("VISUAL_OBSERVATION", *self.SEEN)
        for name in ("load_embedding", "cosine_similarity"):
            with self.subTest(name), self.during(name, mind_calls.stop):
                before = self.originals()
                self.bridge.quick_reflect()
                self.assertEqual(self.calls, 1)
                self.assertEqual(self.originals(), before)
            self.assertEqual((self.bridge.last_reflect_complete, self.bridge.reflect_failures), (False, 0))
        self.assertEqual((self.prompts, self.bridge.count_since_reflect()), ([], 3))
        self.assertNothingChanged(*self.SEEN)

    def test_a_game_starts_while_it_compares(self):
        self.save("VISUAL_OBSERVATION", *self.SEEN)
        for name in ("load_embedding", "cosine_similarity"):
            game = []
            with self.subTest(name), self.during(name, lambda: game.append(True)), patch.object(mind_calls, "LOOK_EVERY", 0), \
                    patch("mindful.core.gpu.gaming", side_effect=lambda: bool(game)):
                self.bridge.quick_reflect()
                self.assertEqual(self.calls, 1)
            self.assertEqual((self.bridge.last_reflect_complete, self.bridge.reflect_failures), (False, 0))
        self.assertEqual((self.prompts, self.bridge.count_since_reflect()), ([], 3))
        self.assertNothingChanged(*self.SEEN)

    def test_it_does_not_look_for_a_game_at_every_step(self):
        self.save("VISUAL_OBSERVATION", *self.SEEN)
        with patch.object(mind_calls, "LOOK_EVERY", 3600), patch("mindful.core.gpu.gaming", return_value=False) as look:
            self.bridge.quick_reflect()
        self.assertEqual(look.call_count, 1)                    # the one before it begins
        self.assertTrue(self.bridge.last_reflect_complete)

    def test_corrected_while_it_compares(self):
        texts = [WRONG, *self.SEEN]
        self.save("VISUAL_OBSERVATION", *texts)

        def correct():
            with patch.object(api, "_mind_bridge", self.bridge):
                api.add_correction(api.CorrectionRequest(wrong=WRONG))

        with self.during("cosine_similarity", correct):
            self.bridge.quick_reflect()
        self.assertEqual((self.calls, self.prompts), (1, []))
        self.assertEqual(self.status(), {WRONG: "ARCHIVED", **dict.fromkeys(self.SEEN, "ACTIVE")})
        self.assertEqual(set(self.archived().values()), {"owner correction"})

    def test_erased_while_it_compares(self):
        ids, outcomes = self.save("VISUAL_OBSERVATION", *self.SEEN), []

        def erase():
            self.eraser = threading.Thread(target=lambda: outcomes.append(self.bridge.erasure().start("operation-1", ids[:1]).status), daemon=True)
            self.eraser.start()
            for _ in range(1000):
                if mind_calls._stopped:
                    return
                threading.Event().wait(0.01)

        with self.during("cosine_similarity", erase):
            self.bridge.quick_reflect()
        self.eraser.join(timeout=20)
        self.assertEqual((self.calls, self.prompts, outcomes), (1, [], ["done"]))
        self.assertEqual(self.status(), dict.fromkeys(self.SEEN[1:], "ACTIVE"))

    def test_the_store_is_looked_at_in_the_transaction_that_writes(self):
        def unreadable(c):
            raise sqlite3.OperationalError("no such table: sessions")

        def begin_elsewhere():
            with closing(sqlite3.connect(self.mind_db, timeout=0, isolation_level=None)) as other:
                other.execute("BEGIN IMMEDIATE")
                other.execute("ROLLBACK")

        for same, failed in ((lambda c: False, False), (unreadable, True)):
            with self.subTest(failed=failed), mind_calls.reflecting(same_store=same):
                with closing(mind_calls._get_connection(self.mind_db)) as conn:
                    with self.assertRaises(LLMDeferred if not failed else sqlite3.OperationalError):
                        with conn:
                            self.fail("it may not write")
                    self.assertFalse(conn.in_transaction)
                    begin_elsewhere()                           # nothing is kept from others
                self.assertEqual((mind_calls.was_cut_short(), mind_calls.failed()), (True, failed))
        with mind_calls.reflecting(same_store=lambda c: c.in_transaction):
            with closing(mind_calls._get_connection(self.mind_db)) as conn:
                with conn:
                    with self.assertRaises(sqlite3.OperationalError):
                        begin_elsewhere()                       # so nobody can replace it now
                self.assertFalse(conn.in_transaction)
            self.assertFalse(mind_calls.was_cut_short())

    def test_which_database_it_is_cannot_be_told(self):
        """Codex's case: no session, so nothing to recognise it by."""
        self.save("VISUAL_OBSERVATION", *self.SEEN)
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("DELETE FROM sessions")
        progress = type(self.bridge._progress())
        self.assertIsNone(self.bridge._progress().newest())
        self.bridge.quick_reflect()
        self.assertEqual(self.prompts, [])                      # MIND isn't even called
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertNothingChanged(*self.SEEN)
        with patch.object(progress, "waiting", return_value=0), patch.object(progress, "save") as save:
            self.bridge.quick_reflect()                         # and if it were, it could not write
        save.assert_not_called()
        self.assertEqual(len(self.prompts), 1)
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 3)
        self.assertNothingChanged(*self.SEEN)

    def test_stopped_while_it_waits_to_write(self):
        """Codex's case: another program is writing, and the owner starts erasing meanwhile."""
        test, blocked = self, []

        class Waits:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def __enter__(self):
                return self._conn.__enter__()

            def __exit__(self, *error):
                return self._conn.__exit__(*error)

            def execute(self, sql, *args):
                if sql == "BEGIN IMMEDIATE" and not blocked:    # _stopped has been looked at by now
                    test.assertFalse(mind_calls._stopped)
                    other = sqlite3.connect(test.mind_db, check_same_thread=False, isolation_level=None)
                    other.execute("BEGIN IMMEDIATE")

                    def finish():
                        threading.Event().wait(0.2)
                        mind_calls.stop()
                        other.execute("ROLLBACK")
                        other.close()

                    blocked.append(threading.Thread(target=finish, daemon=True))
                    blocked[0].start()
                return self._conn.execute(sql, *args)

        self.save("VISUAL_OBSERVATION", *self.SEEN)
        with patch.object(mind_calls, "_get_connection", lambda path: mind_calls._Writes(Waits(schema.get_connection(path)))):
            self.bridge.quick_reflect()
        self.assertEqual((len(blocked), len(self.prompts)), (1, 1))
        blocked[0].join(timeout=20)
        self.assertEqual((self.bridge.last_reflect_complete, self.bridge.reflect_failures), (False, 0))
        self.assertEqual(self.bridge.count_since_reflect(), 3)
        self.assertNothingChanged(*self.SEEN)
        self.assertTrue(self.book.changing.acquire(timeout=5))
        self.book.changing.release()


class JournalTest(Base):
    """The erasure journal behind the real bridge. I27 to I32 are Codex's cases."""

    broken = patch.object(MindStore, "erase", side_effect=OSError("cannot delete Max"))

    def setUp(self):
        super().setUp()
        connected = patch.object(api, "_mind_bridge", self.bridge)
        connected.start()
        self.addCleanup(connected.stop)

    def restart(self):
        """Only the files are left. No start-up steps yet."""
        self.book = corrections._instance = corrections.Corrections(self.own_db)      # Base puts the old one back
        self.bridge = bridge_mod.MINDBridge.__new__(bridge_mod.MINDBridge)
        self.bridge._db_path, self.bridge._session_id, self.bridge._memories_since_reflect = self.mind_db, 1, 3
        api._mind_bridge = self.bridge

    def seen(self):
        return [m["content"] for m in self.bridge.retrieve_recent(10)]

    def half_erased(self, *texts):
        """The first text is being erased with its correction, and that fails."""
        ids = self.remember(*texts)
        row = self.book.add(WRONG)
        self.bridge.apply_corrections()
        with self.broken:
            self.assertEqual(self.bridge.erasure().start("operation-1", ids[:1], row["id"]).status, "pending")
        return ids, row

    def everything(self):
        """Every way of reading."""
        from mind.retrieval import retriever
        with patch.object(retriever, "embed", lambda text: [1.0, 0.0]):
            return [len(read()) for read in (lambda: self.bridge.retrieve_for_context("tea"), self.bridge.retrieve_recent, self.bridge.get_all_memories,
                                             self.bridge.get_beliefs, self.bridge.get_contradictions, self.bridge.get_patterns,
                                             self.bridge.get_inner_monologue)]

    def one_of_each(self):
        return [self.bridge._save(text, kind, source) for text, kind, source in (
            ("one", "BELIEF", "SYSTEM_INFERRED"), ("two", "CONTRADICTION", "SYSTEM_INFERRED"),
            ("three", "PATTERN", "SYSTEM_INFERRED"), ("[inner] four", "EPISODIC", "INNER_MONOLOGUE"))]

    def test_undone_while_open_and_started_again(self):
        """I27, R29"""
        ids, row = self.half_erased(WRONG, "I like tea")
        self.book.undo(row["id"])
        self.bridge.apply_corrections()
        self.assertEqual(self.status()[WRONG], "ARCHIVED")
        self.restart()
        with self.broken:
            self.assertEqual(self.bridge.recover(), "open")
            self.bridge.apply_corrections()                      # as app.py does after it
            self.assertEqual(self.status()[WRONG], "ARCHIVED")
            self.assertEqual(self.book.set_aside(), ids[:1])
            self.assertEqual(self.seen(), ["I like tea"])
            self.bridge.quick_reflect()
        self.assertEqual(self.prompts, [])
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 3)
        self.bridge.quick_reflect()                              # finishes it by itself, and then goes on
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertEqual((self.bridge.memory_condition(), self.book.set_aside()), ("clear", []))
        self.assertNotIn("Max", self.prompts[-1])

    def test_the_protection_cannot_be_forgotten(self):
        """I28: nobody called recover(), and there is no correction to hide them."""
        ids = self.one_of_each()
        self.assertEqual(self.everything(), [4, 4, 4, 1, 1, 1, 1])
        with self.broken:
            self.bridge.erasure().start("operation-1", ids)
            self.restart()
            self.assertEqual(self.everything(), [0] * 7)
            self.bridge.deep_reflect()
            self.assertEqual(self.prompts, [])
        self.assertFalse(hasattr(self.bridge, "erase"))          # no way around the journal

    def test_an_erasure_that_begins_just_before_the_reflection(self):
        ids = self.remember("I like tea")

        def late():
            self.bridge.erasure().start("operation-1", ids)
            return "clear"

        with self.broken, patch.object(self.bridge, "recover", late):
            self.bridge.quick_reflect()
        self.assertEqual(self.prompts, [])

    def test_a_damaged_journal_is_told_and_not_replaced(self):
        """I29, I17"""
        self.one_of_each()
        self.assertEqual(json.loads(api.list_corrections().body)["erasing"], "clear")
        with closing(sqlite3.connect(self.own_db)) as c, c:
            c.execute("DROP TABLE erasure_memories")
        for again in (False, True):
            if again:
                self.restart()
            self.assertEqual(self.everything(), [0] * 7)
            self.assertEqual(self.bridge.recover(), "unavailable")
            self.assertEqual(json.loads(api.list_corrections().body)["erasing"], "unavailable")
            self.bridge.quick_reflect()
            self.assertEqual(self.prompts, [])
            self.assertEqual(self.error(api.erase_corrected, 1, api.EraseRequest(ids=[1])), 503)
        self.assertEqual(self.error(api.correction_matches, 1), 503)
        self.assertEqual(len(self.status()), 4)

    def test_nothing_comes_back_while_the_journal_is_damaged(self):
        self.remember(WRONG)
        row = self.book.add(WRONG)
        self.bridge.apply_corrections()
        self.bridge.erasure()
        with closing(sqlite3.connect(self.own_db)) as c, c:
            c.execute("DROP TABLE erased_marks")
        self.book.undo(row["id"])
        self.bridge.apply_corrections()
        self.assertEqual((self.status(), len(self.book.set_aside())), ({WRONG: "ARCHIVED"}, 1))
        self.book.add(WRONG)
        self.remember("Max the cat")
        self.assertEqual(self.status()["Max the cat"], "ARCHIVED")            # hiding goes on

    def error(self, call, *args):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as caught:
            call(*args)
        return caught.exception.status_code

    def test_stopped_between_deleting_and_cleaning(self):
        """I30"""
        ids = self.remember(WRONG, "I like tea")
        row = self.book.add(WRONG)
        with patch.object(MindStore, "clean", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.bridge.erasure().start("operation-1", ids[:1], row["id"])
        self.restart()
        self.assertEqual(self.seen(), ["I like tea"])
        with patch.object(MindStore, "erase", side_effect=AssertionError("deleted already")) as erase:
            self.assertEqual(self.bridge.recover(), "clear")
            self.assertEqual(self.bridge.erasure().start("operation-1", ids[:1], row["id"]).status, "done")
        erase.assert_not_called()
        for file in Path(self.mind_db).parent.iterdir():
            self.assertNotIn(b"called Max", file.read_bytes(), file.name)

    def test_an_undo_during_the_last_step(self):
        """I31"""
        ids = self.remember(WRONG, "the dog Rex barks")
        row, other = self.book.add(WRONG), self.book.add("dog Rex barks")
        self.bridge.apply_corrections()
        with patch.object(p, "apply_corrections", side_effect=lambda: self.book.undo(row["id"])):
            self.assertEqual(self.bridge.erasure().start("operation-1", ids[:1], row["id"]).status, "done")
        self.assertEqual(self.status(), {"the dog Rex barks": "ARCHIVED"})
        self.assertEqual([r["id"] for r in self.book.all()], [other["id"]])

    def test_a_request_that_arrives_twice(self):
        ids = self.remember(WRONG, "I like tea")
        row = self.book.add(WRONG)
        request = api.EraseRequest(ids=ids[:1], operation="click-0001")
        first = json.loads(api.erase_corrected(row["id"], request).body)
        self.assertEqual(first, {"status": "done", "erased": 1, "remaining": 0, "clean": True})
        self.assertEqual(json.loads(api.erase_corrected(row["id"], request).body), first)
        self.assertEqual(self.error(api.erase_corrected, row["id"], api.EraseRequest(ids=ids, operation="click-0001")), 409)
        self.assertEqual(self.error(api.erase_corrected, 99, api.EraseRequest(ids=ids)), 404)
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
        with self.assertRaises(ValueError):
            api.EraseRequest(ids=ids, operation="my cat is called Max")       # no text in the journal

    def test_not_finished_is_said(self):
        ids = self.remember(WRONG)
        row = self.book.add(WRONG)
        with self.broken:
            told = json.loads(api.erase_corrected(row["id"], api.EraseRequest(ids=ids)).body)
        self.assertEqual(told, {"status": "pending", "erased": 0, "remaining": 1, "clean": False})
        self.assertEqual(json.loads(api.list_corrections().body)["erasing"], "open")

    def test_a_summary_is_in_the_list(self):
        source, summary = self.remember(WRONG, "They share a home with a feline")
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES ('ARCHIVED',?,?,'now')", (source, f"{SUMMARISED}{summary}"))
        row = self.book.add(WRONG)
        shown = json.loads(api.correction_matches(row["id"]).body)["memories"]
        self.assertEqual({m["id"]: m["summary"] for m in shown}, {source: False, summary: True})
        self.assertEqual(self.error(api.erase_corrected, row["id"], api.EraseRequest(ids=[source])), 409)
        api.erase_corrected(row["id"], api.EraseRequest(ids=[source, summary]))
        self.assertEqual(self.status(), {})

    def test_the_database_is_replaced_while_erasing(self):
        """I33, I34, on real files."""
        for at in ("erase", "look"):
            for empty in (False, True):
                with self.subTest(before=at, empty=empty):
                    self.setUp()
                    ids = self.remember(WRONG, "I like tea")
                    row = self.book.add(WRONG)
                    own, other = self.mind_db + ".own", self.mind_db + ".other"
                    schema.initialise_db(other)
                    if not empty:
                        self.copy(self.mind_db, other)
                        with closing(sqlite3.connect(other)) as c, c:
                            c.execute("UPDATE sessions SET started_at='another start'")
                    journal, step, erased = self.bridge.erasure(), getattr(MindStore, at), []

                    def replaced(store, *args):
                        # look() is also used before; the one meant here comes after deleting.
                        if not erased and (at == "erase" or not store.look_only([ids[0]])):
                            erased.append(True)
                            self.copy(self.mind_db, own)
                            self.copy(other, self.mind_db)
                        return step(store, *args)

                    def look_only(store, wanted):
                        with closing(sqlite3.connect(self.mind_db)) as c:
                            return c.execute("SELECT id FROM memories WHERE id=?", wanted).fetchall()

                    with patch.object(MindStore, "look_only", look_only, create=True), patch.object(MindStore, at, replaced):
                        outcome = journal.start("operation-1", ids[:1], row["id"])
                    self.assertEqual((outcome.status, outcome.erased, outcome.reason, erased), ("pending", 0, "another store", [True]))
                    self.assertEqual(len(self.status()), 0 if empty else 2)       # nothing was deleted there
                    self.assertEqual(len(self.book.all()), 1)
                    self.copy(own, self.mind_db)
                    self.assertEqual(self.bridge.recover(), "clear")
                    self.assertEqual(self.status(), {"I like tea": "ACTIVE"})

    def test_the_journal_becomes_unreadable_during_a_reflection(self):
        """I42"""
        self.remember("I like tea")

        def answer(prompt):
            with closing(sqlite3.connect(self.own_db)) as c, c:
                c.execute("DROP TABLE erased_marks")
            return json.dumps([{"belief": "The user likes tea", "confidence": 0.9}])

        self.answer = answer
        self.bridge.quick_reflect()
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.bridge.count_since_reflect(), 1)
        self.assertEqual(self.seen(), [])

    # I32: an older copy of MIND's database is put back after erasing.

    def copy(self, source, target):
        with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
            a.backup(b)

    def erased_and_back(self, set_aside_in_backup=False):
        ids = self.remember(WRONG, "I like tea")
        row = self.book.add(WRONG)
        if set_aside_in_backup:
            self.bridge.apply_corrections()
        backup = self.mind_db + ".backup"
        self.copy(self.mind_db, backup)
        self.assertEqual(self.bridge.erasure().start("operation-1", ids[:1], row["id"]).status, "done")
        self.assertEqual((self.status(), self.book.all()), ({"I like tea": "ACTIVE"}, []))
        self.copy(backup, self.mind_db)
        self.restart()
        return ids[0]

    def restored(self):
        return json.loads(api.list_corrections().body)["restored"]

    def test_a_backup_brings_it_back_but_not_into_use(self):
        wrong = self.erased_and_back()
        self.assertEqual(self.seen(), ["I like tea"])                 # also when nobody called recover()
        self.assertEqual((self.bridge.recover(), self.restored()), ("clear", 1))
        self.bridge.quick_reflect()                                   # it can go on without that one
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertNotIn("Max", "".join(self.prompts))
        self.assertEqual(self.status(), {WRONG: "ARCHIVED", "I like tea": "ACTIVE"})      # and it isn't deleted
        self.restart()
        self.bridge.recover()
        self.bridge.apply_corrections()
        self.assertEqual((self.bridge.erasure().returned(), self.status()[WRONG]), ({wrong}, "ARCHIVED"))

    def test_no_reflection_when_it_cannot_look_for_what_came_back(self):
        ids = self.remember(WRONG, "I like tea")
        self.bridge.erasure().start("operation-1", ids[:1])
        with patch.object(MindStore, "look", side_effect=sqlite3.OperationalError("busy")):
            self.bridge.quick_reflect()
            self.assertEqual(self.seen(), [])                         # and reads don't go by what was known before
            self.assertEqual(self.bridge.memory_condition(), "unavailable")
        self.assertEqual((self.prompts, self.bridge.last_reflect_complete), ([], False))
        self.assertEqual(self.seen(), ["I like tea"])                 # by itself, as soon as it can look
        self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)

    def test_the_owner_erases_it_again(self):
        wrong = self.erased_and_back()
        shown = json.loads(api.restored_matches().body)["memories"]
        self.assertEqual(shown, [{"id": wrong, "content": WRONG, "summary": False}])
        self.assertEqual(json.loads(api.erase_restored(api.EraseRequest(ids=[wrong])).body)["status"], "done")
        self.assertEqual((self.status(), self.restored()), ({"I like tea": "ACTIVE"}, 0))
        self.copy(self.mind_db + ".backup", self.mind_db)             # and once more
        self.assertEqual((self.bridge.recover(), self.restored()), ("clear", 1))
        self.assertEqual(self.seen(), ["I like tea"])

    def test_the_owner_keeps_it(self):
        for set_aside_in_backup in (False, True):
            with self.subTest(set_aside_in_backup=set_aside_in_backup):
                self.setUp()
                wrong = self.erased_and_back(set_aside_in_backup)
                self.bridge.recover()
                self.bridge.apply_corrections()
                self.assertEqual(self.error(api.keep_restored, api.EraseRequest(ids=[wrong, wrong + 1])), 409)
                self.assertEqual(json.loads(api.keep_restored(api.EraseRequest(ids=[wrong])).body), {"kept": 1})
                self.restart()
                self.bridge.recover()
                self.bridge.apply_corrections()
                self.assertEqual((self.status(), self.restored()), ({WRONG: "ACTIVE", "I like tea": "ACTIVE"}, 0))
                self.assertEqual(set(self.seen()), {WRONG, "I like tea"})

    def test_no_keeping_what_is_being_erased_again(self):
        wrong = self.erased_and_back()
        with self.broken:
            api.erase_restored(api.EraseRequest(ids=[wrong]))
        self.assertEqual(self.error(api.keep_restored, api.EraseRequest(ids=[wrong])), 409)
        self.assertEqual(self.seen(), ["I like tea"])

    def test_another_memory_with_that_number_is_left_alone(self):
        wrong = self.erased_and_back()
        with closing(sqlite3.connect(self.mind_db)) as c, c:
            c.execute("UPDATE memories SET content='I like rain', created_at='another time' WHERE id=?", (wrong,))
        self.assertEqual((self.bridge.recover(), self.restored()), ("clear", 0))
        self.bridge.apply_corrections()
        self.assertEqual(self.status(), {"I like rain": "ACTIVE", "I like tea": "ACTIVE"})
        self.assertEqual(len(self.seen()), 2)


class ThoughtTest(Base):
    def test_a_thought_from_before_a_correction_is_dropped(self):
        from mindful.companion import monologue
        from mindful.perception.loop import PerceptionLoop
        loop = PerceptionLoop(state=MagicMock(), mind_bridge=self.bridge, event_queue=queue.Queue())
        with patch.object(monologue, "generate_inner_thought", return_value="The feline is on my mind."):
            loop._run_inner_monologue()
        self.assertEqual(len(self.status()), 1)

        def think(*args):
            self.book.add(WRONG)
            return "That feline again."

        with patch.object(monologue, "generate_inner_thought", side_effect=think):
            loop._run_inner_monologue()
        self.assertEqual(len(self.status()), 1)


class SpokenTest(Base):
    """Things it says by itself, based on memories the owner changes meanwhile."""

    def say(self, action):
        from mindful.perception.loop import PerceptionLoop
        loop = PerceptionLoop(state=MagicMock(), mind_bridge=self.bridge, event_queue=queue.Queue())
        with patch.object(loop, "_decide", return_value=(action, "That feline again.", "the feline")):
            loop._run_full_perception()
        return loop.event_queue.get_nowait()

    def test_a_queued_remark_is_dropped(self):
        shown = api._still_right(self.say("MUSE"))
        self.assertEqual(shown["content"], "That feline again.")
        self.assertNotIn("_revision", shown)
        waiting = self.say("MUSE")
        self.book.add(WRONG)
        self.assertIsNone(api._still_right(waiting))

    def test_a_legacy_request_to_sleep_goes_on_without_the_words(self):
        # Old queued events still follow memory-revision redaction. New perception no
        # longer creates this owner-facing request (test_request_sleep_boot.py).
        waiting = {"type": "REQUEST_SLEEP", "content": "That feline again.", "reason": "the feline", "_revision": self.book.revision}
        self.book.add(WRONG)
        shown = api._still_right(waiting)
        self.assertEqual((shown["type"], shown["content"], shown["reason"]), ("REQUEST_SLEEP", "", ""))

    def test_other_events_pass(self):
        event = {"type": "LEVEL_UP", "content": "", "level": 2}
        self.book.add(WRONG)
        self.assertEqual(api._still_right(event), event)

    def test_a_name_from_before_a_correction_is_not_proposed(self):
        from mindful.companion import hatch
        from mindful.core.state import CompanionState
        self.remember(WRONG)

        def think(*args, **kwargs):
            self.book.add(WRONG)
            return "Maxwell"

        state = CompanionState(self.own_db)
        with patch.object(hatch, "generate_companion_name", side_effect=think):
            self.assertEqual(hatch.perform_emergence(self.bridge, state)[1], "")
            self.assertTrue(state.is_hatched)
            self.assertEqual(hatch.suggest_new_name(state, self.bridge), "")
        self.assertFalse(state.get()["proposed_name"])
        with patch.object(hatch, "generate_companion_name", return_value="Tarn"):
            self.assertEqual(hatch.suggest_new_name(state, self.bridge), "Tarn")

    def test_waking_up_after_a_correction(self):
        def think(*args, **kwargs):
            self.book.add(WRONG)
            reply = MagicMock()
            reply.json.return_value = {"response": "I dreamed of the feline."}
            return reply

        state = MagicMock()
        state.get.return_value = {"name": "Robin", "species": "owl", "is_hatched": 1}
        with patch.object(sleep, "llm_post", side_effect=think):
            self.assertNotIn("feline", sleep._generate_sleep_wake_message(self.bridge, state, 0))


class ChatRaceTest(Base):
    """The owner corrects or erases something while a reply is being written."""

    def setUp(self):
        super().setUp()
        p.clear_history()
        self.addCleanup(p.clear_history)
        self.judged = lambda: {"write": False}

        def chat(url, **kwargs):
            text = self.reply(repr(kwargs["json"]))
            answer = {"message": {"content": text}, "response": text, "done": True}
            reply = MagicMock()
            reply.__enter__.return_value = reply
            reply.json.return_value = answer
            reply.iter_lines.return_value = [json.dumps(answer).encode()]
            return reply

        def judge(url, **kwargs):
            reply = MagicMock()
            reply.json.return_value = {"response": json.dumps(self.judged())}
            return reply

        for change in (patch.object(p, "llm_post", side_effect=chat), patch.object(actions, "llm_post", side_effect=judge),
                       patch.object(api, "_mind_bridge", self.bridge)):
            change.start()
            self.addCleanup(change.stop)
        # Retrieval by meaning would load the embedding model.
        self.bridge.retrieve_for_context = lambda query, k=8, replaced=False: self.bridge.retrieve_recent(k, replaced)
        self.state = MagicMock(mood="content")
        self.state.get.return_value = {"xp_total": 6000, "mood": "content", "fatigue": 0, "species": "fennec", "is_hatched": 1}
        self.state.can.side_effect = lambda cap: cap != growth.CAP_SELF_MODEL

    def erase_max(self):
        made = json.loads(api.add_correction(api.CorrectionRequest(wrong=WRONG)).body)
        ids = [m["id"] for m in json.loads(api.correction_matches(made["id"]).body)["memories"]]
        self.assertEqual(json.loads(api.erase_corrected(made["id"], api.EraseRequest(ids=ids)).body)["erased"], 1)

    def ask(self, message, stream):
        args = (message, self.state, self.bridge, [], get_species_data("fennec"))
        if not stream:
            return p.generate_response(*args)
        return json.loads(list(p.generate_response_stream(*args))[-1][len("data: "):])["text"]

    def test_a_reply_from_before_an_erase_leaves_no_trace(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                p.clear_history()
                with closing(schema.get_connection(self.mind_db)) as c, c:
                    c.execute("DELETE FROM memories")
                self.remember(WRONG, "I like tea")
                p._push_history("user", WRONG)
                p._push_history("assistant", "Max is a fine cat.")
                seen = []

                def reply(prompt):
                    seen.append(prompt)
                    self.erase_max()
                    return "The feline is asleep."

                self.reply = reply
                self.assertEqual(self.ask("what about my pet?", stream), "The feline is asleep.")    # it is still shown
                self.assertIn("Max", seen[0])
                self.assertEqual(self.status(), {"I like tea": "ACTIVE"})
                self.assertEqual(p.get_history(), [])
                self.assertEqual(p._recent_companion_responses, [])

                self.reply = lambda prompt: seen.append(prompt) or "Tea sounds good."
                self.ask("hello there", stream)                      # the next one is kept as usual
                self.assertNotIn("Max", seen[-1])
                self.assertNotIn("feline", seen[-1])
                self.assertEqual(len(p.get_history()), 2)
                self.assertEqual(len(self.status()), 3)

    def test_nothing_made_of_memories_while_the_journal_cannot_be_read(self):
        """I43: not from MIND, and not from what is kept in this session either."""
        self.remember("I like tea")
        p._push_history("user", "about the feline")
        p._push_history("assistant", "The feline sleeps.")
        p._push_recent_response("The feline sleeps.")
        with p._summary_lock:
            p._summary.update(text="They share a home with a feline.")
        self.state.can.side_effect = lambda cap: True
        prompts = []
        self.reply = lambda prompt: prompts.append(prompt) or "The feline sleeps."      # said before, so it tries again
        with patch.object(p, "_self_model_text_for", return_value="I watch over a feline."):
            for stream in (False, True):
                self.ask("hello there", stream)
            self.assertIn("feline", prompts[0])
            prompts.clear()
            self.bridge.erasure()
            with closing(sqlite3.connect(self.own_db)) as c, c:
                c.execute("DROP TABLE erasure_memories")
            for stream in (False, True):
                self.ask("hello there", stream)
        self.assertGreater(len(prompts), 1)
        for prompt in prompts:
            self.assertNotIn("feline", prompt)
            self.assertNotIn("I like tea", prompt)

    def test_the_journal_fails_and_recovers_during_a_reply(self):
        """I50: that it can be read again doesn't make the old reply right."""
        ids = self.remember("I like rain", WRONG, "I like tea")
        self.bridge.erasure().start("operation-1", ids[:1])          # so that there is something to look for
        conditions = []

        def reply(prompt):
            with patch.object(MindStore, "look", side_effect=sqlite3.OperationalError("busy")):
                conditions.append(self.bridge.recover())
            conditions.append(self.bridge.recover())
            self.erase_max()
            return "The feline is asleep."

        self.reply = reply
        self.ask("what about my pet?", False)
        self.assertEqual(conditions[:2], ["unavailable", "clear"])
        self.assertEqual((self.status(), p.get_history()), ({"I like tea": "ACTIVE"}, []))

    def reply_during_a_failure(self, meanwhile):
        """One memory was erased before, and nothing is erased or corrected during the reply."""
        ids = self.remember("I like rain", "I like tea")
        backup = self.mind_db + ".backup"
        self.copy(self.mind_db, backup)
        self.assertEqual(self.bridge.erasure().start("operation-1", ids[:1]).status, "done")
        conditions = []

        def reply(prompt):
            with patch.object(MindStore, "look", side_effect=sqlite3.OperationalError("busy")):
                conditions.append(self.bridge.recover())
            meanwhile(backup)
            conditions.append(self.bridge.recover())
            return "Tea sounds good."

        self.reply = reply
        self.ask("what shall I drink?", False)
        self.assertEqual(conditions[:2], ["unavailable", "clear"])
        return ids[0]

    def copy(self, source, target):
        with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
            a.backup(b)

    def test_a_failure_in_which_nothing_changed(self):
        """I52: recovering compares every mark again. Nothing came back, so what the reply rests on still holds."""
        self.reply_during_a_failure(lambda backup: None)
        self.assertEqual(len(p.get_history()), 2)
        self.assertEqual(len(self.status()), 3)                      # tea, and the two sides of this exchange

    def test_a_failure_after_which_something_is_back(self):
        """I53: finding that counts as a change, also without a correction."""
        back = self.reply_during_a_failure(lambda backup: self.copy(backup, self.mind_db))
        self.assertEqual(self.bridge.erasure().returned(), {back})
        self.assertEqual(p.get_history(), [])
        self.assertEqual(self.status(), {"I like rain": "ACTIVE", "I like tea": "ACTIVE"})       # the exchange isn't stored
        self.assertEqual([m["content"] for m in self.bridge.retrieve_recent(10)], ["I like tea"])

    def test_an_erase_during_the_summary_before_a_reply(self):
        self.remember(WRONG, "I like tea")
        for i in range(17):
            p._push_history("user", WRONG if i == 0 else f"message {i}")
            p._push_history("assistant", f"answer {i}")

        def reply(prompt):
            if "Summarise this conversation" in prompt:
                self.assertIn("Max", prompt)
                self.erase_max()
                return "They share a home with a feline."
            return "Still here."

        self.reply = reply
        self.ask("and now?", False)
        self.assertEqual(p._summary["text"], "")
        self.assertNotIn("Max", repr(p.get_history()))
        self.assertNotIn("Still here", repr(p.get_history()))
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})

    def test_an_erase_while_judging_what_to_remember(self):
        self.remember(WRONG, "I like tea")
        self.reply = lambda prompt: "Sleep well, small one."

        def judged():
            self.erase_max()
            return {"write": True, "content": "They own a feline", "type": "SEMANTIC"}

        self.judged = judged
        self.ask("my cat is sleepy", False)
        self.assertNotIn(WRONG, self.status())
        self.assertNotIn("feline", repr(self.status()))

    def test_chat_since_the_correction_is_cleaned_before_the_rule_goes(self):
        self.remember(WRONG)
        made = json.loads(api.add_correction(api.CorrectionRequest(wrong=WRONG)).body)
        p._push_history("user", "Max, my cat, was here")
        ids = [m["id"] for m in json.loads(api.correction_matches(made["id"]).body)["memories"]]
        api.erase_corrected(made["id"], api.EraseRequest(ids=ids))
        self.assertEqual(p.get_history(), [])

    def test_a_correction_waits_for_an_exchange_being_stored(self):
        self.reply = lambda prompt: "Max the cat sleeps well."
        store_both = self.bridge.store_conversation
        waited = []

        def slow_store(*texts):
            self.owner = threading.Thread(target=api.add_correction, args=(api.CorrectionRequest(wrong=WRONG),), daemon=True)
            self.owner.start()
            self.owner.join(timeout=0.3)
            waited.append(self.owner.is_alive())
            store_both(*texts)

        self.bridge.store_conversation = slow_store
        self.ask("hello there", False)
        self.owner.join(timeout=20)
        self.assertEqual(waited, [True])
        self.assertEqual([s for text, s in self.status().items() if "Max" in text], ["ARCHIVED"])
        self.assertNotIn("Max", repr(p.get_history()))


class SelfDescriptionTest(Base):
    def test_a_revision_from_before_a_correction_is_dropped(self):
        own = self_model.SelfModel(self.own_db)
        before = own.get()["identity"]

        def think(url, **kwargs):
            self.book.add(WRONG)
            reply = MagicMock()
            reply.json.return_value = {"response": json.dumps({"identity": "I am a companion who watches over a feline.", "rationale": "r"})}
            return reply

        with patch.object(self_model, "llm_post", side_effect=think):
            self.assertIsNone(self_model.revise_during_sleep(own, MagicMock(), self.bridge))
        self.assertEqual(own.get()["identity"], before)
        self.assertEqual(self.status(), {})

    def test_no_revision_while_the_journal_cannot_be_read(self):
        """I48, I49: the old description is no basis for a new one then, and it stays as it is."""
        def damage():
            with closing(sqlite3.connect(self.own_db)) as c, c:
                c.execute("DROP TABLE erased_marks")

        for during in (False, True):
            with self.subTest(during_the_call=during):
                self.setUp()
                own = self_model.SelfModel(self.own_db)
                before = own.get()
                self.assertEqual(self.bridge.memory_condition(), "clear")

                def think(url, **kwargs):
                    damage()
                    reply = MagicMock()
                    reply.json.return_value = {"response": json.dumps({"identity": "I am a companion who watches over a feline.", "rationale": "r"})}
                    return reply

                if not during:
                    damage()
                with patch.object(self_model, "llm_post", side_effect=think) as post:
                    self.assertIsNone(self_model.revise_during_sleep(own, MagicMock(), self.bridge))
                self.assertEqual(post.call_count, int(during))
                self.assertEqual((own.get(), self.status()), (before, {}))

    def test_no_revision_while_something_is_being_erased(self):
        ids = self.remember(WRONG)
        with patch.object(MindStore, "erase", side_effect=OSError):
            self.assertEqual(self.bridge.erasure().start("operation-1", ids).status, "pending")
        with patch.object(self_model, "llm_post") as post:
            self.assertIsNone(self_model.revise_during_sleep(self_model.SelfModel(self.own_db), MagicMock(), self.bridge))
        post.assert_not_called()


class FreshStartTest(Base):
    def test_forgets_everything_but_keeps_what_it_should(self):
        from mindful.core.state import CompanionState
        from mindful.skills import SkillManager
        state = CompanionState(self.own_db)
        state.set_name("Robin")
        SkillManager(state, db_path=self.own_db).set_permission("tidy_nest", "granted")
        self.book.add(WRONG)
        self.remember(WRONG)

        fresh_start.wipe(Path(self.mind_db), {"procedural"})
        fresh_start.wipe(Path(self.own_db), fresh_start.PERMISSIONS | fresh_start.COMPANION)
        self.assertEqual(self.status(), {})
        self.assertEqual(corrections.Corrections(self.own_db).all(), [])
        self.assertEqual(CompanionState(self.own_db).get()["name"], "Robin")
        for file in Path(self.mind_db).parent.iterdir():
            self.assertNotIn(b"Max", file.read_bytes(), file.name)

        fresh_start.wipe(Path(self.own_db), fresh_start.PERMISSIONS)
        egg = CompanionState(self.own_db)
        self.assertIsNone(egg.get()["name"])
        self.assertFalse(egg.is_hatched)
        self.assertEqual(SkillManager(egg, db_path=self.own_db).permission("tidy_nest"), "granted")
        self.bridge._open_session()                                   # as at the next start
        self.assertTrue(self.remember("I like tea")[0])               # and it can learn again


if __name__ == "__main__":
    unittest.main()
