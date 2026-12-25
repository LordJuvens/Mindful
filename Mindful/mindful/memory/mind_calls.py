"""
mind_calls.py: MIND's own model calls, under Mindful's rules.

MIND asks the model directly while it reflects, so it would not notice a game.
Here its calls are sent through `llm_post`, which refuses background work while
the GPU is busy, unloads the model soon after, and counts what each call costs.

MIND's files are not changed. Four names inside MIND are replaced while Mindful
runs. Four more are wrapped only for the duration of a Mindful reflection
(_owner_evidence): the two extraction functions, to accept only the owner's own
episodic evidence, and _build_clusters and load_embedding, to keep the owner's
words out of summaries and to stop in between. See tests/test_mind_calls.py for
the contract and restoration checks.

Two moments decide whether a reflection may store what it made of memories the
owner just changed: when the model answers (memory_reflection), and when MIND
writes it down (_Writes).
"""

from __future__ import annotations

import re
import threading
import time
from contextlib import contextmanager
from functools import wraps
from types import SimpleNamespace

from mindful.core import gpu
from mindful.core.gpu import LLMDeferred, llm_post, wait_for_own_load
from mindful.memory import corrections

LOOK_EVERY = 5.0            # seconds between two looks for a game while MIND compares memories

_running = threading.Lock()
_cut_short = False          # no more model calls in this run, whatever the reason
_stopped = False            # and nothing more is written, because memories changed
_failed = False             # it was cut short by an error, not by a game or the owner
_may_write = lambda: True   # noqa: E731  see reflecting()
_same_store = None          # the same


def nothing() -> None:
    pass


answered = nothing          # called after each usable answer, with no lock held: embedding_service.py
_prepare = nothing          # the same, only during a reflection: see reflecting()


def memory_reflection(url: str, json: dict, **kwargs):
    """Stands in for requests.post inside MIND. Its name is the purpose shown in
    the usage list. After one failure the rest of the run is refused at once:
    MIND would otherwise carry on, waiting two minutes for every further call."""
    global _cut_short
    if _cut_short:
        raise LLMDeferred("this reflection was already cut short")
    try:
        # A reflection makes one call right after the other. A few seconds in
        # between are needed to see a game that started meanwhile.
        wait_for_own_load(was_cut_short)
        if _cut_short:
            raise LLMDeferred("stopped before the next call")
        response = llm_post(url, json=json, **kwargs)
        response.raise_for_status()
        # MIND takes an answer it can't read for "nothing found". Then the reflection
        # would count as complete, and its memories as looked at.
        answer = response.json()
        text = answer.get("response") if isinstance(answer, dict) and "error" not in answer else None
        if not isinstance(text, str) or not text.strip():
            raise ValueError("no usable answer from the model")
    except LLMDeferred:
        _cut_short = True
        raise
    except Exception:
        _fail()
        raise
    if not _cut_short:
        answered()              # can take a while, so before looking at the owner
        try:
            _prepare()
        except Exception:
            _fail()             # the write that follows can't be done, so the rest is refused
            raise
    if _cut_short:
        # The owner corrected or erased something while the model was busy with
        # the old memories. What it made of them must not be stored.
        raise LLMDeferred("the memories changed meanwhile")
    return response


def stop() -> None:
    """Let a running reflection store nothing more. Whoever changes memories calls
    this while holding Corrections.changing, or waits with no_reflection(): then a
    write is either finished before the change, or refused. Without a reflection
    running this does nothing."""
    global _cut_short, _stopped
    _cut_short = _stopped = True


def _fail() -> None:
    global _cut_short, _failed
    _cut_short = _failed = True


class _Writes:
    """MIND's database connection while it reflects. MIND writes in a block `with
    conn:`, with only database work and the embedding inside. Such a block waits
    for a change by the owner, and is refused when there was one."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        self._changing = corrections.get().changing
        self._changing.acquire()
        try:
            if not _stopped and not _may_write():
                stop()                  # and then the run doesn't count as complete either
            if _stopped:
                raise LLMDeferred("the memories changed meanwhile")
            self._conn.__enter__()
            if _same_store is not None:
                self._look_at_the_store()
        except BaseException as e:
            if not isinstance(e, LLMDeferred):
                _fail()
            self._changing.release()
            raise
        return self

    def _look_at_the_store(self):
        """Whether this still is the database that was read. In the transaction that
        writes, so another one can't be put in its place through SQLite after this."""
        c = self._conn
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        try:
            # Getting the transaction can take seconds, and an erasure doesn't wait for
            # Corrections.changing before it calls stop(). So look at that again.
            if _stopped:
                raise LLMDeferred("the memories changed meanwhile")
            if not _same_store(c):
                stop()
                raise LLMDeferred("another database took its place")
        except BaseException:
            c.rollback()
            raise

    def __exit__(self, *error):
        try:
            if error[0] is not None:
                _fail()                 # MIND goes on after some of these, as if it was stored
            return self._conn.__exit__(*error)      # commits, or takes everything back
        except Exception:
            _fail()
            raise
        finally:
            self._changing.release()


def _get_connection(path: str) -> _Writes:
    from mind.core.schema import get_connection
    return _Writes(get_connection(path))


def install() -> None:
    from mind.core import local_model
    from mind.memory import reflect, suggestions
    local_model.requests = SimpleNamespace(post=memory_reflection)
    reflect.get_connection = _get_connection
    # Focus suggestions cost a model call and end up, with quotes from memories,
    # in a text file that only MIND's own command line reads.
    reflect._suggest_focus = lambda *args, **kwargs: None
    suggestions.append_suggestion = lambda *args, **kwargs: None


# MIND's recent episodic window includes both sides of a conversation and
# private thoughts. Exclude unknown or explicitly non-owner speaker labels even
# if a malformed legacy row incorrectly claims USER_STATED provenance.
_NON_OWNER_TAG = re.compile(
    r"^\s*(?:\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?\s+)?"
    r"\[(?:companion|inner|self-noted|belief|pattern)\]", re.IGNORECASE
)


def _owner_episodic(memories: list) -> list:
    """Only direct owner-stated episodic rows qualify as new owner evidence.

    Keep original order, text and metadata; do not infer missing source,
    broaden MIND's candidate window, or change any underlying row.
    """
    if not isinstance(memories, (list, tuple)):
        return []
    accepted = []
    for row in memories:
        if not isinstance(row, dict) or row.get("source") != "USER_STATED" or row.get("type") != "EPISODIC":
            continue
        if row.get("status", "ACTIVE") != "ACTIVE":
            continue
        text = row.get("content")
        if isinstance(text, str) and text.strip() and not _NON_OWNER_TAG.match(text):
            accepted.append(row)
    return accepted


# What the companion saw or thought of by itself. Only this may disappear into a
# summary. A text the owner fed (DOCUMENT_FED, DOC_EXTRACTED) can be their own.
_MAY_BE_SUMMARISED = frozenset({"SYSTEM_INFERRED", "VISUAL_OBSERVATION", "SELF_NOTED"})
_OWNER_TAG = re.compile(r"\[\s*(?:user|owner)\s*\]", re.IGNORECASE)


def _may_be_summarised(row) -> bool:
    """In doubt no: the other way round from _owner_episodic. There a doubtful row is
    no evidence, here it stays as it is. An owner label anywhere in the text counts,
    whatever source the row claims."""
    if not isinstance(row, dict) or row.get("type") != "SEMANTIC" or row.get("status", "ACTIVE") != "ACTIVE":
        return False
    source, text = row.get("source"), row.get("content")
    return (isinstance(source, str) and source in _MAY_BE_SUMMARISED
            and isinstance(text, str) and bool(text.strip()) and not _OWNER_TAG.search(text))


def _go_on_or_stop():
    """A function to call between small steps of MIND's own work on the processor,
    which makes no model call that could be refused. It raises LLMDeferred when the
    run was cut short, or when a game started; it looks for that now and then."""
    looked = time.monotonic()

    def check() -> None:
        global _cut_short
        nonlocal looked
        if not _cut_short and time.monotonic() - looked >= LOOK_EVERY:
            if gpu.gaming():
                _cut_short = True
            looked = time.monotonic()           # after it: a look can take seconds itself
        if _cut_short:
            raise LLMDeferred("stopped while comparing memories")

    return check


@contextmanager
def _owner_evidence():
    """Scope extraction adapters to our reflection lock, then restore MIND.

    Existing belief/pattern lists are passed unchanged for their original
    duplicate-avoidance purpose, not put into the new evidence list. The
    original extractors' thresholds, prompts, model guards and write paths
    remain intact.

    What may not be summarised is left out before MIND groups memories, not kept
    from being archived afterwards: a summary would then hold the owner's words
    without the line in MIND's log by which erasing finds it (summaries_of).
    """
    from mind.memory import reflect

    # All of them first. If MIND lacks one, nothing has been replaced or read yet.
    original_beliefs = reflect.extract_beliefs
    original_patterns = reflect.extract_patterns
    original_clusters = reflect._build_clusters
    original_load = reflect.load_embedding
    original_compare = reflect.cosine_similarity
    check = _go_on_or_stop()

    @wraps(original_load)
    def load_embedding(*args, **kwargs):
        check()
        return original_load(*args, **kwargs)

    @wraps(original_compare)
    def compare(*args, **kwargs):
        check()
        return original_compare(*args, **kwargs)

    @wraps(original_clusters)
    def build_clusters(memories: list[dict]) -> list[list[dict]]:
        check()
        # Only here: MIND compares beliefs with the same function.
        reflect.cosine_similarity = compare
        try:
            return original_clusters([m for m in memories if _may_be_summarised(m)])
        finally:
            reflect.cosine_similarity = original_compare

    @wraps(original_beliefs)
    def extract_beliefs(memories: list, existing_beliefs: list) -> list:
        return original_beliefs(_owner_episodic(memories), existing_beliefs)

    @wraps(original_patterns)
    def extract_patterns(episodic_memories: list, existing_patterns: list) -> list:
        return original_patterns(_owner_episodic(episodic_memories), existing_patterns)

    try:
        reflect.extract_beliefs = extract_beliefs
        reflect.extract_patterns = extract_patterns
        reflect._build_clusters = build_clusters
        reflect.load_embedding = load_embedding
        yield
    finally:
        reflect.extract_beliefs = original_beliefs
        reflect.extract_patterns = original_patterns
        reflect._build_clusters = original_clusters
        reflect.load_embedding = original_load


@contextmanager
def reflecting(may_write=lambda: True, same_store=None, prepare=nothing):
    """Around a whole reflection, from choosing the memories to the last write.
    Afterwards `was_cut_short` tells whether it got to the end. The first refused
    write can end it with LLMDeferred.

    may_write: asked before each write, while holding Corrections.changing. For
    what another process did, or a journal that can't be read any more.

    same_store: asked after that, with the connection that is about to write and
    already holds the write transaction: whether it is the database that was read.
    It may only read, and only with that connection.

    prepare: called after each usable answer, with no lock held, for what would take
    too long inside the write that follows. When it raises, the reflection has failed."""
    global _cut_short, _stopped, _failed, _may_write, _same_store, _prepare
    with _running:
        install()
        _cut_short = _stopped = _failed = False
        _may_write, _same_store, _prepare = may_write, same_store, prepare
        try:
            with _owner_evidence():
                yield
        finally:
            _prepare = nothing


def was_cut_short() -> bool:
    return _cut_short


def failed() -> bool:
    """Whether that was an error, which may well come back the next time."""
    return _failed


@contextmanager
def no_reflection(timeout: float = 130):
    """Stop a running reflection, wait for it to end, and keep the next one out.
    The wait is at most one model call. Raises TimeoutError."""
    stop()
    if not _running.acquire(timeout=timeout):
        raise TimeoutError("the reflection did not stop")
    try:
        yield
    finally:
        _running.release()
