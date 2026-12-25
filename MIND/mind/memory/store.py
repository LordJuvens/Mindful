"""
store.py — Persistent memory storage for admitted candidates.

Handles writing fully-admitted candidates to the database, generating and
storing their embeddings, and maintaining the association graph between
co-retrieved memories.

All writes are transactional. The caller (CLI loop) is responsible for:
  1. Calling `save_memory` for each admitted candidate
  2. Calling `update_association` for every pair of memories co-retrieved
     in the same turn (strengthens the graph over repeated co-retrieval)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import NamedTuple

from mind.core.schema import get_connection
from mind.retrieval.embedder import embed, store_embedding


class SaveReceipt(NamedTuple):
    """What save_memory(..., receipt=True) returns once the memory is committed.
    No text of the memory is in it."""

    store: str          # which database: the id and start of its first session, "" without one
    memory_id: int
    created_at: str     # exactly as stored


def _now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _audit(conn, event_type: str, memory_id: int | None, detail: str) -> None:
    """Write a single entry to the audit_log table."""
    conn.execute(
        "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
        (event_type, memory_id, detail, _now_iso()),
    )


# ── Public API ─────────────────────────────────────────────────────────────────


def save_memory(db_path: str, candidate: dict, session_id: int, *, receipt: bool = False) -> int | SaveReceipt:
    """
    Persist an admitted memory candidate to the database.

    Steps:
      1. Insert row into `memories`
      2. Generate embedding for content
      3. Store embedding in `memory_embeddings`
      4. If candidate has 'flagged=True', write FLAGGED audit entry
      5. Write CREATED audit entry
      6. Return new memory id

    Args:
        db_path: Path to the SQLite database.
        candidate: Admitted memory dict (post-gates). Required keys:
                   type, source, content, confidence.
                   Optional keys: flagged.
        session_id: The id of the current session.
        receipt: Return a SaveReceipt instead of the id. Its facts are read in the
                 same transaction as the insert, and returned after the commit.

    Returns:
        int: The new memory's primary key id, or a SaveReceipt when asked for.
    """
    now = _now_iso()
    content: str = candidate["content"]
    mem_type: str = candidate["type"]
    source: str = candidate["source"]
    confidence: float = float(candidate.get("confidence", 1.0))
    flagged: bool = bool(candidate.get("flagged", False))

    conn = get_connection(db_path)
    try:
        with conn:
            cursor = conn.execute(
                """
                INSERT INTO memories
                    (type, source, content, confidence, access_count,
                     decay_score, status, created_at, last_accessed, session_id)
                VALUES (?, ?, ?, ?, 0, 1.0, 'ACTIVE', ?, ?, ?)
                """,
                (mem_type, source, content, confidence, now, now, session_id),
            )
            new_id: int = cursor.lastrowid

            # Generate and store embedding
            vec = embed(content)
            conn.execute(
                "INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)",
                (new_id, __import__("json").dumps(vec)),
            )

            if flagged:
                _audit(conn, "FLAGGED", new_id, "speculative inference — confidence capped")

            _audit(conn, "CREATED", new_id, f"type={mem_type} source={source} conf={confidence:.2f}")

            if receipt:
                first = conn.execute("SELECT id, started_at FROM sessions ORDER BY id LIMIT 1").fetchone()
                stored = conn.execute("SELECT created_at FROM memories WHERE id=?", (new_id,)).fetchone()
                saved = SaveReceipt(f"{first[0]} {first[1]}" if first else "", new_id, stored[0])

        return saved if receipt else new_id
    finally:
        conn.close()


def update_association(db_path: str, memory_id_a: int, memory_id_b: int) -> None:
    """
    Create or strengthen the association between two memories.

    If no association exists: insert with strength=0.5.
    If it already exists: increment strength by 0.1, capped at 1.0.

    Associations are undirected — (a, b) and (b, a) are the same edge.
    Enforced by always storing the smaller id as memory_id_a.

    Args:
        db_path: Path to the SQLite database.
        memory_id_a: First memory id.
        memory_id_b: Second memory id.
    """
    if memory_id_a == memory_id_b:
        return  # Self-association is meaningless

    # Normalise order to enforce UNIQUE constraint semantics
    id_a = min(memory_id_a, memory_id_b)
    id_b = max(memory_id_a, memory_id_b)

    conn = get_connection(db_path)
    try:
        with conn:
            existing = conn.execute(
                "SELECT id, strength FROM associations WHERE memory_id_a=? AND memory_id_b=?",
                (id_a, id_b),
            ).fetchone()

            if existing is None:
                conn.execute(
                    "INSERT INTO associations (memory_id_a, memory_id_b, strength) VALUES (?,?,0.5)",
                    (id_a, id_b),
                )
            else:
                new_strength = min(1.0, existing["strength"] + 0.1)
                conn.execute(
                    "UPDATE associations SET strength=? WHERE id=?",
                    (new_strength, existing["id"]),
                )
    finally:
        conn.close()


def get_memory(db_path: str, memory_id: int) -> dict | None:
    """
    Fetch a single memory by id.

    Args:
        db_path: Path to the SQLite database.
        memory_id: The memory's primary key.

    Returns:
        dict or None if no memory with that id exists.
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM memories WHERE id=?", (memory_id,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_active_memories(db_path: str, limit: int = 20) -> list[dict]:
    """
    Return the most recently created ACTIVE memories.

    Args:
        db_path: Path to the SQLite database.
        limit: Maximum number of records to return (default 20).

    Returns:
        list[dict]: Memory row dicts, most recent first.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories WHERE status='ACTIVE' ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_beliefs(db_path: str) -> list[dict]:
    """
    Return all BELIEF-type memories sorted by confidence descending.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        list[dict]: BELIEF memory row dicts, highest confidence first.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories WHERE type='BELIEF' AND status='ACTIVE' "
            "ORDER BY confidence DESC",
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_contradictions(db_path: str) -> list[dict]:
    """
    Return all unresolved CONTRADICTION memories.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        list[dict]: CONTRADICTION memory row dicts, most recent first.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories WHERE type='CONTRADICTION' AND status='ACTIVE' "
            "ORDER BY created_at DESC",
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_patterns(db_path: str) -> list[dict]:
    """
    Return all PATTERN memories sorted by confidence descending.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        list[dict]: PATTERN memory row dicts, highest confidence first.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories WHERE type='PATTERN' AND status='ACTIVE' "
            "ORDER BY confidence DESC",
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_inner_monologue_memories(db_path: str, limit: int = 10) -> list[dict]:
    """
    Return recent INNER_MONOLOGUE source memories, most recent first.

    Inner monologue memories are EPISODIC memories stored with
    source='INNER_MONOLOGUE'. They represent the companion's private
    background thinking and are distinguished from user-facing content
    by their source field.

    Args:
        db_path: Path to the SQLite database.
        limit: Maximum number of records to return (default 10).

    Returns:
        list[dict]: Memory row dicts with source='INNER_MONOLOGUE',
                    most recent first.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories "
            "WHERE source='INNER_MONOLOGUE' AND status='ACTIVE' "
            "ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
