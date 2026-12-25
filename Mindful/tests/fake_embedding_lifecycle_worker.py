"""Test-only 16 MiB fake worker; never a model or a parity fixture.

Launcher must explicitly select this file. It serves the production wire
protocol from the isolated source tree and accepts only our synthetic setup.
"""
import importlib.util
import os
import sys
import time
from pathlib import Path

place = Path(__file__).resolve().parents[1] / "mindful" / "memory" / "embedding_worker.py"
spec = importlib.util.spec_from_file_location("wire", place)
wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wire)
MODEL_MODULES = {"torch", "sentence_transformers", "transformers", "ctranslate2", "onnxruntime", "cuda", "cupy"}
SIZE = 16 * 1024 * 1024


def model_free():
    return not any(name.split(".")[0] in MODEL_MODULES for name in sys.modules)


def prepare(root, manifest):
    if (root != "synthetic-lifecycle-only" or manifest["revision"] != "a" * 40
            or not model_free()):
        raise wire._Failed(wire.BAD_CHECKPOINT)
    # Touch every page and retain the array for the whole worker lifetime.
    resident = bytearray(SIZE)
    for offset in range(0, SIZE, 4096):
        resident[offset] = 1

    def embed(text):
        if not model_free() or len(resident) != SIZE or resident[0] != 1:
            raise RuntimeError("fixture not model free")
        if text == "fixture-hang":
            time.sleep(120)
        at = len(text) % wire.DIMENSIONS
        return [1.0 if n == at else 0.0 for n in range(wire.DIMENSIONS)]

    return embed


if __name__ == "__main__":
    wire.serve.__defaults__ = (prepare,)
    os._exit(wire.main())

