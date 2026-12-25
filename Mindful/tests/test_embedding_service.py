"""The separate embedding worker behind MIND's real code, with throwaway databases and
made-up vectors. No model and no process.
Run: python -m pytest tests/test_embedding_service.py"""
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tools")]
import embedding_bench as bench  # noqa: E402
import embedding_checkpoint as tool  # noqa: E402
import test_desktop_policy as desk  # noqa: E402
import test_embedding_transport as wires  # noqa: E402
import test_mind_calls as calls  # noqa: E402
from mind.memory import reflect, store  # noqa: E402
from mind.retrieval import embedder, retriever  # noqa: E402
from mindful.companion import actions, monologue, personality, self_model  # noqa: E402
from mindful.core import desktop_policy, gpu  # noqa: E402
from mindful.memory import embedding_service as es, embedding_transport, mind_calls, recall  # noqa: E402
from mindful.memory.embedding_supervisor import DIMENSIONS, EmbeddingUnavailable, ReleaseAttempt, Response  # noqa: E402
from mindful.perception.loop import PerceptionLoop  # noqa: E402

WRONG = calls.WRONG


def vector(at):
    return tuple(1.0 if n == at % DIMENSIONS else 0.0 for n in range(DIMENSIONS))


class FakeWorker:
    def __init__(self, world):
        self.world, self.asked, self.dead = world, None, False

    def send(self, request):
        self.asked = request
        self.world.texts.append(request.text)

    def poll(self):
        self.world.during()
        if self.world.broken:
            raise OSError("private")
        if self.world.waits:
            self.world.waits -= 1
            return None
        return Response(self.asked.request_id, self.asked.generation, vector(len(self.asked.text)))

    def terminate(self):
        if self.world.stuck:
            raise OSError("private")
        self.dead = True


class World:
    """What the workers do, and when each was started."""

    def __init__(self, at_start=lambda: None):
        self.workers, self.texts, self.at_start = [], [], at_start
        self.broken = self.stuck = self.playing = False
        self.now, self.during, self.waits = 0.0, lambda: None, 0

    def launch(self):
        self.at_start()
        self.workers.append(FakeWorker(self))
        return self.workers[-1]

    def service(self):
        return es.EmbeddingService(self.launch, game=lambda: self.playing, cold=60, warm=15, idle=60,
                                   clock=lambda: self.now, sleep=lambda s: None, watch=False)


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.service = self.world.service()

    def test_one_worker_for_several_texts_until_it_was_idle_for_long(self):
        self.assertEqual(self.service.embed("abc"), list(vector(3)))
        self.world.now = 59
        self.service.embed("abcd")
        self.assertEqual(len(self.world.workers), 1)
        self.world.now = 59 + 60
        self.assertFalse(self.service.look())
        self.assertTrue(self.world.workers[0].dead)
        self.service.embed("abc")
        self.assertEqual(len(self.world.workers), 2)

    def test_not_started_for_who_may_not(self):
        with self.assertRaises(EmbeddingUnavailable):
            self.service.embed("abc", may_start=False)
        self.assertEqual(self.world.workers, [])
        self.service.embed("abc")
        self.assertEqual(self.service.embed("ab", may_start=False), list(vector(2)))
        self.world.now = 100                            # idle too long: ended, and not started again
        with self.assertRaises(EmbeddingUnavailable):
            self.service.embed("abc", may_start=False)
        self.assertEqual(len(self.world.workers), 1)

    def test_one_that_expires_at_the_last_moment_is_not_replaced(self):
        """Between looking whether it runs and handing it the text."""
        self.service.embed("abc")
        tick = self.service._boss.tick

        def late(generation):
            tick(generation)
            self.world.now = 100

        with patch.object(self.service._boss, "tick", late), self.assertRaises(EmbeddingUnavailable):
            self.service.embed("abc", may_start=False)
        self.assertEqual([w.dead for w in self.world.workers], [True])
        self.service.embed("abc")
        self.assertEqual(len(self.world.workers), 2)

    def test_a_game_ends_an_idle_worker_but_does_not_refuse_a_text(self):
        self.world.playing = True
        self.service.embed("abc")
        self.assertFalse(self.service.look())
        self.assertTrue(self.world.workers[0].dead)

    def test_erasing_ends_it(self):
        self.service.embed("abc")
        self.service.forget()
        self.assertTrue(self.world.workers[0].dead)

    def erase_once(self):
        def once():
            self.world.during = lambda: None
            self.service.forget()
        self.world.during = once

    def void(self, *sent):
        """That request is over for good, and the next one isn't affected."""
        with self.assertRaises(es.Invalidated):
            self.service.embed("abc")
        self.assertEqual(self.world.texts, list(sent))
        self.assertTrue(all(w.dead for w in self.world.workers))
        self.world.at_start = lambda: None
        self.assertEqual(self.service.embed("something else"), list(vector(14)))
        self.assertEqual(self.world.texts, [*sent, "something else"])

    def test_erasing_during_a_request(self):
        """That worker goes with what it knew, and no other one gets the text."""
        self.erase_once()
        self.world.waits = 1
        self.void("abc")

    def test_erasing_just_when_the_answer_comes(self):
        self.erase_once()
        self.void("abc")

    def test_erasing_after_the_last_look_of_the_supervisor(self):
        poll = self.service._boss.poll

        def late(generation):
            if (found := poll(generation)) is not None and self.world.texts == ["abc"]:
                self.service.forget()
            return found

        with patch.object(self.service._boss, "poll", late):
            self.void("abc")

    def test_erasing_while_the_worker_starts(self):
        self.world.at_start = self.service.forget
        self.void()

    def test_erasing_while_waiting_for_another_request(self):
        real, service = self.service._lock, self.service

        class Busy:
            erased = False

            def acquire(self, blocking=True, timeout=-1):
                if blocking and not self.erased:
                    self.erased = True
                    service.forget()
                return real.acquire(blocking, timeout)

            def release(self):
                real.release()

        self.service._lock = Busy()
        self.void()

    def test_a_worker_that_stays_busy_until_after_an_erasure(self):
        """Not "busy", which would be a reason to try in another way."""
        lock = MagicMock()
        lock.acquire.side_effect = lambda **how: self.service.invalidate()
        with patch.object(self.service, "_lock", lock), self.assertRaises(es.Invalidated):
            self.service.embed("abc")
        self.assertEqual(self.world.workers, [])

    def test_too_slow(self):
        self.world.during = lambda: setattr(self.world, "now", self.world.now + 61)
        with self.assertRaisesRegex(EmbeddingUnavailable, "timed out"):
            self.service.embed("abc")
        self.assertTrue(self.world.workers[0].dead)

    def test_closing_during_a_request_and_afterwards(self):
        self.world.during = lambda: setattr(self.service, "_closed", True)
        with self.assertRaises(EmbeddingUnavailable):
            self.service.embed("abc")
        self.assertTrue(self.world.workers[0].dead)
        self.service.close()
        with self.assertRaises(EmbeddingUnavailable):
            self.service.embed("abc")
        self.assertEqual(len(self.world.workers), 1)

    def test_one_that_does_not_end_keeps_out_the_next(self):
        self.service.embed("abc")
        self.world.stuck = True
        self.service.forget()
        for _ in range(2):
            with self.assertRaises(EmbeddingUnavailable):
                self.service.embed("abc")
            self.assertTrue(self.service.look())        # so somebody keeps trying
        self.assertEqual(len(self.world.workers), 1)
        self.world.stuck = False
        self.assertFalse(self.service.look())
        self.service.embed("abc")
        self.assertEqual(len(self.world.workers), 2)

    def test_the_watcher_ends_with_the_worker(self):
        with patch.object(es, "LOOK_EVERY", 0.01):
            service = es.EmbeddingService(self.world.launch, idle=0.5)
            service.embed("abc")
            thread = next(t for t in threading.enumerate() if t.name == "embedding-worker-watch")
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(self.world.workers[0].dead)
        self.assertFalse(service._watching)


class ReleaseDiagnosticsTest(unittest.TestCase):
    """Why a worker was ended, and that finding out changes nothing."""

    def setUp(self):
        self.make()

    def make(self, diagnostics=True):
        """With one worker that has just answered."""
        self.world, test = World(), self

        class Answer:
            def __bool__(self):
                test.converted += 1
                return test.world.playing

        def game():
            self.games += 1
            return Answer()

        def clock():
            self.reads += 1
            return self.world.now

        self.games = self.converted = self.reads = 0
        self.service = es.EmbeddingService(self.world.launch, game=game, cold=60, warm=15, idle=60, clock=clock,
                                           sleep=lambda s: None, watch=False, diagnostics=diagnostics)
        self.service.embed("private text")
        self.assertEqual(self.games, 0)
        self.reads = 0

    def seen(self, *expected):
        self.assertEqual(self.service.release_diagnostics, tuple(ReleaseAttempt(*e) for e in expected))

    def test_idle_for_too_long(self):
        self.world.now = 59.999
        self.assertTrue(self.service.look())
        self.seen()
        self.world.now = 60.0
        for _ in range(3):
            self.assertFalse(self.service.look())
            self.seen(("idle_ttl", 60.0, True))
        self.assertEqual(len(self.world.workers), 1)

    def test_a_game(self):
        self.world.now = 1.5
        for n in range(1, 4):                           # none yet
            self.assertTrue(self.service.look())
            self.assertEqual((self.games, self.converted), (n, n))
            self.seen()
        self.games = self.converted = 0
        self.world.playing = True
        for _ in range(3):                              # and without a worker it isn't asked any more
            self.assertFalse(self.service.look())
            self.assertEqual((self.games, self.converted), (1, 1))
            self.seen(("fullscreen_guard", 1.5, True))

    def test_a_game_while_the_clock_is_broken(self):
        self.world.now, self.world.playing = float("nan"), True
        self.assertFalse(self.service.look())
        self.assertTrue(self.world.workers[0].dead)
        self.seen(("fullscreen_guard", None, True))

    def test_what_goes_before_the_game(self):
        for call, reason in (("close", "explicit_close"), ("forget", "invalidation")):
            with self.subTest(call=call):
                self.make()
                self.world.now, self.world.playing = 2.0, True
                getattr(self.service, call)()
                self.assertEqual(self.games, 0)
                self.seen((reason, 2.0, True))
                self.assertTrue(self.world.workers[0].dead)

    def test_one_that_does_not_end(self):
        self.world.now, self.world.playing, self.world.stuck = 2.0, True, True
        self.service.forget()
        self.seen(("invalidation", 2.0, False))
        with self.assertRaises(EmbeddingUnavailable):
            self.service.embed("private text")
        self.assertEqual(set(self.service.release_diagnostics[1:]), {ReleaseAttempt("quarantine_retry", None, False)})
        self.world.stuck = False
        self.assertFalse(self.service.look())
        self.assertEqual(self.service.release_diagnostics[-1], ReleaseAttempt("quarantine_retry", None, True))
        self.assertEqual((self.games, len(self.world.workers)), (0, 1))

    def test_the_next_text_after_an_erasure(self):
        """invalidate() leaves the worker, and the next request ends it."""
        self.world.now = 3.0
        self.service.invalidate()
        self.seen()
        self.service.embed("private too")
        self.seen(("invalidation", 3.0, True))
        self.assertEqual((self.games, [w.dead for w in self.world.workers]), (0, [True, False]))

    def test_an_erasure_during_a_request(self):
        """The guard of the supervisor sees that one first."""
        def once():
            self.world.during = lambda: None
            self.service.forget()

        self.world.during = once
        with self.assertRaises(es.Invalidated):
            self.service.embed("private too")
        self.seen(("resource_guard", None, True))

    def test_off(self):
        self.assertEqual(es.EmbeddingService(self.world.launch)._boss._releases, None)
        self.make(diagnostics=False)
        self.world.now, self.world.playing = 1.5, True
        self.assertFalse(self.service.look())
        self.assertEqual((self.games, self.converted, self.reads), (1, 1, 0))
        self.seen()
        self.assertIsNone(self.service._boss._releases)

    def test_looking_reads_the_clock_as_often_as_before(self):
        for diagnostics in (False, True):
            with self.subTest(diagnostics=diagnostics):
                self.make(diagnostics)
                for reads, self.world.now in enumerate((1.0, 59.999, 60.0, 61.0), 1):
                    self.service.look()
                    self.assertEqual(self.reads, reads)


class Base(calls.Base):
    """The real bridge, with the service in the place of MIND's embed()."""

    def setUp(self):
        super().setUp()
        personality.clear_history()
        self.addCleanup(personality.clear_history)
        self.here = []                                  # what this process embedded itself

        def real(text):
            self.here.append(text)
            return list(vector(7))

        def load():
            self.while_loading()
            embedder._embedder_instance = object()

        self.while_loading = lambda: None
        for module, name, value in (*((module, "embed", real) for module in (embedder, store, reflect, retriever)),
                                    (embedder, "get_embedder", load), (embedder, "_embedder_instance", None)):
            change = patch.object(module, name, value)
            change.start()
            self.addCleanup(change.stop)

        def at_start():
            """The rule of this whole file."""
            self.assertFalse(self.book.changing._is_owned(), "started while the lock is held")
            for path in (self.mind_db, self.own_db):    # and nobody is writing: fails at once otherwise
                with closing(sqlite3.connect(path, timeout=0)) as c:
                    c.execute("BEGIN IMMEDIATE")
                    c.rollback()

        def check_here():
            self.assertFalse(self.book.changing._is_owned(), "looked while the lock is held")
            if self.others.pop(0) if self.others else False:
                raise ValueError("private")

        self.others = []                                # for each look: whether MIND would have another model here
        self.world = World(at_start)
        self.hook = es.Hook(self.world.service(), check_here)
        self.hook.install()
        self.addCleanup(self.hook.uninstall)
        change = patch.object(es, "_active", self.hook)
        change.start()
        self.addCleanup(change.stop)

    def vectors(self):
        with closing(sqlite3.connect(self.mind_db)) as c:
            return {content: json.loads(v) for content, v in c.execute(
                "SELECT content, embedding FROM memories m JOIN memory_embeddings e ON e.memory_id = m.id")}

    def counts(self):
        with closing(sqlite3.connect(self.mind_db)) as c:
            return tuple(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("memories", "memory_embeddings"))


class BridgeTest(Base):
    def test_a_new_memory_gets_its_own_vector(self):
        self.remember("I like tea", "I like cake too")
        self.assertEqual(self.vectors(), {t: list(vector(len(t))) for t in ("I like tea", "I like cake too")})
        self.assertEqual((len(self.world.workers), self.here), (1, []))

    def test_a_conversation(self):
        with patch.object(es, "_now", side_effect=["2027-01-01 12:00", "2027-01-01 12:01"]):
            personality._run_response_postprocessing("hello there", "good morning", MagicMock(), self.bridge, self.book.revision)
        self.assertEqual(set(self.vectors()), {"2027-01-01 12:00 [user] hello there", "2027-01-01 12:00 [companion] good morning"})
        self.assertEqual(self.here, [])

    def test_a_correction_while_the_worker_was_starting(self):
        """The check at the commit still decides, not the vector that was ready."""
        self.world.during = lambda: (setattr(self.world, "during", lambda: None), self.book.add(WRONG))
        with redirect_stdout(io.StringIO()):
            personality._run_response_postprocessing("about Max the cat", "Max!", MagicMock(), self.bridge, self.book.revision)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(personality.get_history(), [])

    def test_what_it_judged_worth_keeping(self):
        reply = MagicMock()
        reply.json.return_value = {"response": json.dumps({"write": True, "content": "They like tea", "type": "SEMANTIC"})}
        with patch.object(actions, "llm_post", return_value=reply), patch.object(actions, "_should_run_judgment", return_value=True), \
                redirect_stdout(io.StringIO()):
            actions.maybe_write_memory("a", "b", MagicMock(), self.bridge, self.book.revision)
        self.assertEqual(set(self.vectors()), {"[self-noted] They like tea"})
        self.assertEqual(self.here, [])

    def test_how_it_sees_itself(self):
        reply = MagicMock()
        reply.json.return_value = {"response": json.dumps({"identity": "I am a companion who likes quiet mornings.", "rationale": "r"})}
        with patch.object(self_model, "llm_post", return_value=reply), redirect_stdout(io.StringIO()):
            report = self_model.revise_during_sleep(self_model.SelfModel(self.own_db), MagicMock(), self.bridge)
        self.assertEqual(report["applied"], ["identity"])
        self.assertEqual(len(self.vectors()), 1)
        self.assertEqual(self.here, [])

    def test_a_question(self):
        self.remember("I like tea")
        self.assertEqual([m["content"] for m in self.bridge.retrieve_for_context("tea please")], ["I like tea"])
        self.assertIn("tea please", self.world.texts)
        self.assertEqual(self.here, [])

    def test_a_worker_that_fails_loses_nothing(self):
        self.world.broken = True
        with redirect_stdout(io.StringIO()) as said:
            self.remember("I like tea")
        self.assertEqual(self.vectors(), {"I like tea": list(vector(7))})          # MIND's own, before the transaction
        self.assertNotIn("tea", said.getvalue())
        self.assertTrue(self.world.workers[0].dead)

    def test_another_model_here_is_never_mixed_in(self):
        """Seen before it is loaded. Then nothing is, so it may be tried again."""
        self.world.broken, self.others[:] = True, [True]
        with redirect_stdout(io.StringIO()) as said:
            self.assertEqual(self.remember("I like tea"), [None])
            self.assertEqual((self.counts(), self.here), ((0, 0), []))
            self.assertIn("isn't certain to be the worker's", said.getvalue())
            self.assertNotIn("private", said.getvalue())
            self.remember("I like tea")
        self.assertEqual(self.counts(), (1, 1))

    def test_a_model_that_was_wrong_after_loading_stays_refused(self):
        """MIND may just have fetched it. That the files are right again later says
        nothing about the one that is loaded."""
        self.world.broken, self.others[:] = True, [False, True]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.remember("I like tea"), [None])
            loaded, self.world.broken = embedder._embedder_instance, False
            self.assertIsNotNone(loaded)
            self.assertEqual(self.remember("I like tea", "I like cake"), [None, None])
            with self.assertRaises(EmbeddingUnavailable):
                retriever.embed("tea please")
        self.assertIs(embedder._embedder_instance, loaded)
        self.assertEqual((self.counts(), self.here, len(self.world.workers)), ((0, 0), [], 1))

    def test_a_model_that_somebody_else_loaded_is_refused(self):
        memory = {"type": "SEMANTIC", "source": "SELF_NOTED", "content": "x", "confidence": 1}
        with patch.object(embedder, "_embedder_instance", object()), redirect_stdout(io.StringIO()):
            with self.assertRaises(EmbeddingUnavailable):
                store.save_memory(self.mind_db, memory, 1)
            self.assertEqual(self.remember("I like tea"), [None])
        self.assertEqual((self.counts(), self.here, self.world.workers), ((0, 0), [], []))

    def test_storing_while_another_thread_loads_it_is_refused_only_then(self):
        self.world.broken, refused = True, []
        check = self.hook._check_here

        def meanwhile():
            check()
            if embedder._embedder_instance is not None:         # loaded, and not approved yet
                try:
                    self.hook.inside("I like cake")
                except EmbeddingUnavailable:
                    refused.append(True)

        with patch.object(self.hook, "_check_here", meanwhile), redirect_stdout(io.StringIO()):
            self.remember("I like tea")
        self.assertEqual((refused, self.here), ([True], ["I like tea"]))
        self.remember("I like cake")
        self.assertEqual(self.counts(), (2, 2))

    def test_another_one_in_the_place_of_the_approved_one(self):
        self.world.broken = True
        with redirect_stdout(io.StringIO()):
            self.remember("I like tea")
            embedder._embedder_instance = object()
            self.assertEqual(self.remember("I like cake"), [None])
        self.assertEqual((self.counts(), self.here), ((1, 1), ["I like tea"]))

    def test_an_inner_thought(self):
        """Stored while the lock is held, so its vector has to be ready before."""
        with patch.object(monologue, "generate_inner_thought", return_value="It is quiet today."), redirect_stdout(io.StringIO()):
            PerceptionLoop._run_inner_monologue(MagicMock(mind=self.bridge))
        self.assertEqual(set(self.vectors()), {"[inner] It is quiet today."})
        self.assertEqual(self.here, [])

    def test_no_vector_at_all_stores_nothing(self):
        self.world.broken = True
        with patch.object(self.hook, "_real", side_effect=OSError), redirect_stdout(io.StringIO()):
            self.assertEqual(self.remember("I like tea"), [None])
        self.assertEqual(self.counts(), (0, 0))

    def test_never_started_inside_the_transaction(self):
        """Also not for a caller that forgot ready()."""
        with self.assertRaises(EmbeddingUnavailable):
            store.save_memory(self.mind_db, {"type": "SEMANTIC", "source": "SELF_NOTED", "content": "x", "confidence": 1}, 1)
        with self.book.changing, redirect_stdout(io.StringIO()):
            self.assertEqual(self.remember("I like tea"), [None])
        self.assertEqual((self.counts(), self.world.workers, self.here), ((0, 0), [], []))

    def test_the_vector_of_another_text_is_not_used(self):
        with es.ready("one"):
            with self.assertRaises(EmbeddingUnavailable):
                self.world.now = 1000                   # and by now there is no worker
                store.embed("two")
            self.assertEqual(store.embed("one"), list(vector(3)))
        self.assertEqual(self.hook._found(), {})

    def test_the_vector_of_another_thread_is_not_used(self):
        seen = []
        with es.ready("one"):
            thread = threading.Thread(target=lambda: seen.append(self.hook._found()))
            thread.start()
            thread.join()
        self.assertEqual(seen, [{}])

    def test_once_loaded_here_no_worker_is_started(self):
        self.world.broken = True
        with redirect_stdout(io.StringIO()):
            self.remember("I like tea")
        self.world.broken = False
        self.remember("I like cake")
        self.assertEqual((len(self.world.workers), self.here, self.counts()), (1, ["I like tea", "I like cake"], (2, 2)))

    def test_erasing_ends_the_worker(self):
        ids = self.remember(WRONG)
        self.assertFalse(self.world.workers[0].dead)
        self.assertEqual(self.bridge.erasure().start("operation-1", ids).status, "done")
        self.assertTrue(self.world.workers[0].dead)
        self.assertEqual(self.counts(), (0, 0))


class VoidTest(Base):
    """A text from before an erasure: never sent again, never embedded here, never stored."""

    def erase_once(self, erase=None):
        def once():
            self.world.during = self.while_loading = lambda: None
            (erase or self.hook.service.forget)()
        return once

    def nothing_of_it(self, sent):
        self.assertEqual((self.counts(), self.world.texts, self.here), ((0, 0), sent, []))
        with redirect_stdout(io.StringIO()):
            self.remember("I like cake")
        self.assertEqual(list(self.vectors()), ["I like cake"])
        self.assertNotIn("I like tea", self.world.texts[len(sent):] + self.here)

    def test_during_the_request(self):
        self.world.during = self.erase_once()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.remember("I like tea"), [None])
        self.assertEqual(self.hook.fallbacks, 0)
        self.nothing_of_it(["I like tea"])

    def test_by_a_worker_that_fails_at_the_same_time(self):
        self.world.during, self.world.broken = self.erase_once(), True
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.remember("I like tea"), [None])
        self.assertEqual(self.hook.fallbacks, 0)
        self.world.broken = False
        self.nothing_of_it(["I like tea"])

    def test_while_the_model_is_loaded_here(self):
        """Loading takes long, and doesn't need the text yet."""
        self.while_loading, self.world.broken = self.erase_once(), True
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.remember("I like tea"), [None])
        self.assertIsNotNone(embedder._embedder_instance)
        self.nothing_of_it(["I like tea"])

    def test_when_its_vector_is_there_already(self):
        with es.ready("I like tea"), redirect_stdout(io.StringIO()):
            self.hook.service.forget()
            self.assertEqual(self.remember("I like tea"), [None])
            with self.assertRaises(es.Invalidated):
                store.embed("I like tea")
            with self.assertRaises(es.Invalidated):
                retriever.embed("I like tea")
        self.nothing_of_it(["I like tea"])

    def test_the_texts_after_it_go_too(self):
        """And what was going to be done with them isn't begun."""
        self.world.during, begun = self.erase_once(), []
        with self.assertRaises(es.Invalidated):
            with es.ready("I like tea", "with milk"):
                begun.append(True)
        self.assertEqual((begun, self.hook._found(), self.hook._own.generation), ([], {}, None))
        self.nothing_of_it(["I like tea"])

    def test_an_erasure_within_the_block_ends_the_next_one_in_it(self):
        begun = []
        with es.ready("I like tea"):
            self.hook.service.forget()
            with self.assertRaises(es.Invalidated):
                with es.ready("I like tea"):            # nothing to ask for: the vector is there
                    begun.append(True)
        self.assertEqual(begun, [])
        self.nothing_of_it(["I like tea"])

    def test_a_chat_goes_on(self):
        """The reply was delivered. It is not kept, and the next one is."""
        self.world.during, state = self.erase_once(), MagicMock()
        with patch.object(personality, "maybe_write_memory") as judged, redirect_stdout(io.StringIO()), \
                patch.object(es, "_now", return_value="2027-01-01 12:00"):
            personality._run_response_postprocessing("I like tea", "Noted!", state, self.bridge, self.book.revision, ("begun",))
            judged.assert_not_called()
            state.finish_completion.assert_not_called()
            state.add_fatigue.assert_called_once()
            self.assertEqual((personality.get_history(), self.counts(), self.here), ([], (0, 0), []))
            self.assertEqual(self.world.texts, ["2027-01-01 12:00 [user] I like tea"])
            personality._run_response_postprocessing("hello", "Good morning", state, self.bridge, self.book.revision, ("begun",))
            judged.assert_called_once()
            state.finish_completion.assert_called_once()
        self.assertEqual(set(self.vectors()), {"2027-01-01 12:00 [user] hello", "2027-01-01 12:00 [companion] Good morning"})

    def test_the_other_callers_go_on_too(self):
        def reply(**answer):
            return MagicMock(**{"json.return_value": {"response": json.dumps(answer)}})

        def thought():
            with patch.object(monologue, "generate_inner_thought", return_value="It is quiet today."):
                PerceptionLoop._run_inner_monologue(MagicMock(mind=self.bridge))

        def note():
            with patch.object(actions, "llm_post", return_value=reply(write=True, content="They like tea", type="SEMANTIC")), \
                    patch.object(actions, "_should_run_judgment", return_value=True):
                actions.maybe_write_memory("a", "b", MagicMock(), self.bridge, self.book.revision)

        def myself():
            with patch.object(self_model, "llm_post", return_value=reply(voice="calm and plain")):
                self_model.revise_during_sleep(self_model.SelfModel(self.own_db), MagicMock(), self.bridge)

        for call in (thought, note, myself):
            with self.subTest(call=call.__name__), redirect_stdout(io.StringIO()):
                self.world.texts.clear()
                self.world.during = self.erase_once()
                call()                                  # raises nothing
                self.assertEqual((len(self.world.texts), self.counts(), self.here), (1, (0, 0), []))

    def test_a_real_erasure(self):
        ids = self.remember(WRONG)
        self.world.texts.clear()
        self.world.during = self.erase_once(lambda: self.bridge.erasure().start("operation-1", ids))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.remember("I like tea"), [None])
        self.assertEqual(self.bridge.memory_condition(), "clear")
        self.nothing_of_it(["I like tea"])

    def test_an_answer_from_before_it_is_not_even_sent(self):
        revision = self.book.revision
        self.book.add(WRONG)
        with redirect_stdout(io.StringIO()):
            personality._run_response_postprocessing("about Max the cat", "Max!", MagicMock(), self.bridge, revision)
        self.nothing_of_it([])

    def test_no_erasure_between_the_check_and_the_commit(self):
        held = []
        with patch.object(store, "save_memory", side_effect=lambda *args: held.append(self.book.changing._is_owned())), \
                redirect_stdout(io.StringIO()):
            self.remember("I like tea")
        self.assertEqual(held, [True])


class ReflectionTest(Base):
    def test_a_belief_is_written_by_a_worker_that_was_started_before(self):
        self.remember("I like tea")
        self.world.now += 1000                          # it has ended since
        self.answer = lambda prompt: json.dumps([{"belief": "The user likes tea", "confidence": 0.9}])
        with redirect_stdout(io.StringIO()):
            self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertEqual(self.vectors()["[BELIEF] The user likes tea"], list(vector(len("[BELIEF] The user likes tea"))))
        self.assertEqual((len(self.world.workers), self.here), (2, []))

    def test_one_that_ended_before_the_write_is_no_success(self):
        self.remember("I like tea")
        self.answer = lambda prompt: json.dumps([{"belief": "The user likes tea", "confidence": 0.9}])
        self.world.now += 1000
        with patch.object(mind_calls, "answered", mind_calls.nothing), redirect_stdout(io.StringIO()):
            self.bridge.quick_reflect()
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(self.counts(), (1, 1))
        with redirect_stdout(io.StringIO()):
            self.bridge.quick_reflect()                 # and again, as usual
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertEqual(self.counts(), (2, 2))


class SwitchTest(calls.Base):
    def test_off_changes_nothing(self):
        before = store.embed, retriever.embed, reflect.embed, mind_calls.answered
        with patch.dict(os.environ):
            os.environ.pop("MINDFUL_EMBED_WORKER", None)
            with patch.object(embedding_transport, "read_manifest") as read:
                self.assertFalse(es.start())
            read.assert_not_called()
        self.assertEqual((store.embed, retriever.embed, reflect.embed, mind_calls.answered), before)
        self.remember("I like tea")
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})

    def test_on_without_a_manifest_stays_off(self):
        before = store.embed
        with patch.dict(os.environ, MINDFUL_EMBED_WORKER="1"), redirect_stdout(io.StringIO()), \
                patch.object(embedding_transport, "read_manifest", side_effect=FileNotFoundError):
            self.assertFalse(es.start())
        self.assertIs(store.embed, before)
        self.assertIsNone(es._active)

    def test_on_without_a_comparison_stays_off(self):
        """And with one it goes on, to the next reason: the fixture replaced store.embed."""
        manifest = wires.make_manifest()
        with tempfile.TemporaryDirectory() as name:
            record = Path(name) / "parity.json"
            with patch.dict(os.environ, MINDFUL_EMBED_WORKER="1"), patch.object(embedding_transport, "PARITY", record), \
                    patch.object(embedding_transport, "read_manifest", return_value=manifest), \
                    patch.object(embedding_transport, "snapshot", return_value=Path(name)), \
                    patch.object(embedding_transport, "Launcher"), patch.object(embedder, "_embedder_instance", None):
                for largest, why in ((None, "were not compared"), (1e-3, "were not compared"), (1e-7, "not as expected")):
                    if largest is not None:
                        record.write_text(json.dumps(embedding_transport.parity_record(manifest, largest, 8)))
                    with self.subTest(largest=largest), redirect_stdout(io.StringIO()) as said:
                        self.assertFalse(es.start())
                    self.assertIn(why, said.getvalue())
                    self.assertNotIn(name, said.getvalue())
        self.assertIsNone(es._active)

    def test_a_mind_that_is_not_as_expected(self):
        """store.embed is replaced by the fixture, so it isn't MIND's own any more."""
        hook = es.Hook(World().service(), lambda: None)
        with self.assertRaises(EmbeddingUnavailable):
            hook.install()
        self.assertIs(mind_calls.answered, mind_calls.nothing)

    def test_everything_is_put_back(self):
        def real(text):
            return [1.0]
        with patch.object(embedder, "embed", real), patch.object(store, "embed", real), \
                patch.object(retriever, "embed", real), patch.object(reflect, "embed", real):
            hook = es.Hook(World().service(), lambda: None)
            hook.install()
            self.assertIsNot(store.embed, real)
            with patch.object(es, "_active", hook):
                es.stop()
                self.assertIsNone(es._active)
            self.assertTrue(store.embed is retriever.embed is reflect.embed is real)
            self.assertIs(mind_calls.answered, mind_calls.nothing)
            self.assertTrue(hook.service._closed)


class SessionTest(unittest.TestCase):
    """start() with a session for the window in front. Everything it checks is made up."""

    def setUp(self):
        manifest = wires.make_manifest()

        def real(text):
            return [1.0]
        self.world, self.fullscreen = World(), MagicMock(spec=gpu._fullscreen_foreground, return_value=None)
        self.now, self.game, self.looks, self.real = 0.0, (), 0, real
        launcher = MagicMock(return_value=self.world.launch)
        for change in (patch.dict(os.environ, MINDFUL_EMBED_WORKER="1"), patch.object(es, "_active", None),
                       patch("mind.core.config.get_config", return_value=MagicMock(embed_model=embedding_transport.wire.MODEL)),
                       patch.object(recall, "_check_version"), patch.object(embedder, "_embedder_instance", None),
                       *(patch.object(module, "embed", real) for module in (embedder, store, retriever, reflect)),
                       patch.object(embedding_transport, "read_manifest", return_value=manifest),
                       patch.object(embedding_transport, "snapshot", return_value="place"), patch.object(embedding_transport, "check_parity"),
                       patch.object(embedding_transport, "Launcher", launcher), patch.object(gpu, "_fullscreen_foreground", self.fullscreen),
                       patch.object(calls.corrections, "get", return_value=MagicMock(**{"changing._is_owned.return_value": False})),
                       patch.object(es.EmbeddingService, "_start_watching")):
            change.start()
            self.addCleanup(change.stop)
        self.addCleanup(es.stop)

    def session(self):
        from mindful.core import desktop_session
        from types import SimpleNamespace
        before = self.looks
        value = desktop_session.grant(SimpleNamespace(look=self.look, clock=lambda: self.now), desk.WATCHED, lambda *_: True, 100.0)
        self.looks = before  # separate grant preflight from start() no-probe assertion
        return value

    def look(self):
        self.looks += 1
        return desk.look(at=self.now, names=("ordinary.exe", *self.game))

    def start(self, **kw):
        with redirect_stdout(io.StringIO()) as said:
            on = es.start(**kw)
        return on, said.getvalue()

    def test_the_default_stays_the_usual_look(self):
        self.assertTrue(self.start()[0])
        service = es._active.service
        self.assertIs(service._game, self.fullscreen)
        self.assertIsNone(service._prepare)
        service.embed("abc")
        self.fullscreen.assert_not_called()
        self.assertTrue(service.look())
        self.fullscreen.assert_called_once_with()
        self.fullscreen.return_value = "private title"
        self.assertFalse(service.look())

    def test_only_a_session_that_is_going_on(self):
        class Lookalike(desktop_policy.Retention):
            pass
        over, late = self.session(), self.session()
        over.revoke()
        late._clock = lambda: 5000.0
        for wrong in (lambda: False, True, False, "session", MagicMock(), over, late, desktop_policy.Retention(self.look, desk.WATCHED),
                      Lookalike(self.look, desk.WATCHED, desk.SAID, lambda: 0.0),
                      desktop_policy.Retention(self.look, desk.WATCHED, desk.SAID, lambda: self.now),
                      desktop_policy.Retention(self.look, desk.WATCHED, desktop_policy.Attestation(None, None, 0.0, 100.0), lambda: self.now)):
            on, said = self.start(idle_retention=wrong)
            self.assertFalse(on)
            self.assertIn("isn't a session", said)
            self.assertNotIn("rdinary", said)
            self.assertIsNone(es._active)
            self.assertTrue(store.embed is retriever.embed is reflect.embed is self.real)
        embedding_transport.read_manifest.assert_not_called()

    def test_every_other_condition_stays(self):
        with patch.object(embedding_transport, "check_parity", side_effect=ValueError):
            self.assertFalse(self.start(idle_retention=self.session())[0])
        with patch.object(embedder, "_embedder_instance", object()):
            self.assertFalse(self.start(idle_retention=self.session())[0])
        with patch.dict(os.environ, MINDFUL_EMBED_WORKER="0"):
            self.assertFalse(self.start(idle_retention=self.session())[0])
        self.assertIsNone(es._active)
        self.assertEqual((self.looks, self.world.workers), (0, []))

    def test_it_is_used_for_idle_workers_only(self):
        kept = self.session()
        self.assertTrue(self.start(idle_retention=kept)[0])
        service = es._active.service
        self.assertIs(service._game, kept)
        self.assertEqual((self.looks, self.world.workers), (0, []))         # switching it on looks at nothing
        self.assertEqual(store.embed.__self__, es._active)
        self.assertEqual(retriever.embed("abc"), list(vector(3)))
        self.assertEqual(self.looks, 0)
        self.assertTrue(service.look())
        self.game = ("fictionalgame.exe",)
        self.assertFalse(service.look())
        self.assertEqual(retriever.embed("abcd"), list(vector(4)))          # a text is still not refused
        self.assertEqual((len(self.world.workers), es._active.fallbacks), (2, 0))
        self.game = ()
        self.assertFalse(service.look())                                    # over for good
        self.fullscreen.assert_not_called()

    def test_what_runs_already_keeps_what_it_has(self):
        self.assertTrue(self.start()[0])
        before = es._active
        for given in (self.session(), lambda: False):
            self.assertFalse(self.start(idle_retention=given)[0])
        self.assertTrue(self.start()[0])
        self.assertIs(es._active, before)
        self.assertIs(before.service._game, self.fullscreen)
        es.stop()
        kept = self.session()
        self.assertTrue(self.start(idle_retention=kept)[0])
        self.assertTrue(self.start(idle_retention=kept)[0])
        self.assertFalse(self.start(idle_retention=self.session())[0])


class WarmTest(calls.Base):
    """Without the worker: MIND loads its model before a lock is taken and not after."""

    def setUp(self):
        super().setUp()
        personality.clear_history()
        self.addCleanup(personality.clear_history)
        self.loads = 0

        def load():
            self.assertFalse(self.book.changing._is_owned(), "loaded while the lock is held")
            for path in (self.mind_db, self.own_db):    # fails at once when somebody is writing
                with closing(sqlite3.connect(path, timeout=0)) as c:
                    c.execute("BEGIN IMMEDIATE")
                    c.rollback()
            embedder._embedder_instance = object()
            self.loads += 1

        def real(text):
            if embedder._embedder_instance is None:
                raise AssertionError("not loaded yet, so MIND would do it in here")
            return [1.0, 0.0]

        for module, name, value in ((embedder, "_embedder_instance", None), (embedder, "get_embedder", load),
                                    *((module, "embed", real) for module in (embedder, store, reflect, retriever))):
            change = patch.object(module, name, value)
            change.start()
            self.addCleanup(change.stop)

    def test_storing(self):
        self.remember("I like tea", "I like cake")
        self.assertEqual((set(self.status()), self.loads), ({"I like tea", "I like cake"}, 1))

    def test_a_conversation(self):
        """It is stored while the lock is held."""
        personality._run_response_postprocessing("hello there", "good morning", MagicMock(), self.bridge, self.book.revision)
        self.assertEqual((len(self.status()), self.loads), (2, 1))

    def test_an_inner_thought(self):
        with patch.object(monologue, "generate_inner_thought", return_value="It is quiet today."), redirect_stdout(io.StringIO()):
            PerceptionLoop._run_inner_monologue(MagicMock(mind=self.bridge))
        self.assertEqual((set(self.status()), self.loads), ({"[inner] It is quiet today."}, 1))

    def test_a_reflection(self):
        self.remember("I like tea")
        embedder._embedder_instance = None              # stored in an earlier session
        self.answer = lambda prompt: json.dumps([{"belief": "The user likes tea", "confidence": 0.9}])
        with redirect_stdout(io.StringIO()):
            self.bridge.quick_reflect()
        self.assertTrue(self.bridge.last_reflect_complete)
        self.assertIn("[BELIEF] The user likes tea", self.status())
        self.assertEqual(self.loads, 2)
        self.assertIs(mind_calls._prepare, mind_calls.nothing)

    def test_nothing_is_loaded_for_who_holds_the_lock_or_stores_elsewhere(self):
        with self.book.changing:
            es.warm(self.bridge)
        es.warm(MagicMock())
        self.assertEqual(self.loads, 0)

    def test_when_it_cannot_be_loaded_nothing_is_stored(self):
        """And MIND doesn't try again inside its transaction. A missing library, for
        which MIND ends the program, doesn't end Mindful."""
        for error in (SystemExit(1), OSError("private")):
            with self.subTest(error=error), patch.object(embedder, "get_embedder", side_effect=error) as load, \
                    patch.object(store, "save_memory") as save, redirect_stdout(io.StringIO()) as said:
                self.assertEqual(self.remember("I like tea"), [None])
                self.assertEqual(load.call_count, 1)
                with self.book.changing:
                    self.assertEqual(self.remember("I like tea"), [None])
                self.assertEqual(load.call_count, 1)
                save.assert_not_called()
                self.assertNotIn("private", said.getvalue())
        self.remember("I like tea")                     # the next time it can
        self.assertEqual(self.status(), {"I like tea": "ACTIVE"})

    def test_a_reflection_when_it_cannot_be_loaded(self):
        self.remember("I like tea")
        embedder._embedder_instance = None
        self.answer = lambda prompt: json.dumps([{"belief": "The user likes tea", "confidence": 0.9}])
        with patch.object(embedder, "get_embedder", side_effect=OSError), redirect_stdout(io.StringIO()):
            self.bridge.quick_reflect()
        self.assertFalse(self.bridge.last_reflect_complete)
        self.assertEqual(list(self.status()), ["I like tea"])


class ParityTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.manifest = Path(folder.name), wires.make_manifest()
        self.record = self.folder / "parity.json"

    def test_only_of_this_model_and_this_worker(self):
        t, good = embedding_transport, embedding_transport.parity_record(self.manifest, 1e-7, 8)
        with self.assertRaises(OSError):
            t.check_parity(self.manifest, self.record)
        self.record.write_text(json.dumps(good))
        t.check_parity(self.manifest, self.record)
        with self.assertRaises(ValueError):
            t.check_parity(wires.make_manifest(revision="b" * 40), self.record)
        for bad in ({**good, "largest difference": 1e-3}, {**good, "largest difference": 0}, {**good, "largest difference": float("nan")},
                    {**good, "largest difference": -1.0}, {**good, "texts": 0}, {**good, "texts": True}, {**good, "worker": "0" * 64}, {**good, "mind": "0" * 64},
                    {**good, "format": 2}, {**good, "more": 1}, {**good, "more": "x" * 5000}, [good], None):
            with self.subTest(bad=str(bad)[:80]), self.assertRaises(ValueError):
                self.record.write_text(json.dumps(bad))
                t.check_parity(self.manifest, self.record)

    def test_the_model_in_this_process(self):
        place, t = wires.make_cache(self.folder / "model"), embedding_transport
        with patch.object(t.wire, "same_libraries", return_value=True) as libraries:
            t.check_here(self.manifest, self.folder / "model")
            libraries.return_value = False
            with self.assertRaises(ValueError):
                t.check_here(self.manifest, self.folder / "model")
            libraries.return_value = True
            (place / "config.json").write_bytes(b"[]")
            with self.assertRaises(ValueError):
                t.check_here(self.manifest, self.folder / "model")

    def test_it_compares_with_the_function_of_mind_itself(self):
        config = MagicMock(embed_model=embedding_transport.wire.MODEL)
        with patch.dict(os.environ), patch("mind.core.config.get_config", return_value=config), \
                patch.object(embedder, "_embedder_instance", None), \
                patch.object(embedder, "embed", side_effect=lambda text: list(vector(len(text)))) as embed:
            self.assertEqual(bench.here(("a", "bc")), [vector(1), vector(2)])
            embed.side_effect = SystemExit(1)
            with self.assertRaises(RuntimeError):
                bench.here(("a",))
            embed.reset_mock()
            config.embed_model = "another"
            with self.assertRaises(ValueError):
                bench.here(("a",))
            embed.assert_not_called()

    def test_what_the_comparison_writes_down(self):
        same, far = [(vector(0), vector(0))], [(vector(0), vector(1))]
        for pairs, others, written in ((same, {"b" * 40: True}, True), (far, {}, False), (same, {"b" * 40: False}, False), (None, {}, False)):
            self.record.write_text("an earlier one")
            with self.subTest(others=others, written=written), redirect_stdout(io.StringIO()), \
                    patch.object(embedding_transport, "PARITY", self.record), \
                    patch.object(embedding_transport, "read_manifest", return_value=self.manifest), \
                    patch.object(embedding_transport, "snapshot", return_value=self.folder), \
                    patch.object(embedding_transport, "check_here"), patch.object(embedding_transport, "Launcher"), \
                    patch.object(tool, "other_revisions", return_value=others), \
                    patch.object(bench, "in_the_worker", side_effect=TimeoutError if pairs is None else None,
                                 return_value=([a for a, _ in pairs or []], {})), \
                    patch.object(bench, "here", return_value=[b for _, b in pairs or []]):
                self.assertEqual(bench.main(["--run", "--owner-agreed"]) == 0, written)
            self.assertEqual(self.record.exists(), written)
            if written:
                embedding_transport.check_parity(self.manifest, self.record)


class BenchTest(unittest.TestCase):
    def test_nothing_is_loaded_without_both(self):
        for options in ([], ["--run"], ["--owner-agreed"]):
            with patch.object(bench, "in_the_worker") as worker, patch.object(bench, "here") as here, redirect_stdout(io.StringIO()):
                self.assertEqual(bench.main(options), 0)
            worker.assert_not_called()
            here.assert_not_called()

    def test_verdict(self):
        same = bench.verdict([(vector(1), vector(1))])
        self.assertTrue(same["close enough"])
        self.assertEqual(same["equal to the last digit"], 1)
        almost = (1.0, 1e-7) + vector(0)[2:]
        self.assertEqual((bench.verdict([(vector(0), almost)])["close enough"], bench.verdict([(vector(0), almost)])["equal to the last digit"]), (True, 0))
        self.assertFalse(bench.verdict([(vector(0), vector(0)), (vector(0), vector(1))])["close enough"])
        with self.assertRaises(ValueError):
            bench.verdict([(vector(0), vector(0)[:-1])])

    def test_the_worker_is_ended_also_after_an_error(self):
        world = World()
        world.broken = True
        with self.assertRaises(OSError):
            bench.in_the_worker(world.launch, ("a", "b"))
        self.assertTrue(world.workers[0].dead)

    def test_other_revisions_in_the_cache(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name) / "model"
            wires.make_cache(folder)
            manifest = tool.build(folder, library=lambda library: "1.0")
            for revision, change in (("b" * 40, {"README.md": b"new words"}), ("c" * 40, {"config.json": b"{ }"})):
                for file, data in {**wires.CONTENT, **change}.items():
                    path = folder / "snapshots" / revision / file
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            self.assertEqual(tool.other_revisions(folder, manifest), {"b" * 40: True, "c" * 40: False})


if __name__ == "__main__":
    unittest.main()
