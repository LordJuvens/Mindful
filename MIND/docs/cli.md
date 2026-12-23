# CLI Reference

## Startup

```
[SESSION 3] 47 memories loaded.
Type your message, a /command, or 'exit' to quit. /help for commands.
```

The session number is the row id in the `sessions` table. Memory count excludes IDENTITY memories.

## Commands

### /feed \<path\>
Ingest a `.txt` or `.md` file into the memory store.

```
you> /feed ~/notes/project.md
[feed] Processing 'project.md' — 4 chunk(s)...
  Chunk 1/4 — 2 stored, 1 rejected
  Chunk 2/4 — 3 stored, 0 rejected
  Chunk 3/4 — 1 stored, 2 rejected
  Chunk 4/4 — 2 stored, 1 rejected

[feed] Done. 4 chunk(s) processed. 8 memories stored. 4 rejected.
```

Chunks are ~500 words with 50-word overlap. All extracted memories have `source=DOC_EXTRACTED`.

### /reflect
Run the three-stage reflection pipeline.

```
you> /reflect
[reflect] Starting reflection...
[reflect] Stage 1: Consolidation...
  3 cluster(s) consolidated into SCHEMA memories.
[reflect] Stage 2: Quality review...
  5 low-confidence memories flagged. Use /audit to inspect.
[reflect] Stage 3: Focus suggestions...
  Suggest adding focus: 'MIND system development'. Add? [y/n] y
  ✓ Focus added: MIND system development
[reflect] Reflection complete.
```

### /memories [n]
List the last n ACTIVE memories (default 20).

```
you> /memories 5
── Last 5 memories ──────────────────────────────
  [  12] SEMANTIC   USER_STATED        conf=0.90  The user is building a persistent memory framework...
  [  11] EPISODIC   USER_STATED        conf=0.85  User decided to use SQLite for the memory store...
  [  10] SCHEMA     SYSTEM_INFERRED    conf=0.75  User is working on an AI tool for personal knowledge...
  [   9] SEMANTIC   DOC_EXTRACTED      conf=0.95  The Ebbinghaus forgetting curve models memory decay...
  [   8] SEMANTIC   USER_STATED        conf=0.90  User prefers Python for backend development...
```

### /search \<query\>
Search memories by semantic similarity.

```
you> /search memory decay
── Search: memory decay ─────────────────────────
  [   9] score=0.912    SEMANTIC   The Ebbinghaus forgetting curve models memory decay...
  [  10] score=0.743    SCHEMA     User is working on an AI tool for personal knowledge...
  [   7] score=0.612 (assoc)  SEMANTIC   User prefers Python for backend development...
```

### /focus \<text\>
Add a FOCUS entry to the identity layer.

```
you> /focus Building MIND — the persistent memory framework
[focus] Added focus [15]: Building MIND — the persistent memory framework
```

### /unfocus \<id\>
Remove a FOCUS entry by its memory id.

```
you> /unfocus 15
[unfocus] Focus [15] removed.
```

### /identity
Display the core identity traits and current focus entries.

```
you> /identity
── Core Identity ──────────────────────────────────
  - Be honest. Never fabricate. Acknowledge uncertainty explicitly.
  - Cause no harm to the user or others.
  ...
── Focus ─────────────────────────────────────────
  [15] Building MIND — the persistent memory framework
```

### /history [n]
Show the last n session summaries (default 5).

```
you> /history 3
── Last 3 sessions ────────────────────────────────
  [S3] 2024-01-15 → 2024-01-15  +12m  Discussed MIND architecture, decided on SQLite...
  [S2] 2024-01-14 → 2024-01-14  +7m   Explored embedding model options...
  [S1] 2024-01-13 → 2024-01-13  +3m   First session, introduced the project concept...
```

### /audit [n]
Show the last n audit log entries (default 20).

```
you> /audit 5
── Last 5 audit entries ───────────────────────────
  [   42] 2024-01-15 14:23:11  CREATED      m12     type=SEMANTIC source=USER_STATED conf=0.90
  [   41] 2024-01-15 14:23:11  RETRIEVED    m9      query_type=FACTUAL score=0.912
  [   40] 2024-01-15 14:22:55  UPDATED      m7      reinforced by duplicate candidate (sim=0.947)
  [   39] 2024-01-15 14:22:00  CREATED      m11     type=EPISODIC source=USER_STATED conf=0.85
  [   38] 2024-01-15 14:20:44  ARCHIVED     m3      decay_score=0.2811 < 0.3
```

### /stats
Display memory and session statistics.

```
you> /stats
── MIND Stats ─────────────────────────────────────
  By type (ACTIVE):
    EPISODIC        8
    SEMANTIC        31
    SCHEMA          4
    IDENTITY        6
  By source (ACTIVE):
    USER_STATED          22
    DOC_EXTRACTED        14
    SYSTEM_INFERRED      7
  By status (all):
    ACTIVE       43
    ARCHIVED     12
    DELETED      3
  Sessions: 3
  Oldest memory: 2024-01-13
```

### /suggestions
Display all pending suggestions from the persistent suggestions log.

Suggestions are generated automatically during `/reflect`:
- **Stage 2** flags low-confidence memories as `MEMORY_REVIEW` entries
- **Stage 3** logs focus candidates as `FOCUS` entries (with `PENDING` status when the session is non-interactive, or `ACCEPTED`/`DECLINED` when the user responds inline)

```
you> /suggestions
── 2 pending suggestions ─────────────────────────
  [1] [FOCUS]  session 4
       Building persistent AI memory systems
       Reason: Supported by 5 memories.

  [2] [MEMORY_REVIEW]  session 4
       System inferred the user might prefer working late at night.
       Reason: Low confidence (0.32), never accessed.

  To review: run /reflect or use /focus and /memories directly.
```

The log is stored at `docs/suggestions.log` and is append-only. See `docs/suggestions.md` for the full format and API reference.

### /help
List all commands.

## Shutdown

```
you> exit

[MIND] Shutting down...
  Decay: 1 archived, 0 deleted.
  Session ended. 12 memories added. 47 total.
```
