"""
recall_profile.py: where does the time of a search go?

    .venv\\Scripts\\python.exe -B tools/recall_profile.py --sizes 1000 5000

On throwaway databases with made-up memories, without a model. For looking into
mindful/memory/recall.py only. For comparing versions there is resource_bench.py,
which this doesn't replace: no filters here, no separate process, no report.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import time
import tracemalloc
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recall_bench as bench  # noqa: E402  (also makes Mindful and MIND importable)
from mindful.memory import recall  # noqa: E402


def direction(chance: random.Random) -> list[float]:
    numbers = [chance.gauss(0, 1) for _ in range(bench.DIMENSIONS)]
    length = sum(n * n for n in numbers) ** 0.5
    return [n / length for n in numbers]


def middle(work, times: int) -> float:
    """Milliseconds, the median."""
    taken = []
    for _ in range(times):
        start = time.perf_counter()
        work()
        taken.append((time.perf_counter() - start) * 1000)
    return statistics.median(taken)


def most(work) -> float:
    """MiB that Python and numpy had in use at most during one search, on top of
    what was there before. SQLite's own memory (a few MiB) isn't seen."""
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1] / 1024 ** 2
    finally:
        tracemalloc.stop()


def profile(size: int, times: int) -> dict:
    chance = random.Random(7)
    with bench.world() as w:
        w.remember((i, f"synthetic memory {i}", direction(chance)) for i in range(1, size + 1))

        def texts():
            with closing(bench.schema.get_connection(w.mind)) as c:
                return [row[4] for row in c.execute(recall._ACTIVE)]

        def search(how, **more):
            with patch.object(bench.retriever, "embed", lambda text: direction(chance)):
                how(w.mind, "synthetic question", top_k=bench.DEFAULT_K, **more)

        def nothing_kept():
            recall.forget()
            search(recall.retrieve)

        held = texts()
        search(recall.retrieve)             # loads numpy, so that this isn't in the times
        found = {
            "part: reading all rows": middle(texts, times),
            "part: hashing all vector texts": middle(lambda: [recall._print(t) for t in held], times),
            "part: decoding all vector texts": middle(lambda: [json.loads(t) for t in held], times),
            "whole: MIND": middle(lambda: search(bench.retriever.retrieve, check_conflicts=False), times),
            "whole: recall, nothing kept": middle(nothing_kept, times),
        }
        search(recall.retrieve)
        found["whole: recall, vectors kept"] = middle(lambda: search(recall.retrieve), times)
        found["MiB: vectors kept afterwards"] = recall._kept.matrix.nbytes / 1024 ** 2 if recall._kept else 0.0
        del held
        # Apart from the times, because this makes everything slower.
        found["MiB: most at once, vectors kept"] = most(lambda: search(recall.retrieve))
        recall.forget()
        found["MiB: most at once, nothing kept"] = most(lambda: search(recall.retrieve))
        recall.forget()
        found["MiB: most at once, MIND"] = most(lambda: search(bench.retriever.retrieve, check_conflicts=False))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Where the time of a search goes, on made-up memories.")
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 5000])
    parser.add_argument("--times", type=int, default=20)
    args = parser.parse_args()
    if min(args.sizes) < 1 or args.times < 1:
        parser.error("sizes and times have to be more than 0")
    for size in args.sizes:
        print(f"\n{size} memories, times in ms (median of {args.times}):")
        for name, value in profile(size, args.times).items():
            print(f"  {name:<34} {value:>9.2f}")
    if recall._said:
        print("\nNOT VALID: " +"; ".join(sorted(recall._said)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
