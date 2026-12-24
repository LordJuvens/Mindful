"""The memory benchmark, and whether it notices when something is broken.
No model, throwaway databases. Run: python -m pytest tests/test_recall_bench.py"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import recall_bench as bench  # noqa: E402
from mindful.memory import corrections, recall  # noqa: E402
from mindful.memory.bridge import MINDBridge  # noqa: E402
from mindful.memory.erasure import Erasure, MindStore  # noqa: E402

CASES = {case["id"]: case for case in bench.load()}


def checks(name, **kwargs):
    return bench.run_case(CASES[name], **kwargs)["checks"]


def run_counted(case):
    """(result, how many each search found before the filter). The benchmark's own
    "looks" and "candidates" only count when MIND's retrieve() did the work, and
    now that is recall.py, unless it leaves a search to MIND."""
    sizes, search = [], recall.retrieve

    def counted(*args, **kwargs):
        rows = search(*args, **kwargs)
        sizes.append(len(rows))
        return rows

    with patch.object(recall, "retrieve", counted):
        return bench.run_case(case), sizes


class CaseTest(unittest.TestCase):
    def test_the_cases_make_sense(self):
        for name, case in CASES.items():
            with self.subTest(case=name):
                numbers = {int(i) for i in case["memories"]}
                named = [set(case.get(key, ())) for key in ("relevant", "forbidden", "duplicates", "out_of_context", "reworded", "other_half")]
                self.assertLessEqual(set().union(*named, case.get("survives", ())), numbers)
                self.assertEqual(sum(len(n) for n in named), len(set().union(*named)))       # nothing is two things at once
                scores = [score for _, score in case["memories"].values()]
                self.assertEqual(len(scores), len(set(scores)))                              # so the order is certain
                self.assertFalse(case.get("relevant") and case.get("abstain"))
                self.assertTrue(case.get("relevant") or case.get("abstain") or case.get("told"))

    def test_what_holds_today(self):
        results = [bench.run_case(case) for case in CASES.values()]
        self.assertEqual(bench.having(results, bench.FAIL), set())
        self.assertEqual(bench.having(results, bench.UNSUPPORTED), {
            ("R02", "abstain"), ("R04", "duplicates"), ("R05", "abstain"), ("R06", "context"), ("R07", "abstain"), ("R08", "abstain"),
            ("R15", "paraphrase"), ("R17", "parts"), ("R19", "abstain")})
        self.assertEqual({r["looks"] for r in results}, {0})         # none was left to MIND
        total = bench.summary(results)
        self.assertEqual(total["forbidden memories exposed"], 0)
        self.assertIsNone(total["abstention accuracy"])

    def test_how_often_it_looks(self):
        for name, expected, searches in (("R10", [1002], 2), ("R20", [2002], 1)):      # sorted during the search, or when it was stored
            with self.subTest(case=name):
                result, sizes = run_counted(CASES[name])
                self.assertEqual((result["found"], sizes[-1], len(sizes)), (expected, 1, searches))

    def test_the_crowding_cases_one_by_one(self):
        for name in ("R10", "R20", "R21"):
            with self.subTest(case=name):
                found = checks(name)
                self.assertEqual((found["recall"], found["kept out"]), (bench.PASS, bench.PASS))

    def test_more_wrong_ones_than_two_searches_can_hold(self):
        """R22: all are set aside, not only those the first search came up with."""
        wrong = list(range(1, 18))
        case = {"id": "R22", "about": "", "query": "What colour is my boat?", "k": 8, "relevant": [18], "forbidden": wrong,
                "memories": {**{str(i): [f"My boat is painted green, note {i}.", 0.99 - i / 100] for i in wrong},
                             "18": ["My boat is painted white.", 0.5]},
                "steps": [{"do": "correct", "wrong": "My boat is painted green.", "right": 18}, {"do": "store", "ids": wrong}]}
        result, sizes = run_counted(case)
        self.assertEqual((result["found"], len(sizes)), ([18], 2))
        self.assertEqual(result["checks"], {"recall": bench.PASS, "kept out": bench.PASS})

    def test_the_owners_own_corrections_are_left_alone(self):
        before = corrections._instance
        bench.run_case(CASES["R01"])
        self.assertIs(corrections._instance, before)


class BrokenTest(unittest.TestCase):
    """A benchmark that can't fail proves nothing."""

    no_filter = patch.object(MINDBridge, "_visible", staticmethod(lambda memories: memories))
    no_setting_aside = patch.object(MINDBridge, "apply_corrections", lambda self: 0)

    def test_without_the_filter(self):
        with self.no_filter:
            result = bench.run_case(CASES["R09"])
        self.assertEqual((result["checks"]["kept out"], result["exposed"]), (bench.FAIL, [903, 904]))

    def test_a_correction_is_kept_out_in_two_ways(self):
        with self.no_filter:
            self.assertEqual(checks("R01")["kept out"], bench.PASS)
        with self.no_setting_aside:
            self.assertEqual(checks("R01")["kept out"], bench.PASS)
        with self.no_filter, self.no_setting_aside:
            self.assertEqual(checks("R01")["kept out"], bench.FAIL)

    def test_the_right_fact_is_crowded_out(self):
        """R10 and R20 each depend on their own repair, and the filter holds without it."""
        with self.no_setting_aside:
            result = bench.run_case(CASES["R10"])
        self.assertEqual((result["checks"], result["found"]), ({"recall": bench.FAIL, "kept out": bench.PASS}, []))
        with patch.object(MINDBridge, "_sort_new_memory", lambda *args: None), \
                patch.object(MINDBridge, "_read", lambda self, search: self._visible(search())):
            result = bench.run_case(CASES["R20"])
        self.assertEqual((result["checks"], result["found"]), ({"recall": bench.FAIL, "kept out": bench.PASS}, []))

    def test_a_right_version_that_is_out_of_date(self):
        with patch.object(corrections.Corrections, "prompt_text", lambda self: "My favourite tea is ginger."):
            self.assertEqual(checks("R11")["told"], bench.FAIL)
            self.assertEqual(checks("R12")["told"], bench.PASS)

    def test_an_undo_that_brings_nothing_back(self):
        with patch.object(corrections.Corrections, "undo", lambda self, i: True):
            self.assertEqual(checks("R12")["recall"], bench.FAIL)

    def test_only_an_unknown_failure_is_an_alarm(self):
        def run(*failed):
            results = [{"id": case, "about": "", "found": [], "candidates": 0, "exposed": [], "checks": {name: bench.FAIL}} for case, name in failed]
            with patch.object(bench, "load", lambda: results), patch.object(bench, "run_case", lambda r: r), \
                    patch.object(sys, "argv", ["recall_bench.py"]), redirect_stdout(io.StringIO()):
                return bench.main()

        self.assertEqual((run(), run(("R10", "recall"))), (0, 1))
        with patch.object(bench, "KNOWN", {("R05", "abstain")}):
            self.assertEqual(run(("R05", "abstain")), 0)
            self.assertEqual(run(("R05", "abstain"), ("R01", "kept out")), 1)
            self.assertEqual(run(), 1)                                   # solved, but still on the list

    def test_erasing_that_does_nothing(self):
        with patch.object(MindStore, "erase", lambda self, memories, store: None):
            found = checks("R02")
            self.assertEqual((found["erased"], found["kept out"]), (bench.FAIL, bench.PASS))     # the bridge asks the journal
            with patch.object(Erasure, "visible", lambda self, memories: memories):
                self.assertEqual(checks("R02")["kept out"], bench.FAIL)

    def test_summaries_that_are_overlooked(self):
        with patch.object(MindStore, "summaries_of", lambda self, ids: set()):
            found = checks("R07")
        self.assertEqual((found["scope"], found["kept out"]), (bench.FAIL, bench.FAIL))

    def test_an_error_is_not_keeping_quiet(self):
        with patch.object(bench.retriever, "get_connection", side_effect=OSError("broken")):
            with self.assertRaises(RuntimeError):
                checks("R05")

    def test_what_it_claims_to_support_can_fail(self):
        self.assertEqual(checks("R05", capabilities={"abstain"})["abstain"], bench.FAIL)
        self.assertEqual(bench.judge(CASES["R05"], [], {}, {"abstain"}), {"abstain": bench.PASS})
        self.assertEqual(bench.judge(CASES["R05"], [], {}), {"abstain": bench.UNSUPPORTED})      # luck is no ability


class ScoreTest(unittest.TestCase):
    def test_the_similarity_is_what_the_case_says(self):
        for likeness in (0.05, 0.5, 0.99):
            self.assertAlmostEqual(bench.embedder.cosine_similarity([1.0, 0.0], bench.vector(likeness)), likeness)

    def test_the_numbers(self):
        def result(recall_score, rank, *exposed, **found):
            return {"checks": found, "exposed": list(exposed), "recall": recall_score, "reciprocal_rank": rank}

        total = bench.summary([result(1.0, 1.0, recall=bench.PASS), result(0.0, 0.5, 7, 8, recall=bench.FAIL),
                               {"checks": {"abstain": bench.PASS}, "exposed": []}, {"checks": {"abstain": bench.FAIL}, "exposed": []}])
        self.assertEqual((total["PASS"], total["FAIL"], total["UNSUPPORTED"], total["answerable cases"]), (2, 2, 0, 2))
        self.assertEqual((total["Recall@5"], total["mean reciprocal rank"], total["forbidden memories exposed"]), (0.5, 0.75, 2))
        self.assertEqual(total["abstention accuracy"], 0.5)

    def test_nearest_rank(self):
        self.assertEqual(bench.nearest_rank(list(range(100, 0, -1)), 95), 95)
        self.assertEqual(bench.nearest_rank([3.0], 95), 3.0)
        self.assertEqual(bench.nearest_rank([1, 2, 3, 4], 50), 2)

    def test_timing_a_few(self):
        found = bench.latency(20, queries=5, warm_up=2, dimensions=8)       # only that it works, not how fast
        self.assertEqual((found["memories"], found["queries"]), (20, 5))
        self.assertTrue(0 < found["median"] <= found["p95"] <= found["max"])


if __name__ == "__main__":
    unittest.main()
