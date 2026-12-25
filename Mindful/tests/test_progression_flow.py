"""What counts for the chapters, and what erasing does to it, through the real chat,
corrections and erasure. Throwaway databases, made-up days, a faked model.
Run: python -m pytest tests/test_progression_flow.py"""
import asyncio
import json
import queue
import re
import sqlite3
import sys
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import test_mind_calls as calls  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from mindful.api import app as api  # noqa: E402
from mindful.companion import actions, personality, self_model  # noqa: E402
from mindful.core import growth, progression as p, progression_store as store, state as state_mod  # noqa: E402
from mindful.core.species import get_species_data  # noqa: E402
from mindful.core.state import CompanionState  # noqa: E402
from mindful.memory import preferences  # noqa: E402
from mindful.memory.erasure import MindStore  # noqa: E402

START = date(2027, 1, 1)
WRONG = calls.WRONG
TALK, REVIEW = p.KINDS.index(p.Kind.CONVERSATION), p.KINDS.index(p.Kind.MEMORY_REVIEW)


class Base(calls.Base):
    """An adolescent that began today, connected to the real bridge and endpoints."""

    def setUp(self):
        super().setUp()
        self.today = START
        self.swap(store, "utc_today", lambda: self.today)
        self.swap(state_mod, "_now_iso", lambda: f"{self.today}T12:00:00+00:00")        # when it began
        self.state = CompanionState(self.own_db)
        self.state.add_xp(growth.STAGES[3].min_xp_total)
        self.swap(api, "_mind_bridge", self.bridge)
        self.swap(api, "_state", self.state)

    def swap(self, where, name, value):
        change = patch.object(where, name, value)
        change.start()
        self.addCleanup(change.stop)

    def sql(self, text, *values):
        with closing(sqlite3.connect(self.own_db)) as c, c:
            return c.execute(text, values).fetchall()

    def count(self, kind=p.Kind.CONVERSATION):
        return self.state.finish_completion(self.state.begin_completion(kind))

    def apprentice(self):
        for day in (*range(11), 30):
            self.today = START + timedelta(days=day)
            self.assertTrue(self.count())
        self.assertEqual(self.state.progression().chapter, "apprentice_v1")

    def erase_max(self):
        made = json.loads(api.add_correction(api.CorrectionRequest(wrong=WRONG)).body)
        shown = json.loads(api.correction_matches(made["id"]).body)
        request = api.EraseRequest(ids=[m["id"] for m in shown["memories"]], description=shown["description"])
        self.assertEqual(json.loads(api.erase_corrected(made["id"], request).body)["erased"], 1)

    def days(self):
        return self.state.progression().meaningful_days


class EraseTest(Base):
    def begin(self):
        """(a function that sends the same request to erase again and again)"""
        ids, row = self.remember(WRONG, "I like tea"), self.book.add(WRONG)
        return lambda: self.bridge.erasure().start("operation-1", ids[:1], row["id"]).status

    def test_the_evidence_goes_and_what_was_earned_stays(self):
        self.apprentice()
        before = self.state.progression()
        self.remember(WRONG)
        self.erase_max()
        after = CompanionState(self.own_db).progression()
        self.assertEqual(after, p.forget_experience(before, today=self.today))
        self.assertEqual((after.chapter, after.eligible, after.generation), ("apprentice_v1", ("chronicle_v1",), before.generation))
        self.assertFalse(self.count())                      # nothing more today
        self.today += timedelta(days=1)
        self.assertTrue(self.count())

    def test_the_same_request_again_forgets_nothing_new(self):
        self.count()
        erase = self.begin()
        self.assertEqual(erase(), "done")
        self.assertEqual(self.days(), 0)
        self.today += timedelta(days=1)
        self.assertTrue(self.count())
        self.assertEqual(erase(), "done")
        self.assertEqual(self.days(), 1)

    def test_a_crash_in_the_first_transaction_leaves_both(self):
        self.count()
        before, erase, real = self.state.progression(), self.begin(), store._save

        def save(*args):
            real(*args)
            raise sqlite3.OperationalError("power cut")

        with patch.object(store, "_save", save):
            self.assertEqual(erase(), "not_started")
        self.assertIn(WRONG, self.status())
        self.assertEqual(self.sql("SELECT * FROM erasure_operations"), [])
        self.assertEqual(self.state.progression(), before)
        self.assertEqual((erase(), self.days()), ("done", 0))

    def test_an_erasure_that_is_finished_later_forgets_only_once(self):
        self.count()
        erase = self.begin()
        with patch.object(MindStore, "erase", side_effect=OSError("in use")):
            self.assertEqual(erase(), "pending")
        self.assertEqual(self.days(), 0)                    # already gone before anything is deleted
        self.today += timedelta(days=1)
        self.assertTrue(self.count())
        self.bridge._journal = (None, None)                 # as after a restart
        self.assertEqual(self.bridge.recover(), "clear")
        self.assertNotIn(WRONG, self.status())
        self.assertEqual(self.days(), 1)

    def test_what_began_before_it_does_not_count_after_it(self):
        self.remember(WRONG)
        begun = self.state.begin_completion(p.Kind.CONVERSATION)
        self.erase_max()
        self.assertFalse(self.state.finish_completion(begun))
        self.today += timedelta(days=1)
        self.assertFalse(self.state.finish_completion(begun))           # also not past midnight
        self.assertFalse(self.state.finish_completion(("ab" * 16, self.today, p.Kind.CONVERSATION)))
        self.assertEqual(self.days(), 0)
        self.assertTrue(self.count())

    def test_chapters_that_cannot_be_trusted_do_not_stop_it(self):
        self.count()
        for change in (f"UPDATE {store.TABLE} SET version=2", f"DELETE FROM {store.TABLE}", f"DROP TABLE {store.TABLE}"):
            with self.subTest(change=change):
                self.sql(change)
                there = "DROP" not in change
                rows = self.sql(f"SELECT * FROM {store.TABLE}") if there else None
                self.remember(WRONG)
                self.erase_max()
                self.assertNotIn(WRONG, self.status())
                if there:
                    self.assertEqual(self.sql(f"SELECT * FROM {store.TABLE}"), rows)
                else:
                    self.assertEqual(self.sql("SELECT 1 FROM sqlite_master WHERE name=?", store.TABLE), [])


class ChatTest(Base):
    def setUp(self):
        super().setUp()
        personality.clear_history()
        self.addCleanup(personality.clear_history)
        self.whole, self.reply = True, lambda: "Tea sounds good."

        def chat(url, **kwargs):
            answer = {"message": {"content": self.reply()}, "done": self.whole}
            reply = MagicMock()
            reply.__enter__.return_value = reply
            reply.json.return_value = answer
            reply.iter_lines.return_value = [json.dumps(answer).encode()]
            return reply

        judged = MagicMock()
        judged.json.return_value = {"response": json.dumps({"write": False})}
        self.swap(personality, "llm_post", MagicMock(side_effect=chat))
        self.swap(actions, "llm_post", MagicMock(return_value=judged))
        self.swap(personality, "_self_model_text_for", lambda state: "")            # it would open the real database
        self.bridge.retrieve_for_context = lambda query, k=8, replaced=False: self.bridge.retrieve_recent(k, replaced)

    def ask(self, stream, state=None):
        args = ("hello there", state or self.state, self.bridge, [], get_species_data("fennec"))
        return list(personality.generate_response_stream(*args)) if stream else personality.generate_response(*args)

    def test_a_real_answer_counts_once_a_day(self):
        for n, stream in enumerate((False, True), 1):
            with self.subTest(stream=stream):
                self.today += timedelta(days=1)
                for _ in range(2):
                    self.ask(stream)
                    now = self.state.progression()
                    self.assertEqual((now.meaningful_days, now.category_days[TALK]), (n, n))

    def test_what_is_no_answer_does_not_count(self):
        def fail(error):
            def reply():
                raise error
            return reply

        def erased_meanwhile():
            self.remember(WRONG)
            self.erase_max()
            return "The feline is asleep."

        cases = {"empty": lambda: "", "dots": lambda: "...", "error": fail(ValueError("x")), "erased meanwhile": erased_meanwhile,
                 "unreachable": fail(personality.requests.exceptions.ConnectionError("x")), "cut off": lambda: "Tea sounds"}
        for name, reply in cases.items():
            for stream in (True,) if name == "cut off" else (False, True):
                with self.subTest(case=name, stream=stream):
                    personality.clear_history()
                    self.today += timedelta(days=1)
                    self.reply, self.whole = reply, name != "cut off"
                    self.ask(stream)
                    self.assertEqual(self.days(), 0)

    def post(self, stream, message="hello there"):
        """(all that the endpoint answers, how often conversation XP and company were given)"""
        async def ask():
            request = api.ChatRequest(message=message)
            if not stream:
                return (await api.chat(request)).response
            return "".join([chunk async for chunk in (await api.chat_stream(request)).body_iterator])

        with patch.object(api, "_perception_loop", None), patch.object(api, "_note_chat") as noted, \
                patch.object(api._state, "add_xp") as xp:
            text = asyncio.run(ask())
        # A memory that is kept gives XP of its own.
        return text, (sum(call.kwargs.get("reason") == "conversation" for call in xp.call_args_list), noted.call_count)

    def test_the_endpoints_award_only_an_answer(self):
        def unreachable():
            raise personality.requests.exceptions.ConnectionError("x")

        for stream in (False, True):
            with self.subTest(stream=stream):
                personality.clear_history()
                self.reply = lambda: "Tea sounds good."
                text, given = self.post(stream)
                self.assertIn("Tea sounds good.", text)
                self.assertEqual(given, (1, 1))
                for reply, message in ((unreachable, "hello"), (lambda: "", "hello"), (lambda: "Tea.", "x" * 20_000)):
                    self.reply = reply
                    text, given = self.post(stream, message)
                    self.assertIn("No reply", text)
                    self.assertEqual(given, (0, 0))
                with patch.object(personality, "_outdated", return_value=True):
                    text, given = self.post(stream)
                self.assertIn("being changed", text)
                self.assertEqual(given, (0, 0))

    def test_an_embryo_that_stirs_is_an_answer(self):
        egg = CompanionState(str(Path(self.own_db).with_name("egg.db")))
        with patch.object(api, "_state", egg):
            for stream in (False, True):
                with self.subTest(stream=stream):
                    text, given = self.post(stream)
                    self.assertTrue(any(gesture in text for gesture in personality._EMBRYO_GESTURES), text)
                    self.assertEqual(given, (1, 1))

    def test_not_before_adolescence(self):
        young = CompanionState(str(Path(self.own_db).with_name("young.db")))
        young.add_xp(growth.STAGES[1].min_xp_total)
        for stream in (False, True):
            self.ask(stream, young)
        self.assertEqual(young.progression().meaningful_days, 0)

    def test_a_chapter_that_cannot_be_kept_does_not_break_the_chat(self):
        for stream in (False, True):
            with self.subTest(stream=stream), patch.object(store, "_save", side_effect=sqlite3.OperationalError("disk full")):
                self.assertIn("Tea sounds good.", str(self.ask(stream)))
        self.assertEqual(self.days(), 0)


class ReviewTest(Base):
    def reviews(self):
        return self.state.progression().category_days[REVIEW]

    def correct(self, wrong):
        return json.loads(api.add_correction(api.CorrectionRequest(wrong=wrong)).body)["hidden"]

    def test_a_correction_counts_when_it_is_about_a_real_memory(self):
        self.assertEqual((self.correct("the moon is cheese"), self.reviews()), (0, 0))
        self.remember(WRONG, "the dog Rex barks")
        self.assertEqual((self.correct(WRONG), self.reviews()), (1, 1))
        self.assertEqual((self.correct("dog Rex barks"), self.reviews()), (1, 1))         # once a day

    def test_a_correction_that_could_not_be_carried_out(self):
        self.remember(WRONG)
        with patch.object(self.bridge, "apply_corrections", side_effect=sqlite3.OperationalError("busy")), self.assertRaises(HTTPException):
            self.correct(WRONG)
        self.assertEqual(self.reviews(), 0)

    def test_keeping_what_came_back(self):
        journal = MagicMock()
        journal.erasure().keep.return_value = False
        with patch.object(api, "_mind_bridge", journal):
            with self.assertRaises(HTTPException):
                api.keep_restored(api.EraseRequest(ids=[1]))
            self.assertEqual(self.reviews(), 0)
            journal.erasure().keep.return_value = True
            api.keep_restored(api.EraseRequest(ids=[1]))
        self.assertEqual(self.reviews(), 1)


class StyleTest(Base):
    def counted(self):
        return self.state.progression().category_days[p.KINDS.index(p.Kind.PREFERENCE)]

    def choose(self, subject, value):
        shown = json.loads(api.set_style(api.StyleRequest(subject=subject, value=value)).body)["subjects"]
        return {s["id"]: s["value"] for s in shown}

    def test_a_choice_counts_only_when_it_changes_something(self):
        json.loads(api.get_style().body)                                    # looking is nothing
        self.assertEqual(self.choose("tone", "warm")["tone"], "warm")       # that was so already
        self.assertEqual(self.counted(), 0)
        self.assertEqual(self.choose("tone", "plain"), {"reply_length": "normal", "tone": "plain"})
        self.assertEqual(self.counted(), 1)
        self.today += timedelta(days=1)
        self.choose("tone", "plain")                                        # sent once more
        self.assertEqual(self.counted(), 1)
        self.choose("tone", "warm")
        self.choose("reply_length", "short")
        self.assertEqual(self.counted(), 2)                                 # once a day

    def test_only_what_is_on_the_list(self):
        for subject, value in (("tone", "rude"), ("speaking_up", "more"), ("good_moment", "night"), ("anything", "x")):
            with self.subTest(subject=subject), self.assertRaises(HTTPException) as caught:
                self.choose(subject, value)
            self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(self.counted(), 0)

    def test_it_could_not_be_saved(self):
        with patch.object(preferences.Preferences, "say", side_effect=sqlite3.OperationalError("disk full")), \
                self.assertRaises(HTTPException) as caught:
            self.choose("tone", "plain")
        self.assertEqual((caught.exception.status_code, self.counted()), (503, 0))

    def test_the_chat_follows_it_and_erasing_leaves_it(self):
        self.assertEqual(personality._owner_style(), "")
        self.assertEqual(self.sql("SELECT 1 FROM sqlite_master WHERE name='preferences'"), [])      # a chat makes no tables
        self.choose("tone", "playful")
        self.choose("reply_length", "short")
        self.remember(WRONG)
        self.erase_max()
        self.assertEqual(self.counted(), 0)
        self.assertEqual(personality._owner_style(), " Within that, your owner asked for short replies and a playful tone.")
        self.choose("reply_length", "normal")
        self.assertEqual(personality._owner_style(), " Within that, your owner asked for a playful tone.")

    def test_nothing_is_observed_or_learned_by_it(self):
        self.choose("tone", "plain")
        seen = preferences.get().overview()
        self.assertEqual((seen["learned"], set(seen["consent"].values())), ([], {False}))
        self.assertEqual(self.sql("SELECT * FROM learning_evidence"), [])


class SelfReviewTest(Base):
    def setUp(self):
        super().setUp()
        self.own = self_model.SelfModel(self.own_db)
        self.swap(api, "_self_model", self.own)

    def counted(self):
        return self.state.progression().category_days[p.KINDS.index(p.Kind.PROGRESS_REVIEW)]

    def decide(self, revision, keep):
        """The status code"""
        try:
            return api.review_self_model(api.SelfReviewRequest(revision=revision, keep=keep)).status_code
        except HTTPException as e:
            return e.status_code

    def waiting(self):
        return json.loads(asyncio.run(api.get_self_model()).body)["review"]

    def test_only_a_real_change_can_be_decided_about_and_once(self):
        self.assertIsNone(self.waiting())
        self.assertEqual((self.decide(0, True), self.counted()), (409, 0))
        self.own.apply_revision({"voice": "short and dry", "goals": ["learn chess"]}, "a secret reason")
        self.assertEqual(self.waiting(), {"revision": 1, "fields": ["voice", "goals"]})
        self.assertEqual(self.counted(), 0)                         # looking is nothing
        self.assertEqual((self.decide(1, True), self.counted()), (200, 1))
        self.assertEqual(self.own.get()["voice"], "short and dry")
        self.assertIsNone(self.waiting())
        self.today += timedelta(days=1)
        self.assertEqual((self.decide(1, True), self.decide(1, False), self.counted()), (409, 409, 1))

    def test_starting_over_uses_its_first_words(self):
        """Never the text from before, which may quote what was erased since."""
        self.own.apply_revision({"identity": "I live with a cat called Max."})
        self.own.apply_revision({"identity": "I live with someone kind.", "voice": "dry"})
        self.assertEqual(self.decide(1, False), 409)                # an older one
        self.assertEqual((self.decide(2, False), self.counted()), (200, 1))
        now = self.own.get()
        self.assertEqual((now["identity"], now["voice"], now["revision"]),
                         (self_model.SEED_MODEL["identity"], self_model.SEED_MODEL["voice"], 3))
        self.assertIsNone(self.waiting())                           # its own decision needs no review
        self.own.apply_revision({"voice": "warm"})
        self.assertEqual(self.waiting(), {"revision": 4, "fields": ["voice"]})

    def test_erasing_empties_the_old_versions(self):
        self.own.apply_revision({"identity": "I live with a cat called Max."}, "Max matters")
        self.own.apply_revision({"identity": "I live with someone kind."}, "it grew")
        self.remember(WRONG)
        with patch.object(self_model, "forget_words_within", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(HTTPException):
                self.erase_max()                                    # then nothing is erased at all
        self.assertIn(WRONG, self.status())
        self.assertIn("cat called Max", self.own.revisions()[-1]["after"])
        self.erase_max()
        rows = self.own.revisions()
        self.assertEqual([(r["revision"], r["field"], r["before"], r["after"], r["rationale"]) for r in rows],
                         [(3, "identity", "", self_model.SEED_MODEL["identity"], "It may have rested on memories that were erased."),
                          (2, "identity", "", "", ""), (1, "identity", "", "", "")])
        self.assertEqual(self.own.get()["identity"], self_model.SEED_MODEL["identity"])
        self.assertIsNone(self.waiting())                           # the owner decided already

    def test_it_could_not_be_saved(self):
        self.own.apply_revision({"voice": "dry"})
        self.sql("CREATE TRIGGER no_room BEFORE UPDATE ON self_model BEGIN SELECT RAISE(ABORT, 'disk full'); END")
        self.assertEqual((self.decide(1, False), self.counted()), (503, 0))
        self.assertEqual((self.own.get()["voice"], self.waiting()["revision"], len(self.own.revisions())), ("dry", 1, 1))

    def test_an_old_save_gets_the_column(self):
        self.sql("ALTER TABLE self_model DROP COLUMN reviewed")
        self.sql("UPDATE self_model SET identity='mine'")
        for _ in range(2):
            self.assertEqual(self_model.SelfModel(self.own_db).get()["identity"], "mine")
        self.assertIsNone(self.waiting())

    def test_what_began_before_an_erasure(self):
        self.own.apply_revision({"voice": "dry"})
        self.remember(WRONG)
        real = self.own.decide

        def erased_meanwhile(*args):
            self.erase_max()
            return real(*args)

        with patch.object(self.own, "decide", erased_meanwhile):
            self.assertEqual((self.decide(1, True), self.counted()), (409, 0))      # that text is gone, so nothing to keep
        self.assertEqual(self.own.get()["voice"], self_model.SEED_MODEL["voice"])


class SeparationTest(Base):
    def test_xp_given_by_hand_counts_for_nothing(self):
        asyncio.run(api.add_xp(api.XpAwardRequest(points=10_000, reason="conversation")))
        self.assertEqual((self.days(), self.state.progression().chapter), (0, None))

    def test_nothing_can_be_claimed_from_outside(self):
        paths = [getattr(route, "path", "") for route in api.app.routes]
        self.assertIn("/api/growth", paths)
        self.assertEqual([path for path in paths if re.search("progression|chapter|milestone|eligib|completion", path)], [])

    def test_who_records_and_who_looks(self):
        """No tick, observation, skill or permission. A new user of it has to be added here on purpose."""
        texts = {f.relative_to(ROOT / "mindful").as_posix(): f.read_text(encoding="utf-8") for f in (ROOT / "mindful").rglob("*.py")}

        def using(pattern):
            return {name for name, text in texts.items() if re.search(pattern, text)}

        self.assertEqual(using(r"(finish|record)_completion"), {"core/state.py", "companion/personality.py", "api/app.py"})
        self.assertEqual(using(r"progression_store|core\.progression|import .*\bprogression\b|\.progression\(\)"),
                         {"core/state.py", "core/progression_store.py", "companion/personality.py", "api/app.py", "memory/bridge.py"})
        self.assertEqual(using("|".join(p.ELIGIBILITY_IDS)), {"core/progression.py", "core/progression_store.py"})

    def test_a_chapter_is_told_once(self):
        events = queue.Queue()
        self.state.bind_event_queue(events)
        self.apprentice()
        self.assertEqual([(e["type"], e["chapter_label"], e["milestones"]) for e in list(events.queue)],
                         [("CHAPTER", "Apprentice", ["Chronicle"])])
        self.assertEqual(api._next_event(events, None), None)           # it waits until nobody plays
        again = queue.Queue()
        CompanionState(self.own_db).bind_event_queue(again)
        self.assertTrue(again.empty())


class FiveYearTest(Base):
    def live(self, kinds):
        """Every third day a conversation, and in the first weeks the other kinds too."""
        with closing(sqlite3.connect(self.own_db)) as c:
            for day in range(0, 1830, 3):
                self.today = START + timedelta(days=day)
                for kind in kinds if day < 45 else kinds[:1]:
                    with store.transaction(c):
                        event = p.Completion(store.load(c).generation, self.today, kind, p.Outcome.COMPLETE)
                        self.assertTrue(store.record(c, event).accepted)
        self.assertEqual(self.sql(f"SELECT COUNT(*) FROM {store.TABLE}"), [(1,)])
        return CompanionState(self.own_db)

    def test_everything_earned_still_gives_no_permission(self):
        before = self.state.growth_snapshot()
        after = self.live(p.KINDS).growth_snapshot()
        shown = after.pop("progression")
        before.pop("progression")
        self.assertEqual(after, before)                     # stage, capabilities, skills, name
        self.assertEqual((shown["chapter"], shown["meaningful_days"], shown["next"]), ("ancient_v1", p.MAX_DAYS, None))
        self.assertEqual(shown["eligible"], list(p.ELIGIBILITY_IDS))
        self.assertTrue(all(m["earned"] for m in shown["milestones"]) and all(c["reached"] for c in shown["track"]))

    def test_what_can_be_reached_with_what_is_recorded_now(self):
        """Everything. And each kind that is said to be recorded has an endpoint or the chat that does it."""
        shown = self.live(store.RECORDED).growth_snapshot()["progression"]
        self.assertEqual((shown["chapter"], shown["eligible"]), ("ancient_v1", list(p.ELIGIBILITY_IDS)))
        self.assertTrue(all(m["possible"] for m in shown["milestones"]))
        text = (ROOT / "mindful" / "api" / "app.py").read_text(encoding="utf-8")
        begun = {p.Kind[name] for name in re.findall(r'_begin_owner_action\("(\w+)"\)', text)}
        self.assertEqual(begun | {p.Kind.CONVERSATION}, set(store.RECORDED))

    def test_a_kind_that_is_not_recorded_is_called_impossible(self):
        with patch.object(store, "RECORDED", store.RECORDED[:3]):
            shown = self.state.growth_snapshot()["progression"]
        self.assertEqual([m["id"] for m in shown["milestones"] if not m["possible"]],
                         ["ghost_nest_blueprint_v1", "mentor_v1", "legacy_export_v1"])

    def test_two_kinds_are_not_enough_for_elder(self):
        with patch.object(store, "RECORDED", store.RECORDED[:2]):
            shown = self.live(store.RECORDED).growth_snapshot()["progression"]
        self.assertEqual((shown["chapter"], shown["next"]["id"], shown["next"]["possible"], shown["next"]["kinds"]),
                         ("artisan_v1", "elder_v1", False, {"have": 2, "need": 3}))


if __name__ == "__main__":
    unittest.main()
