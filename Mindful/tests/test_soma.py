"""The body sense, on an invented machine. Run: python tests/test_soma.py"""
import os
import queue
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mindful.soma import being as being_mod  # noqa: E402
from mindful.soma.affect import Affect  # noqa: E402
from mindful.soma.learn import Learner  # noqa: E402

DAY = 86400
START = 1_800_000_000.0


class FakeSenses:
    def __init__(self):
        self.v = dict(cpu=10, ram=40, gpu=5, gpu_temp=50, net_mbs=0, disk_mbs=1, awake_h=5, top_cpu=("editor", 4),
                      top_ram=("browser", 2.0), drives={"C:": (200, 500)}, home_drive="C:", crashes=[], battery=None)

    def sample(self):
        s, self.v["crashes"] = dict(self.v), []
        return s


class Bridge:
    def __init__(self):
        self.saved = []

    def store_self_memory(self, text, kind="SEMANTIC"):
        self.saved.append((kind, text))


class State:
    mood = None

    def can(self, cap):
        return True

    def set_mood(self, mood):
        self.mood = mood


class SomaTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.t, self.app, self.idle, self.quiet = START, "editor", 0, False
        self.open()
        self.b.wake()

    def tearDown(self):
        self.dir.cleanup()

    def open(self):
        self.senses, self.bridge, self.state, self.q = FakeSenses(), Bridge(), State(), queue.Queue()
        self.b = being_mod.Being(
            os.path.join(self.dir.name, "t.db"), self.state, self.bridge, self.q, self.senses,
            look=lambda: (self.app, self.idle), quiet=lambda: self.quiet, clock=lambda: self.t)

    def run_for(self, seconds, **values):
        self.senses.v.update(values)
        for _ in range(int(seconds / 5)):
            self.t += 5
            self.b.tick()

    def kinds(self):
        return [m["kind"] for m in self.b._moments]

    def test_quiet_machine_is_at_peace(self):
        self.run_for(1800)
        self.assertIn(self.b.affect.feeling, ("calm", "content"))
        self.assertLess(self.b.snapshot()["heat"], 0.45)

    def test_fever_is_relative_to_this_machine(self):
        self.app = "game"
        self.run_for(1800, gpu=90, gpu_temp=80)          # it learns that 80 is normal in games
        self.assertNotEqual(self.b.affect.feeling, "feverish")
        self.run_for(900, gpu_temp=95)
        self.assertEqual(self.b.affect.feeling, "feverish")
        self.assertIn("95 degrees", self.b.affect.because)
        self.assertEqual(self.state.mood, "feverish")

    def test_a_cool_machine_never_has_a_fever(self):
        self.run_for(1800, gpu_temp=35)
        self.run_for(300, gpu_temp=60)
        self.assertNotEqual(self.b.affect.feeling, "feverish")

    def test_fever_makes_a_wish_and_relief(self):
        self.run_for(1200)
        self.run_for(1500, gpu_temp=92)
        self.assertIn("cool", self.b.wants)
        self.run_for(300, gpu_temp=50)
        self.assertNotIn("cool", self.b.wants)
        self.assertIn("relief", self.kinds())
        self.assertTrue(any("cool down" in text for _, text in self.bridge.saved))

    def test_crash_hurts_and_is_counted(self):
        self.run_for(60)
        self.run_for(5, crashes=["Game.exe"])
        self.assertEqual(self.b.affect.feeling, "hurt")
        self.assertEqual(self.b.affect.because, "Game crashed")
        self.run_for(5, crashes=["Game.exe"])
        self.assertIn("twice", self.b.life.recent(1)[0]["text"])
        self.assertEqual(len(self.bridge.saved), 1)      # the second one is not worth a memory

    def test_speaks_rarely_and_never_over_a_game(self):
        while not self.q.empty():                        # its first words at birth
            self.q.get()
        self.quiet = True
        self.run_for(5, crashes=["A.exe"])
        self.assertTrue(self.q.empty())
        self.quiet = False
        self.t += being_mod.SPEAK_GAP_S
        self.run_for(5, crashes=["B.exe"])
        self.run_for(5, crashes=["C.exe"])
        self.assertEqual(self.q.qsize(), 1)
        self.assertIn("B crashed", self.q.get()["content"])

    def test_strangers_only_after_settling_in(self):
        self.run_for(30)
        self.app = "paint"
        self.run_for(30)
        self.assertNotIn("stranger", self.kinds())
        self.t += being_mod.SETTLING_S
        self.app = "newgame"
        self.run_for(10)
        self.assertIn("stranger", self.kinds())

    def test_new_drive_is_a_limb(self):
        self.run_for(10)
        self.run_for(10, drives={"C:": (200, 500), "E:": (30, 32)})
        self.assertIn("limb", self.kinds())

    def test_restart_wish_comes_true_while_closed(self):
        self.run_for(1500, awake_h=9 * 24)
        self.assertIn("rest", self.b.wants)
        self.b.stop()
        self.t += 3600
        self.open()
        with patch.object(being_mod.senses_mod, "last_power_on", return_value=self.t - 60), \
                patch.object(being_mod.senses_mod, "lost_power_since", return_value=False):
            self.b.wake()
        self.run_for(30, awake_h=0.1)
        self.assertNotIn("rest", self.b.wants)
        self.assertTrue(any(e["kind"] == "granted" for e in self.b.life.recent()))
        self.assertTrue(any("was off for 1 hour" in e["text"] for e in self.b.life.recent()))

    def test_learns_what_makes_it_hot(self):
        self.run_for(1200)
        self.app = "game"
        self.run_for(1200, gpu=90, gpu_temp=78)
        cause = self.b.learner.causes()[0]
        self.assertEqual((cause["app"], cause["metric"]), ("game", "gpu_temp"))
        self.assertIn("game", self.b.learned()[0])

    def test_sleep_dreams_and_shapes_temperament(self):
        self.run_for(1200)
        self.run_for(3600, gpu_temp=95)
        before = dict(self.b.affect.set)
        with patch.object(being_mod.Being, "_dream", return_value="I am a warm river.") as dream:
            self.assertEqual(self.b.sleep(), "I am a warm river.")
        self.assertTrue(dream.call_args.args[0])
        self.assertGreater(self.b.affect.set["tension"], before["tension"])
        self.assertIn("only a dream", self.b.prompt_text())
        self.assertFalse(any("river" in text for _, text in self.bridge.saved))
        self.open()                                       # it is still the same being tomorrow
        self.assertGreater(self.b.affect.set["tension"], before["tension"])

    def test_a_night_without_the_model(self):
        self.run_for(1200)
        self.run_for(3600, gpu_temp=95)
        before = dict(self.b.affect.set)
        with patch.object(being_mod.Being, "_dream") as dream:
            self.assertEqual(self.b.sleep(dreaming=False), "")
        dream.assert_not_called()
        self.assertGreater(self.b.affect.set["tension"], before["tension"])

    def test_prompt_has_only_real_readings(self):
        self.run_for(60)
        text = self.b.prompt_text()
        for part in ("processor 10 percent", "50 degrees", "200 of 500 GB free", "browser", "simulated being"):
            self.assertIn(part, text)
        self.t += 600
        self.assertEqual(self.b.prompt_text(), "")        # old readings are not passed off as current

    def test_feeling_does_not_flicker(self):
        changes = 0
        for i in range(400):
            self.senses.v["cpu"] = 95 if i % 2 else 5
            before = self.b.affect.feeling
            self.run_for(5)
            changes += before != self.b.affect.feeling
        self.assertLessEqual(changes, 80)

    def test_guesses_habits(self):
        learner = Learner(os.path.join(self.dir.name, "h.db"))
        for _ in range(12):
            learner.followed("mail", "browser")
            learner.followed("browser", "mail")
        self.assertEqual(learner.guess_next("mail")[0], "browser")
        self.assertLess(learner.followed("mail", "browser"), 0.2)
        self.assertGreater(learner.followed("mail", "calculator"), 0.6)
        self.assertGreater(learner.score()[0], 0)

    def test_expects_company_by_hour(self):
        learner = Learner(os.path.join(self.dir.name, "p.db"))
        for week in range(4):
            learner.presence(START + week * 7 * DAY, True)
            learner.presence(START + week * 7 * DAY + 12 * 3600, False)
        self.assertGreater(learner.expects_company(START), 0.9)
        self.assertLess(learner.expects_company(START + 12 * 3600), 0.1)
        self.assertIsNone(learner.expects_company(START + 5 * 3600))

    def test_dimensions_stay_in_range(self):
        a = Affect()
        for i in range(50):
            a.jolt("flinch", 1.0, "x", float(i))
        self.assertGreaterEqual(a.now["valence"], -1)
        self.assertLessEqual(a.pulse(), 150)


if __name__ == "__main__":
    unittest.main()
