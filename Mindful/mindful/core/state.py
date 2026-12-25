"""
state.py — Companion state management using SQLite.

Tables:
  companion_state  Single row storing species, name, fatigue, mood, hatch status,
                   session count, XP/level, and developmental stage.
  session_log      One row per Mindful session — timestamps, memory count.
  hatch_profile    Accumulated personality signal scores for species determination.
  companion_progression  Single row with the chapters after adolescence
                   (core/progression.py, core/progression_store.py).

All writes are synchronised through the CompanionState class.
The database is separate from MIND's database — Mindful owns it exclusively.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from mindful.core.config import (
    DB_PATH,
    XP_BASE,
    XP_GROWTH,
    XP_PER_HATCH,
    XP_PER_MEMORY,
    XP_PER_SESSION,
)
from mindful.core import bounded, growth, progression, progression_store

# ── DDL ───────────────────────────────────────────────────────────────────────

_CREATE_COMPANION_STATE = """
CREATE TABLE IF NOT EXISTS companion_state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    species         TEXT    DEFAULT NULL,
    name            TEXT    DEFAULT NULL,
    hatch_date      TEXT    DEFAULT NULL,
    fatigue         INTEGER DEFAULT 0,
    mood            TEXT    DEFAULT 'curious',
    is_hatched      INTEGER DEFAULT 0,
    session_count   INTEGER DEFAULT 0,
    created_at      TEXT    NOT NULL
);
"""

_CREATE_SESSION_LOG = """
CREATE TABLE IF NOT EXISTS session_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    start_time      TEXT    NOT NULL,
    end_time        TEXT,
    memory_count    INTEGER DEFAULT 0,
    reflect_count   INTEGER DEFAULT 0
);
"""

_CREATE_HATCH_PROFILE = """
CREATE TABLE IF NOT EXISTS hatch_profile (
    species         TEXT    PRIMARY KEY,
    score           REAL    DEFAULT 0.0,
    last_updated    TEXT    NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_connection(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


class CompanionState:
    """
    Thread-safe companion state manager.

    Loads from / saves to DB_PATH on every call. Uses a reentrant lock
    to serialise writes from the perception loop and the API layer.
    """

    def __init__(self, db_path: str = DB_PATH):
        self._db_path = db_path
        self._lock = threading.RLock()
        self._session_id: Optional[int] = None
        self._session_memory_count: int = 0
        self._session_reflect_count: int = 0
        self._session_start: str = _now_iso()
        # Optional event queue for pushing LEVEL_UP / STAGE_UP / XP_GAINED
        # notifications. Bound after construction via ``bind_event_queue``;
        # never required.
        self._event_queue = None
        self._initialise_db()
        self._ensure_state_row()
        self._migrate_xp_columns()
        self._ensure_progression()
        self._close_dangling_sessions()

    def bind_event_queue(self, q) -> None:
        """Attach the perception event queue so XP/stage grants can emit events.

        Done after construction because the queue is built by ``app.py``
        a few lines after ``CompanionState()``.
        """
        self._event_queue = q

    def _initialise_db(self) -> None:
        conn = _get_connection(self._db_path)
        try:
            with conn:
                conn.execute(_CREATE_COMPANION_STATE)
                conn.execute(_CREATE_SESSION_LOG)
                conn.execute(_CREATE_HATCH_PROFILE)
        finally:
            conn.close()

    def _ensure_state_row(self) -> None:
        """Create the singleton companion_state row if absent."""
        conn = _get_connection(self._db_path)
        try:
            with conn:
                existing = conn.execute(
                    "SELECT id FROM companion_state WHERE id=1"
                ).fetchone()
                if not existing:
                    conn.execute(
                        "INSERT INTO companion_state (id, created_at) VALUES (1, ?)",
                        (_now_iso(),),
                    )
        finally:
            conn.close()

    def _migrate_xp_columns(self) -> None:
        """Additively add XP/level/stage columns to companion_state.

        SQLite's ``ALTER TABLE ... ADD COLUMN`` is idempotent via a
        PRAGMA check, so this is safe to re-run on every startup.
        """
        wanted = {
            "xp":            "INTEGER DEFAULT 0",
            "level":         "INTEGER DEFAULT 1",
            "xp_total":      "INTEGER DEFAULT 0",   # lifetime (never decreases)
            "xp_to_next":    "INTEGER DEFAULT %d" % XP_BASE,
            # ── Developmental stage (see core/growth.py) ──────────────────
            "stage":         "TEXT DEFAULT 'embryo'",
            "stage_index":   "INTEGER DEFAULT 0",
            # ── Emergence / naming bookkeeping ────────────────────────────
            # awaiting_name: emergence happened, the being is waiting for the
            #   user to either name it or let it name itself.
            # named_by: 'user' | 'self' | NULL — provenance of the name.
            "awaiting_name": "INTEGER DEFAULT 0",
            "named_by":      "TEXT DEFAULT NULL",
            "proposed_name": "TEXT DEFAULT NULL",   # the being's own suggestion
            # ── Sprite position persistence ───────────────────────────────
            # Soft hint so the sprite respawns near its last location.
            # NULL = use the frontend default (screen centre).
            "sprite_x":      "REAL DEFAULT NULL",
            "sprite_facing": "TEXT DEFAULT 'right'",
        }
        conn = _get_connection(self._db_path)
        try:
            existing = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(companion_state)")
            }
            with conn:
                for col, ddl in wanted.items():
                    if col not in existing:
                        conn.execute(
                            f"ALTER TABLE companion_state ADD COLUMN {col} {ddl}"
                        )
                # Make sure any row that pre-dates this migration has sane
                # defaults (SQLite ALTER fills DEFAULT for new rows only).
                conn.execute(
                    "UPDATE companion_state "
                    "SET xp=COALESCE(xp,0), "
                    "    level=COALESCE(level,1), "
                    "    xp_total=COALESCE(xp_total,0), "
                    "    xp_to_next=COALESCE(xp_to_next,?), "
                    "    stage=COALESCE(stage,'embryo'), "
                    "    stage_index=COALESCE(stage_index,0), "
                    "    awaiting_name=COALESCE(awaiting_name,0) "
                    "WHERE id=1",
                    (XP_BASE,),
                )
        finally:
            conn.close()
        # Reconcile the stored stage with lifetime XP. Self-heals any row whose
        # stage drifted from its XP (older DBs, manual edits) and ensures
        # `stage` is authoritative on every startup. Done outside the migration
        # connection because it opens its own.
        self._reconcile_stage()

    def _reconcile_stage(self) -> None:
        """Make the stored stage authoritative against lifetime XP.

        Stage is a pure function of ``xp_total`` (see core/growth.py). On
        startup we recompute it and write it back so the column can be trusted
        by the UI and prompts without re-deriving it everywhere. Never lowers
        a being's stage below what its XP earns — XP only rises, so neither
        does stage.
        """
        row = self.get()
        xp_total = int(row.get("xp_total", 0) or 0)
        stage = growth.stage_for_xp(xp_total)
        if (
            row.get("stage") != stage.key
            or int(row.get("stage_index", 0) or 0) != stage.index
        ):
            self._update(stage=stage.key, stage_index=stage.index)

    # ── Chapters after adolescence ────────────────────────────────────────────
    # Separate from the stages above: they grant no capability and no permission.
    # What counts, and where that is recorded: docs/progression.md.

    def _progression_change(self, action):
        """Run action(connection) as one transaction."""
        with self._lock:
            conn = _get_connection(self._db_path)
            try:
                with progression_store.transaction(conn):
                    return action(conn)
            finally:
                conn.close()

    def _ensure_progression(self) -> None:
        """A progression that can't be read must not keep the companion from starting."""
        try:
            self._progression_change(progression_store.ensure)
        except (progression_store.Unavailable, sqlite3.Error) as e:
            print(f"[state] Progression unavailable, left as it is: {e}")

    def progression(self) -> Optional[progression.State]:
        """The stored state, or None when it can't be trusted. For use inside
        Mindful: it holds the generation token. Writes nothing."""
        try:
            conn = _get_connection(self._db_path)
            try:
                return progression_store.load(conn)
            finally:
                conn.close()
        except (progression_store.Unavailable, sqlite3.Error):
            return None

    def record_completion(self, completion: progression.Completion) -> progression.Transition:
        """Count one trusted, completed interaction of today (UTC), or refuse it.
        Raises progression_store.Unavailable when the stored state can't be trusted.
        Never for an API payload, given XP or something Mindful did by itself."""
        return self._progression_change(lambda conn: progression_store.record(conn, completion))

    def begin_completion(self, kind: progression.Kind) -> Optional[tuple]:
        """Before the work: which companion, on which day. None when it can't count
        today (any more), so that most conversations write nothing. Something
        erased before finish_completion() closes this day, also when that call
        comes after midnight."""
        now, today = self.progression(), progression_store.utc_today()
        if now is None:
            return None
        event = progression.Completion(now.generation, today, kind, progression.Outcome.COMPLETE)
        return (now.generation, today, kind) if progression.apply(now, event, today=today).accepted else None

    def finish_completion(self, begun: Optional[tuple]) -> bool:
        """After the work, only when it succeeded. Checks everything again. Never
        raises: a chapter is not worth a conversation."""
        if begun is None:
            return False
        try:
            result = self.record_completion(progression.Completion(*begun, progression.Outcome.COMPLETE))
        except (progression_store.Unavailable, sqlite3.Error, ValueError) as e:
            print(f"[state] Completion not counted: {type(e).__name__}")
            return False
        if self._event_queue is not None and (result.chapters_gained or result.eligible_gained):
            labels = {c.id: c.label for c in progression.CHAPTERS}
            self._event_queue.put({
                "type": "CHAPTER",
                "content": "",
                "chapter_label": labels[result.chapters_gained[-1]] if result.chapters_gained else None,
                "milestones": [progression_store.MILESTONES[e][0] for e in result.eligible_gained],
                "timestamp": _now_iso(),
            })
        return result.accepted

    def forget_progression_evidence(self) -> None:
        """Drop the counters that could go back to something erased. Chapters and
        eligibility stay, and nothing more counts today."""
        self._progression_change(progression_store.forget)

    # ── Sprite position ───────────────────────────────────────────────────────

    def get_sprite_position(self) -> dict:
        """Return the last persisted sprite position hint.

        Returns a dict with keys ``x`` (float or None), ``facing`` (str).
        None means no position has been saved yet — the frontend should use
        its own default (screen centre).
        """
        state = self.get()
        return {
            "x": state.get("sprite_x"),
            "facing": state.get("sprite_facing") or "right",
        }

    def set_sprite_position(self, x: float, facing: str) -> None:
        """Persist the sprite's viewport X and facing direction.

        Called by the API on every position report from the frontend.
        Lightweight — just a single column update on the singleton row.
        """
        facing = facing.lower() if facing else "right"
        if facing not in ("left", "right"):
            facing = "right"
        self._update(sprite_x=x, sprite_facing=facing)

    # ── Read ──────────────────────────────────────────────────────────────────

    def get(self) -> dict:
        """Return the current state as a plain dict."""
        conn = _get_connection(self._db_path)
        try:
            row = conn.execute(
                "SELECT * FROM companion_state WHERE id=1"
            ).fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()

    @property
    def is_hatched(self) -> bool:
        return bool(self.get().get("is_hatched", 0))

    @property
    def species(self) -> Optional[str]:
        return self.get().get("species")

    @property
    def name(self) -> Optional[str]:
        return self.get().get("name")

    @property
    def fatigue(self) -> int:
        return int(self.get().get("fatigue", 0))

    @property
    def mood(self) -> str:
        return self.get().get("mood", "curious")

    @property
    def session_count(self) -> int:
        return int(self.get().get("session_count", 0))

    @property
    def xp(self) -> int:
        return int(self.get().get("xp", 0))

    @property
    def level(self) -> int:
        return int(self.get().get("level", 1))

    @property
    def xp_total(self) -> int:
        """Lifetime XP earned — never decreases on level-up."""
        return int(self.get().get("xp_total", 0))

    @property
    def xp_to_next(self) -> int:
        """XP required for the *current* level to advance."""
        return int(self.get().get("xp_to_next", XP_BASE))

    # ── Developmental stage ───────────────────────────────────────────────────

    @property
    def stage(self) -> str:
        """Current stage key, derived from lifetime XP (authoritative)."""
        return growth.stage_for_xp(self.xp_total).key

    @property
    def stage_index(self) -> int:
        return growth.stage_for_xp(self.xp_total).index

    def can(self, capability: str) -> bool:
        """True if the being has unlocked ``capability`` at its current stage.

        The single gate the rest of the system reads. Cheaper than building a
        full snapshot when only one yes/no answer is needed.
        """
        return growth.has_capability(self.xp_total, capability)

    def growth_snapshot(self) -> dict:
        """UI/prompt-friendly description of the current developmental stage."""
        snap = growth.growth_snapshot(self.xp_total, self.level)
        row = self.get()
        snap["awaiting_name"] = bool(row.get("awaiting_name", 0))
        snap["named_by"] = row.get("named_by")
        snap["proposed_name"] = row.get("proposed_name")
        snap["is_hatched"] = bool(row.get("is_hatched", 0))
        snap["progression"] = progression_store.snapshot(self.progression())
        return snap

    # ── Emergence / naming ────────────────────────────────────────────────────

    def begin_naming(self, proposed_name: str) -> None:
        """Flag that the being has emerged and awaits a name.

        ``proposed_name`` is the being's own suggestion, offered so the user
        can either accept it ("let it name itself") or supply their own.
        """
        self._update(awaiting_name=1, proposed_name=(proposed_name or "")[:64])

    def resolve_name(self, name: str, by: str) -> None:
        """Settle the being's name and clear the awaiting-name flag.

        ``by`` is 'user' or 'self', recorded as provenance.
        """
        name = (name or "").strip()[:64]
        by = by if by in ("user", "self") else "user"
        if not name:
            return
        self._update(name=name, named_by=by, awaiting_name=0)
        print(f"[state] Named '{name}' (by {by}).")

    # ── Levelling mechanics ───────────────────────────────────────────────────

    @staticmethod
    def xp_required_for_level(level: int) -> int:
        """XP needed to go from ``level`` to ``level + 1``.

        Uses a geometric curve: ``XP_BASE * XP_GROWTH ** (level - 1)``.
        Level 1 → 2 costs exactly ``XP_BASE``; each subsequent level
        costs ``XP_GROWTH`` × the previous. Rounded to the nearest
        integer so the UI never has to deal with fractions.
        """
        level = max(1, int(level))
        return int(round(XP_BASE * (XP_GROWTH ** (level - 1))))

    def xp_snapshot(self) -> dict:
        """Return a UI-friendly XP snapshot.

        Shape:
            {
              "xp": int,             # progress into current level
              "xp_to_next": int,     # total needed at current level
              "xp_fraction": float,  # 0.0–1.0 progress bar value
              "level": int,
              "xp_total": int,       # lifetime XP
            }
        """
        row = self.get()
        xp_cur = int(row.get("xp", 0))
        xp_need = int(row.get("xp_to_next") or XP_BASE)
        lvl = int(row.get("level", 1))
        lifetime = int(row.get("xp_total", 0))
        frac = 0.0 if xp_need <= 0 else max(0.0, min(1.0, xp_cur / xp_need))
        return {
            "xp": xp_cur,
            "xp_to_next": xp_need,
            "xp_fraction": round(frac, 4),
            "level": lvl,
            "xp_total": lifetime,
        }

    def add_xp(self, points: int, *, reason: Optional[str] = None) -> dict:
        """Grant XP to the companion, rolling over levels and stages as needed.

        Parameters
        ----------
        points : int
            Amount to add. Non-positive values are silently ignored so
            that call sites can pass speculative values without guarding.
        reason : str, optional
            Short tag used only for logging (e.g. "memory", "belief",
            "session", "document:report.pdf"). Not stored — XP awards
            are transient, only the totals persist.

        Returns
        -------
        dict
            ``{
                "gained": int, "leveled_up": bool, "levels_gained": int,
                "new_level": int, "xp": int, "xp_to_next": int,
                "xp_total": int, "reason": str | None,
                "stage_advanced": bool, "stage": str, "unlocked": list[str]
             }``

        Handles multi-level jumps (a document feed can hand out hundreds of
        XP and span two levels) and detects stage transitions, which unlock
        new capabilities (see core/growth.py).
        """
        try:
            points = int(points)
        except (TypeError, ValueError):
            points = 0

        if points <= 0:
            snap = self.xp_snapshot()
            return {
                "gained": 0,
                "leveled_up": False,
                "levels_gained": 0,
                "new_level": snap["level"],
                "xp": snap["xp"],
                "xp_to_next": snap["xp_to_next"],
                "xp_total": snap["xp_total"],
                "reason": reason,
                "stage_advanced": False,
                "stage": growth.stage_for_xp(snap["xp_total"]).key,
                "unlocked": [],
            }

        with self._lock:
            row = self.get()
            xp_cur = int(row.get("xp", 0))
            lvl = max(1, int(row.get("level", 1)))
            lifetime = int(row.get("xp_total", 0))
            old_lifetime = lifetime  # snapshot for stage-transition detection

            xp_cur += points
            lifetime += points
            levels_gained = 0

            # Roll over as many levels as the new pool affords. A hard
            # cap guards against a pathological tuning mistake turning
            # this into an infinite loop.
            for _ in range(1000):
                need = self.xp_required_for_level(lvl)
                if xp_cur < need:
                    break
                xp_cur -= need
                lvl += 1
                levels_gained += 1

            new_need = self.xp_required_for_level(lvl)

            # ── Stage transition ──────────────────────────────────────────
            # Stage is a pure function of lifetime XP. Detect whether this
            # grant crossed one or more stage thresholds; if so, persist the
            # new stage and remember what to announce after the lock releases.
            old_stage = growth.stage_for_xp(old_lifetime)
            new_stage = growth.stage_for_xp(lifetime)
            stage_advanced = new_stage.index > old_stage.index
            unlocked = (
                growth.newly_unlocked(old_lifetime, lifetime)
                if stage_advanced else []
            )

            update_kwargs = dict(
                xp=xp_cur,
                level=lvl,
                xp_total=lifetime,
                xp_to_next=new_need,
            )
            if stage_advanced:
                update_kwargs["stage"] = new_stage.key
                update_kwargs["stage_index"] = new_stage.index
            self._update(**update_kwargs)

        leveled = levels_gained > 0
        if stage_advanced:
            print(
                f"[growth] Stage advanced: {old_stage.key} → {new_stage.key} "
                f"(lifetime {lifetime}). Unlocked: "
                f"{', '.join(unlocked) or 'nothing new'}"
            )
        if leveled:
            print(
                f"[xp] +{points} ({reason or 'unspecified'}) → "
                f"level {lvl} (total {lifetime})"
            )

        result = {
            "gained": points,
            "leveled_up": leveled,
            "levels_gained": levels_gained,
            "new_level": lvl,
            "xp": xp_cur,
            "xp_to_next": new_need,
            "xp_total": lifetime,
            "reason": reason,
            "stage_advanced": stage_advanced,
            "stage": new_stage.key,
            "unlocked": unlocked,
        }

        # Fan out to the event stream so the frontend lights up in real
        # time. STAGE_UP is the headline of headlines (the being grew a whole
        # phase); LEVEL_UP is a gold bubble + pulse; XP_GAINED is background
        # telemetry used to nudge the XP bar.
        q = self._event_queue
        if q is not None:
            try:
                if stage_advanced:
                    q.put_nowait({
                        "type": "STAGE_UP",
                        "content": f"{new_stage.label}",
                        "stage": new_stage.key,
                        "stage_label": new_stage.label,
                        "stage_index": new_stage.index,
                        "stage_blurb": new_stage.blurb,
                        "unlocked": unlocked,
                        "unlocked_labels": [
                            growth.CAPABILITY_LABELS.get(c, c) for c in unlocked
                        ],
                        "reason": reason or "",
                        "timestamp": _now_iso(),
                    })
                if leveled:
                    q.put_nowait({
                        "type": "LEVEL_UP",
                        "content": f"Level {lvl}",
                        "level": lvl,
                        "levels_gained": levels_gained,
                        "reason": reason or "",
                        "timestamp": _now_iso(),
                    })
                q.put_nowait({
                    "type": "XP_GAINED",
                    "content": f"+{points} XP",
                    "gained": points,
                    "xp": xp_cur,
                    "xp_to_next": new_need,
                    "level": lvl,
                    "reason": reason or "",
                    "timestamp": _now_iso(),
                })
            except Exception:
                # Queue errors must never break state writes.
                pass

        return result

    # ── Write ─────────────────────────────────────────────────────────────────

    def _update(self, **kwargs) -> None:
        """Update one or more columns in companion_state."""
        if not kwargs:
            return
        with self._lock:
            cols = ", ".join(f"{k}=?" for k in kwargs)
            vals = list(kwargs.values())
            conn = _get_connection(self._db_path)
            try:
                with conn:
                    conn.execute(
                        f"UPDATE companion_state SET {cols} WHERE id=1", vals
                    )
            finally:
                conn.close()

    def increment_session(self) -> None:
        """Increment session count and open a new session_log entry.

        Also resets fatigue to 0. Fatigue is a within-session resource:
        it accumulates as the being thinks, observes, and converses, and is
        fully cleared by deep sleep. Without this reset, persisted fatigue
        from a session that ended without a sleep would carry forward into
        the next session — the being would appear tired before saying a word.
        """
        with self._lock:
            state = self.get()
            new_count = int(state.get("session_count", 0)) + 1
            self._update(session_count=new_count, fatigue=0)
            # Open session log
            conn = _get_connection(self._db_path)
            try:
                with conn:
                    cur = conn.execute(
                        "INSERT INTO session_log (start_time) VALUES (?)",
                        (_now_iso(),),
                    )
                    self._session_id = cur.lastrowid
                    bounded.keep_newest(conn, "session_log", bounded.SESSIONS)      # the count is kept apart
            finally:
                conn.close()
            self._session_start = _now_iso()
            self._session_memory_count = 0
            self._session_reflect_count = 0

    def _close_dangling_sessions(self) -> None:
        """Close any session_log rows that have no end_time from a prior run.

        This covers the case where the app was killed (SIGKILL, power loss, etc.)
        before close_session() could run. Without this, those sessions accumulate
        with NULL end_times and never award their session XP.

        Each dangling session is stamped with the current time and receives the
        normal XP_PER_SESSION bonus — the companion did the work, it earns the XP.
        """
        conn = _get_connection(self._db_path)
        try:
            rows = conn.execute(
                "SELECT id FROM session_log WHERE end_time IS NULL"
            ).fetchall()
        finally:
            conn.close()

        if not rows:
            return

        now = _now_iso()
        conn = _get_connection(self._db_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE session_log SET end_time=? WHERE end_time IS NULL",
                    (now,),
                )
        finally:
            conn.close()

        count = len(rows)
        print(f"[state] Closed {count} dangling session(s) from prior run.")

        # Award session XP for each unclosed session
        for _ in rows:
            try:
                self.add_xp(XP_PER_SESSION, reason="session_close_recovery")
            except Exception as e:
                print(f"[state] Session XP recovery grant failed: {e}")

    def close_session(self) -> None:
        """Close the current session_log entry and grant the session XP bonus.

        Session XP is a steady, predictable drip — the reward for simply
        showing up and spending time with Mindful. Memory-derived XP
        fires continuously throughout the session; this is the capstone.
        """
        if self._session_id is None:
            return
        with self._lock:
            conn = _get_connection(self._db_path)
            try:
                with conn:
                    conn.execute(
                        """UPDATE session_log
                           SET end_time=?, memory_count=?, reflect_count=?
                           WHERE id=?""",
                        (
                            _now_iso(),
                            self._session_memory_count,
                            self._session_reflect_count,
                            self._session_id,
                        ),
                    )
            finally:
                conn.close()
        try:
            self.add_xp(XP_PER_SESSION, reason="session_close")
        except Exception as e:
            print(f"[state] session XP grant failed: {e}")

    def add_fatigue(self, points: int) -> None:
        with self._lock:
            current = self.fatigue
            self._update(fatigue=min(100, current + points))

    def reset_fatigue(self) -> None:
        self._update(fatigue=0)

    def set_fatigue(self, value: int) -> None:
        """Set fatigue to exact value, clamped 0-100."""
        value = max(0, min(100, value))
        self._update(fatigue=value)

    def reduce_fatigue(self, points: int) -> None:
        with self._lock:
            current = self.fatigue
            self._update(fatigue=max(0, current - points))

    def set_mood(self, mood: str) -> None:
        self._update(mood=mood)

    def set_name(self, name: str) -> None:
        """Update companion name in state database."""
        self._update(name=name)

    def hatch(self, species: str, name: str) -> None:
        """Record the hatch event with an immediate name.

        Retained for compatibility and for the "let it name itself instantly"
        path. Most emergences now go through ``emerge`` + ``resolve_name`` so
        the user can choose the name. Grants the large hatch XP bonus.
        """
        self._update(
            species=species,
            name=name,
            is_hatched=1,
            hatch_date=_now_iso(),
            mood="curious",
            awaiting_name=0,
        )
        try:
            self.add_xp(XP_PER_HATCH, reason=f"hatched:{species}")
        except Exception as e:
            # Don't let XP bookkeeping block the hatch itself.
            print(f"[state] hatch XP grant failed: {e}")

    def emerge(self, species: str, proposed_name: str) -> None:
        """Record an emergence (the egg becoming a creature) pending naming.

        Unlike ``hatch`` — which names the being immediately — emergence sets
        the species and flags the being as awaiting a name. The user may then
        either name it themselves or let it keep the name it proposed for
        itself (``proposed_name``). The hatch XP bonus is granted here because
        the transformation has happened; only the name is still open.
        """
        self._update(
            species=species,
            is_hatched=1,
            hatch_date=_now_iso(),
            mood="curious",
            awaiting_name=1,
            proposed_name=(proposed_name or "")[:64],
        )
        try:
            self.add_xp(XP_PER_HATCH, reason=f"emerged:{species}")
        except Exception as e:
            print(f"[state] emerge XP grant failed: {e}")

    def increment_memory_count(self) -> None:
        """Record a new memory and award per-memory XP.

        Called once per MIND memory write that Mindful initiated. The
        XP award is small (``XP_PER_MEMORY``) because these events are
        frequent — a long conversation can produce dozens.
        """
        with self._lock:
            self._session_memory_count += 1
        try:
            self.add_xp(XP_PER_MEMORY, reason="memory")
        except Exception as e:
            print(f"[state] memory XP grant failed: {e}")

    def increment_reflect_count(self) -> None:
        with self._lock:
            self._session_reflect_count += 1

    # ── Hatch profile ─────────────────────────────────────────────────────────

    def update_hatch_scores(self, scores: dict) -> None:
        """Persist accumulated species scores to the hatch_profile table."""
        with self._lock:
            conn = _get_connection(self._db_path)
            try:
                with conn:
                    for species, score in scores.items():
                        existing = conn.execute(
                            "SELECT score FROM hatch_profile WHERE species=?",
                            (species,),
                        ).fetchone()
                        if existing is None:
                            conn.execute(
                                "INSERT INTO hatch_profile (species, score, last_updated) "
                                "VALUES (?, ?, ?)",
                                (species, score, _now_iso()),
                            )
                        else:
                            conn.execute(
                                "UPDATE hatch_profile SET score=?, last_updated=? "
                                "WHERE species=?",
                                (existing["score"] + score, _now_iso(), species),
                            )
            finally:
                conn.close()

    def get_hatch_scores(self) -> dict:
        """Return accumulated hatch profile scores."""
        conn = _get_connection(self._db_path)
        try:
            rows = conn.execute("SELECT species, score FROM hatch_profile").fetchall()
            return {r["species"]: r["score"] for r in rows}
        finally:
            conn.close()

    # ── Session info ──────────────────────────────────────────────────────────

    @property
    def session_id(self) -> Optional[int]:
        return self._session_id

    def session_minutes(self) -> int:
        """Return how many minutes the current session has been running."""
        try:
            start = datetime.fromisoformat(self._session_start)
            now = datetime.now(timezone.utc)
            # Handle naive datetimes
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            delta = now - start
            return int(delta.total_seconds() / 60)
        except Exception:
            return 0
