"""
planning.py: two things the owner plans together with the companion.

The pretend nest. Four pretend folders and a pretend house on a grid of 12 by 6, as
on the separate try-out page. The companion suggests a plan, the owner decides which
folders stay where they are, looks at other places, and keeps one plan. It is a
drawing: nothing here knows the real desktop, a file or a permission. Only numbers and
names from the lists below are stored.

Projects. A title and a few steps in the owner's own words, ticked off by the owner.
When every step is done or dropped, and a day has passed, they can look back on it.

    - The words are shown to the owner and to nobody else: they are in no prompt,
      no memory and no log. So nothing can be learned or repeated from them.
    - They are only deleted by the owner, for good. Erasing a memory doesn't touch
      them; mentions() lets the owner know that they contain the same words.
    - There is room for MAX_PROJECTS. A full list asks the owner to remove one.

Every change needs the revision the owner was looking at, so that an old window can't
undo a newer decision. Neither of the two decides anything about its growth.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date

# ── The pretend nest ─────────────────────────────────────────────────────────

FOLDERS = {"books": ("Books", 1, 1), "sketches": ("Sketches", 10, 1), "music": ("Music", 1, 4), "stars": ("Stars", 10, 4)}
PLACES = tuple((x, y) for y in (3, 0) for x in (4, 5, 2, 6, 0, 8))      # where a house of 4 by 3 can stand

# ── Projects ─────────────────────────────────────────────────────────────────

MAX_PROJECTS, MIN_STEPS, MAX_STEPS, TITLE, STEP = 12, 2, 6, 60, 80
STATES = ("open", "done", "dropped")
WENT = {"well": "It went well", "mixed": "Partly", "badly": "It didn't work out"}
HELPED = {"small_steps": "Small steps", "early": "Starting early", "breaks": "Taking breaks", "others": "Asking somebody", "nothing": "Nothing special"}

NEST_COLUMNS = ("id", "revision", "place", "pinned")
PROJECT_COLUMNS = ("id", "revision", "made_day", "title", "steps", "went", "helped", "closed_day")
_TABLES = """
CREATE TABLE IF NOT EXISTS nest_plan (
    id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL, place INTEGER NOT NULL, pinned TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL DEFAULT 1, made_day TEXT NOT NULL, title TEXT NOT NULL,
    steps TEXT NOT NULL, went TEXT, helped TEXT, closed_day TEXT);
"""


class Outdated(Exception):
    """Something else is stored by now than what the owner was looking at."""


class NotNow(ValueError):
    """Can't be done. The words are for the owner."""


def _pins(pinned) -> tuple:
    """In a fixed order, each once."""
    pinned = list(pinned)
    if len(pinned) > len(FOLDERS) or not set(pinned) <= set(FOLDERS):
        raise ValueError("unknown folder")
    return tuple(name for name in FOLDERS if name in pinned)


def _slots(place: int) -> list:
    x, y = PLACES[place]
    return [(x, y + 2), (x + 3, y + 2), (x, y + 1), (x + 3, y + 1)]


def _arrange(place: int, pinned: tuple):
    """(steps to walk in all, {folder: where it lies then}), or None when a folder that
    has to stay is in the way."""
    x, y = PLACES[place]
    lies = {name: (fx, fy) for name, (_, fx, fy) in FOLDERS.items()}
    slots = _slots(place)
    if any(x <= lies[n][0] < x + 4 and y <= lies[n][1] < y + 3 and lies[n] not in slots for n in pinned):
        return None
    loose, far = [n for n in FOLDERS if n not in pinned], 0
    for slot in slots:
        if loose and slot not in [lies[n] for n in pinned]:
            def way(name):
                return abs(lies[name][0] - slot[0]) + abs(lies[name][1] - slot[1])
            nearest = min(loose, key=way)
            far += way(nearest)
            loose.remove(nearest)
            lies[nearest] = slot
    return far, lies


def plan(place: int | None, pinned) -> dict:
    """One plan to look at. Without a place: the companion's own suggestion, the one
    with the least walking. Stores nothing. ValueError when it can't be."""
    pinned = _pins(pinned)
    if len(pinned) == len(FOLDERS):
        raise NotNow("Then there is nothing left to move. Let at least one folder go.")
    options = {n: found for n in range(len(PLACES)) if (found := _arrange(n, pinned))}
    if place is None:
        place = min(options, key=lambda n: (options[n][0], n))
    if type(place) is not int or place not in options:
        raise NotNow("A folder that has to stay is in the way there.")
    x, y = PLACES[place]
    lies = options[place][1]
    return {"place": place, "pinned": list(pinned), "house": {"x": x, "y": y}, "places": list(options),
            "tiles": [{"id": n, "label": FOLDERS[n][0], "x": lies[n][0], "y": lies[n][1], "pin": n in pinned} for n in FOLDERS]}


def _clean(text, longest: int, what: str) -> str:
    if type(text) is not str:
        raise NotNow(f"{what} is missing.")
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    if not text:
        raise NotNow(f"{what} is missing.")
    if len(text) > longest:
        raise NotNow(f"{what} can have {longest} characters.")
    return text


class Planning:
    def __init__(self, db_path: str):
        self._db = db_path
        with closing(sqlite3.connect(self._db, timeout=5)) as c:
            c.executescript(_TABLES)

    @contextmanager
    def _write(self):
        with closing(sqlite3.connect(self._db, timeout=5, isolation_level=None)) as c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA secure_delete=ON")        # removed words are overwritten
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise

    @contextmanager
    def _read(self):
        with closing(sqlite3.connect(self._db, timeout=5)) as c:
            c.row_factory = sqlite3.Row
            yield c

    # ── The pretend nest ─────────────────────────────────────────────────────

    @staticmethod
    def _nest(c) -> tuple:
        """(revision, the plan that was kept or None)"""
        row = c.execute("SELECT * FROM nest_plan WHERE id=1").fetchone()
        if row is None:
            return 0, None
        try:
            return row["revision"], plan(row["place"], json.loads(row["pinned"]))
        except (ValueError, TypeError):
            return row["revision"], None                # can't be right, so there is no plan; the next one replaces it

    def nest(self) -> dict:
        with self._read() as c:
            revision, kept = self._nest(c)
        return {"revision": revision, "kept": kept is not None, "plan": kept or plan(None, ())}

    def keep_nest(self, place: int, pinned, revision: int) -> bool:
        """Whether this is another plan than the one that was kept."""
        new = plan(place, pinned)
        with self._write() as c:
            now, kept = self._nest(c)
            if now != revision:
                raise Outdated
            if kept == new:
                return False
            c.execute("INSERT OR REPLACE INTO nest_plan (id, revision, place, pinned) VALUES (1,?,?,?)",
                      (now + 1, new["place"], json.dumps(new["pinned"])))
        return True

    # ── Projects ─────────────────────────────────────────────────────────────

    @staticmethod
    def _steps(row) -> list:
        """None at all when they can't be right. Such a project can only be removed."""
        try:
            steps = [{"text": s["text"], "state": s["state"]} for s in json.loads(row["steps"])]
        except (ValueError, TypeError, KeyError):
            return []
        return steps if all(type(s["text"]) is str and s["state"] in STATES for s in steps) else []

    @staticmethod
    def _waits_for(row, steps: list, today: date) -> str:
        """What looking back still waits for: "steps", "tomorrow", or "" when it can
        be done. "reviewed" afterwards."""
        if row["closed_day"]:
            return "reviewed"
        if not steps or any(s["state"] == "open" for s in steps):
            return "steps"
        # A day in between, so that something can really have been done.
        return "" if row["made_day"] < today.isoformat() else "tomorrow"

    def projects(self, today: date) -> dict:
        with self._read() as c:
            rows = c.execute("SELECT * FROM projects ORDER BY closed_day IS NOT NULL, id DESC").fetchall()
        found = []
        for row in rows:
            steps = self._steps(row)
            found.append({"id": row["id"], "revision": row["revision"], "title": row["title"], "steps": steps,
                          "waits_for": self._waits_for(row, steps, today),
                          "went": WENT.get(row["went"]), "helped": HELPED.get(row["helped"])})
        return {"projects": found, "room": max(0, MAX_PROJECTS - len(found)), "back": self._looking_back(rows),
                "went": WENT, "helped": HELPED, "limits": {"title": TITLE, "step": STEP, "steps": MAX_STEPS, "fewest": MIN_STEPS}}

    @staticmethod
    def _looking_back(rows: list) -> str:
        """One sentence counted from the owner's own answers. No model, no guess: only
        what was chosen at least twice, and more often than anything else."""
        said = [r["helped"] for r in rows if r["closed_day"] and r["helped"] in HELPED and r["helped"] != "nothing"]
        often = sorted(((said.count(h), h) for h in set(said)), reverse=True)
        if not often or often[0][0] < 2 or len(often) > 1 and often[1][0] == often[0][0]:
            return ""
        done = sum(1 for r in rows if r["closed_day"])
        return f"{HELPED[often[0][1]]}: that is what you said helped in {often[0][0]} of the {done} projects you looked back on."

    def add(self, title: str, steps: list, today: date) -> int:
        title = _clean(title, TITLE, "The title")
        if type(steps) is not list or not MIN_STEPS <= len(steps) <= MAX_STEPS:
            raise NotNow(f"A project has {MIN_STEPS} to {MAX_STEPS} steps.")
        steps = [{"text": _clean(s, STEP, "A step"), "state": "open"} for s in steps]
        with self._write() as c:
            if c.execute("SELECT COUNT(*) FROM projects").fetchone()[0] >= MAX_PROJECTS:
                raise NotNow(f"There is room for {MAX_PROJECTS} projects. Please remove one first.")
            return c.execute("INSERT INTO projects (made_day, title, steps) VALUES (?,?,?)",
                             (today.isoformat(), title, json.dumps(steps))).lastrowid

    def _open(self, c, number: int, revision: int):
        row = c.execute("SELECT * FROM projects WHERE id=?", (number,)).fetchone()
        if row is None or row["revision"] != revision or row["closed_day"]:
            raise Outdated
        return row, self._steps(row)

    def tick(self, number: int, revision: int, step: int, state: str) -> None:
        if state not in STATES or type(step) is not int or step < 0:
            raise ValueError("unknown step or state")
        with self._write() as c:
            _, steps = self._open(c, number, revision)
            if step >= len(steps):
                raise ValueError("unknown step or state")
            steps[step]["state"] = state
            c.execute("UPDATE projects SET steps=?, revision=revision+1 WHERE id=?", (json.dumps(steps), number))

    def look_back(self, number: int, revision: int, went: str, helped: str, today: date) -> None:
        """Once per project. After this only removing it is possible."""
        if went not in WENT or helped not in HELPED:
            raise ValueError("unknown answer")
        with self._write() as c:
            row, steps = self._open(c, number, revision)
            waits_for = self._waits_for(row, steps, today)
            if waits_for:
                raise NotNow("Every step has to be done or dropped first." if waits_for == "steps" else "You can look back on it from tomorrow.")
            c.execute("UPDATE projects SET went=?, helped=?, closed_day=?, revision=revision+1 WHERE id=?",
                      (went, helped, today.isoformat(), number))

    def remove(self, number: int) -> bool:
        with self._write() as c:
            gone = c.execute("DELETE FROM projects WHERE id=?", (number,)).rowcount
        if gone:
            with closing(sqlite3.connect(self._db, timeout=5)) as c:
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")    # nor may they stay in a log, if there is one
        return bool(gone)


_instance: Planning | None = None


def get() -> Planning:
    """On the same database as the corrections. Makes its tables at first use."""
    global _instance
    from mindful.memory import corrections
    path = corrections.get()._db
    if _instance is None or _instance._db != path:
        _instance = Planning(path)
    return _instance


def mentions(c: sqlite3.Connection, about) -> int:
    """Count matches in the caller's erasure preview connection; never return text."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'").fetchone():
        return 0
    rows = c.execute("SELECT title, steps FROM projects").fetchall()
    return sum(about(" ".join([title, *(s["text"] for s in json.loads(steps))])) for title, steps in rows)
