import unittest
from dataclasses import FrozenInstanceError, fields
from unittest.mock import patch

from mindful.memory import embedding_supervisor
from mindful.memory.embedding_supervisor import (
    DIMENSIONS, MAX_RELEASES, RELEASE_REASONS, EmbeddingSupervisor, EmbeddingUnavailable,
    ReleaseAttempt, Response,
)


VECTOR = (0.25,) * DIMENSIONS


class FakeWorker:
    def __init__(self):
        self.sent = []
        self.result = None
        self.fail_send = False
        self.fail_poll = False
        self.fail_stop = False
        self.terminated = 0
        self.on_poll = lambda: None

    def send(self, request):
        if self.fail_send:
            raise OSError("private")
        self.sent.append(request)

    def poll(self):
        self.on_poll()
        if self.fail_poll:
            raise OSError("private")
        result, self.result = self.result, None
        return result

    def terminate(self):
        self.terminated += 1
        if self.fail_stop:
            raise OSError("private")


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.allowed = True
        self.workers = []
        self.sup = EmbeddingSupervisor(
            self.factory, lambda: self.now, lambda: self.allowed,
            timeout=10, idle_ttl=20,
        )

    def factory(self):
        worker = FakeWorker()
        self.workers.append(worker)
        return worker

    @property
    def worker(self):
        return self.workers[-1]

    def submit(self):
        return self.sup.submit("synthetic", 4)

    def complete(self, request_id):
        self.worker.result = Response(request_id, 4, VECTOR)
        return self.sup.poll(4)

    def test_lazy_reuse_and_expiry(self):
        self.sup.tick(4)
        self.assertEqual(self.workers, [])
        first = self.submit()
        self.assertIsNone(self.sup.poll(4))
        self.assertEqual(self.complete(first), VECTOR)
        self.now = 19
        second = self.submit()
        self.assertGreater(second, first)
        self.assertEqual(self.complete(second), VECTOR)
        self.assertEqual(len(self.workers), 1)
        self.now = 39
        self.sup.tick(4)
        self.assertEqual(self.worker.terminated, 1)
        self.submit()
        self.assertEqual(len(self.workers), 2)

    def test_one_pending(self):
        first = self.submit()
        with self.assertRaisesRegex(EmbeddingUnavailable, "already pending"):
            self.submit()
        self.assertEqual(self.complete(first), VECTOR)

    def test_deadline_even_without_poll(self):
        self.submit()
        self.now = 10
        with self.assertRaisesRegex(EmbeddingUnavailable, "timed out"):
            self.sup.tick(4)
        self.assertEqual(self.worker.terminated, 1)

    def test_deadline_during_poll(self):
        request_id = self.submit()
        self.worker.result = Response(request_id, 4, VECTOR)
        self.worker.on_poll = lambda: setattr(self, "now", 10)
        with self.assertRaisesRegex(EmbeddingUnavailable, "timed out"):
            self.sup.poll(4)
        self.assertEqual(self.worker.terminated, 1)

    def test_generation_changed(self):
        request_id = self.submit()
        self.worker.result = Response(request_id, 4, VECTOR)
        with self.assertRaisesRegex(EmbeddingUnavailable, "stale memory"):
            self.sup.poll(5)
        self.assertEqual(self.worker.terminated, 1)

    def test_cancel_invalidates_request(self):
        first = self.submit()
        self.sup.cancel()
        self.assertEqual(self.worker.terminated, 1)
        second = self.submit()
        self.assertGreater(second, first)
        self.worker.result = Response(first, 4, VECTOR)
        with self.assertRaisesRegex(EmbeddingUnavailable, "invalid or stale"):
            self.sup.poll(4)
        self.assertEqual(self.worker.terminated, 1)

    def test_unknown_resource_fails_before_factory(self):
        self.allowed = None
        with self.assertRaisesRegex(EmbeddingUnavailable, "guard"):
            self.submit()
        self.assertEqual(self.workers, [])

    def test_game_during_response_discards_it(self):
        request_id = self.submit()
        self.worker.result = Response(request_id, 4, VECTOR)
        self.worker.on_poll = lambda: setattr(self, "allowed", False)
        with self.assertRaisesRegex(EmbeddingUnavailable, "guard"):
            self.sup.poll(4)
        self.assertEqual(self.worker.terminated, 1)

    def test_guard_exception_no_private_message(self):
        def bad_guard():
            raise OSError("private simulated data")
        self.sup.safe = bad_guard
        with self.assertRaisesRegex(EmbeddingUnavailable, "^resource guard blocked$"):
            self.submit()

    def test_idle_game_stops_worker(self):
        self.complete(self.submit())
        self.allowed = False
        with self.assertRaisesRegex(EmbeddingUnavailable, "guard"):
            self.sup.tick(4)
        self.assertEqual(self.worker.terminated, 1)

    def test_invalid_response(self):
        for make in (
            lambda i: Response(i + 1, 4, VECTOR),
            lambda i: Response(i, 3, VECTOR),
            lambda i: Response(i, 4, VECTOR[:-1]),
            lambda i: Response(i, 4, (float("nan"),) + VECTOR[1:]),
            lambda i: Response(i, 4, (float("inf"),) + VECTOR[1:]),
            lambda i: Response(i, 4, (True,) + VECTOR[1:]),
            lambda i: Response(i, 4, (10**1000,) + VECTOR[1:]),
            lambda i: Response(i, 4, list(VECTOR)),
            lambda i: {"id": i, "vector": VECTOR},
        ):
            with self.subTest(make=make):
                request_id = self.submit()
                self.worker.result = make(request_id)
                with self.assertRaisesRegex(EmbeddingUnavailable, "invalid"):
                    self.sup.poll(4)
                self.assertEqual(self.worker.terminated, 1)

    def test_bad_send_and_poll_are_generic_and_cleanup(self):
        self.complete(self.submit())
        self.worker.fail_send = True
        with self.assertRaisesRegex(EmbeddingUnavailable, "^worker startup or send failed$"):
            self.submit()
        self.assertEqual(self.worker.terminated, 1)
        self.submit()
        self.worker.fail_poll = True
        with self.assertRaisesRegex(EmbeddingUnavailable, "^worker response failed$"):
            self.sup.poll(4)
        self.assertEqual(self.worker.terminated, 1)

    def test_factory_error_is_explicit(self):
        def broken():
            raise OSError("private")
        self.sup.factory = broken
        with self.assertRaisesRegex(EmbeddingUnavailable, "^worker startup or send failed$"):
            self.submit()
        self.sup.factory = self.factory
        self.assertEqual(self.complete(self.submit()), VECTOR)

    def test_unconfirmed_cleanup_blocks_other_worker(self):
        self.submit()
        self.worker.fail_stop = True
        with self.assertRaisesRegex(EmbeddingUnavailable, "cleanup unconfirmed"):
            self.sup.cancel()
        with self.assertRaisesRegex(EmbeddingUnavailable, "cleanup unconfirmed"):
            self.submit()
        self.assertEqual(len(self.workers), 1)
        self.worker.fail_stop = False
        self.sup.cancel()
        self.submit()
        self.assertEqual(len(self.workers), 2)

    def test_bad_request_no_factory(self):
        for text, generation in (("", 4), ("x"*16385, 4), ("x", True), ("x", -1)):
            with self.assertRaisesRegex(EmbeddingUnavailable, "invalid"):
                self.sup.submit(text, generation)
        self.assertEqual(self.workers, [])


class ReleaseDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.make()

    def make(self, diagnostics=True):
        self.now, self.reads, self.allowed, self.workers = 0.0, 0, True, []
        self.sup = EmbeddingSupervisor(
            self.factory, self.clock, lambda: self.allowed,
            timeout=30, idle_ttl=60, diagnostics=diagnostics,
        )

    def factory(self):
        self.workers.append(FakeWorker())
        return self.workers[-1]

    def clock(self):
        self.reads += 1
        if isinstance(self.now, Exception):
            raise self.now
        return self.now

    def idle(self):
        """A worker that has just answered. Returns it."""
        request_id = self.sup.submit("private text", 4)
        self.workers[-1].result = Response(request_id, 4, VECTOR)
        self.assertEqual(self.sup.poll(4), VECTOR)
        self.reads = 0
        return self.workers[-1]

    def seen(self, *expected):
        self.assertEqual(self.sup.release_diagnostics, tuple(ReleaseAttempt(*e) for e in expected))

    def test_idle_ttl_once(self):
        worker = self.idle()
        self.now = 59.999
        self.sup.tick(4)
        self.assertTrue(self.sup.running)
        self.seen()
        for self.now in (60.0, 60.0, 61.0, 500.0):
            self.sup.tick(4)
            self.assertIsNone(self.sup.poll(4))
            self.seen(("idle_ttl", 60.0, True))
        self.assertEqual((worker.terminated, len(self.workers)), (1, 1))

    def test_idle_ttl_found_by_a_submit_that_may_not_start(self):
        self.idle()
        self.now = 60.0
        for _ in range(2):
            with self.assertRaisesRegex(EmbeddingUnavailable, "no worker running"):
                self.sup.submit("private text", 4, may_start=False)
            self.seen(("idle_ttl", 60.0, True))
        self.assertEqual(len(self.workers), 1)

    def test_unconfirmed_and_then_confirmed(self):
        worker = self.idle()
        worker.fail_stop, self.now = True, 60.0
        with self.assertRaisesRegex(EmbeddingUnavailable, "cleanup unconfirmed"):
            self.sup.tick(4)
        self.assertTrue(self.sup.quarantined)
        for call in (lambda: self.sup.tick(4), lambda: self.sup.submit("private text", 4)):
            with self.assertRaisesRegex(EmbeddingUnavailable, "cleanup unconfirmed"):
                call()                              # blocked, and not an attempt
        self.seen(("idle_ttl", 60.0, False))
        worker.fail_stop = False
        self.sup.cancel("fullscreen_guard")
        self.seen(("idle_ttl", 60.0, False), ("quarantine_retry", None, True))
        self.assertEqual((worker.terminated, len(self.workers)), (2, 1))
        self.assertFalse(self.sup.quarantined)

    def test_both_attempts_when_a_start_is_blocked_and_cleanup_fails(self):
        """The supervisor calls terminate() twice there, as it always did."""
        def factory():
            worker = self.factory()
            worker.fail_stop, self.allowed = True, False
            return worker

        self.sup.factory = factory
        with self.assertRaisesRegex(EmbeddingUnavailable, "cleanup unconfirmed"):
            self.sup.submit("private text", 4)
        self.assertEqual(self.workers[0].terminated, 2)
        self.seen(("resource_guard", None, False), ("quarantine_retry", None, False))

    def test_failures_have_a_fixed_reason(self):
        def late(worker):
            self.now = 30.0

        def blocked(worker):
            self.allowed = False

        def no_clock(worker):
            self.now = OSError("private")

        def wrong(worker):
            worker.result = Response(99, 4, VECTOR)

        def not_finite(worker):
            worker.result = Response(1, 4, (float("nan"),) + VECTOR[1:])

        for change, generation, reason in (
            (late, 4, "timed_out"),
            (blocked, 4, "resource_guard"),
            (no_clock, 4, "clock_unavailable"),
            (lambda worker: None, 5, "stale_generation"),
            (lambda worker: setattr(worker, "fail_poll", True), 4, "response_failed"),
            (wrong, 4, "invalid_response"),
            (not_finite, 4, "invalid_response"),
        ):
            with self.subTest(reason=reason):
                self.make()
                self.sup.submit("private text", 4)
                change(self.workers[0])
                with self.assertRaises(EmbeddingUnavailable):
                    self.sup.poll(generation)
                self.seen((reason, None, True))
                self.assertEqual(self.workers[0].terminated, 1)

    def test_failed_send(self):
        self.idle().fail_send = True
        with self.assertRaisesRegex(EmbeddingUnavailable, "^worker startup or send failed$"):
            self.sup.submit("private text", 4)
        self.seen(("start_or_send_failed", None, True))

    def test_factory_failure_is_no_release(self):
        def broken():
            raise OSError("private")
        self.sup.factory = broken
        with self.assertRaisesRegex(EmbeddingUnavailable, "^worker startup or send failed$"):
            self.sup.submit("private text", 4)
        self.sup.cancel()
        self.seen()

    def test_cancel_reads_the_clock_once_and_only_while_idle(self):
        self.idle()
        self.now = 1.5
        self.sup.cancel()
        self.assertEqual(self.reads, 1)
        self.sup.cancel()                           # no worker
        self.assertEqual(self.reads, 1)
        self.sup.submit("private text", 4)
        self.reads = 0
        self.sup.cancel()                           # not idle
        self.assertEqual(self.reads, 0)
        self.seen(("cancelled", 1.5, True), ("cancelled", None, True))

    def test_a_bad_clock_does_not_keep_the_worker(self):
        for bad in (float("nan"), float("inf"), None, True, "private", 10**1000, OSError("private"), -1.0):
            with self.subTest(kind=type(bad).__name__):
                self.make()
                worker = self.idle()
                self.now = bad
                self.sup.cancel()
                self.seen(("cancelled", None, True))
                self.assertEqual((worker.terminated, self.reads, self.sup.running), (1, 1, False))

    def test_a_clock_that_fails_in_a_tick_is_not_read_again(self):
        worker = self.idle()
        self.now = OSError("private")
        with self.assertRaisesRegex(EmbeddingUnavailable, "^clock unavailable$"):
            self.sup.tick(4)
        self.seen(("clock_unavailable", None, True))
        self.assertEqual((worker.terminated, self.reads), (1, 1))

    def test_a_failing_diagnostic_changes_nothing(self):
        with patch.object(embedding_supervisor, "ReleaseAttempt", side_effect=MemoryError):
            worker = self.idle()
            worker.fail_stop = True
            with self.assertRaisesRegex(EmbeddingUnavailable, "cleanup unconfirmed"):
                self.sup.cancel()
            self.assertTrue(self.sup.quarantined)
            worker.fail_stop = False
            self.sup.cancel()
        self.assertFalse(self.sup.running or self.sup.quarantined)
        self.seen()

    def test_off_keeps_and_reads_nothing(self):
        self.assertIsNone(EmbeddingSupervisor(self.factory, self.clock, lambda: True)._releases)
        self.make(diagnostics=False)
        with patch.object(embedding_supervisor, "ReleaseAttempt") as made:
            worker = self.idle()
            self.sup.cancel()
            self.assertEqual((worker.terminated, self.reads), (1, 0))
            self.idle()
            self.now = 60.0
            self.sup.tick(4)
            self.assertEqual(self.reads, 1)
            self.idle().fail_stop = True
            with self.assertRaises(EmbeddingUnavailable):
                self.sup.cancel()
        made.assert_not_called()
        self.assertIsNone(self.sup._releases)
        self.assertEqual(self.sup.release_diagnostics, ())

    def test_bounded_and_oldest_first(self):
        early = None
        for age in range(MAX_RELEASES + 8):
            self.idle()
            self.now += age
            self.sup.cancel()
            early = early or self.sup.release_diagnostics
        self.assertEqual([r.idle_seconds for r in self.sup.release_diagnostics],
                         [float(age) for age in range(8, MAX_RELEASES + 8)])
        self.assertEqual(early, (ReleaseAttempt("cancelled", 0.0, True),))

    def test_immutable_and_nothing_private(self):
        worker = self.idle()
        worker.fail_stop = True
        with self.assertRaises(EmbeddingUnavailable):
            self.sup.cancel("private/path")
        found = self.sup.release_diagnostics
        self.assertIs(type(found), tuple)
        self.assertEqual([f.name for f in fields(ReleaseAttempt)], ["reason", "idle_seconds", "confirmed"])
        self.assertEqual(found, (ReleaseAttempt("other", 0.0, False),))
        self.assertIn(found[0].reason, RELEASE_REASONS)
        self.assertNotIn("private", repr(found))
        with self.assertRaises(FrozenInstanceError):
            found[0].reason = "idle_ttl"

    def test_a_str_subclass_is_neither_called_nor_kept(self):
        calls = []

        class Sneaky(str):
            def __hash__(self):
                calls.append("hash")
                return str.__hash__(self)

            def __eq__(self, other):
                calls.append("eq")
                return str.__eq__(self, other)

            def __repr__(self):
                calls.append("repr")
                return self.secret

        reason = Sneaky("idle_ttl")                 # equal to an allowed reason
        reason.secret = "private sentinel"
        worker = self.idle()
        self.sup.cancel(reason)
        self.assertEqual(calls, [])
        found = self.sup.release_diagnostics
        self.assertEqual(len(found), 1)
        self.assertIs(type(found[0].reason), str)
        self.assertNotIn("private", repr(found))
        self.seen(("other", 0.0, True))
        self.assertEqual((worker.terminated, self.sup.running, self.sup.quarantined), (1, False, False))


if __name__ == "__main__":
    unittest.main()
