# Retrieval

## Pipeline

1. Embed the query text (`embed(query)`)
2. Compare against all ACTIVE memory embeddings via cosine similarity
3. Apply query-type score weighting
4. Sort by weighted score, return top_k results
5. Fetch one-hop associations from the highest-scoring result (up to 3 extra)
6. Cap total returned at `top_k + 3`
7. Update `access_count` and `last_accessed` for every returned memory
8. Log each retrieval to `audit_log` with `event_type=RETRIEVED`

## Query-Type Weighting

| Query Type | Multiplier Applied To |
|---|---|
| `CREATIVE` | ×1.3 for SEMANTIC and SCHEMA memories |
| `FACTUAL` | ×1.3 for USER_STATED and DOC_EXTRACTED sources |
| `REFLECTIVE` | ×1.3 for SCHEMA and EPISODIC (recent sessions) memories |
| `GENERAL` | No adjustment |

The multiplier only affects ranking, not absolute scores. Values may exceed 1.0 during sorting.

## Query Classifier

`classify_query_type(query)` uses keyword heuristics in V1:

| Keywords | Bucket |
|---|---|
| imagine, write, create, story, draft, invent, compose, generate, describe, design, brainstorm | CREATIVE |
| reflect, review, pattern, notice, think about, summarise, analyse, trends, compare, recap | REFLECTIVE |
| what, when, who, fact, tell me, how many, where, which, define, explain | FACTUAL |
| (default) | GENERAL |

`TODO V2:` Replace with a lightweight LLM classifier for improved accuracy.

## Association Traversal

After the top_k results are selected, the single highest-scoring result is used as a seed. Up to 3 of its one-hop neighbors (sorted by association strength descending) are fetched and appended to the result set, as long as they are ACTIVE and not already in the set.

These association-expanded results have `_score = 0.0` and `_via_association = True` in their dict. The CLI prompt formatter treats them identically.

## Functions

| Function | Description |
|---|---|
| `retrieve(db_path, query, top_k, query_type)` | Full retrieval pipeline |
| `classify_query_type(query)` | Keyword-based query bucket classifier |
