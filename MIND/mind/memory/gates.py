"""
gates.py — Three-gate admission system for candidate memories.

A candidate must pass all three gates to be stored. Gates run in sequence;
rejection at any gate short-circuits the remaining gates.

Gate 1 — Novelty (algorithmic):
  Rejects near-duplicates (cosine similarity > 0.92 with any existing memory).
  Instead of storing the duplicate, it reinforces the existing memory
  (bumps access_count and decay_score).

Gate 2 — Relevance (algorithmic):
  Rejects low-signal content: too short, low-confidence inferences, or
  episodic memories with no anchoring entities/decisions.

Gate 3 — Grounding (LLM, SYSTEM_INFERRED only):
  Sends inferred statements to the local reflection model to verify they have conversational
  grounding. SPECULATIVE results are flagged but not rejected — they are
  admitted with a confidence cap and a 'flagged' marker.

Main entry point: `admit(db_path, candidate) -> dict | None`
  Returns the (possibly modified) candidate, or None if rejected.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from mind.core.local_model import call_reflection_model
from mind.core.schema import get_connection
from mind.retrieval.embedder import cosine_similarity, embed, get_all_active_embeddings

# ── Constants ─────────────────────────────────────────────────────────────────

_NOVELTY_THRESHOLD = 0.92
_NOVELTY_REINFORCE_BOOST = 0.15
_MIN_CONTENT_LENGTH = 20
_MIN_SYSTEM_INFERRED_CONFIDENCE = 0.4
_SPECULATIVE_CONFIDENCE_CAP = 0.35

# Decision verbs that anchor an EPISODIC memory
_EPISODIC_ANCHOR_VERBS = {
    "decided", "will", "plan", "chose", "want", "need", "agreed", "committed",
    "resolved", "intend", "promised", "scheduled",
}


def _now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _audit(conn, event_type: str, memory_id: int | None, detail: str) -> None:
    """Write a single entry to the audit_log table."""
    conn.execute(
        "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
        (event_type, memory_id, detail, _now_iso()),
    )


# ── Gate 1: Novelty ────────────────────────────────────────────────────────────


def _gate_novelty(db_path: str, candidate: dict) -> dict | None:
    """
    Reject near-duplicates and reinforce the existing similar memory instead.

    Args:
        db_path: Path to the SQLite database.
        candidate: Candidate memory dict.

    Returns:
        dict: The candidate (unchanged) if novel.
        None: If a near-duplicate was found (the existing memory is reinforced).
    """
    candidate_vec = embed(candidate["content"])
    all_embeddings = get_all_active_embeddings(db_path)

    best_sim = 0.0
    best_id: int | None = None
    for mem_id, mem_vec in all_embeddings:
        sim = cosine_similarity(candidate_vec, mem_vec)
        if sim > best_sim:
            best_sim = sim
            best_id = mem_id

    if best_sim > _NOVELTY_THRESHOLD and best_id is not None:
        # Reinforce existing memory instead of storing duplicate
        conn = get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE memories
                    SET access_count = access_count + 1,
                        decay_score = MIN(1.0, decay_score + ?)
                    WHERE id=?
                    """,
                    (_NOVELTY_REINFORCE_BOOST, best_id),
                )
                _audit(
                    conn, "UPDATED", best_id,
                    f"reinforced by duplicate candidate (sim={best_sim:.3f})"
                )
        finally:
            conn.close()
        return None  # Reject the candidate

    return candidate


# ── Gate 2: Relevance ─────────────────────────────────────────────────────────


def _gate_relevance(candidate: dict) -> dict | None:
    """
    Reject low-signal candidates based on algorithmic heuristics.

    Rejection criteria:
      - Content shorter than 20 characters
      - SYSTEM_INFERRED with confidence < 0.4
      - EPISODIC with no proper noun, project name, or decision verb anchor

    Args:
        candidate: Candidate memory dict.

    Returns:
        dict: The candidate if it passes.
        None: If any relevance criterion fails.
    """
    content: str = candidate.get("content", "")
    source: str = candidate.get("source", "")
    mem_type: str = candidate.get("type", "")
    confidence: float = float(candidate.get("confidence", 0.0))

    # Check 1: minimum content length
    if len(content.strip()) < _MIN_CONTENT_LENGTH:
        return None

    # Check 2: low-confidence inferred memories
    if source == "SYSTEM_INFERRED" and confidence < _MIN_SYSTEM_INFERRED_CONFIDENCE:
        return None

    # Check 3: unanchored episodic memories
    if mem_type == "EPISODIC":
        lower = content.lower()
        has_anchor_verb = any(verb in lower for verb in _EPISODIC_ANCHOR_VERBS)
        # Heuristic for proper noun: any word with initial capital not at sentence start
        words = content.split()
        has_proper_noun = any(
            w[0].isupper() for w in words[1:] if len(w) > 1 and w.isalpha()
        )
        if not has_anchor_verb and not has_proper_noun:
            return None

    return candidate


# ── Gate 3: Grounding (LLM) ───────────────────────────────────────────────────


def _gate_grounding(candidate: dict) -> dict | None:
    """
    Verify SYSTEM_INFERRED candidates have conversational grounding.

    Skipped entirely for USER_STATED and DOC_EXTRACTED.
    Sends a single-word prompt to the local reflection model: GROUNDED or SPECULATIVE.

    SPECULATIVE candidates are not rejected — they are admitted with:
      - confidence capped at 0.35
      - flagged=True marker
      - FLAGGED entry written to audit_log

    On API error: treat as GROUNDED to avoid losing data; log warning.

    Args:
        candidate: Candidate memory dict (SYSTEM_INFERRED only).

    Returns:
        dict: Possibly modified candidate (never None from this gate).
    """
    if candidate.get("source") != "SYSTEM_INFERRED":
        return candidate

    content = candidate["content"]
    prompt = (
        "Does the following inferred statement have clear grounding "
        "in a conversation, or is it speculation? Reply with one word only: "
        "GROUNDED or SPECULATIVE.\n\n"
        f"Statement: {content}"
    )

    verdict = "GROUNDED"  # Default if local model fails
    try:
        raw = call_reflection_model(prompt, max_tokens=16).strip().upper()
        # Local models sometimes return extra punctuation or a short sentence;
        # accept the first recognised verdict token.
        if "SPECULATIVE" in raw:
            verdict = "SPECULATIVE"
        else:
            verdict = "GROUNDED"
    except Exception as exc:
        print(f"[MIND] Gate 3 model error (treating as GROUNDED): {exc}", file=sys.stderr)
        verdict = "GROUNDED"

    if verdict == "SPECULATIVE":
        candidate = dict(candidate)  # Copy before mutating
        candidate["confidence"] = min(candidate.get("confidence", 0.35), _SPECULATIVE_CONFIDENCE_CAP)
        candidate["flagged"] = True
        # Audit log — memory_id is None since not yet stored
        # We log this after storage in store.py; here just mark the candidate

    return candidate


# ── Public API ─────────────────────────────────────────────────────────────────


def admit(db_path: str, candidate: dict) -> dict | None:
    """
    Run a candidate memory through all three admission gates in sequence.

    Gates:
      1. Novelty  — rejects near-duplicates (cosine > 0.92)
      2. Relevance — rejects low-signal content
      3. Grounding — flags speculative inferences (LLM, SYSTEM_INFERRED only)

    Args:
        db_path: Path to the SQLite database.
        candidate: Candidate memory dict with keys: type, source, content, confidence.

    Returns:
        dict: Admitted (possibly modified) candidate, or None if rejected.
    """
    # Gate 1: Novelty
    result = _gate_novelty(db_path, candidate)
    if result is None:
        return None

    # Gate 2: Relevance
    result = _gate_relevance(result)
    if result is None:
        return None

    # Gate 3: Grounding (LLM, SYSTEM_INFERRED only)
    result = _gate_grounding(result)
    return result
