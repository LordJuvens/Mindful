# MIND Architecture

## System Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│                         CLI (main.py)                           │
│  Startup → Loop → Shutdown                                      │
└───────────────┬─────────────────────────────────────────────────┘
                │
     ┌──────────┼──────────────────────────────┐
     │          │                              │
     ▼          ▼                              ▼
┌─────────┐ ┌──────────────┐          ┌──────────────┐
│Identity │ │  Retriever   │          │  Extractor   │
│ Layer   │ │  + Conflict  │          │  (LLM call)  │
│         │ │  Annotation  │          └──────┬───────┘
└────┬────┘ └──────┬───────┘                 │
     │             │                ┌─────────┴────────┐
     │             │  ┌─────────┐   │  Admission Gates  │
     │             └─►│Conflict │   │  1. Novelty       │
     │                │Detector │   │  2. Relevance     │
     │                └────┬────┘   │  3. Grounding LLM │
     │                     │        └──────────────────┘
     │              ┌──────▼──────┐
     │              │  SQLite DB  │
     │              │  memories   │
     │              │  sessions   │
     │              │  audit_log  │
     │              │  assoc.     │
     │              │  procedural │
     │              │  embeddings │
     └─────────────►│ system_state│◄── Triggers (V2)
                    └─────────────┘
                          ▲
                          │  (session end)
                    ┌─────┴──────┐
                    │   Decay    │
                    │  System    │
                    └────────────┘
```

## Components

**mind/core/config.py** — Loads all configuration from `.env` via `python-dotenv`. Returns a frozen `Config` dataclass. Singleton pattern — loaded once, reused everywhere.

**mind/core/schema.py** — SQLite schema DDL and connection factory. `initialise_db()` is idempotent. `get_connection()` configures `row_factory=sqlite3.Row` and enables foreign keys.

**mind/core/identity.py** — Two-layer identity system. CORE traits are seeded once, never modified automatically. FOCUS entries are added/removed by the user. Both stored in the `memories` table with `type=IDENTITY`.

**mind/retrieval/embedder.py** — Wraps `sentence-transformers`. Singleton model load. Normalised 384-dim vectors. JSON serialisation to SQLite.

**mind/retrieval/retriever.py** — Semantic search pipeline. Embeds query, compares against all ACTIVE memory embeddings, applies query-type weighting, expands one-hop associations for the best result. Updates access stats and audit log. V2: calls `_annotate_conflicts()` to add a `conflicts` key to each result.

**mind/memory/extractor.py** — Calls Haiku after each exchange to extract candidate memories as JSON. Reads the extraction prompt from the `procedural` table (V3 edit hook). Returns `[]` on any error.

**mind/memory/gates.py** — Three sequential admission gates. Gate 1: cosine novelty check (≥0.92 rejects and reinforces). Gate 2: relevance heuristics. Gate 3: LLM grounding check for SYSTEM_INFERRED only.

**mind/memory/store.py** — Writes admitted candidates to DB, generates embeddings, updates associations between co-retrieved memory pairs.

**mind/memory/decay.py** — Ebbinghaus exponential decay at session end. `new_score = current * e^(-rate * days)`. Transitions: ACTIVE→ARCHIVED at <0.3, ARCHIVED→DELETED at <0.1 (non-USER_STATED only).

**mind/memory/feeder.py** — `/feed` command implementation. Chunks .txt/.md files into 500-word segments with 50-word overlap. Forces `source=DOC_EXTRACTED` for all extracted candidates.

**mind/memory/reflect.py** — `/reflect` command. Three stages: cluster SEMANTIC memories into SCHEMA summaries, flag low-quality inferences, V2: suggest FOCUS entries via `focus_inference.apply_focus_inference()`. Accepts `triggered_by` param.

**mind/memory/conflicts.py** *(V2)* — Detects contradicting memory pairs using similarity pre-filtering and LLM confirmation. Provides `detect_conflicts()` and `format_conflict_warning()`.

**mind/memory/focus_inference.py** *(V2)* — Analyses recent memories for recurring themes and suggests FOCUS identity entries. Structured output format with support count for ranking.

**mind/memory/triggers.py** *(V2)* — Evaluates three trigger conditions (memory count, conflict accumulation, semantic drift) and sets `pending_reflection` flag in `system_state`.

**mind/cli/main.py** — Thin orchestration loop. Startup → conversation → shutdown. All heavy logic delegated to imported modules. V2: conflict warning display, trigger checking per turn, pending-reflection notice on shutdown.

**mind/cli/commands.py** — Slash command handlers. Routes `/feed`, `/reflect`, `/memories`, `/search`, `/focus`, `/unfocus`, `/identity`, `/history`, `/audit`, `/stats`, `/help`. V2: `/reflect` also calls `record_reflection_timestamp()`.

## Data Flow: Input to Stored Memory

```
User types message
      │
      ▼
classify_query_type()      ── "CREATIVE" / "FACTUAL" / "REFLECTIVE" / "GENERAL"
      │
      ▼
retrieve(query, top_k)     ── embed query → cosine compare → weight → top_k → 1-hop associations
      │                        update access_count + last_accessed, log RETRIEVED to audit_log
      │      (V2) _annotate_conflicts() ── for each result: detect_conflicts() → result["conflicts"]
      ▼
conflict warning display   ── (V2) format_conflict_warning() printed if any conflicts found
      │
      ▼
build_prompt()             ── identity_prompt + memory_block + conflict_note + last-6-turns history
      │
      ▼
Haiku API call             ── returns assistant response
      │
      ▼
extract(user, assistant)   ── calls Haiku → parses JSON → returns candidate list
      │
      ▼
for each candidate:
  Gate 1: _gate_novelty()    ── cosine > 0.92? → reinforce existing, return None
  Gate 2: _gate_relevance()  ── too short / low conf / unanchored? → return None
  Gate 3: _gate_grounding()  ── SYSTEM_INFERRED only: SPECULATIVE → flag + cap conf
      │
      ▼  (admitted candidates)
save_memory()              ── INSERT memories + INSERT memory_embeddings + audit CREATED
      │
      ▼
update_association()       ── for every co-retrieved + co-stored pair this turn
      │
      ▼  (V2)
check_reflection_triggers() ── memory_threshold / conflict_count / semantic_drift
                               sets pending_reflection='1' in system_state if any fire

      (at session end)
apply_decay()              ── update decay_score for all non-IDENTITY, non-DELETED
                              transitions: ACTIVE→ARCHIVED (<0.3), ARCHIVED→DELETED (<0.1)
generate_summary()         ── Haiku 2-3 sentence session summary → UPDATE sessions
```
