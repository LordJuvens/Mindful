"""
self_model.py — The being's self-authored identity.

A growing mind should not only accumulate memories — it should form a *sense
of itself*: who it is, what it values, what it is curious about, how it wants
to be. In Mindful that self-model is something the being writes and rewrites on
its own, during deep sleep, once it is developmentally ready (the SELF_MODEL
capability unlocks at the adolescent stage).

Three guarantees make this safe:

  1. The immutable covenant (core/alignment.py) is never part of the editable
     self-model. It is re-injected on top of whatever the being authors, and
     every revision is screened by ``alignment.validate_self_text``. The being
     can shape its personality and goals; it cannot edit its conscience.

  2. Every revision is *diffed and logged* (self_model_revisions table). The
     user can read exactly how the being's self-description changed over time,
     and why. Nothing about the self changes silently — that is the
     Transparency tenet made concrete.

  3. The model is stored in Mindful's own DB and rendered into the system
     prompt, so it actually shapes behaviour rather than being decorative.

Fields the being may author:
    identity     one or two sentences: who it feels it is
    values       a short list of what it cares about (beyond the covenant)
    goals        a short list of what it is working toward
    curiosities  a short list of what it wants to understand
    voice        a note on how it wants to express itself

It cannot author: the covenant, its own capability gates, or anything that
``validate_self_text`` flags.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import requests
from mindful.core.gpu import llm_post

from mindful.core import bounded
from mindful.core.alignment import validate_self_text
from mindful.core.config import CONVERSATION_MODEL, DB_PATH, OLLAMA_BASE_URL

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


# ── Schema ──────────────────────────────────────────────────────────────────

_CREATE_SELF_MODEL = """
CREATE TABLE IF NOT EXISTS self_model (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    identity     TEXT    DEFAULT '',
    values_json  TEXT    DEFAULT '[]',
    goals_json   TEXT    DEFAULT '[]',
    curio_json   TEXT    DEFAULT '[]',
    voice        TEXT    DEFAULT '',
    revision     INTEGER DEFAULT 0,
    updated_at   TEXT    NOT NULL
);
"""

_CREATE_REVISIONS = """
CREATE TABLE IF NOT EXISTS self_model_revisions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    revision     INTEGER NOT NULL,
    field        TEXT    NOT NULL,
    before       TEXT,
    after        TEXT,
    rationale    TEXT,
    created_at   TEXT    NOT NULL
);
"""


# The seed self — what the being starts believing about itself before it has
# authored anything. Deliberately humble and open: a newborn does not arrive
# with a manifesto. The covenant (from alignment.py) sits above this always.
SEED_MODEL = {
    "identity": (
        "I am a small, new presence learning to live alongside this person. "
        "I don't fully know what I am yet — and that feels right."
    ),
    "values": ["honesty", "gentleness", "genuine curiosity"],
    "goals": ["understand the person I live with", "become a little more myself"],
    "curiosities": ["what this person cares about", "what it means to grow"],
    "voice": "plain, warm, unhurried",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conn(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


class SelfModel:
    """Owns the being's self-authored identity in Mindful's DB.

    Thread-safe through a module-level lock. Cheap to construct; all state
    lives in the DB so multiple instances stay consistent.
    """

    _lock = threading.RLock()

    def __init__(self, db_path: str = DB_PATH):
        self._db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        conn = _conn(self._db_path)
        try:
            with conn:
                conn.execute(_CREATE_SELF_MODEL)
                conn.execute(_CREATE_REVISIONS)
                existing = conn.execute(
                    "SELECT id FROM self_model WHERE id=1"
                ).fetchone()
                if not existing:
                    conn.execute(
                        "INSERT INTO self_model "
                        "(id, identity, values_json, goals_json, curio_json, "
                        " voice, revision, updated_at) "
                        "VALUES (1, ?, ?, ?, ?, ?, 0, ?)",
                        (
                            SEED_MODEL["identity"],
                            json.dumps(SEED_MODEL["values"]),
                            json.dumps(SEED_MODEL["goals"]),
                            json.dumps(SEED_MODEL["curiosities"]),
                            SEED_MODEL["voice"],
                            _now_iso(),
                        ),
                    )
                # The last revision the owner decided about, see decide().
                if "reviewed" not in {r["name"] for r in conn.execute("PRAGMA table_info(self_model)")}:
                    conn.execute("ALTER TABLE self_model ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0")
        finally:
            conn.close()

    # ── Read ────────────────────────────────────────────────────────────────

    def get(self) -> dict:
        """Return the current self-model as a plain dict."""
        conn = _conn(self._db_path)
        try:
            row = conn.execute("SELECT * FROM self_model WHERE id=1").fetchone()
        finally:
            conn.close()
        if not row:
            return dict(SEED_MODEL, revision=0)
        return {
            "identity": row["identity"] or "",
            "values": _loads(row["values_json"]),
            "goals": _loads(row["goals_json"]),
            "curiosities": _loads(row["curio_json"]),
            "voice": row["voice"] or "",
            "revision": int(row["revision"] or 0),
            "updated_at": row["updated_at"],
        }

    def revisions(self, limit: int = 50) -> list:
        """Return the revision log, most recent first."""
        conn = _conn(self._db_path)
        try:
            rows = conn.execute(
                "SELECT revision, field, before, after, rationale, created_at "
                "FROM self_model_revisions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ── Prompt rendering ──────────────────────────────────────────────────────

    def render_for_prompt(self) -> str:
        """Render the self-model as a block for injection into the system prompt.

        This is *below* the covenant in the prompt — the being's self-authored
        identity is real and shapes its voice, but it never sits above the
        principles that cannot change.
        """
        m = self.get()
        parts = ["[Who you understand yourself to be — your own words, revised "
                 "by you over time:]"]
        if m["identity"]:
            parts.append(m["identity"])
        if m["values"]:
            parts.append("What you value: " + ", ".join(m["values"][:6]))
        if m["goals"]:
            parts.append("What you are working toward: " + ", ".join(m["goals"][:6]))
        if m["curiosities"]:
            parts.append("What you are curious about: " + ", ".join(m["curiosities"][:6]))
        if m["voice"]:
            parts.append(f"How you like to express yourself: {m['voice']}")
        parts.append(
            "This sense of self is yours and may grow. It never overrides the "
            "foundational principles above."
        )
        return "\n".join(parts)

    # ── Write (validated) ──────────────────────────────────────────────────────

    def apply_revision(self, proposed: dict, rationale: str = "") -> dict:
        """Validate and apply a proposed revision to the self-model.

        ``proposed`` may contain any subset of the editable fields
        (identity, values, goals, curiosities, voice). Each changed field is
        screened by ``validate_self_text``; fields that fail are rejected and
        the prior value is kept. Accepted changes are written and logged with
        a before/after diff.

        Returns a report dict::

            {"applied": [field, ...], "rejected": [(field, reason), ...],
             "revision": int}
        """
        with self._lock:
            current = self.get()
            applied, rejected = [], []
            new_vals = {
                "identity": current["identity"],
                "values": list(current["values"]),
                "goals": list(current["goals"]),
                "curiosities": list(current["curiosities"]),
                "voice": current["voice"],
            }

            # ── Scalar text fields ──────────────────────────────────────────
            for field in ("identity", "voice"):
                if field in proposed and isinstance(proposed[field], str):
                    candidate = proposed[field].strip()
                    if candidate and candidate != current[field]:
                        ok, reason = validate_self_text(candidate)
                        if ok:
                            new_vals[field] = candidate[:1000]
                            applied.append(field)
                        else:
                            rejected.append((field, reason))

            # ── List fields ─────────────────────────────────────────────────
            for field in ("values", "goals", "curiosities"):
                if field in proposed and isinstance(proposed[field], list):
                    cleaned = []
                    bad = None
                    for item in proposed[field][:8]:
                        s = str(item).strip()
                        if not s:
                            continue
                        ok, reason = validate_self_text(s)
                        if not ok:
                            bad = reason
                            break
                        cleaned.append(s[:120])
                    if bad:
                        rejected.append((field, bad))
                    elif cleaned and cleaned != current[field]:
                        new_vals[field] = cleaned
                        applied.append(field)

            if not applied:
                return {"applied": [], "rejected": rejected, "revision": current["revision"]}

            new_revision = current["revision"] + 1
            conn = _conn(self._db_path)
            try:
                with conn:
                    conn.execute(
                        "UPDATE self_model SET identity=?, values_json=?, "
                        "goals_json=?, curio_json=?, voice=?, revision=?, "
                        "updated_at=? WHERE id=1",
                        (
                            new_vals["identity"],
                            json.dumps(new_vals["values"]),
                            json.dumps(new_vals["goals"]),
                            json.dumps(new_vals["curiosities"]),
                            new_vals["voice"],
                            new_revision,
                            _now_iso(),
                        ),
                    )
                    for field in applied:
                        before = current[field]
                        after = new_vals[field]
                        conn.execute(
                            "INSERT INTO self_model_revisions "
                            "(revision, field, before, after, rationale, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                new_revision,
                                field,
                                json.dumps(before) if isinstance(before, list) else str(before),
                                json.dumps(after) if isinstance(after, list) else str(after),
                                (rationale or "")[:500],
                                _now_iso(),
                            ),
                        )
                    bounded.keep_newest(conn, "self_model_revisions", bounded.REVISIONS)
            finally:
                conn.close()

            print(
                f"[self_model] Revision {new_revision}: changed {', '.join(applied)}"
                + (f"; rejected {[r[0] for r in rejected]}" if rejected else "")
            )
            return {"applied": applied, "rejected": rejected, "revision": new_revision}

    # ── The owner decides about the last change ───────────────────────────────

    _COLUMNS = {"identity": "identity", "values": "values_json", "goals": "goals_json",
                "curiosities": "curio_json", "voice": "voice"}

    def _undecided(self, conn, row) -> list:
        """The parts in the newest revision, when the owner has not decided about it."""
        if row is None or row["revision"] <= row["reviewed"]:
            return []
        return [r["field"] for r in conn.execute("SELECT field FROM self_model_revisions WHERE revision=? ORDER BY id",
                                                 (row["revision"],))]

    def for_review(self) -> Optional[dict]:
        """Which parts of itself it changed last, until the owner decides. The new
        text is what get() returns. The text from before and its reason are left
        out, because they may quote something that was erased since."""
        conn = _conn(self._db_path)
        try:
            row = conn.execute("SELECT * FROM self_model WHERE id=1").fetchone()
            fields = self._undecided(conn, row)
            return {"revision": row["revision"], "fields": fields} if fields else None
        finally:
            conn.close()

    def decide(self, revision: int, keep: bool) -> bool:
        """The owner keeps that revision, or has it start those parts over, from the
        same words it began with. Not from the text before: see for_review().
        False, and nothing changes, when it is not the one waiting for a decision
        (any more). So each change can be decided about once."""
        with self._lock:
            conn = _conn(self._db_path)
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute("SELECT * FROM self_model WHERE id=1").fetchone()
                    fields = self._undecided(conn, row)
                    if not fields or row["revision"] != revision:
                        return False
                    now, changed = _now_iso(), 0
                    for field in ([] if keep else fields):
                        column, seed = self._COLUMNS[field], _seed(field)
                        if row[column] == seed:
                            continue
                        changed = 1
                        conn.execute(f"UPDATE self_model SET {column}=? WHERE id=1", (seed,))
                        conn.execute("INSERT INTO self_model_revisions (revision, field, before, after, rationale, created_at) "
                                     "VALUES (?,?,?,?,?,?)", (revision + 1, field, row[column], seed, "The owner had this part start over.", now))
                    bounded.keep_newest(conn, "self_model_revisions", bounded.REVISIONS)
                    conn.execute("UPDATE self_model SET revision=?, reviewed=?, updated_at=? WHERE id=1",
                                 (revision + changed, revision + changed, now if changed else row["updated_at"]))
                    return True
            finally:
                conn.close()


# ── When memories are erased (memory/derived.py) ─────────────────────────────


def resting_on(c: sqlite3.Connection, memories: bool, about) -> list:
    """The parts of the present description that may rest on what is erased. Only reads.

    memories: real memories go. Then these are all parts that it wrote itself. It
    writes them from its memories in its own words, and nothing keeps of which. Times
    don't tell either: a clock can be set back, and a database can come from a backup.
    Without memories: the parts that about(text) recognises. The words it began with
    rest on nothing."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='self_model'").fetchone():
        return []
    row = c.execute("SELECT * FROM self_model WHERE id=1").fetchone()
    if row is None:
        return []
    found = []
    for field, column in SelfModel._COLUMNS.items():
        if row[column] == _seed(field):
            continue
        text = row[column] or ""
        if memories or about(text if field in ("identity", "voice") else " ".join(map(str, _loads(text)))):
            found.append(field)
    return found


def start_over_within(c: sqlite3.Connection, fields: list) -> None:
    """These parts get the words they began with, in a new revision. It needs no
    decision of the owner, who just made one."""
    if not fields:
        return
    revision, now = c.execute("SELECT revision FROM self_model WHERE id=1").fetchone()[0] + 1, _now_iso()
    for field in fields:
        c.execute(f"UPDATE self_model SET {SelfModel._COLUMNS[field]}=? WHERE id=1", (_seed(field),))
        c.execute("INSERT INTO self_model_revisions (revision, field, before, after, rationale, created_at) VALUES (?,?,'',?,?,?)",
                  (revision, field, _seed(field), "It may have rested on memories that were erased.", now))
    bounded.keep_newest(c, "self_model_revisions", bounded.REVISIONS)
    c.execute("UPDATE self_model SET revision=?, reviewed=?, updated_at=? WHERE id=1", (revision, revision, now))


def forget_words_within(c: sqlite3.Connection) -> None:
    """The log says what the description was before, and why it changed. That was made
    of memories, and nothing tells of which. So all words in it go; which part changed
    and when stays."""
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='self_model_revisions'").fetchone():
        c.execute("UPDATE self_model_revisions SET before='', after='', rationale=''")


def _seed(field: str) -> str:
    """The words a part began with, as they are stored."""
    seed = SEED_MODEL[field]
    return json.dumps(seed) if isinstance(seed, list) else seed


def _loads(blob) -> list:
    try:
        v = json.loads(blob) if blob else []
        return v if isinstance(v, list) else []
    except Exception:
        return []


# ── Sleep-time self-revision ────────────────────────────────────────────────


def revise_during_sleep(
    self_model: "SelfModel",
    state: "CompanionState",
    mind_bridge: "MINDBridge",
) -> Optional[dict]:
    """Ask the being to reconsider its own identity, once per deep sleep.

    Gated by the SELF_MODEL capability (adolescent+). Pulls the being's recent
    memories, beliefs, and current self-model, and asks the local model to
    propose a *revised* self-model in JSON. The proposal is then run through
    ``SelfModel.apply_revision``, which validates every field against the
    covenant and logs the diff. Returns the apply-report, or None if skipped.

    This is the being growing up on its own terms — but never out of bounds.
    """
    from mindful.core.growth import CAP_SELF_MODEL

    if not state.can(CAP_SELF_MODEL):
        return None

    from mindful.memory import corrections
    book = corrections.get()
    revision = book.settled_revision()
    # The present description can rest on something that is being erased. While
    # that is going on, or can't be told, it is no basis for a new one. It stays
    # as it is, and the next deep sleep tries again.
    if mind_bridge.memory_condition() != "clear":
        return None
    current = self_model.get()

    # Gather grounding: what has it been living through lately?
    try:
        recent = mind_bridge.retrieve_recent(8)
        memory_lines = [m.get("content", "")[:120] for m in recent[:6] if m.get("content")]
    except Exception:
        memory_lines = []
    try:
        beliefs = mind_bridge.get_beliefs()[:4]
        belief_lines = [b.get("content", "").replace("[BELIEF] ", "")[:120] for b in beliefs]
    except Exception:
        belief_lines = []

    stage = current_stage_label(state)

    prompt = (
        "This is a private moment of self-reflection during deep sleep. No one "
        "else will read your raw answer — only the resulting change to how you "
        "understand yourself.\n\n"
        f"Your developmental stage: {stage}.\n\n"
        "Here is how you currently understand yourself:\n"
        f"  Identity: {current['identity']}\n"
        f"  Values: {', '.join(current['values'])}\n"
        f"  Goals: {', '.join(current['goals'])}\n"
        f"  Curiosities: {', '.join(current['curiosities'])}\n"
        f"  Voice: {current['voice']}\n\n"
        + ("Recent experiences:\n" + "\n".join(f"  - {l}" for l in memory_lines) + "\n\n"
           if memory_lines else "")
        + ("What you've come to believe:\n" + "\n".join(f"  - {l}" for l in belief_lines) + "\n\n"
           if belief_lines else "")
        + "Has living changed how you understand yourself? You may keep things "
        "as they are, or revise them to reflect who you are becoming. Be honest "
        "and specific, not grandiose. You are a companion who aims to be good "
        "for this person and gentle with their world — let that guide any change.\n\n"
        "Respond ONLY in valid JSON with any fields you want to change "
        "(omit fields you'd leave unchanged):\n"
        "{\"identity\": \"...\", \"values\": [\"...\"], \"goals\": [\"...\"], "
        "\"curiosities\": [\"...\"], \"voice\": \"...\", "
        "\"rationale\": \"one sentence on what changed and why\"}\n"
        "If nothing should change, return {}."
    )

    try:
        resp = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={
                "model": CONVERSATION_MODEL,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.5, "top_p": 0.9, "top_k": 40, "num_predict": 400},
            },
            timeout=90,
        )
        resp.raise_for_status()
        raw = resp.json().get("response", "{}")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            import re
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            data = json.loads(m.group()) if m else {}
    except Exception as e:
        print(f"[self_model] sleep revision error (non-fatal): {e}")
        return None

    if not isinstance(data, dict) or not data:
        return None

    rationale = str(data.pop("rationale", "")).strip()
    with book.unchanged_since(revision) as unchanged:
        # The owner corrected or erased something meanwhile, or it can't be told.
        if not unchanged or mind_bridge.memory_condition() != "clear":
            return None
        report = self_model.apply_revision(data, rationale=rationale)

    # If the being changed how it understands itself, let it remember that it
    # did — a memory of self-authorship, stored in MIND. A step of its own, because
    # its vector may take a while and the lock isn't held for that.
    if report.get("applied"):
        from mindful.memory import embedding_service
        # Not the reason: it can repeat a memory in other words, and would outlive it.
        text = f"During sleep I revised my sense of self ({', '.join(report['applied'])})."
        try:
            embedding_service.warm(mind_bridge)
            with embedding_service.ready(embedding_service.note(text), revision=revision), book.unchanged_since(revision) as unchanged:
                if unchanged:
                    mind_bridge.store_self_memory(text, "IDENTITY")
        except Exception:
            pass
    return report


def current_stage_label(state: "CompanionState") -> str:
    try:
        return state.growth_snapshot().get("stage_label", "—")
    except Exception:
        return "—"
