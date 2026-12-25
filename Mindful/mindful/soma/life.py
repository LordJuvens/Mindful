"""The being's life: what happened to it, what it wants, how that shapes it.

Events are plain facts with a time, a weight and a tone. Heavy ones are remembered
for years, light ones fade. Dreams are kept here only and are marked as dreams, so that
they never turn into beliefs about the real world.
"""

from __future__ import annotations

import json
import time

from mindful.core.bounded import MILESTONES, keep_newest
from mindful.soma.learn import connect

KEEP_LIGHT_S = 14 * 86400
REMEMBER = 0.6           # from this weight on, an event is kept for years (the newest MILESTONES)


class Life:
    def __init__(self, db_path: str):
        self._db = db_path
        with connect(db_path) as c:
            c.execute("CREATE TABLE IF NOT EXISTS soma_life (id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL, kind TEXT, "
                      "text TEXT, weight REAL, tone REAL)")
            c.execute("CREATE TABLE IF NOT EXISTS soma_meta (key TEXT PRIMARY KEY, value TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS soma_known (kind TEXT, name TEXT, first REAL, last REAL, times INTEGER, "
                      "PRIMARY KEY (kind, name))")

    def get(self, key: str, default=None):
        with connect(self._db) as c:
            r = c.execute("SELECT value FROM soma_meta WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def put(self, key: str, value) -> None:
        with connect(self._db) as c:
            c.execute("INSERT OR REPLACE INTO soma_meta VALUES (?,?)", (key, json.dumps(value)))

    def record(self, kind: str, text: str, weight: float, tone: float, t: float | None = None) -> None:
        t = time.time() if t is None else t
        with connect(self._db) as c:
            c.execute("INSERT INTO soma_life (t, kind, text, weight, tone) VALUES (?,?,?,?,?)", (t, kind, text, weight, tone))
            c.execute("DELETE FROM soma_life WHERE weight < ? AND t < ?", (REMEMBER, t - KEEP_LIGHT_S))
            if weight >= REMEMBER:
                keep_newest(c, "soma_life", MILESTONES, f"weight >= {REMEMBER} AND kind != 'birth'")

    def keep_dream(self, text: str, t: float, still) -> bool:
        """Unless still() says no. That is asked with the write lock held, and an erasure
        holds the same lock from before it says so until it is written down. So a dream
        comes before it, and is erased with the rest, or after it, and is dropped here."""
        with connect(self._db) as c:
            c.execute("BEGIN IMMEDIATE")
            if not still():
                return False
            c.execute("INSERT OR REPLACE INTO soma_meta VALUES ('dream',?)", (json.dumps({"t": t, "text": text}),))
            c.execute("INSERT INTO soma_life (t, kind, text, weight, tone) VALUES (?,'dream',?,0.3,0.0)", (t, text))
        return True

    def meet(self, kind: str, name: str, t: float) -> dict:
        """Count a meeting. Returns how it was before: times (0 = never met) and last."""
        with connect(self._db) as c:
            r = c.execute("SELECT times, last FROM soma_known WHERE kind=? AND name=?", (kind, name)).fetchone()
            c.execute("INSERT INTO soma_known VALUES (?,?,?,?,1) ON CONFLICT(kind, name) DO UPDATE SET "
                      "last=excluded.last, times=times+1", (kind, name, t, t))
        return {"times": r["times"], "last": r["last"]} if r else {"times": 0, "last": None}

    def recent(self, limit: int = 8, since: float = 0, least: float = 0.0, dreams: bool = False) -> list[dict]:
        with connect(self._db) as c:
            rows = c.execute("SELECT * FROM soma_life WHERE t > ? AND weight >= ? AND (? OR kind != 'dream') "
                             "ORDER BY t DESC, id DESC LIMIT ?", (since, least, dreams, limit)).fetchall()
        return [dict(r) for r in rows]

    def count(self, kind: str, since: float) -> int:
        with connect(self._db) as c:
            return c.execute("SELECT COUNT(*) FROM soma_life WHERE kind=? AND t > ?", (kind, since)).fetchone()[0]

    def for_dreaming(self, since: float, asked=lambda: None) -> tuple:
        """(what asked() says, the day's strongest moments and one old memory). Both with
        the write lock held, so not while an erasure is halfway: that has said so
        already, while its entries can still be read until it is written down."""
        with connect(self._db) as c:
            c.execute("BEGIN IMMEDIATE")
            answer = asked()
            new = c.execute("SELECT * FROM soma_life WHERE t > ? AND kind != 'dream' ORDER BY weight DESC LIMIT 4", (since,)).fetchall()
            old = c.execute("SELECT * FROM soma_life WHERE t <= ? AND kind != 'dream' AND weight >= ? ORDER BY RANDOM() LIMIT 1",
                            (since, REMEMBER)).fetchall()
        return answer, [dict(r) for r in [*new, *old]]
