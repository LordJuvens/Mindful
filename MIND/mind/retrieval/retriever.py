"""
retriever.py — Semantic memory retrieval for MIND.

Retrieval pipeline per query:
  1. Embed the query text
  2. Cosine-compare against all ACTIVE memory embeddings
  3. Apply query-type score weighting (CREATIVE / FACTUAL / REFLECTIVE / GENERAL)
  4. Sort by weighted score, return top_k
  5. Fetch one-hop associations for the best-scoring result (up to 3 extra)
  6. Cap total at top_k + 3
  7. Update access_count / last_accessed for every returned memory
  8. Log each retrieval to audit_log
  9. (V2) Annotate each result with a 'conflicts' list of contradicting memories

Query-type weighting rationale:
  CREATIVE   — imaginative tasks benefit from richer conceptual/schema memories
  FACTUAL    — directly-stated user facts and extracted documents are most reliable
  REFLECTIVE — recent episodic memories and schema summaries surface patterns
  GENERAL    — no adjustment; balanced retrieval
"""

from __future__ import annotations

from datetime import datetime, timezone

from mind.core.schema import get_connection
from mind.retrieval.embedder import (
    cosine_similarity,
    embed,
    get_all_active_embeddings,
)

# ── Constants ─────────────────────────────────────────────────────────────────

QUERY_TYPES = {"CREATIVE", "FACTUAL", "REFLECTIVE", "GENERAL"}
_CREATIVE_BOOST_TYPES = {"SEMANTIC", "SCHEMA"}
_FACTUAL_BOOST_SOURCES = {"USER_STATED", "DOC_EXTRACTED"}
_REFLECTIVE_BOOST_TYPES = {"SCHEMA", "EPISODIC"}
_WEIGHT_MULTIPLIER = 1.3


# ── Query classification ───────────────────────────────────────────────────────


def classify_query_type(query: str) -> str:
    """
    Classify the intent of a query using keyword heuristics (V1).

    Buckets:
      CREATIVE   — imagination, generation, storytelling
      FACTUAL    — who/what/when/fact retrieval
      REFLECTIVE — pattern recognition, review, meta-thinking
      GENERAL    — default bucket

    TODO V2: replace with a lightweight LLM classifier for higher accuracy.

    Args:
        query: The raw user query string.

    Returns:
        str: One of CREATIVE | FACTUAL | REFLECTIVE | GENERAL.
    """
    q = query.lower()
    creative_kws = {"imagine", "write", "create", "story", "draft", "invent",
                    "compose", "generate", "describe", "design", "brainstorm"}
    factual_kws = {"what", "when", "who", "fact", "tell me", "how many",
                   "where", "which", "define", "explain", "is it", "are there"}
    reflective_kws = {"reflect", "review", "pattern", "notice", "think about",
                      "summarise", "summarize", "analyse", "analyze", "trends",
                      "compare", "recap", "overview"}

    for kw in creative_kws:
        if kw in q:
            return "CREATIVE"
    for kw in reflective_kws:
        if kw in q:
            return "REFLECTIVE"
    for kw in factual_kws:
        if kw in q:
            return "FACTUAL"
    return "GENERAL"


# ── Internal helpers ───────────────────────────────────────────────────────────


def _apply_weight(score: float, row: dict, query_type: str) -> float:
    """
    Apply query-type multiplier to a base cosine similarity score.

    Args:
        score: Raw cosine similarity [0.0, 1.0].
        row: Memory row dict with 'type' and 'source' keys.
        query_type: One of CREATIVE | FACTUAL | REFLECTIVE | GENERAL.

    Returns:
        float: Adjusted score (may exceed 1.0 before final sort; only used for ranking).
    """
    mem_type = row.get("type", "")
    mem_source = row.get("source", "")

    if query_type == "CREATIVE" and mem_type in _CREATIVE_BOOST_TYPES:
        return score * _WEIGHT_MULTIPLIER
    if query_type == "FACTUAL" and mem_source in _FACTUAL_BOOST_SOURCES:
        return score * _WEIGHT_MULTIPLIER
    if query_type == "REFLECTIVE" and mem_type in _REFLECTIVE_BOOST_TYPES:
        return score * _WEIGHT_MULTIPLIER
    return score


def _get_memory_row(conn, memory_id: int) -> dict | None:
    """Fetch a single memory row as a dict, or None if not found."""
    row = conn.execute(
        "SELECT * FROM memories WHERE id=?", (memory_id,)
    ).fetchone()
    return dict(row) if row else None


def _update_access(conn, memory_id: int) -> None:
    """Increment access_count and update last_accessed for a memory."""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "UPDATE memories SET access_count = access_count + 1, last_accessed=? WHERE id=?",
        (now, memory_id),
    )


def _log_retrieval(conn, memory_id: int, detail: str) -> None:
    """Write a RETRIEVED entry to the audit log."""
    conn.execute(
        "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
        ("RETRIEVED", memory_id, detail, datetime.now(timezone.utc).isoformat()),
    )


def _get_one_hop_associations(conn, memory_id: int, exclude_ids: set[int]) -> list[int]:
    """
    Return up to 3 memory IDs associated with memory_id (one hop).

    Sorted by association strength descending. Excludes any IDs already
    in the result set to avoid duplicates.

    Args:
        conn: Active database connection.
        memory_id: The seed memory to expand.
        exclude_ids: Set of memory IDs already selected.

    Returns:
        list[int]: Up to 3 associated memory IDs.
    """
    rows = conn.execute(
        """
        SELECT
            CASE WHEN memory_id_a=? THEN memory_id_b ELSE memory_id_a END AS neighbor_id,
            strength
        FROM associations
        WHERE (memory_id_a=? OR memory_id_b=?)
        ORDER BY strength DESC
        LIMIT 10
        """,
        (memory_id, memory_id, memory_id),
    ).fetchall()
    result = []
    for row in rows:
        nid = row["neighbor_id"]
        if nid not in exclude_ids:
            # Check the neighbor is ACTIVE
            mem = conn.execute(
                "SELECT id FROM memories WHERE id=? AND status='ACTIVE'", (nid,)
            ).fetchone()
            if mem:
                result.append(nid)
                if len(result) == 3:
                    break
    return result


# ── Public API ─────────────────────────────────────────────────────────────────


def retrieve(
    db_path: str,
    query: str,
    top_k: int = 5,
    query_type: str = "GENERAL",
    check_conflicts: bool = True,
) -> list[dict]:
    """
    Retrieve the most relevant memories for a query.

    Pipeline:
      1. Embed query
      2. Cosine-compare all ACTIVE embeddings
      3. Apply query-type weighting
      4. Return top_k by weighted score
      5. Append up to 3 one-hop associations from the best result
      6. Cap total at top_k + 3
      7. Update access stats and audit log

    Args:
        db_path: Path to the SQLite database.
        query: The user query or search string.
        top_k: Maximum primary results to return (default 5).
        query_type: CREATIVE | FACTUAL | REFLECTIVE | GENERAL (default GENERAL).

    Returns:
        list[dict]: Memory row dicts, each augmented with a '_score' field.
    """
    if query_type not in QUERY_TYPES:
        query_type = "GENERAL"

    query_vec = embed(query)
    all_embeddings = get_all_active_embeddings(db_path)

    if not all_embeddings:
        return []

    conn = get_connection(db_path)
    try:
        # Score all active memories
        scored: list[tuple[float, int]] = []
        for mem_id, mem_vec in all_embeddings:
            raw = cosine_similarity(query_vec, mem_vec)
            row = _get_memory_row(conn, mem_id)
            if row is None:
                continue
            adjusted = _apply_weight(raw, row, query_type)
            scored.append((adjusted, mem_id))

        # Sort descending, take top_k
        scored.sort(key=lambda x: x[0], reverse=True)
        top_scored = scored[:top_k]

        selected_ids: set[int] = {mid for _, mid in top_scored}
        results: list[dict] = []
        best_id: int | None = None

        with conn:
            for rank, (score, mem_id) in enumerate(top_scored):
                row = _get_memory_row(conn, mem_id)
                if row is None:
                    continue
                row["_score"] = score
                results.append(row)
                _update_access(conn, mem_id)
                _log_retrieval(conn, mem_id, f"query_type={query_type} score={score:.4f}")
                if rank == 0:
                    best_id = mem_id

            # One-hop association expansion from best result
            if best_id is not None:
                hop_ids = _get_one_hop_associations(conn, best_id, selected_ids)
                for hop_id in hop_ids:
                    row = _get_memory_row(conn, hop_id)
                    if row is None:
                        continue
                    row["_score"] = 0.0  # Association hop, not scored
                    row["_via_association"] = True
                    results.append(row)
                    _update_access(conn, hop_id)
                    _log_retrieval(conn, hop_id, f"association_hop from {best_id}")
                    if len(results) >= top_k + 3:
                        break

        # V2: annotate each result with any conflicting memories. This can make
        # many model calls, so callers that ignore the key may switch it off.
        if check_conflicts:
            _annotate_conflicts(db_path, results)

        return results

    finally:
        conn.close()


def _annotate_conflicts(db_path: str, results: list[dict]) -> None:
    """
    Annotate each result dict in-place with a ``conflicts`` key.

    The value is a (possibly empty) list of memory dicts that contradict the
    result's content.  Conflict detection uses the LLM-backed function from
    ``mind.memory.conflicts``; this import is deferred so the retriever stays
    usable without the conflicts module (e.g. during early unit tests).

    Only the *primary* top-scored results are checked (those without the
    ``_via_association`` flag) to keep latency manageable.

    Args:
        db_path: Path to the SQLite database.
        results: List of memory dicts to annotate in-place.
    """
    try:
        from mind.memory.conflicts import detect_conflicts
    except ImportError:
        for r in results:
            r["conflicts"] = []
        return

    for result in results:
        # Skip association-hop results to avoid redundant checks
        if result.get("_via_association"):
            result["conflicts"] = []
            continue
        try:
            result["conflicts"] = detect_conflicts(db_path, result)
        except Exception:
            result["conflicts"] = []
