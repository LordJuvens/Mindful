"""
owner_updates.py: when the owner says that something changed, the older version
stays out of what is read for a prompt.

The search goes by likeness, so "I live in Utrecht" can end up above "I moved
house and live in Leeuwarden". This leaves the first one out when both were read.

Careful on purpose, because leaving out something true is worse than showing
something old:

    - Both have to be the owner's own words (USER_STATED). What the companion said,
      thought, saw or concluded can't replace anything, however new it is.
    - The newer one has to say that something changed, and what it is now. Two
      statements that only differ can both be true: tea and coffee.
    - The whole memory has to be that one statement. With anything else in it, it
      isn't understood, and stays.
    - A question about the past gets everything.

Nothing is changed, stored or logged. It only compares the memories it is given:
once the newer one is corrected or erased, the older one is simply back. It knows
a few plain English sentences about where the owner lives, what they drink and
which editor they use, and no names of any of those.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import NamedTuple, Optional

MAX_CHARS = 200                     # a longer memory is never one plain statement


class Statement(NamedTuple):
    subject: str                    # "" when the sentence doesn't tell
    value: str                      # what it is now
    gone: str                       # what it no longer is, if that is named
    moved_on: bool                  # whatever it was before, that is over
    times: frozenset                # the part of the day or week it is about


_TAG = re.compile(r"^(?:\d{4}-\d\d-\d\d \d\d:\d\d )?(?:\[user\] )?")
_TIMES = frozenset("morning afternoon evening night weekend monday tuesday wednesday thursday friday saturday sunday".split())
# With one of these in it, a name is no plain name, and the sentence says more than
# is understood here ("tea and coffee", "tea with milk", "tea today").
_NOT_A_NAME = frozenset(
    "a an the my our your his her their its this that these those it them one some any no not never more less much enough too and or but nor "
    "with without at in on for from to by of near like than as if when while until unless because after before during only just except also "
    "again back maybe almost sometimes often usually once temporarily temporary today tonight tomorrow yesterday is was were be i you we they".split()
)

_WORD = r"\w(?:[\w'+#&-]|\.(?=\w))*"
_WHEN = (r"(?: (?:now|nowadays|currently|these days|at the moment|every (?:day|morning|afternoon|evening|night|weekend)"
         r"|in the (?:morning|afternoon|evening)|at night|(?:last|this) (?:week|month|year)))*")
_EDITOR = r"(?P<editor>(?:the |my )?(?:text |code )?editor )?"


def _name(group: str) -> str:
    return rf"(?P<{group}>{_WORD}(?: {_WORD}){{0,3}}?)"


def _form(pattern: str) -> re.Pattern:
    return re.compile(r"(?:(?:oh|hey|well|so|actually|btw|by the way),? )*" + pattern)


# (subject, sentence). Group "now" makes the sentence a change by itself.
_FORMS = [
    ("home", _form(rf"i (?:still |currently |(?P<now>now ))?live in {_name('value')}(?P<when>{_WHEN})")),
    ("home", _form(rf"i (?:have )?(?P<now>moved) house(?:,? and (?:now )?live in| to| from {_name('gone')} to) {_name('value')}(?P<when>{_WHEN})")),
    ("drink", _form(rf"i (?:now |usually |always |mostly )?drink {_name('value')}{_WHEN}"
                    rf"(?:(?:(?:,|,? and) no more|,? instead of) {_name('gone')}{_WHEN})?")),
    ("drink", _form(rf"i (?:have )?stopped drinking {_name('gone')}(?:,|,? and) (?:now )?(?:it is|i drink) (?:now )?{_name('value')}{_WHEN}")),
    ("drink", _form(rf"i (?:have )?(?:stopped with|quit|gave up|given up) {_name('gone')}(?:,|,? and) "
                    rf"(?:now )?i drink (?:now )?{_name('value')}{_WHEN}")),
    # Only an editor when it says so: "I write in Dutch".
    ("writing", _form(rf"i (?:now )?(?:write|code|edit)(?: everything| all my \w+)? in {_EDITOR}{_name('value')}{_WHEN}")),
    ("editor", _form(rf"my (?:main |preferred |favou?rite )?(?:text |code )?editor is (?P<now>now )?{_name('value')}(?P<when>{_WHEN})")),
    ("", _form(rf"i (?:have )?(?:moved|switched|changed) from (?:(?:the |my )?editor )?{_name('gone')} to {_EDITOR}{_name('value')}{_WHEN}")),
    ("", _form(rf"i (?:have )?(?:stopped with|quit|gave up|given up) {_name('gone')}(?:,|,? and) "
               rf"(?:now )?it is (?:now )?{_name('value')}{_WHEN}")),
]

_ABOUT_THE_PAST = re.compile(
    r"\b(?:used to|before|previous(?:ly)?|former(?:ly)?|earlier|past|history|once|did|was|were|had|first|original(?:ly)?|old|older|ago|then|last"
    r"|until|since|ever|changed?|changes|moved?|switch(?:ed)?|stop(?:ped)?|quit|(?:19|20)\d\d"
    r"|in (?:january|february|march|april|may|june|july|august|september|october|november|december))\b"
)


def _plain(text: str) -> str:
    text = " ".join((text or "").casefold().replace("\u2019", "'").split())
    return text.replace("i've ", "i have ").replace("it's ", "it is ")


def understand(content: str) -> Optional[Statement]:
    """What a memory of the owner says, when it is one plain statement."""
    if not content or len(content) > MAX_CHARS:
        return None
    text = _plain(_TAG.sub("", content)).rstrip(" .!")
    for subject, form in _FORMS:
        found = form.fullmatch(text)
        if not found:
            continue
        said = found.groupdict()
        value, gone = said["value"], said.get("gone") or ""
        if _NOT_A_NAME & {*value.split(), *gone.split()}:
            continue
        moved_on = bool(said.get("now")) or bool(re.search(r"\b(?:now|nowadays|these days)\b", said.get("when") or ""))
        return Statement("editor" if said.get("editor") else subject, value, gone, moved_on,
                         _TIMES & set(re.findall(r"\w+", text)))
    return None


def _replaces(new: Statement, old: Statement) -> bool:
    if new.value == old.value or new.times - old.times:         # "in the evening" says nothing about the morning
        return False
    if new.moved_on and new.subject == old.subject:
        return True
    if new.subject:
        same = new.subject == old.subject or (new.subject, old.subject) == ("editor", "writing")
    else:
        # "I switched from Java to Python" doesn't tell what it is about. It can end
        # a drink or an editor of that name, but never where the owner lives. And a
        # sentence that doesn't tell is never replaced itself.
        same = old.subject in ("drink", "editor")
    if not same or not new.gone:
        return False
    # Without coffee there is no black coffee either. York isn't New York.
    return old.value == new.gone or (old.subject == "drink" and old.value.endswith(" " + new.gone))


def _moment(memory: dict):
    """(time, number), or None when it can't be told which is newer."""
    try:
        when = datetime.fromisoformat(memory["created_at"])
        return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)), int(memory["id"])
    except (KeyError, TypeError, ValueError):
        return None


def current(memories: list, query: str = "") -> list:
    """The memories in the same order, without what the owner has replaced since.

    Give it only what may be seen: a hidden memory must not replace anything."""
    if _ABOUT_THE_PAST.search(_plain(query)):
        return memories
    said = []
    for n, m in enumerate(memories):
        if m.get("source") == "USER_STATED" and (statement := understand(m.get("content", ""))) and (moment := _moment(m)):
            said.append((moment, n, statement))
    # One that is replaced itself still counts: who went from coffee to tea to cocoa
    # doesn't drink coffee.
    over = {n for when, n, old in said if any(later > when and _replaces(new, old) for later, _, new in said)}
    return [m for n, m in enumerate(memories) if n not in over] if over else memories


def across(*lists: list, query: str = "") -> list:
    """current() for lists that end up in one prompt: a newer version in one of them
    also replaces the older one in another. Gives the same lists, in their own order."""
    kept = {id(m) for m in current([m for memories in lists for m in memories], query)}
    return [[m for m in memories if id(m) in kept] for memories in lists]
