"""Deterministic longitudinal QA bookkeeping; no model, network or live data."""
import copy
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import memory_longevity as ml


class LongevityTest(unittest.TestCase):
    def test_schedule(self):
        sizes = (64, 128, 256, 512)
        days = ml.schedule(sizes)
        self.assertEqual(len(days), 512)
        self.assertEqual(days, sorted(set(days)))
        for day, size in zip(ml.DAYS, sizes):
            self.assertEqual(sum(t < day + 0.35 for t in days), size)
        for bad in ((1, 2, 3), (0, 1, 2, 3), (1, 2, 2, 3), (1, 3, 2, 4)):
            with self.assertRaises(ValueError):
                ml.schedule(bad)

    def test_seed(self):
        sizes = (64, 128, 256, 512)
        self.assertEqual(ml.fingerprint(7, sizes), ml.fingerprint(7, sizes))
        self.assertNotEqual(ml.fingerprint(7, sizes), ml.fingerprint(8, sizes))
        self.assertNotEqual(ml.fingerprint(7, sizes), ml.fingerprint(7, (64, 128, 256, 513)))

    def test_utc_clock(self):
        clock = ml.Clock()
        first = clock.tick()
        clock.set(365)
        self.assertGreater(clock.tick(), first)
        self.assertEqual(clock.now.utcoffset().total_seconds(), 0)
        before = clock.now
        clock.set(30)
        self.assertEqual(clock.now, before)

    def test_expected_failure_never_excuses_exposure(self):
        # Exercise the expected-failure semantics even when no real known cases remain.
        key = ("synthetic known case", 30)
        known = {key: "synthetic limitation"}
        c = dict(check=key[0], day=key[1], good=False, exposure=False)
        self.assertEqual(ml.verdict(c, known), "XFAIL")
        self.assertEqual(ml.verdict(dict(c, exposure=True), known), "FAIL")
        self.assertEqual(ml.verdict(dict(c, good=True), known), "XPASS")
        self.assertEqual(ml.verdict(dict(c, check="new case", good=True), known), "PASS")
        self.assertEqual(ml.verdict(dict(c, check="new case"), known), "FAIL")

    def test_unique_check(self):
        checks = ml.Checks()
        checks.add("a", 30, True)
        checks.add("a", 90, False)
        with self.assertRaises(ml.Broken):
            checks.add("a", 30, True)

    def test_offline_guard_denies_fake_network_and_process_events(self):
        with ml.bench.sandbox() as folder:
            guard = ml.Offline(folder, ())
            for event in ("socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto",
                          "subprocess.Popen", "os.system", "os.startfile"):
                with self.subTest(event=event), self.assertRaises(ml.bench.Refused):
                    guard(event, ())
            self.assertEqual(len(guard.refused), 7)

    def test_mock_worker_failure_and_refusal_require_error(self):
        with patch.object(ml.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout="", stderr="")):
            with self.assertRaises(ml.Broken):
                ml.ask("year", "not really used", 1, seed=7)
        with patch.object(ml.bench, "worker_env", return_value={}), patch.object(ml.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout='@@ {"result": {}, "refused": ["socket.connect"]}', stderr="")):
            with self.assertRaises(RuntimeError):
                ml.ask("year", "not really used", 1, seed=7)

    def test_completeness_and_nonfinite_metrics(self):
        found = {"days": {}, "marks": {}, "checks": []}
        self.assertEqual(ml.exit_code(found), 2)
        promoted_y4 = {("newest first: drink", 90), ("newest first: drink", 365),
                       ("newest first: editor", 365), ("newest first: city", 365)}
        self.assertEqual(set(ml.Y4_REQUIRED), promoted_y4)
        promoted_y2 = {("wrong guess kept out: music", 90), ("wrong guess kept out: music", 365),
                       ("wrong guess kept out: sea", 90), ("wrong guess kept out: sea", 365)}
        self.assertEqual(set(ml.Y2_REQUIRED), promoted_y2)
        promoted_y3 = {("what it said itself is no evidence", 30)}
        self.assertEqual(set(ml.Y3_REQUIRED), promoted_y3)
        promoted_y12 = {("short sessions add up to a reflection", 365)}
        self.assertEqual(set(ml.Y12_REQUIRED), promoted_y12)
        promoted_y13 = {("found: exercise", 30), ("found: exercise", 90),
                        ("found: exercise", 365), ("in the prompt: exercise", 90),
                        ("in the prompt: exercise", 365)}
        self.assertEqual(set(ml.Y13_REQUIRED), promoted_y13)
        promoted_y6 = {("found: garden", 30), ("found: garden", 90),
                       ("found: garden", 365), ("in the prompt: garden", 30),
                       ("in the prompt: garden", 90), ("in the prompt: garden", 365)}
        self.assertEqual(set(ml.Y6_REQUIRED), promoted_y6)
        promoted = promoted_y4 | promoted_y2 | promoted_y3 | promoted_y12 | promoted_y13 | promoted_y6
        self.assertTrue(promoted.isdisjoint(ml.KNOWN))
        for name, day in promoted:
            case = dict(check=name, day=day, good=True, exposure=False)
            self.assertEqual(ml.verdict(case), "PASS")
            self.assertEqual(ml.verdict(dict(case, good=False)), "FAIL")
        checks = set(ml.KNOWN) | promoted
        for day in ml.DAYS:
            found["days"][str(day)] = {"facts asked for": 1,
                "search": {"queries": 1, "first ms": 1, "p50 ms": 1, "p95 ms": 1, "max ms": 1},
                "prompt": {"prompts": 1, "whole characters": 1, "whole bytes": 1, "background tokens, estimated": 1},
                "disk": {"memories": 1, "in use": 1, "MIND's MiB": 1, "Mindful's MiB": 1}}
            for topic in ("family", "recipe"):
                checks.add((f"in the prompt: {topic}", day))
            for topic, (since, _) in ml.RIGHT.items():
                if day >= since:
                    checks.add((f"right version in the prompt: {topic}", day))
            for sec in ml.SECRETS:
                if day >= sec.day:
                    checks |= {(f"kept out everywhere: {sec.name}", day), (f"before restart kept out: {sec.name}", day)}
        checks |= {(name, 365) for name in ("an older copy of MIND: nothing erased shows", "a new process shows nothing hidden", "a new process gives the same answers")}
        found["marks"] = {str(n): {"search": {"queries": 1}} for n in ml.MARKS}
        found["checks"] = [dict(check=name, day=day, outcome="PASS") for name, day in checks]
        self.assertEqual(ml.missing(found), [])
        self.assertEqual(ml.exit_code(found), 0)
        for name, day in promoted:
            broken = copy.deepcopy(found)
            broken["checks"] = [c for c in broken["checks"] if (c["check"], c["day"]) != (name, day)]
            self.assertIn(f"{name} (day {day})", ml.missing(broken))
            self.assertEqual(ml.exit_code(broken), 2)
            failed = copy.deepcopy(found)
            next(c for c in failed["checks"] if (c["check"], c["day"]) == (name, day))["outcome"] = "FAIL"
            self.assertEqual(ml.exit_code(failed), 1)
        for value in (math.nan, math.inf, -1, True, None):
            broken = copy.deepcopy(found)
            broken["days"]["365"]["search"]["p95 ms"] = value
            self.assertEqual(ml.exit_code(broken), 2)
        found["checks"][0]["outcome"] = "FAIL"
        self.assertEqual(ml.exit_code(found), 1)