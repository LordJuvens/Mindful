"""The rule for keeping an idle embedding worker, on made-up looks and a made-up
worker. No model, no process, no window.
Run: python -m pytest tests/test_desktop_policy.py"""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mindful.core import desktop_policy as policy, window_geometry as g  # noqa: E402
from mindful.memory import embedding_service as es  # noqa: E402
from mindful.memory.embedding_supervisor import DIMENSIONS, Response  # noqa: E402

SECOND = (1920, 0, 3840, 1080)
FRONT = g.WindowFrame(hwnd=77, pid=30, started=3.0, cls="SomeWindow", style=g.WS_MAXIMIZE | g.WS_CAPTION | g.WS_THICKFRAME, show=3,
                      raw=(1912, -8, 3848, 1088), client=SECOND, frame=SECOND, monitor=SECOND, work=SECOND, dpi=96)
BORDERLESS = replace(FRONT, style=0x96000000, raw=SECOND)
SMALL = replace(FRONT, raw=(2000, 100, 3000, 900))
WATCHED = frozenset(("FictionalGame.exe",))
IMAGE = policy.Image("C:\\Programs\\ordinary.exe", "ordinary.exe", (1, 2, 3, 4))
SAID = policy.Attestation(FRONT, IMAGE, 0.0, 3600.0)
NAN, HUGE = float("nan"), 10**400       # HUGE is too big for a float


def said_about(**change):
    return replace(SAID, frame=replace(FRONT, **change))


def look(at=10.0, front=FRONT, image=IMAGE, **change):
    usual = {"at": at, "before": front, "after": front, "before_image": image, "after_image": image, "names": ("explorer.exe", "ordinary.exe"),
             "complete": True, "cpu": 12.0, "ram_free_mib": 8192.0}
    return policy.Look(**{**usual, **change})


class JudgeTest(unittest.TestCase):
    def check(self, expected, seen=None, watched=WATCHED, said=SAID, now=10.5, limits=policy.LIMITS):
        self.assertEqual(policy.judge(look() if seen is None else seen, watched, said, now, limits), expected)

    def test_what_may_stay(self):
        self.assertEqual(policy.KEEP, {"not_covering", "attested_framed_maximized"})
        self.check(policy.ATTESTED_MAXIMIZED)
        self.check(policy.NOT_COVERING, look(front=SMALL), said=None)

    def test_without_the_word_of_the_owner_about_exactly_this_window(self):
        for said in (None, True, "ordinary.exe", said_about(hwnd=78), said_about(pid=31), said_about(started=4.0), said_about(cls="Another"),
                     said_about(raw=(1913, -7, 3847, 1087)), said_about(style=FRONT.style | 1), replace(SAID, frame=None), replace(SAID, image=None),
                     replace(SAID, expires=10.5), replace(SAID, granted=11.0), replace(SAID, expires=3600.1), replace(SAID, expires=NAN),
                     replace(SAID, granted=None), replace(SAID, expires=HUGE), replace(SAID, granted=-HUGE), replace(SAID, expires=float("inf"))):
            with self.subTest(said=said):
                self.check(policy.NOT_ATTESTED, said=said)

    def test_the_same_name_is_not_the_same_program(self):
        for image in (replace(IMAGE, path="D:\\Elsewhere\\ordinary.exe"), replace(IMAGE, mark=(1, 9, 3, 4)), replace(IMAGE, mark=(1, 2, 3, 5))):
            self.check(policy.NOT_ATTESTED, look(image=image))
            self.check(policy.UNSTABLE, look(after_image=image))
        for image in (None, "ordinary.exe", replace(IMAGE, name="other.exe"), replace(IMAGE, path="ordinary.exe"), replace(IMAGE, mark=None),
                      replace(IMAGE, mark=(1, 0, 3, 4)), replace(IMAGE, mark=(1, True, 3, 4)), replace(IMAGE, mark=(1, 2, 3))):
            self.check(policy.UNSTABLE, look(image=image), said=replace(SAID, image=image))
        self.check(policy.INCOMPLETE_INVENTORY, look(names=("explorer.exe",)))      # in front, but not in the inventory

    def test_a_session_is_about_one_window_only(self):
        self.check(policy.NOT_ATTESTED, look(front=SMALL))
        self.check(policy.NOT_ATTESTED, look(front=SMALL), said=replace(SAID, frame=SMALL))

    def test_a_smaller_window_has_to_be_known_and_stay_as_it_is(self):
        for change in ({"hwnd": 78}, {"pid": 31}, {"started": 9.0}, {"cls": "Another"}, {"raw": (2001, 100, 3001, 900)}, {"style": 1}):
            with self.subTest(**change):
                self.check(policy.UNSTABLE, look(front=SMALL, after=replace(SMALL, **change)), said=None)
        for change in ({"hwnd": True}, {"pid": True}, {"started": True}, {"started": HUGE}, {"started": NAN}, {"pid": None}, {"cls": 5}):
            with self.subTest(**change):
                self.check(policy.UNSTABLE, look(front=replace(SMALL, **change)), said=None)
                self.check(policy.UNSTABLE, look(front=replace(FRONT, **change)), said=said_about(**change))
        one = replace(SMALL, pid=1, started=1.0)            # True == 1, so comparing alone isn't enough
        self.check(policy.UNSTABLE, look(front=one, after=replace(one, pid=True)), said=None)
        self.check(policy.UNSTABLE, look(front=one, after=replace(one, started=True)), said=None)

    def test_a_watched_game_goes_before_everything(self):
        for change in ({}, {"front": SMALL}, {"complete": False}, {"cpu": NAN}, {"at": -50.0}, {"before": None}):
            with self.subTest(change=list(change)):
                self.check(policy.WATCHED_GAME, look(names=("ordinary.exe", None, "FICTIONALGAME.exe"), **change))

    def test_an_incomplete_inventory(self):
        for change in ({"complete": False}, {"complete": 1}, {"complete": None}, {"names": ()}, {"names": None}, {"names": ["x.exe"]},
                       {"names": ("x.exe", None)}, {"names": ("x.exe", " ")}):
            for front in (FRONT, SMALL):
                with self.subTest(**change):
                    self.check(policy.INCOMPLETE_INVENTORY, look(front=front, **change))
        self.check(policy.INCOMPLETE_INVENTORY, "a look")
        for watched in (None, frozenset(), {"x.exe"}, frozenset(("",)), frozenset((5,))):
            with self.subTest(watched=watched):
                self.check(policy.NO_WATCHLIST, watched=watched)

    def test_old_or_impossible_times(self):
        for at in (8.5, 10.6, NAN, None, True, HUGE, -HUGE, float("inf")):
            self.check(policy.STALE, look(at=at))
        for now in (NAN, HUGE, None):
            self.check(policy.STALE, now=now)

    def test_pressure(self):
        for change in ({"cpu": 65.0}, {"ram_free_mib": 4095.9}):
            self.check(policy.PRESSURE, look(**change))
        self.check(policy.ATTESTED_MAXIMIZED, look(cpu=64.9, ram_free_mib=4096.0))
        for value in (None, NAN, -1.0, True, "5", float("inf"), HUGE):
            for name in ("cpu", "ram_free_mib"):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.check(policy.PRESSURE_UNKNOWN, look(**{name: value}))

    def test_stricter_limits(self):
        strict = policy.QUALIFICATION
        self.assertEqual((strict.cpu, strict.ram_free_mib), (40.0, 6144.0))
        self.check(policy.ATTESTED_MAXIMIZED, look(cpu=39.9, ram_free_mib=6144.0), limits=strict)
        for change in ({"cpu": 40.0}, {"ram_free_mib": 6143.9}):
            self.check(policy.PRESSURE, look(**change), limits=strict)
        for limits in (None, policy.Limits(65.1), policy.Limits(40.0, 4095.0), policy.Limits(NAN), policy.Limits(True), policy.Limits(HUGE)):
            self.check(policy.PRESSURE_UNKNOWN, limits=limits)
            with self.assertRaises(ValueError):
                policy.Retention(look, WATCHED, SAID, limits=limits)

    def test_fullscreen_and_uncertain_windows(self):
        """Also with the word of the owner about that very window."""
        for front in (BORDERLESS, replace(FRONT, style=None), replace(FRONT, show=1), replace(FRONT, frame=None), replace(FRONT, dpi=0),
                      replace(FRONT, raw=None)):
            self.check(policy.COVERING, look(front=front))
        for change in ({"style": None}, {"client": (1921, 1, 3839, 1079)}, {"raw": SMALL.raw}):
            with self.subTest(**change):
                self.check(policy.COVERING, look(after=replace(FRONT, **change)))
        for change in ({"before": None}, {"after": None}, {"after": replace(FRONT, hwnd=78)}, {"after": replace(FRONT, pid=31)},
                       {"after": replace(FRONT, started=9.0)}, {"front": replace(FRONT, hwnd=None)}):
            with self.subTest(change=list(change)):
                self.check(policy.UNSTABLE, look(**change))

    def test_nothing_private_is_shown(self):
        self.assertNotIn("SomeWindow", repr(SAID) + repr(look()))
        for private in ("ordinary.exe", "Programs"):
            self.assertNotIn(private, repr(look()) + repr(IMAGE) + repr(SAID) + repr(policy.Retention(look, WATCHED, SAID)))


class Worker:
    def __init__(self):
        self.dead = False

    def send(self, request):
        self.asked = request

    def poll(self):
        return Response(self.asked.request_id, self.asked.generation, (1.0,) + (0.0,) * (DIMENSIONS - 1))

    def terminate(self):
        self.dead = True


class IdleWorkerTest(unittest.TestCase):
    """The real EmbeddingService with the candidate in the place of its game check."""

    def setUp(self):
        self.now, self.looks, self.workers, self.change = 0.0, 0, [], {}
        self.policy = policy.Retention(self.look, WATCHED, SAID, clock=lambda: self.now)
        self.service = es.EmbeddingService(self.launch, game=self.policy, clock=lambda: self.now, sleep=lambda s: None, watch=False)
        self.service.embed("abc")

    def look(self):
        self.looks += 1
        if isinstance(self.change, Exception):
            raise self.change
        return look(**{"at": self.now, **self.change})

    def launch(self):
        self.workers.append(Worker())
        return self.workers[-1]

    def test_it_stays_until_it_was_idle_for_long(self):
        self.assertEqual(self.looks, 0)                     # a text never asks the policy
        for tick in range(2, 60, 2):
            self.now = float(tick)
            self.assertTrue(self.service.look())
        self.assertEqual((self.looks, self.policy.reason), (29, policy.ATTESTED_MAXIMIZED))     # once for each look at the clock
        self.now = 60.0
        self.assertFalse(self.service.look())
        self.assertEqual([w.dead for w in self.workers], [True])

    def test_it_ends_at_the_next_look(self):
        """The same window stays in front all the time."""
        for change, reason in (({"names": ("ordinary.exe", "fictionalgame.exe")}, policy.WATCHED_GAME), ({"complete": False}, policy.INCOMPLETE_INVENTORY),
                               ({"cpu": 80.0}, policy.PRESSURE), ({"ram_free_mib": None}, policy.PRESSURE_UNKNOWN), ({"at": -5.0}, policy.STALE),
                               ({"front": BORDERLESS}, policy.COVERING), (OSError("private.exe"), policy.FAILED)):
            with self.subTest(reason=reason):
                self.setUp()
                self.now = 2.0
                self.assertTrue(self.service.look())
                self.now, self.change = 4.0, change
                self.assertFalse(self.service.look())
                self.assertEqual((self.policy.reason, self.workers[0].dead), (reason, True))
                self.service.embed("abc")                   # a text is still not refused, so nothing goes to the parent
                self.assertEqual(len(self.workers), 2)

    def test_taking_the_word_back(self):
        self.policy.revoke()
        self.assertFalse(self.service.look())
        self.assertEqual(self.policy.reason, policy.NOT_ATTESTED)

    def test_no_word_is_the_strict_rule(self):
        strict = policy.Retention(self.look, WATCHED, clock=lambda: self.now)
        self.assertTrue(strict())
        self.change = {"front": SMALL}
        self.assertFalse(strict())
        self.assertFalse(strict.active() or policy.usable(strict))

    def test_a_session_that_broke_stays_broken(self):
        """Also when exactly the same window comes back."""
        for change in ({"front": SMALL}, {"front": replace(FRONT, hwnd=78)}, {"front": BORDERLESS}, {"image": replace(IMAGE, mark=(1, 9, 3, 4))},
                       {"cpu": 70.0}, {"complete": False}, {"names": ("ordinary.exe", "fictionalgame.exe")}, {"at": None}, OSError("private")):
            with self.subTest(change=str(change)[:20]):
                self.setUp()
                self.assertFalse(self.policy())
                self.assertTrue(self.policy.active())
                self.assertFalse(policy.usable(self.policy))  # session was constructed directly, not granted
                self.change = change
                self.assertTrue(self.policy())
                self.change, seen = {}, self.looks
                self.assertTrue(self.policy())
                self.assertEqual((self.policy.reason, self.policy.active(), self.looks), (policy.NOT_ATTESTED, False, seen))    # nothing is read any more

    def test_malformed_or_direct_session_never_usable(self):
        for said in (policy.Attestation(None, None, 0.0, 100.0), SAID):
            direct = policy.Retention(self.look, WATCHED, said, lambda: self.now)
            self.assertFalse(policy.usable(direct))
        malformed = policy.Retention._from_grant(self.look, WATCHED, policy.Attestation(None, None, 0.0, 100.0), lambda: self.now, policy.LIMITS)
        self.assertFalse(policy.usable(malformed))
        badwatch = policy.Retention._from_grant(self.look, frozenset(("not-basename",)), SAID, lambda: self.now, policy.LIMITS)
        self.assertFalse(policy.usable(badwatch))

    def test_it_is_over_in_time(self):
        self.now = 3599.0
        self.assertFalse(self.policy())
        self.now = 3600.0
        self.assertFalse(self.policy.active())
        self.assertTrue(self.policy())
        self.now = 5.0                      # a clock that goes back brings nothing back
        self.assertTrue(self.policy())

    def test_taking_it_back_during_a_look(self):
        def meanwhile():
            self.policy.revoke()
            return look(at=self.now)
        self.policy._look = meanwhile
        self.assertTrue(self.policy())
        self.assertEqual(self.policy.reason, policy.NOT_ATTESTED)

    def test_a_prepared_answer(self):
        self.policy.prepare()
        self.now = 1.9
        self.assertFalse(self.policy())
        self.assertEqual(self.looks, 1)                     # that one was used, and only once
        self.assertFalse(self.policy())
        self.assertEqual(self.looks, 2)
        self.policy.prepare()
        self.policy.revoke()
        self.assertTrue(self.policy())
        self.setUp()
        self.policy.prepare()
        self.now = 2.0
        self.assertTrue(self.policy())
        self.assertEqual(self.policy.reason, policy.STALE)
        self.setUp()
        self.now = 3599.5
        self.policy.prepare()
        self.now = 3600.5                                   # fresh enough, but the session ended meanwhile
        self.assertTrue(self.policy())
        self.assertEqual(self.policy.reason, policy.NOT_ATTESTED)
        self.setUp()
        self.change = {"front": SMALL}
        self.policy.prepare()                               # broken, also when nobody asks for that answer
        self.assertFalse(self.policy.active())

    def test_a_broken_clock(self):
        for clock in (lambda: NAN, lambda: HUGE, lambda: None, lambda: 1 / 0):
            broken = policy.Retention(self.look, WATCHED, SAID, clock=clock)
            self.assertFalse(broken.active())
            self.assertTrue(broken())

    def watched(self, **asked):
        """The real watcher, one round for each entry of a list. asked: what happens in prepare()."""
        self.setUp()
        rounds, service = [], es.EmbeddingService(self.launch, game=self.policy, clock=lambda: self.now, sleep=lambda s: None, watch=False)
        prepare = self.policy.prepare

        def without_the_lock():
            rounds.append(service._lock.locked())
            asked.get("during", lambda s: None)(service)
            prepare()
        service._prepare = without_the_lock
        service._watching = True
        service.embed("abc")
        return service, rounds

    def test_the_watcher_looks_without_the_lock(self):
        service, rounds = self.watched(during=lambda s: s.embed("ab", may_start=False))     # so a text isn't kept waiting
        times = iter((2.0, 4.0, 62.0))
        with patch.object(es.time, "sleep", lambda s: setattr(self, "now", next(times))):
            real = service._prepare

            def step():
                if self.now == 62.0:
                    self.change = {"names": ("fictionalgame.exe",)}
                real()
            service._prepare = step
            service._watch()
        self.assertEqual(rounds, [False] * 3)
        self.assertEqual((self.looks, self.policy.reason, service._watching), (3, policy.WATCHED_GAME, False))
        self.assertTrue(self.workers[-1].dead)

    def test_the_watcher_ends_for_other_reasons_without_looking(self):
        for change in (lambda s: s.invalidate(), lambda s: setattr(s, "_closed", True)):
            service, rounds = self.watched()
            change(service)
            with patch.object(es.time, "sleep"):
                service._watch()
            self.assertEqual((rounds, self.looks, self.workers[-1].dead, service._watching), ([], 0, True, False))

    def test_erased_while_looking(self):
        service, rounds = self.watched(during=lambda s: s.forget())
        with patch.object(es.time, "sleep"):
            service._watch()
        self.assertEqual((rounds, self.workers[-1].dead), ([False], True))

    def test_prepared_answer_is_discarded_after_worker_replacement(self):
        changed = []
        def replace_worker(service):
            if not changed:
                changed.append(True)
                service.forget()
                service.embed("replacement")
            else:
                self.change = {"names": ("fictionalgame.exe",)}
        service, rounds = self.watched(during=replace_worker)
        initial = len(self.workers)  # setUp also creates an unrelated fake service
        times = iter((2.0, 4.0))
        with patch.object(es.time, "sleep", lambda s: setattr(self, "now", next(times))), \
                patch.object(self.policy, "discard_prepared", wraps=self.policy.discard_prepared) as discard:
            service._watch()
        discard.assert_called_once()
        self.assertEqual(rounds, [False, False])
        self.assertEqual(len(self.workers), initial + 1)
        self.assertTrue(all(w.dead for w in self.workers[-2:]))
        self.assertEqual(self.policy.reason, policy.WATCHED_GAME)

    def test_erasing_and_closing_go_first(self):
        for call in ("forget", "close"):
            with self.subTest(call=call):
                self.setUp()
                getattr(self.service, call)()
                self.assertEqual((self.looks, self.workers[0].dead), (0, True))


if __name__ == "__main__":
    unittest.main()
