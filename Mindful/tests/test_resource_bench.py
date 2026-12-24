"""The resource benchmark: does it keep to its sandbox, and does it count right?
No model, no window, nothing of the owner. B numbers: see docs/benchmark.md.
Run: python -m pytest tests/test_resource_bench.py"""
import copy
import io
import json
import os
import queue
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import recall_bench  # noqa: E402
import resource_bench as bench  # noqa: E402

PARAMETERS = {"minutes": 10, "every": 5, "settle": 120}


def part(seconds=600, private=200 * bench.MIB, cpu=0.5):
    """What Sampler.watch() gives when nothing is wrong, looking every 5 seconds."""
    looks = seconds // 5 + 1
    group = {"cpu %": cpu, "cpu p95 %": 1.0, "private MiB": round(private / bench.MIB, 1), "private MiB sampled peak": round(private / bench.MIB, 1),
             "private bytes sampled peak": private, "resident MiB": 300.0, "processes": 2, "seen in": looks}
    return {"seconds": float(seconds), "samples": looks, "longest interval": 5.0, "unread": {}, "core": [[2, 1.0], [3, 1.0]], "core ended": 0,
            "machine": {"cpu %": 5.0, "used MiB": 8000}, "groups": {name: dict(group) for name in ("app", "python", "window")}}


class SandboxTest(unittest.TestCase):
    def test_databases_outside_are_refused(self):
        """B01, B02: whichever way the path is written. Nothing is opened here."""
        with bench.sandbox() as folder:
            inside = Path(folder, "it's mine", "mind.db")
            for fine in (str(inside), inside, inside.as_uri() + "?mode=rw", os.fsencode(inside), ":memory:"):
                bench.check_database(folder, fine)
            live = ROOT / "data" / "mindful.db"
            for wrong in (str(live), live, live.as_uri() + "?mode=ro", os.fsencode(live), os.path.join(folder, "..", "mind.db"),
                          folder + "-2/mind.db", "file://elsewhere/share/mind.db"):
                with self.subTest(path=wrong), self.assertRaises(bench.Refused):
                    bench.check_database(folder, wrong)

    def test_a_link_out_of_the_sandbox(self):
        with bench.sandbox() as folder, tempfile.TemporaryDirectory() as elsewhere:
            try:
                os.symlink(elsewhere, os.path.join(folder, "link"), target_is_directory=True)
            except OSError:
                self.skipTest("Windows doesn't allow making links here")
            with self.assertRaises(bench.Refused):
                bench.check_database(folder, os.path.join(folder, "link", "mind.db"))

    def test_only_a_folder_it_made_itself(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(bench.Refused):
            bench.check_sandbox(folder)
        with patch.object(bench.os.path, "isfile", return_value=True), self.assertRaises(bench.Refused):
            bench.check_sandbox(ROOT / "data")

    def test_it_is_gone_afterwards(self):
        """B12"""
        with self.assertRaises(KeyboardInterrupt), bench.sandbox() as folder:
            Path(folder, "own.db").touch()
            raise KeyboardInterrupt
        self.assertFalse(os.path.exists(folder))

    def test_what_a_worker_inherits(self):
        env = bench.worker_env("X", "http://127.0.0.1:5", 6, {
            "PATH": "p", "MIND_DB_PATH": "live", "MINDFUL_GPU_POLITE": "0", "OLLAMA_HOST": "elsewhere", "HTTPS_PROXY": "proxy",
            "SOME_API_KEY": "secret", "PYTHONPATH": "elsewhere"})
        self.assertEqual((env["PATH"], env["MIND_DB_PATH"], env["OLLAMA_BASE_URL"]), ("p", os.path.join("X", "mind.db"), "http://127.0.0.1:5"))
        for name in ("MINDFUL_GPU_POLITE", "OLLAMA_HOST", "HTTPS_PROXY", "SOME_API_KEY", "PYTHONPATH"):
            self.assertNotIn(name, env)

    def test_only_this_computers_ollama(self):
        """B04"""
        self.assertEqual(bench.check_url("http://localhost:11434/"), "http://127.0.0.1:11434")
        for wrong in ("http://192.168.1.5:11434", "https://127.0.0.1:11434", "http://127.0.0.1@example.com", "http://127.0.0.1.example.com",
                      "http://user@127.0.0.1:11434", "http://127.0.0.1:11434/api", "file:///C:/x"):
            with self.subTest(url=wrong), self.assertRaises(bench.Refused):
                bench.check_url(wrong)

    def test_the_guard(self):
        """B05. Only its rules; once added to Python a hook can't be removed."""
        with bench.sandbox() as folder:
            guard = bench.Guard(folder, [50000])
            inside, outside = os.path.join(folder, "a"), str(ROOT / "a")
            own = socket.create_server(("127.0.0.1", 0))
            self.addCleanup(own.close)
            another = bench.free_port()                                  # nobody listens there any more
            for event, *args in (("open", inside, "w", os.O_WRONLY), ("open", outside, "r", os.O_RDONLY), ("open", 3, "w", os.O_WRONLY),
                                 ("open", "NUL", "w", os.O_WRONLY), ("os.mkdir", str(ROOT), 511, -1), ("import", "mindful"),
                                 ("subprocess.Popen", None, "nvidia-smi --query-gpu=x", None, None), ("subprocess.Popen", None, ["nvidia-smi"], None, None),
                                 ("os.symlink", "a", os.path.join(folder, "b"), -1), ("os.link", inside, os.path.join(folder, "b"), -1, -1),
                                 ("socket.connect", None, ("127.0.0.1", 50000)), ("socket.connect", None, own.getsockname()),
                                 ("socket.getaddrinfo", "localhost", 80, 0, 0, 0)):
                guard(event, tuple(args))
            self.assertEqual(guard.refused, [])
            for event, *args in (("open", outside, "a", os.O_WRONLY | os.O_CREAT), ("os.mkdir", outside, 511, -1), ("os.remove", outside, -1),
                                 ("os.rename", inside, outside, -1, -1), ("os.rename", outside, inside, -1, -1), ("os.startfile", "x", "open"),
                                 ("subprocess.Popen", None, '"C:/x y/explorer.exe" nvidia-smi', None, None), ("os.system", "dir"),
                                 ("socket.connect", None, ("127.0.0.1", 11434)), ("socket.connect", None, ("127.0.0.1", 7433)),
                                 ("socket.connect", None, ("127.0.0.1", another)), ("socket.connect", None, ("192.168.1.5", 50000)),
                                 ("socket.connect", None, ("::1", 50000, 0, 0)), ("socket.connect", None, ("::1", own.getsockname()[1], 0, 0)),
                                 ("os.symlink", outside, inside, -1), ("os.symlink", os.path.join("..", "a"), inside, -1),
                                 ("os.symlink", inside, outside, -1), ("os.link", outside, inside, -1, -1), ("_winapi.CreateJunction", outside, inside),
                                 ("socket.getaddrinfo", "example.com", 80, 0, 0, 0), ("winreg.SetValue", None, "", 1, "")):
                with self.subTest(event=event, args=args), self.assertRaises(bench.Refused):
                    guard(event, tuple(args))
            self.assertEqual(len(guard.refused), 21)

    def test_the_same_port_elsewhere(self):
        """B23: address and port together, for both kinds of address."""
        def connection(status, ip, port):
            return SimpleNamespace(status=status, laddr=(ip, port))

        mine = [connection(psutil.CONN_LISTEN, "::1", 5000), connection(psutil.CONN_LISTEN, "127.0.0.1", 6000),
                connection(psutil.CONN_ESTABLISHED, "127.0.0.1", 7000)]
        with patch.object(bench.psutil, "Process") as process:
            process.return_value.net_connections.return_value = mine
            for host, port, expected in (("::1", 5000, True), ("127.0.0.1", 5000, False), ("127.0.0.1", 6000, True), ("::1", 6000, False),
                                         ("127.0.0.1", 7000, False)):
                with self.subTest(host=host, port=port):
                    self.assertIs(bench.Guard._listens(host, port), expected)
            process.return_value.net_connections.side_effect = psutil.AccessDenied(1)
            self.assertFalse(bench.Guard._listens("::1", 5000))

    def test_the_live_ports_stay_closed(self):
        """B14: also when they are given to it, or when the test itself would listen there."""
        with bench.sandbox() as folder, patch.object(bench.Guard, "_listens", return_value=True):
            for port in bench.LIVE_PORTS:
                with self.assertRaises(bench.Refused):
                    bench.Guard(folder, bench.LIVE_PORTS)("socket.connect", (None, ("127.0.0.1", port)))

    def test_a_path_that_leads_elsewhere_later(self):
        """B15: the same path is looked at again each time."""
        with bench.sandbox() as folder:
            guard, path = bench.Guard(folder), os.path.join(folder, "link", "mind.db")
            guard("sqlite3.connect", (path,))
            real = os.path.realpath
            moved = lambda p, **kw: str(ROOT / "data" / "mind.db") if p == path else real(p, **kw)      # noqa: E731
            with patch.object(bench.os.path, "realpath", moved), self.assertRaises(bench.Refused):
                guard("sqlite3.connect", (path,))

    def test_too_late_to_isolate(self):
        with patch.dict(sys.modules, {"mindful": MagicMock()}), self.assertRaises(bench.Refused):
            bench.isolate()


class WorkerTest(unittest.TestCase):
    """Real workers, as the benchmark starts them."""

    def test_isolation_and_the_apps_profile(self):
        """B01, B04, B05. Also that MIND/.env, when there is one, doesn't bring back the owner's memories."""
        with bench.sandbox() as folder:
            result = bench.ask_worker("isolation", folder, "http://127.0.0.1:9")
            self.assertFalse(list(Path(folder).parent.glob("mindful-bench-must-not-exist*")))
        self.assertEqual(set(result["refused"].values()), {True}, result["refused"])
        self.assertIn("another program on this computer", result["refused"])         # B14
        self.assertTrue(result["can talk to itself"])
        self.assertTrue(result["own memories only"])
        self.assertTrue(result["nothing of the owner seen"])                         # B16, B20
        self.assertEqual(result["companion"], ["fennec", None])          # nobody gives it a name but itself or its owner

    def test_a_short_search(self):
        model = bench.NoModel()
        self.addCleanup(model.close)
        with bench.sandbox() as folder, redirect_stdout(io.StringIO()):
            found = bench.retrieval(folder, model.url, [30], 5, 2, 1, 2)["30"]
        self.assertEqual((found["memories"], len(found["cold"]), len(found["warm"])), (30, 1, 2))
        self.assertGreater(found["cold"][0]["first search ms"], 0)
        for run in found["warm"]:
            # "searches in MIND" are those that recall.py left to MIND's own, slower search.
            self.assertEqual((run["queries"], run["full checks"], run["repairs"], run["searches in MIND"]), (5, 0, 0, 0))
            self.assertEqual(run["after the filters"], 5 * recall_bench.DEFAULT_K)   # nothing in it is wrong
            self.assertTrue(0 < run["p50 ms"] <= run["p95 ms"] <= run["max ms"])
        self.assertEqual(model.asked, {})                                # B03

    def test_pretended_games(self):
        steps = bench.games()
        self.assertEqual([s for s in steps if not s["ok"]], [])
        self.assertEqual(len(steps), 8)

    def test_a_worker_that_fails_is_told(self):
        with bench.sandbox() as folder, self.assertRaises(RuntimeError):
            bench.ask_worker("no such job", folder, "http://127.0.0.1:9")


class ModelTest(unittest.TestCase):
    def test_the_stand_in_refuses_and_counts(self):
        """B03, B22"""
        model = bench.NoModel()
        self.addCleanup(model.close)
        for path, payload in (("/api/tags", None), ("/api/show", {}), ("/api/generate", {"prompt": "p"}), ("/api/chat", {}),
                              ("/api/embed", {}), ("/api/embeddings", {}), ("/v1/embeddings", {})):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                bench.fetch(model.url + path, payload)
            self.assertEqual(caught.exception.code, 503)
            caught.exception.close()
        self.assertEqual(model.kinds(), {"generate": 1, "chat": 1, "embedding": 3})
        self.assertNotIn("prompt", repr(model.asked))

    def ollama(self, loaded=(), later=()):
        """loaded: before the first call. later: what each next question for the loaded models gives."""
        asked, answers = [], [list(loaded), *map(list, later)]
        sampler, now = MagicMock(), [0.0]
        sampler.during.side_effect = lambda work, every: (work(), {"seconds": 1})

        def ask(url, payload=None):
            asked.append((url.rsplit("/", 1)[1], payload))
            now[0] += 4 if url.endswith("generate") else 100             # B19: the short questions take long
            if url.endswith("tags"):
                return {"models": [{"name": "small"}]}
            if url.endswith("ps"):
                return {"models": [{"name": n, "size_vram": 3 * bench.MIB} for n in (answers.pop(0) if len(answers) > 1 else answers[0])]}
            if url.endswith("version"):
                return {"version": "1"}
            return {"load_duration": 2e9, "eval_count": 10, "eval_duration": 1e9, "prompt_eval_count": 5}

        def run(name="small"):
            return bench.one_model("http://127.0.0.1:11434", name, 1, 5, ask, sampler, lambda s: None, lambda: now[0])

        return run, asked

    def test_one_that_is_loaded_already_is_left_alone(self):
        """B11"""
        run, asked = self.ollama(loaded=["another"])
        with self.assertRaises(bench.Refused):
            run()
        self.assertEqual({what for what, _ in asked}, {"tags", "ps"})

    def test_nothing_is_downloaded(self):
        run, asked = self.ollama()
        with self.assertRaises(bench.Refused):
            run("large")
        self.assertEqual([what for what, _ in asked], ["tags"])

    def test_what_it_measures(self):
        """B19"""
        run, asked = self.ollama(later=[["small"], ["small"], []])
        result = run()
        self.assertTrue(result["usable"])
        call, = result["calls"]
        self.assertEqual((call["seconds"], result["while answering"]), (4.0, {"seconds": 1}))
        self.assertEqual((call["load seconds"], call["tokens per second"], call["on the card MiB"]), (2.0, 10.0, 3))
        self.assertEqual([p["keep_alive"] for what, p in asked if what == "generate"], ["90s"])       # never 0: nothing is unloaded

    def test_another_model_comes_in_between(self):
        run, _ = self.ollama(later=[["small", "another"], []])
        result = run()
        self.assertEqual((result["usable"], result["other models seen"]), (False, ["another"]))


class SamplerTest(unittest.TestCase):
    def process(self, pid, name, seconds=0.0, private=1, children=(), started=1.0):
        p = MagicMock(pid=pid, info={"name": name})
        p.name.return_value, p.create_time.return_value, p.children.return_value = name, started, list(children)
        p.cpu_times.side_effect = lambda: SimpleNamespace(user=p.used, system=0.0)
        p.memory_info.return_value = SimpleNamespace(private=private * bench.MIB, rss=2 * private * bench.MIB)
        p.used = seconds
        return p

    def sampler(self, app, others=()):
        me = self.process(1, "python.exe")
        with patch.object(bench.psutil, "Process", side_effect=lambda pid=None: me if pid is None else app):
            made = bench.Sampler(app.pid, clock=lambda: self.now)
        self.now, everyone = 0.0, [app, *app.children(), *others]
        for change in (patch.object(bench.psutil, "process_iter", lambda fields: everyone),
                       patch.object(bench.psutil, "cpu_percent", lambda interval: 50.0)):
            change.start()
            self.addCleanup(change.stop)
        return made

    def test_only_its_own_window(self):
        """B06"""
        window, other = self.process(3, "msedgewebview2.exe", private=30), self.process(9, "msedgewebview2.exe", private=900)
        ollama = self.process(8, "ollama.exe", private=500)
        app = self.process(2, "python.exe", private=20, children=[window, self.process(4, "nvidia-smi.exe")])
        groups = self.sampler(app, [other, ollama]).take()["groups"]
        self.assertEqual({g: r["private"] // bench.MIB for g, r in groups.items()},
                         {"sampler": 1, "python": 20, "window": 30, "helpers": 1, "app": 51, "ollama": 500})

    def test_processor_use(self):
        """A part of the whole processor, and only since the first look."""
        app = self.process(2, "python.exe", seconds=100.0)
        sampler = self.sampler(app)
        samples = [sampler.take()]
        for self.now, app.used in ((5.0, 101.0), (10.0, 101.0)):
            samples.append(sampler.take())
        found = bench.summarise(samples, 4)
        self.assertEqual((found["groups"]["app"]["cpu %"], found["groups"]["app"]["cpu p95 %"], found["machine"]["cpu %"]), (2.5, 5.0, 50.0))
        self.assertIsNone(found["groups"]["ollama"])                     # not running is not 0
        self.assertIsNone(found["groups"]["window"])

    def test_one_that_begins_and_one_that_ends(self):
        """B07"""
        window = self.process(3, "msedgewebview2.exe", seconds=4.0)
        app = self.process(2, "python.exe", children=[window])
        sampler = self.sampler(app)
        sampler.take()
        late = self.process(5, "msedgewebview2.exe", seconds=1.0, started=sampler._began + 1)
        app.children.return_value = [window, late]
        window.used = 6.0
        self.assertEqual(sampler.take()["groups"]["window"]["cpu"], 3.0)
        window.cpu_times.side_effect = psutil.NoSuchProcess(3)
        row = sampler.take()["groups"]["window"]
        self.assertEqual((row["processes"], row["cpu"], sampler.vanished), (1, 3.0, 1))
        app.children.side_effect = psutil.NoSuchProcess(2)
        self.assertNotIn("app", sampler.take()["groups"])

    def watched(self, happens=lambda now, app, window: None, windows=True):
        """The gaps in a minute of looking every 5 seconds, by a made-up clock.
        happens(now, app, window): right before each look after the first."""
        window = self.process(3, "msedgewebview2.exe", private=30)
        app = self.process(2, "python.exe", private=20, children=[window] if windows else [])
        sampler = self.sampler(app)

        def sleep(seconds):
            self.now += seconds
            happens(self.now, app, window)

        self.found = sampler.watch(60, 5, sleep)
        return bench.gaps(self.found, 60, 5)

    def test_a_whole_minute(self):
        """B24"""
        self.assertEqual(self.watched(), [])
        self.assertEqual((self.found["samples"], self.found["seconds"], self.found["longest interval"]), (13, 60.0, 5.0))
        app = self.found["groups"]["app"]
        self.assertEqual((app["private MiB"], app["private bytes sampled peak"], app["resident MiB"]), (50.0, 50 * bench.MIB, 100.0))

    def test_looks_that_miss_the_app(self):
        """B24: gone in the middle and there again, or only there at the ends."""
        for gone, seen in ((lambda now: now == 30, 12), (lambda now: 0 < now < 60, 2)):
            def happens(now, app, window):
                app.children.side_effect = psutil.NoSuchProcess(2) if gone(now) else None

            with self.subTest(seen=seen):
                self.assertIn(f"app seen in {seen} of 13 looks", self.watched(happens))

    def test_a_look_that_comes_late(self):
        """B24: the computer slept, or was too busy."""
        def happens(now, app, window):
            if now == 30:
                self.now = 50.0

        self.assertEqual(self.watched(happens), ["nobody looked for 25 seconds, instead of every 5"])

    def test_a_time_that_is_no_number(self):
        """B24"""
        def happens(now, app, window):
            self.now = float("nan")

        with self.assertRaises(RuntimeError):
            self.watched(happens)
        for key, value in (("seconds", float("nan")), ("longest interval", float("inf")), ("seconds", None)):
            with self.subTest(key=key, value=value):
                self.assertEqual(bench.gaps({**part(), key: value}, 600, 5), ["how long it was watched is not known"])
        self.assertEqual(bench.gaps(part(), float("nan"), 5), ["how long it was watched is not known"])
        self.assertEqual(bench.gaps(part(300), 600, 5), ["watched for 300 of 600 seconds"])

    def test_a_process_that_cannot_be_read(self):
        """B25: one look is enough. The sums are too low then."""
        def happens(now, app, window):
            window.memory_info.side_effect = psutil.AccessDenied(3) if now == 30 else None

        found = self.watched(happens)
        self.assertIn("not every process of the app could be read, so the sums are too low", found)
        self.assertEqual(self.found["unread"], {"window": 1})

        def nameless(now, app, window):
            window.name.side_effect = psutil.AccessDenied(3) if now == 30 else None

        self.assertIn("not every process of the app could be read, so the sums are too low", self.watched(nameless))

    def test_a_helper_that_ended_is_no_gap(self):
        """B25: Windows can refuse a process that is just ending."""
        helper = self.process(4, "nvidia-smi.exe")
        helper.memory_info.side_effect, helper.is_running.return_value = psutil.AccessDenied(4), False

        def happens(now, app, window):
            app.children.return_value = [window, helper] if now == 30 else [window]

        self.assertEqual(self.watched(happens), [])

    def test_resident_is_no_private_memory(self):
        """B25"""
        def happens(now, app, window):
            window.memory_info.return_value = SimpleNamespace(rss=60 * bench.MIB)

        self.assertEqual(self.watched(happens), [f"{group}: {key} is not known" for group in ("app", "window")
                                                 for key in ("private MiB", "private bytes sampled peak")])
        self.assertEqual((self.found["groups"]["app"]["private MiB"], self.found["groups"]["app"]["resident MiB"]), (None, 100.0))

    def test_another_process_with_the_same_number(self):
        """B26: the app's own number, and the window's."""
        def app_replaced(now, app, window):
            app.is_running.return_value = now < 30

        def window_replaced(now, app, window):
            window.create_time.return_value = 1.0 if now < 30 else 25.0

        found = self.watched(app_replaced)
        self.assertIn("app seen in 6 of 13 looks", found)
        self.assertIn("the app or its window ended or was replaced", found)
        self.assertEqual(self.watched(window_replaced), ["the app or its window ended or was replaced"])

    def test_no_window_at_all(self):
        """B26"""
        self.assertEqual(self.watched(windows=False), ["window seen in 0 of 13 looks"])

    def test_it_stops_between_two_looks(self):
        """B28: also when those are far apart."""
        sampler = self.sampler(self.process(2, "python.exe"))

        def sleep(seconds):
            self.now += seconds

        def check():
            if self.now >= 4:
                raise bench.Interrupted

        with self.assertRaises(bench.Interrupted):
            sampler.watch(600, 60, sleep, check)
        self.assertEqual(self.now, 4)

    def test_the_real_thing(self):
        found = bench.Sampler(os.getpid()).watch(0.3, 0.1)
        self.assertGreaterEqual(found["samples"], 3)
        self.assertGreater(found["groups"]["app"]["private MiB"], 0)

    def test_while_something_else_happens(self):
        """B19"""
        sampler = bench.Sampler(os.getpid())
        looked, take = threading.Event(), sampler.take

        def counted():
            sample = take()
            if threading.current_thread() is not threading.main_thread():
                looked.set()
            return sample

        with patch.object(sampler, "take", counted):
            answer, found = sampler.during(lambda: looked.wait(20), 0.05)
            self.assertTrue(answer)                                      # it looked while the work wasn't done yet
            self.assertGreaterEqual(found["samples"], 3)
            before = threading.active_count()
            with self.assertRaises(ZeroDivisionError):
                sampler.during(lambda: 1 / 0, 0.05)
            self.assertEqual(threading.active_count(), before)

    def test_looking_that_fails_gives_no_numbers(self):
        """B21"""
        sampler = bench.Sampler(os.getpid())
        first = sampler.take()
        for takes in ([first, OSError("gone")], [first, first, OSError("gone")]):           # at once, and after a good look
            with patch.object(sampler, "take", side_effect=takes), self.assertRaisesRegex(RuntimeError, "gone"):
                sampler.during(lambda: threading.Event().wait(0.3), 0.05)

    def test_a_card_that_cannot_be_read(self):
        """B08"""
        self.assertIsNone(bench.read_gpu(MagicMock(side_effect=OSError)))
        self.assertIsNone(bench.read_gpu(lambda *a, **k: SimpleNamespace(stdout="[N/A], 5\n")))
        self.assertEqual(bench.read_gpu(lambda *a, **k: SimpleNamespace(stdout="7, 900\n")), {"load %": 7.0, "used MiB": 900.0})


class PhasesTest(unittest.TestCase):
    def phases(self, thinks_at=(), embeds_at=(), look=lambda done: True, last=None, card=lambda done: None):
        """The app mode with a made-up app, which asks for a thought or embeds something itself at these moments.
        look(what was done so far): whether there is surely no real game."""
        done, asked, embedded = [], [0], [0]
        self.done, state = done, {"page": "visible", "game": False}

        def happens(what):
            done.append(what)
            asked[0] += what in thinks_at
            embedded[0] += what in embeds_at

        def tell(line):
            if line == "count":
                return {"embeddings": embedded[0]}
            if line != "look":
                happens(line)
                state.update({"hide": {"page": "hidden"}, "show": {"page": "visible"}, "game on": {"game": True}, "game off": {"game": False}}[line])
            return dict(state)

        def watch(seconds, every, check):
            happens(f"{'settle' if seconds == 120 else 'watch'} {len(done)}")
            check()
            return part(seconds)

        self.app = app = MagicMock()
        app.hear.side_effect = [{"loaded": True, **state}, last or {"stopped": True, "refused": []}]
        app.tell.side_effect = tell
        sampler = MagicMock(vanished=0)
        sampler.watch.side_effect = watch
        with patch.object(bench, "mindful_runs", return_value=False), patch.object(bench, "App", return_value=app) as self.started, \
                patch.object(bench, "Sampler", return_value=sampler), patch.object(bench, "read_gpu", lambda: card(done)), \
                redirect_stdout(io.StringIO()):
            found = bench.app_phases("", SimpleNamespace(url="", asked={}, kinds=lambda: Counter(generate=asked[0])), 600, 5, 120, "owl", 1,
                                     look and (lambda: look(done)))
        app.close.assert_called_once_with()
        return found, done

    def test_a_real_game_ends_it(self):
        """B28: at any moment. The app is closed and there is no result. Not knowing is the same."""
        def broken(done):
            raise OSError("can't see the screen")

        for moment in ("settle 0", "watch 1", "hide", "settle 3", "settle 7", "watch 8"):
            for answer in (False, None, 1):
                with self.subTest(moment=moment, answer=answer):
                    with self.assertRaises(bench.Interrupted):
                        self.phases(look=lambda done: answer if moment in done else True)
                    self.app.close.assert_called_once_with()
                    self.assertNotIn("game off", self.done)
        with self.assertRaises(bench.Interrupted):
            self.phases(look=lambda done: broken(done) if "settle 3" in done else True)
        self.assertEqual(self.done[-1], "settle 3")
        self.app.close.assert_called_once_with()

    def test_a_real_game_while_it_closes(self):
        """B28: no report either. An app that merely doesn't answer does give one, with a fault."""
        with self.assertRaises(bench.Interrupted):
            self.phases(last=bench.Interrupted())
        self.app.close.assert_called_once_with()
        self.assertFalse(self.phases(last=RuntimeError("the app doesn't answer"))[0]["closed by itself"])

    def test_no_window_over_a_real_game(self):
        """B28: it starts between two phases. The window isn't shown again."""
        with self.assertRaises(bench.Interrupted):
            self.phases(look=lambda done: done[-1:] != ["watch 4"] or self.looked_twice())
        self.assertNotIn("show", self.done)

    looks = 0

    def looked_twice(self):
        """The first look belongs to the measuring itself, the second to reading the card, the next one comes before showing."""
        self.looks += 1
        return self.looks < 3

    def test_a_real_game_while_the_card_is_read(self):
        """B28: that can take 5 seconds. Nothing else happens after it, at any of the six times."""
        for time in range(1, 7):
            for answer in (False, None):
                with self.subTest(time=time, answer=answer):
                    reads = []                                           # what was done before each
                    with self.assertRaises(bench.Interrupted):
                        self.phases(card=lambda done: reads.append(list(done)), look=lambda done: answer if len(reads) >= time else True)
                    self.assertEqual((len(reads), self.done), (time, reads[-1]))
                    self.app.close.assert_called_once_with()

    def test_nothing_starts_without_a_clear_answer(self):
        """B27"""
        def broken(done):
            raise OSError("can't see the screen")

        for look, error in ((None, bench.Refused), (lambda done: False, bench.Interrupted), (lambda done: None, bench.Interrupted),
                            (broken, bench.Interrupted)):
            with self.assertRaises(error):
                self.phases(look=look)
            self.started.assert_not_called()

    def closed_app(self, born):
        """An app that was started and closed, with nothing real. Afterwards its number belongs to another program."""
        process, other = MagicMock(pid=7, stdout=[]), MagicMock(pid=7)
        other.children.return_value = [MagicMock(pid=8)]
        with tempfile.TemporaryDirectory() as folder, patch.object(bench.subprocess, "Popen", return_value=process), \
                patch.object(bench.psutil, "Process", side_effect=[born]) as look:
            app = bench.App(folder, "http://127.0.0.1:9", lambda: None)
            look.side_effect = lambda pid=None: other
            app.close()
        other.children.assert_not_called()
        other.children.return_value[0].kill.assert_not_called()
        other.kill.assert_not_called()
        process.kill.assert_called_once_with()               # by its own handle, not by number

    def test_closing_only_ends_its_own(self):
        """B31"""
        child, born = MagicMock(pid=9), MagicMock(pid=7)
        born.children.return_value = [child]
        self.closed_app(born)
        child.kill.assert_called_once_with()

        child.kill.reset_mock()
        born.is_running.return_value = False                 # ended, and its number was given away
        self.closed_app(born)
        child.kill.assert_not_called()

        born.is_running.return_value = True                  # it ends right after that question
        born.children.side_effect = psutil.NoSuchProcess(7)
        self.closed_app(born)
        child.kill.assert_not_called()

        self.closed_app(psutil.NoSuchProcess(7))             # it was gone at once, so nobody knows who it was

    def test_waiting_for_the_app_stops_too(self):
        """B28: while it starts, for example."""
        app = bench.App.__new__(bench.App)
        app._answers, app._check = queue.Queue(), MagicMock(side_effect=[None, bench.Interrupted])
        with patch.object(bench, "LOOK_EVERY", 0.01), self.assertRaises(bench.Interrupted):
            app.hear(60)
        app._check = MagicMock()
        with patch.object(bench, "LOOK_EVERY", 0.01), self.assertRaisesRegex(RuntimeError, "doesn't answer"):
            app.hear(0.03)
        app._answers.put({"page": "visible"})
        self.assertEqual(app.hear(1), {"page": "visible"})

    def test_a_thought_while_settling_counts(self):
        """B17"""
        found, done = self.phases()
        self.assertEqual(done, ["settle 0", "watch 1", "hide", "settle 3", "watch 4", "show", "game on", "settle 7", "watch 8", "game off"])
        report = {"mode": "app", "parameters": PARAMETERS, "results": {"app": found}}
        self.assertEqual(bench.faults(report), [])
        for moment, settling in (("settle 7", 1), ("watch 8", 0)):
            with self.subTest(moment=moment):
                found, _ = self.phases([moment])
                game = found["phases"]["game"]
                self.assertEqual((game["model requests"], game["of which while settling"]), (1, settling))
                self.assertEqual(bench.faults({**report, "results": {"app": found}}), ["game: model requests: 1"])

    def test_embedding_in_the_app_itself_counts(self):
        """B22: MIND does that without asking Ollama."""
        found, _ = self.phases(embeds_at=["watch 1", "settle 7", "watch 8"])
        self.assertEqual(found["phases"]["visible"]["by kind"], {"generate": 0, "chat": 0, "embedding": 1})
        game = found["phases"]["game"]
        self.assertEqual((game["model requests"], game["of which while settling"], game["by kind"]["embedding"]), (2, 1, 2))
        self.assertEqual(bench.faults({"mode": "app", "parameters": PARAMETERS, "results": {"app": found}}), ["game: model requests: 2"])

    def test_a_thought_before_the_game_does_not(self):
        found, _ = self.phases(["show", "game off"])
        self.assertEqual(found["phases"]["game"]["model requests"], 0)


class ReportTest(unittest.TestCase):
    def report(self, p95=50.0, cpu=0.5, requests=0, checks=0, shown=0, private=200 * bench.MIB, settling=200 * bench.MIB, seconds=600):
        def phase(page="visible", game=False):
            return {**part(seconds, private, cpu), "settling": part(120, settling), "page": page, "page afterwards": page,
                    "pretended game": [game, game], "model requests": requests}

        return {"mode": "m", "parameters": {**PARAMETERS, "minutes": seconds / 60}, "machine": {}, "revision": {"benchmark": "b", "files": {"Mindful/app.py": "1"}}, "results": {
            "quality": {"passed": 1, "failed": [], "unsupported": ["R05 abstain"], "forbidden memories shown": shown},
            "retrieval": {"1000": {"cold": [{"first search ms": 90.0}], "warm": [{"p50 ms": 40.0, "p95 ms": p95, "full checks": checks}]}},
            "app": {"page loaded": True, "looked for a real game": True, "refused": [],
                    "phases": {"visible": phase(), "hidden": phase("hidden"), "game": phase(game=True)}}}}

    def test_the_memory_limits(self):
        """B29: exactly 900 MB is allowed, one byte more isn't, also while settling. 500 MB is only a target."""
        for over in ({"private": 900_000_001}, {"settling": 900_000_001}):
            with self.subTest(**over):
                found = bench.faults(self.report(**over))
                self.assertEqual(len(found), 3)                          # each phase
                self.assertIn("the maximum is 858.3 MiB (900 MB)", found[0])
        self.assertEqual(bench.faults(self.report(private=900_000_000, settling=900_000_000)), [])
        for private, verdict in ((500_000_000, "within"), (510_000_000, "OVER")):
            with self.subTest(private=private), redirect_stdout(io.StringIO()) as said:
                self.assertEqual(bench.show(self.report(private=private)), 0)
                self.assertRegex(said.getvalue(), rf"{verdict} +visible: private MiB at most 476\.8")

    def test_a_short_try_out(self):
        """B29: no verdict and no comparison, but too much is too much."""
        short = self.report(seconds=30)
        self.assertEqual((bench.faults(short), bench.too_short(short)), ([], list(bench.PHASES)))
        with redirect_stdout(io.StringIO()) as said:
            bench.show(short)
        self.assertRegex(said.getvalue(), r"too short +visible: private MiB at most")
        self.assertFalse(bench.compare(short, short)[1])
        self.assertEqual(len(bench.faults(self.report(seconds=30, private=900_000_001))), 3)

    def test_a_report_that_cannot_be_true(self):
        """B32: while measuring and while settling."""
        nan, unknown = float("nan"), "how long it was watched is not known"
        for path, value, about in (
                (("samples",), 3, "3 looks, at most 5 seconds apart, can't be"),
                (("samples",), 1, "how often it was looked"), (("samples",), True, "how often it was looked"),
                (("samples",), 121.0, "how often it was looked"), (("samples",), None, "how often it was looked"),
                (("seconds",), 0, unknown), (("seconds",), -600.0, unknown), (("seconds",), True, unknown),
                (("longest interval",), 0.0, unknown), (("longest interval",), -5.0, unknown), (("longest interval",), 1.0, "can't be"),
                (("core",), [], "consisted of"), (("core",), None, "consisted of"), (("core",), [[True, 1.0]], "consisted of"),
                (("core",), [[0, 1.0]], "consisted of"), (("core",), [[2, nan]], "consisted of"), (("core",), [[2]], "consisted of"),
                (("core ended",), False, "ended or was replaced"), (("core ended",), None, "ended or was replaced"),
                (("unread",), None, "could be read"), (("machine", "cpu %"), nan, "whole computer: cpu %"),
                (("groups", "app", "cpu %"), -1.0, "app: cpu %"), (("groups", "window", "resident MiB"), nan, "window: resident MiB"),
                (("groups", "app", "private bytes sampled peak"), -1, "app: private bytes"),
                (("groups", "app", "private bytes sampled peak"), 1, "less than the middle one"),
                (("groups", "python", "seen in"), 2, "python seen in 2"), (("groups", "app", "seen in"), 9999, "app seen in 9999"),
                (("groups", "helpers"), {**part()["groups"]["app"], "seen in": 9999}, "helpers seen in 9999")):
            for settling in (False, True):
                with self.subTest(path=path, value=value, settling=settling):
                    changed = self.report()
                    where = changed["results"]["app"]["phases"]["visible"]
                    where = where["settling"] if settling else where
                    for key in path[:-1]:
                        where = where[key]
                    where[path[-1]] = value
                    self.assertIn(about, "\n".join(bench.faults(changed)))

    def test_thirty_looks_are_no_ten_minutes(self):
        """B32: enough looks, and an interval as it should be, but not together."""
        few = part()
        few["samples"] = 30
        for group in few["groups"].values():
            group["seen in"] = 30
        self.assertEqual(bench.gaps(few, 600, 5), ["30 looks, at most 5 seconds apart, can't be 600 seconds"])
        self.assertEqual(bench.gaps({**few, "longest interval": 700.0}, 600, 400), ["30 looks, at most 700 seconds apart, can't be 600 seconds"])
        rounded = {**part(), "seconds": 600.05}                          # 120 times 5.0004, rounded
        self.assertEqual(bench.gaps(rounded, 600, 5), [])

    def test_a_phase_that_was_not_what_it_says(self):
        """B24, B26, B27, B30: looked for in the report itself, whatever it says about its own faults."""
        def change(path, value):
            changed = self.report()
            where = changed["results"]["app"]
            for key in path[:-1]:
                where = where[key]
            where[path[-1]] = value
            return bench.faults(changed)

        for path, value, about in (
                (("phases", "visible", "page afterwards"), "hidden", "visible: the page was visible before and hidden after"),
                (("phases", "hidden", "page"), "visible", "hidden: the page was visible before"),
                (("phases", "visible", "page"), None, "visible: the page was None"),
                (("phases", "game", "pretended game"), [True, False], "game: the pretended game was not on"),
                (("phases", "visible", "pretended game"), [True, True], "visible: the pretended game was not off"),
                (("phases", "hidden", "core"), [[2, 1.0], [3, 9.0]], "replaced between two phases"),
                (("phases", "hidden", "settling"), None, "hidden, while settling: how long it was watched"),
                (("phases", "game", "groups", "window"), None, "game: window seen in 0"),
                (("phases", "game", "groups", "app", "cpu %"), float("nan"), "cpu % is not"),
                (("looked for a real game",), None, "nobody looked whether a real game ran")):
            with self.subTest(path=path, value=value):
                self.assertIn(about, "\n".join(change(path, value)))
        nothing_known = self.report()
        nothing_known["parameters"] = {}
        self.assertTrue(bench.faults(nothing_known))

    def test_what_is_wrong_whatever_the_speed(self):
        """B09"""
        self.assertEqual(bench.faults(self.report()), [])
        self.assertEqual(len(bench.faults(self.report(shown=1))), 1)
        self.assertEqual(bench.faults(self.report(checks=2)), ["full checks in ordinary reads: 2"])
        self.assertEqual(bench.faults(self.report(requests=1)), ["game: model requests: 1"])
        broken = self.report()
        broken["results"]["games"] = [{"step": "s", "requests": 1, "expected": 0, "ok": False}]
        broken["results"]["isolation"] = {"refused": {"a database outside": False}, "own memories only": True,
                                          "nothing of the owner seen": False, "can talk to itself": True}
        self.assertEqual(len(bench.faults(broken)), 3)

    def test_half_a_report(self):
        """B18"""
        whole = {**self.report(), "mode": "retrieval", "parameters": {"sizes": [1000]}}
        self.assertEqual(bench.missing(whole), [])
        self.assertEqual(bench.missing({**whole, "parameters": {"sizes": [1000, 5000]}}), ["a search among 5000"])
        self.assertEqual(bench.missing({**whole, "results": {}}), ["quality", "retrieval"])
        app = {**self.report(), "mode": "app"}
        self.assertEqual(bench.missing(app), [])
        del app["results"]["app"]["phases"]["hidden"]
        app["results"]["app"]["phases"]["game"] = {**app["results"]["app"]["phases"]["game"], "groups": {"app": None}}
        self.assertEqual(bench.missing(app), ["the app while hidden", "the app while game"])
        self.assertIn("not measured: the app while hidden", bench.faults(app))

    def test_a_faulty_report_is_no_measure(self):
        """B18: also when both have the same fault, so that nothing got worse."""
        faulty = self.report(requests=1)
        faulty["faults"] = []                                            # what the file says doesn't count
        for old, new in ((faulty, faulty), (faulty, self.report()), (self.report(), faulty)):
            lines, good = bench.compare(old, new)
            self.assertFalse(good)
            self.assertIn("NOT COMPARABLE", lines[0])
        empty = {**self.report(), "results": {}}
        self.assertFalse(bench.compare(empty, empty)[1])

    def test_quality_that_breaks_is_seen(self):
        """B09, B10"""
        cases = {c["id"]: c for c in recall_bench.load()}
        with patch.object(recall_bench.MINDBridge, "_visible", staticmethod(lambda memories: memories)):
            found = bench.judge_quality([recall_bench.run_case(cases["R09"]), recall_bench.run_case(cases["R05"])], recall_bench)
        self.assertIn("R09 kept out", found["failed"])
        self.assertEqual((found["forbidden memories shown"], found["unsupported"]), (2, ["R05 abstain"]))

    def test_before_and_after(self):
        old = self.report()
        self.assertTrue(bench.compare(old, self.report())[1])
        self.assertTrue(bench.compare(old, self.report(p95=54.9, cpu=0.6))[1])
        for worse in ({"p95": 56.0}, {"cpu": 0.7}, {"requests": 1}, {"shown": 1}):
            with self.subTest(**worse):
                lines, good = bench.compare(old, self.report(**worse))
                self.assertFalse(good)
                self.assertIn("WORSE", "\n".join(lines))
        for change in (lambda r: r.update(machine={"processors": 2}), lambda r: r["revision"].update(benchmark="c"),
                       lambda r: r["results"].pop("app")):
            other = copy.deepcopy(old)
            change(other)
            self.assertFalse(bench.compare(old, other)[1])
        other = copy.deepcopy(old)
        other["revision"]["files"]["Mindful/app.py"] = "2"
        self.assertIn("1 source files differ: Mindful/app.py", bench.compare(old, other)[0])

    def test_the_version_is_told_by_its_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder, "Mindful")
            for name in ("app.py", "mindful/a.py", "data/mindful.db", ".env", "tools/resource_bench.py"):
                Path(root, name).parent.mkdir(parents=True, exist_ok=True)
                Path(root, name).write_text("1")
            first = bench.revision(root)
            self.assertEqual(set(first["files"]), {"Mindful/app.py", "Mindful/mindful/a.py", "Mindful/tools/resource_bench.py"})
            Path(root, "mindful/a.py").write_text("2")
            second = bench.revision(root)
        self.assertNotEqual(first["mindful"], second["mindful"])
        self.assertEqual(first["benchmark"], second["benchmark"])

    def test_a_report_is_written(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as said, \
                patch.object(bench, "mindful_runs", return_value=False), patch.object(bench, "read_gpu", return_value=None), \
                patch.object(bench, "REPORTS", Path(folder)):
            out = Path(folder, "deeper", "report.json")
            self.assertEqual(bench.main(["closed", "--minutes", "0.003", "--every", "0.05", "--out", str(out)]), 0)
            report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((report["mode"], report["results"]["closed"]["graphics card"]["after"]), ("closed", None))
        self.assertIn("not measured", said.getvalue())

    def test_a_report_never_replaces_a_file(self):
        """B13: refused before anything is measured."""
        with tempfile.TemporaryDirectory() as folder, redirect_stderr(io.StringIO()), patch.object(bench, "closed") as closed, \
                patch.object(bench, "REPORTS", Path(folder, "benchmarks")):
            bench.REPORTS.mkdir()
            earlier, outside = bench.REPORTS / "earlier.json", Path(folder, "settings.json")
            earlier.write_text("1")
            outside.write_text("1")
            for wrong in (earlier, outside, bench.REPORTS / ".." / "new.json", bench.REPORTS / "new.py", bench.REPORTS / "earlier.txt:new.json"):
                with self.subTest(out=wrong), self.assertRaises(SystemExit):
                    bench.main(["closed", "--out", str(wrong)])
            closed.assert_not_called()
            self.assertEqual((earlier.read_text(), outside.read_text()), ("1", "1"))
            self.assertEqual(sorted(p.name for p in Path(folder).rglob("*.*")), ["earlier.json", "settings.json"])

    def test_no_window_without_being_asked(self):
        with redirect_stderr(io.StringIO()), patch.object(bench, "app_phases") as phases, self.assertRaises(SystemExit):
            bench.main(["app"])
        phases.assert_not_called()

    def test_no_window_as_long_as_games_cannot_be_seen(self):
        """B27: the command as it is now. Nothing is started and nothing is written."""
        self.assertIsNone(bench.LOOK_FOR_GAMES)
        with tempfile.TemporaryDirectory() as folder, patch.object(bench, "REPORTS", Path(folder)), patch.object(bench, "App") as app, \
                patch.object(bench, "mindful_runs", return_value=False), redirect_stdout(io.StringIO()) as said:
            self.assertEqual(bench.main(["app", "--show-window"]), 2)
            self.assertEqual(list(Path(folder).iterdir()), [])
        app.assert_not_called()
        self.assertIn("nothing can tell yet whether a real game runs", said.getvalue())

    def test_durations_that_are_no_numbers(self):
        """B24"""
        with redirect_stderr(io.StringIO()), patch.object(bench, "closed") as closed, patch.object(bench, "app_phases") as phases:
            for wrong in (["closed", "--minutes", "nan"], ["closed", "--every", "nan"], ["closed", "--minutes", "inf"],
                          ["app", "--show-window", "--settle", "nan"], ["app", "--show-window", "--settle=-1"]):
                with self.subTest(arguments=wrong), self.assertRaises(SystemExit):
                    bench.main(wrong)
        closed.assert_not_called()
        phases.assert_not_called()

    def test_not_next_to_a_running_mindful(self):
        with patch.object(bench, "mindful_runs", return_value=True), patch.object(bench, "App") as app:
            for run in (lambda: bench.closed(1, 1), lambda: bench.app_phases("", None, 1, 1, 0, "owl", 1)):
                with self.assertRaises(bench.Refused):
                    run()
        app.assert_not_called()


if __name__ == "__main__":
    unittest.main()
