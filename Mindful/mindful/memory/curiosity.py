"""
curiosity.py: which of the things the owner said it wants to ask about. See
docs/curiosity.md.

Off, unless MINDFUL_ADAPTIVE_CURIOSITY=1, and never when the owner took back the "talk"
permission. No model is involved in the choice. What the owner said counts once it is
really stored, with a real answer, and MIND gave a receipt for both:

    something new             becomes a cue, with much interest
    almost the same again     that cue gets less interesting (habituation)
    new, but related          the older cue gets interesting again
    time                      interest fades

A cue is the number and time of a memory, and a few numbers between 0 and 1. No text,
title, path, hash or vector is stored. At most MAX_CUES of them in one row, one row about
when it last asked and the newest memory it learned from, and one with what the owner
found worth asking, only when there is any. All are in learning_state, the table of
preferences.py, which a fresh start knows and empties.

Only a new memory can lead to a question, and only once. Being refused (a game, nobody
there, asked not long ago) uses that chance up: the memory may still be learned from
later, but doesn't ask by itself. So nothing piles up and nothing is tried again.

Everything here belongs to one Permit. A correction, an erasure or a change of the
permission makes another one, and what belongs to the old one is void.

What the owner answers or ignores is no evidence of anything. Only the two buttons under
one exact question change `progress`: how much the owner found asking about this cue worth
it, not whether anything was learned. It can only put a cue that may be asked about anyway
a little before another one. A question gets a handle for that, in memory only, which works
once, after the window was given the question, and for HANDLE_LIFE at most. It is used up
before anything is read, so a failure loses the rating and never counts it twice.

Lock order: Corrections.changing, then this module's lock or transaction. Never read
MIND's database or call the model while holding any of them.
"""

from __future__ import annotations

import json
import math
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass, replace
from datetime import datetime
from typing import Callable, NamedTuple, Optional

from mindful.core import config
from mindful.memory.corrections import telling_words
from mindful.memory.owner_updates import _TAG

DAY = 86400
MAX_CUES = 24
MAX_PENDING = 8                     # new memories that wait to be looked at
MAX_LOOKUPS = 32                    # memories read at once, MINDBridge.MOST_ANCHORS
RECENT_RESERVE = 4                  # leave space for newer owner evidence
MAX_WORDS = 64
LEAST_WORDS = 2                     # "ok, thanks" is nothing to wonder about
REPEAT, RELATED = 0.7, 0.2          # share of the words that two texts have in common
HABITUATE, RENEW, ASKED = 0.5, 0.5, 0.9
HALF_LIFE = 7 * DAY
THRESHOLD = 0.35
COOLDOWN, PER_DAY = 1800, 2         # the owner can only make it ask less than this
FRESH = 600                         # seconds in which a new memory may lead to a question
SAVING = 300                        # a memory can't be older than this when it is reported
WORTH, NOT_WORTH = 0.3, 0.5         # a step toward 1, and what is left of it
LEAST_PROGRESS = 0.01               # less is nothing
BONUS = 0.10                        # the most that progress adds, and only between cues over THRESHOLD
MAX_HANDLES, HANDLE_LIFE = 2, 1800


class Permit(NamedTuple):
    """What it may go by. Another one after every change of either."""
    revision: int                   # Corrections.revision
    consent: int                    # the version of the "talk" permission, 0 when never asked


@dataclass(frozen=True)
class Cue:
    memory_id: int
    stamp: str                      # when that memory was stored
    novelty: float
    exposure: float                 # how used it is to this
    progress: float                 # what the owner found it worth; kept in the row FEEDBACK
    at: float                       # the newest evidence for it
    asked: float                    # 0: never


@dataclass(frozen=True)
class State:
    store: str = ""                 # MindStore.identity()
    seen: float = 0.0               # the time of the newest memory it learned from: nothing counts twice
    clock: float = 0.0              # the latest time this was used
    last: float = 0.0               # the last two times it asked
    before: float = 0.0
    memory_id: int = 0              # the newest memory it learned from, and when that was stored
    stamp: str = ""


@dataclass(frozen=True)
class Noted:
    """Something the owner said that waits to be looked at. Only in memory."""
    order: int
    store: str
    memory_id: int
    stamp: str
    at: float                       # when it was reported


@dataclass(frozen=True)
class Look:
    """One chance to ask, from take(). Goes for what was noted up to this one."""
    order: int
    permit: Permit


@dataclass(frozen=True)
class Choice:
    """Only in memory: this one does have the text."""
    memory_id: int
    stamp: str
    store: str
    permit: Permit
    content: str
    why: str
    reserved_at: float
    prior_last: float
    prior_before: float


@dataclass(frozen=True)
class Handle:
    """Which question a rating is about. Only in memory, and without its own secret."""
    memory_id: int
    stamp: str
    store: str
    permit: Permit
    reserved_at: float
    asked: float                    # Cue.asked of exactly this question
    issued: float
    born: float                     # the same on a clock that can't be set back
    offered: bool = False           # the window was given the question


CUES, STATE = "curiosity_cues", "curiosity_state"       # the rows
FEEDBACK, FORMAT = "curiosity_feedback_v1", "curiosity-feedback-1"


# ── The policy: only numbers in, only numbers out ────────────────────────────

def words(text: str) -> frozenset:
    return frozenset(sorted(telling_words(_TAG.sub("", text or "")))[:MAX_WORDS])


def alike(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _toward_one(value: float, step: float) -> float:
    return 1 - (1 - value) * (1 - step)


def _fading(cue: Cue, now: float) -> float:
    return 0.5 ** (max(0.0, now - cue.at) / HALF_LIFE)


def interest(cue: Cue, now: float) -> float:
    return min(1.0, cue.novelty * _fading(cue, now)) * (1 - cue.exposure)


def rank(cue: Cue, now: float) -> float:
    """Only for the order of cues that are interesting enough by themselves."""
    return interest(cue, now) + BONUS * cue.progress * _fading(cue, now) * (1 - cue.exposure)


def rated(progress: float, useful: bool) -> float:
    if useful:
        return min(1.0, _toward_one(progress, WORTH))
    left = progress * NOT_WORTH
    return left if left >= LEAST_PROGRESS else 0.0


def learn(cues: dict, known: dict, memory_id: int, stamp: str, at: float, said: frozenset) -> tuple[dict, bool]:
    """(the cues after this memory, whether it was something new). known: number ->
    words, for every cue."""
    likeness = {i: alike(known[i], said) for i in cues}
    closest = max(likeness, key=lambda i: (likeness[i], -i), default=None)
    if closest is not None and likeness[closest] >= REPEAT:
        old = cues[closest]
        return {**cues, closest: replace(old, exposure=_toward_one(old.exposure, HABITUATE))}, False
    new = 1 - (likeness[closest] if closest is not None else 0.0)
    after = {i: replace(c, novelty=_toward_one(c.novelty, RENEW * new), exposure=c.exposure * (1 - RENEW), at=max(c.at, at))
             if likeness[i] >= RELATED else c for i, c in cues.items()}
    after[memory_id] = Cue(memory_id, stamp, new, 0.0, 0.0, at, 0.0)
    if len(after) > MAX_CUES:
        del after[min(after, key=lambda i: (interest(after[i], at), after[i].at, i))]
    return after, True


def best(cues: dict, now: float) -> Optional[Cue]:
    enough = [c for c in cues.values() if interest(c, now) >= THRESHOLD]
    return max(enough, key=lambda c: (rank(c, now), c.at, c.memory_id), default=None)


def _time(stamp) -> Optional[float]:
    """None for what is no time with a zone, so it can't be told what is newer."""
    try:
        when = datetime.fromisoformat(stamp)
        value = when.timestamp() if when.tzinfo else None
        return value if value is not None and math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _both_stored(receipts) -> Optional[tuple]:
    """(database, number, time stored) of what the owner said, when these are the
    receipts of that and of the answer to it, in this order and from one database."""
    try:
        from mind.memory.store import SaveReceipt
    except ImportError:
        return None                         # standalone MIND without the capability
    if type(receipts) not in (tuple, list) or len(receipts) != 2 or any(type(r) is not SaveReceipt for r in receipts):
        return None
    (store, said, stamp), (other, answer, answered) = receipts
    at, end = _time(stamp), _time(answered)
    whole = (type(store) is str and bool(store) and type(other) is str and store == other
             and type(said) is int and type(answer) is int and 0 < said < answer
             and type(stamp) is str and type(answered) is str and at is not None and end is not None and 0 < at <= end)
    return (store, said, stamp) if whole else None


# ── What is kept ─────────────────────────────────────────────────────────────

def _there(c, table: str) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _kept(c) -> dict:
    if not _there(c, "learning_state"):
        return {}
    return dict(c.execute("SELECT key, value FROM learning_state WHERE key IN (?,?,?)", (CUES, STATE, FEEDBACK)).fetchall())


def _state(kept: dict) -> State:
    """Raises ValueError when it can't be told when it last asked: then it doesn't ask."""
    if STATE not in kept:
        return State()
    try:
        raw = kept[STATE]
        values = json.loads(raw) if type(raw) is str and len(raw) <= 1024 else None
    except (ValueError, TypeError, RecursionError):
        values = None
    if not (type(values) is list and len(values) == 7 and type(values[0]) is str and _numbers(values[1:6])
            and type(values[5]) is int and type(values[6]) is str):
        raise ValueError("it can't be told when it last asked")
    state = State(*values)
    if state.memory_id and (state.memory_id < 0 or _time(state.stamp) != state.seen or not state.store):
        raise ValueError("it can't be told which memory this was about")
    return state


def _only_times(state: State) -> State:
    """Without which memories and which database it was about."""
    return State(clock=state.clock, last=state.last, before=state.before)


def forget_within(c) -> None:
    """All it derived goes, as part of a transaction someone else has open on this same
    database: something was corrected or erased, or the owner changed the permission.
    When it last asked stays, or forgetting would let it ask again at once."""
    kept = _kept(c)
    for key in (CUES, FEEDBACK):
        if key in kept:
            c.execute("DELETE FROM learning_state WHERE key=?", (key,))
    if STATE in kept:
        try:
            _put(c, STATE, astuple(_only_times(_state(kept))))
        except ValueError:
            _put(c, STATE, None)    # remove malformed derived data, preserve fail-closed budget


def _consent(c) -> Optional[int]:
    """The version of the "talk" permission (Preferences.set_consent), 0 when the owner
    was never asked: then the setting decides. None when they took it back, or when it
    can't be told. Only this row counts, not what is known of the owner otherwise."""
    if not _there(c, "learning_consent"):
        return 0
    row = c.execute("SELECT granted, version FROM learning_consent WHERE category='talk'").fetchone()
    if row is None:
        return 0
    return row[1] if row[0] == 1 and type(row[1]) is int else None


def _numbers(values) -> bool:
    try:
        return all(type(n) in (int, float) and math.isfinite(n) and n >= 0 for n in values)
    except (OverflowError, ValueError):
        return False


def _progress(kept: dict, store: str, cues: dict) -> dict:
    """{memory: progress} from the row FEEDBACK, or nothing at all when any part of it is
    not exactly what _put_cues() writes, or is not about these cues in this database."""
    raw = kept.get(FEEDBACK)
    try:
        values = json.loads(raw) if type(raw) is str and len(raw) <= 8192 else None
    except (ValueError, RecursionError):
        values = None
    if not (type(values) is list and len(values) == 3 and values[0] == FORMAT and store and values[1] == store
            and type(values[2]) is list and len(values[2]) <= MAX_CUES):
        return {}
    found = {}
    for item in values[2]:
        if type(item) is not list or len(item) != 3:
            return {}
        memory_id, stamp, progress = item
        if (type(memory_id) is not int or memory_id in found or memory_id not in cues or stamp != cues[memory_id].stamp
                or type(progress) is not float or not 0 < progress <= 1):
            return {}
        found[memory_id] = progress
    return found


def _read(c) -> tuple[State, dict]:
    """See _state(). Cues that can't be read are no cues. The progress in their own row is
    from before there was a way to say so, and not believed: only the row FEEDBACK counts."""
    kept = _kept(c)
    state = _state(kept)
    try:
        raw = kept.get(CUES, "[]")
        values = json.loads(raw) if type(raw) is str and len(raw) <= 24_000 else []
        if type(values) is not list or len(values) > MAX_CUES:
            values = []
        cues = [Cue(*item) for item in values]
        if not all(type(cue.memory_id) is int and cue.memory_id > 0 and type(cue.stamp) is str and _time(cue.stamp) is not None
                   and _numbers(astuple(cue)[2:])
                   and max(cue.novelty, cue.exposure, cue.progress) <= 1 for cue in cues):
            cues = []
        if len({cue.memory_id for cue in cues}) != len(cues):
            cues = []                   # which of the two a score is about can't be told
    except (ValueError, TypeError, KeyError, RecursionError):
        cues = []
    found = {cue.memory_id: cue for cue in cues}
    progress = _progress(kept, state.store, found)
    return state, {i: replace(cue, progress=progress.get(i, 0.0)) for i, cue in found.items()}


def _put(c, key: str, value) -> None:
    c.execute("INSERT OR REPLACE INTO learning_state VALUES (?,?)", (key, json.dumps(value)))


def _put_cues(c, cues: dict, store: str) -> None:
    """Both rows, so progress goes together with its cue. Without any there is no second row."""
    _put(c, CUES, [astuple(replace(cues[i], progress=0.0)) for i in sorted(cues)])
    progress = [(i, cues[i].stamp, cues[i].progress) for i in sorted(cues) if cues[i].progress > 0]
    if progress:
        _put(c, FEEDBACK, (FORMAT, store, progress))
    else:
        c.execute("DELETE FROM learning_state WHERE key=?", (FEEDBACK,))


def _another(state: State, cues: dict, store: str, exist: dict) -> bool:
    """Whether what is kept is not about the database that is there now: it is another
    one, a number belongs to another memory, or the newest memory it learned from is not
    there or not in use. The last is so after an older backup of the same database, and
    what it made of later memories can't be told apart from the rest. exist: see
    MINDBridge.curiosity_anchors()."""
    if not (cues or state.store or state.memory_id):
        return False
    return (state.store != store or any(i not in exist or exist[i][0] != cue.stamp for i, cue in cues.items())
            or bool(state.memory_id) and exist.get(state.memory_id) != (state.stamp, True))


class Curiosity:
    def __init__(self, book, db_path: str, clock: Callable[[], float] = time.time, ticks: Callable[[], float] = time.monotonic):
        """book: Corrections, on the same database as db_path. ticks: only for how old a
        handle is, when the clock is set back."""
        self._book, self._db, self._clock, self._ticks = book, db_path, clock, ticks
        self._lock = threading.Lock()               # for the five below; nothing else is taken while it is held
        self._handles: dict = {}                    # secret -> Handle, the oldest first
        self._pending: deque = deque(maxlen=MAX_PENDING)        # of Noted, all under _permit
        self._permit: Optional[Permit] = None
        self._new = False                           # one of those came in since the last look
        self._order = 0
        self.last = "nothing yet"                   # what the last look led to, for the owner

    @contextmanager
    def _write(self):
        with self._book.changing, closing(sqlite3.connect(self._db, timeout=10)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("CREATE TABLE IF NOT EXISTS learning_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")      # as in preferences.py
            yield c

    def _load(self) -> tuple[State, dict]:
        with closing(sqlite3.connect(self._db, timeout=2)) as c:
            return _read(c)

    def permit(self) -> Optional[Permit]:
        """What holds now, or None when it is off or the owner took it back. Raises when
        that can't be read. Waits for a change that is being carried out."""
        if not on():
            return None
        with self._book.changing, closing(sqlite3.connect(self._db, timeout=2)) as c:
            consent = _consent(c)
            return None if consent is None else Permit(self._book.revision, consent)

    def _drop(self) -> None:
        """Hold _lock."""
        self._pending.clear()
        self._new = False

    # ── Something was said ───────────────────────────────────────────────────

    def note(self, receipts, admitted: Optional[Permit]) -> None:
        """The owner said something, it was answered, and both are stored: the receipts
        MIND gave for them. One small look at the permission, none at a memory, so also
        while Corrections.changing is held."""
        stored = _both_stored(receipts)
        if stored is None:
            return
        try:
            permit = self.permit()
        except sqlite3.Error:
            permit = None
        with self._lock:
            if permit is None or permit != self._permit:
                self._drop()
                self._permit = permit
            if permit is None or admitted != permit or any((n.store, n.memory_id, n.stamp) == stored for n in self._pending):
                return
            store, memory_id, stamp = stored
            if any(n.store != store or n.memory_id >= memory_id for n in self._pending):
                self._drop()                        # MIND's numbers only go up, so its database was replaced
            self._order += 1
            self._pending.append(Noted(self._order, store, memory_id, stamp, self._clock()))
            self._new = True

    def take(self) -> Optional[Look]:
        """The chance to ask that came with something new, or None. That uses it up,
        whatever comes of it. Costs nothing when there was nothing."""
        with self._lock:
            new, self._new = self._new, False
            if not new or not self._pending or self._permit is None:
                return None
            newest, permit = self._pending[-1], self._permit
        if self.permit() != permit:                 # not within _lock, see the lock order
            with self._lock:
                if self._permit == permit:
                    self._drop()
            return None
        return Look(newest.order, permit) if 0 <= self._clock() - newest.at <= FRESH else None

    # ── May it ask ───────────────────────────────────────────────────────────

    def _limits(self) -> tuple[float, int]:
        """(seconds between questions, questions in 24 hours). Settings and the owner
        can only make it quieter."""
        wait, most = max(COOLDOWN, config.CURIOSITY_COOLDOWN), max(0, min(PER_DAY, config.CURIOSITY_PER_DAY))
        with closing(sqlite3.connect(self._db, timeout=2)) as c:
            known = _there(c, "preferences")        # don't make those tables only to look
        if known:
            from mindful.memory import preferences
            if preferences.get().choose("speaking_up").value == "less":
                wait, most = wait * 2, min(most, 1)
        return wait, most

    def _waits(self, state: State, now: float) -> str:
        if not math.isfinite(now) or now <= 0 or now < max(state.clock, state.last, state.before):
            return "the clock was set back"
        wait, most = self._limits()
        if most <= 0:
            return "it may not ask"
        if (state.last and now - state.last < wait) or ((state.last, state.before)[most - 1] and now - (state.last, state.before)[most - 1] < DAY):
            return "it asked not long ago"
        return ""

    def waits(self) -> str:
        """Why it may not ask now, or "". Before any memory is read."""
        with closing(sqlite3.connect(self._db, timeout=2)) as c:
            consent, (state, _) = _consent(c), _read(c)
        why = "the owner took it back" if consent is None else self._waits(state, self._clock())
        self.last = why or "it was no good moment"          # until choose() says otherwise
        return why

    # ── Choosing ─────────────────────────────────────────────────────────────

    def choose(self, bridge, look: Look) -> Optional[Choice]:
        """Learn from what was noted up to this look, and choose what to ask about, or
        None. What was noted since keeps its own chance. Reads memories once, by number,
        MAX_LOOKUPS of them at most.

        A choice counts as a question from here on, also when the model then fails.
        Otherwise a failure would be tried again and again."""
        self.last = "nothing to ask"
        now, pending = self._clock(), []
        with self._lock:
            while self._pending and self._pending[0].order <= look.order:
                pending.append(self._pending.popleft())
            if self._permit != look.permit:
                pending = []
        if not pending or self.permit() != look.permit:
            return None
        before = state, cues = self._load()
        if self._waits(state, now):
            return None
        known_ids = [*cues, *({state.memory_id} - {0, *cues})]
        room = max(0, MAX_LOOKUPS - len(known_ids) - RECENT_RESERVE)
        pending = pending[-room:] if room else []
        if not pending:
            return None
        store, exist, rows = bridge.curiosity_anchors([*known_ids, *(n.memory_id for n in pending if n.memory_id not in known_ids)])
        if not store:
            self.last = "its memory can't be used now"
            return None
        if _another(state, cues, store, exist) or any(n.store != store or n.memory_id not in exist or exist[n.memory_id][0] != n.stamp for n in pending):
            self.last = "its memory was replaced, so it starts over"
            self._save(look.permit, before, replace(_only_times(state), store=store, clock=now), {})
            with self._lock:
                if self._permit == look.permit:
                    self._drop()
            return None

        found = {r["id"]: r for r in rows}
        cues = {i: c for i, c in cues.items() if i in found}
        known = {i: words(found[i]["content"]) for i in cues}
        new, after = False, replace(state, store=store, clock=now)
        for n in pending:                                   # in the order in which they were stored
            row, at = found.get(n.memory_id), _time(n.stamp)
            if row is None or n.memory_id in cues or not after.seen < at <= now + 5 or not -SAVING <= at - n.at <= 5:
                continue
            said = words(row["content"])
            if len(said) < LEAST_WORDS:
                continue
            cues, was_new = learn(cues, known, n.memory_id, n.stamp, at, said)
            known[n.memory_id] = said
            after = replace(after, seen=at, memory_id=n.memory_id, stamp=n.stamp)
            new = was_new and n is pending[-1]              # what waited longer doesn't ask by itself
        askable = {i: cue for i, cue in cues.items() if found[i].get("askable") is True}
        picked = best(askable, now) if new and not self._waits(state, now) else None
        if picked is not None:
            after = replace(after, last=now, before=state.last)
        if not self._save(look.permit, before, after, cues) or picked is None:
            return None
        self.last = "it chose something"
        why = "something new" if picked.memory_id == pending[-1].memory_id else "something from before"
        return Choice(picked.memory_id, picked.stamp, store, look.permit, found[picked.memory_id]["content"], why,
                      now, state.last, state.before)

    def _save(self, permit: Permit, before: tuple, state: State, cues: dict, holds: Callable[[], bool] = lambda: True) -> bool:
        """All of it, or nothing when the owner or another Mindful changed something, or
        when holds() says no at the last moment."""
        with self._book.changing:
            if self.permit() != permit:
                return False
            with self._write() as c:
                if _consent(c) != permit.consent or _read(c) != before or not holds():
                    return False
                _put_cues(c, cues, state.store)
                _put(c, STATE, astuple(state))
            return True

    # ── Asking ───────────────────────────────────────────────────────────────

    def _reservation_valid(self, choice: Choice, state: State, cues: dict) -> bool:
        cue = cues.get(choice.memory_id)
        now = self._clock()
        if (state.store != choice.store or state.last != choice.reserved_at or state.before != choice.prior_last
                or cue is None or cue.stamp != choice.stamp or not math.isfinite(now) or now < choice.reserved_at):
            return False
        wait, most = self._limits()       # current owner choice, against the rate before the reservation
        earlier = choice.prior_last if most == 1 else choice.prior_before
        return (most > 0 and (not choice.prior_last or choice.reserved_at - choice.prior_last >= wait)
                and (not earlier or choice.reserved_at - earlier >= DAY))

    def still(self, choice: Choice, bridge) -> bool:
        """Recheck permission, reservation and visible current anchor before sending and after."""
        if self.permit() != choice.permit:
            return False
        before = state, cues = self._load()
        if not self._reservation_valid(choice, state, cues):
            return False
        store, exist, rows = bridge.curiosity_anchors([*cues, *({state.memory_id} - {0, *cues})])
        if not store or _another(state, cues, store, exist):
            if store:
                self._save(choice.permit, before, replace(_only_times(state), store=store, clock=self._clock()), {})
                with self._lock:
                    if self._permit == choice.permit:
                        self._drop()
            return False
        there = any((r["id"], r["created_at"], r["content"]) == (choice.memory_id, choice.stamp, choice.content)
                    and r.get("askable") is True for r in rows)
        return there and store == choice.store and self.permit() == choice.permit and self._reservation_valid(choice, *self._load())

    def ask(self, choice: Choice, say: Callable[[], None], event: Optional[dict] = None) -> bool:
        """say() puts the question where the owner will see it, only when nothing
        changed since, and once for each choice. In one step with noting it, so it has to
        be quick. event: what say() sends, to give it a handle for a rating."""
        with self._book.changing:
            if self.permit() != choice.permit:
                return False
            if not self._reservation_valid(choice, *self._load()):
                return False
            with self._write() as c:
                state, cues = _read(c)
                cue = cues.get(choice.memory_id)
                if (_consent(c) != choice.permit.consent or state.store != choice.store or state.last != choice.reserved_at
                        or cue is None or cue.stamp != choice.stamp or cue.asked >= choice.reserved_at):
                    return False                            # it was taken back, forgotten or asked meanwhile
                asked = self._clock()
                cues[cue.memory_id] = replace(cue, exposure=_toward_one(cue.exposure, ASKED), asked=asked)
                _put_cues(c, cues, state.store)
            if event is not None:
                self._issue(choice, asked, event)
            say()
        self.last = "it asked"
        return True

    # ── What the owner found of it ───────────────────────────────────────────

    def _fresh(self, handle: Handle) -> bool:
        return 0 <= self._clock() - handle.issued < HANDLE_LIFE and 0 <= self._ticks() - handle.born < HANDLE_LIFE

    def _issue(self, choice: Choice, asked: float, event: dict) -> None:
        """Without a handle the question is asked all the same, but can't be rated."""
        try:
            secret = secrets.token_urlsafe(24)
        except Exception as e:
            print(f"[curiosity] This question can't be rated: {type(e).__name__}")
            return
        handle = Handle(choice.memory_id, choice.stamp, choice.store, choice.permit, choice.reserved_at, asked,
                        self._clock(), self._ticks())
        with self._lock:
            kept = [(s, h) for s, h in self._handles.items() if h.permit == choice.permit and self._fresh(h)]
            self._handles = dict([*kept[-(MAX_HANDLES - 1):], (secret, handle)])
        event["_feedback"] = secret

    def offer(self, secret: str) -> bool:
        """The window gets this question now, so from here on it can be rated. Runs on the
        server's event loop: no database, and no waiting for a change. Every change makes
        another revision; rate() looks at the permission itself."""
        with self._lock:
            handle = self._handles.get(secret)
            if handle is None or handle.offered:
                return False
            if not on() or handle.permit.revision != self._book.revision or not self._fresh(handle):
                del self._handles[secret]
                return False
            self._handles[secret] = replace(handle, offered=True)
            return True

    def rate(self, secret: str, useful: bool, bridge) -> bool:
        """The owner says whether this question was worth asking. False when it can't be
        rated (any more). Whatever comes of it, the handle is used up first, so of several
        windows one can win at most."""
        with self._lock:
            handle = self._handles.get(secret)
            if handle is None or not handle.offered:
                return False
            del self._handles[secret]
        if bridge is None or not self._fresh(handle) or self.permit() != handle.permit:
            return False
        before = state, cues = self._load()
        cue = cues.get(handle.memory_id)
        if (state.store != handle.store or handle.reserved_at not in (state.last, state.before)
                or cue is None or cue.stamp != handle.stamp or cue.asked != handle.asked):
            return False
        store, exist, rows = bridge.curiosity_anchors([*cues, *({state.memory_id} - {0, *cues})])
        if not store or _another(state, cues, store, exist):
            return False                                # the next look starts over
        if not any((r["id"], r["created_at"]) == (cue.memory_id, cue.stamp) and r.get("askable") is True for r in rows):
            return False
        after = {**cues, cue.memory_id: replace(cue, progress=rated(cue.progress, useful))}
        return self._save(handle.permit, before, state, after, lambda: self._fresh(handle))

    # ── For the owner to look at ─────────────────────────────────────────────

    def overview(self, bridge=None) -> dict:
        """What it is curious about now, as numbers of memories. Changes nothing. No cues
        when it is off or taken back, or when it can't be told that they are about the
        database that is there now, also if they could not be cleared yet."""
        permit = self.permit()
        state, cues = self._load()
        if permit is None or bridge is None:
            cues = {}
        elif cues:
            store, exist, rows = bridge.curiosity_anchors([*cues, *({state.memory_id} - {0, *cues})])
            if not store or _another(state, cues, store, exist) or self.permit() != permit:
                cues = {}
            cues = {r["id"]: cues[r["id"]] for r in rows if r["id"] in cues}
        now = self._clock()
        wait, most = self._limits()
        ranked = sorted(cues.values(), key=lambda cue: (-interest(cue, now), cue.memory_id))
        return {"on": permit is not None, "last": self.last, "seconds_between": wait, "per_day": most,
                "asked_last_day": sum(bool(t) and now - t < DAY for t in (state.last, state.before)),
                "cues": [{"memory_id": cue.memory_id, "interest": round(interest(cue, now), 2), "novelty": round(cue.novelty, 2),
                          "used_to_it": round(cue.exposure, 2), "asked": bool(cue.asked),
                          "worth_asking": round(cue.progress, 2)} for cue in ranked]}


# ── For the rest of Mindful ──────────────────────────────────────────────────

_instance: Optional[Curiosity] = None


def on() -> bool:
    return config.ADAPTIVE_CURIOSITY


def get() -> Curiosity:
    """On the same database as the corrections. Writes nothing before it first learns."""
    global _instance
    from mindful.memory import corrections
    book, found = corrections.get(), _instance
    if found is None or found._book is not book:
        found = _instance = Curiosity(book, book._db)
    return found


def note(receipts, admitted: Optional[Permit] = None) -> None:
    """Give it the receipts and permission captured for this exact stored exchange."""
    if on() and admitted is not None:
        get().note(receipts, admitted)


def offer(secret: str) -> bool:
    """See Curiosity.offer(). Makes nothing: without an instance nothing was asked."""
    return _instance is not None and _instance.offer(secret)


def rate(secret: str, useful: bool, bridge) -> bool:
    return on() and _instance is not None and _instance.rate(secret, useful, bridge)


def tidy() -> None:
    """Off means that nothing it derived stays. From MINDBridge.recover(), so when
    Mindful starts. One small look when there is nothing to forget."""
    if on():
        return
    from mindful.memory import corrections
    book = corrections.get()
    with closing(sqlite3.connect(book._db, timeout=2)) as c:
        kept = _kept(c)
    try:
        if CUES not in kept and FEEDBACK not in kept and (state := _state(kept)) == _only_times(state):
            return
    except ValueError:
        return                      # and there are no cues
    with book.changing, closing(sqlite3.connect(book._db, timeout=10)) as c, c:
        forget_within(c)
