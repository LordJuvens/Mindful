"""
focus_inference.py — Automatic focus candidate inference from recent memories.

Analyses recent ACTIVE memories to suggest new FOCUS entries that capture
emerging patterns without requiring the user to identify them manually.

The module replaces the heuristic Stage 3 suggestion in reflect.py with a
structured, testable pipeline:

  1. infer_focus_candidates(db_path) — score and rank potential focus topics
  2. apply_focus_inference(db_path)  — interactively prompt and apply accepted ones

Public API
----------
infer_focus_candidates(db_path, n_recent=50, top_n=5) -> list[dict]
    Return up to top_n candidate focus entries ranked by relevance score.
    Each dict has keys: 'text', 'score', 'support_count', 'source_ids'.

apply_focus_inference(db_path, candidates=None) -> list[str]
    Present candidates to the user interactively and add accepted ones.
    Returns list of newly added focus texts.
"""

from __future__ import annotations

from mind.core.local_model import call_reflection_model
from mind.core.schema import get_connection

# Reflection model for focus inference is resolved at call time via
# call_reflection_model(); no module-level model constant needed.

# How many recent memories to sample for inference
_DEFAULT_N_RECENT = 50
# Maximum candidates to surface per run
_DEFAULT_TOP_N = 5
# Minimum number of supporting memories for a candidate to be considered
_MIN_SUPPORT = 2


# ── Candidate inference ──────────────────────────────────────────────────────


def _get_recent_memories(db_path: str, n: int) -> list[dict]:
    """
    Fetch the most recent n ACTIVE non-IDENTITY memories.

    Args:
        db_path: Path to the SQLite database.
        n: Maximum number of memories to fetch.

    Returns:
        List of memory row dicts.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, type, source, content
            FROM memories
            WHERE status = 'ACTIVE' AND type != 'IDENTITY'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (n,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _get_existing_focus_texts(db_path: str) -> set[str]:
    """
    Return the set of lower-cased content strings for all existing FOCUS entries.

    Used to guard against adding exact duplicates.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        Set of lowercase focus content strings.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT content FROM memories WHERE type='IDENTITY' AND source='DOC_EXTRACTED' AND status='ACTIVE'"
        ).fetchall()
        return {row["content"].strip().lower() for row in rows}
    finally:
        conn.close()


def _llm_infer_candidates(memories: list[dict], existing_focus: set[str], top_n: int) -> list[dict]:
    """
    Ask the LLM to identify recurring themes suitable for FOCUS entries.

    Args:
        memories: List of recent memory dicts.
        existing_focus: Already-active focus texts (to avoid duplicates).
        top_n: Maximum number of candidates to return.

    Returns:
        List of candidate dicts with 'text' and 'support_count' keys.
        Returns empty list on error.
    """
    if not memories:
        return []

    # Build a compact numbered list of memory contents
    numbered = "\n".join(
        f"{i + 1}. [{m['type']}] {m['content'][:150]}"
        for i, m in enumerate(memories)
    )
    existing_str = (
        "\n".join(f"- {t}" for t in sorted(existing_focus))
        if existing_focus
        else "(none)"
    )

    prompt = (
        "You are analysing a user's personal memory store to find recurring themes.\n\n"
        f"Recent memories (newest first):\n{numbered}\n\n"
        f"Existing focus entries (do NOT repeat these):\n{existing_str}\n\n"
        f"Task: Identify up to {top_n} distinct recurring themes or goals that appear "
        "in at least 2 of the memories above and are NOT already in the existing focus list.\n\n"
        "For each theme, output a single line in this exact format:\n"
        "FOCUS: <concise focus statement> | SUPPORT: <comma-separated memory numbers>\n\n"
        "Rules:\n"
        "- Each focus statement must be a short, specific, actionable phrase (max 15 words).\n"
        "- Do not repeat any existing focus entry.\n"
        "- If fewer than 2 memories support a theme, skip it.\n"
        "- Output ONLY the FOCUS lines, nothing else."
    )

    try:
        raw = call_reflection_model(prompt, max_tokens=512).strip()
    except Exception:
        return []

    candidates = []
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("FOCUS:"):
            continue
        # Parse: FOCUS: <text> | SUPPORT: <nums>
        parts = line[len("FOCUS:"):].split("|")
        if len(parts) < 2:
            continue
        text = parts[0].strip()
        support_part = parts[1].strip()
        if support_part.startswith("SUPPORT:"):
            support_str = support_part[len("SUPPORT:"):].strip()
            try:
                support_nums = [int(x.strip()) for x in support_str.split(",") if x.strip().isdigit()]
            except ValueError:
                support_nums = []
        else:
            support_nums = []

        if not text or text.lower() in existing_focus:
            continue
        if len(support_nums) < _MIN_SUPPORT:
            continue

        candidates.append({
            "text": text,
            "support_count": len(support_nums),
            "support_indices": support_nums,
        })

    return candidates[:top_n]


def infer_focus_candidates(
    db_path: str,
    n_recent: int = _DEFAULT_N_RECENT,
    top_n: int = _DEFAULT_TOP_N,
) -> list[dict]:
    """
    Analyse recent memories and return focus candidates ranked by support.

    Args:
        db_path: Path to the SQLite database.
        n_recent: How many recent memories to sample (default 50).
        top_n: Maximum candidates to return (default 5).

    Returns:
        List of candidate dicts, each with:
          - 'text': str — the suggested focus phrase
          - 'score': float — normalised relevance score (support / n_recent)
          - 'support_count': int — number of supporting memories
          - 'source_ids': list[int] — memory ids that support this candidate
    """
    memories = _get_recent_memories(db_path, n_recent)
    if not memories:
        return []

    existing_focus = _get_existing_focus_texts(db_path)
    raw_candidates = _llm_infer_candidates(memories, existing_focus, top_n)

    # Resolve support_indices → actual memory ids
    results: list[dict] = []
    for cand in raw_candidates:
        source_ids = []
        for idx in cand.get("support_indices", []):
            mem_index = idx - 1  # 1-based → 0-based
            if 0 <= mem_index < len(memories):
                source_ids.append(memories[mem_index]["id"])

        support_count = cand["support_count"]
        score = min(1.0, support_count / max(n_recent, 1))

        results.append({
            "text": cand["text"],
            "score": score,
            "support_count": support_count,
            "source_ids": source_ids,
        })

    # Sort by support_count descending
    results.sort(key=lambda x: x["support_count"], reverse=True)
    return results


# ── Interactive application ───────────────────────────────────────────────────


def apply_focus_inference(
    db_path: str,
    candidates: list[dict] | None = None,
    session_id: int = 0,
    auto_confirm: bool = False,
) -> list[str]:
    """
    Present inferred focus candidates to the user and apply accepted ones.

    If *candidates* is None, calls infer_focus_candidates() first.

    Interaction: for each candidate, prints a Y/N prompt.
    - Accepted: added via ``mind.core.identity.add_focus`` and logged as
      ACCEPTED in the suggestions log.
    - Declined: logged as DECLINED in the suggestions log.
    - Non-interactive (EOFError / KeyboardInterrupt): all remaining candidates
      are logged as PENDING so they surface in ``/suggestions`` later.
    - auto_confirm=True: skips all prompts and logs candidates as PENDING for
      later review via /suggestions. Use when calling from a background thread
      where stdin is not available.
    Exact duplicates of existing focus entries are silently skipped.

    Args:
        db_path: Path to the SQLite database.
        candidates: Pre-computed candidate list, or None to compute fresh.
        session_id: Current session id, forwarded to the suggestions log.
        auto_confirm: If True, skip interactive prompts and log all candidates
                      as PENDING instead of blocking on input(). Default False.

    Returns:
        list[str]: Texts of successfully added focus entries.
    """
    if candidates is None:
        candidates = infer_focus_candidates(db_path)

    if not candidates:
        print("[focus_inference] No new focus candidates identified.")
        return []

    from mind.core.identity import add_focus, get_focus_entries
    from mind.memory.suggestions import append_suggestion

    existing_texts = {e["content"].strip().lower() for e in get_focus_entries(db_path)}
    added: list[str] = []

    print(f"\n[focus_inference] {len(candidates)} candidate focus entr{'y' if len(candidates) == 1 else 'ies'} identified:")
    for i, cand in enumerate(candidates, 1):
        print(
            f"  [{i}] \"{cand['text']}\""
            f"  (supported by {cand['support_count']} memories)"
        )

    print()

    # When auto_confirm=True (e.g. called from a background thread), skip
    # interactive prompts entirely and queue all candidates as PENDING for
    # the user to review later via /suggestions.
    if auto_confirm:
        for cand in candidates:
            text = cand["text"]
            support_count = cand.get("support_count", 0)
            rationale = f"Supported by {support_count} memor{'y' if support_count == 1 else 'ies'}."
            if text.strip().lower() in existing_texts:
                print(f"  [skip] Already in focus: \"{text}\"")
                continue
            append_suggestion(
                "FOCUS", text, rationale, "focus_inference", session_id,
                status="PENDING",
            )
            print(f"  [focus_inference] Queued as pending: \"{text}\"")
        print("[focus_inference] Candidates queued for review (auto_confirm mode).")
        return added

    interrupted = False
    for cand in candidates:
        text = cand["text"]
        support_count = cand.get("support_count", 0)
        rationale = f"Supported by {support_count} memor{'y' if support_count == 1 else 'ies'}."

        if text.strip().lower() in existing_texts:
            print(f"  [skip] Already in focus: \"{text}\"")
            continue

        if interrupted:
            # User interrupted earlier — log remaining as PENDING for later review
            append_suggestion(
                "FOCUS", text, rationale, "focus_inference", session_id,
                status="PENDING",
            )
            continue

        try:
            answer = input(f"  Add focus: \"{text}\"? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            interrupted = True
            # Log this candidate (and remaining) as PENDING
            append_suggestion(
                "FOCUS", text, rationale, "focus_inference", session_id,
                status="PENDING",
            )
            continue

        if answer in {"y", "yes"}:
            add_focus(db_path, text)
            existing_texts.add(text.strip().lower())
            added.append(text)
            print(f"  [focus] Added: \"{text}\"")
            append_suggestion(
                "FOCUS", text, rationale, "focus_inference", session_id,
                status="ACCEPTED",
            )
        else:
            append_suggestion(
                "FOCUS", text, rationale, "focus_inference", session_id,
                status="DECLINED",
            )

    if not added:
        print("[focus_inference] No focus entries added.")
    return added
