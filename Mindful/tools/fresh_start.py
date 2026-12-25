"""
fresh_start.py: empty the companion's memory. Mindful has to be closed.

  1  Forget everything, keep the companion (species, name, level, needs).
  2  Start over with a new egg.

Both keep your settings, your skill permissions, and the list with which moved
desktop icons can be put back. Nothing happens before you type ERASE.
Only the known default app-owned database and suggestions-log locations are
accepted. Custom paths, links, unknown schemas and changed files are refused.

Run "Fresh start.bat", or: .venv\\Scripts\\python.exe tools\\fresh_start.py
"""

from __future__ import annotations

import os
import socket
import sqlite3
import stat
import re
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Everything not named here is something it learned, noticed or wrote.
PERMISSIONS = {"skills", "skill_log"}
COMPANION = {"companion_state", "companion_progression", "needs", "tuning"}


# This utility must fail closed if a newer schema has tables we do not know.
# Old supported installations may have only a subset of optional tables.
_OWN_TABLES = frozenset("""
app_usage companion_progression companion_state corrected_memories erased_marks erasure_memories
erasure_operations hatch_profile interaction_outcomes
learning_cleared learning_consent learning_evidence learning_state memory_corrections
needs nest_plan preference_questions preference_refusals preferences projects proposals reflection_progress self_model
self_model_revisions session_log skill_log skills soma_follow soma_known soma_life
soma_meta soma_presence soma_score soma_stats tuning tuning_log
""".split())
_MIND_TABLES = frozenset("""
associations audit_log memories memory_embeddings procedural sessions system_state
""".split())
_REQUIRED = {
    "own": {
        "companion_state": {"id", "species", "name", "created_at"},
        "session_log": {"id", "start_time", "memory_count"},
        "hatch_profile": {"species", "score", "last_updated"},
    },
    "mind": {
        "memories": {"id", "type", "source", "content", "status", "created_at"},
        "sessions": {"id", "started_at", "memory_count"},
        "memory_embeddings": {"memory_id", "embedding"},
        "associations": {"memory_id_a", "memory_id_b", "strength"},
        "audit_log": {"id", "event_type", "timestamp"},
        "procedural": {"id", "name", "content"},
        "system_state": {"key", "value", "updated_at"},
    },
}
# Need not be there (older saves), but if they are, then exactly like this: the
# columns of mindful/core/progression_store.py, memory/erasure.py,
# memory/reflection_progress.py and companion/planning.py.
_EXACT = {
    "own": {
        "companion_progression": (
            "id", "version", "companion", "generation", "origin", "last_day", "legacy_index",
            "meaningful_days", "day_bits", "category_days", "chapter", "eligible"),
        "erasure_operations": ("id", "correction_id", "state", "clean", "store", "started_at"),
        "erasure_memories": ("operation", "memory_id", "stamp", "gone"),
        "erased_marks": ("memory_id", "mark", "back"),
        "reflection_progress": ("store", "memory_id", "stamp"),
        "nest_plan": ("id", "revision", "place", "pinned"),
        "projects": ("id", "revision", "made_day", "title", "steps", "went", "helped", "closed_day"),
    },
    "mind": {},
}
# Made in one transaction, so only some of them means that something is wrong.
_ERASURE_JOURNAL = {"erasure_operations", "erasure_memories", "erased_marks"}
_LOG_HEADER =re.compile(r"^\s*\u2500{64}\r?\n\[\d{4}-\d{2}-\d{2} [^\]\r\n]+\] ")


def _paths_for(kind: str) -> set[Path]:
    if kind == "own":
        return {ROOT / "data" / "mindful.db"}
    if kind == "mind":
        # MIND defaults to ./data/mind.db relative to the launching directory.
        # Mindful launches from its own directory, and a standalone MIND from
        # its sibling directory. Recognise only the two exact standard names.
        return {ROOT / "data" / "mind.db", ROOT.parent / "MIND" / "data" / "mind.db"}
    if kind == "log":
        # The bundled MIND suggestions logger uses this exact generated file.
        return {ROOT.parent / "MIND" / "docs" / "suggestions.log"}
    raise ValueError("Unknown reset target kind")


def _safe_stat(path: Path, *, directory: bool = False):
    """Refuse symlinks, junctions, reparse points, hard-linked files and wrong types."""
    try:
        found = path.lstat()
    except FileNotFoundError:
        return None
    attrs = getattr(found, "st_file_attributes", 0)
    if stat.S_ISLNK(found.st_mode) or attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        raise ValueError(f"Linked or redirected reset path: {path}")
    if directory:
        if not stat.S_ISDIR(found.st_mode):
            raise ValueError(f"Not a reset directory: {path}")
    elif not stat.S_ISREG(found.st_mode) or found.st_nlink != 1:
        raise ValueError(f"Unknown, non-regular or hard-linked reset file: {path}")
    return found


def _check_path(path: Path, kind: str) -> tuple:
    """Check exact native absolute name and all path components before opening."""
    if not path.is_absolute() or ".." in path.parts or path not in _paths_for(kind):
        raise ValueError(f"Custom or unknown reset location refused: {path}")
    for parent in reversed(path.parents):
        _safe_stat(parent, directory=True)
    if path.resolve(strict=False) != path:
        raise ValueError(f"Resolved reset path differs: {path}")
    files = [path]
    if kind != "log":
        files.extend(path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal"))
    result = []
    for item in files:
        found = _safe_stat(item)
        if found is None:
            result.append(None)
        else:
            result.append((found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns))
    return tuple(result)


def _verify_schema(c: sqlite3.Connection, kind: str) -> None:
    known = _OWN_TABLES if kind == "own" else _MIND_TABLES
    objects = c.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
        "AND type IN ('table', 'trigger', 'view')"
    ).fetchall()
    tables = set()
    for object_type, name, sql in objects:
        if object_type != "table" or name not in known or not (sql or "").lstrip().upper().startswith("CREATE TABLE"):
            raise ValueError(f"Unrecognized schema object in {kind} database")
        tables.add(name)
    for table, columns in _REQUIRED[kind].items():
        if table not in tables:
            raise ValueError(f"Expected {kind} schema is missing {table}")
        actual = {row[1] for row in c.execute(f'PRAGMA table_info("{table}")')}
        if not columns <= actual:
            raise ValueError(f"Expected {kind} schema is missing columns in {table}")
    for table, columns in _EXACT[kind].items():
        if table in tables and tuple(row[1] for row in c.execute(f'PRAGMA table_info("{table}")')) != columns:
            raise ValueError(f"Unrecognized columns in {table}")
    if tables & _ERASURE_JOURNAL and not _ERASURE_JOURNAL <= tables:
        raise ValueError("The erasure journal is incomplete")


def _preflight(own: Path, mind: Path, log: Path) -> tuple:
    """Read-only preflight; verify all targets before any database is changed."""
    info = []
    for path, kind in ((own, "own"), (mind, "mind"), (log, "log")):
        before = _check_path(path, kind)
        if before[0] is None and any(item is not None for item in before[1:]):
            raise ValueError(f"Orphaned database sidecar at {path}")
        if before[0] is not None:
            if kind == "log":
                with path.open(encoding="utf-8") as fh:
                    header = fh.read(4096)
                if header and not _LOG_HEADER.match(header):
                    raise ValueError("Unrecognized MIND suggestions log")
            else:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as c:
                    c.execute("PRAGMA query_only=ON")
                    _verify_schema(c, kind)
        info.append(_check_path(path, kind))
    return tuple(info)


def _with_progression(c: sqlite3.Connection, action: str) -> None:
    """Do "load" (only looks) or "forget" from mindful/core/progression_store.py, with
    its strict checks. ValueError when the chapters are damaged or of a newer
    version: then they are not touched. Older saves have none."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='companion_progression'").fetchone():
        return
    if not c.execute("SELECT 1 FROM companion_progression LIMIT 1").fetchone():
        return
    here = str(Path(__file__).resolve().parent.parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    from mindful.core import progression_store
    try:
        getattr(progression_store, action)(c)
    except progression_store.Unavailable as e:
        raise ValueError(f"The companion's chapters can't be kept safely: {e}") from None


def _check_keeping(own: Path) -> None:
    """Before option 1 changes anything, MIND's database included."""
    with closing(sqlite3.connect(own.as_uri() + "?mode=ro", uri=True, timeout=1)) as c:
        c.execute("PRAGMA query_only=ON")
        _with_progression(c, "load")


def wipe(path: Path, keep: set[str], *, expected: str | None = None) -> int:
    """Empty every table except `keep`, and leave no readable rest in the file.
    All tables or none. Returns the number of deleted rows."""
    if expected is not None:
        if _check_path(path, expected)[0] is None:
            raise ValueError("Reset target disappeared")
        # Never create a database during an interactive reset.
        connection = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
    else:
        connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    with closing(connection) as c:
        c.execute("BEGIN EXCLUSIVE")
        try:
            if expected is not None:
                _verify_schema(c, expected)
            c.execute("PRAGMA secure_delete = ON")
            tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            gone = sum(c.execute(f'DELETE FROM "{t}"').rowcount for t in tables if t not in keep)
            if "skills" in tables and "companion_state" not in keep:
                c.execute("UPDATE skills SET proficiency=0, practice_count=0, first_practiced=NULL, last_practiced=NULL")
            if "companion_progression" in keep:
                # What was earned stays. The counters go back to the erased days, so they go.
                _with_progression(c, "forget")
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("VACUUM")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return gone


def locate() -> tuple[Path, Path, Path, int]:
    """The files Mindful really uses, found the way app.py and the bridge find them."""
    os.chdir(ROOT)                      # like Mindful.bat: MIND's path may be relative
    sys.path.insert(0, str(ROOT))
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
    from mindful.core.config import DB_PATH, MIND_PATH, PORT
    load_dotenv(Path(MIND_PATH) / ".env", override=True)
    sys.path.insert(0, MIND_PATH)
    from mind.memory.suggestions import _get_log_path
    # Match the configured paths without invoking load_config(), which creates
    # the configured database directory before we have verified its safety.
    def native(path: str) -> Path:
        value = Path(path)
        # Keep the lexical path so _check_path can detect redirects and '..'.
        return value if value.is_absolute() else ROOT / value
    return native(DB_PATH), native(os.environ.get("MIND_DB_PATH", "./data/mind.db")), native(_get_log_path()), PORT


def running(port: int) -> bool:
    with closing(socket.socket()) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    own, mind, log, port = locate()
    if running(port):
        print("Mindful is still running. Close it first, then try again.")
        return 1
    try:
        verified = _preflight(own, mind, log)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"Reset refused: {exc}")
        return 1
    print("This empties the companion's memory in:")
    for path in (own, mind, log):
        print(f"  {path}{'' if path.exists() else '   (not there)'}")
    print("\n  1  Forget everything, keep the companion (species, name, level)")
    print("  2  Start over with a new egg")
    choice = input("\n1 or 2, or Enter to stop: ").strip()
    if choice not in ("1", "2") or input("This cannot be undone. Type ERASE to go on: ").strip() != "ERASE":
        print("Nothing was changed.")
        return 0

    if choice == "1" and verified[0][0] is not None:
        try:
            _check_keeping(own)
        except (ValueError, sqlite3.Error, OSError) as e:
            print(f"Reset refused: {e}\nNothing was changed. Only option 2, a new egg, works without them.")
            return 1

    try:
        # The owner may take time to confirm: revalidate before any write.
        if running(port) or _preflight(own, mind, log) != verified:
            print("Reset refused: Mindful is running or a target changed after preview.")
            return 1
        gone = 0
        if verified[1][0] is not None:
            if _check_path(mind, "mind") != verified[1] or running(port):
                raise ValueError("MIND target changed after preview")
            gone += wipe(mind, {"procedural"}, expected="mind")
        if verified[0][0] is not None:
            if _check_path(own, "own") != verified[0] or running(port):
                raise ValueError("Mindful target changed after preview")
            gone += wipe(own, PERMISSIONS | (COMPANION if choice == "1" else set()), expected="own")
        if verified[2][0] is not None:
            if _check_path(log, "log") != verified[2] or running(port):
                raise ValueError("Suggestions log changed after preview")
            log.unlink()
    except (ValueError, sqlite3.Error, OSError) as e:
        print(f"\nStopped: {e}\nSome of it may be left. Close everything that uses these files and run this again.")
        return 1
    print(f"\nDone: {gone} records erased. Start Mindful to begin.")

    copies = sorted(p for p in ROOT.glob("_backup_*") if p.is_dir())
    if copies:
        print("\nOlder copies of the memories may still be in these backups. They were left alone:")
        for p in copies:
            print(f"  {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
