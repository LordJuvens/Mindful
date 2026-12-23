"""
schema.py — SQLite database schema initialisation and connection management.

Defines all tables, indexes, and constraints for the MIND memory store.
The `initialise_db` function is idempotent — safe to call on every startup.

Table overview:
  memories          — core memory records (episodic, semantic, schema, identity)
  memory_embeddings — sentence-transformer vectors, one row per memory
  associations      — weighted edges between related memories
  sessions          — one row per CLI session, with summary
  audit_log         — immutable event log (created, updated, retrieved, etc.)
  procedural        — V3 stub: named reasoning prompts (human-approved edits only)
  system_state      — (V2) key-value store for runtime flags and timestamps
                      (e.g. last_reflection_at, pending_reflection)

NOTE: The `procedural` table is seeded by Task 6 (extraction prompt) but no
logic beyond seeding is implemented in V1.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


# ── DDL ───────────────────────────────────────────────────────────────────────

_CREATE_SESSIONS = """
CREATE TABLE IF NOT EXISTS sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT    NOT NULL,
    ended_at     TEXT,
    summary      TEXT,
    memory_count INTEGER DEFAULT 0
);
"""

_CREATE_MEMORIES = """
CREATE TABLE IF NOT EXISTS memories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    type          TEXT    NOT NULL,           -- EPISODIC | SEMANTIC | SCHEMA | IDENTITY
    source        TEXT    NOT NULL,           -- USER_STATED | DOC_EXTRACTED | SYSTEM_INFERRED
    content       TEXT    NOT NULL,
    confidence    REAL    DEFAULT 1.0,
    access_count  INTEGER DEFAULT 0,
    decay_score   REAL    DEFAULT 1.0,
    status        TEXT    DEFAULT 'ACTIVE',   -- ACTIVE | ARCHIVED | DELETED
    created_at    TEXT    NOT NULL,           -- ISO 8601
    last_accessed TEXT    NOT NULL,           -- ISO 8601
    session_id    INTEGER REFERENCES sessions(id)
);
"""

_CREATE_MEMORY_EMBEDDINGS = """
CREATE TABLE IF NOT EXISTS memory_embeddings (
    memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    embedding TEXT    NOT NULL               -- JSON-serialised list[float]
);
"""

_CREATE_ASSOCIATIONS = """
CREATE TABLE IF NOT EXISTS associations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id_a INTEGER NOT NULL REFERENCES memories(id),
    memory_id_b INTEGER NOT NULL REFERENCES memories(id),
    strength    REAL    DEFAULT 0.5,
    UNIQUE(memory_id_a, memory_id_b)
);
"""

_CREATE_AUDIT_LOG = """
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT    NOT NULL,   -- CREATED | ARCHIVED | DELETED | UPDATED | RETRIEVED | FLAGGED
    memory_id  INTEGER,            -- NULL for session-level events
    detail     TEXT,
    timestamp  TEXT    NOT NULL    -- ISO 8601
);
"""

# V3 stub — seeded by extractor.py (Task 6), no further logic in V1.
_CREATE_PROCEDURAL = """
CREATE TABLE IF NOT EXISTS procedural (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    UNIQUE NOT NULL,
    content       TEXT    NOT NULL,
    version       INTEGER DEFAULT 1,
    last_modified TEXT    NOT NULL             -- ISO 8601
);
"""

# V2 — key-value store for system-level runtime flags.
# Keys defined by triggers.py:
#   last_reflection_at  — ISO 8601 timestamp of the last reflection run
#   pending_reflection  — '1' if automatic reflection has been requested
#   conflict_count      — running tally of detected conflicts this session
_CREATE_SYSTEM_STATE = """
CREATE TABLE IF NOT EXISTS system_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL                   -- ISO 8601
);
"""

# ── Indexes ───────────────────────────────────────────────────────────────────

_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_memories_status      ON memories(status);",
    "CREATE INDEX IF NOT EXISTS idx_memories_type        ON memories(type);",
    "CREATE INDEX IF NOT EXISTS idx_memories_source      ON memories(source);",
    "CREATE INDEX IF NOT EXISTS idx_memories_session_id  ON memories(session_id);",
    "CREATE INDEX IF NOT EXISTS idx_memories_decay_score ON memories(decay_score);",
]

# ── Public API ────────────────────────────────────────────────────────────────


def get_connection(path: str) -> sqlite3.Connection:
    """
    Return a configured SQLite connection.

    Settings applied:
      - row_factory = sqlite3.Row  (column-name access on rows)
      - PRAGMA foreign_keys = ON   (enforce referential integrity)
      - PRAGMA journal_mode = WAL  (better concurrent read performance)

    Args:
        path: File path to the SQLite database. Created if absent.

    Returns:
        sqlite3.Connection: Ready-to-use connection.
    """
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def initialise_db(path: str) -> None:
    """
    Create all MIND tables and indexes if they do not already exist.

    Idempotent — safe to call on every application startup.
    Uses CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS throughout.

    Args:
        path: File path to the SQLite database. Directory is created if absent.
    """
    conn = get_connection(path)
    try:
        with conn:
            # Sessions must exist before memories (FK reference)
            conn.execute(_CREATE_SESSIONS)
            conn.execute(_CREATE_MEMORIES)
            conn.execute(_CREATE_MEMORY_EMBEDDINGS)
            conn.execute(_CREATE_ASSOCIATIONS)
            conn.execute(_CREATE_AUDIT_LOG)
            conn.execute(_CREATE_PROCEDURAL)
            conn.execute(_CREATE_SYSTEM_STATE)
            for idx_sql in _INDEXES:
                conn.execute(idx_sql)
    finally:
        conn.close()
