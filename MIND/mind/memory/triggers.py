"""
triggers.py — Event-triggered automatic reflection for MIND (V2).

Three conditions can raise a pending_reflection flag in the system_state table:

  1. Memory threshold  — total ACTIVE memories reaches or exceeds 15.
  2. Conflict accumulation — accumulated conflict detections this session
                             reaches or exceeds 3.
  3. Semantic drift   — average cosine similarity of the most recent 10
                        memories versus the oldest 10 falls below 0.35,
                        indicating the conversation has shifted topic so
                        much that old memories may be stale.

When any condition fires, the flag ``pending_reflection = '1'`` is written
to system_state and the caller (main.py) is notified.  The flag is cleared
when reflection actually runs via ``record_reflection_timestamp()``.

Public API
----------
check_reflection_triggers(db_path, new_conflict_count=0) -> list[str]
    Evaluate all three conditions and return a list of trigger names that
    fired.  Side-effect: writes pending_reflection='1' if any fired.

record_reflection_timestamp(db_path) -> None
    Write last_reflection_at and clear pending_reflection + conflict_count.

get_pending_reflection(db_path) -> bool
    Return True if pending_reflection is set.
"""

from __future__ import annotations

from datetime import datetime, timezone

from mind.core.schema import get_connection

# ── Thresholds ────────────────────────────────────────────────────────────────

MEMORY_THRESHOLD = 15          # total ACTIVE non-IDENTITY memories
CONFLICT_THRESHOLD = 3         # accumulated conflict detections per session
DRIFT_THRESHOLD = 0.35         # avg cosine similarity (recent vs old)
DRIFT_SAMPLE_SIZE = 10         # memories per sample window

# ── System-state keys ─────────────────────────────────────────────────────────

_KEY_PENDING = "pending_reflection"
_KEY_LAST_REFLECT = "last_reflection_at"
_KEY_CONFLICT_COUNT = "conflict_count"
_KEY_MEM_BASELINE = "memories_at_last_reflection"   # count stored after each reflection
_KEY_DRIFT_CENTROID = "last_reflection_centroid"    # JSON centroid stored after each reflection


# ── Low-level state helpers ───────────────────────────────────────────────────


def _now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _get_state(db_path: str, key: str) -> str | None:
    """
    Read a value from system_state by key.

    Args:
        db_path: Path to the SQLite database.
        key: The state key to look up.

    Returns:
        str or None if the key does not exist.
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM system_state WHERE key=?", (key,)
        ).fetchone()
        return row["value"] if row else None
    finally:
        conn.close()


def _set_state(db_path: str, key: str, value: str) -> None:
    """
    Write (upsert) a key-value pair into system_state.

    Args:
        db_path: Path to the SQLite database.
        key: The state key.
        value: The value to store.
    """
    now = _now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, value, now),
            )
    finally:
        conn.close()


# ── Trigger condition checkers ────────────────────────────────────────────────


def _check_memory_threshold(db_path: str) -> bool:
    """
    Return True if new ACTIVE non-IDENTITY memories since last reflection >= MEMORY_THRESHOLD.

    Uses the baseline count stored at the time of the last reflection so that
    the trigger counts fresh memories rather than the ever-growing total.  If
    no baseline has been stored yet (first run), falls back to counting all
    active memories.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        bool: True if the threshold is met or exceeded.
    """
    baseline_str = _get_state(db_path, _KEY_MEM_BASELINE)
    baseline = int(baseline_str) if baseline_str and baseline_str.isdigit() else 0

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM memories WHERE status='ACTIVE' AND type != 'IDENTITY'"
        ).fetchone()
        return (row[0] - baseline) >= MEMORY_THRESHOLD
    finally:
        conn.close()


def _check_conflict_accumulation(db_path: str, new_conflict_count: int) -> bool:
    """
    Return True if the running conflict tally meets or exceeds CONFLICT_THRESHOLD.

    Adds *new_conflict_count* to the stored tally before checking.

    Args:
        db_path: Path to the SQLite database.
        new_conflict_count: Number of new conflicts detected in the current turn.

    Returns:
        bool: True if threshold met or exceeded.
    """
    if new_conflict_count <= 0:
        stored = _get_state(db_path, _KEY_CONFLICT_COUNT)
        total = int(stored) if stored and stored.isdigit() else 0
        return total >= CONFLICT_THRESHOLD

    stored = _get_state(db_path, _KEY_CONFLICT_COUNT)
    current = int(stored) if stored and stored.isdigit() else 0
    updated = current + new_conflict_count
    _set_state(db_path, _KEY_CONFLICT_COUNT, str(updated))
    return updated >= CONFLICT_THRESHOLD


def _check_semantic_drift(db_path: str) -> bool:
    """
    Return True if recent memories have drifted semantically from the last
    reflection baseline.

    When a stored ``last_reflection_centroid`` exists in system_state (written
    by ``record_reflection_timestamp``), the current centroid of the most recent
    DRIFT_SAMPLE_SIZE memories is compared against that stored baseline.  This
    ensures the trigger resets cleanly after each reflection.

    Falls back to comparing the most-recent DRIFT_SAMPLE_SIZE memories against
    the oldest DRIFT_SAMPLE_SIZE memories when no stored baseline exists (e.g.
    first run before any reflection has occurred).

    Requires at least DRIFT_SAMPLE_SIZE recent memories; returns False if there
    is insufficient data.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        bool: True if semantic drift exceeds the threshold.
    """
    import json

    try:
        from mind.retrieval.embedder import cosine_similarity, load_embedding
    except ImportError:
        return False

    conn = get_connection(db_path)
    try:
        # Fetch most recent sample
        recent_rows = conn.execute(
            """
            SELECT id FROM memories
            WHERE status='ACTIVE' AND type != 'IDENTITY'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (DRIFT_SAMPLE_SIZE,),
        ).fetchall()
        # Fetch oldest sample (used only for the no-baseline fallback path)
        old_rows = conn.execute(
            """
            SELECT id FROM memories
            WHERE status='ACTIVE' AND type != 'IDENTITY'
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (DRIFT_SAMPLE_SIZE,),
        ).fetchall()
    finally:
        conn.close()

    if len(recent_rows) < DRIFT_SAMPLE_SIZE:
        return False

    def _centroid(ids) -> list[float] | None:
        vecs = []
        for row in ids:
            v = load_embedding(db_path, row["id"])
            if v is not None:
                vecs.append(v)
        if not vecs:
            return None
        dim = len(vecs[0])
        centroid = [sum(v[i] for v in vecs) / len(vecs) for i in range(dim)]
        return centroid

    recent_centroid = _centroid(recent_rows)
    if recent_centroid is None:
        return False

    # Primary path: compare against stored reflection baseline centroid
    stored_str = _get_state(db_path, _KEY_DRIFT_CENTROID)
    if stored_str:
        try:
            baseline_centroid = json.loads(stored_str)
            sim = cosine_similarity(recent_centroid, baseline_centroid)
            return sim < DRIFT_THRESHOLD
        except Exception:
            pass  # corrupted state — fall through to the fallback

    # Fallback (no stored baseline yet): compare recent vs oldest memories
    if len(old_rows) < DRIFT_SAMPLE_SIZE:
        return False

    # Check for overlap — if recent and old are the same memories, no drift
    recent_ids = {r["id"] for r in recent_rows}
    old_ids = {r["id"] for r in old_rows}
    if recent_ids == old_ids:
        return False

    old_centroid = _centroid(old_rows)
    if old_centroid is None:
        return False

    sim = cosine_similarity(recent_centroid, old_centroid)
    return sim < DRIFT_THRESHOLD


# ── Public API ────────────────────────────────────────────────────────────────


def check_reflection_triggers(
    db_path: str,
    new_conflict_count: int = 0,
) -> list[str]:
    """
    Evaluate all three trigger conditions and flag pending reflection if any fire.

    Checks in priority order:
      1. memory_threshold  — fast SQL COUNT query
      2. conflict_count    — state table lookup + optional increment
      3. semantic_drift    — embedding centroid comparison (slowest)

    Side-effects:
      - If any trigger fires: sets pending_reflection='1' in system_state.
      - If new_conflict_count > 0: increments conflict_count in system_state.

    Args:
        db_path: Path to the SQLite database.
        new_conflict_count: Number of new conflict detections in the current
                            turn (added to the running tally).

    Returns:
        list[str]: Names of triggers that fired (empty list if none).
                   Possible values: 'memory_threshold', 'conflict_count',
                   'semantic_drift'.
    """
    fired: list[str] = []

    try:
        if _check_memory_threshold(db_path):
            fired.append("memory_threshold")
    except Exception:
        pass

    try:
        if _check_conflict_accumulation(db_path, new_conflict_count):
            fired.append("conflict_count")
    except Exception:
        pass

    try:
        if _check_semantic_drift(db_path):
            fired.append("semantic_drift")
    except Exception:
        pass

    if fired:
        _set_state(db_path, _KEY_PENDING, "1")

    return fired


def record_reflection_timestamp(db_path: str) -> None:
    """
    Mark a reflection as completed and reset all three trigger baselines.

    Must be called immediately after run_reflection() completes — in BOTH the
    ``/api/reflect`` endpoint and any inline auto-reflection path in the chat
    pipeline.

    Reset operations
    ----------------
    1. ``pending_reflection``         → '0'  (clears the pending flag)
    2. ``conflict_count``             → '0'  (fresh count for next session)
    3. ``memories_at_last_reflection`` → current ACTIVE non-IDENTITY count
       (so memory_threshold measures *new* memories from this point forward)
    4. ``last_reflection_centroid``   → centroid of the most recent
       DRIFT_SAMPLE_SIZE memories (so semantic_drift measures drift from the
       post-reflection topic baseline, not from session start)

    Args:
        db_path: Path to the SQLite database.
    """
    import json

    _set_state(db_path, _KEY_LAST_REFLECT, _now_iso())
    _set_state(db_path, _KEY_PENDING, "0")
    _set_state(db_path, _KEY_CONFLICT_COUNT, "0")

    # ── Reset 1: memory threshold baseline ────────────────────────────────────
    # Store the current total so _check_memory_threshold counts only memories
    # added *after* this reflection.
    try:
        conn = get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE status='ACTIVE' AND type != 'IDENTITY'"
            ).fetchone()
            _set_state(db_path, _KEY_MEM_BASELINE, str(row[0]))
        finally:
            conn.close()
    except Exception:
        pass

    # ── Reset 2: semantic drift baseline ──────────────────────────────────────
    # Compute the centroid of the most recent memories and store it so
    # _check_semantic_drift measures drift from the post-reflection topic, not
    # from session start.
    try:
        from mind.retrieval.embedder import load_embedding

        conn = get_connection(db_path)
        try:
            rows = conn.execute(
                """
                SELECT id FROM memories
                WHERE status='ACTIVE' AND type != 'IDENTITY'
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (DRIFT_SAMPLE_SIZE,),
            ).fetchall()
        finally:
            conn.close()

        vecs = []
        for row in rows:
            v = load_embedding(db_path, row["id"])
            if v is not None:
                vecs.append(v)

        if vecs:
            dim = len(vecs[0])
            centroid = [sum(v[i] for v in vecs) / len(vecs) for i in range(dim)]
            _set_state(db_path, _KEY_DRIFT_CENTROID, json.dumps(centroid))
    except Exception:
        pass


def get_pending_reflection(db_path: str) -> bool:
    """
    Return True if a reflection has been flagged as pending.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        bool: True if pending_reflection == '1'.
    """
    return _get_state(db_path, _KEY_PENDING) == "1"
