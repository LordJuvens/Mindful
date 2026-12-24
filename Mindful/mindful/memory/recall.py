"""
recall.py: MIND's search, with the same answer in less time.

MIND's retrieve() turns every stored vector from JSON text into Python numbers at
every question, multiplies in Python, and fetches every memory separately. This
one reads everything in one question, and keeps the vectors as compact numbers.
What comes out is the same: which memories, their order, their scores, what is
noted as used, and MIND's log. See "Searching" in docs/architecture.md.

How it can be fast and exact at once:

    1  Read number, type, source, time and vector text of all ACTIVE memories.
    2  A vector whose text is known already isn't decoded again. It is known by a
       hash of the text that is in the database now, never by the memory's number.
       So a changed vector or another database can't give an old one.
    3  Compare all of them at once, roughly (32 bits), with a strict limit on how
       far off that can be. Whatever could still belong to the best is then
       calculated by MIND's own function from the text itself.
    4  In one write transaction: look whether anything was written meanwhile, fetch
       the best whole, and note their use with MIND's own functions. If something
       was written, search again. The last of TRIES times nobody else can write
       from the start, so that one is always right.

One difference on purpose: a vector that can't be right (unreadable, another
length, not a number, infinite) is left out. In MIND the first two make every
search fail, and the others count as a perfect match.

It leans on how MIND works inside, so only on the exact files it was written for
(_KNOWN). With another version MIND's own retrieve() does the work. An error of
the database itself is passed on, as MIND would.

Only vectors stay in memory, no texts, and at most KEEP_BYTES of them. The rest is
compared in blocks, so one search never holds more than twice that and one block.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import threading
from contextlib import closing
from pathlib import Path

TRIES = 3
KEEP_BYTES = 16 * 1024 * 1024       # about 10,900 vectors of 384 numbers; the rest is decoded every time
BLOCK = 1024                        # vectors at once, of those that are not kept
LARGEST = 1e15                      # in a real vector no number is above 1; this keeps every sum within 32 bits

# SHA-256 of the files of MIND that this was compared with. After a change in one
# of them: compare the search again (tests/test_recall.py), then put the new one here.
_KNOWN = {
    "mind.retrieval.retriever": "587049e329e79abceb4dda45a1c1a7b261e47ac9c7bdf9fc064fea29cde1fae5",
    "mind.retrieval.embedder": "95be31ae4a3dcd2cd839a8a92caf9376c6775c0d17b0ea552591be907cac9334",
    "mind.core.schema": "913802261345ac82d4599f8d608a15b9e7e40efccba108264e32d4745b3e3706",
}

_FROM = "FROM memory_embeddings me JOIN memories m ON me.memory_id = m.id WHERE m.status = 'ACTIVE'"
# The cast only leaves out turning the text into a Python string first.
_ACTIVE = "SELECT m.id, m.type, m.source, m.created_at, CAST(me.embedding AS BLOB) " + _FROM
_ONE = _ACTIVE + " AND m.id = ?"


class Unsupported(Exception):
    """Leave this one to MIND."""


class _Kept:
    """The vectors of the last search. Never changed, only replaced as a whole, so
    two searches at the same time can both use it."""

    def __init__(self, prints: list, matrix):
        self.prints, self.matrix = prints, matrix
        self.where = {p: n for n, p in enumerate(prints)}


_lock = threading.Lock()
_kept: _Kept | None = None
_forgotten = 0                      # how often forget() was called
_checked: tuple = (None, "")        # MIND's module, and why it can't be used ("" when it can)
_said: set = set()


def forget() -> None:
    """Let go of all vectors, because something was erased. A search that is still
    running won't keep its own either."""
    global _kept, _forgotten
    with _lock:
        _kept, _forgotten = None, _forgotten + 1


def _say(what: str) -> None:
    """Once. Never anything from a memory."""
    if what not in _said:
        _said.add(what)
        print(f"[recall] {what}")


def retrieve(db_path: str, query: str, top_k: int = 5, query_type: str = "GENERAL") -> list[dict]:
    """MIND's retrieve() with check_conflicts=False."""
    retriever = importlib.import_module("mind.retrieval.retriever")
    try:
        return _retrieve(retriever, db_path, query, top_k, query_type)
    except Unsupported as e:
        _say(f"MIND searches by itself, which is slower: {e}")
    return retriever.retrieve(db_path, query, top_k=top_k, query_type=query_type, check_conflicts=False)


def _check_version(retriever) -> None:
    global _checked
    if _checked[0] is not retriever:
        why = ""
        try:
            for name, known in _KNOWN.items():
                module = retriever if name == "mind.retrieval.retriever" else importlib.import_module(name)
                # Git may check identical Python source out with CRLF on Windows.
                source = Path(module.__file__).read_bytes().replace(b"\r\n", b"\n")
                if hashlib.sha256(source).hexdigest() != known:
                    why = f"{name} is another version"
                    break
        except (ImportError, AttributeError, TypeError, OSError):
            why = "MIND's files can't be checked"
        _checked = (retriever, why)
    if _checked[1]:
        raise Unsupported(_checked[1])


def _file(path: str):
    """Tells the file from another one that took its place. None: can't be told."""
    try:
        found = os.stat(path)
        return found.st_dev, found.st_ino
    except OSError:
        return None


def _retrieve(retriever, db_path: str, query: str, top_k: int, query_type: str) -> list[dict]:
    _check_version(retriever)
    try:
        import numpy as np
    except ImportError:
        raise Unsupported("numpy is missing") from None
    if type(top_k) is not int or top_k < 1:
        raise Unsupported("an unusual number of results")
    if query_type not in retriever.QUERY_TYPES:
        query_type = "GENERAL"

    question = retriever.embed(query)
    asked = _numbers(np, question)
    if asked is None:
        raise ValueError("the question's vector can't be used")

    def same_file() -> bool:
        if _file(db_path) == file:
            return True
        forget()                            # those vectors came from a database that is no longer there
        return False

    for left in reversed(range(TRIES)):
        file = _file(db_path)
        if file is None:
            continue                        # not opened either: that would make an empty one if it is missing
        with closing(retriever.get_connection(db_path)) as conn:        # closing also takes back what wasn't finished
            # One moment for the whole comparison. The last time it is the write
            # transaction itself. Before that it is ended first: a transaction
            # that has read can't always go on to write.
            conn.execute("BEGIN" if left else "BEGIN IMMEDIATE")
            rows, low, high = _read(np, conn, asked)
            version = _version(conn)
            if not same_file():
                continue
            if not rows:
                return []
            best = _best(np, conn, retriever, rows, low, high, question, query_type, top_k)
            if left:
                conn.rollback()
            found = _take(conn, retriever, best, query_type, top_k, lambda: _version(conn) == version and same_file())
        if found is not None:
            return found
    forget()
    # Not an empty list: that would look as if there is nothing.
    raise OSError("the database is missing, can't be told from another, or keeps being replaced")


def _version(conn) -> int:
    """Differs as soon as another connection has written something, whatever it is.
    Only to be compared within one connection."""
    return conn.execute("PRAGMA data_version").fetchone()[0]


# ── Reading, and comparing roughly ───────────────────────────────────────────

def _print(text) -> bytes:
    return hashlib.blake2b(text, digest_size=16).digest()


def _numbers(np, values):
    """As 64-bit numbers, or None when it is no usable vector."""
    if type(values) is not list or not values or not set(map(type, values)) <= {float, int}:
        return None
    try:
        found = np.array(values, dtype=np.float64)
    except OverflowError:               # a whole number too large for a float
        return None
    return found if np.abs(found).max() <= LARGEST else None        # also refuses NaN


def _decode(np, text: bytes, size: int):
    """As 32-bit numbers, or None when it is no usable vector."""
    try:
        found = _numbers(np, json.loads(text))
    except (ValueError, RecursionError):
        return None
    return found.astype(np.float32) if found is not None and len(found) == size else None


def _limits(np, matrix, asked) -> tuple:
    """(lowest, highest possible similarity) of each vector, cut off as MIND does.

    The rough one is off by at most `margin`: rounding each number to 32 bits, and
    at most one rounding for each step of the sum, in whatever order numpy does
    those. Counted double, and a little extra for numbers close to 0."""
    length = math.sqrt(float(asked @ asked))
    rough = (matrix @ asked.astype(np.float32)).astype(np.float64)
    lengths = np.sqrt(np.einsum("ij,ij->i", matrix, matrix).astype(np.float64)) * length
    margin = 2 * (len(asked) + 4) * 2.0 ** -24 * lengths + 1e-20 * (1 + length)
    return np.clip(rough - margin, 0.0, 1.0), np.clip(rough + margin, 0.0, 1.0)


def _read(np, conn, asked) -> tuple:
    """([(number, (type, source, time, hash of the vector text))], lowest, highest)

    As long as the texts are the ones of the last search, in the same order,
    nothing is copied. From the first difference on, a new matrix is filled."""
    global _kept
    size = len(asked)
    room = max(1, KEEP_BYTES // (4 * size))
    with _lock:
        old, began = _kept, _forgotten
    if old is not None and old.matrix.shape[1] != size:
        old = None
    known, before = (old.where, old.prints) if old else ({}, [])
    total = conn.execute("SELECT COUNT(*) " + _FROM).fetchone()[0]

    rows, prints, limits = [], [], []
    new, block, filled, wrong = None, None, 0, False
    for number, kind, source, stamp, text in conn.execute(_ACTIVE):
        mark, n = _print(text), len(rows)
        if not (new is None and n < min(room, len(before)) and before[n] == mark):
            vector = old.matrix[known[mark]] if mark in known else _decode(np, text, size)
            if vector is None:
                wrong = True
                continue
            if n < room:
                if new is None:
                    new = np.empty((min(total, room), size), dtype=np.float32)
                    if n:
                        new[:n] = old.matrix[:n]
                new[n] = vector
            else:
                if block is None:
                    block = np.empty((BLOCK, size), dtype=np.float32)
                block[filled] = vector
                filled += 1
                if filled == BLOCK:
                    limits.append(_limits(np, block, asked))
                    filled = 0
        rows.append((number, (kind, source, stamp, mark)))
        if n < room:
            prints.append(mark)
    if filled:
        limits.append(_limits(np, block[:filled], asked))
    if not rows:
        with _lock:
            if _forgotten == began:
                _kept = None                            # nothing left that they could belong to
    if wrong:
        if not rows:
            raise ValueError("none of the stored vectors can be used")
        _say("some stored vectors can't be used; those memories are not found by meaning")
    if not rows:
        return [], None, None

    if new is None:                                     # only when the old one holds all of it
        matrix = old.matrix
        if len(matrix) > len(prints):
            matrix = matrix[:len(prints)].copy()        # not a view: that would hold on to the whole
    else:
        matrix = new
        if len(matrix) > len(prints):                   # some were left out
            matrix.resize((len(prints), size), refcheck=False)
    if old is None or matrix is not old.matrix:
        keep = _Kept(prints, matrix)
        with _lock:
            if _forgotten == began:
                _kept = keep
    limits.insert(0, _limits(np, matrix, asked))
    return rows, np.concatenate([low for low, _ in limits]), np.concatenate([high for _, high in limits])


# ── Comparing exactly ────────────────────────────────────────────────────────

def _best(np, conn, retriever, rows: list, low, high, question: list, query_type: str, top_k: int) -> list:
    """[(score, number, what it was)], best first, exactly as MIND would choose them.

    A memory whose highest possible score is below the lowest possible score of
    top_k others can't be one of the best."""
    def weigh(score, about):
        return retriever._apply_weight(score, {"type": about[0], "source": about[1]}, query_type)

    weights = {kind: weigh(1.0, kind) for kind in {about[:2] for _, about in rows}}
    weight = np.array([weights[about[:2]] for _, about in rows])
    low, high = low * weight, high * weight
    enough = np.partition(low, len(rows) - top_k)[len(rows) - top_k] if len(rows) > top_k else 0.0

    exact: dict = {}                        # the same text gives the same score
    scored = []
    for n in np.flatnonzero(high >= enough).tolist():
        number, about = rows[n]
        if low[n] == high[n]:               # certainly past one of the ends, where MIND cuts it off
            raw = 1.0 if low[n] > 0 else 0.0
        else:
            if about[3] not in exact:
                exact[about[3]] = retriever.cosine_similarity(question, json.loads(conn.execute(_ONE, (number,)).fetchone()[4]))
            raw = exact[about[3]]
        scored.append((weigh(raw, about), number, about))
    # MIND leaves equal scores in the order the database gives them: by number.
    scored.sort(key=lambda s: (-s[0], s[1]))
    return scored[:top_k]


# ── Fetching, and noting the use ─────────────────────────────────────────────

def _take(conn, retriever, best: list, query_type: str, top_k: int, unchanged):
    """The whole rows, as the second half of MIND's retrieve() does it. None, and
    nothing noted, when something changed since they were compared. unchanged():
    is it the same file, and did nobody else write to it? Any write counts: also
    one to a memory that wasn't among the best can make it the best."""
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")     # nobody erases or archives from here on
        if not unchanged():
            return None
        for _, number, about in best:           # a second lock on the same door
            row = conn.execute(_ONE, (number,)).fetchone()
            if row is None or (row[1], row[2], row[3], _print(row[4])) != about:
                return None

        results: list[dict] = []
        for score, number, _ in best:
            row = retriever._get_memory_row(conn, number)
            row["_score"] = score
            results.append(row)
            retriever._update_access(conn, number)
            retriever._log_retrieval(conn, number, f"query_type={query_type} score={score:.4f}")

        # Linked memories come along for their link, so whether their own vector
        # can be used doesn't matter. As with MIND, they only have to be in use.
        first = best[0][1]
        for hop in retriever._get_one_hop_associations(conn, first, {number for _, number, _ in best}):
            row = retriever._get_memory_row(conn, hop)
            row["_score"], row["_via_association"] = 0.0, True
            results.append(row)
            retriever._update_access(conn, hop)
            retriever._log_retrieval(conn, hop, f"association_hop from {first}")
            if len(results) >= top_k + 3:
                break
        return results
