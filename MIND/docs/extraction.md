# Memory Extraction

## Overview

After each user+assistant exchange, `extract()` sends the pair to the local model and returns a list of candidate memory dicts for admission gate processing.

## Extraction Prompt

The prompt is stored in the `procedural` table under `name="extraction_prompt"`. On the first call, it is seeded automatically. On every subsequent call, it is read from the DB — meaning manual edits take effect immediately without code changes. This is the V3 self-improvement hook point.

Default prompt (stored in `extractor.py` as `_DEFAULT_EXTRACTION_PROMPT`):

```
You are a memory extraction system. Given a conversation exchange, identify information worth remembering in future sessions.

Return a JSON array only. No preamble, no explanation, no markdown fences.

Each item must have:
- "type": one of EPISODIC, SEMANTIC, SCHEMA
- "source": one of USER_STATED, DOC_EXTRACTED, SYSTEM_INFERRED
- "content": the memory as a clear, self-contained statement
- "confidence": float 0.0-1.0
...
```

## JSON Contract

The model must return a JSON array only. Each element must have:

| Field | Type | Values |
|---|---|---|
| type | string | EPISODIC, SEMANTIC, SCHEMA |
| source | string | USER_STATED, DOC_EXTRACTED, SYSTEM_INFERRED |
| content | string | Self-contained memory statement |
| confidence | float | 0.0–1.0 |

Elements missing any required field, or with unknown type/source values, are silently dropped.

## Procedural Seeding Pattern

```
first call →
  _seed_extraction_prompt() → INSERT if not exists
  _load_extraction_prompt() → SELECT content FROM procedural WHERE name='extraction_prompt'
  API call with loaded prompt
```

To edit the extraction prompt: `UPDATE procedural SET content='...' WHERE name='extraction_prompt';`

## Error Handling

All errors return `[]` without raising:
- API network/auth errors → log to stderr, return `[]`
- JSON parse failure → log raw output (first 200 chars) to stderr, return `[]`
- Non-list JSON → log type warning to stderr, return `[]`
- Markdown fences from model → stripped before JSON parse attempt
