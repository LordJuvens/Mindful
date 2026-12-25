"""
derived.py: what Mindful itself made of memories, when some are erased for good.

The memories are in MIND's database (erasure.py). Texts that can repeat them are in
Mindful's own. void_within() is part of the transaction in which an erasure is written
down. So either both happened or neither, and doing it again or finishing it later
voids nothing more. preview() tells the owner before, with the same questions.

    its description of itself    every part that it wrote itself starts over
                                 (self_model.resting_on)
    the log of that description  all words go
    its body's diary             what has the words of the correction goes, and all
                                 dreams with it, because they are made of the diary
    what its body has at hand    goes (Being.forget)
    what it is curious about     goes, all of it (curiosity.py; it holds no text)
    projects, proposals          stay, and the owner is told how many have the words.
                                 The first are the owner's own, the second are files
                                 written from numbers, without any memory

Not covered: other words for the same thing, and copies outside these databases.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from mindful.core.bounded import PROPOSALS
from mindful.memory.corrections import telling_words
from mindful.memory.erasure import Unseen

LONGEST_FILE = 65536


def _asks(c: sqlite3.Connection, correction_id: int | None):
    """text -> whether it has all telling words of this correction. Asks the database
    itself: Corrections has a lock of its own that may not be taken in a transaction."""
    row = None if correction_id is None else c.execute("SELECT wrong FROM memory_corrections WHERE id=?", (correction_id,)).fetchone()
    words = telling_words(row[0]) if row else frozenset()
    return lambda text: len(words) >= 2 and words <= telling_words(text)


def _there(c: sqlite3.Connection, table: str) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _diary(c: sqlite3.Connection, about) -> tuple:
    """(the entries that go, whether the last dream goes, which is in every prompt for
    a day). Dreams are made of the other entries, in other words. So when one of those
    goes, all dreams go. Reads the whole diary, once; bounded.py limits it."""
    entries, dreams = [], []
    for number, text, kind in c.execute("SELECT id, text, kind FROM soma_life") if _there(c, "soma_life") else ():
        if about(text or ""):
            entries.append(number)
        elif kind == "dream":
            dreams.append(number)
    if entries:
        entries += dreams
    row = c.execute("SELECT value FROM soma_meta WHERE key='dream'").fetchone() if _there(c, "soma_meta") else None
    try:
        dream = json.loads(row[0]) if row else None
        return entries, dream is not None and (bool(entries) or about(str(dream["text"])))
    except (ValueError, TypeError, KeyError):
        return entries, True        # nobody can read it, so it can go


def void_within(c: sqlite3.Connection, stamps: dict, correction_id: int | None, agreed=None) -> None:
    """stamps: {memory: when it was stored}. agreed: the parts of its description that
    the owner was told about. Raises Unseen when it would be more by now; then
    nothing at all is erased."""
    from mindful.companion import self_model
    from mindful.memory import curiosity
    from mindful.soma import being
    curiosity.forget_within(c)
    about = _asks(c, correction_id)
    parts = self_model.resting_on(c, bool(stamps), about)
    if agreed is not None and not set(parts) <= set(agreed):
        raise Unseen
    self_model.forget_words_within(c)
    self_model.start_over_within(c, parts)
    entries, dreamt = _diary(c, about)
    for i in entries:
        c.execute("DELETE FROM soma_life WHERE id=?", (i,))
    if dreamt:
        c.execute("DELETE FROM soma_meta WHERE key='dream'")
    # Before the commit, see Life.keep_dream(). If this is taken back, it only forgot
    # a few moments that it had at hand.
    if (body := being.get()) is not None:
        body.forget()


def _proposals(c: sqlite3.Connection, about) -> int:
    from mindful.core.config import PROPOSALS_DIR
    if not _there(c, "proposals"):
        return 0
    found = 0
    for title, filename in c.execute("SELECT title, filename FROM proposals ORDER BY id DESC LIMIT ?", (PROPOSALS,)).fetchall():
        text, path = title or "", Path(PROPOSALS_DIR) / Path(filename or "").name
        if filename and path.is_file():
            with path.open(encoding="utf-8", errors="replace") as f:
                text += "\n" + f.read(LONGEST_FILE)
        found += about(text)
    return found


def preview(db_path: str, stamps: dict, correction_id: int | None) -> dict:
    """Changes nothing. None stands for: it can't be told."""
    from mindful.companion import planning, self_model

    def diary(c, about):
        entries, dreamt = _diary(c, about)
        return len(entries) + dreamt

    def ask(question):
        try:
            with closing(sqlite3.connect(db_path, timeout=5)) as c:
                c.row_factory = sqlite3.Row
                return question(c, _asks(c, correction_id))
        except (sqlite3.Error, OSError, ValueError, TypeError, LookupError):
            return None

    return {"description": ask(lambda c, about: self_model.resting_on(c, bool(stamps), about)),
            "diary": ask(diary),
            "projects": ask(lambda c, about: 0 if correction_id is None else planning.mentions(c, about)),
            "proposals": ask(_proposals)}
