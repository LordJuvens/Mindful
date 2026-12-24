"""The benchmark's game gate, on made-up data only. Nothing is looked up on this PC.
Run: python -m pytest tests/test_game_gate.py"""
import ast
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import game_gate as gate  # noqa: E402
from game_gate import Agreement, Foreground, Load, Process, Reading  # noqa: E402

NAN = float("nan")
NOW = 1000.0
SYSTEM, EXPLORER = Process(4, 0.0, "System"), Process(10, 5.0, "explorer.exe")
APP, WINDOW = Process(20, 900.0, "python.exe"), Process(21, 901.0, "msedgewebview2.exe")
SERVER, OTHER = Process(30, 6.0, "ollama.exe"), Process(40, 7.0, "another.exe")
GAME, UNLISTED = Process(50, 8.0, "FictionalGame.exe"), Process(51, 8.0, "unlisted.exe")
USUAL = (SYSTEM, EXPLORER, APP, WINDOW, SERVER, OTHER)
WATCHED = ("fictionalgame.exe",)
AGREED = Agreement(exclusive_idle=True, granted=900.0, expires=2000.0, revoked=False)


def who(process):
    return process.pid, process.started


def load(process, percent):
    return Load(process.pid, process.started, percent)


OWN = {who(APP), who(WINDOW)}


def sample(at=NOW - 0.5, **values):
    usual = {"cpu": 5.0, "ram_free_mib": 16000.0, "gpu": 3.0, "gpu_by_process": (load(EXPLORER, 1.0),), "inventory": USUAL,
             "foreground": Foreground(EXPLORER, False), "notification": gate.NOTIFICATIONS_FINE, "model_users": ()}
    return gate.Sample(**{name: Reading(at, value) for name, value in {**usual, **values}.items()})


class GameGateTest(unittest.TestCase):
    def judge(self, what=None, agreement=AGREED, watched=WATCHED, own=OWN, now=NOW, servers=()):
        return gate.judge(sample() if what is None else what, agreement, watched, own, now, servers)

    def check(self, verdict, state, *reasons):
        """Exactly these reasons."""
        self.assertEqual((verdict.state, verdict.reasons), (state, reasons))
        self.assertFalse(verdict.allows(NOW))
        self.assertIsNone(verdict.until)

    def test_clear_only_for_a_moment(self):
        verdict = self.judge()
        self.assertEqual((verdict.state, verdict.reasons, verdict.until), ("clear", (), 1001.5))
        self.assertTrue(verdict.allows(1001.4))
        for now in (1001.5, 5000.0, NAN, None):
            self.assertFalse(verdict.allows(now))
        with self.assertRaises(TypeError):
            bool(verdict)

    def test_the_agreement_ends_a_clear_verdict_too(self):
        self.assertEqual(self.judge(agreement=replace(AGREED, expires=1000.2)).until, 1000.2)

    def test_the_oldest_reading_counts(self):
        self.assertEqual(self.judge(replace(sample(), cpu=Reading(NOW - 1.5, 5.0))).until, 1000.5)

    def test_no_valid_agreement(self):
        for agreement, state, reason in (
                (None, "unsafe", "the owner gave no agreement"),
                (replace(AGREED, revoked=True), "unsafe", "the agreement was taken back"),
                (replace(AGREED, exclusive_idle=False), "unsafe", "the agreement doesn't say that the PC is idle"),
                (replace(AGREED, expires=NOW), "unsafe", "the agreement has expired"),
                (replace(AGREED, expires=900.0 + gate.MAX_GRANT + 1), "unsafe", "the agreement is for too long"),
                (replace(AGREED, granted=NOW + 1), "unknown", "the agreement is from the future"),
                (replace(AGREED, granted=2000.0), "unknown", "the agreement makes no sense"),
                (replace(AGREED, expires=NAN), "unknown", "the agreement makes no sense"),
                (replace(AGREED, revoked=None), "unknown", "the agreement makes no sense"),
                (replace(AGREED, exclusive_idle=1), "unknown", "the agreement makes no sense"),
                (True, "unknown", "the agreement makes no sense")):
            with self.subTest(agreement=agreement):
                self.check(self.judge(agreement=agreement), state, reason)

    def test_no_window_in_front_at_low_load(self):
        self.check(self.judge(sample(foreground=None, gpu=0.0, gpu_by_process=())), "unknown", "foreground: no window is in front")

    def test_a_listed_game_anywhere(self):
        """In the background at 1%, or in a window in front. However it is written."""
        runs = {"inventory": (*USUAL, GAME), "gpu_by_process": (load(GAME, 1.0),)}
        self.check(self.judge(sample(**runs)), "unsafe", "a listed game runs")
        self.check(self.judge(sample(**runs), watched=["FICTIONALGAME.EXE"]), "unsafe", "a listed game runs")
        self.check(self.judge(sample(**runs, foreground=Foreground(GAME, False))), "unsafe",
                   "a listed game runs", "foreground: not known to be harmless")
        self.check(self.judge(sample(inventory=(*USUAL, replace(GAME, started=None)))), "unsafe",
                   "a listed game runs", "inventory: not every program can be read")
        self.check(self.judge(sample(**runs), own={*OWN, who(GAME)}), "unsafe", "a listed game runs")      # calling it our own doesn't help

    def test_an_unlisted_game_at_low_load_is_not_seen(self):
        """KNOWN MISS, not a feature: only the owner's agreement covers this."""
        verdict = self.judge(sample(inventory=(*USUAL, UNLISTED), gpu=12.0, gpu_by_process=(load(UNLISTED, 10.0),)))
        self.assertEqual(verdict.state, "clear")
        self.check(self.judge(sample(inventory=(*USUAL, UNLISTED), foreground=Foreground(UNLISTED, False))), "unknown",
                   "foreground: not known to be harmless")

    def test_programs_that_cannot_be_read(self):
        for bad in (None, "x.exe", Process(60, 1.0, None), Process(60, 1.0, ""), Process(60, 1.0, "C:\\x.exe"), Process(60, 1.0, "x.exe "),
                    Process(60, NAN, "x.exe"), Process(True, 1.0, "x.exe"), Process(-1, 1.0, "x.exe")):
            with self.subTest(bad=bad):
                self.check(self.judge(sample(inventory=(*USUAL, bad))), "unknown", "inventory: not every program can be read")
        self.check(self.judge(sample(inventory=(*USUAL, Process(40, 99.0, "x.exe")))), "unknown", "inventory: a number is there twice")
        for bad in ((), None, list(USUAL)):
            with self.subTest(inventory=bad):
                verdict = self.judge(sample(inventory=bad))
                self.assertEqual(verdict.state, "unknown")
                self.assertIn("inventory: empty or malformed", verdict.reasons)

    def test_times_that_are_old_or_make_no_sense(self):
        for name in ("cpu", "ram_free_mib", "gpu", "gpu_by_process", "inventory", "foreground", "notification", "model_users"):
            fresh = getattr(sample(), name)
            for reading, reason in ((replace(fresh, at=NOW - gate.MAX_AGE), "too old"), (replace(fresh, at=NOW + 0.1), "missing, or its time makes no sense"),
                                    (replace(fresh, at=NAN), "missing, or its time makes no sense"), (replace(fresh, at="1"), "missing, or its time makes no sense"),
                                    (replace(fresh, at=True), "missing, or its time makes no sense"), (None, "missing, or its time makes no sense")):
                with self.subTest(name=name, reading=reading):
                    verdict = self.judge(replace(sample(), **{name: reading}))
                    self.assertEqual(verdict.state, "unknown")
                    self.assertIn(f"{name}: {reason}", verdict.reasons)
        for now in (NAN, None, True):
            self.check(self.judge(now=now), "unknown", "the time now is no number")

    def test_our_own_window_in_front(self):
        self.assertEqual(self.judge(sample(foreground=Foreground(WINDOW, False))).state, "clear")
        self.check(self.judge(sample(foreground=Foreground(WINDOW, False)), own=()), "unknown", "foreground: not known to be harmless")

    def test_our_own_process_ended_or_its_number_is_used_again(self):
        gone = "one of the benchmark's own processes ended, or its number was used again"
        without = tuple(p for p in USUAL if p != WINDOW)
        self.check(self.judge(sample(inventory=without)), "unknown", gone)
        again = replace(WINDOW, started=950.0)
        self.check(self.judge(sample(inventory=(*without, again), foreground=Foreground(again, False))), "unknown",
                   gone, "foreground: not known to be harmless")

    def test_readings_that_contradict_each_other(self):
        for wrong in (replace(EXPLORER, started=6.0), replace(EXPLORER, name="cmd.exe"), Process(99, 1.0, "cmd.exe")):
            with self.subTest(foreground=wrong):
                self.check(self.judge(sample(foreground=Foreground(wrong, False))), "unknown", "foreground: doesn't agree with the inventory")
        self.check(self.judge(sample(gpu_by_process=(Load(99, 1.0, 5.0),))), "unknown", "gpu_by_process: doesn't agree with the inventory")
        self.check(self.judge(sample(model_users=((99, 1.0),))), "unknown", "model_users: doesn't agree with the inventory")
        self.check(self.judge(sample(gpu=90.0)), "unknown", "gpu: doesn't agree with all programs together")
        self.check(self.judge(sample(gpu=60.0, gpu_by_process=(load(WINDOW, 80.0),))), "unknown", "gpu: doesn't agree with all programs together")

    def test_a_process_from_the_future(self):
        """Everything else about it agrees."""
        late = "inventory: a program started after it was looked at"
        new = replace(WINDOW, started=NOW + 100)
        self.check(self.judge(sample(inventory=(SYSTEM, EXPLORER, APP, new), foreground=Foreground(new, False)), own={who(APP), who(new)}),
                   "unknown", late, "foreground: a program started after it was looked at")
        self.check(self.judge(sample(inventory=(*USUAL, replace(UNLISTED, started=NOW - 0.1)))), "unknown", late)       # looked at NOW - 0.5
        self.assertEqual(self.judge(sample(inventory=(*USUAL, replace(UNLISTED, started=-5.0)))).state, "clear")       # before the clock's 0

    def test_a_process_that_was_not_there_yet(self):
        """It started at 999.5. The inventory of 999.8 is right, but a reading of 999.0 can't be about it."""
        new = replace(WINDOW, started=999.5)
        fine = replace(sample(at=999.8), inventory=Reading(999.8, (SYSTEM, EXPLORER, APP, new)))
        own = {who(APP), who(new)}
        for name, value in (("foreground", Foreground(new, False)), ("gpu_by_process", (load(new, 3.0),)), ("model_users", (who(new),))):
            with self.subTest(name=name):
                self.check(self.judge(replace(fine, **{name: Reading(999.0, value)}), own=own), "unknown", f"{name}: a program started after it was looked at")
                self.assertEqual(self.judge(replace(fine, **{name: Reading(999.5, value)}), own=own).state, "clear")

    def test_load_that_nobody_accounts_for(self):
        """It can be anybody's, so it counts with the others."""
        too_much = "gpu: other programs may use too much of it"
        self.check(self.judge(sample(gpu=39.0, gpu_by_process=(load(OTHER, 24.0),))), "unknown", too_much)
        self.check(self.judge(sample(gpu=25.0, gpu_by_process=(load(OTHER, 11.0),))), "unknown", too_much)
        self.assertEqual(self.judge(sample(gpu=24.9, gpu_by_process=(load(OTHER, 11.0),))).state, "clear")

    def test_a_program_that_is_counted_twice(self):
        """Our own load, twice, would hide 40% of somebody else."""
        for second in (load(WINDOW, 40.0), Load(WINDOW.pid, 950.0, 40.0)):
            self.check(self.judge(sample(gpu=80.0, gpu_by_process=(load(WINDOW, 40.0), second))), "unknown", "gpu_by_process: a program is there twice")

    def test_the_whole_screen(self):
        self.check(self.judge(sample(foreground=Foreground(WINDOW, True))), "unsafe", "foreground: a program covers the whole screen")
        self.assertEqual(self.judge(sample(foreground=Foreground(EXPLORER, True, desktop=True))).state, "clear")
        self.check(self.judge(sample(foreground=Foreground(WINDOW, True, desktop=True))), "unknown", "foreground: a desktop that isn't Windows' own")
        self.check(self.judge(sample(foreground=Foreground(EXPLORER, None))), "unknown", "foreground: can't be read")

    def test_notifications_can_only_stop_it(self):
        for state in gate.NOTIFICATIONS_VETO:
            self.check(self.judge(sample(notification=state)), "unsafe", "notification: Windows says that the owner is busy")
        for state in ("quiet_time", "", None, 5, []):
            self.check(self.judge(sample(notification=state)), "unknown", "notification: not a state that is known to be fine")
        self.assertEqual(self.judge(sample(inventory=(*USUAL, GAME))).state, "unsafe")        # "fine" outweighs nothing

    def test_other_work(self):
        for values, reason in (({"cpu": 65.0}, "cpu: too busy"), ({"ram_free_mib": 4095.0}, "ram_free_mib: too little left"),
                               ({"gpu": 30.0, "gpu_by_process": (load(OTHER, 25.0),)}, "gpu_by_process: another program uses the graphics card"),
                               ({"gpu": 30.0, "gpu_by_process": (load(OTHER, 13.0), load(EXPLORER, 12.0))},
                                "gpu_by_process: another program uses the graphics card")):
            with self.subTest(values=values):
                self.check(self.judge(sample(**values)), "unsafe", reason)
        self.assertEqual(self.judge(sample(gpu=90.0, gpu_by_process=(load(WINDOW, 80.0),))).state, "clear")        # our own

    def test_numbers_that_cannot_be(self):
        for name in ("cpu", "ram_free_mib", "gpu"):
            for value in (NAN, float("inf"), -1.0, True, "5", None):
                with self.subTest(name=name, value=value):
                    self.check(self.judge(sample(**{name: value})), "unknown", f"{name}: not a possible number")
        for loads in (None, [], (5.0,), (load(EXPLORER, NAN),), (load(EXPLORER, 101.0),)):
            with self.subTest(loads=loads):
                self.check(self.judge(sample(gpu_by_process=loads)), "unknown", "gpu_by_process: malformed")

    def test_who_uses_the_model(self):
        """The server's load is only ours while nobody else asks it something."""
        busy, unclear = {"gpu": 90.0, "gpu_by_process": (load(SERVER, 85.0),)}, "gpu_by_process: a model server works, and not surely for us"
        ours = [who(SERVER)]
        self.assertEqual(self.judge(sample(**busy, model_users=(who(APP),)), servers=ours).state, "clear")
        for users in ((who(OTHER),), (who(APP), who(OTHER))):
            self.check(self.judge(sample(**busy, model_users=users), servers=ours), "unsafe", "another program uses the model", unclear)
        self.check(self.judge(sample(model_users=(who(OTHER),))), "unsafe", "another program uses the model")
        self.check(self.judge(sample(**busy), servers=ours), "unknown", unclear)                           # nobody asks
        self.check(self.judge(sample(**busy, model_users=(who(APP),))), "unknown", unclear)                # nobody said that it is ours
        self.check(self.judge(sample(model_users=None)), "unknown", "model_users: malformed")

    def test_a_server_that_we_started(self):
        """That alone doesn't make its work ours, nor does the server asking itself."""
        busy, unclear = {"gpu": 90.0, "gpu_by_process": (load(SERVER, 85.0),)}, "gpu_by_process: a model server works, and not surely for us"
        given = {"own": {*OWN, who(SERVER)}, "servers": [who(SERVER)]}
        self.check(self.judge(sample(**busy), **given), "unknown", unclear)
        itself = "model_users: a model server asks something itself"
        for users in ((who(SERVER),), (who(APP), who(SERVER))):
            with self.subTest(users=users):
                self.check(self.judge(sample(**busy, model_users=users), **given), "unknown", itself, unclear)
                self.check(self.judge(sample(gpu=0.0, gpu_by_process=(), model_users=users), **given), "unknown", itself)      # also without any load

    def test_two_servers(self):
        """Asking one doesn't explain the work of the other, however little."""
        second = Process(31, 6.0, "llama-server.exe")
        values = {"inventory": (*USUAL, second), "gpu": 90.0, "model_users": (who(APP),)}
        both = (load(SERVER, 80.0), load(second, 5.0))
        self.check(self.judge(sample(**values, gpu_by_process=both), servers=[who(SERVER)]), "unknown",
                   "gpu_by_process: a model server works, and not surely for us")
        self.assertEqual(self.judge(sample(**values, gpu_by_process=both), servers=[who(SERVER), who(second)]).state, "clear")

    def test_a_server_that_is_not_there(self):
        for server in (Process(30, 7.0, "ollama.exe"), OTHER):              # its number used again, and no model server at all
            self.check(self.judge(servers=[who(server)]), "unknown", "the benchmark's model server ended, or is something else")
        self.check(self.judge(servers=None), "unknown", "the benchmark's model server is malformed")

    def test_what_it_is_given_to_judge_with(self):
        for watched in ((), None, "game.exe", ("game",), (".exe",), ("C:\\game.exe",), (None,)):
            with self.subTest(watched=watched):
                self.check(self.judge(watched=watched), "unknown", "the list of games is empty or malformed")
        for own in (None, (20,), ((20, NAN),)):
            with self.subTest(own=own):
                self.check(self.judge(own=own), "unknown", "the benchmark's own processes are malformed")
        self.check(self.judge("nothing"), "unknown", "there is no sample")

    def test_unsafe_goes_before_unknown(self):
        self.check(self.judge(sample(foreground=None), agreement=None), "unsafe", "the owner gave no agreement", "foreground: no window is in front")

    def test_an_error_is_unknown(self):
        half_made = object.__new__(Process)                  # has no name at all, so asking for it fails
        self.check(self.judge(sample(inventory=(half_made,))), "unknown", "the data can't be judged")

    def test_it_can_look_at_nothing(self):
        tree = ast.parse((ROOT / "tools" / "game_gate.py").read_text(encoding="utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
                   {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "dataclasses", "math"})
        called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertFalse(called & {"open", "exec", "eval", "compile", "__import__"})


if __name__ == "__main__":
    unittest.main()
