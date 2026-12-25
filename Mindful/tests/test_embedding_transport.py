"""The embedding worker and the transport, without a model. The last class starts a real
process with a made-up embedder (fake_embedding_worker.py), only on Windows."""

import hashlib
import io
import json
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import embedding_checkpoint as tool
from mindful.memory import embedding_transport as t
from mindful.memory import embedding_worker as w
from mindful.memory.embedding_supervisor import EmbeddingSupervisor, EmbeddingUnavailable, Request

REVISION = "a" * 40
UNIT = [1.0] + [0.0] * (w.DIMENSIONS - 1)
CONTENT = {"modules.json": b"[]", "config.json": b"{}", "model.safetensors": b"not a model", "1_Pooling/config.json": b"{}"}


def make_manifest(**changes):
    return {"format": 1, "model": w.MODEL, "revision": REVISION, "dimensions": 384, "normalized": True,
            "libraries": {name: "1.0" for name in w.LIBRARIES},
            "files": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in CONTENT.items()}, **changes}


def make_cache(folder: Path) -> Path:
    (folder / "refs").mkdir(parents=True)
    (folder / "refs" / "main").write_text(REVISION)
    for name, data in CONTENT.items():
        path = folder / "snapshots" / REVISION / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return folder / "snapshots" / REVISION


class FakeApi:
    """Numbers as handles. Keeps what is open and in which order things happened."""

    def __init__(self):
        self.next, self.open, self.did, self.sent, self.answers = 10, set(), [], bytearray(), bytearray()
        self.room, self.ends, self.left, self.held, self.fail = 10 ** 9, True, 0, True, set()

    def _new(self):
        self.next += 1
        self.open.add(self.next)
        return self.next

    def _do(self, name):
        self.did.append(name)
        if name in self.fail:
            raise OSError("private")

    def new_job(self):
        self._do("new_job")
        return self._new()

    def pipe(self, size):
        self._do("pipe")
        return self._new(), self._new()

    def for_child(self, handle):
        assert handle in self.open
        return self._new()

    def null(self):
        return self._new()

    def create_suspended(self, argv, env, cwd, *ends):
        self._do("create")
        self.argv, self.env = argv, env
        assert set(ends) <= self.open and len(set(ends)) == 3
        return self._new(), self._new()

    def assign(self, job, process):
        self._do("assign")

    def in_job(self, job, process):
        return self.held

    def resume(self, thread):
        self._do("resume")

    def nonblocking(self, handle):
        self._do("nonblocking")

    def write(self, handle, data):
        assert handle in self.open
        self._do("write")
        done = min(self.room, len(data))
        self.room -= done
        self.sent += data[:done]
        return done

    def available(self, handle):
        assert handle in self.open
        self._do("available")
        return len(self.answers)

    def read(self, handle, size):
        data = bytes(self.answers[:size])
        del self.answers[:size]
        return data

    def kill_job(self, job):
        assert job in self.open
        self._do("kill_job")

    def kill_process(self, process):
        self._do("kill_process")

    def gone(self, process, milliseconds):
        assert process in self.open and milliseconds <= 5000
        self._do("gone")
        return self.ends

    def active(self, job):
        return self.left

    def close(self, handle):
        self.open.remove(handle)            # KeyError when it is closed twice


def sent_frames(data):
    source, found = io.BytesIO(bytes(data)), []
    while (frame := w.read_frame(source)) is not None:
        found.append(frame)
    return found


class Frames(unittest.TestCase):
    def test_round_trip_is_exact(self):
        values = [0.1 / 3 ** (n % 7) for n in range(w.DIMENSIONS)]
        length = sum(v * v for v in values) ** 0.5
        values = [v / length for v in values]
        frame = w.pack(w.VECTOR, 7, 3, w.pack_vector(values))
        self.assertEqual(w.unpack_vector(w.read_frame(io.BytesIO(frame))[3]), tuple(values))

    def test_header_limits(self):
        for header in (b"", b"x" * w.HEADER.size, w.HEADER.pack(b"MFE2", 3, 1, 1, 1), w.HEADER.pack(w.MAGIC, 9, 1, 1, 1),
                       w.HEADER.pack(w.MAGIC, w.REQUEST, 1, 1, 0), w.HEADER.pack(w.MAGIC, w.REQUEST, 1, 1, 4 * w.MAX_CHARS + 1),
                       w.HEADER.pack(w.MAGIC, w.VECTOR, 1, 1, 8 * 383), w.HEADER.pack(w.MAGIC, w.VECTOR, 1, 1, 2 ** 32 - 1),
                       w.HEADER.pack(w.MAGIC, w.REQUEST, 2 ** 64 - 1, 1, 1)):
            with self.subTest(header=header[:8]), self.assertRaises(w.BadFrame):
                w.unpack_header(header)

    def test_a_length_that_is_too_large_is_refused_before_reading(self):
        source = io.BytesIO(w.HEADER.pack(w.MAGIC, w.REQUEST, 1, 1, 2 ** 31) + b"rest")
        with self.assertRaises(w.BadFrame):
            w.read_frame(source)
        self.assertEqual(source.read(), b"rest")

    def test_vectors_that_are_none(self):
        nan, inf = float("nan"), float("inf")
        for values in ([0.0] * 384, UNIT[:-1], UNIT + [0.0], [nan] + UNIT[1:], [inf] + UNIT[1:], [1] + UNIT[1:], tuple(UNIT), [2.0] + UNIT[1:], [1e300] * 384):
            with self.subTest(first=values[0]), self.assertRaises((w.BadFrame, OverflowError)):
                w.pack_vector(values)
        for first in (nan, inf, 0.0, 2.0):
            with self.subTest(first=first), self.assertRaises(w.BadFrame):
                w.unpack_vector(w.NUMBERS.pack(first, *UNIT[1:]))


class Checkpoint(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "model"
        self.place = make_cache(self.folder)

    def test_manifest_is_strict(self):
        self.assertEqual(w.check_manifest(make_manifest()), make_manifest())
        files = make_manifest()["files"]
        about = files["config.json"]
        bad = [{"format": 2}, {"format": True}, {"model": "other"}, {"revision": "main"}, {"dimensions": 768}, {"normalized": 1},
               {"libraries": {}}, {"files": {}}, {"extra": 1}, {"files": {**files, "../x": about}}, {"files": {**files, "/x": about}},
               {"files": {**files, "a/../x": about}}, {"files": {**files, "c:x": about}}, {"files": {**files, "a\\x": about}},
               {"files": {**files, "x": {"size": -1, "sha256": "0" * 64}}}, {"files": {**files, "x": {"size": 1, "sha256": "0"}}},
               {"files": {**files, "x": {"size": 2 ** 40, "sha256": "0" * 64}}}]
        for change in bad:
            with self.subTest(change=str(change)[:60]), self.assertRaises(w.BadManifest):
                w.check_manifest(make_manifest(**change))
        for other in (None, [], {}, "x"):
            with self.assertRaises(w.BadManifest):
                w.check_manifest(other)

    def test_every_difference_in_the_files_counts(self):
        self.assertTrue(w.same_files(self.place, make_manifest()))
        (self.place / "extra.json").write_bytes(b"{}")
        self.assertFalse(w.same_files(self.place, make_manifest()))
        (self.place / "extra.json").unlink()
        (self.place / "model.safetensors").write_bytes(b"not a madel")
        self.assertFalse(w.same_files(self.place, make_manifest()))
        (self.place / "model.safetensors").unlink()
        self.assertFalse(w.same_files(self.place, make_manifest()))

    def test_nothing_is_loaded_unless_all_of_it_is_right(self):
        def code(root, manifest, same=True):
            with patch.object(w, "same_libraries", return_value=same), patch.object(w, "_load", side_effect=RuntimeError) as load:
                with self.assertRaises(w._Failed) as failed:
                    w.prepare(root, manifest)
            return failed.exception.code, load.called

        self.assertEqual(code(str(self.place), make_manifest()), (w.BAD_LOAD, True))
        self.assertEqual(code(str(self.place), make_manifest(), same=False), (w.BAD_LIBRARIES, False))
        self.assertEqual(code(str(self.place), make_manifest(revision="b" * 40)), (w.BAD_CHECKPOINT, False))
        self.assertEqual(code("relative/" + REVISION, make_manifest()), (w.BAD_CHECKPOINT, False))
        self.assertEqual(code(str(self.folder / "gone" / REVISION), make_manifest()), (w.BAD_CHECKPOINT, False))

    def test_only_the_revision_that_mind_would_use(self):
        self.assertEqual(t.snapshot(make_manifest(), self.folder), self.place.absolute())
        (self.folder / "refs" / "main").write_text("b" * 40)
        with self.assertRaises(ValueError):
            t.snapshot(make_manifest(), self.folder)

    def test_where_the_cache_is(self):
        self.assertEqual(t.model_folder({"HF_HUB_CACHE": "one", "HF_HOME": "two"}).parts[0], "one")
        self.assertEqual(t.model_folder({"HF_HOME": "two"}).parts[:2], ("two", "hub"))
        self.assertEqual(t.model_folder({"USERPROFILE": "me"}).parts[:4], ("me", ".cache", "huggingface", "hub"))

    def test_the_tool_makes_it_and_does_not_replace_it_by_itself(self):
        manifest = tool.build(self.folder, library=lambda name: "1.0")
        self.assertEqual(manifest, make_manifest())
        path = self.folder / "manifest.json"
        self.assertEqual(tool.save(manifest, path), "saved")
        self.assertEqual(t.read_manifest(path), manifest)
        self.assertEqual(tool.save(manifest, path), "the same")
        other = make_manifest(libraries={name: "2.0" for name in w.LIBRARIES})
        self.assertEqual(tool.save(other, path), "another one is there")
        self.assertEqual(t.read_manifest(path), manifest)
        self.assertEqual(tool.save(other, path, replace=True), "saved")

    def test_the_tool_without_a_model(self):
        with patch.object(t, "model_folder", return_value=self.folder / "gone"), redirect_stdout(io.StringIO()) as said:
            self.assertEqual(tool.main([]), 2)
        self.assertNotIn("gone", said.getvalue())


class Serving(unittest.TestCase):
    """The loop of the worker, with an embedder that is made up."""

    def serve(self, *frames, embed=lambda text: list(UNIT), prepare=None):
        out = io.BytesIO()
        code = w.serve(io.BytesIO(b"".join(frames)), out, prepare or (lambda root, manifest: embed))
        return code, sent_frames(out.getvalue())

    def setUp(self):
        self.first = w.pack(w.SETUP, 0, 0, json.dumps({"root": "x", "manifest": make_manifest()}).encode())

    def ask(self, number, text="hello"):
        return w.pack(w.REQUEST, number, 5, text.encode())

    def test_one_after_the_other(self):
        code, frames = self.serve(self.first, self.ask(1), self.ask(2, "\u00e9\u4f60"))
        self.assertEqual(code, 0)
        self.assertEqual([f[:3] for f in frames], [(w.HELLO, 0, 0), (w.VECTOR, 1, 5), (w.VECTOR, 2, 5)])
        self.assertEqual(frames[0][3], w.GREETING.pack(w.fingerprint(make_manifest()), 384))

    def test_refused(self):
        for name, frames in {
            "no setup": [self.ask(1)], "twice": [self.first, self.first], "the same number": [self.first, self.ask(1), self.ask(1)],
            "cut off": [self.first, self.ask(1)[:-1]], "noise": [self.first, b"x" * 40],
            "no utf-8": [self.first, w.pack(w.REQUEST, 1, 5, b"\xff")], "too long": [self.first, self.ask(1, "x" * (w.MAX_CHARS + 1))],
            "bad manifest": [w.pack(w.SETUP, 0, 0, json.dumps({"root": "x", "manifest": {}}).encode())],
            "deep": [w.pack(w.SETUP, 0, 0, b"[" * 60000)],
        }.items():
            with self.subTest(name):
                self.assertEqual(self.serve(*frames)[0], 3)

    def test_a_failure_is_only_a_number(self):
        def fails(text):
            raise RuntimeError("private " + text)
        for embed in (fails, lambda text: [0.0] * 384, lambda text: UNIT[:-1], lambda text: None):
            code, frames = self.serve(self.first, self.ask(1, "secret"), self.ask(2), embed=embed)
            self.assertEqual((code, frames[-1]), (2, (w.FAILED, 1, 5, bytes([w.BAD_TEXT]))))
        def wrong(root, manifest):
            raise w._Failed(w.BAD_CHECKPOINT)
        self.assertEqual(self.serve(self.first, self.ask(1), prepare=wrong), (2, [(w.FAILED, 0, 0, bytes([w.BAD_CHECKPOINT]))]))

    def test_what_the_worker_may_not_do(self):
        for event in ("socket.connect", "socket.getaddrinfo", "subprocess.Popen", "sqlite3.connect", "os.system", "_winapi.CreateProcess"):
            with self.subTest(event), self.assertRaises(OSError):
                w._refuse(event, ())
        for event in ("open", "import", "socket.__new__", "ctypes.dlopen"):
            w._refuse(event, ())

    def test_nothing_heavy_or_from_mindful_at_the_top(self):
        import ast
        tree = ast.parse(Path(w.__file__).read_text(encoding="utf-8"))
        names = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module.split(".")[0])
        self.assertLessEqual(names - {"__future__"}, set(sys.stdlib_module_names))


class Transport(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.launch = t.Launcher(make_manifest(), "C:/cache", api=self.api, python="C:/py/python.exe")

    def hello(self, manifest=None, dimensions=384):
        self.api.answers += w.pack(w.HELLO, 0, 0, w.GREETING.pack(w.fingerprint(manifest or make_manifest()), dimensions))

    def answer(self, number=1, generation=4):
        self.api.answers += w.pack(w.VECTOR, number, generation, w.pack_vector(list(UNIT)))

    def started(self, text="hello"):
        worker = self.launch()
        worker.send(Request(1, 4, text))
        return worker

    def test_held_before_it_runs(self):
        self.launch()
        order = [name for name in self.api.did if name in ("new_job", "create", "assign", "resume")]
        self.assertEqual(order, ["new_job", "create", "assign", "resume"])
        self.assertEqual(len(self.api.open), 4)         # job, process, and one end of each pipe
        self.assertEqual(self.api.argv[1:3], ["-I", "-B"])
        self.assertNotIn("cache", " ".join(self.api.argv))

    def test_a_vector(self):
        worker = self.started("h\u00e9llo")
        self.assertIsNone(worker.poll())
        self.hello()
        self.assertIsNone(worker.poll())
        self.answer()
        self.assertEqual(worker.poll().vector, tuple(UNIT))
        setup, request = sent_frames(self.api.sent)
        self.assertEqual(json.loads(setup[3]), {"root": "C:/cache", "manifest": make_manifest()})
        self.assertEqual(request, (w.REQUEST, 1, 4, "h\u00e9llo".encode()))
        worker.send(Request(2, 4, "again"))             # the greeting comes once
        self.answer(2)
        self.assertEqual(worker.poll().request_id, 2)

    def test_byte_by_byte(self):
        worker = self.started()
        self.hello()
        self.answer()
        data, self.api.answers = bytes(self.api.answers), bytearray()
        for n, byte in enumerate(data):
            self.api.answers.append(byte)
            self.assertEqual(worker.poll() is None, n < len(data) - 1)

    def test_a_full_pipe_never_blocks_and_goes_on_later(self):
        self.api.room = 100
        worker = self.started("x" * w.MAX_CHARS)
        self.assertEqual(len(self.api.sent), 100)
        self.api.room = 5000
        self.assertIsNone(worker.poll())
        self.assertEqual(len(self.api.sent), 5100)
        self.api.room = 10 ** 9
        self.assertIsNone(worker.poll())
        self.assertEqual(sent_frames(self.api.sent)[1][3], b"x" * w.MAX_CHARS)

    def test_what_is_no_answer(self):
        def both(number=1, generation=4):
            self.hello()
            self.answer(number, generation)

        cases = {
            "no greeting": self.answer, "another request": lambda: both(2), "another generation": lambda: both(1, 5),
            "another checkpoint": lambda: self.hello(make_manifest(revision="b" * 40)), "another size": lambda: self.hello(dimensions=768),
            "twice hello": lambda: (self.hello(), self.hello()), "noise": lambda: self.api.answers.extend(b"loading weights...    " * 3),
            "more after it": lambda: (both(), self.api.answers.append(1)), "failed": lambda: self.api.answers.extend(w.pack(w.FAILED, 0, 0, b"\1")),
            "a long frame": lambda: self.api.answers.extend(w.HEADER.pack(w.MAGIC, w.SETUP, 0, 0, 60000)),
        }
        for name, answers in cases.items():
            with self.subTest(name):
                self.setUp()
                worker = self.started()
                answers()
                with self.assertRaises((t.TransportError, w.BadFrame)):
                    worker.poll()

    def test_reads_no_more_than_two_answers_at_once(self):
        worker = self.started()
        self.api.answers += b"M" * 10 ** 6
        with self.assertRaises((t.TransportError, w.BadFrame)):
            worker.poll()
        self.assertGreaterEqual(len(self.api.answers), 10 ** 6 - 2 * w.LARGEST_ANSWER)

    def test_gone_only_when_windows_says_so(self):
        worker = self.started()
        self.api.ends = False
        with self.assertRaises(t.TransportError):
            worker.terminate()
        self.assertEqual(len(self.api.open), 4)         # nothing let go of
        with self.assertRaises(t.TransportError):
            worker.poll()
        self.api.ends = True
        worker.terminate()
        worker.terminate()
        self.assertEqual(self.api.open, set())

    def test_the_whole_job_has_to_be_empty(self):
        worker = self.started()
        now = [0.0]
        worker._clock, worker._sleep, self.api.left = lambda: now[0], lambda s: now.__setitem__(0, now[0] + s), 1
        with self.assertRaises(t.TransportError):
            worker.terminate()
        self.assertLessEqual(now[0], t.STOP_WAIT + 0.1)
        self.assertEqual(len(self.api.open), 4)

    def test_every_step_that_fails_leaves_nothing(self):
        for step in ("new_job", "pipe", "nonblocking", "create", "assign", "resume", "write"):
            with self.subTest(step):
                self.setUp()
                self.api.fail = {step}
                with self.assertRaisesRegex(t.TransportError, "^the worker could not be started$"):
                    self.launch()
                self.assertEqual(self.api.open, set())
                if step in ("new_job", "pipe", "nonblocking", "create", "assign"):
                    self.assertNotIn("resume", self.api.did)

    def test_not_in_the_job_is_never_resumed(self):
        self.api.held = False
        with self.assertRaises(t.TransportError):
            self.launch()
        self.assertNotIn("resume", self.api.did)
        self.assertIn("kill_process", self.api.did)     # ending the job wouldn't reach it
        self.assertEqual(self.api.open, set())

    def test_half_made_and_not_gone_keeps_out_the_next(self):
        self.api.fail, self.api.ends = {"assign"}, False
        for _ in range(2):
            with self.assertRaises(t.TransportError):
                self.launch()
        self.assertEqual(self.api.did.count("create"), 1)
        self.api.fail, self.api.ends = set(), True
        self.launch()
        self.assertEqual(self.api.did.count("create"), 2)
        self.assertEqual(len(self.api.open), 4)

    def test_under_the_supervisor(self):
        now, safe = [0.0], [True]
        boss = EmbeddingSupervisor(self.launch, lambda: now[0], lambda: safe[0], timeout=10, idle_ttl=20)
        boss.submit("hello", 4)
        self.hello()
        self.answer()
        self.assertEqual(boss.poll(4), tuple(UNIT))
        now[0] = 25.0
        boss.tick(4)
        self.assertEqual(self.api.open, set())          # idle long enough
        boss.submit("a private text", 4)
        self.api.fail = {"available"}
        with self.assertRaisesRegex(EmbeddingUnavailable, "^worker response failed$"):
            boss.poll(4)
        self.assertEqual(self.api.open, set())
        self.api.fail = set()
        boss.submit("hello", 4)
        safe[0] = False                                 # a game
        with self.assertRaises(EmbeddingUnavailable):
            boss.tick(4)
        self.assertEqual(self.api.open, set())

    def test_what_the_worker_gets_to_know(self):
        env = t.worker_env({"SYSTEMROOT": "C:\\Windows", "PATH": "C:\\secret", "USERPROFILE": "C:\\me", "ANTHROPIC_API_KEY": "k",
                            "HF_TOKEN": "k", "PYTHONPATH": "x", "MIND_DB_PATH": "x", "USERNAME": "private-owner-name"})
        self.assertFalse({"ANTHROPIC_API_KEY", "HF_TOKEN", "PYTHONPATH", "MIND_DB_PATH"} & set(env))
        self.assertNotIn("secret", env["PATH"])
        self.assertEqual(env["USERNAME"], "mindful-embedding")
        self.assertEqual((env["HF_HUB_OFFLINE"], env["TRANSFORMERS_OFFLINE"], env["CUDA_VISIBLE_DEVICES"]), ("1", "1", "-1"))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RealProcess(unittest.TestCase):
    """A real job and a real process, with a made-up embedder. No model."""

    def setUp(self):
        self.launch = t.Launcher(make_manifest(), "C:/none", script=Path(__file__).with_name("fake_embedding_worker.py"))
        self.worker = None

    def tearDown(self):
        if self.worker:
            self.worker.terminate()

    def until(self, done, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            found = done()
            if found:
                return found
            time.sleep(0.01)
        self.fail("took too long")

    def test_two_answers_from_one_process_and_then_nothing_left(self):
        self.worker = self.launch()
        for number, text in ((1, "hello"), (2, "x" * w.MAX_CHARS)):
            self.worker.send(Request(number, 4, text))
            found = self.until(self.worker.poll)
            self.assertEqual(found.vector.index(1.0), len(text) % 384)
        api, job = self.worker._api, self.worker._job
        self.assertGreaterEqual(api.active(job), 1)
        self.worker.terminate()
        self.assertTrue(self.worker._confirmed)

    def test_one_that_hangs_is_ended(self):
        self.worker = self.launch()
        self.worker.send(Request(1, 4, "hang"))
        self.until(lambda: self.worker.poll() or self.worker._greeted)
        began = time.monotonic()
        self.worker.terminate()
        self.assertLess(time.monotonic() - began, 2 * t.STOP_WAIT + 1)

    def test_one_that_stops_by_itself(self):
        self.worker = self.launch()
        self.worker.send(Request(1, 4, "stop"))

        def fails():
            try:
                return self.worker.poll()
            except t.TransportError:
                return True
        self.assertIs(self.until(fails), True)

    def test_closing_the_only_handle_of_the_job_ends_it(self):
        """What happens when Mindful crashes: nobody calls terminate()."""
        self.worker = self.launch()
        self.worker.send(Request(1, 4, "hang"))
        self.until(lambda: self.worker.poll() or self.worker._greeted)
        api, process = self.worker._api, self.worker._process
        self.worker._shut(self.worker._job)
        self.worker._job = None
        self.assertTrue(api.gone(process, 5000))


if __name__ == "__main__":
    unittest.main()
