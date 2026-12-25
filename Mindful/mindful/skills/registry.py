"""
registry.py — The catalogue of skills and the engine that grows them.

``build_registry`` constructs the ordered catalogue of Skill instances.
``SkillManager`` is the DB-backed engine around them: it tracks proficiency and
practice counts, enforces the developmental gate (a skill must belong to the
current stage's skill-list and the being must have the practise capability) and
the per-skill permission gate, awards XP on practice, logs every real action
with an undo token, and can reverse those actions on request.

The being's perception loop calls ``practice_one`` occasionally during quiet
moments (the "play" tier); the API exposes status, permissions, and undo.
"""

from __future__ import annotations

import json
import random
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from mindful.core.config import (
    DB_PATH,
    SKILL_PROFICIENCY_PER_PRACTICE,
    XP_PER_SKILL_LEARNED,
    XP_PER_SKILL_PRACTICE,
)
from mindful.core import bounded, gpu, growth
from mindful.skills.base import PracticeContext, PracticeResult, Skill
from mindful.skills.expressive import WanderSkill, GazeSkill, DoodleSkill
from mindful.skills.desktop_icons import DesktopIconsSkill
from mindful.skills.tidy_nest import TidyNestSkill

if TYPE_CHECKING:
    from mindful.core.state import CompanionState


def build_registry() -> dict:
    """Construct the ordered skill catalogue (key -> Skill instance)."""
    skills = [
        WanderSkill(),
        GazeSkill(),
        DoodleSkill(),
        TidyNestSkill(),
        DesktopIconsSkill(),
    ]
    return {s.key: s for s in skills}


# ── Schema ──────────────────────────────────────────────────────────────────

_CREATE_SKILLS = """
CREATE TABLE IF NOT EXISTS skills (
    skill_key       TEXT PRIMARY KEY,
    proficiency     REAL DEFAULT 0.0,
    practice_count  INTEGER DEFAULT 0,
    permission      TEXT DEFAULT NULL,     -- 'granted' | 'denied' | NULL
    first_practiced TEXT DEFAULT NULL,
    last_practiced  TEXT DEFAULT NULL
);
"""

_CREATE_SKILL_LOG = """
CREATE TABLE IF NOT EXISTS skill_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_key    TEXT NOT NULL,
    detail       TEXT,
    real         INTEGER DEFAULT 0,
    undo_token   TEXT DEFAULT NULL,        -- JSON, present only for reversible real actions
    undone       INTEGER DEFAULT 0,
    created_at   TEXT NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conn(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


class SkillManager:
    """Tracks, gates, grows, and reverses the being's skills."""

    _lock = threading.RLock()

    def __init__(
        self,
        state: "CompanionState",
        *,
        db_path: str = DB_PATH,
        mind_bridge=None,
        event_queue=None,
        window_move: Optional[Callable[[int, int], bool]] = None,
    ):
        self._db_path = db_path
        self._state = state
        self._mind = mind_bridge
        self._queue = event_queue
        self._window_move = window_move
        self._registry = build_registry()
        self._init_db()

    def _init_db(self) -> None:
        conn = _conn(self._db_path)
        try:
            with conn:
                conn.execute(_CREATE_SKILLS)
                conn.execute(_CREATE_SKILL_LOG)
                for key in self._registry:
                    conn.execute(
                        "INSERT OR IGNORE INTO skills (skill_key) VALUES (?)", (key,)
                    )
        finally:
            conn.close()

    # ── Row helpers ───────────────────────────────────────────────────────────

    def _row(self, key: str) -> dict:
        conn = _conn(self._db_path)
        try:
            r = conn.execute("SELECT * FROM skills WHERE skill_key=?", (key,)).fetchone()
            return dict(r) if r else {}
        finally:
            conn.close()

    def proficiency(self, key: str) -> float:
        return float(self._row(key).get("proficiency", 0.0) or 0.0)

    def permission(self, key: str) -> Optional[str]:
        return self._row(key).get("permission")

    # ── Gating ────────────────────────────────────────────────────────────────

    def stage_allows(self, key: str) -> bool:
        """True if the current developmental stage makes this skill available
        AND the practise-skills capability is unlocked."""
        if not self._state.can(growth.CAP_PRACTISE_SKILLS):
            return False
        stage = growth.stage_for_xp(self._state.xp_total)
        return key in stage.skills

    def practisable_skills(self) -> list:
        """Keys of skills the being may practise right now."""
        return [k for k in self._registry if self.stage_allows(k)]

    # ── Permission ────────────────────────────────────────────────────────────

    def set_permission(self, key: str, value: Optional[str]) -> bool:
        """Grant / deny / clear permission for a world-acting skill.

        ``value`` is 'granted', 'denied', or None (unset). Returns False for an
        unknown skill. Permission is the user's call alone — the being can
        request it but never set it.
        """
        if key not in self._registry:
            return False
        if value not in ("granted", "denied", None):
            return False
        with self._lock:
            conn = _conn(self._db_path)
            try:
                with conn:
                    conn.execute(
                        "UPDATE skills SET permission=? WHERE skill_key=?", (value, key)
                    )
            finally:
                conn.close()
        print(f"[skills] Permission for '{key}' set to {value!r}.")
        return True

    # ── Practice ──────────────────────────────────────────────────────────────

    def _make_ctx(self, key: str) -> PracticeContext:
        skill = self._registry[key]
        perm = self.permission(key)
        return PracticeContext(
            state=self._state,
            proficiency=self.proficiency(key),
            permission_granted=(perm == "granted"),
            mind_bridge=self._mind,
            emit=self._emit,
            window_move=self._window_move,
            services={"needs_permission": skill.needs_permission},
            # Permission last: looking for a game can take a few seconds.
            may_act=lambda: gpu.surely_no_game() and self.permission(key) == "granted",
        )

    def _emit(self, event: dict) -> None:
        if self._queue is None:
            return
        try:
            self._queue.put_nowait(event)
        except Exception:
            pass

    def practice(self, key: str) -> Optional[dict]:
        """Practise a specific skill once. Returns a result dict or None.

        Updates proficiency and practice count, awards XP (a larger one-off
        award the first time a skill is exercised, smaller after), logs the
        result with any undo token, and announces a first-time SKILL_LEARNED.
        """
        if key not in self._registry:
            return None
        if not self.stage_allows(key):
            return None

        skill = self._registry[key]
        ctx = self._make_ctx(key)
        if not skill.can_practice(ctx):
            return None

        try:
            result = skill.practice(ctx)
        except Exception as e:
            print(f"[skills] '{key}' practice error (non-fatal): {e}")
            return None

        if not isinstance(result, PracticeResult):
            return None

        first_time = False
        with self._lock:
            row = self._row(key)
            count = int(row.get("practice_count", 0) or 0)
            prof = float(row.get("proficiency", 0.0) or 0.0)
            first_time = count == 0
            if result.ok:
                prof = min(1.0, prof + SKILL_PROFICIENCY_PER_PRACTICE)
                count += 1
            conn = _conn(self._db_path)
            try:
                with conn:
                    conn.execute(
                        "UPDATE skills SET proficiency=?, practice_count=?, "
                        "last_practiced=?, first_practiced=COALESCE(first_practiced, ?) "
                        "WHERE skill_key=?",
                        (prof, count, _now_iso(),
                         _now_iso() if first_time else None, key),
                    )
                    conn.execute(
                        "INSERT INTO skill_log (skill_key, detail, real, undo_token, created_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            key,
                            (result.detail or "")[:300],
                            1 if result.real else 0,
                            json.dumps(result.undo_token) if result.undo_token else None,
                            _now_iso(),
                        ),
                    )
                    # What undo_all_real() can still put back is not counted and stays.
                    bounded.keep_newest(conn, "skill_log", bounded.PRACTICES,
                                        "NOT (COALESCE(real,0)=1 AND COALESCE(undone,0)=0 AND undo_token IS NOT NULL)")
            finally:
                conn.close()

        # XP: a real milestone the first time, a small drip thereafter.
        try:
            if result.ok:
                pts = XP_PER_SKILL_LEARNED if first_time else XP_PER_SKILL_PRACTICE
                self._state.add_xp(pts, reason=f"skill:{key}")
        except Exception as e:
            print(f"[skills] XP grant error for '{key}': {e}")

        if first_time and result.ok:
            self._emit({
                "type": "SKILL_LEARNED",
                "skill": key,
                "label": skill.label,
                "content": f"learned to {skill.label.lower()}",
                "timestamp": _now_iso(),
            })
            try:
                if self._mind is not None:
                    self._mind.store_self_memory(
                        f"I practised a new skill for the first time: {skill.label}.",
                        "PROCEDURAL",
                    )
            except Exception:
                pass

        return {
            "skill": key,
            "ok": result.ok,
            "detail": result.detail,
            "real": result.real,
            "first_time": first_time,
            "proficiency": self.proficiency(key),
        }

    def practice_one(self) -> Optional[dict]:
        """Pick one practisable skill and practise it. For the play tier.

        Biases toward less-practised skills so growth spreads evenly, and toward
        expressive skills early (a hatchling plays before it tidies). Returns the
        practice result, or None if nothing is practisable.
        """
        candidates = self.practisable_skills()
        if not candidates:
            return None
        # Weight: lower proficiency → more likely to be chosen (room to grow).
        weights = []
        for k in candidates:
            prof = self.proficiency(k)
            weights.append(max(0.1, 1.05 - prof))
        chosen = random.choices(candidates, weights=weights, k=1)[0]
        return self.practice(chosen)

    # ── Undo ────────────────────────────────────────────────────────────────

    def undo_all_real(self, skill_key: Optional[str] = None) -> int:
        """Reverse all not-yet-undone real actions (optionally for one skill).

        Used by the "put everything back" control. Walks the log newest-first,
        calls each skill's ``undo`` with its token, and marks successes. Returns
        the number reversed.
        """
        conn = _conn(self._db_path)
        try:
            if skill_key:
                rows = conn.execute(
                    "SELECT id, skill_key, undo_token FROM skill_log "
                    "WHERE real=1 AND undone=0 AND undo_token IS NOT NULL AND skill_key=? "
                    "ORDER BY id DESC",
                    (skill_key,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, skill_key, undo_token FROM skill_log "
                    "WHERE real=1 AND undone=0 AND undo_token IS NOT NULL "
                    "ORDER BY id DESC"
                ).fetchall()
        finally:
            conn.close()

        reversed_count = 0
        for r in rows:
            skill = self._registry.get(r["skill_key"])
            if not skill:
                continue
            try:
                token = json.loads(r["undo_token"])
            except Exception:
                continue
            ctx = self._make_ctx(r["skill_key"])
            try:
                if skill.undo(token, ctx):
                    reversed_count += 1
                    conn = _conn(self._db_path)
                    try:
                        with conn:
                            conn.execute(
                                "UPDATE skill_log SET undone=1 WHERE id=?", (r["id"],)
                            )
                    finally:
                        conn.close()
            except Exception as e:
                print(f"[skills] undo error for {r['skill_key']}: {e}")
        if reversed_count:
            print(f"[skills] Reversed {reversed_count} real action(s).")
        return reversed_count

    # ── Status / log (for UI) ──────────────────────────────────────────────────

    def status(self) -> list:
        """Per-skill status for the frontend skills panel."""
        out = []
        for key, skill in self._registry.items():
            row = self._row(key)
            out.append({
                "key": key,
                "label": skill.label,
                "description": skill.description,
                "needs_permission": skill.needs_permission,
                "interactive": skill.interactive,
                "available": self.stage_allows(key),
                "permission": row.get("permission"),
                "proficiency": round(float(row.get("proficiency", 0.0) or 0.0), 3),
                "practice_count": int(row.get("practice_count", 0) or 0),
                "last_practiced": row.get("last_practiced"),
            })
        return out

    def recent_log(self, limit: int = 30) -> list:
        conn = _conn(self._db_path)
        try:
            rows = conn.execute(
                "SELECT skill_key, detail, real, undone, created_at "
                "FROM skill_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
