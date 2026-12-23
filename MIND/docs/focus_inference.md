# Focus Inference

**Module:** `mind/memory/focus_inference.py`
**Introduced:** V2

---

## Overview

Focus inference automatically identifies recurring themes in the memory store and suggests them as new FOCUS entries in the identity layer. It replaces the heuristic V1 Stage 3 (which relied on session summaries) with a richer memory-first analysis.

FOCUS entries live in the identity layer (`type=IDENTITY, source=DOC_EXTRACTED`) and are included in every LLM system prompt. They help the model understand the user's current priorities without requiring the user to manually maintain them.

---

## Algorithm

```
1. Fetch the most recent n_recent (default 50) ACTIVE non-IDENTITY memories
2. Load existing FOCUS texts for duplicate guard
3. Send a numbered memory list to Haiku with instructions to:
   - identify themes present in ≥ 2 memories
   - skip any theme already in the focus list
   - output in structured format: FOCUS: <text> | SUPPORT: <nums>
4. Parse the response, discard candidates with support < 2
5. Resolve support indices → actual memory ids
6. Sort by support_count descending
7. Return ranked candidates (up to top_n, default 5)
```

---

## Duplicate Guard

`add_focus()` (in `identity.py`) was updated in V2 to guard against adding exact duplicates:

- Case-insensitive comparison (`LOWER(TRIM(content))`)
- If the text already exists as an active FOCUS entry, returns the existing id (no insert)
- `apply_focus_inference()` performs an additional pre-check before calling `add_focus()` for each candidate

---

## Public API

### `infer_focus_candidates(db_path, n_recent=50, top_n=5) -> list[dict]`

Return ranked focus candidates without applying them.

```python
candidates = infer_focus_candidates(db_path)
# Returns list of dicts:
# [
#   {"text": "Building Python APIs",
#    "score": 0.06,
#    "support_count": 3,
#    "source_ids": [12, 17, 23]},
#   ...
# ]
```

`score` = `support_count / n_recent`, normalised to [0, 1].

### `apply_focus_inference(db_path, candidates=None) -> list[str]`

Interactively present candidates and apply accepted ones.

```
[focus_inference] 2 candidate focus entries identified:
  [1] "Building Python APIs"  (supported by 3 memories)
  [2] "Machine learning research"  (supported by 2 memories)

  Add focus: "Building Python APIs"? [y/N] y
  [focus] Added: "Building Python APIs"
  Add focus: "Machine learning research"? [y/N] n
```

Returns list of texts that were added. If `candidates=None`, calls `infer_focus_candidates()` first.

---

## Integration Points

**reflect.py** — `_suggest_focus()` now delegates entirely to `apply_focus_inference()` instead of the V1 session-summary heuristic. This runs as Stage 3 of every `/reflect` call.

**identity.py** — new functions:
- `get_focus_entries(db_path)` — returns all active FOCUS entries as a list of dicts
- `add_focus()` updated with duplicate guard

---

## V1 vs V2 Stage 3 Comparison

| Aspect | V1 (session summaries) | V2 (memory-first) |
|--------|------------------------|-------------------|
| Data source | Last 5 session summaries | Last 50 ACTIVE memories |
| LLM input | ~5 sentences | Up to 50 memory snippets |
| Output format | Free-form list | Structured `FOCUS: ... \| SUPPORT: ...` |
| Duplicate guard | None | Case-insensitive, whitespace-stripped |
| Min support | None | 2 memories required |
| Testability | Hard (depends on session history) | Fully unit-testable |
