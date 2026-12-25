"""
preferences.py: what the companion may conclude about how its owner likes things.

ONLY PARTLY CONNECTED: the owner can state how it should talk (say(), STYLE), and
the chat follows that. Nothing is observed, learned or asked. Before that starts,
erasing has to reach this too; see "Learned preferences" in docs/architecture.md.

No model is involved. Everything follows from counting and from what the owner said:

    3 different days within 14 days     provisional: may colour how it talks
    5 different days within 30 days     the owner may be asked about it
    "yes", or said by the owner         holds until changed, revoked or run out
    30 days without a new observation   a provisional preference is gone

Subjects, values and contexts come from the fixed lists below. So no sentence,
name or sensitive fact can end up here, and nothing in here can stand for a
permission. The companion's own thoughts, summaries and beliefs are no evidence.

Provisional preferences are not stored but worked out from the evidence each
time. When evidence goes, whatever rested on it goes with it.

A context is a set of conditions. {play, night} is more specific than {play},
because it contains it. {play} and {night} are not comparable: neither is more
specific, however many conditions they have.

Lock order: mind_calls.no_reflection(), then Corrections.changing, then this
module's transaction. Never call the model while holding any of them.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import date

from mindful.core.config import DB_PATH

DAY = 86400
PROVISIONAL_DAYS, PROVISIONAL_WINDOW = 3, 14
ASK_DAYS, ASK_WINDOW = 5, 30
FRESH_DAYS = 30              # a provisional preference needs an observation this recent
AGREEMENT = 0.75             # share of the recent activities that must point the same way
KEEP_DAYS = 90               # older evidence no longer counts and is deleted
LATE_DAYS = 30               # an observation that arrives later than this is refused
REFUSED_DAYS = 90            # after "no"
UNANSWERED_DAYS = 14         # before the same question may come back
QUESTION_DAYS = 7            # how long a question can be answered, from when it was shown
QUESTIONS_PER_DAY, QUESTIONS_PER_WEEK = 1, 2

ANSWERS = ("yes", "no", "sometimes", "never")       # Yes / No / Only sometimes / Don't ask again

# USER_STATED is MIND's label for the owner's own words. PC_SIGNAL is a measured
# fact, not a model's description of the screen (VISUAL_OBSERVATION).
EVIDENCE_SOURCES = frozenset({"USER_STATED", "OWNER_ACTION", "PC_SIGNAL"})


@dataclass(frozen=True)
class Subject:
    category: str                             # what the owner consents to
    values: dict                              # value -> how to say it; the first one is the default
    needs_yes: frozenset = frozenset()        # values that never apply before the owner agreed

    @property
    def default(self) -> str:
        return next(iter(self.values))


SUBJECTS = {
    "reply_length": Subject("talk", {"normal": "replies of normal length", "short": "short replies", "detailed": "detailed replies"}),
    "tone": Subject("talk", {"warm": "a warm tone", "playful": "a playful tone", "plain": "a plain, matter-of-fact tone"}),
    # Speaking up more, or at other times, is more than a way of talking.
    "speaking_up": Subject("talk", {"normal": "me speaking up now and then", "less": "me speaking up less", "more": "me speaking up more"},
                           frozenset({"more"})),
    "good_moment": Subject("routine", {"any": "talking at any time", "morning": "talking in the morning", "afternoon": "talking in the afternoon",
                                       "evening": "talking in the evening", "night": "talking at night"},
                           frozenset({"morning", "afternoon", "evening", "night"})),
}
CATEGORIES = frozenset(s.category for s in SUBJECTS.values())
CONTEXTS = {
    "activity": {"work": "while you work", "play": "while you play", "idle": "while the computer is idle"},
    "daypart": {"morning": "in the morning", "afternoon": "in the afternoon", "evening": "in the evening", "night": "at night"},
}


@dataclass(frozen=True)
class Ticket:
    """Taken before looking at anything; an observation is only accepted with it.
    A correction, a withdrawn consent, a clearing or a fresh start in between
    voids it. For use within one run of Mindful: don't store it."""
    category: str
    revision: int
    generation: str
    consent: int
    taken: float


@dataclass(frozen=True)
class Choice:
    """What to go by, and why: temporary, correction, stated, accepted,
    provisional, default, or conflict (the default, because two equally strong
    ones contradict each other here)."""
    subject: str
    value: str
    why: str
    row: int | None = None
    context: str = ""


@dataclass(frozen=True)
class Learned:
    subject: str
    value: str
    context: str
    first_day: int
    last_day: int
    observations: int         # activities, not events
    days: int
    recent_days: int
    recent_since: int
    confidence: float
    may_ask: bool
    evidence: tuple = field(default=(), compare=False)


@dataclass(frozen=True)
class Moment:
    """Whether a question fits now. Unless told otherwise, it doesn't."""
    in_conversation: bool = False
    gaming: bool = False
    focused: bool = False
    asleep: bool = False
    quiet_hours: bool = False

    @property
    def suits(self) -> bool:
        return self.in_conversation and not (self.gaming or self.focused or self.asleep or self.quiet_hours)


@dataclass(frozen=True)
class Question:
    subject: str
    value: str
    context: str
    text: str
    id: int | None = None               # only a delivered question has these two
    until: float | None = None          # take it away then; that is not a "no"
    answers: tuple = ANSWERS


@dataclass(frozen=True)
class _Claim:
    """One statement within one level: it is this, and/or it is not that."""
    where: frozenset
    order: int
    choice: Choice
    value: str | None
    not_value: str | None = None

    def beats(self, other: "_Claim") -> bool:
        return self.where > other.where or (self.where == other.where and self.order > other.order)

    def contradicts(self, value: str) -> bool:
        return self.not_value == value or self.value not in (None, value)


def _settle(claims: list[_Claim]) -> tuple[list[_Claim], set]:
    """The claims that no stronger one contradicts, and the values that are ruled out."""
    standing = [a for a in claims if a.value and not any(b.contradicts(a.value) and b.beats(a) for b in claims)]
    denied = {b.not_value for b in claims if b.not_value and not any(a.value == b.not_value and a.beats(b) for a in standing)}
    return standing, denied


def _context(context: dict | None) -> str:
    for kind, value in (context or {}).items():
        if value not in CONTEXTS.get(kind, ()):
            raise ValueError("unknown context")          # don't repeat it: it could be anything
    return ";".join(f"{k}={v}" for k, v in sorted((context or {}).items()))


def _parts(context: str) -> frozenset:
    return frozenset(context.split(";")) - {""}


def _subject(name: str, *values: str) -> Subject:
    spec = SUBJECTS.get(name)
    if spec is None or any(v not in spec.values for v in values):
        raise ValueError("unknown subject or value")
    return spec


def _opaque(key: str) -> str:
    """Keys are only compared, so they are not stored as they are. A key that can
    be guessed can still be recognised: use row numbers or random ids, no text."""
    if not key:
        raise ValueError("an empty key would make different events look the same")
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def _day(t: float) -> int:
    return date.fromtimestamp(t).toordinal()


class Preferences:
    def __init__(self, book, db_path: str = DB_PATH, clock=time.time, moment=Moment, usable=lambda memory_id: False,
                 marks=None):
        """moment: returns the Moment as it is right now. It has to be quick and
        may not wait for a lock. Without it nothing is ever asked.
        usable: whether a memory still exists and may be learned from
        (Erasure.usable). Without it nothing is learned from memories.
        marks: memory ids -> {id: its mark now} (Erasure.marks). Evidence then
        counts only while its memory has the mark it had when it was observed, so
        not after MIND's database was replaced by another one. It counts again
        when its own is back. It may only read. Without it a memory is known by
        its number only, which is not enough for real use."""
        self._book, self._db, self._clock, self._moment, self._usable, self._marks = book, db_path, clock, moment, usable, marks
        with closing(sqlite3.connect(self._db, timeout=10)) as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS learning_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS learning_consent (
                    category TEXT PRIMARY KEY, granted INTEGER NOT NULL, changed_at REAL NOT NULL, version INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS learning_cleared (
                    subject TEXT NOT NULL, context TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (subject, context));
                CREATE TABLE IF NOT EXISTS learning_evidence (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, event TEXT NOT NULL, activity TEXT NOT NULL,
                    context TEXT NOT NULL, value TEXT NOT NULL, source TEXT NOT NULL, memory_id INTEGER, mark TEXT, at REAL NOT NULL,
                    day INTEGER NOT NULL, void INTEGER NOT NULL DEFAULT 0, UNIQUE (subject, event));
                CREATE TABLE IF NOT EXISTS preferences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, context TEXT NOT NULL, kind TEXT NOT NULL,
                    value TEXT, not_value TEXT, correction_id INTEGER, until REAL, session TEXT, made_at REAL NOT NULL,
                    ended_at REAL, superseded_by INTEGER, observations INTEGER, days INTEGER, first_day INTEGER, last_day INTEGER);
                CREATE TABLE IF NOT EXISTS preference_refusals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, value TEXT NOT NULL, context TEXT NOT NULL,
                    everywhere INTEGER NOT NULL, until REAL);
                CREATE TABLE IF NOT EXISTS preference_questions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, value TEXT NOT NULL, context TEXT NOT NULL,
                    asked_at REAL NOT NULL, state TEXT NOT NULL DEFAULT 'open');
            """)
            with c:      # a new one after every fresh start, because that empties this table
                c.execute("INSERT OR IGNORE INTO learning_state VALUES ('generation', ?)", (uuid.uuid4().hex,))
            old = not self._has_mark(c)
        if old:
            self._add_mark()

    @staticmethod
    def _has_mark(c) -> bool:
        return "mark" in {r[1] for r in c.execute("PRAGMA table_info(learning_evidence)")}

    def _add_mark(self) -> None:
        """A table from before evidence had marks. From which database a memory in
        it was, can't be told any more, so that evidence is emptied as if the
        memory was erased. What the owner said or agreed to stays. All of it in
        one transaction, or it is done at the next start."""
        with self._write() as c:
            if self._has_mark(c):           # another process was first
                return
            c.execute("ALTER TABLE learning_evidence ADD COLUMN mark TEXT")
            self.erase_within(c, [r[0] for r in c.execute("SELECT DISTINCT memory_id FROM learning_evidence WHERE memory_id IS NOT NULL")])
            # Those erased before that version kept more than is needed.
            c.execute("UPDATE learning_evidence SET activity='', context='', value='', source='', day=0 WHERE void=1")

    @contextmanager
    def _write(self):
        with self._book.changing, closing(sqlite3.connect(self._db, timeout=10)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA secure_delete=ON")
            c.execute("BEGIN IMMEDIATE")
            yield c

    @contextmanager
    def _read(self):
        with closing(sqlite3.connect(self._db, timeout=10)) as c:
            c.row_factory = sqlite3.Row
            c.execute("BEGIN")          # one consistent view for several queries
            yield c

    # ── Consent ──────────────────────────────────────────────────────────────

    @staticmethod
    def _consent(c, category: str) -> tuple[bool, float, int]:
        row = c.execute("SELECT granted, changed_at, version FROM learning_consent WHERE category=?", (category,)).fetchone()
        return (bool(row[0]), row[1], row[2]) if row else (False, 0.0, 0)

    @staticmethod
    def _generation(c) -> str | None:
        row = c.execute("SELECT value FROM learning_state WHERE key='generation'").fetchone()
        return row[0] if row else None

    def allowed(self, category: str) -> bool:
        with self._read() as c:
            return self._consent(c, category)[0]

    def set_consent(self, category: str, granted: bool) -> None:
        """Off until the owner turns it on. Turning it off also deletes what was
        observed, and voids tickets and questions for good, also when it is
        turned on again. What the owner said or agreed to stays, until they
        remove it.

        For "talk" either change also clears what it is curious about, and counts as a
        change of what it may go by (Corrections.revision): a question that waits to be
        shown is dropped. A first "no" is kept too, as it overrules the setting there."""
        if category not in CATEGORIES:
            raise ValueError("unknown category")
        talk = category == "talk"
        with self._book.changing:
            with self._write() as c:
                before, _, version = self._consent(c, category)
                if before == bool(granted) and (version or not talk):
                    return
                c.execute("INSERT OR REPLACE INTO learning_consent VALUES (?,?,?,?)", (category, int(granted), self._clock(), version + 1))
                if not granted:
                    for name in (n for n, s in SUBJECTS.items() if s.category == category):
                        self._clear(c, name, "")
                if talk:
                    from mindful.memory import curiosity
                    curiosity.forget_within(c)
            if talk:
                self._book.revision += 1        # after the commit, and before anyone else gets the lock

    def ticket(self, category: str) -> Ticket | None:
        """Take one before reading memories or measuring. None: don't even look."""
        if category not in CATEGORIES:
            raise ValueError("unknown category")
        with self._book.changing, self._read() as c:
            granted, _, version = self._consent(c, category)
            generation = self._generation(c)
            return Ticket(category, self._book.revision, generation, version, self._clock()) if granted and generation else None

    # ── Evidence ─────────────────────────────────────────────────────────────

    def observe(self, ticket: Ticket | None, subject: str, value: str, *, source: str, activity: str, event: str,
                context: dict | None = None, at: float | None = None, memory_id: int | None = None) -> str:
        """Note one observation. Returns "counted", "same activity" (kept as extra
        support, adds nothing to the count), or why it was not accepted.

        activity: the continuous activity it belongs to (a chat session, a gaming
                  session). It counts once, however much happens in it, and for
                  nothing when it points both ways.
        event:    identifies the event itself, also when it is reported again
                  after a crash or a restart. Not made up anew for each report.
        at:       when it happened. Needed for anything that had to wait.
        """
        spec, ctx = _subject(subject, value), _context(context)
        activity, event = _opaque(activity), _opaque(event)
        if source not in EVIDENCE_SOURCES:
            return "not evidence"
        if source == "USER_STATED" and memory_id is None:
            raise ValueError("without the memory it comes from, erasing that memory could not reach it")
        if ticket is None:
            return "no consent"
        if ticket.category != spec.category:
            raise ValueError("ticket for another category")
        now = self._clock()
        at = now if at is None else at
        with self._book.unchanged_since(ticket.revision) as current:
            # A new ticket says nothing about an old memory. Erasing takes this
            # same lock, so the memory can't go between this look and the write.
            if not current:             # withdrawing consent also counts as a change
                return "outdated" if self.allowed(ticket.category) else "no consent"
            mark = None
            if memory_id is not None:
                if not self._usable(memory_id):
                    return "source gone"
                if self._marks:
                    mark = self._marks([memory_id]).get(memory_id)
                    if not mark:
                        return "source gone"
            return self._note(ticket, spec, subject, value, source, activity, event, ctx, at, now, memory_id, mark)

    def _note(self, ticket, spec, subject, value, source, activity, event, ctx, at, now, memory_id, mark) -> str:
        with self._write() as c:
            granted, since, version = self._consent(c, spec.category)
            if ticket.generation != self._generation(c):
                return "outdated"
            if not granted:
                return "no consent"
            if version != ticket.consent:
                return "outdated"
            if not max(since, now - LATE_DAYS * DAY) <= at <= now + 300:
                return "wrong time"
            if self._cleared(c, subject, ctx, min(at, ticket.taken)):
                return "cleared by owner"
            if self._refused(c, subject, value, ctx, at):
                return "refused by owner"
            if c.execute("SELECT 1 FROM learning_evidence WHERE subject=? AND event=?", (subject, event)).fetchone():
                return "repeated"
            others = {r["value"] for r in c.execute("SELECT value FROM learning_evidence WHERE subject=? AND context=? AND activity=? AND void=0",
                                                    (subject, ctx, activity))}
            c.execute("INSERT INTO learning_evidence (subject, event, activity, context, value, source, memory_id, mark, at, day) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)", (subject, event, activity, ctx, value, source, memory_id, mark, at, _day(at)))
            c.execute("DELETE FROM learning_evidence WHERE at < ?", (now - KEEP_DAYS * DAY,))
            return "contradictory" if others - {value} else "same activity" if others else "counted"

    def memories_gone(self, memory_ids: list) -> int:
        """To be called when memories are erased, in the same step. The emptied
        rows stay, so that reporting the same event again does not bring it back.
        An activity goes on counting while something else in it supports it.
        Memories that a correction set aside need no call: those are skipped
        while the correction holds, and count again when it is undone."""
        with self._write() as c:
            return self.erase_within(c, memory_ids)

    def erase_within(self, c, memories) -> int:
        """memories_gone as part of a transaction someone else has open on this
        same database, while holding Corrections.changing (see erasure.py). Doing
        it twice does no harm.

        memories: numbers, or number -> mark. With a mark, evidence from another
        memory with that number is left alone. What stays of a row is the subject
        and the hash of the event, and when it was erased, to clean it up later."""
        marks = memories if isinstance(memories, dict) else dict.fromkeys(memories)
        gone = 0
        for i, mark in marks.items():
            where, which = "memory_id=? AND (mark IS NULL OR ? IS NULL OR mark=?)", (i, mark, mark)
            for r in c.execute(f"SELECT DISTINCT subject, context, value FROM learning_evidence WHERE {where}", which).fetchall():
                self._unground(c, "subject=? AND context=? AND value=?", tuple(r))
            gone += c.execute("UPDATE learning_evidence SET void=1, memory_id=NULL, mark=NULL, activity='', context='', value='', "
                              f"source='', day=0, at=? WHERE {where}", (self._clock(), *which)).rowcount
        return gone

    @staticmethod
    def release_within(c, correction_id: int) -> None:
        """That correction goes for good because what it was about is erased, and it
        had no right version. What the owner said about the preference goes on by
        itself; it holds no text. Part of the transaction that drops the correction."""
        c.execute("UPDATE preferences SET correction_id=NULL WHERE correction_id=?", (correction_id,))

    def clear_evidence(self, subject: str, context: dict | None = None) -> None:
        """Delete what was observed about a subject in this context and the more
        specific ones, with the guesses and open questions that rest on it.
        Observations from before this moment that still arrive are refused.
        What the owner said or agreed to stays."""
        _subject(subject)
        with self._write() as c:
            self._clear(c, subject, _context(context))

    def _clear(self, c, subject: str, context: str) -> None:
        for (found,) in c.execute("SELECT DISTINCT context FROM learning_evidence WHERE subject=?", (subject,)).fetchall():
            if _parts(context) <= _parts(found):
                c.execute("DELETE FROM learning_evidence WHERE subject=? AND context=?", (subject, found))
        for (row, found) in c.execute("SELECT id, context FROM preferences WHERE subject=? AND kind='accepted'", (subject,)).fetchall():
            if _parts(context) <= _parts(found):
                self._unground(c, "id=?", (row,))
        c.execute("INSERT OR REPLACE INTO learning_cleared VALUES (?,?,?)", (subject, context, self._clock()))
        self._withdraw(c, subject, context)

    @staticmethod
    def _unground(c, where: str, values: tuple) -> None:
        """An accepted preference rests on the owner's yes. It stays, but no longer
        quotes counts and dates from evidence that is gone."""
        c.execute(f"UPDATE preferences SET observations=NULL, days=NULL, first_day=NULL, last_day=NULL WHERE kind='accepted' AND {where}", values)

    @staticmethod
    def _cleared(c, subject: str, context: str, at: float) -> bool:
        return any(_parts(r["context"]) <= _parts(context) and at <= r["at"]
                   for r in c.execute("SELECT context, at FROM learning_cleared WHERE subject=?", (subject,)))

    @staticmethod
    def _refused(c, subject: str, value: str, context: str, at: float) -> bool:
        return c.execute("SELECT 1 FROM preference_refusals WHERE subject=? AND value=? AND (everywhere=1 OR context=?) "
                         "AND (until IS NULL OR until > ?)", (subject, value, context, at)).fetchone() is not None

    def _activities(self, c, subject: str) -> dict:
        """(context, value) -> per activity the evidence that counts now, oldest first."""
        rows = c.execute("SELECT * FROM learning_evidence WHERE subject=? AND void=0 AND at >= ? ORDER BY at, id",
                         (subject, self._clock() - KEEP_DAYS * DAY)).fetchall()
        hidden = set(self._book.set_aside())
        sources = {r["memory_id"] for r in rows} - {None} - hidden
        marks = self._marks(sources) if self._marks and sources else {}     # one question for all of them
        activities: dict = {}
        for r in rows:
            i = r["memory_id"]
            if i is None or i in sources and (not self._marks or r["mark"] and marks.get(i) == r["mark"]):
                activities.setdefault((r["context"], r["activity"]), []).append(r)
        found: dict = {}
        for (context, _), rows in activities.items():
            if len({r["value"] for r in rows}) == 1:
                found.setdefault((context, rows[0]["value"]), []).append(rows)
        return found

    def _learned(self, c, subject: str) -> list[Learned]:
        if not self._consent(c, SUBJECTS[subject].category)[0]:
            return []
        today = _day(self._clock())
        groups = {key: [(rows[0]["day"], rows) for rows in seen] for key, seen in self._activities(c, subject).items()}
        recent: dict = {}
        for (context, _), seen in groups.items():
            recent[context] = recent.get(context, 0) + sum(today - d < ASK_WINDOW for d, _ in seen)
        found = []
        for (context, value), seen in groups.items():
            days = sorted({d for d, _ in seen})
            if today - days[-1] >= FRESH_DAYS:
                continue
            if not any(b - a < PROVISIONAL_WINDOW for a, b in zip(days, days[PROVISIONAL_DAYS - 1:])):
                continue
            lately = [d for d in days if today - d < ASK_WINDOW]
            agreement = sum(today - d < ASK_WINDOW for d, _ in seen) / recent[context]
            if agreement < AGREEMENT:
                continue
            found.append(Learned(subject, value, context, days[0], days[-1], len(seen), len(days), len(lately), lately[0],
                                 round(agreement * min(1.0, len(lately) / ASK_DAYS), 2), len(lately) >= ASK_DAYS,
                                 tuple(r for _, rows in seen for r in rows)))
        return found

    # ── What the owner says ──────────────────────────────────────────────────

    def say(self, subject: str, value: str, context: dict | None = None, *, until: float | None = None, session: str | None = None) -> int:
        """The owner states a preference: for good, or for now when there is an
        end time and/or a session it belongs to (whichever ends first)."""
        _subject(subject, value)
        if until is not None and until <= self._clock():
            raise ValueError("that is already over")
        with self._write() as c:
            return self._state(c, subject, _context(context), "stated" if until is None and session is None else "temporary",
                               value=value, until=until, session=session)

    def correct(self, subject: str, wrong: str, right: str | None = None, context: dict | None = None, *, correction_id: int | None = None) -> int:
        """The owner says a conclusion is wrong, and optionally what is right.
        With a correction_id it holds as long as that correction in
        corrections.py does. Undoing that one brings everything back as it was,
        the evidence included; to be rid of it, use forget or clear_evidence."""
        _subject(subject, wrong, *([right] if right else []))
        if wrong == right:
            raise ValueError("wrong and right are the same")
        with self._write() as c:
            if correction_id is not None and correction_id not in self._corrections():
                raise ValueError("that correction is not in force")
            return self._state(c, subject, _context(context), "correction", value=right, not_value=wrong, correction_id=correction_id)

    def _state(self, c, subject: str, context: str, kind: str, **fields) -> int:
        now = self._clock()
        fields.update(subject=subject, context=context, kind=kind, made_at=now)
        row = c.execute(f"INSERT INTO preferences ({','.join(fields)}) VALUES ({','.join('?' * len(fields))})", tuple(fields.values())).lastrowid
        # What it replaces. A correction can be undone, so it leaves lasting
        # preferences in place and only outranks them (see choose).
        replaced = {"stated": ("stated", "accepted", "temporary"), "accepted": ("stated", "accepted")}.get(kind, ("temporary",))
        c.execute("UPDATE preferences SET ended_at=?, superseded_by=? WHERE subject=? AND context=? AND ended_at IS NULL AND id<>? "
                  f"AND kind IN ({','.join('?' * len(replaced))})", (now, row, subject, context, row, *replaced))
        if kind != "temporary":
            self._withdraw(c, subject, context)
        return row

    def forget(self, row: int) -> bool:
        """Remove something the owner said or agreed to. The evidence for that
        subject goes too, in this context and in the more specific ones, so the
        companion does not come up with it again by itself; it takes new
        observations. What the owner said or agreed to for another context, also
        a more specific one, stays: each of those is removed by itself. Something else the owner said
        that also applies here stays in force and may show again, so let the
        owner see what holds now. A temporary instruction just ends."""
        with self._write() as c:
            found = c.execute("SELECT subject, context, kind FROM preferences WHERE id=? AND ended_at IS NULL", (row,)).fetchone()
            if found is None:
                return False
            c.execute("UPDATE preferences SET ended_at=? WHERE id=?", (self._clock(), row))
            if found["kind"] != "temporary":
                self._clear(c, found["subject"], found["context"])
            return True

    def _corrections(self) -> set:
        return {r["id"] for r in self._book.all()}

    def _said(self, c, subject: str, session: str | None) -> list:
        now, active = self._clock(), self._corrections()
        return [r for r in c.execute("SELECT * FROM preferences WHERE subject=? AND ended_at IS NULL", (subject,))
                if (r["until"] is None or r["until"] > now) and (r["session"] is None or r["session"] == session)
                and (r["correction_id"] is None or r["correction_id"] in active)]

    # ── What to go by ────────────────────────────────────────────────────────

    def choose(self, subject: str, context: dict | None = None, session: str | None = None) -> Choice:
        """Temporary instruction, correction, stated or accepted, provisional,
        default: in that order. Within one level a more specific context wins,
        and in the same context the newest. When contexts that are not comparable
        contradict each other, it is the default, until the owner says something
        for the two together. A correction gives way to something the owner said
        later, when that is for the same or a more specific context.

        Only for how the companion talks. This is never a permission."""
        spec, now_in = _subject(subject), _parts(_context(context))
        with self._read() as c:
            said = [_Claim(_parts(r["context"]), r["id"], Choice(subject, r["value"] or "", r["kind"], r["id"], r["context"]), r["value"], r["not_value"])
                    for r in self._said(c, subject, session) if _parts(r["context"]) <= now_in]
            learned = [_Claim(_parts(p.context), 0, Choice(subject, p.value, "provisional", None, p.context), p.value)
                       for p in self._learned(c, subject) if _parts(p.context) <= now_in and p.value not in spec.needs_yes]

        temporary = [a for a in said if a.choice.why == "temporary"]
        lasting = [a for a in said if a.choice.why in ("stated", "accepted")]
        corrections = [a for a in said if a.choice.why == "correction" and not any(b.order > a.order and b.where >= a.where for b in lasting)]
        denied: set = set()
        why = "default"
        for level in (temporary, corrections, lasting, learned):
            standing, ruled_out = _settle([a for a in level if a.value not in denied])
            denied |= ruled_out
            values = {a.value for a in standing}
            if len(values) == 1 and not values & denied:
                return max(standing, key=lambda a: (len(a.where), a.order)).choice
            if values:
                why = "conflict"
                break
        return Choice(subject, next((v for v in spec.values if v not in denied), spec.default), why)

    def still(self, choice: Choice, context: dict | None = None, session: str | None = None) -> bool:
        """Check again just before using a choice that had to wait in a queue."""
        return self.choose(choice.subject, context, session) == choice

    # ── Asking ───────────────────────────────────────────────────────────────

    def _open_guesses(self, c, subject: str) -> list[Learned]:
        """What was learned and the owner has not settled already."""
        said = [_parts(r["context"]) for r in self._said(c, subject, None) if r["kind"] != "temporary"]
        return [p for p in self._learned(c, subject) if not any(s <= _parts(p.context) for s in said)]

    def _askable(self, c) -> list[Learned]:
        """What may be asked now, as far as the evidence and the limits go."""
        now = self._clock()
        asked = c.execute("SELECT subject, value, context, asked_at FROM preference_questions WHERE asked_at > ?",
                          (now - UNANSWERED_DAYS * DAY,)).fetchall()
        if sum(q["asked_at"] > now - DAY for q in asked) >= QUESTIONS_PER_DAY \
                or sum(q["asked_at"] > now - 7 * DAY for q in asked) >= QUESTIONS_PER_WEEK:
            return []
        waiting = {(q["subject"], q["value"], q["context"]) for q in asked}
        return [p for name, spec in SUBJECTS.items() for p in self._open_guesses(c, name)
                if p.may_ask and p.value != spec.default and (p.subject, p.value, p.context) not in waiting]

    @staticmethod
    def _question(p: Learned, row: int | None = None, until: float | None = None) -> Question:
        since = date.fromordinal(p.recent_since)
        when = "".join(" " + CONTEXTS[k][v] for k, v in (part.split("=") for part in sorted(_parts(p.context))))
        return Question(p.subject, p.value, p.context, f"On {p.recent_days} days since {since.day} {since:%B} it looked like you prefer "
                                                       f"{SUBJECTS[p.subject].values[p.value]}{when}. Is that right?", row, until)

    def next_question(self) -> Question | None:
        """What could be asked now. Changes nothing and uses nothing up. Not to be
        shown: deliver() does that, however soon after this it is."""
        if not self._moment().suits:
            return None
        with self._read() as c:
            return max(((p.recent_days, p.confidence, p.last_day, self._question(p)) for p in self._askable(c)),
                       key=lambda found: found[:3], default=(None,))[-1]

    def deliver(self, question: Question) -> Question | None:
        """At the moment of showing it. Looks at everything again: the moment,
        consent, evidence, what the owner said, and the limits. Only from here on
        it counts as asked. Show what this returns; None: don't ask."""
        with self._book.changing:
            if not self._moment().suits:
                return None
            with self._write() as c:
                p = next((p for p in self._askable(c)
                          if (p.subject, p.value, p.context) == (question.subject, question.value, question.context)), None)
                if p is None:
                    return None
                now = self._clock()
                row = c.execute("INSERT INTO preference_questions (subject, value, context, asked_at) VALUES (?,?,?,?)",
                                (p.subject, p.value, p.context, now)).lastrowid
                return self._question(p, row, now + QUESTION_DAYS * DAY)

    def answer(self, question_id: int, reply: str) -> bool:
        """The owner's answer. No answer is no answer: nothing follows from it.

        False, and nothing changes: the question was answered or withdrawn before
        (also by turning consent off, even if it is on again), it was shown
        QUESTION_DAYS ago or longer, or it is a "yes" to something that no longer
        holds. Then tell the owner, who can still use say() or correct(). The
        other answers only hold the companion back, so those count as long as the
        question is open. They never touch what the owner said or agreed to.

        After "sometimes" ask when, and use say() with that context."""
        if reply not in ANSWERS:
            raise ValueError("unknown answer")
        now = self._clock()
        with self._write() as c:
            q = c.execute("SELECT * FROM preference_questions WHERE id=? AND state='open'", (question_id,)).fetchone()
            if q is None:
                return False
            if now >= q["asked_at"] + QUESTION_DAYS * DAY:
                c.execute("UPDATE preference_questions SET state='expired' WHERE id=?", (question_id,))
                return False
            subject, value, context = q["subject"], q["value"], q["context"]
            if reply == "yes":
                p = self._still_founded(c, q)
                c.execute("UPDATE preference_questions SET state=? WHERE id=?", ("yes" if p else "withdrawn", question_id))
                if p:
                    self._state(c, subject, context, "accepted", value=value, observations=p.observations, days=p.days,
                                first_day=p.first_day, last_day=p.last_day)
                return p is not None
            c.execute("UPDATE preference_questions SET state=? WHERE id=?", (reply, question_id))
            # "Only sometimes" refuses it for this context and leaves the more
            # specific ones open. A plain "no" without a context goes for all.
            everywhere = reply != "sometimes" and not context
            c.execute("INSERT INTO preference_refusals (subject, value, context, everywhere, until) VALUES (?,?,?,?,?)",
                      (subject, value, context, int(everywhere), None if reply == "never" else now + REFUSED_DAYS * DAY))
            gone = (subject, value, int(everywhere), context)
            c.execute("DELETE FROM learning_evidence WHERE subject=? AND value=? AND (? OR context=?)", gone)
            self._unground(c, "subject=? AND value=? AND (? OR context=?)", gone)
            return True

    def _still_founded(self, c, q) -> Learned | None:
        """The guess behind an open question, if it still holds. The 5 days are
        counted from when it was asked, so that taking a while to answer does not
        by itself make the question invalid."""
        for p in self._open_guesses(c, q["subject"]):
            if (p.value, p.context) == (q["value"], q["context"]):
                # From the evidence of this guess. Reading it again could give
                # something else, when MIND's database is replaced in between.
                first: dict = {}
                for r in p.evidence:
                    first.setdefault(r["activity"], r["day"])
                if len({day for day in first.values() if _day(q["asked_at"]) - day < ASK_WINDOW}) >= ASK_DAYS:
                    return p
        return None

    def ask_again(self, subject: str, value: str) -> bool:
        """The owner takes a "no" or "don't ask again" back. Only what happens from now on counts."""
        _subject(subject, value)
        now = self._clock()
        with self._write() as c:
            return bool(c.execute("UPDATE preference_refusals SET until=? WHERE subject=? AND value=? AND (until IS NULL OR until > ?)",
                                  (now, subject, value, now)).rowcount)

    @staticmethod
    def _withdraw(c, subject: str, context: str) -> None:
        """Open questions for this context and the more specific ones."""
        for q in c.execute("SELECT id, context FROM preference_questions WHERE subject=? AND state='open'", (subject,)).fetchall():
            if _parts(context) <= _parts(q["context"]):
                c.execute("UPDATE preference_questions SET state='withdrawn' WHERE id=?", (q["id"],))

    # ── For the owner to look at ─────────────────────────────────────────────

    def overview(self, session: str | None = None) -> dict:
        """Everything in force, and what it rests on."""
        def shown(day):
            return date.fromordinal(day).isoformat() if day else None

        with self._read() as c:
            said, learned = [], []
            for name in SUBJECTS:
                for r in self._said(c, name, session):
                    said.append({**{k: r[k] for k in ("id", "subject", "value", "not_value", "context", "kind", "correction_id",
                                                      "made_at", "until", "observations", "days")},
                                 "first": shown(r["first_day"]), "last": shown(r["last_day"])})
                for p in self._learned(c, name):
                    learned.append({"subject": p.subject, "value": p.value, "context": p.context, "kind": "provisional",
                                    "observations": p.observations, "days": p.days, "first": shown(p.first_day), "last": shown(p.last_day),
                                    "expires": shown(p.last_day + FRESH_DAYS), "confidence": p.confidence, "may_ask": p.may_ask,
                                    "evidence": [{"id": r["id"], "memory_id": r["memory_id"], "source": r["source"], "day": shown(r["day"])}
                                                 for r in p.evidence]})
            return {"generation": self._generation(c), "consent": {k: self._consent(c, k)[0] for k in sorted(CATEGORIES)},
                    "said": said, "learned": learned}


# ── The connected part: what the owner states about how it talks ─────────────

STYLE = ("reply_length", "tone")        # the subjects the chat follows; the others do nothing yet

_instance: Preferences | None = None


def get() -> Preferences:
    """On the same database as the corrections. Makes its tables at first use."""
    global _instance
    from mindful.memory import corrections
    book, found = corrections.get(), _instance
    if found is None or found._book is not book:
        found = _instance = Preferences(book, book._db)
    return found


def state_style(subject: str, value: str) -> bool:
    """The owner chooses this. Returns whether it is something else than what held
    until now; choosing the same again changes nothing. ValueError when unknown."""
    if subject not in STYLE:
        raise ValueError("unknown subject or value")
    _subject(subject, value)
    prefs = get()
    with prefs._book.changing:          # nothing can come between looking and saying
        before = prefs.choose(subject)
        if before.value == value:
            return False
        prefs.say(subject, value)
        return prefs.choose(subject).value == value


def stated_style() -> str:
    """For the chat prompt: "short replies and a playful tone", or "" when the
    owner stated nothing other than the default. Makes no tables and never raises
    for a database that can't be read: then it talks as usual."""
    from mindful.memory import corrections
    try:
        with closing(sqlite3.connect(corrections.get()._db, timeout=2)) as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preferences'").fetchone():
                return ""
        chosen = [(SUBJECTS[subject], get().choose(subject)) for subject in STYLE]
    except (sqlite3.Error, ValueError) as e:
        print(f"[preferences] not used for this reply: {type(e).__name__}")
        return ""
    return " and ".join(spec.values[c.value] for spec, c in chosen if c.why == "stated" and c.value != spec.default)
