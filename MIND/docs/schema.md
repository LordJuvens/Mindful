# Database Schema

All data is stored in a single SQLite file (default: `./data/mind.db`).

## Tables

### sessions
One row per CLI session.

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | Auto-increment |
| started_at | TEXT | ISO 8601 UTC |
| ended_at | TEXT | Nullable; set at shutdown |
| summary | TEXT | Haiku-generated 2-3 sentence summary |
| memory_count | INTEGER | New memories added this session |

### memories
Core memory store. All memory types are stored here.

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | Auto-increment |
| type | TEXT | EPISODIC, SEMANTIC, SCHEMA, IDENTITY |
| source | TEXT | USER_STATED, DOC_EXTRACTED, SYSTEM_INFERRED |
| content | TEXT | The memory as a self-contained statement |
| confidence | REAL | 0.0–1.0. IDENTITY always 1.0 |
| access_count | INTEGER | Incremented on each retrieval |
| decay_score | REAL | 0.0–1.0. IDENTITY always 1.0 |
| status | TEXT | ACTIVE, ARCHIVED, DELETED |
| created_at | TEXT | ISO 8601 UTC |
| last_accessed | TEXT | ISO 8601 UTC; updated on retrieval |
| session_id | INTEGER | FK → sessions(id); nullable |

**Memory types:**
- `EPISODIC` — timestamped events from sessions
- `SEMANTIC` — extracted facts and concepts
- `SCHEMA` — consolidated summaries of SEMANTIC clusters (created by /reflect)
- `IDENTITY` — core traits and focus entries (immutable contract)

**Memory sources:**
- `USER_STATED` — user explicitly said this (confidence 0.7–1.0)
- `DOC_EXTRACTED` — extracted from a fed document (confidence 0.8–1.0)
- `SYSTEM_INFERRED` — system concluded this (confidence 0.3–0.6)

### memory_embeddings
One row per ACTIVE memory. Stores the sentence-transformer vector.

| Column | Type | Notes |
|---|---|---|
| memory_id | INTEGER PK | FK → memories(id) ON DELETE CASCADE |
| embedding | TEXT | JSON-serialised `list[float]` (384 dims) |

Cascade delete ensures embeddings are removed when a memory is hard-deleted from the DB. Note: lifecycle transitions (ACTIVE→ARCHIVED→DELETED) only change `status`; the embedding row is preserved until manual cleanup.

### associations
Weighted undirected edges between memory pairs.

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | Auto-increment |
| memory_id_a | INTEGER | FK → memories(id); always the smaller id |
| memory_id_b | INTEGER | FK → memories(id); always the larger id |
| strength | REAL | 0.0–1.0; starts at 0.5, increments by 0.1 per co-retrieval |

`UNIQUE(memory_id_a, memory_id_b)` enforces one edge per pair.

### audit_log
Immutable event log. Never updated or deleted programmatically.

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | Auto-increment |
| event_type | TEXT | CREATED, ARCHIVED, DELETED, UPDATED, RETRIEVED, FLAGGED |
| memory_id | INTEGER | Nullable for session-level events |
| detail | TEXT | Human-readable context string |
| timestamp | TEXT | ISO 8601 UTC |

### procedural
Named reasoning prompts. Seeded by `extractor.py` in V1. Editable by humans.

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | Auto-increment |
| name | TEXT UNIQUE | Prompt identifier (e.g. "extraction_prompt") |
| content | TEXT | The prompt text |
| version | INTEGER | Incremented on each edit |
| last_modified | TEXT | ISO 8601 UTC |

**V3 note:** This table is the hook for self-modification. Do not add automated writes against it in V1 beyond seeding.

## Indexes

| Index | Column | Purpose |
|---|---|---|
| idx_memories_status | memories(status) | Fast filter by ACTIVE/ARCHIVED/DELETED |
| idx_memories_type | memories(type) | Fast filter by EPISODIC/SEMANTIC/SCHEMA/IDENTITY |
| idx_memories_source | memories(source) | Fast filter by source for decay rate lookup |
| idx_memories_session_id | memories(session_id) | Fast session→memories joins |
| idx_memories_decay_score | memories(decay_score) | Efficient decay sorting |
