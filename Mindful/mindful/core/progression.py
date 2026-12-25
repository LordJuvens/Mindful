"""Pure, bounded progression policy. No runtime, persistence, I/O or permissions.

Callers must construct Completion only from authenticated, completed internal
outcomes; it is not an API payload. A token identifies one companion lifetime.
Calendar thresholds are provisional. Legacy stage identity remains separate.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
import re


LEGACY_KEYS = ("embryo", "hatchling", "juvenile", "adolescent", "mature", "elder")
POLICY_VERSION = 1
MAX_DAYS = 600
# More evidence than these thresholds is unnecessary for this finite catalogue.
MAX_CATEGORY_DAYS = 12
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")


class Kind(str, Enum):
    CONVERSATION = "owner_conversation_completed"
    PREFERENCE = "owner_preference_acknowledged"
    MEMORY_REVIEW = "owner_memory_review_confirmed"
    MOCK_NEST_REVIEW = "owner_mock_nest_reviewed"
    PROJECT_REVIEW = "owner_project_review_completed"
    PROGRESS_REVIEW = "owner_progress_reviewed"


class Outcome(str, Enum):
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


KINDS = tuple(Kind)
ALL_DAY_BITS = (1 << len(KINDS)) - 1


@dataclass(frozen=True)
class Chapter:
    id: str
    label: str
    age_days: int
    meaningful_days: int
    categories: int


CHAPTERS = (
    Chapter("apprentice_v1", "Apprentice", 30, 12, 1),
    Chapter("adept_v1", "Adept", 90, 30, 2),
    Chapter("artisan_v1", "Artisan", 180, 60, 2),
    Chapter("elder_v1", "Elder", 365, 120, 3),
    Chapter("sage_v1", "Sage", 730, 240, 3),
    Chapter("ancient_v1", "Ancient", 1825, 600, 4),
)
CHAPTER_IDS = tuple(c.id for c in CHAPTERS)


@dataclass(frozen=True)
class Eligibility:
    id: str
    chapter: str
    evidence: Kind
    minimum_days: int


ELIGIBILITIES = (
    Eligibility("chronicle_v1", "apprentice_v1", Kind.CONVERSATION, 3),
    Eligibility("quiet_ritual_v1", "adept_v1", Kind.PREFERENCE, 2),
    Eligibility("memory_curator_v1", "artisan_v1", Kind.MEMORY_REVIEW, 3),
    Eligibility("ghost_nest_blueprint_v1", "artisan_v1", Kind.MOCK_NEST_REVIEW, 2),
    Eligibility("mentor_v1", "sage_v1", Kind.PROJECT_REVIEW, 3),
    Eligibility("legacy_export_v1", "ancient_v1", Kind.PROGRESS_REVIEW, 2),
)
ELIGIBILITY_IDS = tuple(a.id for a in ELIGIBILITIES)


def _day(value: date) -> None:
    if type(value) is not date:
        raise ValueError("a UTC calendar date is required, not a local timestamp")


def _token(value: str) -> None:
    if type(value) is not str or not _TOKEN.fullmatch(value):
        raise ValueError("invalid companion generation token")


def _range(value: int, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError("invalid bounded progression counter")


def _rank(chapter: str | None) -> int:
    if chapter is None:
        return -1
    if type(chapter) is not str or chapter not in CHAPTER_IDS:
        raise ValueError("unknown chapter ID")
    return CHAPTER_IDS.index(chapter)


@dataclass(frozen=True)
class Completion:
    generation: str
    day: date
    kind: Kind
    outcome: Outcome

    def __post_init__(self):
        _token(self.generation)
        _day(self.day)
        if type(self.kind) is not Kind or type(self.outcome) is not Outcome:
            raise ValueError("completion must use trusted typed fields")


@dataclass(frozen=True)
class State:
    generation: str
    origin: date
    last_day: date
    legacy_index: int
    meaningful_days: int = 0
    day_bits: int = 0
    category_days: tuple[int, ...] = (0,) * len(KINDS)
    chapter: str | None = None
    eligible: tuple[str, ...] = ()
    version: int = POLICY_VERSION

    def __post_init__(self):
        _token(self.generation)
        _day(self.origin)
        _day(self.last_day)
        if self.last_day < self.origin:
            raise ValueError("clock before origin")
        _range(self.legacy_index, 0, len(LEGACY_KEYS) - 1)
        _range(self.version, POLICY_VERSION, POLICY_VERSION)
        _range(self.meaningful_days, 0, min(MAX_DAYS, (self.last_day-self.origin).days+1))
        _range(self.day_bits, 0, ALL_DAY_BITS)
        if type(self.category_days) is not tuple or len(self.category_days) != len(KINDS):
            raise ValueError("invalid fixed evidence catalogue")
        for n in self.category_days:
            _range(n, 0, min(MAX_CATEGORY_DAYS, self.meaningful_days))
        if sum(self.category_days) < min(MAX_CATEGORY_DAYS, self.meaningful_days):
            raise ValueError("meaningful days lack bounded evidence")
        # A forget operation deliberately seals today with no pending evidence.
        sealed = self.meaningful_days == 0 and self.day_bits == ALL_DAY_BITS
        if not sealed and any(self.day_bits & (1 << i) and n == 0
                              for i, n in enumerate(self.category_days)):
            raise ValueError("counted category lacks evidence")
        rank = _rank(self.chapter)
        if rank >= 0 and self.legacy_index < 3:
            raise ValueError("chapter before adolescence")
        if type(self.eligible) is not tuple or any(type(a) is not str or a not in ELIGIBILITY_IDS for a in self.eligible):
            raise ValueError("unknown eligibility ID")
        if self.eligible != tuple(a for a in ELIGIBILITY_IDS if a in self.eligible):
            raise ValueError("duplicate or noncanonical eligibility IDs")
        if any(_rank(a.chapter) > rank for a in ELIGIBILITIES if a.id in self.eligible):
            raise ValueError("eligibility before earned chapter")


def migrate(generation: str, legacy_index: int, today: date, *, origin: date | None = None) -> State:
    """New empty progression ledger for an old save; never infer evidence.

    Use a known legacy creation date if available. A missing date starts now.
    Legacy stage is carried unchanged; even a legacy elder has no new eligibility.
    """
    _day(today)
    return State(generation, today if origin is None else origin, today, legacy_index)


def keep_legacy_stage(state: State, legacy_index: int) -> State:
    """Update the independent legacy floor without regressions or new grants."""
    _range(legacy_index, 0, len(LEGACY_KEYS)-1)
    return replace(state, legacy_index=max(state.legacy_index, legacy_index))


@dataclass(frozen=True)
class Transition:
    state: State
    accepted: bool
    reason: str
    chapters_gained: tuple[str, ...] = ()
    eligible_gained: tuple[str, ...] = ()


def apply(state: State, event: Completion, *, today: date) -> Transition:
    """One trusted completion; reject failure, replay, clock rollback and duplicates.

    No grant occurs from time passing alone, a legacy stage change, or a duplicate.
    A distinct category on the same day counts once in that category but not twice
    toward meaningful days. Only finite counters and current-day bits are kept.
    """
    _day(today)
    if type(state) is not State or type(event) is not Completion:
        raise ValueError("typed state and completion required")
    if event.generation != state.generation:
        return Transition(state, False, "wrong_generation")
    if today < state.last_day:
        return Transition(state, False, "clock_rollback")
    if event.day != today:
        return Transition(state, False, "not_current_day")
    if event.outcome is not Outcome.COMPLETE:
        return Transition(state, False, "not_completed")
    if state.legacy_index < 3:
        return Transition(state, False, "before_adolescence")
    bits = state.day_bits if today == state.last_day else 0
    index = KINDS.index(event.kind)
    bit = 1 << index
    if bits & bit:
        return Transition(state, False, "duplicate_category_day")
    days = min(MAX_DAYS, state.meaningful_days + (not bits))
    counts = list(state.category_days)
    counts[index] = min(MAX_CATEGORY_DAYS, counts[index] + 1)
    old_rank = _rank(state.chapter)
    rank = old_rank
    age = (today - state.origin).days
    diversity = sum(n > 0 for n in counts)
    # At least one real owner conversation is needed, even for an old save.
    if counts[KINDS.index(Kind.CONVERSATION)] > 0:
        for i, chapter in enumerate(CHAPTERS):
            if age >= chapter.age_days and days >= chapter.meaningful_days and diversity >= chapter.categories:
                rank = max(rank, i)
    new_ids = tuple(a.id for a in ELIGIBILITIES
                    if a.id in state.eligible or
                    (rank >= _rank(a.chapter) and counts[KINDS.index(a.evidence)] >= a.minimum_days))
    newer = replace(state, last_day=today, meaningful_days=days,
                    day_bits=bits | bit, category_days=tuple(counts),
                    chapter=CHAPTER_IDS[rank] if rank >= 0 else None, eligible=new_ids)
    return Transition(newer, True, "counted", CHAPTER_IDS[old_rank+1:rank+1],
                      tuple(a for a in new_ids if a not in state.eligible))


def display_label(state: State) -> str:
    """Legacy mature/elder keep their body and title floor, not phantom rewards."""
    rank = _rank(state.chapter)
    if state.legacy_index == 5 and rank < _rank("elder_v1"):
        return "Elder"
    if rank >= 0:
        return CHAPTERS[rank].label
    return LEGACY_KEYS[state.legacy_index].capitalize()


def forget_experience(state: State, *, today: date) -> State:
    """Keep generic earned rank/eligibility; discard pending evidence and counters.

    Seal the entire current UTC day against replay. No original text or source
    IDs exist here. Resetting progress is deliberately separate from erasure.
    """
    _day(today)
    if today < state.last_day:
        raise ValueError("clock rollback during forget")
    return replace(state, last_day=today, meaningful_days=0,
                   category_days=(0,)*len(KINDS), day_bits=ALL_DAY_BITS)


def _reset(state: State, generation: str, today: date, legacy: int) -> State:
    _token(generation)
    _day(today)
    if generation == state.generation or today < state.last_day:
        raise ValueError("new generation and non-regressing UTC date required")
    return migrate(generation, legacy, today)


def reset_progression(state: State, generation: str, today: date) -> State:
    """Deliberately restart the chapter track, retaining legacy stage identity.

    This is not memory erasure. A future caller must obtain explicit approval;
    it begins a new earning epoch so prior completions cannot be accepted.
    """
    return _reset(state, generation, today, state.legacy_index)


def reset_to_egg(state: State, generation: str, today: date) -> State:
    """Explicit new companion generation. Previous completions cannot count."""
    return _reset(state, generation, today, 0)
