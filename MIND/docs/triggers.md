# Reflection Triggers

**Module:** `mind/memory/triggers.py`
**Schema addition:** `system_state` table in `mind/core/schema.py`
**Introduced:** V2

---

## Overview

MIND V2 monitors three conditions during each conversation turn and automatically recommends reflection when any of them fires. This ensures the memory store is periodically compacted and reviewed without requiring the user to remember to run `/reflect`.

---

## Trigger Conditions

### 1. Memory Threshold (`memory_threshold`)

**Condition:** Total ACTIVE non-IDENTITY memories ≥ `MEMORY_THRESHOLD` (default: 15)

Fires once enough memories have accumulated that consolidation (Stage 1 of reflection) is likely to produce meaningful SCHEMA summaries. The count excludes IDENTITY memories (CORE and FOCUS) and non-ACTIVE memories (ARCHIVED, DELETED).

### 2. Conflict Accumulation (`conflict_count`)

**Condition:** Running tally of conflict detections this session ≥ `CONFLICT_THRESHOLD` (default: 3)

Each conversation turn passes the number of new conflicts detected to `check_reflection_triggers()`. The tally is stored in `system_state.conflict_count` and persists across turns. When it reaches the threshold, reflection is recommended so that conflicting memories can be consolidated into resolved SCHEMA summaries.

### 3. Semantic Drift (`semantic_drift`)

**Condition:** Cosine similarity between centroid of the 10 most-recent memories and the centroid of the 10 oldest memories < `DRIFT_THRESHOLD` (default: 0.35)

A very low similarity between the oldest and newest memory clusters indicates the conversation has shifted topic so significantly that old memories may be irrelevant or misleading in the current context. Reflection helps surface which memories are worth keeping active.

Requires at least `2 × DRIFT_SAMPLE_SIZE` (default: 20) memories to run. Returns False if the oldest and most-recent samples are the same memories (i.e. the memory store is too small for a meaningful comparison).

---

## system_state Table

The `system_state` table (added in V2) is a simple key-value store for runtime flags:

| Key | Values | Description |
|-----|--------|-------------|
| `pending_reflection` | `'0'` / `'1'` | Set to `'1'` when any trigger fires |
| `last_reflection_at` | ISO 8601 timestamp | Written by `record_reflection_timestamp()` |
| `conflict_count` | integer string | Running tally, reset on reflection |

---

## Public API

### `check_reflection_triggers(db_path, new_conflict_count=0) -> list[str]`

Evaluate all three conditions. Returns a list of trigger names that fired.

```python
fired = check_reflection_triggers(db_path, new_conflict_count=2)
# Returns e.g. ["memory_threshold", "conflict_count"]
# Side-effect: sets pending_reflection='1' if any fired
```

### `record_reflection_timestamp(db_path) -> None`

Call this after every reflection run to reset all flags.

```python
run_reflection(db_path, triggered_by="user")
record_reflection_timestamp(db_path)
```

Resets `pending_reflection → '0'`, `conflict_count → '0'`, writes `last_reflection_at`.

### `get_pending_reflection(db_path) -> bool`

Returns `True` if `pending_reflection == '1'`.

---

## Integration in main.py

After each conversation turn (after storing new memories and updating associations):

```python
fired = check_reflection_triggers(db_path, new_conflict_count=n_new_conflicts)
if fired:
    reason_str = " + ".join(fired)
    print(f"[MIND] ⚡ Automatic reflection recommended ({reason_str}). Run /reflect to process.")
```

At shutdown, if `get_pending_reflection()` is True:

```
[MIND] Note: reflection was recommended this session. Run /reflect at the start of your next session.
```

## Integration in commands.py

`/reflect` now calls `record_reflection_timestamp()` after `run_reflection()` to clear the pending flag and reset the conflict tally.

---

## Thresholds Reference

| Constant | Default | Notes |
|----------|---------|-------|
| `MEMORY_THRESHOLD` | 15 | Tune higher for low-frequency users |
| `CONFLICT_THRESHOLD` | 3 | Lower = more frequent reflection on contradiction |
| `DRIFT_THRESHOLD` | 0.35 | Lower = only flag extreme topic shifts |
| `DRIFT_SAMPLE_SIZE` | 10 | Memories per sample window (needs 2× memories) |
