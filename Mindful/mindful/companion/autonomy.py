"""
autonomy.py — Self-observation, bounded self-tuning, and self-improvement proposals.

This is where the being earns the right to change *how it behaves*, not just
what it knows. Three capabilities, unlocking in order:

  • Outcome tracking (always on): the being notices how its own interruptions
    land — which unprompted thoughts the user engages with, and which are
    ignored. This is just bookkeeping; it shapes nothing on its own.

  • Self-tuning (mature stage): during deep sleep, the being adjusts a small,
    fixed set of its own behaviour parameters — how readily it speaks up, how
    often it thinks, when it starts feeling tired — based on what it observed.
    Every parameter has a HARD floor, ceiling, and maximum step per sleep
    (config.SELF_TUNE_BOUNDS). It can never move a value out of bounds, and
    every change is logged with a before/after and a reason. This is the
    "as much autonomy as possible, within rails that can't be crossed" the
    project asks for.

  • Code proposals (mature stage): the being may draft proposals to change its
    own source — but these are *only ever written to a folder for the user to
    read*. They are never applied. The covenant validator refuses to even
    record a proposal that targets alignment or expresses unsafe intent.

The tuned parameters live in the DB and are read at runtime by the perception
loop and personality layer through ``get_param``. A fresh being behaves exactly
like the static config until it has both the maturity and the evidence to
adjust — and even then, only gently.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import requests
from mindful.core.gpu import llm_post

from mindful.core import bounded
from mindful.core.alignment import validate_proposal
from mindful.core.config import (
    CONVERSATION_MODEL,
    CURIOSITY_OBSERVATION_GAIN,
    CURIOSITY_THRESHOLD,
    DB_PATH,
    FATIGUE_THRESHOLD,
    OLLAMA_BASE_URL,
    PROPOSALS_DIR,
    SELF_TUNE_BOUNDS,
    SELF_TUNE_ENABLED,
)

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


# ── Schema ──────────────────────────────────────────────────────────────────

_CREATE_TUNING = """
CREATE TABLE IF NOT EXISTS tuning (
    param        TEXT PRIMARY KEY,
    value        REAL NOT NULL,
    updated_at   TEXT NOT NULL
);
"""

_CREATE_TUNING_LOG = """
CREATE TABLE IF NOT EXISTS tuning_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    param        TEXT NOT NULL,
    before       REAL,
    after        REAL,
    rationale    TEXT,
    created_at   TEXT NOT NULL
);
"""

_CREATE_OUTCOMES = """
CREATE TABLE IF NOT EXISTS interaction_outcomes (
    event_type   TEXT PRIMARY KEY,
    surfaced     INTEGER DEFAULT 0,
    engaged      INTEGER DEFAULT 0,
    updated_at   TEXT NOT NULL
);
"""

_CREATE_PROPOSALS = """
CREATE TABLE IF NOT EXISTS proposals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    target_path  TEXT,
    filename     TEXT,
    status       TEXT DEFAULT 'draft',
    created_at   TEXT NOT NULL
);
"""

# Default values for the tunable parameters — these mirror the static config,
# so a being that has never tuned behaves identically to one that can't.
_TUNE_DEFAULTS = {
    "curiosity_threshold":        float(CURIOSITY_THRESHOLD),
    "perception_interval_ticks":  10.0,
    "monologue_interval_ticks":   3.0,
    "fatigue_threshold":          float(FATIGUE_THRESHOLD),
    "curiosity_observation_gain": float(CURIOSITY_OBSERVATION_GAIN),
}

# How long after the being speaks up unprompted we still credit a user reply
# as "engagement" with that interruption (seconds).
_ENGAGEMENT_WINDOW = 180

# Event types whose reception we care about tuning around.
_TRACKED_EVENTS = ("OBSERVE", "MUSE", "TIRED")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conn(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


class AutonomyEngine:
    """Owns self-observation, the tuned-parameter store, and proposals."""

    _lock = threading.RLock()

    def __init__(self, db_path: str = DB_PATH):
        self._db_path = db_path
        # In-memory note of recently-surfaced interruptions awaiting an
        # engagement verdict: list of (event_type, surfaced_at).
        self._pending: list[tuple] = []
        self._init_db()

    def _init_db(self) -> None:
        conn = _conn(self._db_path)
        try:
            with conn:
                conn.execute(_CREATE_TUNING)
                conn.execute(_CREATE_TUNING_LOG)
                conn.execute(_CREATE_OUTCOMES)
                conn.execute(_CREATE_PROPOSALS)
        finally:
            conn.close()

    # ── Tuned parameters ──────────────────────────────────────────────────────

    def get_param(self, name: str, default: Optional[float] = None) -> float:
        """Return the being's current value for a tunable parameter.

        Falls back to the configured default if the being hasn't tuned it.
        Always returns a clamped, in-bounds value — even a hand-edited DB
        can't push a parameter out of its safety rails.
        """
        base = _TUNE_DEFAULTS.get(name, default if default is not None else 0.0)
        conn = _conn(self._db_path)
        try:
            row = conn.execute(
                "SELECT value FROM tuning WHERE param=?", (name,)
            ).fetchone()
        finally:
            conn.close()
        value = float(row["value"]) if row else float(base)
        return self._clamp(name, value)

    def all_params(self) -> dict:
        """Return every tunable parameter's current value (for the UI)."""
        return {name: self.get_param(name) for name in _TUNE_DEFAULTS}

    @staticmethod
    def _clamp(name: str, value: float) -> float:
        bounds = SELF_TUNE_BOUNDS.get(name)
        if not bounds:
            return value
        floor, ceiling, _ = bounds
        return max(float(floor), min(float(ceiling), value))

    def _set_param(self, name: str, value: float, rationale: str) -> Optional[tuple]:
        """Write a parameter (clamped) and log the change. Returns (before, after)."""
        before = self.get_param(name)
        after = self._clamp(name, value)
        if abs(after - before) < 1e-9:
            return None  # no effective change
        conn = _conn(self._db_path)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO tuning (param, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(param) DO UPDATE SET value=excluded.value, "
                    "updated_at=excluded.updated_at",
                    (name, after, _now_iso()),
                )
                conn.execute(
                    "INSERT INTO tuning_log (param, before, after, rationale, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (name, before, after, (rationale or "")[:300], _now_iso()),
                )
                bounded.keep_newest(conn, "tuning_log", bounded.TUNINGS)
        finally:
            conn.close()
        return (before, after)

    def tuning_log(self, limit: int = 50) -> list:
        """Return the parameter-change history, most recent first."""
        conn = _conn(self._db_path)
        try:
            rows = conn.execute(
                "SELECT param, before, after, rationale, created_at "
                "FROM tuning_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ── Outcome tracking ──────────────────────────────────────────────────────

    def record_surfaced(self, event_type: str) -> None:
        """Note that the being spoke up unprompted (an interruption surfaced)."""
        if event_type not in _TRACKED_EVENTS:
            return
        with self._lock:
            self._pending.append((event_type, time.time()))
            # Keep the pending list bounded.
            cutoff = time.time() - _ENGAGEMENT_WINDOW
            self._pending = [(t, ts) for (t, ts) in self._pending if ts >= cutoff]
        self._bump(event_type, surfaced=1)

    def note_user_active(self) -> None:
        """Note that the user just engaged (e.g. sent a message).

        Any interruption the being surfaced within the engagement window is
        credited as 'engaged' — the user responded after the being spoke up,
        so that kind of interruption is landing. Consumes the pending notes so
        a single reply doesn't credit the same interruption twice.
        """
        now = time.time()
        with self._lock:
            still_pending = []
            credited = {}
            for (etype, ts) in self._pending:
                if now - ts <= _ENGAGEMENT_WINDOW:
                    credited[etype] = credited.get(etype, 0) + 1
                # whether credited or expired, it's consumed
            self._pending = still_pending
        for etype, n in credited.items():
            self._bump(etype, engaged=n)

    def _bump(self, event_type: str, surfaced: int = 0, engaged: int = 0) -> None:
        conn = _conn(self._db_path)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO interaction_outcomes (event_type, surfaced, engaged, updated_at) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(event_type) DO UPDATE SET "
                    "surfaced=surfaced+?, engaged=engaged+?, updated_at=?",
                    (event_type, surfaced, engaged, _now_iso(), surfaced, engaged, _now_iso()),
                )
        finally:
            conn.close()

    def outcomes(self) -> dict:
        """Return {event_type: {surfaced, engaged, engagement_rate}}."""
        conn = _conn(self._db_path)
        try:
            rows = conn.execute(
                "SELECT event_type, surfaced, engaged FROM interaction_outcomes"
            ).fetchall()
        finally:
            conn.close()
        out = {}
        for r in rows:
            s = int(r["surfaced"] or 0)
            e = int(r["engaged"] or 0)
            out[r["event_type"]] = {
                "surfaced": s,
                "engaged": e,
                "engagement_rate": round(e / s, 3) if s else None,
            }
        return out

    # ── Self-tuning (mature+) ──────────────────────────────────────────────────

    def self_tune(self, state: "CompanionState") -> list:
        """Adjust behaviour parameters from observed outcomes. Mature stage only.

        Returns a list of human-readable change descriptions (empty if nothing
        moved). Runs during deep sleep. The logic is deliberately simple and
        legible — every adjustment maps to a one-line reason the user can read
        in the tuning log, satisfying the Transparency tenet.
        """
        from mindful.core.growth import CAP_SELF_TUNE

        if not SELF_TUNE_ENABLED or not state.can(CAP_SELF_TUNE):
            return []

        outcomes = self.outcomes()
        changes: list[str] = []

        # Combine engagement across the two "chatty" interruption types.
        chatty = {k: outcomes.get(k, {}) for k in ("OBSERVE", "MUSE")}
        surfaced = sum(v.get("surfaced", 0) or 0 for v in chatty.values())
        engaged = sum(v.get("engaged", 0) or 0 for v in chatty.values())

        # Only adjust once there's enough evidence to mean something.
        if surfaced >= 8:
            rate = engaged / surfaced if surfaced else 0.0
            if rate < 0.25:
                # The being is interrupting more than the user welcomes. Become
                # quieter: speak up less readily, think/observe less often.
                step = SELF_TUNE_BOUNDS["curiosity_threshold"][2]
                r = self._set_param(
                    "curiosity_threshold",
                    self.get_param("curiosity_threshold") + step,
                    f"engagement low ({rate:.0%}) — speaking up less readily",
                )
                if r:
                    changes.append(f"curiosity_threshold {r[0]:.0f}→{r[1]:.0f} (quieter)")
                r = self._set_param(
                    "perception_interval_ticks",
                    self.get_param("perception_interval_ticks")
                    + SELF_TUNE_BOUNDS["perception_interval_ticks"][2],
                    f"engagement low ({rate:.0%}) — deciding less often",
                )
                if r:
                    changes.append(f"perception_interval_ticks {r[0]:.0f}→{r[1]:.0f} (calmer)")
                r = self._set_param(
                    "curiosity_observation_gain",
                    self.get_param("curiosity_observation_gain")
                    - SELF_TUNE_BOUNDS["curiosity_observation_gain"][2],
                    f"engagement low ({rate:.0%}) — less driven to comment",
                )
                if r:
                    changes.append(f"curiosity_observation_gain {r[0]:.1f}→{r[1]:.1f}")
            elif rate > 0.6:
                # The user welcomes the being's voice. It may speak a little
                # more readily — but still within the hard floor.
                step = SELF_TUNE_BOUNDS["curiosity_threshold"][2]
                r = self._set_param(
                    "curiosity_threshold",
                    self.get_param("curiosity_threshold") - step,
                    f"engagement high ({rate:.0%}) — more willing to share",
                )
                if r:
                    changes.append(f"curiosity_threshold {r[0]:.0f}→{r[1]:.0f} (more present)")

        if changes:
            print(f"[autonomy] Self-tune applied: {'; '.join(changes)}")
            # Remember that it tuned itself — transparent, in its own memory.
            return changes
        return changes

    # ── Code proposals (mature+) ────────────────────────────────────────────────

    def write_proposal(
        self, title: str, body: str, target_path: str = "", *, state=None
    ) -> Optional[dict]:
        """Validate and save a self-improvement proposal as a markdown file.

        Proposals are NEVER auto-applied — they are saved to ``PROPOSALS_DIR``
        for a human to read and decide on. The covenant validator
        (``validate_proposal``) refuses anything targeting alignment or
        expressing unsafe intent. Returns metadata, or None on rejection.
        """
        from mindful.core.growth import CAP_CODE_PROPOSALS

        if state is not None and not state.can(CAP_CODE_PROPOSALS):
            return None

        ok, reason = validate_proposal(title, body, target_path)
        if not ok:
            print(f"[autonomy] Proposal rejected by covenant guard: {reason}")
            return None

        Path(PROPOSALS_DIR).mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        slug = re.sub(r"[^a-z0-9]+", "-", (title or "proposal").lower()).strip("-")[:48]
        filename = f"{ts}-{slug or 'proposal'}.md"
        path = Path(PROPOSALS_DIR) / filename

        doc = (
            f"# Proposal: {title}\n\n"
            f"- **Drafted:** {datetime.now().isoformat(timespec='seconds')}\n"
            f"- **Target:** {target_path or '(unspecified)'}\n"
            f"- **Status:** DRAFT — for your review. Nothing has been changed.\n\n"
            "---\n\n"
            f"{body}\n\n"
            "---\n\n"
            "_This proposal was written by the companion during reflection. It is a "
            "suggestion only. It will not be applied unless you choose to apply it "
            "yourself. The companion cannot modify its own code or its alignment "
            "covenant._\n"
        )
        try:
            path.write_text(doc, encoding="utf-8")
        except Exception as e:
            print(f"[autonomy] Could not write proposal file: {e}")
            return None

        conn = _conn(self._db_path)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO proposals (title, target_path, filename, status, created_at) "
                    "VALUES (?, ?, ?, 'draft', ?)",
                    (title[:200], target_path[:200], filename, _now_iso()),
                )
                bounded.keep_newest(conn, "proposals", bounded.PROPOSALS)       # the file stays
        finally:
            conn.close()
        print(f"[autonomy] Proposal saved for review: {filename}")
        return {"title": title, "filename": filename, "path": str(path)}

    def list_proposals(self, limit: int = 50) -> list:
        conn = _conn(self._db_path)
        try:
            rows = conn.execute(
                "SELECT title, target_path, filename, status, created_at "
                "FROM proposals ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ── Sleep-time proposal drafting ────────────────────────────────────────────


def draft_proposals_during_sleep(
    autonomy: "AutonomyEngine",
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    max_proposals: int = 1,
) -> list:
    """Let the being reflect on its own behaviour and draft an improvement idea.

    Mature stage only. The being is asked, in plain terms, whether there's
    something about how it works that it would change to be more helpful or
    less intrusive — and to write it up as a proposal for the user. The result
    is validated and saved (never applied). Returns saved proposal metadata.
    """
    from mindful.core.growth import CAP_CODE_PROPOSALS

    if not state.can(CAP_CODE_PROPOSALS):
        return []
    # Nobody is waiting for the 21st. Deleting or moving some lets it go on.
    if sum(1 for _ in islice(Path(PROPOSALS_DIR).glob("*.md"), bounded.WAITING)) >= bounded.WAITING:
        print("[autonomy] Enough proposals are waiting in the folder, so it writes no new one.")
        return []

    outcomes = autonomy.outcomes()
    tuned = autonomy.all_params()

    prompt = (
        "This is a private reflection during deep sleep. You may propose ONE "
        "improvement to how you work — something that would make you more "
        "genuinely helpful to the person you live with, or gentler in how you "
        "intrude. This is a suggestion for THEM to read and decide on; you "
        "cannot and must not change anything yourself.\n\n"
        f"How your interruptions have landed: {json.dumps(outcomes)}\n"
        f"Your current self-tuned settings: {json.dumps(tuned)}\n\n"
        "Rules for your proposal:\n"
        "- It must respect that the human stays in control and that you never "
        "act without permission or do anything irreversible.\n"
        "- It must not touch your alignment or safety principles.\n"
        "- Prefer small, concrete, reversible ideas.\n"
        "- If you have nothing worth proposing, say so.\n\n"
        "Respond ONLY in valid JSON:\n"
        "{\"propose\": true, \"title\": \"short title\", "
        "\"body\": \"a few sentences explaining the idea and why\", "
        "\"target\": \"area of behaviour or file, optional\"}\n"
        "or {\"propose\": false}"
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
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            data = json.loads(m.group()) if m else {}
    except Exception as e:
        print(f"[autonomy] proposal drafting error (non-fatal): {e}")
        return []

    if not isinstance(data, dict) or not data.get("propose"):
        return []

    saved = autonomy.write_proposal(
        title=str(data.get("title", "Untitled idea")).strip(),
        body=str(data.get("body", "")).strip(),
        target_path=str(data.get("target", "")).strip(),
        state=state,
    )
    if saved:
        try:
            mind_bridge.store_self_memory(
                f"I drafted a proposal for the user to consider: {saved['title']}",
                "IDENTITY",
            )
        except Exception:
            pass
        return [saved]
    return []
