"""
mind_calls.py: MIND's own model calls, under Mindful's rules.

MIND asks the model directly while it reflects, so it would not notice a game.
Here its calls are sent through `llm_post`, which refuses background work while
the GPU is busy, unloads the model soon after, and counts what each call costs.

MIND's files are not changed. Four names inside MIND are replaced while Mindful
runs. Its two extraction functions are wrapped only for the duration of a
Mindful reflection to accept the owner's own episodic evidence; see
tests/test_mind_calls.py for the contract and restoration checks.

Two moments decide whether a reflection may store what it made of memories the
owner just changed: when the model answers (memory_reflection), and when MIND
writes it down (_Writes).
"""

from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from functools import wraps
from types import SimpleNamespace

from mindful.core.gpu import LLMDeferred, llm_post, wait_for_own_load
from mindful.memory import corrections

_running = threading.Lock()
_cut_short = False          # no more model calls in this run, whatever the reason
_stopped = False            # and nothing more is written, because memories changed
_failed = False             # it was cut short by an error, not by a game or the owner
_may_write = lambda: True   # noqa: E731  see reflecting()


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
        except BaseException as e:
            if not isinstance(e, LLMDeferred):
                _fail()
            self._changing.release()
            raise
        return self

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


@contextmanager
def _owner_evidence():
    """Scope extraction adapters to our reflection lock, then restore MIND.

    Existing belief/pattern lists are passed unchanged for their original
    duplicate-avoidance purpose, not put into the new evidence list. The
    original extractors' thresholds, prompts, model guards and write paths
    remain intact.
    """
    from mind.memory import reflect

    original_beliefs = reflect.extract_beliefs
    original_patterns = reflect.extract_patterns

    @wraps(original_beliefs)
    def extract_beliefs(memories: list, existing_beliefs: list) -> list:
        return original_beliefs(_owner_episodic(memories), existing_beliefs)

    @wraps(original_patterns)
    def extract_patterns(episodic_memories: list, existing_patterns: list) -> list:
        return original_patterns(_owner_episodic(episodic_memories), existing_patterns)

    try:
        reflect.extract_beliefs = extract_beliefs
        reflect.extract_patterns = extract_patterns
        yield
    finally:
        reflect.extract_beliefs = original_beliefs
        reflect.extract_patterns = original_patterns


@contextmanager
def reflecting(may_write=lambda: True):
    """Around a whole reflection, from choosing the memories to the last write.
    Afterwards `was_cut_short` tells whether it got to the end. The first refused
    write can end it with LLMDeferred.

    may_write: asked before each write, while holding Corrections.changing. For
    what another process did, or a journal that can't be read any more."""
    global _cut_short, _stopped, _failed, _may_write
    with _running:
        install()
        _cut_short = _stopped = _failed = False
        _may_write = may_write
        with _owner_evidence():
            yield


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
