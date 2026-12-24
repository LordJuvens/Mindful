"""
reflection_progress.py: how far reflection got, also after a restart (Y12).

The bridge counts new memories while Mindful runs. This gives that count its start,
so that short sessions add up. One row for each of MIND's databases, in Mindful's own:
the newest memory there was when the last complete reflection began, as its number and
the time it was stored. Nothing about what it says.

It only decides WHEN a reflection is due, never what one may read. In doubt it counts
too much: one reflection too many is better than evidence nobody looked at. So the
noted memory has to be there, stored at the same time. If it isn't, everything in use
counts as new. That happens when:

    - nothing was noted yet, or the note can't be read
    - an older copy of MIND's database was put back, from before that memory
    - the same, and its number was given out again since
    - the owner erased that memory. The mark in the erasure journal doesn't tell this
      apart from the two above, because an older copy can have both

Counting never changes the note. Only the next complete reflection replaces it, so when
the newer database returns, its own note may still fit or everything counts.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Callable, NamedTuple, Optional

from mindful.memory.erasure import AnotherStore, MindStore

# What MIND's reflection makes itself, always as SYSTEM_INFERRED. That is no reason to
# reflect again.
_NEW = ("status='ACTIVE' AND NOT (source='SYSTEM_INFERRED' AND type IN ('SCHEMA', 'BELIEF', 'CONTRADICTION', 'PATTERN'))")


class Overtaken(Exception):
    """The owner changed something, or it can't be told, while this waited to be noted."""


class Point(NamedTuple):
    store: str                      # MindStore.identity()
    memory_id: int
    stamp: str                      # when it was stored


class ReflectionProgress:
    """own_db: Mindful's database. mind_db: MIND's."""

    def __init__(self, own_db: str, mind_db: str):
        self._own, self._mind = own_db, MindStore(mind_db)

    def newest(self) -> Optional[Point]:
        """The newest memory now, whatever it is. Numbers are given out in the order of
        writing and never twice, so what is stored after this has a higher one."""
        with closing(self._mind._connect()) as c:
            c.execute("BEGIN")
            store = self._mind._identity(c)
            row = c.execute("SELECT id, created_at FROM memories ORDER BY id DESC LIMIT 1").fetchone()
        return Point(store, *row) if store and row else None

    def save(self, point: Point, still_right: Callable[[], bool]) -> None:
        """All of it or nothing. Hold Corrections.changing: that comes before a
        transaction everywhere, so the two can't wait for each other.

        Getting the transaction can take seconds, and much can change meanwhile. So
        everything is looked at when we have it, as the last thing before the commit.

        still_right: whether the reflection still counts. It may read Mindful's
        database, but not write there: that would wait for this transaction.

        Raises Overtaken when it doesn't, and AnotherStore when MIND's database was
        replaced since newest(), or can't be read: then nobody knows what was reflected on."""
        with closing(sqlite3.connect(self._own, timeout=10)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("CREATE TABLE IF NOT EXISTS reflection_progress (store TEXT PRIMARY KEY, memory_id INTEGER NOT NULL, stamp TEXT NOT NULL)")
            c.execute("INSERT OR REPLACE INTO reflection_progress VALUES (?,?,?)", point)
            if not self._is_there(point):
                raise AnotherStore
            if not still_right():
                raise Overtaken

    def _is_there(self, point: Point) -> bool:
        try:
            with closing(self._mind._connect()) as c:
                c.execute("BEGIN")
                return self.is_in(c, point)
        except sqlite3.Error:
            return False

    def is_in(self, c, point: Point) -> bool:
        """Whether this connection has the database of newest(), with that memory. Only
        reads. A copy made after that memory was stored can't be told apart."""
        return self._mind._identity(c) == point.store and self._holds(c, point)

    def waiting(self) -> int:
        """How many memories in use are newer than that. Reads both databases, so not
        at every tick."""
        with closing(self._mind._connect()) as c:
            c.execute("BEGIN")
            noted = self._noted(self._mind._identity(c))
            after = noted.memory_id if noted and self._holds(c, noted) else 0
            return c.execute(f"SELECT COUNT(*) FROM memories WHERE id > ? AND {_NEW}", (after,)).fetchone()[0]

    def _noted(self, store: str) -> Optional[Point]:
        try:
            with closing(sqlite3.connect(self._own, timeout=10)) as c:
                if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reflection_progress'").fetchone():
                    return None
                row = c.execute("SELECT store, memory_id, stamp FROM reflection_progress WHERE store=?", (store,)).fetchone()
        except sqlite3.Error as e:
            print(f"[bridge] Reflection progress error, everything counts: {type(e).__name__}")
            return None
        return Point(*row) if row else None

    @staticmethod
    def _holds(c, noted: Point) -> bool:
        return c.execute("SELECT 1 FROM memories WHERE id=? AND created_at=?", (noted.memory_id, noted.stamp)).fetchone() is not None
