# Decay System

MIND uses an Ebbinghaus-inspired exponential forgetting curve. Decay runs once at session end.

## Formula

```
new_score = current_decay_score × e^(−rate × days)
```

Where `days = (now − last_accessed).days` (fractional, minimum 0).

## Decay Rates

| Condition | Rate | Rationale |
|---|---|---|
| `type = IDENTITY` | **0.0** | Identity never decays — immutability contract |
| `type = SCHEMA` | **0.05** | Consolidated summaries are highly stable |
| `source = USER_STATED` | **0.1** | User explicitly stated; high trust, slow fade |
| `source = DOC_EXTRACTED` | **0.15** | Document facts; fairly stable |
| `source = SYSTEM_INFERRED` | **0.2** | Inferred; less certain, fades faster |

SCHEMA type overrides source rate. IDENTITY always wins.

## Lifecycle Transitions

| Transition | Condition |
|---|---|
| `ACTIVE → ARCHIVED` | `new_score < 0.3` and status is ACTIVE |
| `ARCHIVED → DELETED` | `new_score < 0.1` AND `source ≠ USER_STATED` |
| `IDENTITY` | Skipped entirely — never processed |

**USER_STATED memories are never auto-deleted.** They may be archived but will persist in ARCHIVED state indefinitely, preserving anything the user explicitly told the system.

## Return Value

`apply_decay()` returns `{"archived": N, "deleted": N, "untouched": N}` for session-end reporting.

## Design Rationale

The 0.3 archive threshold and 0.1 delete threshold create a two-stage safety net. An actively-accessed memory will never decay significantly — retrieval updates `last_accessed` to now, resetting the clock. Only truly dormant memories fade. User-stated facts are preserved even when dormant, acknowledging that what the user told us is worth keeping regardless of how often it comes up.
