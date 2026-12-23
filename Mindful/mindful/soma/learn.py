"""What the being learns about its own body and its person, by counting.

Normals   what each reading usually is, per situation. A machine that always runs at
          81 degrees in games is not feverish at 81.
Habits    which program tends to follow which, and at which hours someone is here.
          It guesses, checks the guess and keeps score.
Causes    what each program does to the body ("this one makes me hot").
"""

from __future__ import annotations

import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime

METRICS = ("cpu", "ram", "gpu", "gpu_temp", "net_mbs", "disk_mbs")
# Smallest spread that counts, so a very steady machine does not panic over one degree.
FLOOR = {"cpu": 8.0, "ram": 5.0, "gpu": 10.0, "gpu_temp": 4.0, "net_mbs": 1.0, "disk_mbs": 15.0}
KNOWS_AFTER = 120        # samples before it trusts a normal (10 minutes at 5 s)
MEMORY = 20000           # older samples fade: about a day of use
CAUSE_AFTER = 120
GUESS_AFTER = 8


@contextmanager
def connect(path: str):
    c = sqlite3.connect(path, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


class Running:
    """Mean and spread with gentle forgetting."""
    __slots__ = ("n", "mean", "var")

    def __init__(self, n=0.0, mean=0.0, var=0.0):
        self.n, self.mean, self.var = n, mean, var

    def add(self, x: float) -> None:
        self.n = min(self.n + 1, MEMORY)
        a = 1.0 / self.n
        d = x - self.mean
        self.mean += a * d
        self.var = (1 - a) * (self.var + a * d * d)


class Learner:
    def __init__(self, db_path: str):
        self._db = db_path
        self._normal: dict[tuple[str, str], Running] = {}
        self._cause: dict[tuple[str, str], Running] = {}
        self._dirty = 0
        with connect(db_path) as c:
            c.execute("CREATE TABLE IF NOT EXISTS soma_stats (kind TEXT, a TEXT, b TEXT, n REAL, mean REAL, var REAL, "
                      "PRIMARY KEY (kind, a, b))")
            c.execute("CREATE TABLE IF NOT EXISTS soma_follow (app TEXT, next TEXT, n REAL, PRIMARY KEY (app, next))")
            c.execute("CREATE TABLE IF NOT EXISTS soma_presence (slot INTEGER PRIMARY KEY, days REAL, here REAL, last_day TEXT, "
                      "seen INTEGER DEFAULT 0)")
            c.execute("CREATE TABLE IF NOT EXISTS soma_score (id INTEGER PRIMARY KEY CHECK (id=1), guesses REAL, right REAL)")
            c.execute("INSERT OR IGNORE INTO soma_score VALUES (1, 0, 0)")
            for r in c.execute("SELECT * FROM soma_stats"):
                table = self._normal if r["kind"] == "normal" else self._cause
                table[(r["a"], r["b"])] = Running(r["n"], r["mean"], r["var"])

    # ── The body ─────────────────────────────────────────────────────────────

    def feel(self, sample: dict, situation: str, app: str | None) -> dict[str, float]:
        """Learn from one sample; return how unusual each reading is (in spreads)."""
        odd = {m: self.oddness(m, sample[m], situation) for m in METRICS if sample.get(m) is not None}
        for m in odd:
            # What is far out teaches less, or a fever would soon seem normal.
            if abs(odd[m]) < 3 or self._normal[(situation, m)].n < KNOWS_AFTER:
                self._normal.setdefault((situation, m), Running()).add(sample[m])
            if app and m in ("cpu", "ram", "gpu_temp"):
                self._cause.setdefault((app, m), Running()).add(sample[m])
        self._dirty += 1
        if self._dirty >= 24:
            self.save()
        return odd

    def oddness(self, metric: str, value: float, situation: str) -> float:
        r = self._normal.setdefault((situation, metric), Running())
        if r.n < KNOWS_AFTER:
            return 0.0
        return (value - r.mean) / max(FLOOR[metric], math.sqrt(r.var))

    def knows_body(self, situation: str) -> bool:
        r = self._normal.get((situation, "cpu"))
        return bool(r and r.n >= KNOWS_AFTER)

    def normal(self, metric: str, situation: str) -> float | None:
        r = self._normal.get((situation, metric))
        return r.mean if r and r.n >= KNOWS_AFTER else None

    def causes(self) -> list[dict]:
        """Programs that clearly change the body, strongest first."""
        out = []
        for metric, least in (("gpu_temp", 6.0), ("cpu", 15.0), ("ram", 10.0)):
            known = {a: r for (a, m), r in self._cause.items() if m == metric and r.n >= CAUSE_AFTER}
            if len(known) < 2:
                continue
            for app, r in known.items():
                rest = [o for a, o in known.items() if a != app]
                base = sum(o.mean * o.n for o in rest) / sum(o.n for o in rest)
                if r.mean - base >= least:
                    out.append({"app": app, "metric": metric, "more": round(r.mean - base), "score": (r.mean - base) / least})
        return sorted(out, key=lambda d: -d["score"])

    def save(self) -> None:
        self._dirty = 0
        rows = [("normal", a, b, r.n, r.mean, r.var) for (a, b), r in self._normal.items()]
        rows += [("cause", a, b, r.n, r.mean, r.var) for (a, b), r in self._cause.items()]
        with connect(self._db) as c:
            c.executemany("INSERT OR REPLACE INTO soma_stats VALUES (?,?,?,?,?,?)", rows)

    # ── The person ───────────────────────────────────────────────────────────

    def guess_next(self, app: str) -> tuple[str, float] | None:
        with connect(self._db) as c:
            rows = c.execute("SELECT next, n FROM soma_follow WHERE app=? ORDER BY n DESC", (app,)).fetchall()
        total = sum(r["n"] for r in rows)
        return (rows[0]["next"], rows[0]["n"] / total) if total >= GUESS_AFTER else None

    def followed(self, app: str, nxt: str) -> float:
        """Learn that *nxt* came after *app*. Returns surprise 0..1 (0 while it has no idea)."""
        guess = self.guess_next(app)
        with connect(self._db) as c:
            surprise = 0.0
            if guess:
                rows = dict(c.execute("SELECT next, n FROM soma_follow WHERE app=?", (app,)).fetchall())
                p = (rows.get(nxt, 0) + 0.5) / (sum(rows.values()) + 0.5 * (len(rows) + 1))
                surprise = min(1.0, max(0.0, -math.log2(p) / 6))
                c.execute("UPDATE soma_score SET guesses = guesses*0.995 + 1, right = right*0.995 + ?",
                          (1 if guess[0] == nxt else 0,))
            c.execute("INSERT INTO soma_follow VALUES (?,?,1) ON CONFLICT(app, next) DO UPDATE SET n = n + 1", (app, nxt))
        return surprise

    def score(self) -> tuple[int, float]:
        with connect(self._db) as c:
            r = c.execute("SELECT guesses, right FROM soma_score").fetchone()
        return int(r["guesses"]), (r["right"] / r["guesses"] if r["guesses"] else 0.0)

    def presence(self, when: float, here: bool) -> None:
        """Remember whether someone was here in this hour of the week (once a day counts)."""
        d = datetime.fromtimestamp(when)
        slot, day = d.weekday() * 24 + d.hour, d.date().isoformat()
        with connect(self._db) as c:
            r = c.execute("SELECT * FROM soma_presence WHERE slot=?", (slot,)).fetchone()
            if r is None or r["last_day"] != day:
                c.execute("INSERT INTO soma_presence VALUES (?,1,?,?,?) ON CONFLICT(slot) DO UPDATE SET "
                          "days=days*0.9+1, here=here*0.9+excluded.here, last_day=excluded.last_day, seen=excluded.seen",
                          (slot, int(here), day, int(here)))
            elif here and not r["seen"]:
                c.execute("UPDATE soma_presence SET here=here+1, seen=1 WHERE slot=?", (slot,))

    def expects_company(self, when: float) -> float | None:
        """How likely someone is here at this hour, or None if it does not know yet."""
        d = datetime.fromtimestamp(when)
        with connect(self._db) as c:
            r = c.execute("SELECT days, here FROM soma_presence WHERE slot=?", (d.weekday() * 24 + d.hour,)).fetchone()
        return r["here"] / r["days"] if r and r["days"] >= 2.5 else None
