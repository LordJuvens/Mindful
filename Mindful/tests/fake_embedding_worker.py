"""Stands in for the real worker in test_embedding_transport.py: the real frames and
the real loop, but made-up vectors and no model. Runs with -I, so it finds the wire
format by its place."""

import importlib.util
import os
import time
from pathlib import Path

place = Path(__file__).resolve().parent.parent / "mindful" / "memory" / "embedding_worker.py"
spec = importlib.util.spec_from_file_location("wire", place)
wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wire)


def embed(text):
    print("a stray line, as a library could print", flush=True)     # must not get between the frames
    if text == "hang":
        time.sleep(600)
    if text == "stop":
        os._exit(9)
    at = len(text) % wire.DIMENSIONS
    return [1.0 if n == at else 0.0 for n in range(wire.DIMENSIONS)]


wire.serve.__defaults__ = (lambda root, manifest: embed,)

if __name__ == "__main__":
    os._exit(wire.main())
