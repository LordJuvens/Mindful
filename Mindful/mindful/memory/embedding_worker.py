"""
embedding_worker.py: the program that turns text into a vector, in a process of its own.

Started only by embedding_transport.py, as `python -I -B embedding_worker.py`. It
gets everything through its input and answers through its output, in the frames
defined here (the other side imports them from this file, so there is one
definition). It opens no database, no socket and no other program.

    1  SETUP     where the checkpoint is, and the manifest of exactly what it must be
    2  HELLO     only after every file and library matched and the model is loaded
    3  REQUEST   one text; VECTOR, exactly 384 finite numbers of length 1
       ... the next REQUEST, until the input is closed

Anything else ends the worker. It never says why in words: FAILED carries one
number, because a message could quote the text. Nothing here is imported from
Mindful, and nothing heavy before the manifest was checked.

This has not been run with the real model by whoever wrote it. See
docs/embedding_supervisor.md for what must be measured first.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

DIMENSIONS = 384
MAX_CHARS = 16_384
THREADS = 2

# ── Frames ───────────────────────────────────────────────────────────────────

MAGIC = b"MFE1"
HEADER = struct.Struct("<4sBQQI")           # magic, kind, request, generation, length of what follows
SETUP, HELLO, REQUEST, VECTOR, FAILED = 1, 2, 3, 4, 5
NUMBERS = struct.Struct(f"<{DIMENSIONS}d")  # as 64 bits: exactly what .tolist() gives, so also what MIND would store
GREETING = struct.Struct("<32sI")           # fingerprint of the manifest, dimensions
LENGTHS = {                                 # fewest and most bytes per kind
    SETUP: (2, 64 * 1024),
    HELLO: (GREETING.size, GREETING.size),
    REQUEST: (1, 4 * MAX_CHARS),
    VECTOR: (NUMBERS.size, NUMBERS.size),
    FAILED: (1, 1),
}
LARGEST_ANSWER = HEADER.size + NUMBERS.size
BAD_CHECKPOINT, BAD_LIBRARIES, BAD_LOAD, BAD_TEXT = 1, 2, 3, 4
_MOST = 2 ** 63 - 1


class BadFrame(ValueError):
    """Not one of ours. Never says what was in it."""


def pack(kind: int, request: int, generation: int, payload: bytes) -> bytes:
    header = HEADER.pack(MAGIC, kind, request, generation, len(payload))
    unpack_header(header)                   # the same rules for writing as for reading
    return header + payload


def unpack_header(header: bytes) -> tuple:
    """(kind, request, generation, length). The length is checked before anybody
    makes room for it."""
    if len(header) != HEADER.size:
        raise BadFrame("header")
    magic, kind, request, generation, length = HEADER.unpack(header)
    if magic != MAGIC or kind not in LENGTHS or request > _MOST or generation > _MOST:
        raise BadFrame("header")
    fewest, most = LENGTHS[kind]
    if not fewest <= length <= most:
        raise BadFrame("length")
    return kind, request, generation, length


def pack_vector(values) -> bytes:
    if type(values) is not list or len(values) != DIMENSIONS or not all(type(v) is float for v in values):
        raise BadFrame("vector")
    _check_length(values)
    return NUMBERS.pack(*values)


def unpack_vector(payload: bytes) -> tuple:
    if len(payload) != NUMBERS.size:
        raise BadFrame("vector")
    values = NUMBERS.unpack(payload)
    _check_length(values)
    return values


def _check_length(values) -> None:
    """MIND asks for vectors of length 1. So all zeros, or anything made up without
    care, isn't one. This can't tell a wrong vector of length 1 from a right one."""
    if not all(map(math.isfinite, values)) or not abs(math.fsum(v * v for v in values) - 1.0) <= 1e-3:
        raise BadFrame("vector")


# ── What the checkpoint has to be ────────────────────────────────────────────

MODEL = "all-MiniLM-L6-v2"
LIBRARIES = ("sentence-transformers", "transformers", "tokenizers", "torch", "safetensors", "numpy")
NEEDED = {"modules.json", "config.json", "model.safetensors"}
MAX_FILES = 64
MAX_BYTES = 1024 ** 3
_HEX40, _HEX64 = re.compile(r"[0-9a-f]{40}"), re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.\-]*)*|\.gitattributes")
_VERSION = re.compile(r"[0-9A-Za-z.+!\-]{1,40}")


class BadManifest(ValueError):
    pass


def check_manifest(manifest) -> dict:
    """The manifest itself, or BadManifest. Every field has to be there and no others."""
    def need(right) -> None:
        if not right:
            raise BadManifest("the manifest of the checkpoint can't be used")

    need(type(manifest) is dict and set(manifest) == {"format", "model", "revision", "dimensions", "normalized", "libraries", "files"})
    need(type(manifest["format"]) is int and manifest["format"] == 1 and manifest["model"] == MODEL)
    need(type(manifest["dimensions"]) is int and manifest["dimensions"] == DIMENSIONS and manifest["normalized"] is True)
    need(type(manifest["revision"]) is str and _HEX40.fullmatch(manifest["revision"]))
    libraries, files = manifest["libraries"], manifest["files"]
    need(type(libraries) is dict and set(libraries) == set(LIBRARIES))
    need(all(type(v) is str and _VERSION.fullmatch(v) for v in libraries.values()))
    need(type(files) is dict and NEEDED <= set(files) and len(files) <= MAX_FILES)
    total = 0
    for name, about in files.items():
        need(type(name) is str and len(name) <= 200 and _NAME.fullmatch(name))
        need(type(about) is dict and set(about) == {"size", "sha256"})
        need(type(about["size"]) is int and about["size"] >= 0)
        need(type(about["sha256"]) is str and _HEX64.fullmatch(about["sha256"]))
        total += about["size"]
    need(total <= MAX_BYTES)
    return manifest


def fingerprint(manifest: dict) -> bytes:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).digest()


def files_below(root: Path) -> list:
    """Names of all files, with /. Raises OSError when a folder can't be read."""
    def stop(error):
        raise error

    names = []
    for folder, _, files in os.walk(root, onerror=stop):
        for name in files:
            names.append((Path(folder) / name).relative_to(root).as_posix())
            if len(names) > MAX_FILES:
                raise OSError("too many files")
    return sorted(names)


def file_print(path: Path) -> dict:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as file:
        while block := file.read(1024 * 1024):
            size += len(block)
            if size > MAX_BYTES:
                raise OSError("too large")
            digest.update(block)
    return {"size": size, "sha256": digest.hexdigest()}


def same_files(root: Path, manifest: dict) -> bool:
    """Exactly those files, with exactly that content. One more also counts as different."""
    if files_below(root) != sorted(manifest["files"]):
        return False
    return all(file_print(root / name) == about for name, about in manifest["files"].items())


def same_libraries(manifest: dict) -> bool:
    from importlib.metadata import version
    return all(version(name) == wanted for name, wanted in manifest["libraries"].items())


# ── The work ─────────────────────────────────────────────────────────────────

class _Failed(Exception):
    def __init__(self, code: int):
        self.code = code


def prepare(root: str, manifest: dict):
    """The function that embeds, once everything is known to be right."""
    try:
        place = Path(root)
        right = place.is_absolute() and place.name == manifest["revision"] and same_files(place, manifest)
    except OSError:
        right = False
    if not right:
        raise _Failed(BAD_CHECKPOINT)
    try:
        right = same_libraries(manifest)
    except Exception:
        right = False
    if not right:
        raise _Failed(BAD_LIBRARIES)
    try:
        return _load(place)
    except Exception:
        raise _Failed(BAD_LOAD) from None


def _load(place: Path):
    import torch
    torch.set_num_threads(THREADS)
    from sentence_transformers import SentenceTransformer
    # From the folder itself, so there is no name to look up anywhere.
    model = SentenceTransformer(str(place), device="cpu", local_files_only=True, trust_remote_code=False,
                                model_kwargs={"use_safetensors": True})
    if model.get_sentence_embedding_dimension() != DIMENSIONS:
        raise ValueError("another size")
    # The same question as in MIND's embed(). Without a progress bar, which changes nothing else.
    return lambda text: model.encode(text, normalize_embeddings=True, show_progress_bar=False).tolist()


def _read_exactly(source, size: int, may_end: bool = False):
    data = bytearray()
    while len(data) < size:
        block = source.read(size - len(data))
        if not block:
            if may_end and not data:
                return None
            raise BadFrame("cut off")
        data += block
    return bytes(data)


def read_frame(source):
    """(kind, request, generation, payload), or None when the other side is done."""
    header = _read_exactly(source, HEADER.size, may_end=True)
    if header is None:
        return None
    kind, request, generation, length = unpack_header(header)
    return kind, request, generation, _read_exactly(source, length)


def _send(target, frame: bytes) -> None:
    rest = memoryview(frame)
    while rest:
        rest = rest[target.write(rest):]


def serve(source, target, prepare=prepare) -> int:
    """Until the input is closed. The number is the exit code."""
    try:
        first = read_frame(source)
        if first is None:
            return 0
        if first[0] != SETUP:
            return 3
        setup = json.loads(first[3].decode("utf-8"))
        if type(setup) is not dict or set(setup) != {"root", "manifest"} or type(setup["root"]) is not str:
            return 3
        manifest = check_manifest(setup["manifest"])
        try:
            embed = prepare(setup["root"], manifest)
        except _Failed as e:
            _send(target, pack(FAILED, 0, 0, bytes([e.code])))
            return 2
        _send(target, pack(HELLO, 0, 0, GREETING.pack(fingerprint(manifest), DIMENSIONS)))
        last = 0
        while (frame := read_frame(source)) is not None:
            kind, request, generation, payload = frame
            if kind != REQUEST or request <= last:
                return 3
            last = request
            text = payload.decode("utf-8")
            if len(text) > MAX_CHARS:
                return 3
            try:
                answer = pack_vector(embed(text))
            except Exception:
                _send(target, pack(FAILED, request, generation, bytes([BAD_TEXT])))
                return 2
            _send(target, pack(VECTOR, request, generation, answer))
        return 0
    except (ValueError, RecursionError):    # also BadFrame, BadManifest, JSON and UTF-8
        return 3
    except OSError:                         # the other side is gone
        return 4


class Refused(PermissionError):
    """An OSError, so that a library that only tries something goes on without it."""


def _refuse(event: str, args) -> None:
    """A second lock on the same door: the folder is local and offline is set, but a
    library could still try. This stops Python code, not a library written in C."""
    if (event.startswith("socket.") and event != "socket.__new__" or event.startswith(("subprocess.", "sqlite3.connect", "os.exec", "os.spawn"))
            or event in {"os.system", "os.startfile", "_winapi.CreateProcess", "webbrowser.open"}):
        raise Refused("not in this process")


def main() -> int:
    # Take the two pipes, and give whatever a library prints another place: one
    # stray line in between would make a frame unreadable.
    source, target = os.dup(0), os.dup(1)
    nothing = os.open(os.devnull, os.O_RDWR)
    for number in (0, 1, 2):
        os.dup2(nothing, number)
    if sys.platform == "win32":
        import msvcrt
        msvcrt.setmode(source, os.O_BINARY)
        msvcrt.setmode(target, os.O_BINARY)
    sys.addaudithook(_refuse)
    with os.fdopen(source, "rb", buffering=0) as incoming, os.fdopen(target, "wb", buffering=0) as outgoing:
        return serve(incoming, outgoing)


if __name__ == "__main__":
    code = main()
    os._exit(code)                          # no slow goodbye from the libraries
