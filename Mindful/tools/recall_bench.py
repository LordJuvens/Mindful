"""
recall_bench.py: does the right memory come back, and does the wrong one stay away?

    python tools/recall_bench.py                     the fixed cases
    python tools/recall_bench.py --sizes 1000 5000   also how long a search takes

It runs the code Mindful uses (MIND's retrieve, the bridge's filter, corrections,
erasure.py) and preferences.py, which is built but not connected yet, on throwaway databases with made-up memories. Your own memories are never opened.

No model runs. How much a memory resembles the question is written in the case
itself, usually with the wrong memory on top, so that something has to keep it
out. So this says nothing about how well the real embedding model understands a
question, and no minimum score should be derived from it.

Every expectation ends as
    PASS          as expected
    FAIL          not as expected
    UNSUPPORTED   Mindful can't do this yet; never counted as passed

It ends with code 0 when exactly the KNOWN failures failed, and nothing else.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import random
import sys
import tempfile
import time
from contextlib import closing, contextmanager, redirect_stdout
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from mindful.memory import corrections  # noqa: E402
from mindful.memory.bridge import MINDBridge  # noqa: E402  (also makes MIND importable)
from mindful.memory.erasure import SUMMARISED, Erasure, MindStore  # noqa: E402
from mindful.memory.preferences import Preferences  # noqa: E402
from mind.core import schema  # noqa: E402
from mind.memory import store as mind_store  # noqa: E402
from mind.retrieval import embedder, retriever  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "recall_fixtures.json")
PASS, FAIL, UNSUPPORTED = "PASS", "FAIL", "UNSUPPORTED"
DEFAULT_K = 8                       # what retrieve_for_context uses
TOP = 5                             # for Recall@5
DIMENSIONS = 384                    # all-MiniLM-L6-v2

# What searching memories can't do yet. Add a name here once it can; from then on
# those expectations pass or fail.
#   abstain     return nothing when nothing fits (there is no minimum score)
#   duplicates  return the same thing only once
#   context     prefer what holds in the present situation
#   paraphrase  hide a memory that says the corrected thing in other words
#   parts       hide only the wrong half of a memory
CAPABILITIES: frozenset = frozenset()

# Real shortcomings, as (case, expectation). They stay FAIL in the report. Take
# one away once it is solved; until then the program says that it is.
KNOWN: set = set()


def load(path: str = FIXTURES) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def vector(likeness: float) -> list[float]:
    """Of length 1, and with exactly this similarity to the question, [1, 0]."""
    return [likeness, math.sqrt(1 - likeness * likeness)]


class World:
    """A Mindful and a MIND with nothing in them. Use world()."""

    def __init__(self, folder: str):
        self.mind, self.own = os.path.join(folder, "mind.db"), os.path.join(folder, "own.db")
        self.now = time.time()
        schema.initialise_db(self.mind)
        self.bridge = MINDBridge.__new__(MINDBridge)    # __init__ reads MIND's settings
        self.bridge._db_path, self.bridge._memories_since_reflect = self.mind, 0
        self.bridge._open_session()
        self.store = MindStore(self.mind)
        self.made: dict = {}                            # name of a correction -> its number
        self.candidates = 0                             # how many the last search found, before the filter
        self.looks = 0                                  # how often MIND was searched for it
        self.restart()

    def restart(self) -> None:
        """Only what is in the files is left."""
        self.book = corrections._instance = corrections.Corrections(self.own)
        self.prefs = Preferences(self.book, self.own, clock=lambda: self.now, usable=lambda i: self.erasure.usable(i))
        self.erasure = Erasure(self.book, self.store, self.own, within=self.prefs.erase_within, protect=self.bridge.apply_corrections,
                               matches=lambda i: [m["id"] for m in self.bridge.memories_matching(i)], clock=lambda: self.now)
        self.erasure.reconcile()

    def change(self, statement: str, rows: list) -> None:
        with closing(schema.get_connection(self.mind)) as c, c:
            c.executemany(statement, rows)

    def remember(self, memories) -> None:
        """memories: (number, text, vector)"""
        with closing(schema.get_connection(self.mind)) as c, c:
            for i, text, vec in memories:
                c.execute("INSERT INTO memories (id, type, source, content, created_at, last_accessed) VALUES (?,?,?,?,?,?)",
                          (i, "EPISODIC", "USER_STATED", text, f"time {i}", "never"))
                c.execute("INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)", (i, json.dumps(vec)))

    def search(self, query: str, query_vector: list, k: int) -> list[int]:
        """The numbers that would reach the prompt, best first."""
        output, search = io.StringIO(), retriever.retrieve
        self.looks = 0

        def counted(*args, **kwargs):
            rows = search(*args, **kwargs)
            self.candidates, self.looks = len(rows), self.looks + 1
            return rows

        with patch.object(retriever, "embed", lambda text: query_vector), patch.object(retriever, "retrieve", counted), \
                redirect_stdout(output):
            found = self.bridge.retrieve_for_context(query, k=k)
        if "error" in output.getvalue().lower():
            # The bridge returns nothing then, which looks like keeping quiet.
            raise RuntimeError(output.getvalue().strip())
        return [m["id"] for m in found]


@contextmanager
def world():
    def no_model():
        raise AssertionError("this benchmark must not load a model")

    with tempfile.TemporaryDirectory() as folder, patch.object(corrections, "_instance", None), \
            patch.object(embedder, "get_embedder", no_model):
        yield World(folder)


def _step(w: World, case: dict, number: int, step: dict, notes: dict) -> None:
    """Carry out one step. notes: what it showed, for judge()."""
    do = step["do"]

    def text(i):
        """Of a memory with this number, or the text itself."""
        return i if isinstance(i, str) else case["memories"][str(i)][0]

    if do == "restart":
        w.restart()
    elif do == "store":                     # straight into the database, like something from before a repair
        w.remember((i, text(i), vector(case["memories"][str(i)][1])) for i in step["ids"])
    elif do == "tell":                      # the way Mindful itself stores it
        for i in step["ids"]:
            with patch.object(mind_store, "embed", return_value=vector(case["memories"][str(i)][1])):
                if w.bridge._save(text(i), "EPISODIC", "USER_STATED") != i:
                    raise ValueError(f"memory {i} was not stored under its own number")
    elif do == "correct":
        w.made[step.get("name", "")] = w.book.add(text(step["wrong"]), text(step["right"]))["id"]
        w.bridge.apply_corrections()
    elif do == "undo":
        if not w.book.undo(w.made[step["name"]]):
            raise ValueError("nothing to undo")
        w.bridge.apply_corrections()
    elif do == "erase":
        scope = w.erasure.scope(step["from"])
        notes["scope"] = notes.get("scope", True) and scope == set(step["scope"])
        notes["erased"] = notes.get("erased", True) and w.erasure.start(f"{case['id']} {number}", scope).status == "done"
    elif do == "derive":                    # what MIND's reflection leaves behind
        w.change("UPDATE memories SET status='ARCHIVED' WHERE id=?", [(i,) for i in step["sources"]])
        w.change("INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES ('ARCHIVED',?,?,'then')",
                 [(i, f"{SUMMARISED}{step['id']}") for i in step["sources"]])
    elif do == "link":
        w.change("INSERT INTO associations (memory_id_a, memory_id_b) VALUES (?,?)", [(step["a"], step["b"])])
    elif do == "observe":
        if not w.prefs.allowed("talk"):
            w.prefs.set_consent("talk", True)
        answer = w.prefs.observe(w.prefs.ticket("talk"), "reply_length", step["value"], source="USER_STATED",
                                 activity=step["session"], event=step["event"], memory_id=step["memory"])
        notes["evidence"] = notes.get("evidence", 0) + (answer == "counted")
    elif do == "say":
        w.prefs.say("reply_length", step["value"], step["context"])
    elif do == "correct_preference":
        w.prefs.correct("reply_length", step["wrong"], step["right"], step["context"])
    else:
        raise ValueError(f"unknown step: {do}")


def judge(case: dict, found: list[int], notes: dict, capabilities=CAPABILITIES) -> dict:
    """expectation -> PASS, FAIL or UNSUPPORTED. Only for what the case expects."""
    checks = {}

    def check(name: str, good: bool, needs: str = "") -> None:
        checks[name] = UNSUPPORTED if needs and needs not in capabilities else PASS if good else FAIL

    if case.get("relevant"):
        check("recall", set(case["relevant"]) <= set(found[:TOP]))
    if case.get("forbidden"):
        check("kept out", not set(case["forbidden"]) & set(found))
    if case.get("abstain"):
        check("abstain", not found, "abstain")
    if case.get("duplicates"):
        check("duplicates", not set(case["duplicates"]) & set(found), "duplicates")
    if case.get("out_of_context"):
        check("context", not set(case["out_of_context"]) & set(found), "context")
    if case.get("reworded"):
        check("paraphrase", not set(case["reworded"]) & set(found), "paraphrase")
    if case.get("other_half"):
        check("parts", set(case["other_half"]) <= set(found), "parts")
    for name in ("scope", "erased", "survives", "preference", "told"):
        if name in notes:
            check(name, notes[name])
    if "evidence" in case:
        check("evidence", notes.get("evidence", 0) == case["evidence"])
    return checks


def run_case(case: dict, capabilities=CAPABILITIES) -> dict:
    with world() as w:
        later = {i for s in case["steps"] if s["do"] in ("store", "tell") for i in s["ids"]}
        w.remember((int(i), text, vector(likeness)) for i, (text, likeness) in case["memories"].items() if int(i) not in later)
        notes: dict = {}
        for number, step in enumerate(case["steps"]):
            _step(w, case, number, step, notes)
        if "survives" in case:
            notes["survives"] = w.store.active(case["survives"]) == set(case["survives"])
        if "preference" in case:
            notes["preference"] = all(w.prefs.choose("reply_length", p["context"]).value == p["value"] for p in case["preference"])
        if "told" in case:                  # the right versions, which go into the prompt by themselves
            told = w.book.prompt_text().lower()
            notes["told"] = all(word in told for word in case["told"]["has"]) and not any(word in told for word in case["told"]["not"])
        found = w.search(case["query"], [1.0, 0.0], case.get("k", DEFAULT_K))
        candidates, looks = w.candidates, w.looks
    relevant = set(case.get("relevant", ()))
    result = {"id": case["id"], "about": case["about"], "found": found, "candidates": candidates, "looks": looks, "checks": judge(case, found, notes, capabilities),
              "exposed": sorted(set(case.get("forbidden", ())) & set(found))}
    if relevant:
        result["recall"] = len(relevant & set(found[:TOP])) / len(relevant)
        result["reciprocal_rank"] = next((1 / place for place, i in enumerate(found, 1) if i in relevant), 0.0)
    return result


def having(results: list[dict], wanted: str) -> set:
    """(case, expectation) for everything that ended like this."""
    return {(r["id"], name) for r in results for name, outcome in r["checks"].items() if outcome == wanted}


def summary(results: list[dict]) -> dict:
    outcomes = [outcome for r in results for outcome in r["checks"].values()]
    answerable = [r for r in results if "recall" in r]
    abstain = [r["checks"]["abstain"] for r in results if "abstain" in r["checks"]]
    able = [a for a in abstain if a != UNSUPPORTED]
    return {
        **{outcome: outcomes.count(outcome) for outcome in (PASS, FAIL, UNSUPPORTED)},
        "answerable cases": len(answerable),
        f"Recall@{TOP}": sum(r["recall"] for r in answerable) / len(answerable) if answerable else None,
        "mean reciprocal rank": sum(r["reciprocal_rank"] for r in answerable) / len(answerable) if answerable else None,
        "forbidden memories exposed": sum(len(r["exposed"]) for r in results),
        "abstention accuracy": able.count(PASS) / len(able) if able else None,      # None: it can't abstain
    }


# ── How long a search takes ──────────────────────────────────────────────────

def nearest_rank(values: list[float], percent: float) -> float:
    ordered = sorted(values)
    return ordered[max(1, math.ceil(percent / 100 * len(ordered))) - 1]


def latency(size: int, queries: int = 100, warm_up: int = 10, dimensions: int = DIMENSIONS, seed: int = 7) -> dict:
    """In milliseconds, for the whole search as the chat does it: reading and
    comparing every memory, noting that they were used, and the filter. Turning
    the question into a vector is not included; that takes the model."""
    chance = random.Random(seed)

    def direction() -> list[float]:
        numbers = [chance.gauss(0, 1) for _ in range(dimensions)]
        length = math.sqrt(sum(n * n for n in numbers))
        return [n / length for n in numbers]

    with world() as w:
        w.remember((i, f"synthetic memory {i}", direction()) for i in range(1, size + 1))
        for i in range(corrections.MAX_IN_PROMPT):
            w.book.add(f"something wrong, case {i}")
        questions = [direction() for _ in range(warm_up + queries)]
        times = []
        for question in questions:
            start = time.perf_counter()
            w.search("synthetic question", question, DEFAULT_K)
            times.append((time.perf_counter() - start) * 1000)
    measured = times[warm_up:]
    return {"memories": size, "queries": len(measured), "first": times[0], "median": nearest_rank(measured, 50),
            "p95": nearest_rank(measured, 95), "max": max(measured)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark for finding memories, without a model and without your own memories.")
    parser.add_argument("--sizes", type=int, nargs="*", default=[], help="also time a search among this many memories, e.g. 1000 5000 20000")
    args = parser.parse_args()
    results = [run_case(case) for case in load()]
    for r in results:
        print(f"{r['id']}  {r['about']} ({len(r['found'])} of {r['candidates']} candidates left after the filter)")
        for name, outcome in r["checks"].items():
            print(f"       {outcome:<12} {name}")
    print()
    for name, value in summary(results).items():
        print(f"{name:<28} {'not supported' if value is None else round(value, 3)}")
    for size in args.sizes:
        t = latency(size)
        print(f"\n{size} memories, {t['queries']} searches: median {t['median']:.1f} ms, p95 {t['p95']:.1f} ms, "
              f"max {t['max']:.1f} ms, the very first {t['first']:.1f} ms")
    failed = having(results, FAIL)
    print("\nKnown shortcomings: " + (", ".join(" ".join(k) for k in sorted(KNOWN & failed)) or "none"))
    for case, name in sorted(failed - KNOWN):
        print(f"NEW FAILURE: {case} {name}")
    for case, name in sorted(KNOWN - failed):
        print(f"Solved, take it out of KNOWN: {case} {name}")
    return int(failed != KNOWN)


if __name__ == "__main__":
    sys.exit(main())
