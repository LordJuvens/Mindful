import unittest

from mindful.memory.embedding_supervisor import (
    DIMENSIONS, EmbeddingSupervisor, EmbeddingUnavailable, Response,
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


if __name__ == "__main__":
    unittest.main()
