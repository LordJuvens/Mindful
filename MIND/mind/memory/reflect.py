"""
reflect.py — Three-stage reflection system for the /reflect command.

Reflection runs on demand (or is triggered automatically in V2) and
compacts/reviews the memory store.

Stage 1 — Consolidation:
  Clusters semantically similar SEMANTIC memories (cosine > 0.85, min size 3),
  generates a SCHEMA summary for each cluster via the local reflection model,
  and archives the source memories.

Stage 2 — Quality review:
  Identifies low-confidence, never-accessed SYSTEM_INFERRED memories and
  flags them in the audit log. Notifies the user.

Stage 3 — Focus inference (V2):
  Delegates to mind.memory.focus_inference.apply_focus_inference() which
  analyses recent memories for recurring patterns and suggests FOCUS entries
  interactively. Replaces the session-summary heuristic from V1.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from mind.core.config import get_config
from mind.core.local_model import call_reflection_model

from mind.core.schema import get_connection
from mind.retrieval.embedder import cosine_similarity, embed, load_embedding

# ── Constants ─────────────────────────────────────────────────────────────────

_CLUSTER_THRESHOLD = 0.85
_MIN_CLUSTER_SIZE = 3
_LOW_CONF_THRESHOLD = 0.4
_SESSION_LOOK_BACK = 5


def _now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _audit(conn, event_type: str, memory_id: int | None, detail: str) -> None:
    """Write a single entry to the audit_log table."""
    conn.execute(
        "INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
        (event_type, memory_id, detail, _now_iso()),
    )


# ── Stage 1: Consolidation ────────────────────────────────────────────────────


def _build_clusters(memories: list[dict]) -> list[list[dict]]:
    """
    Group memories by pairwise cosine similarity > threshold.

    Uses a greedy single-pass approach: each memory joins the first cluster
    whose centroid is similar enough, or seeds a new cluster.
    Clusters with fewer than _MIN_CLUSTER_SIZE members are discarded.

    Args:
        memories: List of memory dicts with pre-loaded embeddings in '_vec'.

    Returns:
        list of clusters (each cluster is a list of memory dicts).
    """
    clusters: list[list[dict]] = []

    for mem in memories:
        placed = False
        for cluster in clusters:
            # Compare against the first member as a simple representative
            rep = cluster[0]
            sim = cosine_similarity(mem["_vec"], rep["_vec"])
            if sim > _CLUSTER_THRESHOLD:
                cluster.append(mem)
                placed = True
                break
        if not placed:
            clusters.append([mem])

    return [c for c in clusters if len(c) >= _MIN_CLUSTER_SIZE]


def _consolidate(db_path: str) -> int:
    """
    Run Stage 1: cluster similar SEMANTIC memories and produce SCHEMA summaries.

    Returns:
        int: Number of clusters consolidated.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM memories WHERE type='SEMANTIC' AND status='ACTIVE'"
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return 0

    # Load embeddings
    memories: list[dict] = []
    for row in rows:
        vec = load_embedding(db_path, row["id"])
        if vec is None:
            continue
        m = dict(row)
        m["_vec"] = vec
        memories.append(m)

    clusters = _build_clusters(memories)
    if not clusters:
        return 0

    consolidated = 0

    for cluster in clusters:
        # Build a bullet list of cluster contents for the LLM
        bullet_list = "\n".join(f"- {m['content']}" for m in cluster)
        prompt = (
            "Synthesise the following related memories into a single, clear, "
            "self-contained summary sentence:\n\n"
            f"{bullet_list}\n\n"
            "Return only the summary sentence, no preamble."
        )
        try:
            summary_content = call_reflection_model(prompt, max_tokens=256).strip()
        except Exception as exc:
            print(f"[reflect] Consolidation model error: {exc}", file=sys.stderr)
            continue

        if not summary_content or summary_content == "[]":
            # Local model returned nothing useful — skip this cluster
            continue

        now = _now_iso()
        conn2 = get_connection(db_path)
        try:
            with conn2:
                # Insert SCHEMA memory
                cursor = conn2.execute(
                    """
                    INSERT INTO memories
                        (type, source, content, confidence, access_count,
                         decay_score, status, created_at, last_accessed)
                    VALUES ('SCHEMA', 'SYSTEM_INFERRED', ?, 0.75, 0, 1.0, 'ACTIVE', ?, ?)
                    """,
                    (summary_content, now, now),
                )
                schema_id = cursor.lastrowid

                # Store embedding for new SCHEMA memory
                vec = embed(summary_content)
                conn2.execute(
                    "INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)",
                    (schema_id, __import__("json").dumps(vec)),
                )
                _audit(conn2, "CREATED", schema_id, f"schema from {len(cluster)}-memory cluster")

                # Archive source memories
                for m in cluster:
                    conn2.execute(
                        "UPDATE memories SET status='ARCHIVED' WHERE id=?",
                        (m["id"],),
                    )
                    _audit(conn2, "ARCHIVED", m["id"], f"consolidated into schema {schema_id}")

            consolidated += 1
        finally:
            conn2.close()

    return consolidated


# ── Stage 2: Quality review ────────────────────────────────────────────────────


def _quality_review(db_path: str, session_id: int = 0) -> int:
    """
    Flag low-confidence, never-accessed SYSTEM_INFERRED memories.

    Also logs each flagged memory to the persistent suggestions log as a
    MEMORY_REVIEW entry so the user can review it later via /suggestions.

    Args:
        db_path: Path to the SQLite database.
        session_id: Current session id, forwarded to the suggestions log.

    Returns:
        int: Number of memories flagged.
    """
    from mind.memory.suggestions import append_suggestion

    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, content, confidence FROM memories
            WHERE source='SYSTEM_INFERRED'
              AND confidence < ?
              AND access_count = 0
              AND status = 'ACTIVE'
            """,
            (_LOW_CONF_THRESHOLD,),
        ).fetchall()
        count = len(rows)
        if count > 0:
            with conn:
                for row in rows:
                    _audit(
                        conn, "FLAGGED", row["id"],
                        "low confidence, never accessed"
                    )
                    try:
                        append_suggestion(
                            "MEMORY_REVIEW",
                            content=row["content"],
                            rationale=(
                                f"Low confidence ({row['confidence']:.2f}), never accessed."
                            ),
                            source="quality_review",
                            session_id=session_id,
                        )
                    except Exception:
                        pass
        return count
    finally:
        conn.close()


# ── Stage 3: Focus inference (V2) ─────────────────────────────────────────────


def _suggest_focus(db_path: str, session_id: int = 0, auto_confirm: bool = False) -> None:
    """
    Delegate focus suggestion to the V2 focus_inference module.

    Calls apply_focus_inference() which analyses recent ACTIVE memories
    for recurring patterns, presents candidates to the user interactively,
    and adds accepted ones via add_focus().

    Args:
        db_path: Path to the SQLite database.
        session_id: Current session id, forwarded to the suggestions log.
        auto_confirm: If True, skip interactive prompts and log candidates as
                      PENDING. Pass True when calling from a background thread.
    """
    from mind.memory.focus_inference import apply_focus_inference
    apply_focus_inference(db_path, session_id=session_id, auto_confirm=auto_confirm)


# ── Public API ─────────────────────────────────────────────────────────────────


def run_reflection(
    db_path: str,
    triggered_by: str = "user",
    session_id: int = 0,
    deep: bool = False,
    auto_confirm: bool = False,
) -> None:
    """
    Execute reflection stages in sequence.

    Stage 1 — Consolidation: cluster and summarise similar SEMANTIC memories.
    Stage 2 — Quality review: flag low-confidence never-accessed inferences
              and log them to the persistent suggestions log.
    Stage 3 — Focus inference (V2): propose focus entries from memory patterns,
              logging outcomes to the persistent suggestions log.
    Stage 4 — Belief extraction (new): extract stable belief statements from
              recent episodic memories and store as BELIEF memories.
    Stage 5 — Belief contradiction detection (new): compare new beliefs against
              existing beliefs and store CONTRADICTION memories where conflicts
              are found.
    Stage 6 — Pattern extraction (deep only, new): identify recurring behavioural
              patterns across episodic memories; store as PATTERN memories.

    Args:
        db_path: Path to the SQLite database.
        triggered_by: Origin of the reflection call — 'user', 'threshold',
                      'conflict', or 'drift'. Used for audit logging only.
        session_id: Current session id, forwarded to the suggestions log so
                    entries can be correlated with the session that created them.
        deep: If True, also run the heavier pattern extraction stage (Stage 6).
              Intended for deep-sleep reflection only, not quick reflects.
        auto_confirm: If True, Stage 3 focus inference will skip interactive
                      prompts and queue candidates as PENDING instead of calling
                      input(). Must be True when called from a background thread.
    """
    print(f"[reflect] Starting reflection (triggered_by={triggered_by}, deep={deep})...")

    print("[reflect] Stage 1: Consolidation...")
    clusters_done = _consolidate(db_path)
    print(f"  {clusters_done} cluster(s) consolidated into SCHEMA memories.")

    print("[reflect] Stage 2: Quality review...")
    flagged = _quality_review(db_path, session_id=session_id)
    if flagged > 0:
        print(f"  {flagged} low-confidence memories flagged. Use /audit or /suggestions to inspect.")
    else:
        print("  No low-confidence memories to flag.")

    print("[reflect] Stage 3: Focus inference...")
    _suggest_focus(db_path, session_id=session_id, auto_confirm=auto_confirm)

    print("[reflect] Stage 4: Belief extraction...")
    new_beliefs = _extract_and_store_beliefs(db_path, session_id=session_id)
    print(f"  {len(new_beliefs)} new belief(s) extracted.")

    if new_beliefs:
        print("[reflect] Stage 5: Belief contradiction detection...")
        contradictions = _detect_and_store_belief_contradictions(
            db_path, new_beliefs, session_id=session_id
        )
        print(f"  {len(contradictions)} contradiction(s) flagged.")
    else:
        print("[reflect] Stage 5: Skipped (no new beliefs).")

    if deep:
        print("[reflect] Stage 6: Pattern extraction (deep)...")
        patterns = _extract_and_store_patterns(db_path, session_id=session_id)
        print(f"  {len(patterns)} pattern(s) extracted.")
    else:
        print("[reflect] Stage 6: Skipped (not a deep reflect).")

    print("[reflect] Reflection complete.")


# ── Stage 4: Belief extraction ────────────────────────────────────────────────


def parse_json_objects(raw: str, key: str) -> list:
    """
    Collect every JSON object that has *key* from a model's answer.

    Small models wrap JSON in code fences, write several arrays in a row, put
    bare objects on separate lines, or get cut off at the token limit. All
    complete objects are kept instead of losing the whole answer.
    """
    import json

    decoder = json.JSONDecoder()
    found: list = []
    pos = 0
    while True:
        starts = [i for i in (raw.find("[", pos), raw.find("{", pos)) if i >= 0]
        if not starts:
            return found
        pos = min(starts)
        try:
            value, pos = decoder.raw_decode(raw, pos)
        except json.JSONDecodeError:
            pos += 1
            continue
        items = value if isinstance(value, list) else [value]
        found.extend(x for x in items if isinstance(x, dict) and key in x)


def extract_beliefs(memories: list, existing_beliefs: list) -> list:
    """
    Send recent episodic memories to the local reflection model and extract
    belief statements.

    Beliefs represent what the user believes or values, conclusions reached in
    conversation, preferences or dislikes, and what the user is working toward.
    Only stable, repeated-signal beliefs — not passing thoughts — are extracted.

    Args:
        memories: List of recent memory dicts (episodic, typically last N).
        existing_beliefs: List of existing BELIEF memory dicts (to avoid duplicates).

    Returns:
        list of dicts: [{"belief": "...", "confidence": 0.0–1.0, "source": "..."}]
        Returns empty list on any failure.
    """
    if not memories:
        return []

    bullet_list = "\n".join(f"- {m.get('content', '')[:200]}" for m in memories[:20])
    existing_list = "\n".join(
        f"- {b.get('content', '').replace('[BELIEF] ', '')[:120]}"
        for b in existing_beliefs[:10]
    )

    prompt = (
        "You are extracting belief statements from conversation memories for a personal AI companion.\n\n"
        "Recent memories:\n"
        f"{bullet_list}\n\n"
        + (f"Already known beliefs (do NOT repeat these):\n{existing_list}\n\n" if existing_beliefs else "")
        + "Extract up to 5 NEW, stable beliefs from the memories above.\n"
        "Only extract beliefs that are clearly supported and stable — not passing thoughts.\n\n"
        "Return ONLY a JSON array. Example:\n"
        '[{"belief": "The user values deep work over shallow multitasking", "confidence": 0.85, '
        '"source": "repeated across multiple sessions"}]\n\n'
        "If no clear beliefs can be extracted, return an empty array []."
    )

    try:
        raw = call_reflection_model(prompt, max_tokens=512).strip()
        # Strip markdown fences if present
        return parse_json_objects(raw, "belief")
    except Exception as exc:
        print(f"[reflect] Belief extraction error: {exc}", file=sys.stderr)

    return []


def _extract_and_store_beliefs(db_path: str, session_id: int = 0) -> list:
    """
    Run belief extraction and persist new beliefs as BELIEF memories.

    Returns:
        list of newly stored belief memory dicts.
    """
    # Load recent episodic memories (last 30)
    conn = get_connection(db_path)
    try:
        episodic_rows = conn.execute(
            "SELECT * FROM memories WHERE type='EPISODIC' AND status='ACTIVE' "
            "ORDER BY created_at DESC LIMIT 30"
        ).fetchall()
        existing_belief_rows = conn.execute(
            "SELECT * FROM memories WHERE type='BELIEF' AND status='ACTIVE'"
        ).fetchall()
    finally:
        conn.close()

    memories = [dict(r) for r in episodic_rows]
    existing_beliefs = [dict(r) for r in existing_belief_rows]

    new_belief_defs = extract_beliefs(memories, existing_beliefs)
    stored: list[dict] = []
    now = _now_iso()

    for b in new_belief_defs:
        belief_text = b.get("belief", "").strip()
        confidence = float(b.get("confidence", 0.7))
        if not belief_text or confidence < 0.5:
            continue

        content = f"[BELIEF] {belief_text}"
        conn2 = get_connection(db_path)
        try:
            with conn2:
                cursor = conn2.execute(
                    """
                    INSERT INTO memories
                        (type, source, content, confidence, access_count,
                         decay_score, status, created_at, last_accessed, session_id)
                    VALUES ('BELIEF', 'SYSTEM_INFERRED', ?, ?, 0, 1.0, 'ACTIVE', ?, ?, ?)
                    """,
                    (content, confidence, now, now, session_id),
                )
                new_id = cursor.lastrowid
                vec = embed(content)
                conn2.execute(
                    "INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)",
                    (new_id, __import__("json").dumps(vec)),
                )
                _audit(conn2, "CREATED", new_id,
                       f"type=BELIEF source=reflect conf={confidence:.2f}")
            stored.append({"id": new_id, "content": content, "confidence": confidence})
        except Exception as exc:
            print(f"[reflect] Belief store error: {exc}", file=sys.stderr)
        finally:
            conn2.close()

    return stored


# ── Stage 5: Belief contradiction detection ───────────────────────────────────


def detect_contradictions(new_beliefs: list, existing_beliefs: list) -> list:
    """
    Compare new beliefs against existing beliefs to detect contradictions.

    Uses cosine similarity to find topically related pairs (> 0.65), then
    asks the local reflection model whether the pair is genuinely
    contradictory.

    Args:
        new_beliefs: Freshly extracted belief dicts (with 'content' and embedding).
        existing_beliefs: Pre-existing BELIEF memory dicts.

    Returns:
        list of contradiction dicts:
        [{"belief_a": "...", "belief_b": "...", "explanation": "..."}]
    """
    if not new_beliefs or not existing_beliefs:
        return []

    contradictions = []

    # Embed each stored belief once, not once per new belief.
    old_pairs = []
    for old_b in existing_beliefs:
        old_text = old_b.get("content", "").replace("[BELIEF] ", "")
        if old_text:
            old_pairs.append((old_text, embed(old_text)))

    for new_b in new_beliefs:
        new_text = new_b.get("content", "").replace("[BELIEF] ", "")
        if not new_text:
            continue
        new_vec = embed(new_text)

        for old_text, old_vec in old_pairs:
            if old_text == new_text:
                continue
            sim = cosine_similarity(new_vec, old_vec)

            # Only check semantically related beliefs
            if sim < 0.65:
                continue

            prompt = (
                "Do these two belief statements directly contradict each other?\n"
                "Answer YES only if they cannot both be true.\n"
                "Answer NO if they are consistent, complementary, or reflect different times.\n"
                "Reply with YES or NO, then one sentence of explanation.\n\n"
                f"Belief A: {new_text}\n"
                f"Belief B: {old_text}"
            )
            try:
                answer = call_reflection_model(prompt, max_tokens=64).strip()
                if answer.upper().startswith("YES"):
                    explanation = answer[3:].strip(" .,")
                    contradictions.append({
                        "belief_a": new_text,
                        "belief_b": old_text,
                        "explanation": explanation,
                    })
            except Exception as exc:
                print(f"[reflect] Contradiction check error: {exc}", file=sys.stderr)

    return contradictions


def _detect_and_store_belief_contradictions(
    db_path: str, new_beliefs: list, session_id: int = 0
) -> list:
    """
    Run contradiction detection on new beliefs and store findings.

    Returns:
        list of stored CONTRADICTION memory dicts.
    """
    conn = get_connection(db_path)
    try:
        existing_rows = conn.execute(
            "SELECT * FROM memories WHERE type='BELIEF' AND status='ACTIVE'"
        ).fetchall()
    finally:
        conn.close()

    existing_beliefs = [dict(r) for r in existing_rows]
    contradictions = detect_contradictions(new_beliefs, existing_beliefs)
    stored: list[dict] = []
    now = _now_iso()

    for c in contradictions:
        content = (
            f"[CONTRADICTION] '{c['belief_a']}' conflicts with '{c['belief_b']}'. "
            f"{c.get('explanation', '')}"
        )
        conn2 = get_connection(db_path)
        try:
            with conn2:
                cursor = conn2.execute(
                    """
                    INSERT INTO memories
                        (type, source, content, confidence, access_count,
                         decay_score, status, created_at, last_accessed, session_id)
                    VALUES ('CONTRADICTION', 'SYSTEM_INFERRED', ?, 0.8, 0, 1.0, 'ACTIVE', ?, ?, ?)
                    """,
                    (content, now, now, session_id),
                )
                new_id = cursor.lastrowid
                vec = embed(content)
                conn2.execute(
                    "INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)",
                    (new_id, __import__("json").dumps(vec)),
                )
                _audit(conn2, "CREATED", new_id,
                       "type=CONTRADICTION source=belief_conflict_detection")
            stored.append({"id": new_id, "content": content})
        except Exception as exc:
            print(f"[reflect] Contradiction store error: {exc}", file=sys.stderr)
        finally:
            conn2.close()

    return stored


# ── Stage 6: Pattern extraction (deep only) ───────────────────────────────────


def extract_patterns(episodic_memories: list, existing_patterns: list) -> list:
    """
    Identify recurring behavioural patterns across episodic memories.

    Looks for:
    - "When X happens, Y tends to follow"
    - "The user typically does X during Y context"
    - "X and Y topics appear together frequently"

    Only patterns observed at least twice are returned.

    Args:
        episodic_memories: Recent episodic memory dicts.
        existing_patterns: Pre-existing PATTERN memory dicts.

    Returns:
        list of pattern dicts:
        [{"pattern": "...", "confidence": 0.0–1.0,
          "occurrences": N, "prediction": "..."}]
    """
    if len(episodic_memories) < 6:
        return []

    bullet_list = "\n".join(
        f"- {m.get('content', '')[:200]}" for m in episodic_memories[:40]
    )
    existing_list = "\n".join(
        f"- {p.get('content', '').replace('[PATTERN] ', '')[:120]}"
        for p in existing_patterns[:10]
    )

    prompt = (
        "You are a pattern analyst for a personal AI companion's memory system.\n\n"
        "Memory entries (chronological):\n"
        f"{bullet_list}\n\n"
        + (f"Already known patterns (do NOT repeat):\n{existing_list}\n\n"
           if existing_patterns else "")
        + "Identify up to 5 NEW recurring patterns. Only include patterns with at least 2 clear instances.\n"
        "Look for: behavioural sequences, topic co-occurrences, time-of-day patterns, "
        "recurring frustrations or successes.\n\n"
        "Return ONLY a JSON array. Example:\n"
        '[{"pattern": "User works in deep focus bursts then switches to broad reading", '
        '"confidence": 0.8, "occurrences": 3, '
        '"prediction": "After a long focused session, expect a context-switching phase"}]\n\n'
        "If no clear new patterns are found, return []."
    )

    try:
        raw = call_reflection_model(prompt, max_tokens=640).strip()
        return parse_json_objects(raw, "pattern")
    except Exception as exc:
        print(f"[reflect] Pattern extraction error: {exc}", file=sys.stderr)

    return []


def _extract_and_store_patterns(db_path: str, session_id: int = 0) -> list:
    """
    Run pattern extraction and persist new patterns as PATTERN memories.

    Returns:
        list of newly stored pattern memory dicts.
    """
    conn = get_connection(db_path)
    try:
        episodic_rows = conn.execute(
            "SELECT * FROM memories WHERE type='EPISODIC' AND status='ACTIVE' "
            "ORDER BY created_at DESC LIMIT 60"
        ).fetchall()
        pattern_rows = conn.execute(
            "SELECT * FROM memories WHERE type='PATTERN' AND status='ACTIVE'"
        ).fetchall()
    finally:
        conn.close()

    memories = [dict(r) for r in episodic_rows]
    existing_patterns = [dict(r) for r in pattern_rows]

    new_pattern_defs = extract_patterns(memories, existing_patterns)
    stored: list[dict] = []
    now = _now_iso()

    for p in new_pattern_defs:
        pattern_text = p.get("pattern", "").strip()
        confidence = float(p.get("confidence", 0.6))
        occurrences = int(p.get("occurrences", 2))
        prediction = p.get("prediction", "").strip()
        if not pattern_text or occurrences < 2 or confidence < 0.5:
            continue

        content = (
            f"[PATTERN] {pattern_text} "
            f"(seen {occurrences}x, conf={confidence:.2f}). "
            f"Prediction: {prediction}"
        )
        conn2 = get_connection(db_path)
        try:
            with conn2:
                cursor = conn2.execute(
                    """
                    INSERT INTO memories
                        (type, source, content, confidence, access_count,
                         decay_score, status, created_at, last_accessed, session_id)
                    VALUES ('PATTERN', 'SYSTEM_INFERRED', ?, ?, 0, 1.0, 'ACTIVE', ?, ?, ?)
                    """,
                    (content, confidence, now, now, session_id),
                )
                new_id = cursor.lastrowid
                vec = embed(content)
                conn2.execute(
                    "INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)",
                    (new_id, __import__("json").dumps(vec)),
                )
                _audit(conn2, "CREATED", new_id,
                       f"type=PATTERN occurrences={occurrences} conf={confidence:.2f}")
            stored.append({"id": new_id, "content": content, "confidence": confidence})
        except Exception as exc:
            print(f"[reflect] Pattern store error: {exc}", file=sys.stderr)
        finally:
            conn2.close()

    return stored
