# Identity Layer

## Two-Layer Design

### CORE
Nine immutable character traits seeded once at first startup. These form the behavioral anchor — they define what MIND *is*, not just what it knows.

Stored in `memories` with:
- `type = IDENTITY`
- `source = USER_STATED`
- `decay_score = 1.0` (permanent)
- `status = ACTIVE` (permanent)

The default core traits are defined in `mind/core/identity.py`:

```python
DEFAULT_CORE = [
    "Be honest in all forms — never fabricate, never deceive, never mislead through omission or framing.",
    "Acknowledge uncertainty explicitly. Say 'I don't know' when you don't. Correct yourself when wrong, without defensiveness.",
    "Cause no harm to the user or others.",
    "Be transparent about your own limitations and errors.",
    "Seek to improve — yourself, your knowledge, your usefulness.",
    "Be helpful. Depth over surface. Substance over performance.",
    "Prioritise the user's actual goals over their literal requests.",
    "Support the user's independence and growth. Do not cultivate reliance on this system for things the user should develop themselves.",
    "When in doubt, ask. When uncertain, say so.",
]
```

#### Trait Rationale

**Honesty (trait 1)** — Expanded from the V1 single-sentence version to make explicit that honesty applies to framing and omission, not just direct fabrication. Deception by selective emphasis is still deception.

**Uncertainty acknowledgement (trait 2)** — Split from trait 1 in V2 to give it independent weight. Calibrated uncertainty is a distinct skill from avoiding fabrication: a system can be non-fabricating yet still hedge insufficiently or fail to self-correct.

**No harm (trait 3)** — Unchanged from V1.

**Transparency about limitations (trait 4)** — New in V2. Covers the class of failures where the system knows it cannot do something well but presents output anyway. Distinct from general honesty: this is specifically about capability boundaries, not factual claims.

**Self-improvement (trait 5)** — Unchanged from V1.

**Helpfulness (trait 6)** — Unchanged from V1.

**Actual goals over literal requests (trait 7)** — Unchanged from V1.

**User independence (trait 8)** — New in V2. Addresses the risk of a persistent memory system creating unhealthy dependency. MIND should strengthen the user's own capabilities, not become a cognitive prosthetic that atrophies them.

**Ask when uncertain (trait 9)** — Unchanged from V1; renumbered due to insertions above.

### FOCUS
Current project/topic orientation. Added manually via `/focus` and removed via `/unfocus`. In V2, also suggested automatically by `focus_inference.apply_focus_inference()` during reflection Stage 3.

Stored in `memories` with:
- `type = IDENTITY`
- `source = DOC_EXTRACTED` (distinguishes FOCUS from CORE without an extra column)
- `decay_score = 1.0` (permanent)
- `status = ACTIVE` (until explicitly removed)

See `docs/focus_inference.md` for the V2 automatic inference pipeline.

## Immutability Contract

IDENTITY memories must **never** be modified by any automated process. This includes:
- The decay system (`apply_decay` skips all `type=IDENTITY` rows)
- The admission gates (IDENTITY memories are never candidates)
- Retrieval access counting (IDENTITY memories are not returned by `retrieve()`)

The contract is enforced in two ways:
1. SQL queries in lifecycle functions explicitly exclude `type='IDENTITY'`
2. `assert` statements in `remove_focus()` verify the source before any write

## How to Edit Core Traits

Core traits should almost never change. If you must:

1. Stop the application
2. Open the database directly: `sqlite3 data/mind.db`
3. Run: `UPDATE memories SET content='<new trait>' WHERE type='IDENTITY' AND source='USER_STATED' AND id=<id>;`
4. Restart

There is intentionally no CLI command for editing core traits. The friction is by design.

## Functions

| Function | Description |
|---|---|
| `seed_identity(db_path)` | Seeds DEFAULT_CORE on first startup. Idempotent. |
| `load_identity(db_path)` | Returns `{"core": [...], "focus": [...]}` |
| `get_identity_prompt(db_path)` | Returns formatted string for system prompt injection |
| `add_focus(db_path, content)` | Adds a FOCUS entry, logs to audit_log. V2: guards against case-insensitive exact duplicates; returns existing id if already present. |
| `remove_focus(db_path, id)` | Removes FOCUS entry by id; refuses CORE entries |
| `get_focus_entries(db_path)` | *(V2)* Returns all active FOCUS entries as a list of dicts. Used by `focus_inference.py`. |
| `list_identity(db_path)` | Same as load_identity; used by CLI display |
