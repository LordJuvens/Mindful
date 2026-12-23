"""
main.py — MIND CLI entry point and conversation loop.

Thin orchestration layer. All logic lives in the imported modules.

Startup sequence:
  1. Load config (local-only — no cloud API key required)
  2. Initialise DB  (idempotent CREATE IF NOT EXISTS)
  3. Seed identity  (no-op if already seeded)
  4. Open session record
  5. Print session banner
  6. Enter main loop

Per-message loop:
  / commands → commands.py
  exit / quit → graceful shutdown
  text input  → retrieve → detect conflicts → build prompt → call LLM → extract → gate → store

Shutdown sequence:
  1. Apply decay
  2. Generate session summary
  3. Update session record
  4. Print summary stats
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone


def _now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _format_memories_for_prompt(memories: list[dict]) -> str:
    """
    Format retrieved memory records into a compact block for the system prompt.

    Args:
        memories: List of memory row dicts (may include _score).

    Returns:
        str: Formatted memory block, or 'None yet.' if empty.
    """
    if not memories:
        return "None yet."
    lines = []
    for m in memories:
        tag = f"[{m['type']}:{m['source']}]"
        lines.append(f"{tag} {m['content']}")
    return "\n".join(lines)


def _open_session(db_path: str) -> int:
    """
    Insert a new session row and return its id.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        int: New session id.
    """
    from mind.core.schema import get_connection
    conn = get_connection(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO sessions (started_at) VALUES (?)",
                (_now_iso(),),
            )
            return cursor.lastrowid
    finally:
        conn.close()


def _close_session(db_path: str, session_id: int, summary: str, memory_count: int) -> None:
    """
    Update the session record with end time, summary, and memory count.

    Args:
        db_path: Path to the SQLite database.
        session_id: The session to close.
        summary: LLM-generated session summary.
        memory_count: Total new memories stored this session.
    """
    from mind.core.schema import get_connection
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE sessions SET ended_at=?, summary=?, memory_count=? WHERE id=?",
                (_now_iso(), summary, memory_count, session_id),
            )
    finally:
        conn.close()


def _count_total_memories(db_path: str) -> int:
    """Return total count of ACTIVE memories (excluding IDENTITY)."""
    from mind.core.schema import get_connection
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM memories WHERE status='ACTIVE' AND type != 'IDENTITY'"
        ).fetchone()
        return row[0]
    finally:
        conn.close()


def _generate_session_summary(config, history: list[dict]) -> str:
    """
    Ask the local reflection model to summarise the session in 2-3 sentences.

    Args:
        config: MIND Config instance.
        history: List of {role, content} message dicts.

    Returns:
        str: Summary text, or empty string on failure.
    """
    if not history:
        return ""
    try:
        from mind.core.local_model import call_reflection_model
        transcript = "\n".join(
            f"{m['role'].upper()}: {m['content']}" for m in history
        )
        text = call_reflection_model(
            f"Summarise this session in 2-3 sentences:\n\n{transcript}",
            max_tokens=256,
        ).strip()
        if text == "[]":
            return ""
        return text
    except Exception:
        return ""


def _call_llm(config, system_prompt: str, history: list[dict]) -> str:
    """
    Send the current conversation to the local reflection model and return
    the response text. Used by the bare-bones MIND CLI — production chat in
    Mindful goes through the conversation model in Mindful, not this path.

    Args:
        config: MIND Config instance.
        system_prompt: Assembled system prompt.
        history: List of {role, content} message dicts (last 6 turns).

    Returns:
        str: Model response text, or error message.
    """
    try:
        from mind.core.local_model import call_reflection_model
        # Flatten history to a transcript; the local /api/generate endpoint
        # doesn't take structured message lists.
        transcript = "\n".join(
            f"{m['role'].upper()}: {m['content']}" for m in history
        )
        return call_reflection_model(
            transcript,
            max_tokens=2048,
            system=system_prompt,
            temperature=0.7,
        )
    except Exception as exc:
        return f"[MIND] Local model error: {exc}"


def main() -> None:
    """
    MIND CLI entry point. Runs the conversation loop until the user exits.

    Called as the `mind` console script defined in pyproject.toml.
    """
    # ── 1. Config ──────────────────────────────────────────────────────────────
    from mind.core.config import get_config
    config = get_config()
    db_path = config.db_path

    # ── 2. Initialise DB ───────────────────────────────────────────────────────
    from mind.core.schema import initialise_db
    initialise_db(db_path)

    # ── 3. Seed identity ───────────────────────────────────────────────────────
    from mind.core.identity import get_identity_prompt, seed_identity
    seed_identity(db_path)

    # ── 4. Open session ────────────────────────────────────────────────────────
    session_id = _open_session(db_path)
    total_at_start = _count_total_memories(db_path)

    # ── 5. Banner ──────────────────────────────────────────────────────────────
    print(f"\n[SESSION {session_id}] {total_at_start} memories loaded.")
    print("Type your message, a /command, or 'exit' to quit. /help for commands.\n")

    # ── 6. Conversation loop ───────────────────────────────────────────────────
    from mind.cli import commands
    from mind.memory.conflicts import format_conflict_warning
    from mind.memory.extractor import extract
    from mind.memory.gates import admit
    from mind.memory.store import save_memory, update_association
    from mind.memory.triggers import (
        check_reflection_triggers,
        get_pending_reflection,
        record_reflection_timestamp,
    )
    from mind.retrieval.retriever import classify_query_type, retrieve

    history: list[dict] = []
    session_memory_ids: list[int] = []   # All memory IDs stored this session
    new_memories_count = 0

    try:
        while True:
            try:
                user_input = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break

            if not user_input:
                continue

            # ── Command routing ────────────────────────────────────────────────
            if user_input.startswith("/"):
                commands.handle(db_path, user_input, session_id)
                continue

            # ── Exit ───────────────────────────────────────────────────────────
            if user_input.lower() in {"exit", "quit"}:
                break

            # ── a. Classify query type ─────────────────────────────────────────
            query_type = classify_query_type(user_input)

            # ── b. Retrieve relevant memories ──────────────────────────────────
            memories = retrieve(db_path, user_input, top_k=config.top_k, query_type=query_type)
            retrieved_ids = [m["id"] for m in memories if "_via_association" not in m]

            # ── b2. Collect and display conflict warnings ───────────────────────
            all_conflicts: list[dict] = []
            for m in memories:
                all_conflicts.extend(m.get("conflicts", []))
            # De-duplicate by memory id
            seen_conflict_ids: set[int] = set()
            unique_conflicts: list[dict] = []
            for c in all_conflicts:
                if c["id"] not in seen_conflict_ids:
                    seen_conflict_ids.add(c["id"])
                    unique_conflicts.append(c)

            # Partition by severity — LOW conflicts are suppressed from display
            # (already logged to audit_log by detect_conflicts)
            actionable_conflicts = [
                c for c in unique_conflicts if c.get("severity", "HIGH") != "LOW"
            ]

            conflict_warning = format_conflict_warning(unique_conflicts)
            if conflict_warning:
                print(f"\n{conflict_warning}\n")

            # ── c. Build prompt ────────────────────────────────────────────────
            identity_block = get_identity_prompt(db_path)
            memory_block = _format_memories_for_prompt(memories)
            # Only inject conflict note when HIGH or MEDIUM conflicts are present
            conflict_note = (
                f"\nNote: {len(actionable_conflicts)} conflicting memory/memories detected. "
                "Acknowledge the uncertainty where relevant."
                if actionable_conflicts else ""
            )
            system_prompt = (
                f"{identity_block}\n\n"
                f"Relevant memories:\n{memory_block}"
                f"{conflict_note}"
            )

            # Keep last 6 turns
            recent_history = history[-12:]  # 6 pairs = 12 messages

            # ── d. Call LLM ────────────────────────────────────────────────────
            messages_to_send = recent_history + [{"role": "user", "content": user_input}]
            response = _call_llm(config, system_prompt, messages_to_send)
            print(f"\nmind> {response}\n")

            # Update history
            history.append({"role": "user", "content": user_input})
            history.append({"role": "assistant", "content": response})

            # ── e–h. Extract, gate, store ──────────────────────────────────────
            candidates = extract(db_path, user_input, response)
            turn_memory_ids: list[int] = []

            for candidate in candidates:
                admitted = admit(db_path, candidate)
                if admitted is not None:
                    mem_id = save_memory(db_path, admitted, session_id)
                    turn_memory_ids.append(mem_id)
                    session_memory_ids.append(mem_id)
                    new_memories_count += 1

            # ── i. Update associations for co-retrieved + co-stored pairs ──────
            all_turn_ids = retrieved_ids + turn_memory_ids
            for i in range(len(all_turn_ids)):
                for j in range(i + 1, len(all_turn_ids)):
                    update_association(db_path, all_turn_ids[i], all_turn_ids[j])

            # ── j. Check reflection triggers ───────────────────────────────────
            # Only HIGH and MEDIUM conflicts count toward the reflection trigger
            n_new_conflicts = len(actionable_conflicts)
            fired = check_reflection_triggers(db_path, new_conflict_count=n_new_conflicts)
            if fired:
                reason_str = " + ".join(fired)
                print(
                    f"\n[MIND] ⚡ Automatic reflection recommended ({reason_str}). "
                    "Run /reflect to process.\n"
                )

    finally:
        # ── Shutdown ───────────────────────────────────────────────────────────
        print("\n[MIND] Shutting down...")

        # 0. Notify if reflection is still pending
        if get_pending_reflection(db_path):
            print(
                "  [MIND] Note: reflection was recommended this session. "
                "Run /reflect at the start of your next session."
            )

        # 1. Decay pass
        from mind.memory.decay import apply_decay
        decay_stats = apply_decay(db_path)
        if decay_stats["archived"] or decay_stats["deleted"]:
            print(
                f"  Decay: {decay_stats['archived']} archived, "
                f"{decay_stats['deleted']} deleted."
            )

        # 2. Generate session summary
        summary = _generate_session_summary(config, history)

        # 3. Close session record
        _close_session(db_path, session_id, summary, new_memories_count)

        # 4. Print final stats
        total_now = _count_total_memories(db_path)
        print(
            f"  Session ended. {new_memories_count} memories added. "
            f"{total_now} total.\n"
        )


if __name__ == "__main__":
    main()
