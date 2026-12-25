"""What the owner found of one exact curiosity question, from the tick that asks it to the
choice of a later one. The real loop, event stream, endpoint and database file; the clock,
the memories, the game check and the model are made up. No Ollama, no window.
Run: python -m pytest tests/test_curiosity_feedback.py"""
import asyncio
import io
import json
import os
import queue
import random
import sqlite3
import sys
import threading
import unittest
from contextlib import closing, redirect_stdout
from dataclasses import astuple, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_curiosity as old  # noqa: E402  (as a module, so that its tests don't run twice)
from mindful.api import app as api  # noqa: E402
from mindful.companion import personality as p  # noqa: E402
from mindful.core import config, gpu, growth  # noqa: E402
from mindful.core.state import CompanionState  # noqa: E402
from mindful.memory import corrections, curiosity, preferences  # noqa: E402
from mindful.perception import loop as loop_mod, window  # noqa: E402

LIGHTHOUSE, GARDEN, PIANO, swap = old.LIGHTHOUSE, old.GARDEN, old.PIANO, old.swap
# 4 of 9 words in common: just too few for the old cue to win by itself
FIRST = "amber birch cedar delta ember flint"
LATER = "amber birch cedar delta grove hazel ivory"
UNKNOWN = "A" * 32


class Part(bytes):
    """A piece of a request that tells when it is copied onto what came before."""
    copied = None

    def __radd__(self, before):
        self.copied.append(len(self))
        return bytes(before) + bytes(self)


def post(body, headers=None, parts=None):
    """(status, body) of the endpoint, through the whole app. parts: instead of body, what
    arrives piece by piece; those that were read are taken out of it."""
    sent, raw = [], body if isinstance(body, bytes) else json.dumps(body).encode()

    async def receive():
        if parts is not None:
            return {"type": "http.request", "body": parts.pop(0), "more_body": bool(parts)} if parts else {"type": "http.disconnect"}
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message):
        sent.append(message)

    path = "/api/curiosity/feedback"
    headers = {"Host": "localhost:7433", "Content-Type": "application/json", **(headers or {})}
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "path": path,
             "raw_path": path.encode(), "query_string": b"", "root_path": "", "scheme": "http",
             "server": ("127.0.0.1", 7433), "client": ("127.0.0.1", 5000),
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    asyncio.run(api.app(scope, receive, send))
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:]).decode()


class Base(old.Base):
    def setUp(self):
        self.age = 0.0
        super().setUp()
        self.events, self.answer = queue.Queue(), lambda: "How are the doors now?"
        swap(self, p, "_chats", 0)
        swap(self, p, "_chat_ended", None)
        p._conversation_active.clear()
        swap(self, api, "_mind_bridge", self.bridge)
        swap(self, api, "_event_queue", self.events)
        self.model = swap(self, p, "llm_post", MagicMock(side_effect=self.reply))
        swap(self, gpu, "surely_no_game", MagicMock(return_value=True))
        self.gaming = swap(self, gpu, "gaming", MagicMock(return_value=False))
        swap(self, window, "get", lambda: SimpleNamespace(present=True, away=False))
        self.state = MagicMock()
        self.state.get.return_value = {"xp_total": old.JUVENILE, "is_hatched": 1, "name": "Lantern", "species": "wraith",
                                       "mood": "content", "fatigue": 0}
        self.loop = loop_mod.PerceptionLoop(self.state, self.bridge, self.events, autonomy=MagicMock())
        self.loop.running = True

    def start(self):
        self.wonder = curiosity._instance = curiosity.Curiosity(self.book, self.db, lambda: self.now, lambda: self.now + self.age)

    def reply(self, url, *, json, **kwargs):
        text = self.answer()
        return MagicMock(json=lambda: {"response": text})

    def tick(self):
        with redirect_stdout(io.StringIO()):
            self.loop._check_curiosity()

    def shown(self):
        """What the event stream gives the window now, or None."""
        async def one():
            stream = (await api.sse_events()).body_iterator
            await stream.__anext__()                        # CONNECTED
            got = await stream.__anext__()
            await stream.aclose()
            return got
        got = asyncio.run(one())
        return json.loads(got[len("data: "):]) if got.startswith("data: ") else None

    def question(self, text=LIGHTHOUSE, later=1.0):
        """(number of the memory, handle), asked and shown."""
        number = self.said(text, later)
        self.tick()
        return number, self.shown()["feedback"]

    def rate(self, handle, choice="positive"):
        return post({"handle": handle, "choice": choice})[0]

    def progress(self):
        return {i: cue.progress for i, cue in self.kept()[1].items() if cue.progress}

    def rows(self):
        return dict(self.sql("SELECT key, value FROM learning_state"))

    def write(self, key, value):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("INSERT OR REPLACE INTO learning_state VALUES (?,?)", (key, value))


class PolicyTest(unittest.TestCase):
    NOW = 1000 * curiosity.DAY

    def cue(self, number, progress=0.0, novelty=1.0, exposure=0.0, at=NOW):
        return curiosity.Cue(number, "then", novelty, exposure, progress, at, 0.0)

    def test_a_step_up_and_a_step_down(self):
        value, seen = 0.0, []
        for _ in range(500):
            value = curiosity.rated(value, True)
            seen.append(value)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[0], 1 - (1 - curiosity.WORTH))
        self.assertLessEqual(seen[-1], 1)
        self.assertLess(curiosity.rated(0.6, False), 0.6)
        self.assertEqual(curiosity.rated(0.0, False), 0.0)          # never makes any
        for _ in range(20):
            value = curiosity.rated(value, False)
        self.assertEqual(value, 0.0)

    def test_only_between_what_is_interesting_enough(self):
        rated, plain = self.cue(1, 1.0, novelty=0.60), self.cue(2, novelty=0.65)
        self.assertEqual(curiosity.best({1: rated, 2: plain}, self.NOW).memory_id, 1)
        self.assertEqual(curiosity.best({1: replace(rated, progress=0.0), 2: plain}, self.NOW).memory_id, 2)
        below = self.cue(1, 1.0, novelty=curiosity.THRESHOLD - 0.01)
        self.assertGreater(curiosity.rank(below, self.NOW), curiosity.THRESHOLD)
        self.assertIsNone(curiosity.best({1: below}, self.NOW))
        self.assertEqual(curiosity.best({1: below, 2: self.cue(2, novelty=0.36)}, self.NOW).memory_id, 2)

    def test_the_bonus_is_small_and_fades(self):
        def bonus(cue, now=self.NOW):
            return curiosity.rank(cue, now) - curiosity.interest(cue, now)
        self.assertAlmostEqual(bonus(self.cue(1, 1.0)), 0.10)
        self.assertAlmostEqual(bonus(self.cue(1, 1.0, exposure=0.9)), 0.01)
        self.assertAlmostEqual(bonus(self.cue(1, 1.0), self.NOW + curiosity.HALF_LIFE), 0.05)
        self.assertEqual(bonus(self.cue(1)), 0)

    def test_without_ratings_as_before(self):
        def phase_1(cues, now):
            found = max(cues.values(), key=lambda c: (curiosity.interest(c, now), c.at, c.memory_id), default=None)
            return found if found is not None and curiosity.interest(found, now) >= curiosity.THRESHOLD else None
        dice = random.Random(7)
        for _ in range(500):
            cues = {i: self.cue(i, novelty=dice.random(), exposure=dice.choice((0, 0.2, 0.9)), at=self.NOW - dice.randrange(20) * curiosity.DAY)
                    for i in range(1, dice.randrange(2, 25))}
            self.assertEqual(curiosity.best(cues, self.NOW), phase_1(cues, self.NOW))


class WholeWayTest(Base):
    def later_choice(self, choice):
        """What it asks about later, after this rating of the first question."""
        self.setUp()
        number, handle = self.question(FIRST)
        if choice:
            self.assertEqual(self.rate(handle, choice), 200)
        newer = self.said(LATER, later=2000)
        self.tick()
        self.assertEqual(self.events.qsize(), 1)
        return {number: "the old one", newer: "the new one"}[next(i for i, c in self.kept()[1].items() if c.asked == self.now)]

    def test_a_rating_changes_a_later_choice(self):
        self.assertEqual({c: self.later_choice(c) for c in (None, "negative", "positive")},
                         {None: "the new one", "negative": "the new one", "positive": "the old one"})

    def test_only_the_exact_cue_and_nothing_else(self):
        other, _ = self.question(PIANO)
        number, handle = self.question(LIGHTHOUSE, later=2000)
        state, cues = self.kept()
        reads, calls = self.bridge.reads, self.model.call_count
        self.state.reset_mock()
        self.assertEqual(post({"handle": handle, "choice": "positive"}), (200, '{"ok":true}'))
        self.assertEqual(self.kept(), (state, {**cues, number: replace(cues[number], progress=curiosity.rated(0.0, True))}))
        self.assertNotIn(other, self.progress())
        self.assertEqual((self.bridge.reads, self.model.call_count, self.events.qsize()), (reads + 1, calls, 0))
        self.assertEqual(self.state.mock_calls, [])                 # no XP, no chapter
        for _ in range(5):                                          # and it is no reason to ask
            self.now += 2000
            self.tick()
        self.assertEqual((self.model.call_count, self.events.qsize()), (calls, 0))

    def test_down_after_up(self):
        number, handle = self.question(FIRST)
        self.rate(handle)
        up = self.progress()[number]
        self.answer = lambda: "And now?"
        self.said(LATER, later=2000)
        self.tick()
        self.assertEqual(self.rate(self.shown()["feedback"], "negative"), 200)
        self.assertEqual(self.progress(), {number: up * curiosity.NOT_WORTH})

    def test_it_survives_a_restart_and_the_handle_does_not(self):
        number, handle = self.question()
        self.rate(handle)
        kept = self.kept()
        self.start()
        self.assertEqual(self.kept(), kept)
        _, handle = self.question(PIANO, later=2000)
        self.start()
        self.assertEqual(self.rate(handle), 409)
        self.assertEqual(list(self.progress()), [number])

    def test_where_a_handle_is_never_seen(self):
        self.said(LIGHTHOUSE)
        out = io.StringIO()
        with redirect_stdout(out):
            self.loop._check_curiosity()
            event = self.shown()
            handle = event["feedback"]
            answers = [post({"handle": handle, "choice": c})[1] for c in ("maybe", "positive", "positive")]
            overview = api.get_curiosity().body.decode()
        self.assertFalse([k for k in event if k.startswith("_")])
        self.assertEqual(json.loads(overview)["cues"][0]["worth_asking"], 0.3)
        for text in (out.getvalue(), overview, *answers, repr(self.model.call_args), repr(self.rows()), repr(curiosity.Handle)):
            self.assertNotIn(handle, text)
        for file in Path(self.folder).iterdir():
            self.assertNotIn(handle.encode(), file.read_bytes())
            self.assertNotIn(b"lighthouse", file.read_bytes().lower())


class HandleTest(Base):
    def refused(self, handle, status=409):
        """No rating, and no memory was read for it."""
        kept, reads = self.kept(), self.bridge.reads
        self.assertEqual(self.rate(handle), status)
        self.assertEqual((self.kept(), self.bridge.reads), (kept, reads))

    def secret(self):
        return next(reversed(self.wonder._handles))

    def test_once(self):
        number, handle = self.question()
        self.assertEqual([self.rate(handle), self.rate(handle), self.rate(handle, "negative")], [200, 409, 409])
        self.assertEqual(self.progress(), {number: curiosity.rated(0.0, True)})
        self.refused(handle)

    def test_not_before_the_window_has_it(self):
        self.said(LIGHTHOUSE)
        self.tick()
        self.refused(self.secret())
        self.refused(UNKNOWN)
        self.assertEqual(self.rate(self.shown()["feedback"]), 200)  # that try didn't use it up

    def test_dropped_for_a_game(self):
        self.said(LIGHTHOUSE)
        self.tick()
        self.gaming.return_value = True
        self.assertIsNone(self.shown())
        self.gaming.return_value = False
        self.assertIsNone(self.shown())
        self.refused(self.secret())

    def test_dropped_after_a_correction(self):
        self.said(LIGHTHOUSE)
        self.tick()
        self.book.add("something entirely wrong")
        self.assertIsNone(self.shown())
        self.refused(self.secret())

    def test_other_remarks_have_none(self):
        for kind in ("MUSE", "OBSERVE", "TIRED"):
            self.events.put({"type": kind, "content": "Hm."})
            self.assertNotIn("feedback", self.shown())
        self.said(LIGHTHOUSE)
        self.tick()
        self.events.put({"type": "OBSERVE", "content": "Hm.", "_feedback": self.secret()})
        self.events.get()
        self.assertEqual(self.shown(), {"type": "OBSERVE", "content": "Hm."})
        self.refused(self.secret())

    def test_a_model_that_fails_gives_none(self):
        self.answer = lambda: ""
        self.said(LIGHTHOUSE)
        self.tick()
        self.assertEqual((self.wonder._handles, self.events.qsize()), ({}, 0))

    def test_too_old(self):
        for change in (lambda: setattr(self, "now", self.now + curiosity.HANDLE_LIFE), lambda: setattr(self, "now", self.now - 1),
                       lambda: setattr(self, "age", curiosity.HANDLE_LIFE)):    # the last: set back, but really half an hour
            with self.subTest():
                self.setUp()
                _, handle = self.question()
                change()
                self.refused(handle)
        self.setUp()
        self.said(LIGHTHOUSE)
        self.tick()
        self.now += curiosity.HANDLE_LIFE
        self.assertNotIn("feedback", self.shown())                  # still shown, but can't be rated

    def test_too_old_while_it_is_read(self):
        _, handle = self.question()
        self.bridge.during[self.bridge.reads + 1] = lambda: setattr(self, "age", curiosity.HANDLE_LIFE)
        self.assertEqual((self.rate(handle), self.progress()), (409, {}))

    def test_switched_off_or_taken_back(self):
        _, handle = self.question()
        with patch.object(config, "ADAPTIVE_CURIOSITY", False):
            self.refused(handle)
        for again in (False, True):
            self.setUp()
            _, handle = self.question()
            preferences.get().set_consent("talk", False)            # a first no
            if again:
                preferences.get().set_consent("talk", True)
            self.refused(handle)

    def test_two_at_most(self):
        choices = []
        for text in (LIGHTHOUSE, PIANO, GARDEN):
            self.said(text, later=curiosity.DAY)
            choices.append(self.look())
            with patch.object(self.wonder, "_fresh", return_value=True):
                self.assertTrue(self.wonder.ask(choices[-1], lambda: None, {}))
            self.assertLessEqual(len(self.wonder._handles), curiosity.MAX_HANDLES)
        self.assertEqual([h.memory_id for h in self.wonder._handles.values()], [c.memory_id for c in choices[1:]])

    def test_one_reservation_asks_once(self):
        self.said(LIGHTHOUSE)
        choice, sent = self.look(), []
        self.assertTrue(self.wonder.ask(choice, lambda: sent.append(1), {}))
        self.assertFalse(self.wonder.ask(choice, lambda: sent.append(2), {}))
        self.assertEqual((sent, len(self.wonder._handles)), ([1], 1))

    def test_no_handle_can_be_made(self):
        self.said(LIGHTHOUSE)
        with patch.object(curiosity.secrets, "token_urlsafe", side_effect=OSError):
            self.tick()
        self.assertEqual((self.shown()["content"], self.wonder._handles, self.model.call_count), ("How are the doors now?", {}, 1))

    def test_what_is_no_rating(self):
        _, handle = self.question()
        good = {"handle": handle, "choice": "positive"}
        reads = self.bridge.reads
        bad = [b"", b"{", b"null", b"[]", b"\xff", {}, {"handle": handle}, {**good, "score": 1}, [handle, "positive"],
               [["handle", handle], ["choice", "positive"]], json.dumps(good).encode() + b" " * 200,
               ('{"handle": "%s", "choice": "negative", "choice": "positive"}' % handle).encode(),
               ('{"handle": "%s", "handle": "%s"}' % (handle, handle)).encode()]
        bad += [{**good, "choice": c} for c in (True, 1, 0.5, None, "Positive", "positive ", "", ["positive"], {"a": 1})]
        bad += [{**good, "handle": h} for h in (None, 1, True, handle[:-1], handle + "A", handle + "\n", handle[:-1] + "\u00e9", [handle])]
        for body in bad:
            with self.subTest(body=body):
                status, answer = post(body)
                self.assertEqual((status, handle in answer), (400, False))
        self.assertEqual((self.bridge.reads, self.progress()), (reads, {}))
        self.assertEqual(self.rate(handle), 200)                    # none of these used it up

    def streamed(self, *sizes_or_parts):
        """(status, body, sizes that were copied, how many pieces were not read)"""
        copied, parts = [], []
        for part in sizes_or_parts:
            parts.append(Part(part))
            parts[-1].copied = copied
        status, answer = post(None, parts=parts)
        return status, answer, copied, len(parts)

    def test_a_request_in_pieces(self):
        number, handle = self.question()
        body = json.dumps({"handle": handle, "choice": "positive"}).encode()
        body += b" " * (200 - len(body))                            # exactly what is allowed
        self.assertEqual(self.streamed(body[:7], b"", body[7:60], body[60:]), (200, '{"ok":true}', [7, 53, 140], 0))
        self.assertEqual(self.progress(), {number: curiosity.rated(0.0, True)})

    def test_a_request_that_is_too_long_is_not_copied(self):
        _, handle = self.question()
        body = json.dumps({"handle": handle, "choice": "positive"}).encode()
        kept, reads, calls = self.kept(), self.bridge.reads, self.model.call_count
        with patch.object(curiosity, "rate", side_effect=AssertionError) as rate:
            for parts, copied, left in (((body + b" " * 5_000_000, b"more"), [], 1),        # the first one by itself
                                        ((body + b" " * (201 - len(body)),), [], 0),
                                        ((body, b" " * (201 - len(body)), b"more"), [len(body)], 1),
                                        ((body, b" " * (200 - len(body)), b" "), [len(body), 200 - len(body)], 0)):
                with self.subTest(sizes=[len(part) for part in parts]):
                    status, answer, *rest = self.streamed(*parts)
                    self.assertEqual((status, answer, rest), (400, '{"detail":"Unknown choice"}', [copied, left]))
        rate.assert_not_called()
        self.assertEqual((self.kept(), self.bridge.reads, self.model.call_count), (kept, reads, calls))
        self.assertEqual(self.rate(handle), 200)                    # none of these used it up

    def test_other_websites(self):
        _, handle = self.question()
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}, {"Host": "evil.example:7433"}):
            self.assertEqual(post({"handle": handle, "choice": "positive"}, headers)[0], 403)
        self.assertEqual(self.progress(), {})
        self.assertEqual(self.rate(handle), 200)

    def test_several_windows_at_once(self):
        number, handle = self.question()
        ready, won = threading.Barrier(8), []

        def click():
            ready.wait(10)
            won.append(self.wonder.rate(handle, True, self.bridge))
        threads = [threading.Thread(target=click) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(sorted(won), [False] * 7 + [True])
        self.assertEqual(self.progress(), {number: curiosity.rated(0.0, True)})

    def test_a_newer_question_does_not_take_the_place_of_an_older(self):
        first, handle = self.question()
        self.now += curiosity.HANDLE_LIFE - 1
        second = self.said(PIANO, later=0)
        state, cues = self.kept()                                   # as after a later reservation for another cue
        with self.wonder._write() as c:
            curiosity._put(c, curiosity.STATE, astuple(replace(state, last=self.now, before=state.last)))
        self.assertEqual(self.rate(handle), 200)
        self.assertEqual(list(self.progress()), [first])
        self.assertNotIn(second, self.progress())

    def test_idle_does_nothing(self):
        self.question()
        with patch.object(sqlite3, "connect", side_effect=AssertionError):
            self.assertFalse(self.wonder.rate(UNKNOWN, True, self.bridge))
            self.assertFalse(self.wonder.offer(UNKNOWN))
            for _ in range(100):
                self.tick()


class MeanwhileTest(Base):
    """Something changes while the memories are read for a rating."""

    def test_no_rating_after_a_change(self):
        def corrected():
            self.book.add("something entirely wrong")

        def corrected_and_undone():
            self.book.undo(self.book.add("something entirely wrong")["id"])

        def denied():
            preferences.get().set_consent("talk", False)

        def off():
            config.ADAPTIVE_CURIOSITY = False

        def erased():                                               # as derived.void_within() does, then reload()
            with self.book.changing:
                with closing(sqlite3.connect(self.db)) as c, c:
                    curiosity.forget_within(c)
                self.book.reload()

        def learned():
            with self.wonder._write() as c:
                state, cues = curiosity._read(c)
                curiosity._put_cues(c, {i: replace(cue, exposure=0.5) for i, cue in cues.items()}, state.store)

        def evicted():
            with self.wonder._write() as c:
                curiosity._put_cues(c, {}, self.bridge.store)

        def asked_again():
            with self.wonder._write() as c:
                state, cues = curiosity._read(c)
                curiosity._put_cues(c, {i: replace(cue, asked=cue.asked + 1) for i, cue in cues.items()}, state.store)

        for change in (corrected, corrected_and_undone, denied, off, erased, learned, evicted, asked_again):
            with self.subTest(change=change.__name__):
                self.setUp()
                _, handle = self.question()
                self.bridge.during[self.bridge.reads + 1] = change
                self.assertEqual(self.rate(handle), 409)
                self.assertEqual(self.progress(), {})
                self.assertNotIn(curiosity.FEEDBACK, self.rows())
                config.ADAPTIVE_CURIOSITY = True
                self.assertEqual(self.rate(handle), 409)

    def test_the_memory_is_not_what_it_was(self):
        def replaced_store(number):
            self.bridge.store = "1 another time"

        def gone(number):
            self.bridge.rows.clear()

        def other_time(number):
            self.bridge.rows[number]["created_at"] = "2026-01-01T00:00:00+00:00"

        def unavailable(number):
            swap(self, self.bridge, "curiosity_anchors", lambda ids: ("", {}, []))

        def replaced_by_the_owner(number):
            read = self.bridge.curiosity_anchors
            swap(self, self.bridge, "curiosity_anchors", lambda ids: (*read(ids)[:2], []))

        def not_certain_any_more(number):
            read = self.bridge.curiosity_anchors

            def without(ids):
                store, exist, rows = read(ids)
                return store, exist, [{**r, "askable": False} for r in rows]
            swap(self, self.bridge, "curiosity_anchors", without)

        for change in (replaced_store, gone, other_time, unavailable, replaced_by_the_owner, not_certain_any_more):
            with self.subTest(change=change.__name__):
                self.setUp()
                number, handle = self.question()
                change(number)
                self.assertEqual((self.rate(handle), self.progress()), (409, {}))

    def test_nothing_is_held_while_memories_are_read(self):
        _, handle = self.question()
        held = []
        self.bridge.during[self.bridge.reads + 1] = lambda: held.append(self.book.changing._is_owned() or self.wonder._lock.locked())
        self.assertEqual((self.rate(handle), held), (200, [False]))

    def test_it_cannot_be_saved(self):
        number, handle = self.question()
        kept = self.rows()
        with patch.object(curiosity, "_put", side_effect=sqlite3.OperationalError("disk full")):
            status, answer = post({"handle": handle, "choice": "positive"})
        self.assertEqual((status, "disk" in answer, self.rows()), (503, False, kept))
        self.assertEqual(self.rate(handle), 409)

    def test_not_certain_whether_it_was_saved(self):
        number, handle = self.question()
        save = self.wonder._save

        def saved_but(*args):
            save(*args)
            raise sqlite3.OperationalError("no answer")
        with patch.object(self.wonder, "_save", saved_but):
            self.assertEqual(self.rate(handle), 503)
        self.assertEqual(self.rate(handle), 409)
        self.assertEqual(self.progress(), {number: curiosity.rated(0.0, True)})


class KeptTest(Base):
    def setUp(self):
        super().setUp()
        self.number, handle = self.question()
        self.assertEqual(self.rate(handle), 200)
        self.stamp = self.kept()[1][self.number].stamp

    def test_the_old_row_stays_readable_and_is_not_believed(self):
        cues = json.loads(self.rows()[curiosity.CUES])
        self.assertEqual([len(cue) for cue in cues], [7])
        self.assertEqual(cues[0][4], 0.0)
        cues[0][4] = 0.9
        self.write(curiosity.CUES, json.dumps(cues))
        self.assertEqual(self.progress(), {self.number: curiosity.rated(0.0, True)})
        self.sql("DELETE FROM learning_state WHERE key='curiosity_feedback_v1'")        # from before phase 2
        self.assertEqual(self.progress(), {})

    def test_a_row_that_is_not_right_counts_for_nothing(self):
        good = [self.number, self.stamp, 0.5]

        def row(*items, name=curiosity.FORMAT, store=self.bridge.store):
            return json.dumps([name, store, list(items)])
        self.write(curiosity.FEEDBACK, row(good))
        self.assertEqual(self.progress(), {self.number: 0.5})
        wrong = [row(good, good), row(good, [99, self.stamp, 0.5]), row([self.number, "then", 0.5]), row(good, name="curiosity-feedback-2"),
                 row(good, store="another"), row(good, store=None), row(good[:2]), row([*good, 1]), row("abc"), row(None),
                 row([str(self.number), self.stamp, 0.5]), row([True, self.stamp, 0.5]), row(*[good] * 25), "", "{", "null", "[]", "7",
                 "[" * 8000, row(good) + " " * 9000, json.dumps({"scores": [good]})]
        wrong += [row([self.number, self.stamp, value]) for value in
                  (True, False, None, "0.5", 1, 0, 0.0, -0.1, 1.01, float("nan"), float("inf"), float("-inf"), [0.5])]
        for value in (*wrong, b"[]"):
            with self.subTest(value=value[:80]):
                self.write(curiosity.FEEDBACK, value)
                self.assertEqual(self.progress(), {})
                self.assertEqual(list(self.kept()[1]), [self.number])       # the cue itself is fine

    def test_the_same_cue_twice_counts_for_nothing(self):
        state, cues = self.kept()
        cue = json.loads(self.rows()[curiosity.CUES])[0]
        less, later = list(cue), list(cue)
        less[2], later[1] = 0.99, "2026-01-01T00:00:00+00:00"
        scores = [json.dumps([curiosity.FORMAT, self.bridge.store, [[self.number, stamp, 0.5]]]) for stamp in (self.stamp, later[1])]
        for pair in ([cue, cue], [cue, less], [less, cue], [cue, later], [later, cue]):
            for score in scores:                                    # right for one of the two
                with self.subTest(pair=pair, score=score):
                    self.write(curiosity.CUES, json.dumps(pair))
                    self.write(curiosity.FEEDBACK, score)
                    self.assertEqual(self.kept(), (state, {}))
                    self.assertGreater(state.last, 0)
                    self.assertEqual(self.wonder._waits(state, self.now + 1), "it asked not long ago")
        number = self.said(PIANO, later=2000)                       # what is learned next does not bring it back
        self.assertEqual(self.ask(), number)
        self.assertEqual((list(self.kept()[1]), self.progress()), ([number], {}))
        self.assertEqual(self.kept()[0].before, state.last)
        self.assertNotIn(curiosity.FEEDBACK, self.rows())

    def test_a_question_whose_cue_is_there_twice_cannot_be_rated(self):
        _, handle = self.question(PIANO, later=2000)
        cues = json.loads(self.rows()[curiosity.CUES])
        self.write(curiosity.CUES, json.dumps([*cues, cues[-1]]))
        rows, reads = self.rows(), self.bridge.reads
        self.assertEqual(self.rate(handle), 409)
        self.assertEqual((self.rows(), self.bridge.reads), (rows, reads))

    def test_cues_that_are_not_right_are_no_cues(self):
        state = self.kept()[0]
        cue = json.loads(self.rows()[curiosity.CUES])[0]
        nested = "[" * 5000 + "]" * 5000
        for value in (nested, f"[{nested}]", "[" * 20_000, "{", "null", "7", "[7]", "[null]", json.dumps([cue[:6]]), json.dumps([[*cue, 0]]),
                      json.dumps([["1", *cue[1:]]]), json.dumps([[True, *cue[1:]]]), json.dumps([[*cue[:2], [1], *cue[3:]]]), b"[]"):
            with self.subTest(value=value[:80]):
                self.write(curiosity.CUES, value)
                self.assertEqual(self.kept(), (state, {}))

    def test_a_nested_state_never_asks(self):
        for value in ("[" * 1024, "[" * 512 + "]" * 512):
            self.write(curiosity.STATE, value)
            with self.assertRaises(ValueError):
                self.kept()

    def assertForgotten(self):
        self.assertNotIn(curiosity.FEEDBACK, self.rows())
        self.assertEqual(self.kept()[1], {})
        self.assertGreater(self.kept()[0].last, 0)

    def test_it_goes_with_the_cues(self):
        def corrected():
            self.book.add("something entirely wrong")

        def denied():
            preferences.get().set_consent("talk", False)

        def allowed():
            preferences.get().set_consent("talk", True)

        def off():
            with patch.object(config, "ADAPTIVE_CURIOSITY", False):
                curiosity.tidy()

        def another_database():
            self.bridge.store, self.bridge.rows = "1 another time", {}
            self.assertEqual(self.wonder.overview(self.bridge)["cues"], [])
            self.said(PIANO, later=2000)
            self.assertIsNone(self.ask())

        def older_copy():
            self.bridge.rows.pop(self.number)
            self.said(PIANO, later=2000)
            self.assertIsNone(self.ask())

        for change in (corrected, denied, allowed, off, another_database, older_copy):
            with self.subTest(change=change.__name__):
                self.setUp()
                change()
                self.assertForgotten()

    def test_forgetting_is_all_or_nothing(self):
        kept = self.rows()
        with patch.object(corrections.Corrections, "_load"), patch.object(curiosity, "_put", side_effect=sqlite3.OperationalError), \
                self.assertRaises(sqlite3.Error):
            self.book.add("something entirely wrong")
        self.assertEqual(self.rows(), kept)

    def test_a_row_without_cues_goes_when_it_is_off(self):
        self.sql("DELETE FROM learning_state WHERE key LIKE 'curiosity_%' AND key<>'curiosity_feedback_v1'")
        with patch.object(config, "ADAPTIVE_CURIOSITY", False):
            curiosity.tidy()
        self.assertEqual(self.rows(), {})

    def test_a_fresh_start(self):
        CompanionState(self.db)
        old.fresh_start.wipe(Path(self.db), old.fresh_start.PERMISSIONS | old.fresh_start.COMPANION)
        self.assertEqual(self.kept(), (curiosity.State(), {}))
        self.assertEqual(self.sql("SELECT * FROM learning_state WHERE key LIKE 'curiosity%'"), [])

    def test_it_goes_when_its_cue_makes_room(self):
        for i in range(60):
            self.said(f"alpha{i} beta{i} gamma{i}", later=curiosity.DAY)
            self.ask()
        self.assertNotIn(self.number, self.kept()[1])
        self.assertNotIn(curiosity.FEEDBACK, self.rows())


class YearsTest(Base):
    def live(self, choose, days=1827, every=3):
        """Made-up years: (questions, ratings). choose(n) rates the n-th question."""
        questions = ratings = 0
        for step, day in enumerate(range(0, days, every)):
            subject = day % 11 if day % 4 else day
            self.said(f"SENTINELTEXT{subject} about{subject} thing{subject} extra{day % 3}", later=every * curiosity.DAY)
            if step % 50 == 49:
                self.start()                                        # what waited is gone, like after any restart
            if step % 150 == 149:
                self.book.undo(self.book.add("something entirely wrong")["id"])
            event, choice = {}, self.look()
            if choice is not None and self.wonder.ask(choice, lambda: None, event):
                questions += 1
                rating = choose(questions)
                if rating is not None:
                    self.assertTrue(self.wonder.offer(event["_feedback"]))
                    reads = self.bridge.reads
                    self.assertTrue(self.wonder.rate(event["_feedback"], rating, self.bridge))
                    self.assertFalse(self.wonder.rate(event["_feedback"], rating, self.bridge))
                    self.assertEqual(self.bridge.reads, reads + 1)
                    ratings += 1
            self.assertLessEqual(len(self.wonder._handles), curiosity.MAX_HANDLES)
            self.assertLessEqual(len(self.progress()), curiosity.MAX_CUES)
        return questions, ratings

    def test_five_years_stay_small(self):
        questions, ratings = self.live(lambda n: n % 3 != 0)
        self.assertGreater(questions, 100)
        self.assertEqual((ratings, self.model.call_count), (questions, 0))
        rows = self.rows()
        self.assertEqual(set(rows), {curiosity.CUES, curiosity.STATE, curiosity.FEEDBACK})
        self.assertLess(len(rows[curiosity.FEEDBACK]), 8192)
        self.assertNotIn("sentineltext", repr(rows).lower())

    def test_no_rating_and_only_negative_ones_are_the_same(self):
        outcomes = []
        for choose in (lambda n: None, lambda n: False):
            self.setUp()
            outcomes.append((self.live(choose, 400)[0], self.kept(), set(self.rows())))
        self.assertEqual(*outcomes)
        self.assertEqual(outcomes[0][2], {curiosity.CUES, curiosity.STATE})


class RealMemoryTest(old.calls.Base):
    """The same rating with the real bridge, on MIND's real code."""

    def test_a_rating_and_an_erasure(self):
        swap(self, preferences, "_instance", None)
        swap(self, config, "ADAPTIVE_CURIOSITY", True)
        swap(self, curiosity, "_instance", None)
        swap(self, p, "maybe_write_memory", MagicMock())
        self.addCleanup(p.clear_history)
        wonder, state = curiosity.get(), MagicMock()
        state.can.side_effect = lambda what: what == growth.CAP_CURIOSITY or True
        with redirect_stdout(io.StringIO()):
            p._run_response_postprocessing(LIGHTHOUSE, "Noted, how nice.", state, self.bridge, self.book.revision)
        choice, event = wonder.choose(self.bridge, wonder.take()), {}
        self.assertTrue(wonder.ask(choice, lambda: None, event))
        self.assertTrue(curiosity.offer(event["_feedback"]))
        self.assertTrue(curiosity.rate(event["_feedback"], True, self.bridge))
        self.assertEqual(wonder.overview(self.bridge)["cues"][0]["worth_asking"], 0.3)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.bridge.erasure().start("operation-1", [choice.memory_id]).remaining, 0)
        with closing(sqlite3.connect(self.own_db)) as c:
            self.assertEqual(c.execute("SELECT key FROM learning_state WHERE key LIKE 'curiosity%'").fetchall(), [("curiosity_state",)])


if __name__ == "__main__":
    unittest.main()
