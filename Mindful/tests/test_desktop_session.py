"""Reading for a session, and agreeing to one. Every call to Windows is made up: no window,
process or desktop is looked at. Only a file of the test itself is.
Run: python -m pytest tests/test_desktop_session.py"""
import ast
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mindful.core import desktop_policy as policy, desktop_session as session, window_geometry as g, window_geometry_windows as native  # noqa: E402

SECOND = (1920, 0, 3840, 1080)
FRONT = g.WindowFrame(hwnd=77, pid=30, started=3.0, cls="SomeWindow", style=0x17CF0000, show=3, raw=(1912, -8, 3848, 1088),
                      client=SECOND, frame=SECOND, monitor=SECOND, work=SECOND, dpi=96)
IMAGE = policy.Image("C:\\Programs\\ordinary.exe", "ordinary.exe", (1, 2, 3, 4))
SAMPLE = native.Sample(FRONT, IMAGE, ("ordinary.exe",) * 3)
RUNS = {4: "System", 30: "ordinary.exe"}
ROWS = [(4, "System", 1.0), (30, "ordinary.exe", 3.0)]
GOOD = native.merge_inventory(RUNS, ROWS, RUNS, normal_desktop=True)
RACE = native.merge_inventory(RUNS, [*ROWS, (41, None, None)], RUNS, normal_desktop=True)
WATCHED = frozenset(("fictionalgame.exe",))


class SampleTest(unittest.TestCase):
    def read(self, change=(), **broken):
        """read_sample() of the reported window. change: (number of the reading, name, value)."""
        gui, api, process, calls = (MagicMock(name=n) for n in ("gui", "api", "process", "calls"))

        def turn(name, value):
            seen = []

            def give(*_):
                seen.append(1)
                if name in broken and len(seen) >= broken[name]:
                    raise OSError("private")
                return next((v for n, which, v in change if which == name and n <= len(seen)), value)
            return MagicMock(side_effect=give)
        gui.GetForegroundWindow = turn("hwnd", 77)
        gui.GetClassName = turn("cls", FRONT.cls)
        gui.GetWindowRect = turn("raw", FRONT.raw)
        gui.GetWindowLong = turn("style", FRONT.style)
        gui.GetWindowPlacement = turn("show", (2, 3, (-1, -1), (-1, -1), (0, 0, 800, 600)))
        gui.GetClientRect = turn("client", (0, 0, 1920, 1080))
        gui.ClientToScreen.side_effect = lambda hwnd, at: (at[0] + 1920, at[1])
        api.GetMonitorInfo = turn("monitor", {"Monitor": SECOND, "Work": SECOND})
        process.GetWindowThreadProcessId = turn("pid", (1, 30))
        calls.frame_bounds, calls.dpi = turn("frame", SECOND), turn("dpi", 96)
        who, image = turn("who", ("ordinary.exe", 3.0)), turn("image", IMAGE)
        found = native.read_sample(g, gui, api, process, calls, who, image)
        gui.GetWindowText.assert_not_called()               # never a title
        self.assertLessEqual({c[0] for c in gui.mock_calls}, {"GetForegroundWindow", "GetClassName", "GetWindowRect", "GetWindowLong",
                                                              "GetWindowPlacement", "GetClientRect", "ClientToScreen"})
        self.counts = {"hwnd": gui.GetForegroundWindow.call_count, "raw": gui.GetWindowRect.call_count, "who": who.call_count, "image": image.call_count}
        return found

    def test_the_reported_window(self):
        found = self.read()
        self.assertEqual(found, SAMPLE)
        self.assertEqual(self.counts, {"hwnd": 3, "raw": 2, "who": 3, "image": 3})
        self.assertNotIn("ordinary", repr(found))

    def test_a_smaller_window_is_read_too(self):
        self.assertEqual(self.read([(1, "raw", (2000, 100, 3000, 900))]).frame.raw, (2000, 100, 3000, 900))

    def test_whatever_changes_or_fails_gives_no_window(self):
        for change in ((2, "hwnd", 78), (1, "hwnd", 0), (2, "cls", "Another"), (2, "raw", (0, 0, 9, 9)), (2, "style", 1), (2, "show", (0, 1)), (2, "dpi", 120),
                       (2, "client", (0, 0, 9, 9)), (2, "frame", (0, 0, 9, 9)), (2, "monitor", {"Monitor": SECOND, "Work": (1920, 0, 3840, 1040)}),
                       (2, "pid", (1, 31)), (3, "pid", (1, 31)), (2, "who", ("ordinary.exe", 9.0)), (2, "who", ("fictionalgame.exe", 3.0)),
                       (2, "image", replace(IMAGE, mark=(1, 9, 3, 4))), (1, "who", ("ordinary.exe", None)), (1, "who", ("ordinary.exe", 10**400)),
                       (5, "pid", (1, 31)), (6, "pid", (1, 31)), (3, "who", ("fictionalgame.exe", 9.0)),
                       (3, "cls", "Another"), (3, "image", replace(IMAGE, mark=(1, 99, 3, 4))), (3, "hwnd", 78)):
            with self.subTest(change=str(change)[:40]):
                found = self.read([change])
                self.assertEqual((found.frame, found.image), (None, None))
                if change[1] == "who" and change[2][0] == "fictionalgame.exe":
                    self.assertIn("fictionalgame.exe", found.names)
        for name in ("hwnd", "cls", "raw", "style", "show", "client", "frame", "dpi", "monitor", "pid", "who", "image"):
            for at in (1, 2):
                with self.subTest(fails=name, at=at):
                    self.assertIsNone(self.read(**{name: at}).frame)


class ImageTest(unittest.TestCase):
    def test_which_file_it_is(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name).resolve()
            one = folder / "ordinary.exe"
            one.write_bytes(b"one")
            (folder / "other").mkdir()
            other = folder / "other" / "ordinary.exe"
            other.write_bytes(b"one")
            if folder.drive and os.name == "nt":
                with patch.object(session, "_drive_is_fixed", return_value=False):
                    with self.assertRaises(native.Unknown):
                        session.read_image(one)
                first = session.read_image(one)
                self.assertTrue(policy._image(first))
                self.assertEqual(session.read_image(folder / "other" / ".." / "ordinary.exe"), first)
                self.assertNotEqual(session.read_image(other), first)
                self.assertNotEqual(replace(session.read_image(other), path=first.path), first)
                one.write_bytes(b"changed")
                self.assertNotEqual(session.read_image(one), first)
            for bad in (folder, folder / "missing.exe"):
                with self.assertRaises((native.Unknown, OSError)):
                    session.read_image(bad)


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.now, self.calls = 10.0, []

    def reader(self, samples=(SAMPLE,), inventories=(GOOD,), cpu=12.0, ram=8192.0):
        """Each is given out in turn; the last one stays. An exception is raised."""
        def turn(name, values):
            values = list(values)

            def give():
                self.calls.append(name)
                value = values.pop(0) if len(values) > 1 else values[0]
                if isinstance(value, Exception):
                    raise value
                return value
            return give
        return session.Reader(session.Natives(turn("front", samples), turn("runs", inventories), turn("cpu", [cpu]), turn("ram", [ram])), lambda: self.now)

    def answer(self, *args, said=policy.Attestation(FRONT, IMAGE, 0.0, 100.0), limits=policy.LIMITS, **kw):
        self.calls = []
        return policy.Retention(self.reader(*args, **kw).look, WATCHED, said, lambda: self.now, limits)

    def check(self, reason, *args, **kw):
        kept = self.answer(*args, **kw)
        self.assertEqual((kept(), kept.reason), (reason not in policy.KEEP, reason))

    def test_one_look(self):
        self.check(policy.ATTESTED_MAXIMIZED)
        self.assertEqual(self.calls, ["cpu", "ram", "front", "runs", "front"])

    def test_programs_that_come_and_go(self):
        churn = native.merge_inventory({**RUNS, 40: "old.exe"}, ROWS, {**RUNS, 42: "new.exe"}, normal_desktop=True)
        self.check(policy.ATTESTED_MAXIMIZED, inventories=[churn])
        self.check(policy.ATTESTED_MAXIMIZED, inventories=[RACE, GOOD])
        self.assertEqual(self.calls.count("runs"), 2)
        self.check(policy.INCOMPLETE_INVENTORY, inventories=[RACE, native.Unknown(), GOOD])
        self.assertEqual(self.calls.count("runs"), 2)
        self.check(policy.INCOMPLETE_INVENTORY, inventories=[native.Unknown(), GOOD])
        self.assertEqual(self.calls.count("runs"), 1)
        for never, attempts in ((RACE, session.INVENTORY_TRIES), (native.Unknown(), 1)):
            self.check(policy.INCOMPLETE_INVENTORY, inventories=[never])
            self.assertEqual((self.calls.count("runs"), self.calls.count("front")), (attempts, 2))

    def test_a_watched_game_in_any_of_the_looks(self):
        game = "FictionalGame.exe"
        for before, rows, after in (({**RUNS, 50: game}, ROWS, RUNS), (RUNS, [*ROWS, (50, game, 5.0)], RUNS), (RUNS, ROWS, {**RUNS, 50: game}),
                                    ({**RUNS, 50: game}, [*ROWS, (41, None, None)], RUNS)):
            seen = native.merge_inventory(before, rows, after, normal_desktop=True)
            self.check(policy.WATCHED_GAME, inventories=[seen])
            self.check(policy.WATCHED_GAME, inventories=[replace(seen, ordinary_identities=None), GOOD])     # also in one that is made again
        left = native.Sample(None, None, (game,))           # it was in front, and is gone
        self.check(policy.WATCHED_GAME, [left, SAMPLE])
        self.check(policy.WATCHED_GAME, [SAMPLE, left])

    def test_the_process_in_front_has_to_be_in_the_inventory(self):
        for row in ((30, "ordinary.exe", 9.0), (30, "ordinary.exe", None), (31, "ordinary.exe", 3.0)):
            runs = {4: "System", row[0]: "ordinary.exe"}
            self.check(policy.INCOMPLETE_INVENTORY, inventories=[native.merge_inventory(runs, [ROWS[0], row], runs, normal_desktop=True)])
        renamed = replace(SAMPLE, image=replace(IMAGE, path="C:\\Programs\\other.exe", name="other.exe"))
        self.check(policy.INCOMPLETE_INVENTORY, [renamed])

    def test_another_front(self):
        lost = native.Sample(None, None, ())
        self.check(policy.INCOMPLETE_INVENTORY, [lost])
        self.check(policy.UNSTABLE, [SAMPLE, lost])
        self.check(policy.UNSTABLE, [SAMPLE, replace(SAMPLE, image=replace(IMAGE, mark=(1, 9, 3, 4)))])
        self.check(policy.UNSTABLE, [SAMPLE, replace(SAMPLE, frame=replace(FRONT, started=9.0))])      # the PID has another process now
        self.check(policy.COVERING, [replace(SAMPLE, frame=replace(FRONT, style=0x96000000, raw=SECOND))])
        self.check(policy.COVERING, [replace(SAMPLE, frame=replace(FRONT, style=0x97CF0000))])

    def test_load(self):
        strict = policy.QUALIFICATION
        self.check(policy.ATTESTED_MAXIMIZED, cpu=39.0, ram=6144.0, limits=strict)
        self.check(policy.PRESSURE, cpu=40.0, limits=strict)
        self.check(policy.PRESSURE, ram=6000.0, limits=strict)
        self.check(policy.PRESSURE_UNKNOWN, cpu=None)
        self.check(policy.FAILED, cpu=OSError("private"))

    def grant(self, reader=None, says=lambda frame, image: True, seconds=60.0, watched=WATCHED):
        return session.grant(reader or self.reader(), watched, says, seconds, policy.QUALIFICATION)

    def refused(self, reason, **kw):
        with self.assertRaises(session.Refused) as no:
            self.grant(**kw)
        self.assertEqual((no.exception.reason, str(no.exception)), (reason, reason))

    def test_agreeing(self):
        asked = []
        kept = self.grant(says=lambda frame, image: asked.append((frame, image)) or True)
        self.assertEqual(asked, [(FRONT, IMAGE)])
        self.assertEqual(self.calls.count("front"), 4)      # everything twice: before and after the question
        self.assertTrue(policy.usable(kept))
        self.assertFalse(kept())
        self.now = 70.0
        self.assertTrue(kept())

    def test_no_session(self):
        never = MagicMock(side_effect=AssertionError)
        for reason, reader in ((policy.COVERING, {"samples": [replace(SAMPLE, frame=replace(FRONT, style=0x96000000))]}), (policy.PRESSURE, {"cpu": 50.0}),
                               (policy.NOT_ATTESTED, {"samples": [replace(SAMPLE, frame=replace(FRONT, raw=(2000, 100, 3000, 900)))]}),
                               (policy.INCOMPLETE_INVENTORY, {"inventories": [RACE]}), (policy.FAILED, {"cpu": OSError("private")})):
            with self.subTest(reason=reason):
                self.refused(reason, reader=self.reader(**reader), says=never)
        self.refused(policy.NO_WATCHLIST, watched=frozenset(), says=never)
        never.assert_not_called()
        for says in (lambda *_: False, lambda *_: "yes", lambda *_: 1, lambda *_: None, MagicMock(side_effect=OSError("private"))):
            self.refused(policy.NOT_ATTESTED, says=says)
        for seconds in (0, -1, 3601, float("nan"), None, 10**400):
            with self.assertRaises(session.Refused):
                self.grant(seconds=seconds)

    def test_another_window_after_the_question(self):
        for other in (replace(SAMPLE, frame=replace(FRONT, hwnd=78)), replace(SAMPLE, image=replace(IMAGE, mark=(1, 9, 3, 4)))):
            self.refused(policy.UNSTABLE, reader=self.reader([SAMPLE, SAMPLE, other]))

    def test_nothing_is_printed_or_written(self):
        said = io.StringIO()
        with redirect_stdout(said), redirect_stderr(said), patch("builtins.open", side_effect=AssertionError), \
                patch("os.open", side_effect=AssertionError):
            kept = self.grant()
            kept()
            kept.revoke()
            kept()
        self.assertEqual(said.getvalue(), "")
        self.assertIn(kept.reason, {policy.NOT_ATTESTED})
        self.assertNotIn("rdinary", repr(kept) + str(kept.reason))


class SourceTest(unittest.TestCase):
    def test_nothing_is_read_or_loaded_by_importing(self):
        """The Windows packages come only with windows_natives(), and the shared reader
        needs nothing of Mindful."""
        def imported(name, where):
            tree = ast.parse((ROOT / "mindful" / "core" / name).read_text(encoding="utf-8"))
            nodes = tree.body if where == "top" else list(ast.walk(tree))
            return {a.name for n in nodes if isinstance(n, ast.Import) for a in n.names} | {n.module for n in nodes if isinstance(n, ast.ImportFrom)}
        self.assertEqual(imported("window_geometry_windows.py", "all"), {"__future__", "ctypes", "dataclasses"})
        self.assertFalse(imported("desktop_session.py", "top") & {"psutil", "ctypes", "win32gui", "win32api", "win32process"})

    def test_nobody_in_mindful_opens_a_session(self):
        users = [p.name for p in (ROOT / "mindful").rglob("*.py") if "desktop_session" in p.read_text(encoding="utf-8")]
        self.assertEqual(sorted(set(users)), ["desktop_policy.py", "desktop_session.py", "embedding_service.py", "window_geometry_windows.py"])
        for name in ("core/desktop_policy.py", "memory/embedding_service.py", "core/window_geometry_windows.py"):
            tree = ast.parse((ROOT / "mindful" / name).read_text(encoding="utf-8"))
            imported = [a.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom)) for a in node.names]
            imported += [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
            self.assertFalse(any("desktop_session" in module.split(".") for module in imported))


if __name__ == "__main__":
    unittest.main()
