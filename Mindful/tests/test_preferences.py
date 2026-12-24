"""Learned preferences, on a throwaway database and with a clock the test sets.
No model, no MIND, no window. Run: python -m pytest tests/test_preferences.py"""
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import fresh_start  # noqa: E402
from mindful.memory import corrections, preferences  # noqa: E402
from mindful.memory.preferences import DAY, Moment, Preferences  # noqa: E402

NOON = time.mktime((2026, 3, 2, 12, 0, 0, 0, 0, -1))       # noon, so that a clock change never moves the date
TALKING = Moment(in_conversation=True)
WORK, PLAY, NIGHT = {"activity": "work"}, {"activity": "play"}, {"daypart": "night"}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = os.path.join(folder.name, "own.db")
        self.now, self.moment, self.gone = NOON, TALKING, set()
        self.book = corrections.Corrections(self.db)
        self.prefs = self.open()
        self.prefs.set_consent("talk", True)
        self.count = 0

    def open(self):
        return Preferences(self.book, self.db, clock=lambda: self.now, moment=lambda: self.moment, usable=lambda i: i not in self.gone)

    def ask_now(self, prefs=None):
        prefs = prefs or self.prefs
        question = prefs.next_question()
        return question and prefs.deliver(question)

    def see(self, value="short", **kwargs):
        self.count += 1
        given = {"source": "OWNER_ACTION", "activity": f"session {self.count}", "event": f"event {self.count}", **kwargs}
        ticket = given.pop("ticket") if "ticket" in given else self.prefs.ticket("talk")
        return self.prefs.observe(ticket, given.pop("subject", "reply_length"), value, **given)

    def see_on_days(self, days, value="short", **kwargs):
        for i in range(days):
            if i:
                self.now += DAY
            self.assertEqual(self.see(value, **kwargs), "counted")

    def value(self, context=None, session=None):
        choice = self.prefs.choose("reply_length", context, session)
        return choice.value, choice.why


class EvidenceTest(Base):
    def test_one_session_counts_once_and_three_days_are_provisional(self):
        self.assertEqual([self.see(activity="chat") for _ in range(20)], ["counted"] + ["same activity"] * 19)
        self.assertEqual(self.value(), ("normal", "default"))
        for _ in range(5):                                     # more sessions, same day
            self.see()
        self.assertEqual(self.value(), ("normal", "default"))
        self.now += DAY
        self.see()
        self.assertEqual(self.value(), ("normal", "default"))
        self.now += DAY
        self.see()
        self.assertEqual(self.value(), ("short", "provisional"))

    def test_three_days_too_far_apart(self):
        for _ in range(3):
            self.see()
            self.now += 7 * DAY                                # first and last are 14 days apart
        self.assertEqual(self.value(), ("normal", "default"))

    def test_the_same_event_again_after_a_restart(self):
        self.see(event="click 1", activity="run 1")
        self.now += DAY
        self.prefs = self.open()
        self.assertEqual(self.see(event="click 1", activity="run 2", at=NOON), "repeated")

    def test_what_the_companion_wrote_itself_is_no_evidence(self):
        self.see_on_days(2)
        self.now += DAY
        for source in ("INNER_MONOLOGUE", "SELF_NOTED", "SYSTEM_INFERRED", "VISUAL_OBSERVATION", "BELIEF"):
            self.assertEqual(self.see(source=source), "not evidence")
        self.assertEqual(self.value(), ("normal", "default"))

    def test_mixed_signals(self):
        self.see(activity="chat")
        self.assertEqual(self.see("detailed", activity="chat"), "contradictory")
        self.assertEqual(self.see(activity="chat"), "contradictory")
        self.now += DAY
        self.see_on_days(3)
        self.assertEqual(self.value(), ("short", "provisional"))
        self.see("detailed"), self.see("detailed")             # 3 of 5: no longer clear
        self.assertEqual(self.value(), ("normal", "default"))

    def test_it_expires_without_new_evidence(self):
        self.see_on_days(3)
        self.now += 29 * DAY
        self.assertEqual(self.value(), ("short", "provisional"))
        self.now += 2 * DAY
        self.assertEqual(self.value(), ("normal", "default"))

    def test_erased_and_corrected_memories(self):
        for i in (1, 2, 3):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i, activity=f"chat {i}", event=f"message {i}")
        waiting = self.prefs.choose("reply_length")
        self.book.note_set_aside([2])                          # a correction hides it...
        self.assertEqual(self.value(), ("normal", "default"))
        self.assertFalse(self.prefs.still(waiting))            # so what was waiting is cancelled
        self.book.forget_set_aside([2])                        # ...and is undone
        self.assertEqual(self.value(), ("short", "provisional"))
        self.assertTrue(self.prefs.still(waiting))
        self.assertEqual(self.prefs.memories_gone([2]), 1)
        self.assertEqual(self.value(), ("normal", "default"))
        self.assertEqual(self.see(source="USER_STATED", memory_id=9, activity="chat 2", event="message 2"), "repeated")
        self.assertEqual(self.value(), ("normal", "default"))

    def test_an_activity_counts_while_something_in_it_supports_it(self):
        for i in (1, 2, 3):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i, activity=f"chat {i}")
        self.assertEqual(self.see(source="USER_STATED", memory_id=30, activity="chat 3"), "same activity")
        self.prefs.memories_gone([3])                          # the first of two
        learned = self.prefs.overview()["learned"][0]
        self.assertEqual((learned["observations"], learned["days"]), (3, 3))
        self.assertEqual([e["memory_id"] for e in learned["evidence"]], [1, 2, 30])
        self.prefs.memories_gone([30])                         # and the last
        self.assertEqual(self.value(), ("normal", "default"))

    def test_what_happens_in_one_context_says_nothing_in_general(self):
        self.see_on_days(5, context=WORK)
        self.assertEqual(self.value(WORK), ("short", "provisional"))
        self.assertEqual(self.value({"activity": "play"}), ("normal", "default"))
        self.assertEqual(self.value(), ("normal", "default"))

    def test_clearing_the_evidence(self):
        self.see_on_days(5)
        self.prefs.answer(self.ask_now().id, "yes")
        self.see_on_days(3, "plain", subject="tone")
        self.prefs.clear_evidence("tone")
        self.assertEqual(self.prefs.choose("tone").why, "default")
        self.prefs.clear_evidence("reply_length")
        said, = self.prefs.overview()["said"]                  # the owner's yes stands by itself
        self.assertEqual((said["value"], said["days"], said["observations"], said["first"], said["last"]), ("short", None, None, None, None))
        self.assertEqual(self.value(), ("short", "accepted"))

    def test_erasing_what_an_accepted_preference_came_from(self):
        for i in range(1, 6):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i)
        self.prefs.answer(self.ask_now().id, "yes")
        self.prefs.memories_gone([2])
        self.assertEqual(self.value(), ("short", "accepted"))
        self.assertIsNone(self.prefs.overview()["said"][0]["days"])

    def test_a_fact_from_a_memory_needs_that_memory(self):
        with self.assertRaises(ValueError):
            self.see(source="USER_STATED")
        self.gone = {7}                                        # a new ticket does not help
        self.assertEqual(self.see(source="USER_STATED", memory_id=7), "source gone")
        self.assertEqual(self.see(source="OWNER_ACTION", memory_id=7), "source gone")
        self.assertEqual(self.see(source="USER_STATED", memory_id=8), "counted")
        self.prefs = Preferences(self.book, self.db, clock=lambda: self.now)       # nobody to ask about it
        self.assertEqual(self.see(source="USER_STATED", memory_id=8), "source gone")

    def test_only_known_words_and_no_text_in_the_file(self):
        for subject, value in (("may_delete_files", "yes"), ("reply_length", "I have an illness")):
            with self.assertRaises(ValueError) as caught:
                self.see(value, subject=subject)
            self.assertNotIn("illness", str(caught.exception))
        with self.assertRaises(ValueError):
            self.see(context={"app": "secret"})
        self.see(activity="secret session", event="secret message")
        for file in Path(self.db).parent.iterdir():
            self.assertNotIn(b"secret", file.read_bytes(), file.name)

    def test_more_talking_needs_a_yes(self):
        self.see_on_days(3, "more", subject="speaking_up")
        self.assertEqual(self.prefs.choose("speaking_up").value, "normal")
        self.now += DAY
        self.see_on_days(2, "more", subject="speaking_up")
        question = self.ask_now()
        self.assertTrue(self.prefs.answer(question.id, "yes"))
        self.assertEqual(self.prefs.choose("speaking_up").value, "more")

    def test_wrong_times(self):
        self.assertEqual(self.see(at=NOON - DAY), "wrong time")          # from before the consent
        self.assertEqual(self.see(at=NOON + DAY), "wrong time")
        self.now += 40 * DAY
        self.assertEqual(self.see(at=NOON + DAY), "wrong time")          # too late


class ConsentTest(Base):
    def test_off_until_turned_on(self):
        self.assertIsNone(self.prefs.ticket("routine"))
        self.assertEqual(self.prefs.observe(None, "good_moment", "evening", source="PC_SIGNAL", activity="a", event="e"), "no consent")

    def test_withdrawing_stops_everything_that_was_learned(self):
        self.prefs.say("tone", "plain")
        self.see_on_days(5)
        question = self.ask_now()
        ticket = self.prefs.ticket("talk")
        self.prefs.set_consent("talk", False)
        self.assertEqual(self.value(), ("normal", "default"))
        self.assertEqual(self.see(ticket=ticket), "no consent")
        self.assertIsNone(self.prefs.ticket("talk"))
        self.assertFalse(self.prefs.answer(question.id, "yes"))
        self.now += 1
        self.prefs.set_consent("talk", True)
        self.assertFalse(self.prefs.answer(question.id, "yes"))          # it does not come back to life
        self.assertEqual(self.see(ticket=ticket), "outdated")            # work from before stays void
        self.assertEqual(self.value(), ("normal", "default"))            # and it starts from nothing
        self.assertEqual(self.prefs.choose("tone").value, "plain")       # but the owner did say this

    def test_a_question_that_waited_is_not_shown_after_withdrawing(self):
        self.see_on_days(5)
        waiting = self.prefs.next_question()
        self.prefs.set_consent("talk", False)
        self.assertIsNone(self.prefs.deliver(waiting))
        self.now += 1
        self.prefs.set_consent("talk", True)
        self.assertIsNone(self.prefs.deliver(waiting))

    def test_a_correction_or_a_fresh_start_voids_work_in_progress(self):
        ticket = self.prefs.ticket("talk")
        self.book.add("my cat is called Max")
        self.assertEqual(self.see(ticket=ticket), "outdated")
        ticket = self.prefs.ticket("talk")
        fresh_start.wipe(Path(self.db), fresh_start.PERMISSIONS | fresh_start.COMPANION)
        self.assertEqual(self.see(ticket=ticket), "outdated")
        self.prefs = self.open()
        self.prefs.set_consent("talk", True)
        self.assertNotEqual(self.prefs.ticket("talk").generation, ticket.generation)
        self.assertEqual(self.see(ticket=ticket), "outdated")
        self.assertEqual(self.see(), "counted")


class PrecedenceTest(Base):
    def test_the_owner_wins_from_what_was_learned(self):
        self.see_on_days(3)
        first = self.prefs.say("reply_length", "detailed")
        self.assertEqual(self.value(), ("detailed", "stated"))
        self.prefs.say("reply_length", "normal", WORK)
        self.assertEqual(self.value(WORK), ("normal", "stated"))         # the more specific one
        self.assertEqual(self.value({"activity": "play"}), ("detailed", "stated"))
        self.assertTrue(self.prefs.forget(first))
        self.assertFalse(self.prefs.forget(first))
        self.assertEqual(self.value(), ("normal", "default"))            # and the old guess doesn't return
        self.assertEqual(self.value(WORK), ("normal", "stated"))

    def test_forgotten_is_forgotten(self):
        self.see_on_days(5)
        self.prefs.answer(self.ask_now().id, "yes")
        ticket = self.prefs.ticket("talk")
        before = self.now
        self.now += 60
        self.prefs.forget(self.prefs.choose("reply_length").row)
        for _ in range(2):                                               # also after a restart
            self.assertEqual(self.value(), ("normal", "default"))
            self.now += 15 * DAY                                         # past the pause between questions
            self.assertIsNone(self.prefs.next_question())
            self.prefs = self.open()
            self.assertEqual(self.see(at=before), "cleared by owner")    # it was still on its way
            self.now -= 14 * DAY
        self.assertEqual(self.see(ticket=ticket), "cleared by owner")    # looked at before, reported after
        self.see_on_days(3)                                              # new behaviour does count
        self.assertEqual(self.value(), ("short", "provisional"))

    def test_forgetting_reaches_this_context_and_narrower_ones_only(self):
        self.see_on_days(3, context=WORK)
        self.see_on_days(3)
        row = self.prefs.say("reply_length", "detailed", WORK)
        self.prefs.forget(row)
        self.assertEqual(self.value(WORK), ("short", "provisional"))     # from the general one
        self.assertEqual(self.prefs.choose("reply_length", WORK).context, "")
        self.prefs.forget(self.prefs.say("reply_length", "detailed"))
        self.assertEqual(self.value(WORK), ("normal", "default"))

    def test_what_was_agreed_for_a_context_outlives_the_general_one(self):
        self.see_on_days(5, context=WORK)
        self.assertTrue(self.prefs.answer(self.ask_now().id, "yes"))
        self.prefs.say("reply_length", "detailed", PLAY)
        general = self.prefs.say("reply_length", "normal")
        steps = (lambda: self.prefs.forget(general), lambda: self.prefs.clear_evidence("reply_length"),
                 lambda: self.prefs.set_consent("talk", False))
        for step in steps:
            step()
            self.assertEqual(self.value(WORK), ("short", "accepted"))
            self.assertEqual(self.value(PLAY), ("detailed", "stated"))
            self.assertEqual(self.value(), ("normal", "default"))
        self.assertTrue(self.prefs.forget(self.prefs.choose("reply_length", WORK).row))      # each by itself
        self.assertEqual(self.value(WORK), ("normal", "default"))
        self.assertEqual(self.value(PLAY), ("detailed", "stated"))

    def test_ending_a_temporary_instruction_leaves_the_rest(self):
        self.see_on_days(3)
        self.prefs.forget(self.prefs.say("reply_length", "detailed", session="s"))
        self.assertEqual(self.value(session="s"), ("short", "provisional"))

    def test_contexts_that_only_overlap(self):
        """A later preference overrules a correction only when its context contains it."""
        both = {**PLAY, **NIGHT}
        self.prefs.correct("reply_length", "detailed", "short", PLAY)
        self.prefs.say("reply_length", "detailed", NIGHT)
        self.assertEqual(self.value(both), ("short", "correction"))
        self.assertEqual(self.value(NIGHT), ("detailed", "stated"))
        self.prefs.say("reply_length", "normal", both)
        self.assertEqual(self.value(both), ("normal", "stated"))         # contains it
        self.assertEqual(self.value({**PLAY, "daypart": "morning"}), ("short", "correction"))

    def test_a_later_wider_preference_leaves_a_narrower_correction(self):
        both = {**PLAY, **NIGHT}
        self.prefs.correct("reply_length", "detailed", "short", both)
        self.prefs.say("reply_length", "detailed", PLAY)
        self.assertEqual(self.value(both), ("short", "correction"))
        self.assertEqual(self.value(PLAY), ("detailed", "stated"))

    def test_more_conditions_are_not_more_specific_by_themselves(self):
        with patch.dict(preferences.CONTEXTS, {"sound": {"headphones": "with headphones on"}}):
            self.prefs.correct("reply_length", "detailed", "short", PLAY)
            self.prefs.say("reply_length", "detailed", {**NIGHT, "sound": "headphones"})
            self.assertEqual(self.value({**PLAY, **NIGHT, "sound": "headphones"}), ("short", "correction"))

    def test_two_equal_ones_that_contradict_each_other(self):
        both = {**PLAY, **NIGHT}
        self.prefs.say("reply_length", "short", PLAY)
        self.prefs.say("reply_length", "detailed", NIGHT)
        self.assertEqual(self.value(both), ("normal", "conflict"))
        self.assertEqual((self.value(PLAY), self.value(NIGHT)), (("short", "stated"), ("detailed", "stated")))
        self.prefs.say("reply_length", "short", both)                    # the owner settles it
        self.assertEqual(self.value(both), ("short", "stated"))
        self.prefs.correct("tone", "warm", "plain", PLAY)
        self.prefs.correct("tone", "plain", context=NIGHT)
        self.assertEqual(self.prefs.choose("tone", both).why, "conflict")
        self.assertNotEqual(self.prefs.choose("tone", both).value, "plain")
        self.prefs.say("speaking_up", "less", PLAY)
        self.prefs.say("speaking_up", "less", NIGHT)                     # these agree
        self.assertEqual(self.prefs.choose("speaking_up", both).value, "less")

    def test_for_now_and_then_back(self):
        self.prefs.say("reply_length", "detailed")
        self.prefs.say("reply_length", "short", until=self.now + 3600)
        self.assertEqual(self.value(), ("short", "temporary"))
        self.now += 3601
        self.assertEqual(self.value(), ("detailed", "stated"))
        self.prefs.say("reply_length", "normal", session="s1")
        self.assertEqual(self.value(session="s1"), ("normal", "temporary"))
        self.assertEqual(self.value(session="s2"), ("detailed", "stated"))
        self.prefs.say("reply_length", "short")                          # for good, so also from now on
        self.assertEqual(self.value(session="s1"), ("short", "stated"))

    def test_a_correction_and_what_was_said_later(self):
        self.prefs.say("reply_length", "short", WORK)
        self.prefs.correct("reply_length", "short", "detailed")
        self.assertEqual(self.value(WORK), ("detailed", "correction"))   # over something older
        self.prefs.say("reply_length", "short", WORK)
        self.assertEqual(self.value(WORK), ("short", "stated"))          # but not over something newer
        self.assertEqual(self.value(), ("detailed", "correction"))

    def test_denied_without_an_alternative(self):
        self.see_on_days(3)
        self.prefs.correct("tone", "plain")
        self.assertEqual(self.prefs.choose("tone").value, "warm")
        self.prefs.correct("reply_length", "normal")                     # even the default can be wrong
        self.assertEqual(self.value(), ("short", "provisional"))
        row = self.prefs.correct("reply_length", "short")
        self.assertEqual(self.value(), ("detailed", "default"))
        self.prefs.forget(row)
        self.assertEqual(self.value(), ("short", "default"))             # "normal" is still wrong; nothing was learned

    def test_two_corrections_of_which_one_is_undone(self):
        self.prefs.say("reply_length", "normal")
        older = self.book.add("they like short replies best", "They like detailed replies")
        newer = self.book.add("they like detailed replies best", "They like short replies")
        self.prefs.correct("reply_length", "short", "detailed", correction_id=older["id"])
        self.prefs.correct("reply_length", "detailed", "short", correction_id=newer["id"])
        self.assertEqual(self.value(), ("short", "correction"))
        self.book.undo(newer["id"])
        self.assertEqual(self.value(), ("detailed", "correction"))
        self.book.undo(older["id"])
        self.assertEqual(self.value(), ("normal", "stated"))

    def test_erasing_the_correction_keeps_what_the_owner_meant(self):
        self.see_on_days(3)
        made = self.book.add("they like short replies best")
        self.prefs.correct("reply_length", "short", correction_id=made["id"])
        with self.book.changing, closing(sqlite3.connect(self.db)) as c, c:
            self.assertTrue(self.book.scrub_within(c, made["id"]))
            self.prefs.release_within(c, made["id"])
        self.book.reload()
        self.assertEqual(self.book.all(), [])
        self.assertEqual(self.value(), ("normal", "default"))


class QuestionTest(Base):
    def test_asked_once_and_confirmed(self):
        self.see_on_days(4)
        self.assertIsNone(self.ask_now())
        self.now += DAY
        self.see()
        question = self.ask_now()
        self.assertEqual((question.value, question.answers), ("short", ("yes", "no", "sometimes", "never")))
        self.assertIn("On 5 days since 2 ", question.text)
        self.assertTrue(self.prefs.answer(question.id, "yes"))
        self.assertFalse(self.prefs.answer(question.id, "no"))           # a second click changes nothing
        self.now += 200 * DAY
        self.assertEqual(self.open().choose("reply_length").why, "accepted")
        said = self.prefs.overview()["said"][0]
        self.assertEqual((said["days"], said["first"], said["last"]), (5, "2026-03-02", "2026-03-06"))

    def test_never_at_a_bad_moment(self):
        self.see_on_days(5)
        waiting = self.prefs.next_question()
        self.assertIsNone(waiting.id)
        for moment in (Moment(), *(Moment(in_conversation=True, **{k: True}) for k in ("gaming", "focused", "asleep", "quiet_hours"))):
            self.moment = moment
            self.assertIsNone(self.prefs.next_question())
            self.assertIsNone(self.prefs.deliver(waiting))               # chosen before, but the game has started
            self.assertIsNone(self.open().deliver(waiting))              # nor after a restart
        self.moment = TALKING
        self.assertIsNotNone(self.prefs.deliver(waiting))                # and trying did not use it up
        self.assertIsNone(self.prefs.deliver(waiting))                   # showing it did
        self.assertIsNone(Preferences(self.book, self.db, clock=lambda: self.now + 20 * DAY).next_question())    # nobody told it the moment

    def test_a_restart_with_an_open_question_and_no_consent(self):
        """C08"""
        self.see_on_days(5)
        found, shown = self.prefs.next_question(), self.ask_now()
        self.prefs.set_consent("talk", False)
        self.prefs = self.open()
        self.now += 20 * DAY                                             # well past the rest after a question
        self.assertIsNone(self.prefs.next_question())
        self.assertIsNone(self.prefs.deliver(found))
        self.assertFalse(self.prefs.answer(shown.id, "yes"))

    def test_a_game_between_finding_and_showing_a_question(self):
        """G03: it doesn't count as asked either."""
        self.see_on_days(5)
        found = self.prefs.next_question()
        self.moment = Moment(in_conversation=True, gaming=True)
        self.assertIsNone(self.prefs.deliver(found))
        self.moment = TALKING
        self.assertIsNotNone(self.ask_now())                             # the one of today was not used up

    def test_silence_is_no_yes_and_is_left_alone(self):
        self.see_on_days(5)
        self.assertIsNotNone(self.ask_now())
        self.assertEqual(self.value(), ("short", "provisional"))
        self.now += 13 * DAY
        self.assertIsNone(self.ask_now())
        self.now += 2 * DAY
        self.assertIsNotNone(self.ask_now())

    def test_at_most_one_a_day_and_two_a_week(self):
        self.prefs.set_consent("routine", True)
        for i in range(5):
            self.now += DAY
            self.see("short"), self.see("plain", subject="tone"), self.see("less", subject="speaking_up")
        self.assertIsNotNone(self.ask_now())
        self.assertIsNone(self.ask_now())
        self.now += DAY
        self.assertIsNotNone(self.ask_now(self.open()))
        self.now += 2 * DAY
        self.assertIsNone(self.ask_now())
        self.now += 5 * DAY
        self.assertIsNotNone(self.ask_now())

    def ask(self, **kwargs):
        self.see_on_days(5, **kwargs)
        return self.ask_now()

    def test_no_lasts_ninety_days_and_a_restart(self):
        self.assertTrue(self.prefs.answer(self.ask().id, "no"))
        self.prefs = self.open()
        self.assertEqual(self.value(), ("normal", "default"))
        self.assertEqual(self.see(), "refused by owner")
        self.assertEqual(self.see(context=WORK), "refused by owner")
        self.now += 91 * DAY
        self.assertEqual(self.see(at=self.now - 5 * DAY), "refused by owner")     # that was within the 90 days
        self.see_on_days(2)
        self.assertEqual(self.value(), ("normal", "default"))            # nothing from before is left
        self.now += DAY
        self.see()
        self.assertEqual(self.value(), ("short", "provisional"))

    def test_a_late_observation_for_a_narrower_context(self):
        """It has a new ticket, but was seen before the owner turned the general guess down."""
        for turn_down, answer in ((lambda q: self.prefs.answer(q.id, "no"), "refused by owner"),
                                  (lambda q: self.prefs.clear_evidence("reply_length"), "cleared by owner")):
            with self.subTest(answer=answer):
                self.setUp()
                question = self.ask()
                self.now += 60
                before = self.now
                self.now += 60
                turn_down(question)
                self.now += 60
                self.assertEqual(self.see(context=WORK, at=before), answer)
                self.assertEqual(self.see(context={**WORK, **NIGHT}, at=before), answer)
                self.assertEqual(self.value(WORK), ("normal", "default"))

    def test_never_holds_until_it_is_taken_back(self):
        self.assertTrue(self.prefs.answer(self.ask().id, "never"))
        self.now += 1000 * DAY
        self.assertEqual(self.see(), "refused by owner")
        self.assertTrue(self.prefs.ask_again("reply_length", "short"))
        self.assertEqual(self.see(at=self.now - DAY), "refused by owner")
        self.assertEqual(self.see(), "counted")

    def test_only_sometimes_leaves_room_for_when(self):
        self.assertTrue(self.prefs.answer(self.ask().id, "sometimes"))
        self.assertEqual(self.see(), "refused by owner")
        self.now += DAY
        question = self.ask(context=WORK)
        self.assertIn("while you work", question.text)
        self.prefs.answer(question.id, "yes")
        self.assertEqual(self.value(WORK), ("short", "accepted"))
        self.assertEqual(self.value(), ("normal", "default"))

    def test_a_question_that_lost_its_ground(self):
        for i in range(1, 6):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i)
        question = self.ask_now()
        self.prefs.memories_gone([3])
        self.assertFalse(self.prefs.answer(question.id, "yes"))
        self.assertEqual(self.prefs.overview()["said"], [])
        self.assertEqual(self.value(), ("short", "provisional"))         # 4 days are left: still a guess
        self.assertFalse(self.prefs.answer(question.id, "yes"))          # a second try doesn't help

    def test_a_correction_between_asking_and_answering(self):
        question = self.ask()
        self.prefs.correct("reply_length", "short")
        self.assertFalse(self.prefs.answer(question.id, "yes"))
        self.assertEqual(self.value(), ("normal", "default"))

    def test_a_set_aside_memory_between_asking_and_answering(self):
        for i in range(1, 6):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i)
        question = self.ask_now()
        self.book.note_set_aside([5])
        self.assertFalse(self.prefs.answer(question.id, "yes"))
        self.assertEqual(self.prefs.overview()["said"], [])

    def test_the_evidence_turns_before_the_answer(self):
        question = self.ask()
        self.see("detailed"), self.see("detailed")                       # 5 of 7 is less than 75%
        self.assertFalse(self.prefs.answer(question.id, "yes"))
        self.assertEqual(self.value(), ("normal", "default"))

    def test_taking_a_while_to_answer_is_fine(self):
        for day in (0, 26, 27, 28, 29):                                  # just within 30 days
            self.now = NOON + day * DAY
            self.see()
        question = self.ask_now()
        self.assertIsNotNone(question)
        self.now += 5 * DAY                                              # the first day is out of the window by now
        self.assertTrue(self.prefs.answer(question.id, "yes"))

    def test_no_counts_even_when_the_evidence_is_gone(self):
        for i in range(1, 6):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i)
        question = self.ask_now()
        self.prefs.memories_gone([1, 2, 3])
        self.assertTrue(self.prefs.answer(question.id, "never"))
        self.assertEqual(self.see(), "refused by owner")

    def test_a_question_can_be_answered_for_seven_days(self):
        for reply in preferences.ANSWERS:
            with self.subTest(reply=reply):
                self.setUp()
                question = self.ask()
                self.assertEqual(question.until, self.now + 7 * DAY)
                self.now = question.until
                self.assertFalse(self.prefs.answer(question.id, reply))
                self.assertEqual(self.prefs.overview()["said"], [])
                self.assertEqual(self.value(), ("short", "provisional"))    # too late is not a "no"
                self.assertEqual(self.see(), "counted")
                self.now += 7 * DAY                                      # 14 days after it was shown
                self.assertIsNotNone(self.ask_now())
        self.setUp()
        question = self.ask()
        self.now = question.until - 1
        self.assertTrue(self.prefs.answer(question.id, "yes"))

    def test_the_seven_days_start_when_it_is_shown(self):
        self.see_on_days(5)
        waiting = self.prefs.next_question()
        self.now += 5 * DAY
        question = self.prefs.deliver(waiting)
        self.assertEqual(question.until, self.now + 7 * DAY)
        self.now += 6 * DAY
        self.assertTrue(self.prefs.answer(question.id, "yes"))

    def test_an_erased_memory_is_left_out_of_a_yes(self):
        for i in range(1, 7):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i)
        question = self.ask_now()
        self.prefs.memories_gone([2])                                    # 5 days are left, which is enough
        self.assertTrue(self.prefs.answer(question.id, "yes"))
        self.assertEqual(self.prefs.overview()["said"][0]["days"], 5)

    def test_no_brings_no_observations_back(self):
        for i in range(1, 6):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i)
        question = self.ask_now()
        self.prefs.memories_gone([1, 2, 3])
        self.assertTrue(self.prefs.answer(question.id, "no"))
        self.assertEqual(self.prefs.overview()["learned"], [])
        with closing(sqlite3.connect(self.db)) as c:     # of the erased ones only the emptied rows, against repeating
            self.assertEqual(c.execute("SELECT DISTINCT void, value, memory_id FROM learning_evidence").fetchall(), [(1, "", None)])
        self.assertEqual(self.see(), "refused by owner")

    def test_a_late_no_leaves_what_the_owner_said_since(self):
        question = self.ask()
        self.prefs.say("reply_length", "short")
        for reply in ("no", "never", "sometimes"):
            self.assertFalse(self.prefs.answer(question.id, reply))
        self.assertEqual(self.value(), ("short", "stated"))

    def test_no_in_general_leaves_what_was_agreed_for_a_context(self):
        self.see_on_days(5, context=WORK)
        self.assertTrue(self.prefs.answer(self.ask_now().id, "yes"))
        self.now += DAY
        question = self.ask()                                            # now in general
        self.prefs.say("reply_length", "short", PLAY)                    # said while it was open
        self.assertTrue(self.prefs.answer(question.id, "no"))
        self.assertEqual(self.value(WORK), ("short", "accepted"))
        self.assertEqual(self.value(PLAY), ("short", "stated"))
        self.assertEqual(self.value(), ("normal", "default"))
        self.assertEqual({r["days"] for r in self.prefs.overview()["said"]}, {None})     # that evidence is gone

    def test_no_answer_survives_a_change_of_consent(self):
        for reply in preferences.ANSWERS:
            with self.subTest(reply=reply):
                self.setUp()
                question = self.ask()
                self.prefs.set_consent("talk", False)
                self.now += 1
                self.prefs.set_consent("talk", True)
                self.now += 1
                self.assertFalse(self.prefs.answer(question.id, reply))
                self.assertEqual(self.prefs.overview()["said"], [])
                self.assertEqual(self.see(), "counted")                  # so nothing is held back either

    def test_two_workers_show_a_question_at_the_same_time(self):
        for _ in range(5):
            self.now += DAY
            self.see("short"), self.see("plain", subject="tone")
        first = self.prefs.next_question()
        other = preferences.Question("tone" if first.subject == "reply_length" else "reply_length",
                                     "plain" if first.subject == "reply_length" else "short", "", "")
        # A lock of its own for the second worker, so that only the database keeps them apart.
        second = Preferences(corrections.Corrections(self.db), self.db, clock=lambda: self.now, moment=lambda: self.moment)
        for questions in ((first, first), (first, other)):
            with self.subTest(same=questions[0] is questions[1]):
                with closing(sqlite3.connect(self.db)) as c, c:
                    c.execute("DELETE FROM preference_questions")
                start, results = threading.Barrier(2), []

                def show(prefs, question):
                    start.wait(timeout=10)
                    results.append(prefs.deliver(question))

                workers = [threading.Thread(target=show, args=pair, daemon=True) for pair in zip((self.prefs, second), questions)]
                for thread in workers:
                    thread.start()
                for thread in workers:
                    thread.join(timeout=20)
                self.assertEqual(len(results), 2)
                self.assertEqual(sum(r is not None for r in results), 1)
                with closing(sqlite3.connect(self.db)) as c:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM preference_questions").fetchone()[0], 1)

    def test_two_answers_at_the_same_time(self):
        question = self.ask()
        start, results = threading.Barrier(2), []

        def click(prefs):
            start.wait(timeout=10)
            results.append(prefs.answer(question.id, "yes"))

        clicks = [threading.Thread(target=click, args=(prefs,), daemon=True) for prefs in (self.prefs, self.open())]
        for thread in clicks:
            thread.start()
        for thread in clicks:
            thread.join(timeout=20)
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(self.prefs.overview()["said"]), 1)

    def test_nothing_is_asked_that_the_owner_already_settled(self):
        self.prefs.say("reply_length", "detailed")
        self.assertIsNone(self.ask())


class StorageTest(Base):
    def test_overview_shows_what_it_rests_on(self):
        for i in (11, 12, 13):
            self.now += DAY
            self.see(source="USER_STATED", memory_id=i)
        seen = self.prefs.overview()
        self.assertEqual(seen["consent"], {"routine": False, "talk": True})
        self.assertEqual([e["memory_id"] for e in seen["learned"][0]["evidence"]], [11, 12, 13])
        self.assertEqual((seen["learned"][0]["days"], seen["learned"][0]["may_ask"]), (3, False))

    def test_all_or_nothing(self):
        """A failure halfway leaves the question open and stores no answer."""
        self.see_on_days(5)
        question = self.ask_now()
        with patch.object(Preferences, "_state", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.OperationalError):
                self.prefs.answer(question.id, "yes")
        self.assertEqual(self.value(), ("short", "provisional"))
        self.assertTrue(self.prefs.answer(question.id, "yes"))

    def test_old_rows_are_cleared_away(self):
        self.see()
        self.now += (preferences.KEEP_DAYS + 1) * DAY
        self.see()
        with closing(sqlite3.connect(self.db)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM learning_evidence").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
