"""Prefer owner's visible words to a conflicting inferred belief in this prompt.

This is deliberately not general contradiction detection. It recognizes a few
plain English affect/preference statements, compares exact normalized targets
and a current question's scope, and never changes or stores a memory. A broad
question about how the owner feels may prefer their stated enjoyment of an
activity at a place to a guess about fearing that place. That does not prove
they have no fear; it just gives their own account precedence for this answer.
"""
from __future__ import annotations

import re
from typing import NamedTuple


class Affect(NamedTuple):
    kind: str                   # preference or fear
    positive: bool              # liking / absence of fear, not a truth score
    target: str                 # exact normalized noun or activity phrase
    activity_at: str = ""       # only for a broad affect question about a place


class Scope(NamedTuple):
    mode: str                   # exact, category, broad or explicit
    target: str
    kind: str = ""


_TAG = re.compile(r"^(?:\d{4}-\d\d-\d\d \d\d:\d\d )?(?:\[user\] )?")
_MAX_CHARS = 200
_WORD = r"[^\W_]+(?:[-'][^\W_]+)*"
_OBJECT = re.compile(rf"{_WORD}(?: {_WORD}){{0,7}}")
# Reject qualifiers, clauses, quotations, owner/other-person ambiguity and
# time-dependent claims rather than attempting to understand their scope.
_UNCLEAR = frozenset(
    "i me my mine you your yours he she they him her his their them we our us it its "
    "and or but nor if when while because although unless except however than versus "
    "not never no only just sometimes usually often always rarely occasionally perhaps "
    "maybe possibly probably almost more less enough too today tonight tomorrow yesterday "
    "morning afternoon evening night weekdays weekends monday tuesday wednesday thursday "
    "friday saturday sunday now currently nowadays previously earlier before after "
    "once ago last next every this these those that such is are was were am be been "
    "would could should might may must can will have has had really apparently supposedly "
    "like love hate dislike enjoy prefer fear afraid without with about of from to for "
    "in on at by around between during".split()
)
_ACTIVITY = re.compile(
    r"(?P<activity>swimming|walking|hiking|running|jogging|cycling|biking|"
    r"climbing|skiing|skating|sailing|kayaking|surfing|camping|playing|"
    r"gardening|rowing|fishing|birdwatching|photographing) (?P<where>in|on|at|by|around) (?P<place>.+)"
)
_OWNER = (
    (False, "fear", r"am afraid of|fear"),
    (True, "fear", r"am not afraid of|do not fear|don't fear"),
    (False, "preference", r"cannot stand|can't stand|do not like|don't like|dislike|hate"),
    (True, "preference", r"love|like|enjoy|prefer"),
)
_GUESS = (
    (False, "fear", r"is afraid of|fears"),
    (True, "fear", r"is not afraid of|does not fear|doesn't fear"),
    (False, "preference", r"cannot stand|can't stand|does not like|doesn't like|dislikes|hates"),
    (True, "preference", r"loves|likes|enjoys|prefers"),
)
_OWNER_FORMS = tuple((positive, kind, re.compile(
    rf"i (?:now |currently )?(?:{verbs}) (?P<target>.+)"))
    for positive, kind, verbs in _OWNER)
_GUESS_FORMS = tuple((positive, kind, re.compile(
    rf"(?:the user|the owner|user|owner) (?:{verbs}) (?P<target>.+)"))
    for positive, kind, verbs in _GUESS)
_PREF_QUESTION = r"like|love|enjoy|prefer|dislike|hate|cannot stand|can't stand"
_FEAR_QUESTION = r"fear"


def _plain(raw: str) -> str:
    if not isinstance(raw, str) or "\n" in raw or "\r" in raw or len(raw)>_MAX_CHARS:
        return ""
    return " ".join(raw.casefold().replace("\u2019", "'").split())


def _noun(raw: str) -> str:
    raw = re.sub(r"^(?:the|a|an) ", "", raw)
    if not _OBJECT.fullmatch(raw) or _UNCLEAR.intersection(raw.split()):
        return ""
    return raw


def _target(raw: str) -> tuple[str, str]:
    ordinary = _noun(raw)
    if ordinary:
        return ordinary, ""
    activity = _ACTIVITY.fullmatch(raw)
    if activity and (place := _noun(activity["place"])):
        # Preserve the action and place in the exact target. Only a separate
        # broad affect query is permitted to use the activity's place.
        return f"{activity['activity']} {activity['where']} {place}", place
    return "", ""


def _affect(text: str, forms) -> Affect | None:
    text = _plain(text).rstrip(".!")
    for positive, kind, form in forms:
        match = form.fullmatch(text)
        if match:
            target, place = _target(match["target"])
            if target:
                return Affect(kind, positive, target, place)
    return None


def owner_statement(raw: str) -> Affect | None:
    """No companion speaker tags, third-party claims or uncertain text."""
    if not isinstance(raw, str):
        return None
    return _affect(_TAG.sub("", raw), _OWNER_FORMS)


def belief_statement(row: dict) -> Affect | None:
    """The source and type, not a textual label alone, establish a guess."""
    if not isinstance(row, dict) or row.get("type") != "BELIEF" or row.get("source") != "SYSTEM_INFERRED":
        return None
    text = row.get("content")
    if not isinstance(text, str):
        return None
    return _affect(re.sub(r"^\[BELIEF\] ", "", text), _GUESS_FORMS)


def query_scope(query: str) -> Scope | None:
    """Only explicit current questions about a specific owner affect scope."""
    explicit = owner_statement(query)
    if explicit:
        return Scope("explicit", explicit.target, explicit.kind)
    text = _plain(query)
    if not text.endswith("?"):
        return None
    text = text[:-1].strip()
    for kind, pattern, mode in (
        ("", r"how do i feel about (?P<target>.+)", "broad"),
        ("", r"what is my (?:opinion|feeling) (?:of|about) (?P<target>.+)", "broad"),
        ("preference", rf"do i (?:{_PREF_QUESTION}) (?P<target>.+)", "exact"),
        ("fear", rf"do i (?:{_FEAR_QUESTION}) (?P<target>.+)", "exact"),
        ("fear", r"am i afraid of (?P<target>.+)", "exact"),
        ("preference", rf"(?:which|what) (?P<target>.+) do i (?:{_PREF_QUESTION})", "category"),
        ("fear", rf"(?:which|what) (?P<target>.+) do i (?:{_FEAR_QUESTION})", "category"),
    ):
        match = re.fullmatch(pattern, text)
        if match:
            raw = match["target"]
            # Exact activity questions remain exact. A category or broad target
            # must be a plain noun phrase, not a compound/time/relative clause.
            target = _target(raw)[0] if mode == "exact" else _noun(raw)
            if target:
                return Scope(mode, target, kind)
    return None


def visible_evidence(rows: list, shown: tuple[str, str], messages: list,
                     current: str = "") -> frozenset[Affect]:
    """Authority comes only from actual current owner text or fully shown rows.

    The text of a prior USER_STATED row must appear whole in the formatted
    notes or as an actual user message, not in an assistant reply or a summary.
    If the current owner explicitly states a preference it takes precedence over
    the older candidates. No extra DB access and no use of hidden candidates.
    """
    if (explicit := owner_statement(current)):
        return frozenset((explicit,))
    lines = set(line for section in shown for line in section.splitlines())
    user_texts = {m["content"] for m in messages if m.get("role")=="user" and isinstance(m.get("content"),str)}
    facts = set()
    for row in rows:
        if not isinstance(row,dict):continue
        content = row.get("content")
        if row.get("source")!="USER_STATED" or not isinstance(content,str):
            continue
        if ("  \u2022 "+content not in lines and _TAG.sub("", content).strip() not in user_texts):
            continue
        if (stated := owner_statement(content)):
            facts.add(stated)
    return frozenset(facts)


def _comparable(scope: Scope, owner: Affect, guess: Affect) -> bool:
    if scope.mode=="category":
        if guess.target!=scope.target and not guess.target.endswith(" "+scope.target):
            return False
    elif guess.target!=scope.target:
        return False

    # For exact and category preference/fear questions, only the matching
    # predicate kind and EXACT object may conflict. A broad music category
    # does not make 'classical music' and 'rock music' the same object.
    if scope.mode!="broad":
        return owner.kind==guess.kind==scope.kind and owner.target==guess.target

    if owner.target==guess.target and owner.kind==guess.kind:
        return True
    # For a broad affect question, the owner's direct positive account about
    # the place (or an activity there) outranks an inferred fear. These can
    # coexist; this is presentation precedence, not an asserted contradiction.
    return (owner.kind=="preference" and guess.kind=="fear"
            and not guess.positive and (owner.target==guess.target
            or owner.activity_at==guess.target))


def omit(row: dict, scope: Scope | None, facts: frozenset[Affect]) -> bool:
    """Never suppress an owner row, unrelated guess or ambiguous evidence."""
    if not scope or not facts or not (guess := belief_statement(row)):
        return False
    relevant = [fact for fact in facts if _comparable(scope, fact, guess)]
    return bool(relevant) and all(fact.positive != guess.positive for fact in relevant)