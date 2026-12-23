# Conflict Detection

**Module:** `mind/memory/conflicts.py`
**Introduced:** V2

---

## Overview

MIND's conflict detection module identifies pairs of ACTIVE memories that are about the same topic yet assert incompatible claims. When conflicts are found they are:

1. **Annotated** onto every retrieved memory result (the `conflicts` key on each dict)
2. **Classified by severity** based on the confidence of the memories involved (see Severity below)
3. **Displayed** to the user as a warning banner (HIGH and MEDIUM only)
4. **Injected** into the system prompt as a note (HIGH and MEDIUM only)
5. **Tallied** in `system_state.conflict_count` to feed the reflection trigger (HIGH and MEDIUM only)
6. **Logged** to `audit_log` for LOW-severity conflicts that are suppressed from display

---

## Algorithm

```
for each retrieved memory result:
  1. embed(result.content)
  2. compare against all ACTIVE embeddings
  3. collect pairs in window [RELATEDNESS_THRESHOLD, DUPE_THRESHOLD)
     (related enough to be on the same topic, but not a near-duplicate)
  4. sort by similarity desc, cap at MAX_PAIRS = 10
  5. for each pair: ask LLM "do these directly contradict?"
  6. LLM answers YES/NO (8-token budget, the local model)
  7. classify severity: _classify_severity(candidate.confidence, stored.confidence)
  8. LOW severity: write FLAGGED to audit_log; still included in returned list
  9. return confirmed conflicts with _conflict_score and severity keys
```

The similarity window prevents two failure modes:
- `sim ≥ 0.92` — near-duplicate; handled by Gate 1 (novelty), not a conflict
- `sim < 0.70` — unrelated; not the same topic, cannot contradict meaningfully

---

## Thresholds

| Constant | Value | Meaning |
|----------|-------|---------|
| `RELATEDNESS_THRESHOLD` | 0.70 | Minimum cosine sim to consider a pair as "same topic" |
| `DUPE_THRESHOLD` | 0.92 | Maximum sim before treating as near-duplicate (not conflict) |
| `MAX_PAIRS` | 10 | Max LLM calls per memory per retrieval turn |
| `SEVERITY_HIGH_THRESHOLD` | 0.70 | min_conf ≥ this → HIGH severity |
| `SEVERITY_MEDIUM_THRESHOLD` | 0.45 | min_conf ≥ this → MEDIUM severity (else LOW) |

---

## Severity

Each confirmed conflict is assigned a severity level based on the **minimum confidence** of the two memories involved. The minimum is used rather than the average: one speculative memory is sufficient to reduce the severity, because a low-confidence guess conflicting with a well-grounded fact should not generate the same alert weight as two well-grounded facts in direct contradiction.

| Severity | Condition | User-visible | System prompt note | Counts toward trigger |
|----------|-----------|:------------:|:------------------:|:---------------------:|
| HIGH | min_conf ≥ 0.70 | ✅ `⚠ CONFLICT` | ✅ | ✅ |
| MEDIUM | min_conf ≥ 0.45 | ✅ `~ POSSIBLE CONFLICT` | ✅ | ✅ |
| LOW | min_conf < 0.45 | ❌ suppressed | ❌ | ❌ |

LOW-severity conflicts are not silently dropped — they are written to `audit_log` with `event_type=FLAGGED` and `detail="low-severity conflict suppressed (speculative memory)"`. They remain discoverable via `/audit` for users who want to inspect speculative contradictions.

**Rationale:** A SYSTEM_INFERRED memory with confidence 0.35 (flagged as SPECULATIVE by Gate 3) conflicting with a USER_STATED memory at confidence 0.95 should not generate the same warning as two USER_STATED memories contradicting each other. The first case is noise; the second is a genuine data quality problem requiring user attention.

### `_classify_severity(confidence_a, confidence_b) -> str`

```python
def _classify_severity(confidence_a: float, confidence_b: float) -> str:
    min_conf = min(confidence_a, confidence_b)
    if min_conf >= SEVERITY_HIGH_THRESHOLD:   # 0.70
        return "HIGH"
    elif min_conf >= SEVERITY_MEDIUM_THRESHOLD:  # 0.45
        return "MEDIUM"
    else:
        return "LOW"
```

---

## Public API

### `detect_conflicts(db_path, candidate) -> list[dict]`

Find existing ACTIVE memories that contradict `candidate`. Each dict in the returned list carries `_conflict_score` and `severity` keys. LOW-severity conflicts are included in the list (callers may filter on `severity`) and are simultaneously written to `audit_log`.

```python
candidate = {"content": "The user prefers working late at night.", "confidence": 0.9}
conflicts = detect_conflicts(db_path, candidate)
# Returns list of memory dicts, each with _conflict_score and severity
# e.g. [{"id": 42, "content": "...", "_conflict_score": 0.75, "severity": "HIGH", ...}]
```

### `format_conflict_warning(conflicts) -> str`

Render a human-readable warning block for HIGH and MEDIUM conflicts. Returns empty string if the list is empty or all conflicts are LOW severity.

```
⚠  CONFLICT DETECTED — the following stored memories may contradict the current context:
  ⚠  CONFLICT [m42] (sim=0.80)  The user is an early riser who works best before 8am...
  ~  POSSIBLE CONFLICT [m17] (sim=0.74)  The user sometimes works mornings when possible...
  Consider using /reflect to consolidate or /unfocus to remove stale entries.
```

---

## Integration Points

**retriever.py** — `_annotate_conflicts()` is called at the end of every `retrieve()` call. Each result dict gains a `conflicts` key (list of conflicting memory dicts, may be empty).

**main.py** — Reads `conflicts` from every retrieved result, de-duplicates by memory id, partitions into `actionable_conflicts` (HIGH + MEDIUM) and LOW. Calls `format_conflict_warning()` and prints the banner only for actionable conflicts. Injects `conflict_note` into the system prompt only when actionable conflicts exist.

**triggers.py** — `check_reflection_triggers()` receives `new_conflict_count` — the count of **actionable (HIGH + MEDIUM)** conflicts only. LOW conflicts do not increment the `conflict_count` in `system_state`.

---

## Performance Notes

Conflict detection adds LLM calls to the retrieval path. Latency is bounded by:
- The similarity pre-filter reducing candidates to those within the relatedness window
- `MAX_PAIRS = 10` capping LLM calls per memory
- Only primary (non-association-hop) results are checked
- Haiku with `max_tokens=8` is fast (~100ms/call)

In practice the typical case is 0 candidates in the window (most memories are either very similar — duplicates — or very different — unrelated), so the LLM is not called at all.

---

## Resolving Conflicts

When a conflict is detected, the recommended actions are:

1. **`/reflect`** — runs Stage 1 consolidation which clusters semantically related memories and may merge conflicting ones into a resolved SCHEMA summary.
2. **`/unfocus <id>`** — removes a stale FOCUS identity entry.
3. **`/memories`** — inspect the conflicting memories to decide which is correct.

Manual correction is always possible by editing the SQLite database directly.
