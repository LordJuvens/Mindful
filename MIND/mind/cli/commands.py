"""
commands.py — Slash command handlers for the MIND CLI.

All commands are routed from main.py via `handle(db_path, input_str, session_id)`.
Each command function receives `db_path` as its first argument and any
parsed arguments from the command string.

Available commands:
  /feed <path>         Ingest a .txt or .md file into memory
  /reflect             Run the three-stage reflection pipeline
  /memories [n]        List last n ACTIVE memories (default 20)
  /search <query>      Search memories by semantic similarity
  /focus <text>        Add a FOCUS entry to the identity layer
  /unfocus <id>        Remove a FOCUS entry by memory id
  /identity            Display core traits and focus entries
  /history [n]         Show last n session summaries (default 5)
  /audit [n]           Show last n audit log entries (default 20)
  /stats               Memory counts and system statistics
  /suggestions         List pending suggestions from the suggestions log
  /help                List all commands with descriptions
"""

from __future__ import annotations

# ── Helpers ────────────────────────────────────────────────────────────────────


def _truncate(text: str, max_len: int = 80) -> str:
    """Truncate text to max_len characters with ellipsis."""
    text = text.replace("\n", " ")
    if len(text) <= max_len:
        return text
    return text[:max_len - 3] + "..."


def _divider(label: str = "") -> str:
    """Return a simple text divider."""
    if label:
        return f"── {label} {'─' * (40 - len(label))}"
    return "─" * 44


# ── Command handlers ───────────────────────────────────────────────────────────


def cmd_feed(db_path: str, args: str, session_id: int) -> None:
    """
    Ingest a file into the memory store.

    Usage: /feed <filepath>
    Supported: .txt, .md

    Args:
        db_path: Path to the SQLite database.
        args: File path string.
        session_id: Current session id.
    """
    if not args.strip():
        print("[feed] Usage: /feed <filepath>")
        return
    from mind.memory.feeder import feed_file
    feed_file(db_path, args.strip(), session_id)


def cmd_reflect(db_path: str, session_id: int = 0) -> None:
    """
    Run the three-stage reflection pipeline and record the timestamp.

    Args:
        db_path: Path to the SQLite database.
        session_id: Current session id, forwarded to the suggestions log.
    """
    from mind.memory.reflect import run_reflection
    from mind.memory.triggers import record_reflection_timestamp
    run_reflection(db_path, triggered_by="user", session_id=session_id)
    record_reflection_timestamp(db_path)


def cmd_memories(db_path: str, args: str) -> None:
    """
    List the most recent ACTIVE memories.

    Usage: /memories [n]  (default n=20)

    Args:
        db_path: Path to the SQLite database.
        args: Optional integer limit.
    """
    try:
        n = int(args.strip()) if args.strip() else 20
    except ValueError:
        n = 20

    from mind.core.schema import get_connection
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, type, source, confidence, content, created_at
            FROM memories
            WHERE status='ACTIVE' AND type != 'IDENTITY'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (n,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        print("[memories] No active memories yet.")
        return

    print(_divider(f"Last {len(rows)} memories"))
    for row in rows:
        conf = f"{row['confidence']:.2f}"
        preview = _truncate(row["content"])
        print(f"  [{row['id']:>4}] {row['type']:<10} {row['source']:<18} conf={conf}  {preview}")
    print()


def cmd_search(db_path: str, args: str) -> None:
    """
    Search memories by semantic similarity.

    Usage: /search <query>

    Args:
        db_path: Path to the SQLite database.
        args: Query string.
    """
    if not args.strip():
        print("[search] Usage: /search <query>")
        return

    from mind.retrieval.retriever import classify_query_type, retrieve
    query = args.strip()
    query_type = classify_query_type(query)
    results = retrieve(db_path, query, top_k=10, query_type=query_type)

    if not results:
        print("[search] No results found.")
        return

    print(_divider(f"Search: {_truncate(query, 30)}"))
    for m in results:
        score = m.get("_score", 0.0)
        via = " (assoc)" if m.get("_via_association") else ""
        preview = _truncate(m["content"])
        print(
            f"  [{m['id']:>4}] score={score:.3f}{via}  "
            f"{m['type']:<10} {preview}"
        )
    print()


def cmd_focus(db_path: str, args: str) -> None:
    """
    Add a FOCUS entry to the identity layer.

    Usage: /focus <text>

    Args:
        db_path: Path to the SQLite database.
        args: Focus text.
    """
    if not args.strip():
        print("[focus] Usage: /focus <text>")
        return
    from mind.core.identity import add_focus
    new_id = add_focus(db_path, args.strip())
    print(f"[focus] Added focus [{new_id}]: {args.strip()}")


def cmd_unfocus(db_path: str, args: str) -> None:
    """
    Remove a FOCUS entry by memory id.

    Usage: /unfocus <id>

    Args:
        db_path: Path to the SQLite database.
        args: Integer memory id.
    """
    try:
        focus_id = int(args.strip())
    except (ValueError, AttributeError):
        print("[unfocus] Usage: /unfocus <id>")
        return
    from mind.core.identity import remove_focus
    success = remove_focus(db_path, focus_id)
    if success:
        print(f"[unfocus] Focus [{focus_id}] removed.")
    else:
        print(f"[unfocus] No focus entry found with id {focus_id}.")


def cmd_identity(db_path: str) -> None:
    """
    Display core traits and current focus entries.

    Args:
        db_path: Path to the SQLite database.
    """
    from mind.core.identity import list_identity
    data = list_identity(db_path)

    print(_divider("Core Identity"))
    for item in data["core"]:
        print(f"  - {item['content']}")

    print(_divider("Focus"))
    if data["focus"]:
        for item in data["focus"]:
            print(f"  [{item['id']}] {item['content']}")
    else:
        print("  (no focus entries — use /focus <text> to add one)")
    print()


def cmd_history(db_path: str, args: str) -> None:
    """
    Display the most recent session summaries.

    Usage: /history [n]  (default n=5)

    Args:
        db_path: Path to the SQLite database.
        args: Optional integer limit.
    """
    try:
        n = int(args.strip()) if args.strip() else 5
    except ValueError:
        n = 5

    from mind.core.schema import get_connection
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, started_at, ended_at, memory_count, summary
            FROM sessions
            ORDER BY id DESC
            LIMIT ?
            """,
            (n,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        print("[history] No sessions recorded yet.")
        return

    print(_divider(f"Last {len(rows)} sessions"))
    for row in rows:
        ended = row["ended_at"][:10] if row["ended_at"] else "ongoing"
        summary = _truncate(row["summary"] or "(no summary)", 60)
        print(f"  [S{row['id']}] {row['started_at'][:10]} → {ended}  +{row['memory_count']}m  {summary}")
    print()


def cmd_audit(db_path: str, args: str) -> None:
    """
    Display the most recent audit log entries.

    Usage: /audit [n]  (default n=20)

    Args:
        db_path: Path to the SQLite database.
        args: Optional integer limit.
    """
    try:
        n = int(args.strip()) if args.strip() else 20
    except ValueError:
        n = 20

    from mind.core.schema import get_connection
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, event_type, memory_id, detail, timestamp
            FROM audit_log
            ORDER BY id DESC
            LIMIT ?
            """,
            (n,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        print("[audit] No audit entries yet.")
        return

    print(_divider(f"Last {len(rows)} audit entries"))
    for row in rows:
        mid = f"m{row['memory_id']}" if row["memory_id"] else "    "
        detail = _truncate(row["detail"] or "", 50)
        ts = row["timestamp"][:19].replace("T", " ")
        print(f"  [{row['id']:>5}] {ts}  {row['event_type']:<12} {mid:<6}  {detail}")
    print()


def cmd_stats(db_path: str) -> None:
    """
    Display memory and session statistics.

    Args:
        db_path: Path to the SQLite database.
    """
    from mind.core.schema import get_connection
    conn = get_connection(db_path)
    try:
        # Counts by type
        type_rows = conn.execute(
            "SELECT type, COUNT(*) as cnt FROM memories WHERE status='ACTIVE' GROUP BY type"
        ).fetchall()

        # Counts by source
        src_rows = conn.execute(
            "SELECT source, COUNT(*) as cnt FROM memories WHERE status='ACTIVE' GROUP BY source"
        ).fetchall()

        # Counts by status
        status_rows = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM memories GROUP BY status"
        ).fetchall()

        # Session count
        session_count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

        # Oldest active memory
        oldest = conn.execute(
            "SELECT MIN(created_at) FROM memories WHERE status='ACTIVE' AND type != 'IDENTITY'"
        ).fetchone()[0]
    finally:
        conn.close()

    print(_divider("MIND Stats"))
    print("  By type (ACTIVE):")
    for row in type_rows:
        print(f"    {row['type']:<15} {row['cnt']}")
    print("  By source (ACTIVE):")
    for row in src_rows:
        print(f"    {row['source']:<20} {row['cnt']}")
    print("  By status (all):")
    for row in status_rows:
        print(f"    {row['status']:<12} {row['cnt']}")
    print(f"  Sessions: {session_count}")
    if oldest:
        print(f"  Oldest memory: {oldest[:10]}")
    print()


def cmd_suggestions() -> None:
    """
    Display all pending suggestions from the persistent suggestions log.

    Shows suggestions that were generated by /reflect (focus inference and
    quality review) but have not yet been accepted or declined. Each entry
    shows its type, the proposed content, and the rationale.

    To act on a suggestion: use /focus, /unfocus, or /memories directly.
    Suggestions are marked ACCEPTED or DECLINED automatically when focus
    candidates are reviewed interactively during /reflect.
    """
    from mind.memory.suggestions import get_pending_suggestions
    pending = get_pending_suggestions()

    if not pending:
        print("[suggestions] No pending suggestions.")
        print("  Run /reflect to generate new suggestions.")
        return

    n = len(pending)
    print(_divider(f"{n} pending suggestion{'s' if n != 1 else ''}"))
    for i, s in enumerate(pending, 1):
        stype = s.get("type", "?")
        content = _truncate(s.get("content", ""), 70)
        rationale = _truncate(s.get("rationale", ""), 65)
        session = s.get("session_id", "?")
        print(f"  [{i}] [{stype}]  session {session}")
        print(f"       {content}")
        print(f"       Reason: {rationale}")
    print()
    print("  To review: run /reflect or use /focus and /memories directly.")
    print()


def cmd_help() -> None:
    """Display all available commands with descriptions."""
    help_text = """
Commands
────────────────────────────────────────────
  /feed <path>         Ingest a .txt or .md file into memory
  /reflect             Run the three-stage reflection pipeline
  /memories [n]        List last n active memories (default 20)
  /search <query>      Search memories by semantic similarity
  /focus <text>        Add a focus entry to the identity layer
  /unfocus <id>        Remove a focus entry by id
  /identity            Display core traits and focus entries
  /history [n]         Show last n session summaries (default 5)
  /audit [n]           Show last n audit log entries (default 20)
  /stats               Memory counts and system statistics
  /suggestions         List pending suggestions from the log
  /help                Show this help message

  exit / quit          End the session
"""
    print(help_text)


# ── Router ─────────────────────────────────────────────────────────────────────


def handle(db_path: str, user_input: str, session_id: int) -> None:
    """
    Parse and dispatch a slash command.

    Splits the input on the first space to get command and arguments.
    Unknown commands print an error with a hint to use /help.

    Args:
        db_path: Path to the SQLite database.
        user_input: Raw input string starting with '/'.
        session_id: Current session id (passed to commands that store memories).
    """
    parts = user_input.lstrip("/").split(maxsplit=1)
    command = parts[0].lower() if parts else ""
    args = parts[1] if len(parts) > 1 else ""

    dispatch = {
        "feed": lambda: cmd_feed(db_path, args, session_id),
        "reflect": lambda: cmd_reflect(db_path, session_id),
        "memories": lambda: cmd_memories(db_path, args),
        "search": lambda: cmd_search(db_path, args),
        "focus": lambda: cmd_focus(db_path, args),
        "unfocus": lambda: cmd_unfocus(db_path, args),
        "identity": lambda: cmd_identity(db_path),
        "history": lambda: cmd_history(db_path, args),
        "audit": lambda: cmd_audit(db_path, args),
        "stats": lambda: cmd_stats(db_path),
        "suggestions": cmd_suggestions,
        "help": cmd_help,
    }

    handler = dispatch.get(command)
    if handler:
        handler()
    else:
        print(f"[MIND] Unknown command: /{command}. Type /help for a list of commands.")
