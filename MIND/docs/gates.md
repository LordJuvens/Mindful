# Admission Gates

Every extracted candidate must pass all three gates before being stored.

## Gate 1: Novelty (algorithmic)

Prevents redundant storage. Compares the candidate against all ACTIVE memory embeddings.

**If cosine similarity > 0.92 with any existing memory:**
- Reinforce the existing memory: `access_count += 1`, `decay_score = min(1.0, decay_score + 0.15)`
- Log `event_type=UPDATED` to audit_log: `"reinforced by duplicate candidate"`
- Return `None` (reject candidate)

**If no near-duplicate found:** pass unchanged.

## Gate 2: Relevance (algorithmic)

Rejects low-signal content before any LLM calls.

**Rejection criteria (any one → reject):**
1. `len(content.strip()) < 20` — too short to be meaningful
2. `source == SYSTEM_INFERRED` and `confidence < 0.4` — low-confidence inference
3. `type == EPISODIC` and content contains neither:
   - A decision verb: `decided, will, plan, chose, want, need, agreed, committed, resolved, intend, promised, scheduled`
   - A proper noun (capitalised word not at sentence start)

## Gate 3: Grounding (LLM — SYSTEM_INFERRED only)

Skipped entirely for `USER_STATED` and `DOC_EXTRACTED`. Only SYSTEM_INFERRED candidates are checked.

**Prompt sent to Haiku:**
```
Does the following inferred statement have clear grounding 
in a conversation, or is it speculation? Reply with one word only: 
GROUNDED or SPECULATIVE.

Statement: {content}
```

**GROUNDED** → pass candidate unchanged.

**SPECULATIVE** → admit but flag:
- `confidence = min(existing_confidence, 0.35)`
- `flagged = True` added to candidate dict
- `event_type=FLAGGED` logged to audit_log after storage

**API error** → treat as GROUNDED (fail open), log warning to stderr.

## Summary

| Gate | Type | Input | Reject condition |
|---|---|---|---|
| 1. Novelty | Algorithmic | All candidates | cos_sim > 0.92 with existing |
| 2. Relevance | Algorithmic | All candidates | Too short / low conf / unanchored |
| 3. Grounding | LLM | SYSTEM_INFERRED only | SPECULATIVE (flags, does not reject) |
