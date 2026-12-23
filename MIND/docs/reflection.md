# Reflection

The `/reflect` command runs three stages in sequence. It is intended to be run periodically — daily or when memory quality feels degraded.

## Stage 1: Consolidation

**Goal:** Compress related SEMANTIC memories into concise SCHEMA summaries.

**Algorithm:**
1. Load all ACTIVE SEMANTIC memories
2. Load their embeddings
3. Greedy single-pass clustering: each memory joins the first cluster with similarity > 0.85 to the cluster's first member
4. Discard clusters with fewer than 3 members
5. For each valid cluster:
   - Call Haiku: "Synthesise these memories into a single clear summary sentence"
   - Store result as a new SCHEMA memory (`source=SYSTEM_INFERRED, confidence=0.75`)
   - Archive all clustered source memories (`status=ARCHIVED`)
   - Log `ARCHIVED` to audit_log for each source memory
   - Log `CREATED` for the new SCHEMA memory

**Why 0.85 threshold?** High enough to cluster genuinely related memories without false merges. 0.92 (Gate 1 novelty) is stricter — reflection is more permissive.

## Stage 2: Quality Review

**Goal:** Surface potentially unreliable inferences before they influence future conversations.

**Criteria:** `source=SYSTEM_INFERRED` AND `confidence < 0.4` AND `access_count = 0`

**Action:**
- Log `event_type=FLAGGED` with `detail="low confidence, never accessed"` to audit_log
- Print: `"X low-confidence memories flagged. Use /audit to inspect."`

No memories are modified or deleted in this stage. Flagging is informational only.

## Stage 3: Focus Suggestions

**Goal:** Infer current projects/interests from session history and suggest FOCUS entries.

**Algorithm:**
1. Load the last 5 session summaries
2. Call Haiku: "What topics appear repeatedly? List up to 3 as short phrases."
3. For each suggestion, prompt: `"Suggest adding focus: '{topic}'. Add? [y/n]"`
4. If `y`: call `add_focus()`

**Requires at least 1 session with a summary** to function. Prints a notice if no session history exists.

Stage 3 also runs automatically as part of event-triggered reflection. See `docs/triggers.md`.
