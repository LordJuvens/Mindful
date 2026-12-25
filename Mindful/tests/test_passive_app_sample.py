"""The passive app sampler, on made-up processes and a made-up clock only. Nothing is looked up on this PC.
Run: python -m pytest tests/test_passive_app_sample.py"""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import passive_app_sample as sampler  # noqa: E402
from passive_app_sample import Link, Trouble, Usage  # noqa: E402

FOLDER = "D:\\Made Up\\Pet"
LAUNCHER, APP, BROWSER, RENDERER, SERVER, RUNNER = 1000, 1001, 1002, 1003, 1004, 1005
BORN = 500.25
MB = 1_000_000


class World:
    """Stands in for the PC, the clock and the waiting."""

    def __init__(self):
        self.now, self.waits, self.oversleep = 100.0, 0, 0.0
        self.events = {}            # {after which wait: what happens}
        self.during = None          # called at every reading of use
        self.links_now = {
            LAUNCHER: Link(LAUNCHER, 7, BORN, "python.exe"),
            APP: Link(APP, LAUNCHER, BORN + 1, "python.exe"),
            BROWSER: Link(BROWSER, APP, BORN + 2, "msedgewebview2.exe"),
            RENDERER: Link(RENDERER, BROWSER, BORN + 3, "msedgewebview2.exe")}
        self.private = {LAUNCHER: 1 * MB, APP: 200 * MB, BROWSER: 100 * MB, RENDERER: 50 * MB}
        self.rate = {LAUNCHER: 0.0, APP: 0.4, BROWSER: 0.2, RENDERER: 0.2}      # processors kept busy
        self.exes = {LAUNCHER: FOLDER + "\\.venv\\Scripts\\python.exe"}
        self.commands = {LAUNCHER: [".venv\\Scripts\\python.exe", "app.py"], APP: ["C:\\Python\\python.exe", "app.py"]}
        self.folders = {LAUNCHER: FOLDER, APP: FOLDER}
        self.count = 8
        self.asked = []

    # the clock
    def clock(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds + self.oversleep
        self.waits += 1
        self.events.get(self.waits, lambda: None)()

    # the reader
    def processors(self):
        return self.count

    def _need(self, pid, created=None):
        if pid not in self.links_now or created not in (None, self.links_now[pid].created):
            raise Trouble(sampler.ENDED)

    def created(self, pid):
        self.asked.append("created")
        self._need(pid)
        return self.links_now[pid].created

    def exe(self, pid, created):
        self.asked.append("exe")
        self._need(pid, created)
        return self.exes[pid]

    def args(self, pid, created):
        self.asked.append("args")
        self._need(pid, created)
        return self.commands[pid]

    def cwd(self, pid, created):
        self.asked.append("cwd")
        self._need(pid, created)
        return self.folders[pid]

    def links(self, pid, created):
        self._need(pid, created)
        return list(self.links_now.values())

    def usage(self, pid, created):
        self.asked.append("usage")
        if self.during:
            self.during(pid)
        self._need(pid, created)
        return Usage(self.private[pid], self.rate[pid] * self.now)

    # shortcuts
    def add(self, pid, parent, name, private=10 * MB, created=BORN + 9):
        self.links_now[pid] = Link(pid, parent, created, name)
        self.private[pid], self.rate[pid] = private, 0.0

    def run(self, seconds=24, created=BORN, pid=LAUNCHER, folder=FOLDER):
        return sampler.measure(self, self.clock, self.wait, pid, created, folder, seconds)


class Case(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def refused(self, reason, **options):
        with self.assertRaises(Trouble) as caught:
            self.world.run(**options)
        self.assertEqual(caught.exception.reason, reason)
        self.assertNotIn("usage", self.world.asked)

    def incomplete(self, reason, **options):
        result = self.world.run(**options)
        self.assertFalse(result["complete"])
        self.assertIn(sampler.REASONS[reason], result["reasons"])
        return result


class Target(Case):
    def test_another_start_time_is_refused_before_reading_more(self):
        self.refused(sampler.OTHER_START, created=BORN + 0.001)
        self.assertEqual(self.world.asked, ["created"])

    def test_a_process_that_is_gone(self):
        self.refused(sampler.ENDED, pid=4321)

    def test_another_python_is_refused_before_its_command_line(self):
        self.world.exes[LAUNCHER] = "C:\\Python\\python.exe"
        self.refused(sampler.OTHER_PYTHON)
        self.assertNotIn("args", self.world.asked)

    def test_another_source_folder(self):
        self.refused(sampler.OTHER_PYTHON, folder="D:\\Made Up\\Other")

    def test_other_commands(self):
        for command in ([], ["python.exe"], ["python.exe", "tools\\app.py"], ["python.exe", "-m", "app"],
                        ["python.exe", "app.py", "more"], ["python.exe", "D:\\Else\\app.py"]):
            with self.subTest(command=command):
                self.world = World()
                self.world.commands[LAUNCHER] = command
                self.refused(sampler.OTHER_APP)

    def test_app_py_of_another_working_folder(self):
        for folder in ("D:\\Else", "", "relative"):
            with self.subTest(folder=folder):
                self.world = World()
                self.world.folders[LAUNCHER] = folder
                self.refused(sampler.OTHER_APP)

    def test_a_child_with_another_working_folder(self):
        self.world.folders[APP] = "D:\\Else"
        self.refused(sampler.NO_APP)

    def test_full_path_and_other_case_are_the_same_app(self):
        for pid in (LAUNCHER, APP):
            self.world.commands[pid] = ["python.exe", "d:/made up/PET/app.py"]
        self.assertTrue(self.world.run(folder=FOLDER.upper() + "\\")["complete"])
        self.assertNotIn("cwd", self.world.asked)

    def test_a_launcher_without_the_app(self):
        for pid in (APP, BROWSER, RENDERER):
            del self.world.links_now[pid]
        self.refused(sampler.NO_APP)

    def test_a_launcher_whose_child_runs_something_else(self):
        self.world.commands[APP] = ["python.exe", "other.py"]
        self.refused(sampler.NO_APP)

    def test_unreadable_command_line(self):
        self.world.args = mock.Mock(side_effect=Trouble(sampler.UNREADABLE))
        self.refused(sampler.UNREADABLE)


class Figures(Case):
    def test_a_quiet_run(self):
        result = self.world.run()
        self.assertEqual((result["complete"], result["reasons"]), (True, []))
        self.assertEqual((result["looks"], result["looks_planned"], result["cpu_intervals"]), (13, 13, 12))
        self.assertEqual(result["elapsed_seconds"], 24.0)
        self.assertEqual(result["private_memory"]["mb"], {"median": 351.0, "max": 351.0})
        self.assertEqual(result["private_memory"]["mib"]["max"], 334.7)
        self.assertEqual(result["private_memory_by_kind"]["python"]["mb"]["max"], 201.0)
        self.assertEqual(result["private_memory_by_kind"]["webview"]["mb"]["max"], 150.0)
        self.assertEqual(result["private_memory_by_kind"]["other"]["mb"]["max"], 0.0)
        self.assertEqual(result["cpu_percent_of_whole_pc"], {"median": 10.0, "max": 10.0})
        self.assertEqual(result["processes"]["max"], 4)
        self.assertEqual(result["processes_by_kind"]["python"]["max"], 2)

    def test_median_and_highest_differ(self):
        def peak():
            self.world.private[APP] = 900 * MB

        def rest():
            self.world.private[APP] = 200 * MB
        self.world.events = {5: peak, 6: rest}
        self.assertEqual(self.world.run()["private_memory"]["mb"], {"median": 351.0, "max": 1051.0})

    def test_helpers_count_as_other(self):
        self.world.add(1010, APP, "helper.exe")
        result = self.world.run()
        self.assertTrue(result["complete"])
        self.assertEqual(result["private_memory_by_kind"]["other"]["mb"]["max"], 10.0)

    def test_the_whole_model_subtree_is_left_out_and_never_measured(self):
        self.world.add(SERVER, APP, "Ollama.exe", 9000 * MB)
        self.world.add(RUNNER, SERVER, "anything.exe", 9000 * MB, BORN + 10)

        def check(pid):
            self.assertNotIn(pid, (SERVER, RUNNER))
        self.world.during = check
        result = self.world.run()
        self.assertEqual(result["private_memory"]["mb"]["max"], 351.0)
        self.assertEqual(result["model_processes_left_out_max"], 2)

    def test_a_model_that_comes_and_goes_does_not_disturb(self):
        self.world.events = {3: lambda: self.world.add(SERVER, APP, "llama-server.exe"),
                             6: lambda: self.world.links_now.pop(SERVER)}
        self.assertTrue(self.world.run()["complete"])

    def test_the_longest_run(self):
        result = self.world.run(seconds=60)
        self.assertEqual((result["complete"], result["looks"]), (True, 31))

    def test_no_identity_in_the_report(self):
        self.world.add(1010, APP, "secret-helper.exe")
        text = json.dumps(self.world.run()).lower()
        for private in ("secret", ".exe", "app.py", "made up", "1000", "1001", "1010", "500.25"):
            self.assertNotIn(private, text)


class Incomplete(Case):
    def after_verifying(self, change):
        """Runs change between the check of the target and the first look."""
        real = sampler.verify

        def verify(*values):
            app = real(*values)
            change()
            return app
        patch = mock.patch.object(sampler, "verify", verify)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_app_is_replaced_before_the_first_look(self):
        self.after_verifying(lambda: self.world.add(APP, LAUNCHER, "python.exe", created=BORN + 1.5))
        result = self.incomplete(sampler.NO_APP)
        self.assertEqual(result["looks"], 0)
        self.assertNotIn("usage", self.world.asked)

    def test_only_the_launcher_is_left_before_the_first_look(self):
        def gone():
            for pid in (APP, BROWSER, RENDERER):
                del self.world.links_now[pid]
        self.after_verifying(gone)
        self.assertEqual(self.incomplete(sampler.NO_APP)["looks"], 0)

    def test_no_window_processes(self):
        for pid in (BROWSER, RENDERER):
            del self.world.links_now[pid]
        result = self.incomplete(sampler.NO_WINDOW)
        self.assertEqual((result["looks"], len(result["reasons"])), (13, 1))

    def test_window_processes_beside_the_app_do_not_count_as_its_window(self):
        self.world.add(BROWSER, LAUNCHER, "msedgewebview2.exe")
        self.world.add(RENDERER, BROWSER, "msedgewebview2.exe")
        result = self.incomplete(sampler.NO_WINDOW)
        self.assertEqual((result["looks"], len(result["reasons"])), (13, 1))

    def test_a_number_used_again_just_before_its_use_is_read(self):
        def replace(pid):
            if self.world.waits == 4 and pid == RENDERER:
                self.world.add(RENDERER, BROWSER, "msedgewebview2.exe", created=BORN + 50)
        self.world.during = replace
        self.assertEqual(self.incomplete(sampler.MOVED)["looks"], 12)

    def test_a_process_that_starts(self):
        self.world.events = {4: lambda: self.world.add(1010, APP, "helper.exe")}
        result = self.incomplete(sampler.MOVED)
        self.assertEqual((result["looks"], result["cpu_intervals"]), (13, 11))

    def test_a_process_that_ends(self):
        self.world.events = {4: lambda: self.world.links_now.pop(RENDERER)}
        self.incomplete(sampler.MOVED)

    def test_a_number_used_again_between_looks(self):
        self.world.events = {4: lambda: self.world.add(RENDERER, BROWSER, "msedgewebview2.exe", created=BORN + 50)}
        self.incomplete(sampler.MOVED)

    def test_a_change_during_a_look(self):
        def change(pid):
            if self.world.waits == 4 and pid == RENDERER:
                self.world.add(1010, APP, "helper.exe")
        self.world.during = change
        result = self.incomplete(sampler.MOVED)
        self.assertEqual(result["looks"], 12)

    def test_the_app_ends(self):
        self.world.events = {4: self.world.links_now.clear}
        result = self.incomplete(sampler.ENDED)
        self.assertEqual((result["looks"], self.world.waits), (4, 4))

    def test_the_root_number_is_used_again(self):
        self.world.events = {4: lambda: self.world.add(LAUNCHER, 7, "python.exe", created=BORN + 0.5)}
        self.incomplete(sampler.ENDED)

    def test_missing_private_memory_is_not_replaced(self):
        for value in (None, 0, float("nan"), -1):
            with self.subTest(value=value):
                self.world = World()
                self.world.private[APP] = value
                result = self.incomplete(sampler.NO_PRIVATE)
                self.assertIsNone(result["private_memory"]["mb"])
                self.assertIsNone(result["cpu_percent_of_whole_pc"])

    def test_an_unreadable_child(self):
        def deny(pid):
            if self.world.waits == 4 and pid == BROWSER:
                raise Trouble(sampler.UNREADABLE)
        self.world.during = deny
        result = self.incomplete(sampler.UNREADABLE)
        self.assertEqual((result["looks"], result["cpu_intervals"]), (12, 10))

    def test_a_late_look(self):
        def late():
            self.world.now += 0.7
        self.world.events = {4: late}
        self.assertEqual(self.incomplete(sampler.LATE_LOOK)["looks"], 13)

    def test_a_pc_that_slept_ends_the_run(self):
        def sleep():
            self.world.now += 3600
        self.world.events = {4: sleep}
        self.assertEqual(self.incomplete(sampler.LATE_LOOK)["looks"], 4)

    def test_a_slow_look(self):
        def slow(pid):
            if self.world.waits == 4:
                self.world.now += 0.2
        self.world.during = slow
        self.incomplete(sampler.LATE_LOOK)

    def test_a_clock_that_goes_back_or_stands_still(self):
        for shift in (-50.0, -2.0, float("nan")):
            with self.subTest(shift=shift):
                self.world = World()

                def change():
                    self.world.now += shift
                self.world.events = {4: change}
                self.assertEqual(self.incomplete(sampler.CLOCK)["looks"], 4)

    def test_processor_time_that_goes_back(self):
        def less():
            self.world.rate[APP] = 0.1
        self.world.events = {4: less}
        self.assertEqual(self.incomplete(sampler.CLOCK)["cpu_intervals"], 11)

    def test_more_than_the_whole_machine(self):
        self.world.rate[APP] = 20.0
        self.assertIsNone(self.incomplete(sampler.CLOCK)["cpu_percent_of_whole_pc"])


class Tree(unittest.TestCase):
    ROOT = Link(LAUNCHER, 7, BORN, "python.exe")

    def trouble(self, *links):
        with self.assertRaises(Trouble) as caught:
            sampler.tree([self.ROOT, *links], LAUNCHER, BORN)
        return caught.exception.reason

    def test_doubtful_relations(self):
        self.assertEqual(self.trouble(Link(2000, LAUNCHER, BORN - 1, "older.exe")), sampler.UNCLEAR)
        self.assertEqual(self.trouble(Link(2000, 3000, BORN + 1, "stranger.exe")), sampler.UNCLEAR)
        self.assertEqual(self.trouble(Link(2000, 2001, BORN, "a.exe"), Link(2001, 2000, BORN, "b.exe")), sampler.UNCLEAR)
        self.assertEqual(self.trouble(self.ROOT), sampler.UNCLEAR)

    def test_unknown_name_or_time(self):
        self.assertEqual(self.trouble(Link(2000, LAUNCHER, BORN, "")), sampler.UNREADABLE)
        self.assertEqual(self.trouble(Link(2000, LAUNCHER, None, "a.exe")), sampler.UNREADABLE)


class CommandLine(unittest.TestCase):
    GOOD = {"--pid": str(LAUNCHER), "--created": repr(BORN), "--source-root": FOLDER, "--seconds": "24"}

    def run_main(self, options, live=True, world=None):
        world, lines = world or World(), []
        make = mock.Mock(return_value=world)
        words = [word for pair in options.items() for word in pair] + (["--live"] if live else [])
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                code = sampler.main(words, make, world.clock, world.wait, lines.append)
            except SystemExit as stop:
                code = stop.code
        return code, make, lines

    def test_every_option_is_needed(self):
        for left_out in (*self.GOOD, "--live"):
            with self.subTest(left_out=left_out):
                options = {name: value for name, value in self.GOOD.items() if name != left_out}
                code, make, lines = self.run_main(options, live=left_out != "--live")
                self.assertEqual((code, lines), (2, []))
                make.assert_not_called()

    def test_bad_values_touch_nothing(self):
        for name, values in {"--seconds": ("22", "25", "62", "nan", "24.5"), "--pid": ("0", "4", "-9", "x"),
                             "--created": ("nan", "inf", "0", "x"), "--source-root": (".", "Pet", "D:Pet", "\\Pet")}.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    code, make, _ = self.run_main({**self.GOOD, name: value})
                    self.assertEqual(code, 2)
                    make.assert_not_called()

    def test_complete_incomplete_and_refused(self):
        code, _, lines = self.run_main(self.GOOD)
        self.assertEqual((code, len(lines), json.loads(lines[0])["complete"]), (0, 1, True))
        world = World()
        world.private[APP] = None
        code, _, lines = self.run_main(self.GOOD, world=world)
        self.assertEqual((code, json.loads(lines[0])["complete"]), (1, False))
        code, _, lines = self.run_main({**self.GOOD, "--created": "501.0"})
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(lines[0]), {"complete": False, "refused": sampler.REASONS[sampler.OTHER_START]})

    def test_stopping_by_hand(self):
        world = World()
        world.wait = mock.Mock(side_effect=KeyboardInterrupt)
        code, _, lines = self.run_main(self.GOOD, world=world)
        self.assertEqual((code, json.loads(lines[0])), (1, {"complete": False, "stopped": True}))


class FakePsutil:
    """Just enough of psutil for the real reader. Opening an unlisted process fails the test."""

    class NoSuchProcess(Exception):
        pass

    def __init__(self):
        self.parents = {LAUNCHER: 7, APP: LAUNCHER, BROWSER: APP, 7: 0, 60: 7, 61: 60}
        self.born = {LAUNCHER: BORN, APP: BORN + 1, BROWSER: BORN + 2}
        self.names = {LAUNCHER: "python.exe", APP: "python.exe", BROWSER: "msedgewebview2.exe"}
        self.memory = SimpleNamespace(rss=5, private=9)
        self.opened, self.named, self.maps = set(), set(), 0
        self.replace_at_read = None     # this number goes to a new process while something is read from it

    def _ppid_map(self):
        self.maps += 1
        return dict(self.parents)

    def Process(self, pid):     # noqa: N802
        self.opened.add(pid)
        if pid not in self.born:
            raise self.NoSuchProcess("secret")
        born = self.born[pid]       # remembered by the object, as in psutil

        def value(result):
            if pid == self.replace_at_read:
                self.born[pid] = born + 100
            return result

        def name():
            self.named.add(pid)
            return value(self.names[pid])
        return SimpleNamespace(create_time=lambda: born, name=name, memory_info=lambda: value(self.memory),
                               cpu_times=lambda: value(SimpleNamespace(user=1.5, system=0.5)),
                               exe=lambda: value("secret"), cmdline=lambda: value(["secret"]), cwd=lambda: value("secret"))


class RealReader(unittest.TestCase):
    def setUp(self):
        self.psutil = FakePsutil()

    def reader(self, platform="win32"):
        with mock.patch.dict(sys.modules, {"psutil": self.psutil}), mock.patch.object(sampler.sys, "platform", platform):
            return sampler.PsutilReader()

    def reason(self, action):
        with self.assertRaises(Trouble) as caught:
            action()
        self.assertNotIn("secret", str(caught.exception))
        return caught.exception.reason

    def test_unrelated_processes_are_never_opened(self):
        links = self.reader().links(LAUNCHER, BORN)
        self.assertEqual({link.pid for link in links}, {LAUNCHER, APP, BROWSER})
        self.assertEqual(self.psutil.opened, {LAUNCHER, APP, BROWSER})
        self.assertEqual(self.psutil.maps, 1)

    def test_a_replaced_root_is_refused_before_its_name_or_children(self):
        self.psutil.born[LAUNCHER] = BORN + 0.5
        self.assertEqual(self.reason(lambda: self.reader().links(LAUNCHER, BORN)), sampler.ENDED)
        self.assertEqual((self.psutil.opened, self.psutil.named), ({LAUNCHER}, set()))

    def test_a_replaced_process_is_not_read(self):
        reader, action = self.reader(), mock.Mock()
        self.assertEqual(self.reason(lambda: reader._of(APP, BORN, action)), sampler.ENDED)
        action.assert_not_called()
        for read in (reader.usage, reader.exe, reader.args, reader.cwd):
            self.assertEqual(self.reason(lambda: read(APP, BORN)), sampler.ENDED)

    def test_a_process_replaced_while_it_is_read(self):
        for name in ("usage", "exe", "args", "cwd"):
            with self.subTest(name=name):
                self.psutil = FakePsutil()
                read = getattr(self.reader(), name)
                read(APP, BORN + 1)
                self.psutil.replace_at_read = APP
                self.assertEqual(self.reason(lambda: read(APP, BORN + 1)), sampler.ENDED)

    def test_a_process_replaced_while_its_name_is_read(self):
        for pid, reason in ((LAUNCHER, sampler.ENDED), (BROWSER, sampler.MOVED)):
            with self.subTest(pid=pid):
                self.psutil = FakePsutil()
                self.psutil.replace_at_read = pid
                self.assertEqual(self.reason(lambda: self.reader().links(LAUNCHER, BORN)), reason)

    def test_an_older_child_is_unclear_and_its_name_is_not_read(self):
        self.psutil.born[BROWSER] = BORN - 100
        self.assertEqual(self.reason(lambda: self.reader().links(LAUNCHER, BORN)), sampler.UNCLEAR)
        self.assertNotIn(BROWSER, self.psutil.named)

    def test_processes_that_are_gone(self):
        del self.psutil.born[BROWSER]
        self.assertEqual(self.reason(lambda: self.reader().links(LAUNCHER, BORN)), sampler.MOVED)
        del self.psutil.parents[LAUNCHER]
        self.assertEqual(self.reason(lambda: self.reader().links(LAUNCHER, BORN)), sampler.ENDED)

    def test_other_errors_are_unreadable(self):
        self.psutil._ppid_map = mock.Mock(side_effect=PermissionError("secret"))
        self.assertEqual(self.reason(lambda: self.reader().links(LAUNCHER, BORN)), sampler.UNREADABLE)

    def test_private_memory_is_never_the_working_set(self):
        self.assertEqual(self.reader().usage(APP, BORN + 1), Usage(9, 2.0))
        self.psutil.memory = SimpleNamespace(rss=5)
        self.assertEqual(self.reader().usage(APP, BORN + 1), Usage(None, 2.0))

    def test_unsupported(self):
        self.assertEqual(self.reason(lambda: self.reader("linux")), sampler.UNSUPPORTED)
        self.psutil._ppid_map = None
        self.assertEqual(self.reason(self.reader), sampler.UNSUPPORTED)


if __name__ == "__main__":
    unittest.main()
