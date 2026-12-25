"""
erasure.py: erase memories for good, also when it is interrupted halfway.

MINDBridge.erasure() makes the one that Mindful uses. There is no way around it
and no switch: every read asks it first. Preferences are not connected yet. See
"Erasing that survives a crash" in docs/architecture.md.

The memories are in MIND's database, and what Mindful knows about them is in its
own. No transaction covers both. So the intention is written down first:

    1  Mindful, one transaction: the operation and its memories, and everything
       that rests on them is voided. From here on these memories are excluded.
    2  MIND: delete them, then look which ones are really gone.
    3  Mindful, one transaction: drop the correction that hid them, let go of what
       was tied to it, and close the operation. Only now the exclusion ends.
    4  Rebuild both files, so that no old text is left in unused parts. This can
       fail and be done again by itself; it never leads to deleting again.

After a crash anywhere in between, reconcile() goes on where it stopped. Every
step may be done twice. It never goes back: once begun, an erasure is finished.

An operation has an id chosen by the caller, so that sending it twice is
harmless. A memory is known by its number and the time it was stored, to the
microsecond. A database that is not the one the operation was made for is left
alone altogether (MindStore.identity). No text is stored here, and of an error
only its kind, because a message could quote something.

What was erased can come back with a backup of MIND's database. So a mark stays
behind of every erased memory: a hash of the database, number and time, nothing
about what it said. check_restored() compares. What came back is kept out of
everything, but not deleted: putting a backup back can be meant. The owner
erases it again, or keeps it (keep()).

Summaries that reflection made of a memory go with it, or the fact would live on
in other words. What else they were made of comes back into use (MindStore.erase).

While an operation is open (blocked()), reflection and learning have to wait,
because MIND reads its own database. When the journal can't be read, visible()
raises JournalUnavailable: not the same as having no memories.

One worker at a time, also across processes: see _alone. Lock order: exclusive
(mind_calls.no_reflection), Corrections.changing, the lock file, a transaction.
Never call the model while holding any of them.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from mindful.memory.corrections import clean_file

KEEP_DAYS = 30              # finished operations are remembered this long, for a repeated request
SUMMARISED = "consolidated into schema "      # MIND's note about a memory it made a summary of, before its number
ERASED, RETURNED, ERASING = 0, 1, 2           # see Erasure.holds(); the first two are erased_marks.back
LOOK_UP = 400               # numbers in one question of holds(). Each is in it twice, and older versions of SQLite allow 999
NOT_CLEAN, CLEAN, OWN_CLEAN = 0, 1, 2         # erasure_operations.clean; the last: our file is done, MIND's isn't

# name: (the columns it must have, how it is made)
_TABLES = {
    "erasure_operations": (
        "id, correction_id, state, clean, store, started_at",
        "id TEXT PRIMARY KEY, correction_id INTEGER, state TEXT NOT NULL DEFAULT 'pending', "
        "clean INTEGER NOT NULL DEFAULT 0, store TEXT NOT NULL, started_at REAL NOT NULL"),
    "erasure_memories": (
        "operation, memory_id, stamp, gone",
        "operation TEXT NOT NULL, memory_id INTEGER NOT NULL, stamp TEXT NOT NULL, "
        "gone INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (operation, memory_id)"),
    # What was erased. Kept for good. back: it is in MIND's database again.
    "erased_marks": (
        "memory_id, mark, back",
        "memory_id INTEGER NOT NULL, mark TEXT NOT NULL, back INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (memory_id, mark)"),
}


def _mark(store: str, memory_id: int, stamp: str) -> str:
    return hashlib.sha256(f"{store}|{memory_id}|{stamp}".encode()).hexdigest()[:32]


class OperationConflict(ValueError):
    """This operation id was used before, for something else."""


class AnotherStore(Exception):
    """This is not the database the operation was made for."""


class Unseen(Exception):
    """More would go than the owner was shown."""


class JournalUnavailable(Exception):
    """It can't be told which memories are being erased, so none may be used."""


@dataclass(frozen=True)
class Outcome:
    """
    done         gone, and no old text left in unused parts of the files
    unclean      gone, but a file was in use; reconcile() cleans it up later. With
                 reason "another store" the file to clean isn't there now
    review       these are gone, but the correction hides other memories by now.
                 It stays in force and those are set aside in MIND, so reflection
                 doesn't read them; the owner can look at them and erase again
    pending      not finished; what is left stays excluded until reconcile() succeeds.
                 With reason "another store" it needs the owner, see abandon()
    abandoned    given up, because its database is no longer there
    not_started  nothing was changed
    unknown      the journal can't be read; act as if it is pending
    """
    status: str
    operation: str
    erased: int = 0
    remaining: int = 0
    reason: str = ""


class MindStore:
    """MIND's database, as far as erasing needs it. MIND itself is not changed."""

    def __init__(self, db_path: str):
        self._path = db_path

    def _connect(self) -> sqlite3.Connection:
        # mode=rw: a missing file is an error. Creating an empty one would look
        # as if everything had been erased.
        c = sqlite3.connect(Path(self._path).resolve().as_uri() + "?mode=rw", uri=True, timeout=10)
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def identity(self) -> str:
        """Tells one database from another: when its first session began. Mindful
        opens a session at every start, so there is one. "" when there is none."""
        with closing(self._connect()) as c:
            return self._identity(c)

    @staticmethod
    def _identity(c) -> str:
        row = c.execute("SELECT id, started_at FROM sessions ORDER BY id LIMIT 1").fetchone()
        return f"{row[0]} {row[1]}" if row else ""

    def active(self, memory_ids) -> set:
        """Those that exist and are in use, so that reflection could read them."""
        with closing(self._connect()) as c:
            return {i for i in memory_ids if c.execute("SELECT 1 FROM memories WHERE id=? AND status='ACTIVE'", (i,)).fetchone()}

    def look(self, memory_ids) -> tuple:
        """(identity, {number: time stored} for those that exist, also archived
        ones). At one moment: that a memory is missing says nothing without
        knowing that this is the right database."""
        ids, found = list(memory_ids), {}
        with closing(self._connect()) as c:
            c.execute("BEGIN")
            for n in range(0, len(ids), 500):           # SQLite limits how many fit in one question
                part = ids[n:n + 500]
                found.update(c.execute(f"SELECT id, created_at FROM memories WHERE id IN ({','.join('?' * len(part))})", part).fetchall())
            return self._identity(c), found

    def erase(self, memories: dict, store: str) -> None:
        """All of them or none, and only in the database with this identity. The
        caller checks the result with look().

        MIND archives what it makes a summary of. When that summary goes, its
        other sources would be lost with it, so they are put back into use; a
        next reflection can summarise them again."""
        with closing(self._connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            if self._identity(c) != store:
                raise AnotherStore
            for i, stamp in memories.items():
                if c.execute("SELECT 1 FROM memories WHERE id=? AND created_at=?", (i, stamp)).fetchone():
                    c.execute("UPDATE memories SET status='ACTIVE' WHERE status='ARCHIVED' AND id IN "
                              "(SELECT memory_id FROM audit_log WHERE event_type='ARCHIVED' AND detail=?)", (SUMMARISED + str(i),))
                    c.execute("DELETE FROM associations WHERE memory_id_a=? OR memory_id_b=?", (i, i))
                    c.execute("DELETE FROM memory_embeddings WHERE memory_id=?", (i,))
                    c.execute("DELETE FROM memories WHERE id=?", (i,))

    def clean(self, store: str) -> bool:
        """Rebuild the file, only of the database with this identity. Rebuilding
        can't be part of a transaction, so it looks before and after."""
        with closing(self._connect()) as c:
            if self._identity(c) != store:
                raise AnotherStore
            cleaned = clean_file(c)
            if self._identity(c) != store:
                raise AnotherStore
            return cleaned

    def summaries_of(self, memory_ids) -> set:
        """Summaries that reflection made of these memories, and of those summaries
        in turn. They can hold the same fact in other words. MIND notes this in
        its own log; for beliefs and patterns it doesn't."""
        found, todo = set(), {int(i) for i in memory_ids}
        with closing(self._connect()) as c:
            while todo:
                rows = c.execute("SELECT detail FROM audit_log WHERE memory_id=? AND event_type='ARCHIVED' AND detail LIKE ?",
                                 (todo.pop(), SUMMARISED + "%")).fetchall()
                new = {int(r[0][len(SUMMARISED):]) for r in rows if r[0][len(SUMMARISED):].isdigit()} - found
                found |= new
                todo |= new
            return {i for i in found if c.execute("SELECT 1 FROM memories WHERE id=?", (i,)).fetchone()}


class Erasure:
    def __init__(self, book, store, db_path: str, *, within=None, derived=None, release=None, exclusive=nullcontext, matches=None,
                 before_scrub=None, protect=None, clock=time.time, wait: float = 10):
        """
        Raises JournalUnavailable when its tables are damaged, or when it can't be
        told whether something erased has come back.

        book          Corrections, on the same database as this journal (db_path)
        store         MindStore, or something with the same functions
        within        (connection, {memory id: its mark}): void what rests on them, in
                      the first transaction (Preferences.erase_within)
        derived       (connection, {memory id: when it was stored}, correction id, what
                      the owner agreed to): void what was made of them, in the first
                      transaction too (derived.void_within). May raise Unseen
        release       (connection, correction id): that correction goes for good, so
                      what the owner said with it goes on by itself. In the last
                      transaction (Preferences.release_within)
        exclusive    context manager that keeps reflection out; may raise TimeoutError
        matches       correction id -> ids of all memories it is about now
        before_scrub  last chance to use the correction (clean this session's chat)
        protect       set aside in MIND what corrections hide (MINDBridge.apply_corrections)
        wait          seconds to wait for another process that is erasing
        """
        self._book, self._store, self._db, self._clock = book, store, db_path, clock
        self._within = within or (lambda c, marks: None)
        self._derived = derived or (lambda c, stamps, correction, agreed: None)
        self._always_clean = derived is not None    # then our file had such texts too, whatever the operation
        self._release = release or (lambda c, correction: None)
        self._exclusive = exclusive
        self._matches = matches or (lambda correction: ())
        self._before_scrub = before_scrub or (lambda: None)
        self._protect = protect or (lambda: None)
        self._wait = wait
        self._others: set = set()       # (number, time, database) of memories that only share their number with an erased one
        self._prepare()
        self.check_restored()

    def _prepare(self) -> None:
        """All tables are made at once, or none. When only some are there, or one
        looks different, something is wrong with them. An empty new one would then
        look as if nothing was ever erased, so that is refused."""
        def there():
            return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")} & set(_TABLES)

        try:
            with closing(sqlite3.connect(self._db, timeout=10, isolation_level=None)) as c:
                if not there():
                    c.execute("BEGIN IMMEDIATE")
                    if not there():                     # another process may just have made them
                        for name, (_, definition) in _TABLES.items():
                            c.execute(f"CREATE TABLE {name} ({definition})")
                    c.execute("COMMIT")
                for name, (columns, _) in _TABLES.items():
                    c.execute(f"SELECT {columns} FROM {name} LIMIT 0")
        except sqlite3.Error as e:
            raise JournalUnavailable(type(e).__name__) from None

    def _ask(self, question: str, values=()) -> list:
        try:
            with closing(sqlite3.connect(self._db, timeout=10)) as c:
                return c.execute(question, values).fetchall()
        except sqlite3.Error as e:
            raise JournalUnavailable(type(e).__name__) from None

    @contextmanager
    def _alone(self):
        """Only one worker erases, from its first look until its last write, also
        when Mindful runs twice. A slow one can therefore not go on with what it
        saw before another finished the job. The lock is a transaction on a file
        of its own: it holds up nothing else, and it ends when the process does,
        so after a crash there is no old claim to judge."""
        with self._exclusive(), self._book.changing, \
                closing(sqlite3.connect(self._db + ".erasing", timeout=self._wait, isolation_level=None)) as c:
            c.execute("BEGIN EXCLUSIVE")
            yield

    @contextmanager
    def _write(self):
        with self._book.changing, closing(sqlite3.connect(self._db, timeout=10)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA secure_delete=ON")
            c.execute("BEGIN IMMEDIATE")
            yield c

    def _load(self, operation: str) -> tuple:
        """(the operation or None, its memories)"""
        with closing(sqlite3.connect(self._db, timeout=10)) as c:
            c.row_factory = sqlite3.Row
            c.execute("BEGIN")
            return (c.execute("SELECT * FROM erasure_operations WHERE id=?", (operation,)).fetchone(),
                    c.execute("SELECT * FROM erasure_memories WHERE operation=? ORDER BY memory_id", (operation,)).fetchall())

    # ── Erasing ──────────────────────────────────────────────────────────────

    def scope(self, memory_ids=(), correction_id: int | None = None) -> set:
        """What to show the owner, and then give to start(): the memories, or
        those a correction is about, with every summary made of them."""
        ids = {int(i) for i in (memory_ids if correction_id is None else self._matches(correction_id))}
        return ids | set(self._store.summaries_of(ids))

    def start(self, operation: str, memory_ids, correction_id: int | None = None, *, restored: bool = False, agreed=None) -> Outcome:
        """Erase exactly these memories, and with them the correction that hid
        them. For something the owner saw and agreed to: if it is not what scope()
        gives now, nothing happens. The same call again gives the outcome, and
        goes on with it if it was not finished.

        restored: these are the ones that came back. Looked up again first, as
        their numbers could belong to something else by now.

        agreed: passed on to derived. None: the owner was not asked about that."""
        ids = sorted({int(i) for i in memory_ids})
        if not operation or (not ids and correction_id is None):
            raise ValueError("nothing to erase, or no operation id")
        try:
            with self._alone():
                row, items = self._load(operation)
                if row is None:
                    refused = self._begin(operation, ids, correction_id, restored, agreed)
                    if refused:
                        return Outcome("not_started", operation, 0, len(ids), refused)
                elif (row["correction_id"], [m["memory_id"] for m in items]) != (correction_id, ids):
                    raise OperationConflict("this operation id was used for something else")
                return self._advance(operation)
        except OperationConflict:
            raise
        except Exception as e:
            return self._outcome(operation, type(e).__name__)

    def _begin(self, operation: str, ids: list, correction_id: int | None, restored: bool, agreed) -> str:
        """Step 1. Returns why not, or nothing."""
        if correction_id is not None and correction_id not in {r["id"] for r in self._book.all()}:
            return "no such correction"
        before = self._store.identity()
        if not before:
            return "unknown store"
        if restored and self.scope(self.check_restored()) != set(ids) or self.scope(ids, correction_id) != set(ids):
            return "the memories changed"
        store, stamps = self._store.look(ids)
        if store != before or set(stamps) != set(ids):      # replaced while looking, or not there
            return "the memories changed"
        now = self._clock()
        with self._write() as c:
            for (old,) in c.execute("SELECT id FROM erasure_operations WHERE state<>'pending' AND clean=1 AND started_at < ?",
                                    (now - KEEP_DAYS * 86400,)).fetchall():
                c.execute("DELETE FROM erasure_memories WHERE operation=?", (old,))
                c.execute("DELETE FROM erasure_operations WHERE id=?", (old,))
            c.execute("INSERT INTO erasure_operations (id, correction_id, store, started_at) VALUES (?,?,?,?)",
                      (operation, correction_id, store, now))
            c.executemany("INSERT INTO erasure_memories (operation, memory_id, stamp) VALUES (?,?,?)",
                          [(operation, i, stamps[i]) for i in ids])
            self._within(c, {i: _mark(store, i, stamps[i]) for i in ids})
            self._derived(c, stamps, correction_id, agreed)
            # Before the commit: work in progress is void a moment too early
            # rather than too late.
            self._book.revision += 1
        return ""

    def _advance(self, operation: str) -> Outcome:
        """Steps 2 to 4, as far as they are not done yet. An exception leaves
        the operation as it is, to be tried again."""
        row, items = self._load(operation)
        if row["clean"] == CLEAN:
            return self._outcome(operation)
        correction, state = row["correction_id"], row["state"]
        if state == "pending":
            left = {m["memory_id"]: m["stamp"] for m in items if not m["gone"]}
            failed = ""
            if left:
                try:
                    self._store.erase(left, row["store"])
                except Exception as e:
                    failed = type(e).__name__
            # Whatever it said: only what is seen to be gone counts as gone, and
            # only in the right database. Another one, or an empty one, that took
            # its place misses them too. Also when nothing is left to delete.
            store, found = self._store.look(left)
            if store != row["store"]:
                return self._outcome(operation, "another store")
            if left:
                gone = [i for i, stamp in left.items() if found.get(i) != stamp]
                with self._write() as c:
                    c.executemany("UPDATE erasure_memories SET gone=1, stamp='' WHERE operation=? AND memory_id=?", [(operation, i) for i in gone])
                    c.executemany("INSERT OR REPLACE INTO erased_marks (memory_id, mark, back) VALUES (?,?,0)",
                                  [(i, _mark(row["store"], i, left[i])) for i in gone])
                # One that was known as "another memory" is now an erased one itself.
                self._others -= {(i, stamp, row["store"]) for i, stamp in left.items()}
                if len(gone) < len(left):
                    return self._outcome(operation, failed or "still there")
            # Until now this operation kept all its memories out, also the ones
            # that are gone. If a backup brought one back meanwhile, its mark has
            # to take over before that ends.
            self.check_restored()
            state = "done"
            if correction is not None:
                self._before_scrub()
            # Reflection may read again after this. What came back into use with a
            # deleted summary, or was stored meanwhile, can be something that this
            # or another correction hides. Last, so that nothing undoes it.
            self._protect()
            if correction is not None:
                # Something new it hides would come to light without it. The owner
                # may take weeks to look at it, and reflection can't wait that long,
                # so make sure that it can't read those.
                new = self._matches(correction)
                if new:
                    if self._store.active(new):
                        return self._outcome(operation, "not set aside")
                    state = "review"
            # In another database there may be nothing the correction hides, but
            # that says nothing about ours. Then it has to stay. What comes back
            # into ours after this has its mark, which outlives this operation.
            if self._store.identity() != row["store"]:
                return self._outcome(operation, "another store")
            self._close(operation, state, correction)
        # From here on nothing is undone or deleted again, whatever fails.
        scrubbed = state == "done" and correction is not None
        own = not scrubbed and not self._always_clean or row["clean"] == OWN_CLEAN
        try:
            if not own:
                if scrubbed:
                    self._book.reload()     # also after a failure right after closing
                own = self._book.clean_up()
                if own:                     # MIND's file may take longer; ours isn't rebuilt each time
                    self._note_clean(operation, OWN_CLEAN)
            if self._store.clean(row["store"]) and own:
                self._note_clean(operation, CLEAN)
        except AnotherStore:                # its own file is somewhere else, and still has the old text
            return self._outcome(operation, "another store")
        except Exception as e:
            return self._outcome(operation, type(e).__name__)
        return self._outcome(operation)

    def _note_clean(self, operation: str, clean: int) -> None:
        with self._write() as c:
            c.execute("UPDATE erasure_operations SET clean=? WHERE id=?", (clean, operation))

    def _close(self, operation: str, state: str, correction: int | None) -> None:
        """Step 3, all of it or nothing. The memory of this program still has the
        correction until reload(). That hides too much for a moment, not too little."""
        with self._write() as c:
            if not c.execute("UPDATE erasure_operations SET state=? WHERE id=? AND state='pending'", (state, operation)).rowcount:
                raise RuntimeError("this operation was closed already")
            if state == "done" and correction is not None and self._book.scrub_within(c, correction):
                self._release(c, correction)

    def abandon(self, operation: str) -> bool:
        """The owner says that the database of an operation with reason "another
        store" won't come back. Nothing is deleted. Its correction stays in
        force, in case it does come back. Refused for any other operation."""
        with self._alone():
            row, _ = self._load(operation)
            if row is None or row["state"] != "pending" or self._store.identity() in ("", row["store"]):
                return False
            with self._write() as c:
                # Together: without its times, an open one would take memories for gone.
                c.execute("UPDATE erasure_memories SET stamp='' WHERE operation=?", (operation,))
                c.execute("UPDATE erasure_operations SET state='abandoned', clean=1 WHERE id=?", (operation,))
            return True

    def reconcile(self) -> list[Outcome]:
        """Finish what was interrupted. To be called when Mindful starts, before
        anything reads a memory, and again now and then while something is open.
        Costs one small query when there is nothing to do."""
        try:
            with closing(sqlite3.connect(self._db, timeout=10)) as c:
                operations = [r[0] for r in c.execute(f"SELECT id FROM erasure_operations WHERE clean<>{CLEAN} ORDER BY started_at, id")]
        except sqlite3.Error as e:
            return [Outcome("unknown", "", reason=type(e).__name__)]
        if not operations:
            return []
        outcomes: list[Outcome] = []
        try:
            with self._alone():
                for operation in operations:
                    try:
                        outcomes.append(self._advance(operation))
                    except Exception as e:              # the others still get their turn
                        outcomes.append(self._outcome(operation, type(e).__name__))
        except Exception as e:                          # reflection did not stop, or another process is at it
            outcomes += [self._outcome(operation, type(e).__name__) for operation in operations[len(outcomes):]]
        return outcomes

    def _outcome(self, operation: str, reason: str = "") -> Outcome:
        """What the journal says, not what this call believes."""
        try:
            row, items = self._load(operation)
        except sqlite3.Error as e:
            return Outcome("unknown", operation, reason=type(e).__name__)
        if row is None:
            return Outcome("not_started", operation, reason=reason)
        gone = sum(m["gone"] for m in items)
        status = "unclean" if row["state"] == "done" and row["clean"] != CLEAN else row["state"]
        return Outcome(status, operation, gone, len(items) - gone, reason)

    # ── What came back with a backup ─────────────────────────────────────────

    def check_restored(self) -> set:
        """Look which erased memories are in MIND's database again. When Mindful
        starts, before each reflection, and when a read finds an erased number
        (visible()); not at every read. Deletes nothing. Raises JournalUnavailable
        when it can't be told.

        It looks while it holds the journal for writing. So another Mindful can't
        erase or keep something between the look and the note about it."""
        return self._compare()[0]

    def _compare(self) -> tuple:
        """(what came back, number -> time of all that has an erased number now,
        in which database), all from one look. "" when nothing was ever erased."""
        try:
            if not self._ask("SELECT 1 FROM erased_marks LIMIT 1"):
                return set(), {}, ""
            with self._write() as c:
                marks = [tuple(r) for r in c.execute("SELECT memory_id, mark, back FROM erased_marks")]
                store, stamps = self._store.look({i for i, _, _ in marks})
                if not store:
                    raise JournalUnavailable("unknown store")
                now = {(i, mark): int(i in stamps and mark == _mark(store, i, stamps[i])) for i, mark, _ in marks}
                changed = [(now[i, mark], i, mark) for i, mark, back in marks if now[i, mark] != back]
                if changed:
                    c.executemany("UPDATE erased_marks SET back=? WHERE memory_id=? AND mark=?", changed)
                    self._book.revision += 1
            return {i for (i, _), back in now.items() if back}, stamps, store
        except JournalUnavailable:
            raise
        except Exception as e:
            raise JournalUnavailable(type(e).__name__) from None

    def returned(self) -> set:
        """Erased before, and back since the last check_restored(). Not in use until
        the owner erases them again (scope() and start()) or keeps them."""
        return {r[0] for r in self._ask("SELECT memory_id FROM erased_marks WHERE back=1")}

    def keep(self, memory_ids) -> bool:
        """The owner wants what came back after all. For exactly what scope() of
        returned() gave them to see; False when that is something else by now, or
        when it is already being erased again.

        The decision is one transaction: the marks go, and they are noted as set
        aside. What Mindful set aside in MIND then comes back into use, unless a
        correction hides it or MIND archived it for a reason of its own. If that
        last step fails, they stay set aside until the next time."""
        with self._alone():
            back = self.check_restored()
            holds = self.holds()
            if not back or self.scope(back) != {int(i) for i in memory_ids} or any(holds.get(i) == ERASING for i in back):
                return False
            with self._write() as c:
                self._book.note_set_aside(sorted(back), c)
                c.executemany("DELETE FROM erased_marks WHERE memory_id=? AND back=1", [(i,) for i in back])
                self._book.revision += 1
            try:
                self._protect()
            except Exception as e:
                print(f"[erasure] Kept, but not all in use yet: {type(e).__name__}")
            return True

    # ── While something is open ──────────────────────────────────────────────

    def condition(self) -> str:
        """"clear", "open" (something is being erased) or "unavailable" (the
        journal can't be read; tell the owner, it is not an empty memory)."""
        try:
            # The last two only fail when their table can't be read.
            (is_open, _, _), = self._ask("SELECT EXISTS (SELECT 1 FROM erasure_operations WHERE state='pending'), "
                                         "EXISTS (SELECT 1 FROM erasure_memories WHERE gone=0), EXISTS (SELECT 1 FROM erased_marks WHERE back=1)")
            return "open" if is_open else "clear"
        except JournalUnavailable:
            return "unavailable"

    def blocked(self) -> bool:
        """Reflection and learning have to wait."""
        return self.condition() != "clear"

    def holds(self, ids=None) -> dict:
        """number -> ERASING, RETURNED or ERASED (gone, as far as known). Nothing
        may use the first two. One question to the journal, so that a memory
        that goes from one to the other is never seen as neither.

        All memories of an open operation are ERASING, also those already gone:
        a backup can bring them back before it is finished.

        ids: only these numbers matter. They are looked up by index, however many
        marks there are. What it gives for them is the same as without, but it can
        hold others too: with more than LOOK_UP, or with anything that is no
        ordinary number, it reads them all."""
        ids = None if ids is None else list(ids)
        only_open = only_marks = ""
        numbers: list = []
        if ids is not None and len(ids) <= LOOK_UP and all(type(i) is int and abs(i) < 2 ** 63 for i in ids):
            numbers = ids
            these = f"memory_id IN ({','.join('?' * len(ids))})"
            only_open, only_marks = f" AND m.{these}", f" WHERE {these}"
        found: dict = {}
        for i, how in self._ask(f"SELECT m.memory_id, {ERASING} FROM erasure_operations o JOIN erasure_memories m ON m.operation=o.id "
                                f"WHERE o.state='pending'{only_open} UNION ALL SELECT memory_id, back FROM erased_marks{only_marks}", numbers * 2):
            found[i] = max(how, found.get(i, ERASED))
        return found

    def visible(self, memories: list) -> list:
        """The memories without those that nothing may use. Raises
        JournalUnavailable when that can't be told: then use none of them.

        Normally one small question to the journal. An erased number doesn't occur
        in MIND any more. When it does, it was read just before it was erased, or
        the database was replaced while Mindful runs. Only then all marks are
        compared again, and it stays out unless it proves to be another memory
        that is there now, with the same number and time. That is remembered until
        that one is erased too, so it isn't looked up at the next read. It only
        holds for that database: in another one, the same number and time can be
        an erased memory. So a read with an erased number also asks which it is."""
        ids = [m.get("id") for m in memories]       # one without a number (None) needs them all, see free()
        holds, store = self.holds(ids), ""
        rows = {(m.get("id"), m.get("created_at")) for m in memories if holds.get(m.get("id")) == ERASED}
        if rows:
            try:
                store = self._store.identity()
            except Exception as e:
                raise JournalUnavailable(type(e).__name__) from None
        if any((i, stamp, store) not in self._others for i, stamp in rows):
            with self._book.changing:       # nothing is erased between the look and what is remembered of it
                # One look for all questions: which database, is it an erased one, and is
                # this row what is there now? With more, a backup could come in between.
                back, stamps, store = self._compare()
                holds = self.holds(ids)
                self._others |= {(i, stamp, store) for i, stamp in rows if i not in back and i in stamps and stamps[i] == stamp}

        def free(m) -> bool:
            i = m.get("id")
            if i is None:
                return not any(holds.values())      # without a number it could be any of them
            return i not in holds or holds[i] == ERASED and (i, m.get("created_at"), store) in self._others

        return [m for m in memories if free(m)]

    def usable(self, memory_id: int) -> bool:
        """Something may be learned from this memory now: it still exists, is in
        use and is not being erased. When in doubt, no."""
        try:
            store, stamps = self._store.look([memory_id])
            return bool(store and self.visible([{"id": i, "created_at": stamp} for i, stamp in stamps.items()])
                        and self._store.active([memory_id]))
        except Exception:
            return False

    def marks(self, memory_ids) -> dict:
        """number -> mark, of those that exist in the database that is there now
        and are not erased, back or being erased. For Preferences: what was
        learned counts only while its memory has the mark it had then. {} when it
        can't be told, so that nothing counts.

        Two questions, however many memories. Archived ones are included, as MIND
        archives what it summarises. Only reads: it is called in a transaction."""
        try:
            store, stamps = self._store.look(memory_ids)
            if not store:
                return {}
            # After the look: what is erased in between, is in here by now.
            gone = set(self._ask("SELECT m.memory_id, '' FROM erasure_operations o JOIN erasure_memories m ON m.operation=o.id "
                                 "WHERE o.state='pending' UNION ALL SELECT memory_id, mark FROM erased_marks"))
            marks = {i: _mark(store, i, stamp) for i, stamp in stamps.items()}
            return {i: mark for i, mark in marks.items() if not {(i, ""), (i, mark)} & gone}
        except Exception:
            return {}
