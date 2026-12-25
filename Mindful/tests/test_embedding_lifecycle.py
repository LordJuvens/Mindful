"""Real Windows service/transport lifecycle with an explicitly fake worker.

No model, database, cache, manifest file, parity marker, external service,
or UI is touched. Existing service/supervisor tests cover fake-clock races
and MIND's actual integration using synthetic databases. This adds the gap:
the live watcher, Windows owned job and process-private residency.

Set MINDFUL_TEST_NATIVE_LIFECYCLE=1, then run in a fresh interpreter:
python -I -B tests/test_embedding_lifecycle.py
Set MINDFUL_TEST_REAL_TTL=1 to also qualify the actual 60s idle policy.
"""
import ctypes
import hashlib
import os
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mindful.memory import embedding_service as es
from mindful.memory import embedding_transport as tr
from mindful.memory import embedding_worker as w

MODEL_MODULES = {"torch", "sentence_transformers", "transformers", "ctranslate2", "onnxruntime", "cuda", "cupy"}
SIZE = 16 * 1024 * 1024


def make_manifest():
    data = {"config.json": b"{}", "modules.json": b"[]",
            "model.safetensors": b"not a model", "1_Pooling/config.json": b"{}"}
    return {"format": 1, "model": w.MODEL, "revision": "a" * 40,
            "dimensions": w.DIMENSIONS, "normalized": True,
            "libraries": {name: "1.0" for name in w.LIBRARIES},
            "files": {name: {"size": len(value), "sha256": hashlib.sha256(value).hexdigest()}
                      for name, value in data.items()}}


def expected(text):
    return [1.0 if n == len(text) % w.DIMENSIONS else 0.0 for n in range(w.DIMENSIONS)]


def model_free():
    return not any(name.split(".")[0] in MODEL_MODULES for name in sys.modules)


def private_bytes(handle):
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                    ("peak_ws", ctypes.c_size_t), ("ws", ctypes.c_size_t),
                    ("peak_paged", ctypes.c_size_t), ("paged", ctypes.c_size_t),
                    ("peak_nonpaged", ctypes.c_size_t), ("nonpaged", ctypes.c_size_t),
                    ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t),
                    ("private", ctypes.c_size_t)]
    query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    query.restype = wintypes.BOOL
    found = Counters()
    found.cb = ctypes.sizeof(found)
    if not query(handle, ctypes.byref(found), found.cb):
        raise OSError("private memory query failed")
    return found.private


class ObservedWindowsApi(tr.WindowsApi):
    """Delegate real Windows calls; remember only owned-job cleanup evidence.

    The one fault seam simulates unconfirmed termination after calling the
    native method. It does not kill or inspect any unrelated process.
    """
    def __init__(self):
        super().__init__()
        self.created = 0
        self.confirmed_gone = 0
        self.empty_observations = 0
        self.withhold_confirmation = False

    def create_suspended(self, *args):
        process, thread = super().create_suspended(*args)
        self.created += 1
        return process, thread

    def gone(self, handle, milliseconds):
        gone = super().gone(handle, milliseconds)
        if gone:
            self.confirmed_gone += 1
        return gone and not self.withhold_confirmation

    def active(self, job):
        found = super().active(job)
        if found == 0:
            self.empty_observations += 1
        return found


@unittest.skipUnless(sys.platform == "win32" and os.environ.get("MINDFUL_TEST_NATIVE_LIFECYCLE") == "1",
                     "explicit Windows opt-in: MINDFUL_TEST_NATIVE_LIFECYCLE=1")
class RealLifecycle(unittest.TestCase):
    def setUp(self):
        self.assertTrue(model_free(), "run model-free tests in a fresh interpreter")
        self.api = ObservedWindowsApi()
        self.factory = tr.Launcher(make_manifest(), "synthetic-lifecycle-only", api=self.api,
                                   python=sys._base_executable,
                                   script=Path(__file__).with_name("fake_embedding_lifecycle_worker.py"))
        self.workers = []
        self.game = False
        self.service = None
        self.addCleanup(self.cleanup_workers)

    def launch(self):
        worker = self.factory()
        self.workers.append(worker)
        return worker

    def make_service(self, **kw):
        self.service = es.EmbeddingService(self.launch, game=lambda: self.game, diagnostics=True, **kw)
        return self.service

    def cleanup_workers(self):
        self.api.withhold_confirmation = False
        if self.service is not None:
            self.service.close()
        for worker in self.workers:
            worker.terminate()
        self.factory.clean_up()

    def until(self, condition, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if condition():
                return
            time.sleep(0.02)
        self.fail("bounded wait elapsed")

    def live(self, worker):
        self.assertTrue(worker._api.in_job(worker._job, worker._process))
        self.assertGreater(worker._api.active(worker._job), 0)
        self.assertFalse(worker._api.gone(worker._process, 0))
        self.assertGreaterEqual(private_bytes(worker._process), SIZE)

    def ended(self, worker, *, watcher=True):
        self.until(lambda: worker._confirmed)
        if watcher:
            self.until(lambda: not self.service._watching)
        self.assertIsNone(worker._job)
        self.assertIsNone(worker._process)
        self.assertGreaterEqual(self.api.confirmed_gone, 1)
        self.assertGreaterEqual(self.api.empty_observations, 1)
        self.assertTrue(model_free())

    def request(self, text, **kw):
        self.assertEqual(self.service.embed(text, **kw), expected(text))

    def test_warm_reuse_refresh_real_watcher_and_restart(self):
        service = self.make_service(idle=4.0)
        for text in ("a", "bc", "abc", "abcd", "abcde", "abcdef", "abcdefg", "abcdefgh"):
            self.request(text)
        one = self.workers[0]
        self.assertEqual(self.api.created, 1)
        self.live(one)
        first_idle = time.monotonic()
        time.sleep(2.0)
        self.request("refresh", may_start=False)
        refreshed = time.monotonic()
        # The original deadline has now passed, but the refreshed one has not.
        time.sleep(max(0, first_idle + 4.2 - time.monotonic()))
        self.assertLess(time.monotonic() - refreshed, 4)
        self.live(one)
        self.ended(one)
        elapsed = time.monotonic() - refreshed
        release = service.release_diagnostics[-1]
        self.assertEqual((release.reason, release.confirmed), ("idle_ttl", True))
        self.assertGreaterEqual(release.idle_seconds, 4)
        # Distinguish expiry from the refreshed age versus the first age.
        self.assertGreaterEqual(elapsed, 3.9)
        self.assertLess(elapsed, 4 + es.LOOK_EVERY + tr.STOP_WAIT + 3)
        with self.assertRaises(es.EmbeddingUnavailable):
            service.embed("no restart", may_start=False)
        self.assertEqual(self.api.created, 1)
        self.request("new")
        self.assertEqual(self.api.created, 2)
        two = self.workers[1]
        self.assertIsNot(two, one)
        self.live(two)
        service.close()
        self.ended(two)
        self.assertEqual(service.release_diagnostics[-1].reason, "explicit_close")

    @unittest.skipUnless(os.environ.get("MINDFUL_TEST_REAL_TTL") == "1",
                         "explicit opt-in: actual 60s watcher qualification")
    def test_production_idle_ttl_actual_owned_release(self):
        service = self.make_service()
        self.assertEqual(service._boss.idle_ttl, 60.0)
        parent = self.api._winapi.GetCurrentProcess()
        parent_before = private_bytes(parent)
        self.request("production policy")
        child = self.workers[0]
        self.live(child)
        child_private = private_bytes(child._process)
        parent_warm = private_bytes(parent)
        idle_at = time.monotonic()
        time.sleep(55)
        self.live(child)
        self.ended(child)
        elapsed = time.monotonic() - idle_at
        release = service.release_diagnostics[-1]
        self.assertEqual((release.reason, release.confirmed), ("idle_ttl", True))
        self.assertGreaterEqual(release.idle_seconds, 60.0)
        self.assertLess(elapsed, 60 + es.LOOK_EVERY + tr.STOP_WAIT + 3)
        parent_after = private_bytes(parent)
        # Exact handle/job evidence, not a model or whole-app memory claim.
        print("synthetic 60s lifecycle: "
              f"release_s={release.idle_seconds:.3f}; observed_s={elapsed:.3f}; "
              f"child_private_mib={child_private / 2**20:.2f}; "
              f"parent_before/warm/after_mib={parent_before / 2**20:.2f}/"
              f"{parent_warm / 2**20:.2f}/{parent_after / 2**20:.2f}; "
              "confirmed_owned_job_empty=true; child_model_imports=false; parent_model_imports=false")

    def test_concurrent_requests_one_worker_then_game_idle_release(self):
        service = self.make_service(idle=20)
        texts = ["x" * n for n in range(1, 9)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            actual = list(pool.map(service.embed, texts))
        self.assertEqual(actual, [expected(text) for text in texts])
        self.assertEqual(self.api.created, 1)
        child = self.workers[0]
        self.live(child)
        self.game = True
        self.ended(child)
        self.assertEqual(service.release_diagnostics[-1].reason, "fullscreen_guard")
        # Existing policy: a game ends an idle worker; it is not a request refusal.

    def test_pending_generation_and_close_release_real_worker(self):
        service = self.make_service(idle=20)
        self.request("start")
        one = self.workers[0]
        generation = service.generation
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(service.embed, "fixture-hang")
            self.until(lambda: one._waiting is not None)
            service.forget()
            with self.assertRaises(es.Invalidated):
                pending.result(timeout=10)
        self.ended(one)
        with self.assertRaises(es.Invalidated):
            service.embed("invalid old", generation=generation)
        self.assertEqual(self.api.created, 1)
        self.request("replacement")
        two = self.workers[1]
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(service.embed, "fixture-hang")
            self.until(lambda: two._waiting is not None)
            service.close()
            with self.assertRaises(es.EmbeddingUnavailable):
                pending.result(timeout=10)
        self.ended(two)
        with self.assertRaises(es.EmbeddingUnavailable):
            service.embed("after close")
        self.assertEqual(self.api.created, 2)

    def test_unconfirmed_cleanup_blocks_replacement_until_native_confirmation(self):
        service = self.make_service(watch=False)
        self.request("start")
        first = self.workers[0]
        self.api.withhold_confirmation = True
        service.forget()
        self.assertTrue(service._boss.quarantined)
        self.assertFalse(first._confirmed)
        for _ in range(2):
            with self.assertRaises(es.EmbeddingUnavailable):
                service.embed("no duplicate")
        self.assertEqual(self.api.created, 1)
        self.assertFalse(service.release_diagnostics[-1].confirmed)
        self.api.withhold_confirmation = False
        with service._lock:
            self.assertFalse(service.look())
        self.ended(first)
        self.assertEqual(service.release_diagnostics[-1].reason, "quarantine_retry")
        self.request("new")
        self.assertEqual(self.api.created, 2)

    def test_warm_timeout_releases_owned_process(self):
        service = self.make_service(cold=20, warm=0.5, idle=20)
        self.request("start")
        child = self.workers[0]
        with self.assertRaisesRegex(es.EmbeddingUnavailable, "timed out"):
            service.embed("fixture-hang")
        self.ended(child)
        self.assertEqual(service.release_diagnostics[-1].reason, "timed_out")
        self.assertEqual(self.api.created, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

