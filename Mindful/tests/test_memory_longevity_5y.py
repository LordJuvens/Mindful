"""Offline structural checks for staged 5-year scenario, no app imports."""
import sys
import json
import subprocess
import inspect
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import memory_longevity_5y as extended
import numpy as np

class ExtendedScenario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        b=extended.base
        cls.first = b.schedule(extended.SIZES[:4])
        cls.first_hash = b.fingerprint(7, extended.SIZES[:4])
        cls.steps = b.timeline()
        original = b.Meaning(7)
        cls.original_vectors = {s: v.copy() for s,v in original._known.items()}
        extended.install()
        cls.new = extended.meaning(7)
    def test_schedule_prefix_and_growth(self):
        full=extended.base.schedule(extended.SIZES)
        self.assertEqual(full[:5000], self.first)
        self.assertEqual(len(full),25000)
        self.assertTrue(all(x<y for x,y in zip(full,full[1:])))
    def test_original_scenario_matches(self):
        self.assertEqual(self.first_hash,"4f5e3cd375e2a385df3443c04e293397e1da122b28d7e98fb7478f05203993bb")
        self.assertEqual([x for x in extended.timeline() if x[0]<=365],self.steps)
    def test_original_vector_basis(self):
        for text, expected in self.original_vectors.items():
            np.testing.assert_array_equal(self.new._known[text], expected)
    def test_new_events_and_distinct_late_secrets(self):
        b=extended.base
        self.assertEqual(extended.DAYS,(0,30,90,365,730,1095,1460,1825))
        self.assertEqual(len(extended.LATE),4)
        self.assertEqual(len({s.marker for s in b.SECRETS}),len(b.SECRETS))
        for name,topic,marker,start,end,erase in extended.LATE:
            steps=extended.timeline()
            self.assertTrue(any(day==start and action=="tell" and marker in kw["text"] for day,action,kw in steps))
            self.assertTrue(any(day==end and action=="prove" and kw["name"]==name for day,action,kw in steps))
            self.assertTrue(any(day==end and action==("erase" if erase else "correct") for day,action,kw in steps))
    def test_profiles_preserve_trajectory_and_default_query_counts(self):
        self.assertEqual(extended.PROFILES["full"], (extended.DAYS, extended.SIZES, 20, 540))
        self.assertEqual(extended.PROFILES["boundary"], ((0,30,90,365,1825), extended.SIZES, 10, 420))
        self.assertEqual(extended.PROFILES["pilot"], (extended.DAYS, extended.PILOT, 5, 180))
    def test_late_correction_requires_replacement_not_just_absence(self):
        day, value = extended.base.RIGHT["neighbour"]
        self.assertEqual(day, 980)
        self.assertEqual(value, extended.REPLACEMENT.lower())
        self.assertTrue(any(d == day and action == "correct" and kw["right"].lower() == value
                            for d, action, kw in extended.timeline()))
        # Compare actual synthetic prompt content. Missing replacement is a failure.
        found = {topic: [{"content": f.text} for f in extended.base.FACTS
                        if f.topic == topic and f.holds(1825)] for topic in extended.base.QUESTIONS}
        prompts = {topic: " ".join(row["content"] for row in rows) for topic, rows in found.items()}
        for present in (False, True):
            checks = extended.base.Checks()
            prompts["neighbour"] = value if present else "The former marker is absent."
            extended.base.compare(checks, found, prompts, 1825)
            result = next(c for c in checks if c["check"] == "right version in the prompt: neighbour")
            self.assertEqual(result["good"], present)
    def test_timeout_parses_complete_records_only(self):
        metrics = {"disk":{},"search":{},"prompt":{}}
        checkpoint = lambda d: "@@checkpoint " + json.dumps({"day":d,"metrics":metrics}) + "\n"
        output = (checkpoint(0) + checkpoint(30) + '@@checkpoint {').encode()
        self.assertEqual(set(extended.checkpoints(output,extended.DAYS)), {"0","30"})
        self.assertEqual(set(extended.checkpoints(checkpoint(0)+checkpoint(90),extended.DAYS)), {"0"})
        progress = {"days":{},"guard-verified workers":[]}
        with patch.object(extended.subprocess,"run",side_effect=subprocess.TimeoutExpired("worker",1,output=output)), patch.object(extended.base.bench,"worker_env",return_value={}):
            with self.assertRaises(subprocess.TimeoutExpired):
                extended.ask("year","synthetic",1,progress,measure_days=extended.DAYS)
        self.assertEqual(set(progress["days"]),{"0","30"})
        self.assertEqual(progress["guard-verified workers"],[])
    def test_main_wiring_exit_and_guard_metadata(self):
        inspect.signature(extended.run).bind(extended.SIZES,10,420,(0,100),7,900,extended.BOUNDARY_DAYS,{})
        progress = {}
        with patch.object(extended.base.bench,"worker_env",return_value={}), patch.object(extended.subprocess,"run",return_value=SimpleNamespace(stdout='@@ {"result":true,"refused":[]}',stderr='',returncode=0)):
            self.assertTrue(extended.ask("reopen","synthetic",1,progress))
        self.assertEqual(progress["guard-verified workers"],["reopen"])
        captured = []
        def save(_, report):
            captured.append(report)
        def fake_run(sizes, queries, timeout, marks, seed, limit, measure_days, progress):
            self.assertEqual((sizes,queries,timeout,measure_days), (extended.SIZES,10,420,extended.BOUNDARY_DAYS))
            return {"days":{},"checks":[]},[],"first","extended"
        with patch.object(extended.base.bench,"revision",return_value={}), patch.object(extended,"write_report",side_effect=save),patch.object(extended,"run",side_effect=fake_run):
            self.assertEqual(extended.main(["--profile","boundary"]),0)
        self.assertTrue(captured[-1]["complete"])
        def fake_timeout(*args):
            args[-1]["days"]={"0":{"disk":{},"search":{},"prompt":{}}}
            raise subprocess.TimeoutExpired("year",420)
        with patch.object(extended.base.bench,"revision",return_value={}), patch.object(extended,"write_report",side_effect=save),patch.object(extended,"run",side_effect=fake_timeout):
            self.assertEqual(extended.main(["--profile","boundary"]),2)
        self.assertFalse(captured[-1]["complete"])
        self.assertFalse(captured[-1]["offline guard verdict complete"])
        self.assertEqual(captured[-1]["last reported checkpoint"],0)
    def test_no_live_app_import(self):
        # Other tests may already have imported the live packages in this process.
        # Prove the same no-import contract in a fresh interpreter, after install.
        script = ("import sys; import memory_longevity_5y as extended; extended.install(); "
                  "assert not any(n == 'mindful' or n.startswith('mindful.') or "
                  "n == 'mind' or n.startswith('mind.') for n in sys.modules)")
        child = subprocess.run([sys.executable, "-B", "-c", script],
                               cwd=Path(__file__).resolve().parents[1] / "tools",
                               capture_output=True, text=True, timeout=30)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)

if __name__=="__main__":
    unittest.main()

