"""Keeps the one progression.State of this companion in Mindful's own database.

One row, companion_progression. It is read strictly: a table of another shape, an
unknown version, a value the policy refuses, or a row of another companion raises
Unavailable. Such a row is left as it is, never repaired and never replaced.
The callers hold the transaction, so a change is either complete or not there.

Nothing here decides anything about progress; that is mindful/core/progression.py.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timezone

from mindful.core import growth, progression

TABLE = "companion_progression"
# "companion" repeats companion_state.created_at, so that the row can't pass for that of a later egg.
COLUMNS = ("id", "version", "companion", "generation", "origin", "last_day", "legacy_index",
           "meaningful_days", "day_bits", "category_days", "chapter", "eligible")
_CREATE = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    version         INTEGER NOT NULL,
    companion       TEXT    NOT NULL,
    generation      TEXT    NOT NULL,
    origin          TEXT    NOT NULL,
    last_day        TEXT    NOT NULL,
    legacy_index    INTEGER NOT NULL,
    meaningful_days INTEGER NOT NULL,
    day_bits        INTEGER NOT NULL,
    category_days   TEXT    NOT NULL,
    chapter         TEXT,
    eligible        TEXT    NOT NULL
)
"""
_LONGEST = 200      # characters in one stored list; the real ones are shorter


class Unavailable(Exception):
    """The stored progression can't be trusted or read. Grant nothing, change nothing."""


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


@contextmanager
def transaction(conn: sqlite3.Connection):
    """Takes the write lock before the first read, also against another process."""
    conn.isolation_level = None             # or sqlite3 would leave CREATE TABLE and the reads out of it
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _companion(conn) -> tuple[str, int]:
    """(when this companion began, its present stage index)"""
    row = conn.execute("SELECT created_at, xp_total FROM companion_state WHERE id=1").fetchone()
    if row is None or type(row[0]) is not str or not row[0]:
        raise Unavailable("no companion")
    try:
        return row[0], growth.stage_for_xp(row[1]).index
    except (TypeError, ValueError, OverflowError):
        raise Unavailable("unreadable lifetime XP") from None


def _check_shape(conn) -> None:
    """The same columns, types, NOT NULL and primary key as in _CREATE."""
    numbers = {"id", "version", "legacy_index", "meaningful_days", "day_bits"}
    wanted = [(name, "INTEGER" if name in numbers else "TEXT", int(name not in ("id", "chapter")), int(name == "id"))
              for name in COLUMNS]
    found = [(r[1], r[2], r[3], r[5]) for r in conn.execute(f"PRAGMA table_info({TABLE})")]
    if found != wanted:
        raise Unavailable("no progression table" if not found else "another table shape")


def _date(text) -> date:
    value = date.fromisoformat(text)
    if value.isoformat() != text:
        raise ValueError("not a plain date")
    return value


def _list(text) -> tuple:
    if type(text) is not str or len(text) > _LONGEST:
        raise ValueError("not a short list")
    value = json.loads(text)
    if type(value) is not list or _text(value) != text:
        raise ValueError("not as it was written")
    return tuple(value)


def _text(values) -> str:
    return json.dumps(list(values), separators=(",", ":"))


def _stored(conn, companion: str) -> progression.State | None:
    """The row exactly as written, or None when there is none."""
    _check_shape(conn)
    rows = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM {TABLE} LIMIT 2").fetchall()
    if not rows:
        return None
    r = dict(zip(COLUMNS, tuple(rows[0])))
    if len(rows) > 1 or r["id"] != 1:       # possible in a table without our CHECK
        raise Unavailable("not the one progression row")
    if r["companion"] != companion:
        raise Unavailable("the progression of another companion")
    try:
        return progression.State(
            generation=r["generation"], origin=_date(r["origin"]), last_day=_date(r["last_day"]),
            legacy_index=r["legacy_index"], meaningful_days=r["meaningful_days"], day_bits=r["day_bits"],
            category_days=_list(r["category_days"]), chapter=r["chapter"], eligible=_list(r["eligible"]),
            version=r["version"])
    except (TypeError, ValueError, RecursionError):
        raise Unavailable("invalid progression row") from None


def _save(conn, companion: str, state: progression.State) -> None:
    conn.execute(
        f"INSERT OR REPLACE INTO {TABLE} ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
        (1, state.version, companion, state.generation, state.origin.isoformat(), state.last_day.isoformat(),
         state.legacy_index, state.meaningful_days, state.day_bits, _text(state.category_days), state.chapter,
         _text(state.eligible)))


def load(conn) -> progression.State:
    """The state, with the stage reached since. Writes nothing."""
    companion, stage = _companion(conn)
    state = _stored(conn, companion)
    if state is None:
        raise Unavailable("no progression row")
    return progression.keep_legacy_stage(state, stage)


def _born(companion: str, today: date) -> date | None:
    """The UTC day in created_at, if it can be one."""
    try:
        at = datetime.fromisoformat(companion)
        day = (at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at.astimezone(timezone.utc)).date()
    except (ValueError, OverflowError):
        return None
    return day if day <= today else None


def ensure(conn) -> None:
    """At start, inside a transaction. A save without a row gets an empty one: its
    age and stage are known, what happened before is not, so nothing is earned."""
    companion, stage = _companion(conn)
    conn.execute(_CREATE)
    state = _stored(conn, companion)
    if state is None:
        today = utc_today()
        _save(conn, companion, progression.migrate(uuid.uuid4().hex, stage, today, origin=_born(companion, today)))
        return
    kept = progression.keep_legacy_stage(state, stage)
    if kept != state:
        _save(conn, companion, kept)


def record(conn, completion: progression.Completion) -> progression.Transition:
    """Inside a transaction: apply one completion to what is stored now."""
    companion, _ = _companion(conn)
    result = progression.apply(load(conn), completion, today=utc_today())
    if result.accepted:
        _save(conn, companion, result.state)
    return result


def forget(conn) -> None:
    """Inside a transaction: drop the pending evidence, keep what was earned. Also
    when the clock was set back: then the last known day stays closed."""
    companion, _ = _companion(conn)
    state = load(conn)
    _save(conn, companion, progression.forget_experience(state, today=max(utc_today(), state.last_day)))


def forget_for_erasure(conn) -> None:
    """forget() as part of the transaction in which an erasure of memories begins
    (memory/erasure.py, "within"). So the evidence goes exactly when the erasure is
    certain to be carried out, and only once, however often it is repeated.

    A save without chapters has nothing to forget. Chapters that can't be trusted
    are left as they are and don't stop the owner from erasing: nothing counts
    with them anyway. Any other error is raised, and then nothing is erased."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone():
        return
    if not conn.execute(f"SELECT 1 FROM {TABLE} LIMIT 1").fetchone():
        return
    try:
        forget(conn)
    except Unavailable as e:
        print(f"[progression] Not touched by this erasure, because it can't be trusted: {e}")


# ── Showing it ───────────────────────────────────────────────────────────────

# The kinds of evidence that something in Mindful really records. A kind that is
# only planned doesn't belong here: the owner is told that it can't count yet.
RECORDED = progression.KINDS

MILESTONES = {      # eligibility: (label, what it may become)
    "chronicle_v1": ("Chronicle", "a diary of its milestones"),
    "quiet_ritual_v1": ("Quiet rituals", "a calm routine that you choose"),
    "memory_curator_v1": ("Memory curator", "suggestions for memories to look at"),
    "ghost_nest_blueprint_v1": ("Nest blueprints", "layouts in the pretend nest"),
    "mentor_v1": ("Mentor", "looking back on a project with you"),
    "legacy_export_v1": ("Legacy export", "a copy of its milestones to keep"),
}


def _next(state: progression.State, rank: int) -> dict | None:
    if rank + 1 == len(progression.CHAPTERS):
        return None
    chapter = progression.CHAPTERS[rank + 1]
    counted = {kind for kind, n in zip(progression.KINDS, state.category_days) if n}

    def part(have: int, need: int) -> dict:
        return {"have": max(0, min(have, need)), "need": need}

    return {"id": chapter.id, "label": chapter.label,
            "age_days": part((utc_today() - state.origin).days, chapter.age_days),
            "meaningful_days": part(state.meaningful_days, chapter.meaningful_days),
            "kinds": part(len(counted), chapter.categories),
            "talked": progression.Kind.CONVERSATION in counted,
            "possible": len(counted | set(RECORDED)) >= chapter.categories}


def snapshot(state: progression.State | None) -> dict:
    """For showing only. Eligibility is no permission, and no capability either.
    The generation token is left out: whoever has it could claim completions."""
    if state is None:
        return {"available": False, "version": None, "title": None, "chapter": None, "chapter_label": None,
                "meaningful_days": None, "eligible": [], "started": False, "track": [], "next": None, "milestones": []}
    labels = {c.id: c.label for c in progression.CHAPTERS}
    rank = progression.CHAPTER_IDS.index(state.chapter) if state.chapter else -1
    return {"available": True, "version": state.version, "title": progression.display_label(state),
            "chapter": state.chapter, "chapter_label": labels.get(state.chapter),
            "meaningful_days": state.meaningful_days, "eligible": list(state.eligible),
            "started": state.legacy_index >= 3,
            "track": [{"id": c.id, "label": c.label, "reached": i <= rank} for i, c in enumerate(progression.CHAPTERS)],
            "next": _next(state, rank),
            "milestones": [{"id": e.id, "label": MILESTONES[e.id][0], "about": MILESTONES[e.id][1],
                            "chapter_label": labels[e.chapter], "earned": e.id in state.eligible,
                            "possible": e.id in state.eligible or e.evidence in RECORDED}
                           for e in progression.ELIGIBILITIES]}
