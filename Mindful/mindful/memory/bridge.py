"""
bridge.py — MIND integration layer.

Wraps the MIND library and provides a clean, Mindful-specific interface.
Handles:
  - Import path injection (MIND lives at ../MIND relative to Mindful/)
  - Session management in MIND's sessions table
  - Memory storage, retrieval, and reflection
  - Counting memories since last reflect (for auto-reflect trigger)

MIND is imported as a library. Nothing in MIND/ is modified.
"""

from __future__ import annotations

import inspect
import math
import os
import sys
import threading
from contextlib import closing
from datetime import datetime, timezone
from typing import Optional

from mindful.core.config import MIND_PATH, DB_PATH
from mindful.memory import embedding_service
from mindful.memory.erasure import ERASED, ERASING, RETURNED, AnotherStore, Erasure, JournalUnavailable, MindStore
from mindful.memory.reflection_progress import Overtaken, ReflectionProgress


def _inject_mind_path() -> None:
    """Add MIND's root directory to sys.path if not already present.

    MIND v2 is fully local (Ollama-based) — no cloud API keys required.
    We still honour a MIND/.env if one exists, for users who override
    MIND_MODEL / MIND_OLLAMA_URL / etc.
    """
    mind_root = os.path.abspath(MIND_PATH)
    if mind_root not in sys.path:
        sys.path.insert(0, mind_root)

    mind_env = os.path.join(mind_root, ".env")
    if os.path.exists(mind_env):
        from dotenv import load_dotenv
        load_dotenv(mind_env, override=False)


# Inject before any MIND imports
_inject_mind_path()

_BY_CORRECTION = "owner correction"     # the reason in MIND's log for a memory that was set aside


class MINDBridge:
    """
    Clean interface to MIND for Mindful's use.

    Provides store, retrieve, reflect, and count operations.
    Database calls go through MIND's own modules, except where MIND has no
    function for it: sessions, owner corrections and erasing.
    """

    stores_in_mind = True           # for embedding_service.warm()

    def __init__(self, mind_db_path: Optional[str] = None):
        """
        Initialise the bridge.

        Args:
            mind_db_path: Override for MIND's database path.
                          Defaults to MIND's own configured path.
        """
        # Resolve MIND path and load its .env (optional — MIND v2 is
        # fully local and needs no cloud credentials).
        self._mind_path = os.path.abspath(MIND_PATH)
        try:
            from dotenv import load_dotenv
            mind_env = os.path.join(self._mind_path, ".env")
            if os.path.exists(mind_env):
                load_dotenv(mind_env, override=True)
                print(f"[bridge] Loaded .env from MIND directory")
        except Exception as e:
            print(f"[bridge] .env load error: {e}")

        # Ensure MIND is importable
        _inject_mind_path()

        # Import MIND modules lazily (after path injection)
        from mind.core.schema import initialise_db
        from mind.core.config import get_config

        try:
            config = get_config()
            self._db_path = mind_db_path or config.db_path
        except Exception as e:
            # Fallback if MIND config fails for any reason
            self._db_path = mind_db_path or os.path.join(
                os.path.abspath(MIND_PATH), "data", "mind.db"
            )
            print(f"[bridge] Config fallback: {e}")

        initialise_db(self._db_path)

        self._session_id: Optional[int] = None
        self._memories_since_reflect: int = 0
        self._open_session()
        self.recount()                  # what earlier sessions left for a reflection
        embedding_service.start()       # does nothing unless it is switched on

    # ── Session management ────────────────────────────────────────────────────

    def _open_session(self) -> None:
        """Create a new session entry in MIND's sessions table."""
        from mind.core.schema import get_connection
        now = datetime.now(timezone.utc).isoformat()
        conn = get_connection(self._db_path)
        try:
            with conn:
                cur = conn.execute(
                    "INSERT INTO sessions (started_at, memory_count) VALUES (?, 0)",
                    (now,),
                )
                self._session_id = cur.lastrowid
        finally:
            conn.close()

    def _close_session(self, memory_count: int) -> None:
        """Close the current MIND session."""
        if self._session_id is None:
            return
        from mind.core.schema import get_connection
        now = datetime.now(timezone.utc).isoformat()
        conn = get_connection(self._db_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE sessions SET ended_at=?, memory_count=? WHERE id=?",
                    (now, memory_count, self._session_id),
                )
        finally:
            conn.close()

    def close(self, memory_count: int = 0) -> None:
        """Close bridge — call on app shutdown."""
        try:
            self._close_session(memory_count)
        except Exception as e:
            print(f"[bridge] Close error: {e}")
        embedding_service.stop()

    # ── Storage ───────────────────────────────────────────────────────────────

    @staticmethod
    def _gives_receipts(save_memory) -> bool:
        """Asked before saving. Trying it out could store something twice."""
        try:
            return "receipt" in inspect.signature(save_memory).parameters
        except (TypeError, ValueError):
            return False

    def _save(self, content: str, mem_type: str, source: str, confidence: float = 1.0, receipts: Optional[list] = None) -> Optional[int]:
        """Internal helper to save a memory via MIND's store module.

        receipts: gets MIND's SaveReceipt, when this MIND can give one."""
        from mind.memory.store import save_memory
        exact = {"receipt": True} if receipts is not None and self._gives_receipts(save_memory) else {}
        candidate = {
            "type": mem_type,
            "source": source,
            "content": content,
            "confidence": confidence,
        }
        try:
            embedding_service.need(self)                # MIND asks for the vector inside its transaction
            with embedding_service.ready(content), embedding_service.storing():
                mem_id = save_memory(self._db_path, candidate, self._session_id or 0, **exact)
        except Exception as e:
            print(f"[bridge] Save error: {e}")
            return None
        with self._counting:
            self._memories_since_reflect += 1
        if exact and type(mem_id) is not int:
            receipts.append(mem_id)                     # curiosity.py looks whether it is a good one
            mem_id = getattr(mem_id, "memory_id", None)
            if type(mem_id) is not int:
                print("[bridge] Saved, but MIND didn't tell under which number.")
                return None
        self._sort_new_memory(mem_id, content)
        return mem_id

    def _sort_new_memory(self, memory_id: int, content: str) -> None:
        """Something that repeats a corrected fact is kept, but set aside at once,
        so that it takes no place in a search and reflection can't read it.

        The rules are looked at after saving. A correction first adds its rule and
        then looks for memories, so one made meanwhile either counts here or finds
        this memory itself. Only a memory that is hidden needs the lock.

        A running reflection may just have read it, and could put it in other
        words. So that one is stopped, as with a correction, and done again later."""
        from mind.core.schema import get_connection
        from mindful.memory import corrections, mind_calls
        try:
            book = corrections.get()
            if not book.hides(content):
                return
            with book.changing:
                if book.hides(content):         # not undone while waiting
                    try:
                        with closing(get_connection(self._db_path)) as conn:
                            self._set_aside(book, conn, [memory_id])
                    finally:
                        mind_calls.stop()
        except Exception as e:
            # Saved all the same, and still filtered. _read or the next reflection sorts it.
            print(f"[bridge] New memory not set aside yet: {e}")

    def store_conversation(self, user_msg: str, companion_msg: str, receipts: Optional[list] = None) -> Optional[int]:
        """
        Store a conversation exchange as two EPISODIC memories.

        Args:
            user_msg: What the user said.
            companion_msg: What the companion said.
            receipts: An empty list, for curiosity.note(). Gets the receipt of each of the
                two that was stored. Stays empty with a MIND that has no receipts.

        Returns:
            The memory of what the user said, or None when not both were stored.
        """
        said, answer = embedding_service.exchange(user_msg, companion_msg, embedding_service.stamp_for(user_msg, companion_msg))
        said_id = self._save(
            said,
            mem_type="EPISODIC",
            source="USER_STATED",
            confidence=1.0,
            receipts=receipts,
        )
        answer_id = self._save(
            answer,
            mem_type="EPISODIC",
            source="SYSTEM_INFERRED",
            confidence=0.9,
            receipts=receipts,
        )
        return said_id if answer_id is not None else None

    def store_observation(self, description: str) -> Optional[int]:
        """
        Store a screen observation as a SEMANTIC/VISUAL_OBSERVATION memory.

        Type rationale — SEMANTIC, not EPISODIC:
          MIND's belief extraction (Stage 4) and pattern extraction (Stage 6)
          both query WHERE type='EPISODIC'. Storing observations as SEMANTIC
          keeps them completely out of that pipeline — recurring wallpaper
          descriptions will not drive belief or pattern generation.

          SEMANTIC observations DO participate in Stage 1 consolidation: if
          3+ similar observations cluster together they are synthesised into a
          SCHEMA summary (e.g. "User typically works in VS Code"). That is the
          correct outcome for environmental repetition.

          Observations remain fully retrievable for conversational context
          via retrieve_for_context() and retrieve_recent(), which are not
          type-filtered.

        Source VISUAL_OBSERVATION distinguishes these from conversation memories
        (SYSTEM_INFERRED) so they can be accurately counted and filtered
        without conflating them with companion response memories.

        Args:
            description: Screen description, already timestamped.

        Returns:
            Memory ID, or None on failure.
        """
        return self._save(
            description,
            mem_type="SEMANTIC",
            source="VISUAL_OBSERVATION",
            confidence=0.8,
        )

    # ── Retrieval ─────────────────────────────────────────────────────────────
    # Every read goes through erasure().visible and _visible, so that nothing the
    # owner erased or corrected reaches a prompt. When the first can't be told, it
    # raises, and the read gives nothing; memory_condition() tells why.

    @staticmethod
    def _visible(memories: list) -> list:
        from mindful.memory import corrections
        return corrections.get().visible(memories)

    def _read(self, search) -> list:
        """For a search with a limit. A hidden memory that MIND still has in use
        took the place of a good one: set such memories aside, and look once more.
        That costs something only when there was one, and then not again.

        What is being erased is left out before that comparison: it can't be set
        aside, so it would cause a second search every time."""
        rows = self.erasure().visible(search())
        seen = self._visible(rows)
        if len(seen) == len(rows):
            return seen
        try:
            self.apply_corrections()
            return self._visible(self.erasure().visible(search()))
        except JournalUnavailable:
            raise
        except Exception as e:
            print(f"[bridge] Corrected memories not set aside yet: {e}")
            return seen

    def retrieve_for_context(self, query: str, k: int = 8, replaced: bool = False) -> list:
        """
        Semantic retrieval of memories relevant to a query.

        Args:
            query: Search text.
            k: Maximum results to return.
            replaced: Also what the owner has replaced since. Only for a caller that
                puts lists together and gives them to owner_updates.across() itself.
                What was erased or corrected is left out all the same.

        Returns:
            list[dict]: Memory rows with _score field. Without what the owner has
            replaced since, unless the query is about the past (owner_updates.py).
        """
        from mindful.memory import corrections, owner_updates, recall

        noted: set = set()                  # _read may search twice, and that is one use

        def search() -> list:
            # Asked before the search, so that it waits for nothing during it. What
            # is erased or corrected meanwhile is still left out by _read.
            holds, book = self.erasure().holds(), corrections.get()

            def standing(number, text):
                """None: may be used. Repeats only stand for each other when this is
                equal. An erased number that is there again may be another memory:
                that takes a closer look (visible()), so it stands for itself only."""
                how, hidden = holds.get(number), book.hides(text)
                if how is None and not hidden:
                    return None
                return how, number if how == ERASED else None, hidden

            return recall.retrieve(self._db_path, query, top_k=k, query_type="GENERAL", standing=standing, noted=noted)

        try:
            # Mindful never shows conflict notes, and checking for them would put
            # up to ten model calls per memory in front of every reply. So recall
            # leaves them out. What was said more than once takes one place;
            # otherwise it answers as MIND's retrieve() does.
            rows = self._read(search)
            return rows if replaced else owner_updates.current(rows, query)
        except Exception as e:
            print(f"[bridge] Retrieve error: {e}")
            return []

    def retrieve_recent(self, n: int = 10, replaced: bool = False) -> list:
        """
        Get the n most recent ACTIVE memories regardless of relevance.

        Args:
            n: Number of memories to retrieve.
            replaced: See retrieve_for_context.

        Returns:
            list[dict]: Memory rows, most recent first, without what the owner
            has replaced since.
        """
        from mind.memory.store import get_active_memories
        from mindful.memory import owner_updates
        try:
            rows = self._read(lambda: get_active_memories(self._db_path, limit=n))
            return rows if replaced else owner_updates.current(rows)
        except Exception as e:
            print(f"[bridge] Recent retrieve error: {e}")
            return []

    def curiosity_anchors(self, memory_ids: list) -> tuple:
        """What the owner said in exactly these memories (curiosity.py): no search and
        no vectors. Reads MOST_ANCHORS memories at most. What these leave of that goes to
        the newest ones, as the owner may have said since that something changed.

        Only what is in use, may be seen and still holds. A statement that could have been
        replaced (owner_updates.py) is left out when not everything after it was read.

        Returns:
            (which database this is, {number: (time stored, whether it is in use as the
            owner's words)} for those that exist, the memory rows), or ("", {}, []) when
            that can't be told or something is being erased. Then nothing may be learned.
        """
        from mindful.memory import owner_updates
        asked = set(memory_ids)
        if len(asked) > self.MOST_ANCHORS:
            raise ValueError("too many memories at once")
        try:
            if self.memory_condition() != "clear":
                return "", {}, []
            mind, spare = MindStore(self._db_path), self.MOST_ANCHORS - len(asked)
            # A longer text is left out, not cut: a correction has to see all of it.
            columns = (f"SELECT id, created_at, source, CASE WHEN length(content) <= {self.LONGEST_ANCHOR} THEN content END, "
                       "status='ACTIVE' AND source='USER_STATED', type='EPISODIC' FROM memories ")
            with closing(mind._connect()) as c:
                c.execute("BEGIN")                      # which database, and what is in it: at one moment
                store = mind._identity(c)
                these = c.execute(columns + f"WHERE id IN ({','.join('?' * len(asked))})", tuple(asked)).fetchall()
                newest = c.execute(columns + "ORDER BY id DESC LIMIT ?", (spare,)).fetchall()
            # From this number on, all there is was read.
            read_from = 0 if len(newest) < spare else newest[-1][0] if newest else math.inf
            exist = {i: (stamp, bool(owners and said)) for i, stamp, _, _, owners, said in these}
            rows = {i: {"id": i, "source": source, "content": content, "created_at": stamp}
                    for i, stamp, source, content, owners, said in (*newest, *these) if owners and said and content is not None}
            hold = owner_updates.current(self._visible(self.erasure().visible(list(rows.values()))))
            unreadable = max((i for i, _, _, content, owners, said in (*newest, *these)
                              if owners and said and content is None), default=0)
            return store, exist, [{**m, "askable": m["id"] >= read_from and m["id"] > unreadable}
                                  for m in hold if exist.get(m["id"], ("", False))[1]]
        except Exception as e:
            print(f"[bridge] Curiosity can't read its memories: {type(e).__name__}")
            return "", {}, []

    MOST_ANCHORS, LONGEST_ANCHOR = 32, 4000

    def _progress(self) -> ReflectionProgress:
        from mindful.memory import corrections
        return ReflectionProgress(corrections.get()._db, self._db_path)

    # Held while the count changes. A memory is stored first and counted then, so one
    # that recount() was too early for is added after it, and never lost. One it did
    # see may be counted twice, until the next recount().
    _counting = threading.Lock()

    def recount(self) -> None:
        """Count again in the databases what waits for a reflection: at the start,
        after a reflection, and before the loop asks for one. When that can't be told,
        the count stays as it is."""
        with self._counting:
            try:
                self._memories_since_reflect = self._progress().waiting()
            except Exception as e:
                print(f"[bridge] Reflection progress error, count not renewed: {type(e).__name__}")

    def count_since_reflect(self) -> int:
        """Return number of memories stored since last reflection, also in earlier
        sessions. From memory: the loop asks this at every tick."""
        return self._memories_since_reflect

    # ── Reflection ────────────────────────────────────────────────────────────

    # False when the last reflection failed or was cut short, for example because
    # a game started. The counter is then kept, so it is tried again later.
    last_reflect_complete: bool = True

    # How often in a row it failed, or couldn't be noted as done. A game or a change by
    # the owner is no failure. The loop waits longer after each.
    reflect_failures: int = 0

    def _finish(self, progress: ReflectionProgress, newest) -> bool:
        """After MIND got to the end: note it, and tell whether it counts as complete.
        newest: None when there was no memory at all, so nothing to note.

        Not complete when the owner changed something, also at the last moment, or
        when MIND's database was replaced. When only the note fails, the reflection was
        done all the same. In all these cases the count stays, so it is done again."""
        from mindful.memory import corrections, mind_calls

        def still_right() -> bool:
            # Not memory_condition(): that can make a new journal, which writes, and
            # would wait here for our own transaction.
            journal = self._journal[1]
            return not mind_calls.was_cut_short() and journal is not None and journal.condition() == "clear"

        with corrections.get().changing:                    # no correction between looking and noting
            self.memory_condition()                         # so that there is a journal, if there can be
            if not still_right():
                return False
            try:
                if newest is not None:
                    progress.save(newest, still_right)
            except Overtaken:
                return False
            except Exception as e:
                print(f"[bridge] Reflection progress error, it will be done again: {type(e).__name__}")
                if not still_right():
                    return False
                self.reflect_failures += 1
                return not isinstance(e, AnotherStore)
            self.reflect_failures = 0
            self.recount()                                  # those stored meanwhile still count
            return True

    def _reflect(self, triggered_by: str, deep: bool) -> bool:
        from mind.memory.reflect import run_reflection
        from mindful.core import gpu
        from mindful.memory import mind_calls
        self.last_reflect_complete = False
        condition = self.recover()      # not inside reflecting(): it waits for that to end
        progress = newest = None        # known below, before anything is written
        with mind_calls.reflecting(may_write=lambda: self.memory_condition() == "clear",
                                   same_store=lambda c: newest is not None and progress.is_in(c, newest),
                                   prepare=lambda: embedding_service.need(self)):
            # A game may have started since this was asked for. The model calls would
            # be refused, but MIND also compares memories on the processor before those.
            if gpu.gaming():
                print("[bridge] Reflection put off: a game, or the GPU is busy.")
                return False
            # In here no erasure can begin, but one may have begun just before.
            # MIND reads its database itself, also what is being erased or came
            # back with a backup, so without a clear answer it has to wait.
            if condition == "clear":
                condition = self.memory_condition()
            if condition != "clear":
                print(f"[bridge] No reflection: erasing is {condition}")
                return False
            # Before anything is read: what is stored from here on counts for the next.
            progress = self._progress()
            newest = progress.newest()
            # None means that there are no memories, or that it can't be told which
            # database this is. Then nothing could be written safely or noted as done.
            if newest is None and progress.waiting():
                print("[bridge] No reflection: it can't be told which database this is.")
                return False
            # Corrected memories have to be out of the way before, and what it
            # wrote from them meanwhile afterwards.
            self.apply_corrections()
            ended = False
            try:
                run_reflection(
                    self._db_path,
                    triggered_by=triggered_by,
                    session_id=self._session_id or 0,
                    deep=deep,
                    auto_confirm=True,
                )
                ended = True
            except gpu.LLMDeferred:
                pass                    # the owner changed something, a game started, or the database was replaced
            finally:
                self.apply_corrections()
            if mind_calls.failed():
                self.reflect_failures += 1                  # and the count stays
            self.last_reflect_complete = ended and self._finish(progress, newest)
            return self.last_reflect_complete

    def quick_reflect(self) -> str:
        """
        Run MIND's reflection without pattern mining (Stages 1, 2, 4 and 5).

        Returns:
            str: Summary of what happened during reflection.
        """
        try:
            if self._reflect("mindful_quick", deep=False):
                return "Memory consolidation complete."
            return "I had to stop halfway. I'll sort the rest out later."
        except Exception as e:
            self.reflect_failures += 1
            print(f"[bridge] Reflect error: {e}")
            return f"Reflection encountered an issue: {e}"

    def deep_reflect(self) -> str:
        """
        Run MIND's reflection including pattern mining (Stage 6).

        Returns:
            str: Summary of what happened during reflection.
        """
        try:
            if self._reflect("mindful_deep_sleep", deep=True):
                return "Deep reflection complete."
            return "Deep reflection was cut short; the rest follows later."
        except Exception as e:
            self.reflect_failures += 1
            print(f"[bridge] Deep reflect error: {e}")
            return f"Deep reflection encountered an issue: {e}"

    # ── Owner corrections ─────────────────────────────────────────────────────

    def apply_corrections(self) -> int:
        """Set corrected memories aside in MIND (ARCHIVED), so that reflection
        cannot learn from them, and bring back those no correction hides any more.
        The same for memories that were erased and came back with a backup, until
        the owner keeps them. One that is being erased never comes back into use,
        and when that can't be told, none does.

        Which ones were set aside is remembered in Mindful's database: MIND also
        archives memories of its own accord, and those must stay archived. So a
        memory only comes back when it is still ARCHIVED (MIND may have dropped it
        since), and MIND's log gives a correction as the last reason for that. If
        the log gives no reason at all, it stays archived too.

        Returns:
            int: How many memories were set aside just now.
        """
        from mind.core.schema import get_connection
        from mindful.memory import corrections
        book = corrections.get()
        with book.changing, closing(get_connection(self._db_path)) as conn:
            noted = book.set_aside()
            try:
                holds = self.erasure().holds()
            except JournalUnavailable as e:
                print(f"[bridge] Nothing is brought back: it can't be told what is being erased ({e})")
                holds = dict.fromkeys(noted, ERASING)
            active = conn.execute("SELECT id, content FROM memories WHERE status='ACTIVE'").fetchall()
            wrong = [r["id"] for r in active if holds.get(r["id"]) == RETURNED or book.hides(r["content"])]
            free = []
            for memory_id in noted:
                if holds.get(memory_id):
                    continue
                row = conn.execute("SELECT content FROM memories WHERE id=?", (memory_id,)).fetchone()
                if row is None or not book.hides(row["content"]):
                    free.append(memory_id)
            if wrong:
                self._set_aside(book, conn, wrong)
            if free:
                # One pass over the log, which has no index on the memory.
                reasons = dict(conn.execute("SELECT memory_id, detail FROM audit_log WHERE event_type='ARCHIVED' ORDER BY id").fetchall())
                back = [i for i in free if reasons.get(i) == _BY_CORRECTION]
                unknown = [i for i in free if i not in reasons]
                if unknown:
                    print(f"[bridge] Not brought back, because MIND's log does not say why they were archived: {unknown}")
                with conn:
                    self._move(conn, back, "ARCHIVED", "ACTIVE", "UPDATED")
                book.forget_set_aside(free)
        return len(wrong)

    def _set_aside(self, book, conn, memory_ids: list) -> None:
        """Hold book.changing."""
        book.note_set_aside(memory_ids)         # first, so that none can get lost
        with conn:
            self._move(conn, memory_ids, "ACTIVE", "ARCHIVED", "ARCHIVED")

    @staticmethod
    def _move(conn, memory_ids: list, old: str, new: str, event: str) -> None:
        """Only those that still have the old status; MIND may have been first."""
        now = datetime.now(timezone.utc).isoformat()
        for i in memory_ids:
            if conn.execute("UPDATE memories SET status=? WHERE id=? AND status=?", (new, i, old)).rowcount:
                conn.execute("INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES (?,?,?,?)",
                             (event, i, _BY_CORRECTION, now))

    def memories_matching(self, correction_id: int) -> list:
        """Every stored memory one correction is about, also archived ones."""
        from mind.core.schema import get_connection
        from mindful.memory import corrections
        book = corrections.get()
        with closing(get_connection(self._db_path)) as conn:
            rows = conn.execute("SELECT id, content FROM memories ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows if book.is_about(correction_id, r["content"])]

    # ── Erasing for good (erasure.py) ─────────────────────────────────────────

    _journal: tuple = (None, None)      # the corrections it belongs to, and the journal itself

    def erasure(self) -> Erasure:
        """The only way to erase, and what every read asks first. Made at first
        use, so nothing can forget to. Raises JournalUnavailable, and is then
        tried again the next time."""
        from mindful.core import progression_store
        from mindful.memory import corrections, derived, mind_calls, recall
        book = corrections.get()
        if self._journal[0] is not book:
            with book.changing:
                if self._journal[0] is not book:
                    def clean_chat():
                        from mindful.companion import personality
                        personality.apply_corrections()

                    def void(*args):
                        derived.void_within(*args)
                        embedding_service.invalidate()      # before the commit: too early rather than too late

                    def protect():
                        recall.forget()         # the vectors of what was erased go too
                        embedding_service.forget()
                        self.apply_corrections()

                    self._journal = (book, Erasure(
                        book, MindStore(self._db_path), book._db,
                        # Looked up at each erasure. All of it is in the same database as the journal.
                        within=lambda c, marks: progression_store.forget_for_erasure(c),
                        derived=void,
                        exclusive=mind_calls.no_reflection,
                        matches=lambda correction_id: [m["id"] for m in self.memories_matching(correction_id)],
                        before_scrub=clean_chat,
                        protect=protect,
                    ))
        return self._journal[1]

    def memory_condition(self) -> str:
        """"clear", "open" while something is being erased, or "unavailable" when
        that can't be told. Then no memory is used, which is not the same as
        having none."""
        try:
            return self.erasure().condition()
        except JournalUnavailable:
            return "unavailable"

    def recover(self) -> str:
        """Finish erasing that was interrupted, and see whether something erased
        came back with a backup. At start-up, before anything reads a memory or
        apply_corrections(), and before every reflection, but never within one.

        Returns:
            str: memory_condition() after that.
        """
        try:
            from mindful.memory import curiosity
            curiosity.tidy()                # when it is off, it forgets what it was curious about
        except Exception as e:
            print(f"[bridge] What it was curious about is not cleared yet: {type(e).__name__}")
        try:
            for outcome in self.erasure().reconcile():
                if outcome.status != "done":
                    print(f"[bridge] Erasing: {outcome.status}, {outcome.remaining} left ({outcome.reason or 'no error'})")
            returned = self.erasure().check_restored()
            if returned:
                print(f"[bridge] {len(returned)} erased memories are back, from a backup? Not used until the owner decides.")
        except Exception as e:
            print(f"[bridge] No memory is used: it can't be told what is being erased ({type(e).__name__})")
            # Also not by a later read that trusts what was known before: a new
            # journal first has to look successfully.
            self._journal = (None, None)
            return "unavailable"
        return self.memory_condition()

    def erasable(self, correction_id: Optional[int] = None) -> list:
        """What the owner gets to see before erasing: what a correction is about,
        or, without one, what came back after it was erased. With every summary
        made of those. start() refuses any other list."""
        from mind.core.schema import get_connection
        journal = self.erasure()
        if correction_id is None:
            direct = journal.returned()
        else:
            direct = {m["id"] for m in self.memories_matching(correction_id)}
        with closing(get_connection(self._db_path)) as conn:
            rows = [conn.execute("SELECT id, content FROM memories WHERE id=?", (i,)).fetchone()
                    for i in sorted(journal.scope(direct), reverse=True)]
        return [{**dict(r), "summary": r["id"] not in direct} for r in rows if r]

    def made_of(self, memory_ids: list, correction_id: Optional[int] = None) -> dict:
        """What else goes when these are erased, and what stays. See derived.py."""
        from mindful.memory import corrections, derived
        _, stamps = MindStore(self._db_path).look(memory_ids)
        return derived.preview(corrections.get()._db, stamps, correction_id)

    # ── Full memory access ────────────────────────────────────────────────────

    def get_all_memories(self) -> list:
        """
        Return all ACTIVE memories for species scoring during hatch.

        Returns:
            list[dict]: All active memory rows.
        """
        from mind.memory.store import get_active_memories
        try:
            # Get a large batch for scoring
            return self._read(lambda: get_active_memories(self._db_path, limit=2000))
        except Exception as e:
            print(f"[bridge] get_all_memories error: {e}")
            return []

    def count_memories(self) -> int:
        """Return total count of ACTIVE memories."""
        from mind.core.schema import get_connection
        try:
            conn = get_connection(self._db_path)
            try:
                row = conn.execute(
                    "SELECT COUNT(*) as n FROM memories WHERE status='ACTIVE'"
                ).fetchone()
                return int(row["n"]) if row else 0
            finally:
                conn.close()
        except Exception:
            return 0

    # ── Belief / Contradiction / Pattern getters ──────────────────────────────

    def get_beliefs(self) -> list:
        """
        Return all BELIEF-type memories sorted by confidence descending.

        Returns:
            list[dict]: BELIEF memory rows.
        """
        from mind.memory.store import get_beliefs
        try:
            return self._visible(self.erasure().visible(get_beliefs(self._db_path)))
        except Exception as e:
            print(f"[bridge] get_beliefs error: {e}")
            return []

    def get_contradictions(self) -> list:
        """
        Return all unresolved CONTRADICTION memories.

        Returns:
            list[dict]: CONTRADICTION memory rows.
        """
        from mind.memory.store import get_contradictions
        try:
            return self._visible(self.erasure().visible(get_contradictions(self._db_path)))
        except Exception as e:
            print(f"[bridge] get_contradictions error: {e}")
            return []

    def get_patterns(self) -> list:
        """
        Return all PATTERN memories sorted by confidence descending.

        Returns:
            list[dict]: PATTERN memory rows.
        """
        from mind.memory.store import get_patterns
        try:
            return self._visible(self.erasure().visible(get_patterns(self._db_path)))
        except Exception as e:
            print(f"[bridge] get_patterns error: {e}")
            return []

    # ── Inner monologue ───────────────────────────────────────────────────────

    def store_self_memory(self, content: str, mem_type: str = "SEMANTIC") -> Optional[int]:
        """
        Echo writes a memory herself — something she judged worth retaining.

        Unlike observation storage (which is mechanical), this is intentional:
        Echo deciding something matters and choosing the appropriate memory type.
        The '[self-noted]' tag distinguishes these from externally-sourced memories
        during retrieval, letting retrieval logic weight them appropriately.

        Args:
            content: What Echo wants to remember.
            mem_type: One of EPISODIC, SEMANTIC, PROCEDURAL, IDENTITY, SCHEMA,
                      BELIEF, PATTERN. Defaults to SEMANTIC.

        Returns:
            Memory ID, or None on failure.
        """
        _valid = {"EPISODIC", "SEMANTIC", "PROCEDURAL", "IDENTITY", "SCHEMA", "BELIEF", "PATTERN"}
        mem_type = mem_type.upper().strip()
        if mem_type not in _valid:
            print(f"[bridge] Unknown memory type '{mem_type}', defaulting to SEMANTIC")
            mem_type = "SEMANTIC"

        mem_id = self._save(
            embedding_service.note(content),
            mem_type=mem_type,
            source="SELF_NOTED",
            confidence=0.85,
        )
        if mem_id:
            print(f"[bridge] It noted a {mem_type} memory itself.")      # not what: that would outlive an erasure
        return mem_id

    def store_inner_thought(self, thought: str) -> None:
        """
        Store an inner monologue thought in MIND.

        Uses EPISODIC memory type with INNER_MONOLOGUE source.
        Lower weight than conversation memories (confidence=0.6).
        The '[inner]' prefix distinguishes these from user-facing content
        during retrieval and context injection.

        Args:
            thought: The inner monologue text to store.
        """
        self._save(
            embedding_service.inner(thought),
            mem_type="EPISODIC",
            source="INNER_MONOLOGUE",
            confidence=0.6,
        )

    def get_memory_type_distribution(self) -> dict:
        """
        Return a breakdown of ACTIVE memory counts by (type, source).

        Useful for diagnosing what is accumulating in MIND and confirming
        that visual observations are stored as SEMANTIC/VISUAL_OBSERVATION
        rather than EPISODIC/SYSTEM_INFERRED.

        Returns:
            dict keyed by (type, source) tuple, values are counts.
            Example:
              {('EPISODIC', 'USER_STATED'): 91,
               ('SEMANTIC', 'VISUAL_OBSERVATION'): 14, ...}
        """
        from mind.core.schema import get_connection
        try:
            conn = get_connection(self._db_path)
            try:
                rows = conn.execute(
                    "SELECT type, source, COUNT(*) as n "
                    "FROM memories WHERE status='ACTIVE' "
                    "GROUP BY type, source ORDER BY n DESC"
                ).fetchall()
                return {(r["type"], r["source"]): r["n"] for r in rows}
            finally:
                conn.close()
        except Exception as e:
            print(f"[bridge] get_memory_type_distribution error: {e}")
            return {}

    def log_memory_type_distribution(self) -> None:
        """
        Print a formatted memory type/source distribution to stdout.

        Call on startup or after a reflection run to verify the composition
        of the memory store.
        """
        dist = self.get_memory_type_distribution()
        if not dist:
            print("[bridge] Memory distribution: (empty or error)")
            return
        print("[bridge] Memory type distribution (ACTIVE):")
        for (mem_type, source), count in sorted(dist.items(), key=lambda x: -x[1]):
            print(f"  {mem_type:15s} / {source:22s}: {count}")
        total = sum(dist.values())
        print(f"  {'TOTAL':15s}   {'':22s}  {total}")

    def get_inner_monologue(self, limit: int = 5) -> list:
        """
        Retrieve recent inner monologue thoughts from MIND.

        Returns memories with source='INNER_MONOLOGUE', most recent first.
        Content is returned with the '[inner] ' prefix stripped.

        Args:
            limit: Maximum number of thoughts to return (default 5).

        Returns:
            list[dict]: Inner monologue memory rows.
        """
        from mind.memory.store import get_inner_monologue_memories
        try:
            memories = self._read(lambda: get_inner_monologue_memories(self._db_path, limit=limit))
            # Strip the '[inner] ' prefix from content for cleaner retrieval
            for m in memories:
                if m.get("content", "").startswith("[inner] "):
                    m["content"] = m["content"][8:]
            return memories
        except Exception as e:
            print(f"[bridge] get_inner_monologue error: {e}")
            return []
