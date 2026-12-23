"""
conflicts.py — Detect contradictory memories that share a common topic.

A conflict is a pair of ACTIVE memories whose semantic similarity exceeds a
*relatedness* threshold (they are about the same topic) yet whose content
asserts incompatible claims.  Contradiction is judged by a lightweight LLM
call so that surface-level paraphrase is not confused with genuine conflict.

Severity classification
-----------------------
Each confirmed conflict receives a ``severity`` field based on the minimum
confidence of the two memories involved:

  HIGH   (min_conf >= 0.70) — both memories well-grounded; show prominently.
  MEDIUM (min_conf >= 0.45) — one memory moderately confident; show but softer.
  LOW    (min_conf <  0.45) — at least one memory speculative; suppress display,
                              log to audit_log only.

LOW conflicts are recorded (so they can be reviewed via /audit) but are never
shown to the user and do not inject a note into the system prompt.

Public API
----------
detect_conflicts(db_path, candidate) -> list[dict]
    Given a newly retrieved memory or candidate dict, return any existing
    memories that appear to contradict it.  Each dict carries ``_conflict_score``
    and ``severity`` keys.

format_conflict_warning(conflicts) -> str
    Render a human-readable warning block for HIGH and MEDIUM conflicts only.
    Returns empty string for empty list or LOW-only list.
"""

from __future__ import annotations

from mind.core.local_model import call_reflection_model
from mind.core.schema import get_connection
from mind.retrieval.embedder import cosine_similarity, embed, get_all_active_embeddings

# ── Constants ───────────────────────────────────────────────────────────────

# Memories must be *at least* this similar to be considered on the same topic.
RELATEDNESS_THRESHOLD = 0.70

# Memories *above* this threshold are near-duplicates (handled by Gate 1),
# not conflicts.  We look in the window (RELATEDNESS_THRESHOLD, DUPE_THRESHOLD).
DUPE_THRESHOLD = 0.92

# LLM prompt cap — only check up to this many candidate pairs per call.
MAX_PAIRS = 10

# Severity thresholds based on minimum confidence of the conflicting pair.
SEVERITY_HIGH_THRESHOLD = 0.70    # min_conf >= this → HIGH
SEVERITY_MEDIUM_THRESHOLD = 0.45  # min_conf >= this → MEDIUM (else LOW)


# ── Severity classification ──────────────────────────────────────────────────


def _classify_severity(confidence_a: float, confidence_b: float) -> str:
    """
    Classify conflict severity based on the minimum confidence of the pair.

    Uses the minimum rather than the average so that one speculative memory is
    sufficient to downgrade the severity — a low-confidence guess conflicting
    with something well-grounded should not generate a HIGH alert.

    Args:
        confidence_a: Confidence score of the candidate memory (0.0–1.0).
        confidence_b: Confidence score of the stored conflicting memory (0.0–1.0).

    Returns:
        str: 'HIGH', 'MEDIUM', or 'LOW'.
    """
    min_conf = min(confidence_a, confidence_b)
    if min_conf >= SEVERITY_HIGH_THRESHOLD:
        return "HIGH"
    elif min_conf >= SEVERITY_MEDIUM_THRESHOLD:
        return "MEDIUM"
    else:
        return "LOW"


# ── Audit logging ────────────────────────────────────────────────────────────


def _log_low_severity_conflict(db_path: str, memory_id: int) -> None:
    """
    Write a FLAGGED audit entry for a LOW-severity conflict that is suppressed
    from display but should remain discoverable via /audit.

    Args:
        db_path: Path to the SQLite database.
        memory_id: ID of the stored memory that was found to conflict.
    """
    from datetime import datetime, timezone
    from mind.core.schema import get_connection as _get_conn

    conn = _get_conn(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) "
                "VALUES (?, ?, ?, ?)",
                (
                    "FLAGGED",
                    memory_id,
                    "low-severity conflict suppressed (speculative memory)",
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    finally:
        conn.close()


# ── LLM helpers ─────────────────────────────────────────────────────────────


def _llm_contradicts(text_a: str, text_b: str) -> bool:
    """
    Ask the LLM whether two memory texts directly contradict each other.

    Returns True only when the model responds with a single token 'YES'.
    Any other response (NO, UNCERTAIN, error) is treated as non-conflicting
    to minimise false positives.

    Args:
        text_a: Content of the first memory.
        text_b: Content of the second memory.

    Returns:
        True if the pair is judged contradictory, False otherwise.
    """
    prompt = (
        "You are a fact-checker for a personal memory system.\n"
        "Decide whether Statement B DIRECTLY CONTRADICTS Statement A.\n"
        "Rules:\n"
        "  - Answer YES only if the statements cannot both be true at the same time.\n"
        "  - Answer NO if they are complementary, consistent, or merely different.\n"
        "  - Answer NO if one is a generalisation and the other is a specific case.\n"
        "  - Answer NO if context or time could reconcile them.\n"
        "Reply with a single word: YES or NO.\n\n"
        f"Statement A: {text_a}\n"
        f"Statement B: {text_b}"
    )
    try:
        raw = call_reflection_model(prompt, max_tokens=8).strip().upper()
        # Local models may emit extra tokens; accept any response that
        # starts with or contains only "YES" on its first line.
        first_token = raw.split()[0] if raw.split() else ""
        return first_token == "YES"
    except Exception:
        return False


# ── Core detection ──────────────────────────────────────────────────────────


def detect_conflicts(db_path: str, candidate: dict) -> list[dict]:
    """
    Find existing ACTIVE memories that conflict with *candidate*.

    Steps
    -----
    1. Embed the candidate content.
    2. Compare against every active memory embedding.
    3. Keep pairs in the relatedness window
       (RELATEDNESS_THRESHOLD ≤ sim < DUPE_THRESHOLD).
    4. Call the LLM for each pair (up to MAX_PAIRS) to confirm contradiction.
    5. Return confirmed conflicts as a list of memory dicts with an extra
       ``_conflict_score`` key holding the cosine similarity.

    Args:
        db_path: Path to the SQLite database.
        candidate: Dict with at least a ``content`` key.  May be a retrieved
                   memory dict or an admission-stage candidate dict.

    Returns:
        List of memory dicts (augmented with ``_conflict_score`` and
        ``severity``) that contradict *candidate*.  LOW-severity conflicts are
        included in the returned list (callers can filter on ``severity``) but
        are also written to the audit_log.  Empty list if none found.
    """
    candidate_text = candidate.get("content", "")
    if not candidate_text:
        return []

    candidate_vec = embed(candidate_text)
    all_embeddings = get_all_active_embeddings(db_path)  # list of (id, vec) tuples

    # Gather related but non-duplicate memories
    candidates_for_llm: list[tuple[float, int]] = []
    for memory_id, vec in all_embeddings:
        # Skip if the candidate itself is already persisted (same id)
        if candidate.get("id") == memory_id:
            continue
        sim = cosine_similarity(candidate_vec, vec)
        if RELATEDNESS_THRESHOLD <= sim < DUPE_THRESHOLD:
            candidates_for_llm.append((sim, memory_id))

    # Sort by similarity descending, cap at MAX_PAIRS
    candidates_for_llm.sort(reverse=True)
    candidates_for_llm = candidates_for_llm[:MAX_PAIRS]

    if not candidates_for_llm:
        return []

    # Load memory rows for those ids
    ids = [mid for _, mid in candidates_for_llm]
    conn = get_connection(db_path)
    try:
        placeholders = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT * FROM memories WHERE id IN ({placeholders}) AND status='ACTIVE'",
            ids,
        ).fetchall()
    finally:
        conn.close()

    # Build id→row map
    row_map = {row["id"]: dict(row) for row in rows}

    # Candidate confidence — default 1.0 if not present (e.g. freshly retrieved row)
    candidate_confidence = float(candidate.get("confidence") or 1.0)

    # LLM contradiction check
    conflicts: list[dict] = []
    for sim, mid in candidates_for_llm:
        row = row_map.get(mid)
        if not row:
            continue
        if _llm_contradicts(candidate_text, row["content"]):
            row["_conflict_score"] = sim
            stored_confidence = float(row.get("confidence") or 1.0)
            severity = _classify_severity(candidate_confidence, stored_confidence)
            row["severity"] = severity
            if severity == "LOW":
                # Record in audit_log but return in list so callers can filter
                try:
                    _log_low_severity_conflict(db_path, mid)
                except Exception:
                    pass
            conflicts.append(row)

    return conflicts


# ── Formatting ──────────────────────────────────────────────────────────────


def format_conflict_warning(conflicts: list[dict]) -> str:
    """
    Render a multi-line warning string for HIGH and MEDIUM severity conflicts.

    LOW-severity conflicts are silently skipped — they have already been logged
    to audit_log by detect_conflicts() and should not be surfaced to the user.

    Args:
        conflicts: List of memory dicts as returned by detect_conflicts(),
                   each containing at least ``id``, ``content``,
                   ``_conflict_score``, and ``severity``.

    Returns:
        A formatted warning string.  Empty string if *conflicts* is empty or
        all conflicts are LOW severity.
    """
    if not conflicts:
        return ""

    # Filter to displayable severities only
    displayable = [c for c in conflicts if c.get("severity", "HIGH") != "LOW"]
    if not displayable:
        return ""

    lines: list[str] = []
    for m in displayable:
        score = m.get("_conflict_score", 0.0)
        severity = m.get("severity", "HIGH")
        preview = m["content"][:120].replace("\n", " ")
        if len(m["content"]) > 120:
            preview += "..."
        if severity == "HIGH":
            prefix = "⚠  CONFLICT"
        else:  # MEDIUM
            prefix = "~  POSSIBLE CONFLICT"
        lines.append(f"  {prefix} [m{m['id']}] (sim={score:.2f})  {preview}")

    header = (
        "⚠  CONFLICT DETECTED — the following stored memories may contradict "
        "the current context:"
    )
    footer = (
        "  Consider using /reflect to consolidate or /unfocus to remove stale entries."
    )
    return "\n".join([header] + lines + [footer])
