"""
embedding_bench.py: is the separate embedding worker right, and what does it cost?

    .venv\\Scripts\\python.exe -B tools\\embedding_bench.py                       only says what it would do
    .venv\\Scripts\\python.exe -B tools\\embedding_bench.py --run --owner-agreed   loads the model, twice

With --run it loads the real model on the processor: first in the worker, then in this
process, the way MIND does it. So only when the owner has agreed and nobody is gaming.
It uses the made-up sentences below. It opens no database, reads no memory, asks
Ollama nothing and has no network. Mindful itself doesn't have to run.

It answers three questions, and prints JSON:

    same     are the worker's vectors those that MIND would have stored?
    time     the first answer of a new worker, the next ones, and ending it
    memory   the most the worker had reserved, and that nothing is left afterwards

`same` decides whether the worker may be switched on at all: only then is that written
down (embedding_parity.json), and without it Mindful doesn't start one. An earlier note
is removed first, so a run that fails leaves none. Also not written when the cache has
another revision that is another model: the stored vectors could be of that one.

The others decide whether it is worth it. They say nothing about Mindful as a whole: tools/resource_bench.py does.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import embedding_checkpoint as checkpoint  # noqa: E402  (next to this file)
from mindful.core.config import MIND_PATH
from mindful.memory import embedding_transport as transport
from mindful.memory.embedding_supervisor import Request
from mindful.memory.embedding_transport import CLOSE_ENOUGH
from mindful.memory.embedding_worker import MODEL

TEXTS = (
    "2027-01-01 12:00 [user] I repaired the blue bicycle this morning.",
    "2027-01-01 12:00 [companion] That sounds satisfying. Did the chain give you trouble?",
    "What did I say about the bicycle?",
    "[self-noted] Someone in this made-up story likes repairing things.",
    "De trein naar Utrecht had twintig minuten vertraging.",
    "\u6771\u4eac\u306e\u5929\u6c17\u306f\u6674\u308c\u3067\u3059\u3002 \U0001f6b2 caf\u00e9",
    "x",
    "A long paragraph about nothing in particular, with commas, and more words. " * 60,
)


def difference(one, other) -> tuple:
    """(largest difference in one number, 1 - similarity)"""
    if len(one) != len(other):
        raise ValueError("another size")
    return max(abs(a - b) for a, b in zip(one, other)), 1.0 - math.fsum(a * b for a, b in zip(one, other))


def verdict(pairs: list) -> dict:
    found = [difference(a, b) for a, b in pairs]
    largest = max(d for d, _ in found)
    return {"texts": len(found), "equal to the last digit": sum(tuple(a) == tuple(b) for a, b in pairs),
            "largest difference in one number": largest, "largest 1 - similarity": max(s for _, s in found),
            "close enough": largest <= CLOSE_ENOUGH}


def in_the_worker(launch, texts=TEXTS, *, limit=120.0, clock=time.perf_counter, sleep=time.sleep) -> tuple:
    """(vectors, times and memory). Always ends the worker."""
    began = clock()
    worker = launch()
    try:
        vectors, times = [], []
        for number, text in enumerate(texts, 1):
            asked = clock()
            worker.send(Request(number, 0, text))
            while (answer := worker.poll()) is None:
                if clock() - asked > limit:
                    raise TimeoutError("the worker took too long")
                sleep(0.001)
            vectors.append(answer.vector)
            times.append(clock() - (began if number == 1 else asked))
        peak = worker._api.peak(worker._job)
    finally:
        ending = clock()
        worker.terminate()              # raises when it can't be sure that nothing is left
        ended = clock() - ending
    return vectors, {"first answer, s": round(times[0], 3), "next, middle one, ms": round(1000 * statistics.median(times[1:]), 2),
                     "next, slowest, ms": round(1000 * max(times[1:]), 2), "ending, ms": round(1000 * ended, 1),
                     "most memory reserved, MB": round(peak / 1e6, 1), "nothing left": True}


def here(texts=TEXTS) -> list:
    """By MIND's own embed(), which loads the model by name as always. Only offline."""
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    if MIND_PATH not in sys.path:
        sys.path.insert(0, MIND_PATH)
    from mind.core.config import get_config
    from mind.retrieval import embedder, retriever
    from mindful.memory import recall
    if get_config().embed_model != MODEL or embedder._embedder_instance is not None:
        raise ValueError("MIND uses another model, or has loaded one already")
    try:
        recall._check_version(retriever)
        return [tuple(embedder.embed(text)) for text in texts]
    except (recall.Unsupported, SystemExit) as e:       # MIND ends the program when a library is missing
        raise RuntimeError(type(e).__name__) from None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Is the separate embedding worker right, and what does it cost?")
    parser.add_argument("--run", action="store_true", help="really load the model, twice")
    parser.add_argument("--owner-agreed", action="store_true", help="the owner said yes, and isn't gaming")
    options = parser.parse_args(argv)
    if not (options.run and options.owner_agreed):
        print("Nothing was loaded. With --run --owner-agreed this loads the embedding model twice, on the processor, for about a minute.")
        return 0
    try:
        transport.PARITY.unlink(missing_ok=True)
        manifest = transport.read_manifest()
        place = transport.snapshot(manifest)
        transport.check_here(manifest)
        strangers = [name for name, same in checkpoint.other_revisions(transport.model_folder(), manifest).items() if not same]
        vectors, cost = in_the_worker(transport.Launcher(manifest, place))
        same = verdict(list(zip(vectors, here(), strict=True)))
        transport.check_here(manifest)          # still the same after MIND loaded it
        proven = same["close enough"] and not strangers
        if proven:
            new = transport.PARITY.with_suffix(".new")
            new.write_text(json.dumps(transport.parity_record(manifest, float(same["largest difference in one number"]), same["texts"]),
                                      indent=1) + "\n", encoding="utf-8")
            os.replace(new, transport.PARITY)
    except (OSError, ValueError, RuntimeError, ImportError) as e:
        print(f"Not measured: {type(e).__name__}. Is there a manifest? See tools/embedding_checkpoint.py")
        return 2
    print(json.dumps({"same": same, "worker": cost, "other models in the cache": strangers,
                      "vectors stored before": "not looked at", "may be switched on": proven}, indent=1))
    return 0 if proven else 1


if __name__ == "__main__":
    raise SystemExit(main())
