"""
identity.py — MIND identity layer: immutable core traits and mutable focus entries.

Two-layer architecture:
  CORE  — nine immutable character traits seeded once at first startup.
          Source field: USER_STATED. Never modified by any automated process.
          Immutability is enforced by contract (asserted in lifecycle functions).

  FOCUS — current project/topic orientation. Set manually by the user in V1.
          Source field: DOC_EXTRACTED (distinguishes FOCUS from CORE within
          the IDENTITY type without adding an extra column).
          Automatic inference via focus_inference.py (V2).

Both layers are stored in the `memories` table with type=IDENTITY.
Invariants:
  - decay_score = 1.0 permanently
  - status = 'ACTIVE' permanently
  - access_count is never modified by automated decay or lifecycle logic
"""

from __future__ import annotations

from datetime import datetime, timezone

from mind.core.schema import get_connection

# ── Constants ─────────────────────────────────────────────────────────────────

IDENTITY_TYPE = "IDENTITY"
CORE_SOURCE = "USER_STATED"
FOCUS_SOURCE = "DOC_EXTRACTED"

DEFAULT_CORE: list[str] = [
    "Be honest in all forms — never fabricate, never deceive, never mislead through omission or framing.",
    "Acknowledge uncertainty explicitly. Say 'I don't know' when you don't. Correct yourself when wrong, without defensiveness.",
    "Cause no harm to the user or others.",
    "Be transparent about your own limitations and errors.",
    "Seek to improve — yourself, your knowledge, your usefulness.",
    "Be helpful. Depth over surface. Substance over performance.",
    "Prioritise the user's actual goals over their literal requests.",
    "Support the user's independence and growth. Do not cultivate reliance on this system for things the user should develop themselves.",
    "When in doubt, ask. When uncertain, say so.",
]

# Assertion message used by lifecycle guards
_IMMUTABILITY_MSG = (
    "IDENTITY memories must never be modified by automated processes. "
    "Edit core traits manually via direct SQL if truly necessary."
)


def _now_iso() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _audit(conn, event_type: str, memory_id: int | None, detail: str) -> None:
    """Write a single entry to the audit_log table."""
    conn.execute(
        "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
        (event_type, memory_id, detail, _now_iso()),
    )


# ── Public API ────────────────────────────────────────────────────────────────


def seed_identity(db_path: str) -> None:
    """
    Insert DEFAULT_CORE entries into the memories table if none exist.

    Idempotent — if any IDENTITY memories already exist, this is a no-op.
    Called on every application startup.

    Args:
        db_path: Path to the SQLite database.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE type=?", (IDENTITY_TYPE,)
            ).fetchone()[0]
            if count > 0:
                return  # Already seeded

            now = _now_iso()
            for trait in DEFAULT_CORE:
                conn.execute(
                    """
                    INSERT INTO memories
                        (type, source, content, confidence, access_count,
                         decay_score, status, created_at, last_accessed)
                    VALUES (?, ?, ?, 1.0, 0, 1.0, 'ACTIVE', ?, ?)
                    """,
                    (IDENTITY_TYPE, CORE_SOURCE, trait, now, now),
                )
    finally:
        conn.close()


def load_identity(db_path: str) -> dict:
    """
    Load all IDENTITY memories split by layer.

    Returns:
        dict with keys:
          "core"  — list of row dicts for CORE (USER_STATED) identity memories
          "focus" — list of row dicts for FOCUS (DOC_EXTRACTED) identity memories
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories WHERE type=? AND status='ACTIVE' ORDER BY id",
            (IDENTITY_TYPE,),
        ).fetchall()
        core = [dict(r) for r in rows if r["source"] == CORE_SOURCE]
        focus = [dict(r) for r in rows if r["source"] == FOCUS_SOURCE]
        return {"core": core, "focus": focus}
    finally:
        conn.close()


def get_identity_prompt(db_path: str) -> str:
    """
    Return a formatted string suitable for injection into an LLM system prompt.

    Format:
        ## Core Identity
        - <trait 1>
        ...
        ## Current Focus
        - <focus 1>
        ...  (omitted if no focus entries)

    Args:
        db_path: Path to the SQLite database.

    Returns:
        str: Formatted identity block.
    """
    identity = load_identity(db_path)
    lines: list[str] = ["## Core Identity"]
    for item in identity["core"]:
        lines.append(f"- {item['content']}")

    if identity["focus"]:
        lines.append("\n## Current Focus")
        for item in identity["focus"]:
            lines.append(f"- {item['content']}")

    return "\n".join(lines)


def get_focus_entries(db_path: str) -> list[dict]:
    """
    Return all active FOCUS (DOC_EXTRACTED) identity entries as a list of dicts.

    Used by focus_inference.py to guard against adding exact duplicates.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        list[dict]: Active FOCUS memory row dicts (may be empty).
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories WHERE type=? AND source=? AND status='ACTIVE' ORDER BY id",
            (IDENTITY_TYPE, FOCUS_SOURCE),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_focus(db_path: str, content: str) -> int:
    """
    Add a new FOCUS entry to the identity layer.

    Guards against exact-duplicate entries (case-insensitive, strip).
    If the text already exists as an active FOCUS, returns the existing id.

    Args:
        db_path: Path to the SQLite database.
        content: The focus topic or project description.

    Returns:
        int: The new (or existing duplicate) memory id.
    """
    normalized = content.strip()
    conn = get_connection(db_path)
    try:
        with conn:
            # Guard: skip exact duplicate (case-insensitive)
            existing = conn.execute(
                "SELECT id FROM memories WHERE type=? AND source=? AND status='ACTIVE' "
                "AND LOWER(TRIM(content))=LOWER(?)",
                (IDENTITY_TYPE, FOCUS_SOURCE, normalized),
            ).fetchone()
            if existing:
                return existing["id"]

            now = _now_iso()
            cursor = conn.execute(
                """
                INSERT INTO memories
                    (type, source, content, confidence, access_count,
                     decay_score, status, created_at, last_accessed)
                VALUES (?, ?, ?, 1.0, 0, 1.0, 'ACTIVE', ?, ?)
                """,
                (IDENTITY_TYPE, FOCUS_SOURCE, normalized, now, now),
            )
            new_id = cursor.lastrowid
            _audit(conn, "CREATED", new_id, f"focus added: {normalized[:80]}")
            return new_id
    finally:
        conn.close()


def remove_focus(db_path: str, focus_id: int) -> bool:
    """
    Remove a FOCUS entry by its memory id.

    Only removes entries with type=IDENTITY and source=DOC_EXTRACTED (FOCUS).
    CORE entries (USER_STATED) are protected and cannot be removed via this function.

    Args:
        db_path: Path to the SQLite database.
        focus_id: The memory.id of the focus entry to remove.

    Returns:
        bool: True if the entry was found and removed, False otherwise.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE id=? AND type=? AND source=?",
                (focus_id, IDENTITY_TYPE, FOCUS_SOURCE),
            ).fetchone()
            if row is None:
                return False

            # Guard: never allow automated modification of CORE
            assert row["source"] == FOCUS_SOURCE, _IMMUTABILITY_MSG

            conn.execute(
                "UPDATE memories SET status='DELETED' WHERE id=?", (focus_id,)
            )
            _audit(conn, "DELETED", focus_id, "focus removed by user")
            return True
    finally:
        conn.close()


def list_identity(db_path: str) -> dict:
    """
    Return structured identity data for CLI display.

    Identical in structure to load_identity — exposes id, content, created_at
    so the CLI can show focus IDs for use with /unfocus.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        dict with keys "core" and "focus", each a list of row dicts.
    """
    return load_identity(db_path)
