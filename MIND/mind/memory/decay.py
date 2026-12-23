"""
decay.py — Ebbinghaus-inspired memory decay system.

Runs once at session end. Applies an exponential forgetting curve to all
non-IDENTITY memories and executes lifecycle transitions when scores fall
below defined thresholds.

Decay formula:
    new_score = current_decay_score * e^(-rate * days_since_last_accessed)

Where `days` = (now - last_accessed).days and `rate` is source/type dependent.

Decay rates (lower = slower forgetting):
    USER_STATED      → 0.1   (user explicitly told us; high trust)
    DOC_EXTRACTED    → 0.15  (document facts; fairly stable)
    SYSTEM_INFERRED  → 0.2   (inferred; less certain, fades faster)
    type=SCHEMA      → 0.05  (consolidated summaries; very stable)
    type=IDENTITY    → 0.0   (never decays — hard contract)

Lifecycle transitions:
    ACTIVE  → ARCHIVED  when new_score < 0.3
    ARCHIVED → DELETED  when new_score < 0.1 AND source ≠ USER_STATED
    IDENTITY             → skipped entirely (immutability contract enforced here)
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

from mind.core.schema import get_connection

# ── Rate table ────────────────────────────────────────────────────────────────

_DECAY_RATES: dict[str, float] = {
    "USER_STATED": 0.1,
    "DOC_EXTRACTED": 0.15,
    "SYSTEM_INFERRED": 0.2,
}

_SCHEMA_RATE = 0.05       # Overrides source rate for SCHEMA type
_IDENTITY_RATE = 0.0      # Identity never decays (contract)

# Transition thresholds
_ARCHIVE_THRESHOLD = 0.3
_DELETE_THRESHOLD = 0.1


def _get_rate(mem_type: str, source: str) -> float:
    """
    Return the decay rate for a given memory type/source combination.

    Args:
        mem_type: Memory type string (EPISODIC, SEMANTIC, SCHEMA, IDENTITY).
        source: Memory source string (USER_STATED, DOC_EXTRACTED, SYSTEM_INFERRED).

    Returns:
        float: Decay rate per day.
    """
    if mem_type == "IDENTITY":
        return _IDENTITY_RATE
    if mem_type == "SCHEMA":
        return _SCHEMA_RATE
    return _DECAY_RATES.get(source, 0.1)


def _days_since(last_accessed_iso: str) -> float:
    """
    Compute fractional days elapsed since a given ISO 8601 timestamp.

    Args:
        last_accessed_iso: ISO 8601 datetime string.

    Returns:
        float: Days elapsed (minimum 0).
    """
    try:
        last = datetime.fromisoformat(last_accessed_iso)
        # Ensure both are timezone-aware
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        delta = now - last
        return max(0.0, delta.total_seconds() / 86400.0)
    except Exception:
        return 0.0


def _apply_formula(current_score: float, rate: float, days: float) -> float:
    """
    Apply the Ebbinghaus exponential decay formula.

    Formula: new_score = current * e^(-rate * days)

    Args:
        current_score: Current decay_score [0.0, 1.0].
        rate: Decay rate per day.
        days: Days elapsed since last access.

    Returns:
        float: New decay score.
    """
    return current_score * math.exp(-rate * days)


def _now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _audit(conn, event_type: str, memory_id: int, detail: str) -> None:
    """Write a single entry to the audit_log table."""
    conn.execute(
        "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
        (event_type, memory_id, detail, _now_iso()),
    )


# ── Public API ─────────────────────────────────────────────────────────────────


def apply_decay(db_path: str) -> dict:
    """
    Apply Ebbinghaus decay to all eligible memories and execute transitions.

    Processes:
      - All ACTIVE and ARCHIVED memories where type ≠ IDENTITY
      - Skips DELETED memories and all IDENTITY memories

    Transitions executed:
      - ACTIVE → ARCHIVED  if new_score < 0.3
      - ARCHIVED → DELETED if new_score < 0.1 AND source ≠ USER_STATED

    Args:
        db_path: Path to the SQLite database.

    Returns:
        dict with keys:
          "archived" — count of ACTIVE→ARCHIVED transitions
          "deleted"  — count of ARCHIVED→DELETED transitions
          "untouched" — count of memories processed with no status change
    """
    conn = get_connection(db_path)
    archived_count = 0
    deleted_count = 0
    untouched_count = 0

    try:
        # Fetch all non-IDENTITY, non-DELETED memories
        rows = conn.execute(
            """
            SELECT id, type, source, decay_score, status, last_accessed
            FROM memories
            WHERE type != 'IDENTITY' AND status != 'DELETED'
            """
        ).fetchall()

        with conn:
            for row in rows:
                mem_id = row["id"]
                mem_type = row["type"]
                source = row["source"]
                current_score = row["decay_score"]
                status = row["status"]
                last_accessed = row["last_accessed"]

                # IDENTITY guard — belt-and-suspenders
                assert mem_type != "IDENTITY", (
                    "IDENTITY memories must never be processed by decay. "
                    "This is a bug — check the SQL query in apply_decay()."
                )

                rate = _get_rate(mem_type, source)
                days = _days_since(last_accessed)
                new_score = _apply_formula(current_score, rate, days)

                # Determine lifecycle transition
                if status == "ACTIVE" and new_score < _ARCHIVE_THRESHOLD:
                    conn.execute(
                        "UPDATE memories SET decay_score=?, status='ARCHIVED' WHERE id=?",
                        (new_score, mem_id),
                    )
                    _audit(conn, "ARCHIVED", mem_id,
                           f"decay_score={new_score:.4f} < {_ARCHIVE_THRESHOLD}")
                    archived_count += 1

                elif (
                    status == "ARCHIVED"
                    and new_score < _DELETE_THRESHOLD
                    and source != "USER_STATED"
                ):
                    conn.execute(
                        "UPDATE memories SET decay_score=?, status='DELETED' WHERE id=?",
                        (new_score, mem_id),
                    )
                    _audit(conn, "DELETED", mem_id,
                           f"decay_score={new_score:.4f} < {_DELETE_THRESHOLD}")
                    deleted_count += 1

                else:
                    # No transition — just update the score
                    conn.execute(
                        "UPDATE memories SET decay_score=? WHERE id=?",
                        (new_score, mem_id),
                    )
                    untouched_count += 1

    finally:
        conn.close()

    return {
        "archived": archived_count,
        "deleted": deleted_count,
        "untouched": untouched_count,
    }
