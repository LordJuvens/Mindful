"""
corrections.py: what the owner has put right.

The owner can say "this is wrong", and optionally what is right instead. The
rule is kept in Mindful's own database and applied every time memories are READ,
so it also holds for text that MIND later writes itself (consolidated beliefs,
patterns), and after a restart.

Reflection reads MIND's database itself, so the bridge also sets the memories in
question aside there (status ARCHIVED). `corrected_memories` remembers which, so
that every correction can be undone. Erasing for good is a separate step, which
the owner confirms after seeing exactly what goes (erasure.py).

One limit to be honest about: matching is on words, not meaning. A memory is
hidden when it contains all the telling words of the correction; a paraphrase can
slip through. The right version is therefore also put in the prompt, above other
memories.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from mindful.core.config import DB_PATH

MAX_IN_PROMPT = 8
MAX_CHARS = 160

# Words that say nothing about which memory is meant.
_FILLER = frozenset(
    "the an is are was were be been am has have had do does did my your his her their our its me you he she they we it "
    "to of in on at for with and or but not no that this user companion owner called named name names".split()
)


def telling_words(text: str) -> frozenset[str]:
    words = re.findall(r"[^\W_]+", (text or "").lower())
    return frozenset(w for w in words if (len(w) > 1 or w.isdigit()) and w not in _FILLER)


def clean_file(conn: sqlite3.Connection) -> bool:
    """Rebuild the database file, so that no deleted or replaced text is left in
    its unused parts or in the write-ahead log. False when it is in use."""
    try:
        conn.execute("VACUUM")
        return conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    except sqlite3.OperationalError as e:
        print(f"[corrections] could not clean up the database file: {e}")
        return False


class Corrections:
    def __init__(self, db_path: str = DB_PATH):
        self._db = db_path
        self._lock = threading.Lock()
        # Held during a whole change (the rule, this session's chat, MIND's
        # database), and while something based on memories is stored. Whoever also
        # needs mind_calls.no_reflection() takes that one first.
        self.changing = threading.RLock()
        with closing(sqlite3.connect(self._db)) as c, c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS memory_corrections ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, "
                "wrong TEXT NOT NULL, right_text TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1)"
            )
            c.execute("CREATE TABLE IF NOT EXISTS corrected_memories (memory_id INTEGER PRIMARY KEY)")
        self._load()

    # Goes up with every change. A model answer that is based on memories only
    # counts when nothing was changed since those memories were read:
    #
    #     revision = book.settled_revision()        # before reading any memory
    #     answer = ...                              # may take a while
    #     with book.unchanged_since(revision) as current:
    #         if current: store(answer)
    revision = 0

    def settled_revision(self) -> int:
        """The revision, once a change that is being carried out is complete."""
        with self.changing:
            return self.revision

    @contextmanager
    def unchanged_since(self, revision: int | None):
        """Checking and storing in one step: no change can come in between.
        Don't call the model in here. None means: not based on memories."""
        with self.changing:
            yield revision is None or revision == self.revision

    def _load(self) -> None:
        with closing(sqlite3.connect(self._db)) as c:
            rows = c.execute(
                "SELECT id, created_at, wrong, right_text FROM memory_corrections WHERE active=1 ORDER BY id DESC"
            ).fetchall()
        self._rows = [{"id": r[0], "created_at": r[1], "wrong": r[2], "right": r[3]} for r in rows]
        # A rule of one word would hide too much, so it hides nothing. Its right
        # version still reaches the prompt.
        self._rules = [w if len(w) >= 2 else None for w in (telling_words(r[2]) for r in rows)]
        self.revision += 1

    def add(self, wrong: str, right: str = "") -> dict:
        """Raises ValueError when there is nothing to match on and nothing to say instead."""
        wrong, right = " ".join(wrong.split())[:300], " ".join(right.split())[:MAX_CHARS]
        if not right and len(telling_words(wrong)) < 2:
            raise ValueError("Please say a bit more, for example \"my cat is called Max\". One word would hide too much.")
        from mindful.memory import curiosity
        with self._lock:
            with closing(sqlite3.connect(self._db)) as c, c:
                c.execute(
                    "INSERT INTO memory_corrections (created_at, wrong, right_text) VALUES (?,?,?)",
                    (datetime.now(timezone.utc).isoformat(), wrong, right),
                )
                curiosity.forget_within(c)
            self._load()
            return dict(self._rows[0])

    def undo(self, correction_id: int) -> bool:
        from mindful.memory import curiosity
        with self._lock:
            with closing(sqlite3.connect(self._db)) as c, c:
                done = c.execute(
                    "UPDATE memory_corrections SET active=0 WHERE id=? AND active=1", (correction_id,)
                ).rowcount
                if done:
                    curiosity.forget_within(c)
            self._load()
        return bool(done)

    def all(self) -> list[dict]:
        """Corrections in force, newest first."""
        return [dict(r) for r in self._rows]

    def hides(self, text: str) -> bool:
        return self._matches(text, self._rules)

    @staticmethod
    def _matches(text: str, rules: list) -> bool:
        if not any(rules):
            return False
        words = telling_words(text)
        return any(rule and rule <= words for rule in rules)

    def visible(self, memories: list) -> list:
        return [m for m in memories if not self.hides(m.get("content", ""))]

    def clean(self, text: str) -> str:
        """The text without the lines a correction hides."""
        return "\n".join(line for line in (text or "").split("\n") if not self.hides(line))

    def is_about(self, correction_id: int, text: str) -> bool:
        with self._lock:
            rules = [rule for row, rule in zip(self._rows, self._rules) if row["id"] == correction_id]
        return self._matches(text, rules)

    # ── Memories set aside in MIND ───────────────────────────────────────────

    def set_aside(self) -> list[int]:
        with closing(sqlite3.connect(self._db)) as c:
            return [r[0] for r in c.execute("SELECT memory_id FROM corrected_memories")]

    def note_set_aside(self, memory_ids: list, c: sqlite3.Connection | None = None) -> None:
        """c: an open transaction on this same database, to make it part of."""
        if c is None:
            with closing(sqlite3.connect(self._db)) as c, c:
                return self.note_set_aside(memory_ids, c)
        c.executemany("INSERT OR IGNORE INTO corrected_memories VALUES (?)", [(i,) for i in memory_ids])

    def forget_set_aside(self, memory_ids: list) -> None:
        with closing(sqlite3.connect(self._db)) as c, c:
            c.executemany("DELETE FROM corrected_memories WHERE memory_id=?", [(i,) for i in memory_ids])

    # ── After erasing, see erasure.py ────────────────────────────────────────

    @staticmethod
    def scrub_within(c: sqlite3.Connection, correction_id: int) -> bool:
        """The correction itself quotes what had to go, so that text goes too. A
        right version stays; without one the whole row goes.

        c: an open transaction on this same database. After its commit: reload(),
        and clean_up() for the unused parts of the file. Goes by what is in the
        database now, because another process may have undone it.

        Returns:
            bool: Whether one that was in force is gone altogether, so that what
            was tied to it has to go on by itself. Not when the owner undid it.
        """
        row = c.execute("SELECT wrong, right_text, active FROM memory_corrections WHERE id=?", (correction_id,)).fetchone()
        if row is None:
            return False
        wrong, right, active = row
        if wrong:                               # every correction with this text that was undone
            c.execute("DELETE FROM memory_corrections WHERE active=0 AND wrong=?", (wrong,))
        if right:
            c.execute("UPDATE memory_corrections SET wrong='' WHERE id=?", (correction_id,))
        else:
            c.execute("DELETE FROM memory_corrections WHERE id=?", (correction_id,))
        return bool(active) and not right

    def reload(self) -> None:
        """Take over what someone else's transaction changed."""
        with self._lock:
            self._load()

    def clean_up(self) -> bool:
        """See clean_file. Can be done again at any time."""
        with closing(sqlite3.connect(self._db)) as c:
            return clean_file(c)

    def prompt_text(self, query: str = "") -> str:
        """The applicable right versions, still bounded and newest first.
        An older relevant correction must not be crowded out by recent unrelated
        ones. Only right versions are emitted; superseded and forgotten facts
        never become eligible because a question mentions them. Lexical matching
        needs no model, database read or persistent index.
        """
        with self._lock:
            rows, rules = self._rows, self._rules
        eligible = [r for i, r in enumerate(rows)
                    if r["right"] and not self._matches(r["right"], rules[:i])]
        if len(eligible) > MAX_IN_PROMPT:
            words = telling_words(query) - {"what", "which", "who", "where", "when", "why", "how", "about", "mine", "know"}
            if words:
                def relevance(row):
                    # The original may name the subject differently from its
                    # replacement. It is used here only for matching, never output.
                    return len(words & (telling_words(row["right"]) | telling_words(row["wrong"])))
                eligible.sort(key=relevance, reverse=True)
        selected = sorted(eligible[:MAX_IN_PROMPT], key=lambda row: row["id"], reverse=True)
        return "\n".join(f"  \u2022 {row['right']}" for row in selected)


_instance: Corrections | None = None
_instance_lock = threading.Lock()


def get() -> Corrections:
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = Corrections()
        return _instance
