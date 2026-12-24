"""
icon_layout.py: planning a playful arrangement of icons, carrying it out and undoing it.

Nothing uses this yet, and it can't reach a real desktop: it only knows the snapshot and
the `desk` it is given, and so far there is only a made-up one, in tests/test_icon_layout.py.
See docs/icon_layout.md for what a real one would have to promise first.

    plan, why = plan_layout(desk.read(), HOUSE, four_ids, allowed, pins | corrected)
    result = arrange(plan, desk, guards, keep)
    result = undo(result.record, desk, guards, keep)

It is not all or nothing. Icons move one at a time, and between two of them anything can
happen. So:

    - Each move only counts for the layout that was read (its revision), and the whole
      layout is read again after it. Anything unexpected ends it there.
    - What is about to happen is kept (`keep`) before it is done. After a crash the
      record still has every icon that may have moved.
    - When it stops halfway nothing is put back by itself: that would be more moves in a
      layout we just found we don't know. The owner can undo, now or later.
    - Undo moves an icon only if it is still where it was put, and never a pinned one.
    - When anything at all changed since, by whoever, undo first needs the owner to agree
      to the layout as it is now. Where an icon lies doesn't tell who put it there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Callable, Optional

MAX_SIDE, MAX_ICONS, MAX_SLOTS = 64, 500, 32

# What the desk made up for an icon and keeps for as long as the icon exists. The form is
# fixed so that a row number or the name under an icon can't be used by mistake.
_ID = re.compile(r"id:[0-9a-f]{16,64}")


@dataclass(frozen=True)
class Icon:
    id: str
    x: int                          # in cells of the grid, not in pixels
    y: int


@dataclass(frozen=True)
class Snapshot:
    desktop: str                    # which desktop this is
    revision: str                   # another one after every change, whoever made it
    cols: int
    rows: int
    icons: tuple                    # of Icon, all of them


@dataclass(frozen=True)
class Shape:
    name: str
    slots: tuple                    # (x, y) from the top left, one for each icon
    clear: tuple = ()               # and what has to stay empty


@dataclass(frozen=True)
class Step:
    id: str
    start: tuple
    to: tuple


@dataclass(frozen=True)
class Plan:
    base: Snapshot                  # only good for exactly this
    shape: Shape
    at: tuple
    steps: tuple


@dataclass(frozen=True)
class Move:
    id: str
    start: tuple
    to: tuple
    sure: bool                      # False: it was about to move, so it can be at either


@dataclass(frozen=True)
class Record:
    """What undo needs. Each arrangement has its own."""
    desktop: str
    revision: str                   # the last layout that was exactly as expected
    moves: tuple = ()


@dataclass(frozen=True)
class Guards:
    """Asked again before every move. Anything but a clear answer means no."""
    gaming: Callable[[], str]       # "yes", "no" or "unknown"
    pins: Callable[[], set]         # ids the owner said to leave alone
    allowed: Callable[[], set]      # ids the owner lets the companion play with


@dataclass(frozen=True)
class Result:
    status: str                     # "done", "refused" (nothing was moved) or "stopped" (something was, or may have been)
    why: str = ""
    record: Optional[Record] = None # what can still be undone
    skipped: tuple = ()             # (id, reason), by undo


# Two walls of two icons, room for the companion in between, and a roof above.
HOUSE = Shape("house", slots=((0, 2), (3, 2), (0, 1), (3, 1)),
              clear=((0, 0), (1, 0), (2, 0), (3, 0), (1, 1), (2, 1), (1, 2), (2, 2)))


# ── Whether something makes sense. None of these raises. ─────────────────────


def _is_id(value) -> bool:
    return type(value) is str and _ID.fullmatch(value) is not None


def _is_name(value) -> bool:
    return type(value) is str and 0 < len(value) <= 200


def _is_cell(value, cols: int = MAX_SIDE, rows: int = MAX_SIDE) -> bool:
    return (type(value) is tuple and len(value) == 2 and all(type(n) is int for n in value)
            and 0 <= value[0] < cols and 0 <= value[1] < rows)


def _ids(value) -> Optional[frozenset]:
    """A set of ids, or None when it isn't one."""
    return frozenset(value) if isinstance(value, (set, frozenset)) and all(map(_is_id, value)) else None


def _good_snapshot(s) -> bool:
    if type(s) is not Snapshot or not _is_name(s.desktop) or not _is_name(s.revision):
        return False
    if not all(type(n) is int and 0 < n <= MAX_SIDE for n in (s.cols, s.rows)):
        return False
    if type(s.icons) is not tuple or len(s.icons) > MAX_ICONS:
        return False
    if not all(type(i) is Icon and _is_id(i.id) and _is_cell((i.x, i.y), s.cols, s.rows) for i in s.icons):
        return False
    return len({i.id for i in s.icons}) == len({(i.x, i.y) for i in s.icons}) == len(s.icons)


def _good_shape(s) -> bool:
    if type(s) is not Shape or type(s.slots) is not tuple or type(s.clear) is not tuple:
        return False
    cells = s.slots + s.clear
    return 0 < len(s.slots) <= MAX_SLOTS and len(cells) <= MAX_ICONS and all(map(_is_cell, cells)) and len(set(cells)) == len(cells)


def _good_plan(plan) -> bool:
    """Goes through all steps, so a plan that was changed or shortened is found too."""
    if type(plan) is not Plan or not _good_snapshot(plan.base) or not _good_shape(plan.shape):
        return False
    base = plan.base
    if not _is_cell(plan.at) or type(plan.steps) is not tuple or not 0 < len(plan.steps) <= MAX_SLOTS:
        return False
    slots, clear = _placed(plan.shape.slots, plan.at), _placed(plan.shape.clear, plan.at)
    if not all(_is_cell(c, base.cols, base.rows) for c in slots + clear):
        return False
    places, moved = _places(base), set()
    for step in plan.steps:
        if type(step) is not Step or not _is_id(step.id) or not _is_cell(step.start) or not _is_cell(step.to):
            return False
        if step.id in moved or places.get(step.id) != step.start or step.to not in slots or step.to in places.values():
            return False
        moved.add(step.id)
        places[step.id] = step.to
    taken = set(places.values())
    return taken.issuperset(slots) and taken.isdisjoint(clear)


def _good_record(record) -> bool:
    if type(record) is not Record or not _is_name(record.desktop) or not _is_name(record.revision):
        return False
    moves = record.moves
    if type(moves) is not tuple or len(moves) > MAX_SLOTS:
        return False
    if not all(type(m) is Move and _is_id(m.id) and _is_cell(m.start) and _is_cell(m.to) and m.start != m.to and type(m.sure) is bool for m in moves):
        return False
    return len({m.id for m in moves}) == len({m.start for m in moves}) == len({m.to for m in moves}) == len(moves)


# ── Small helpers ────────────────────────────────────────────────────────────


def _places(snapshot: Snapshot) -> dict:
    return {i.id: (i.x, i.y) for i in snapshot.icons}


def _placed(cells: tuple, at: tuple) -> tuple:
    return tuple((at[0] + x, at[1] + y) for x, y in cells)


def _same(a: Snapshot, b: Snapshot) -> bool:
    """The order in which the icons were read means nothing."""
    return replace(a, icons=()) == replace(b, icons=()) and _places(a) == _places(b)


def _read(desk) -> Optional[Snapshot]:
    try:
        snapshot = desk.read()
    except Exception:
        return None
    return snapshot if _good_snapshot(snapshot) else None


def _ask_ids(ask) -> Optional[frozenset]:
    try:
        return _ids(ask())
    except Exception:
        return None


def _no_game(ask) -> bool:
    try:
        gaming = ask()
    except Exception:
        return False
    return type(gaming) is str and gaming == "no"


def _kept(keep, record: Record) -> bool:
    try:
        keep(record)
        return True
    except Exception:
        return False


# ── Planning ─────────────────────────────────────────────────────────────────


def plan_layout(snapshot: Snapshot, shape: Shape, icons, allowed, stay) -> tuple:
    """(Plan, "") or (None, why not). Moves nothing and asks nothing.

    icons      the ids to use, exactly one for each slot
    allowed    ids the owner lets the companion play with
    stay       ids that may not move: the pins, and what corrections() gave

    The nearest place is chosen where nothing else is in the way. An icon that is on a
    slot already stays there. So every free slot really is empty, and the steps never put
    two icons in one place, not even for a moment."""
    if not _good_snapshot(snapshot):
        return None, "snapshot"
    if not _good_shape(shape):
        return None, "shape"
    allowed, stay = _ids(allowed), _ids(stay)
    if allowed is None or stay is None or not isinstance(icons, (list, tuple)) or not all(map(_is_id, icons)):
        return None, "ids"
    if len(set(icons)) != len(icons) or len(icons) != len(shape.slots):
        return None, "partial"
    places, chosen = _places(snapshot), set(icons)
    if not chosen <= places.keys():
        return None, "missing"
    if not chosen <= allowed:
        return None, "not allowed"
    if chosen & stay:
        return None, "pinned"
    others = {place for i, place in places.items() if i not in chosen}
    best = None
    for y in range(snapshot.rows):
        for x in range(snapshot.cols):
            slots, clear = _placed(shape.slots, (x, y)), _placed(shape.clear, (x, y))
            if not all(_is_cell(c, snapshot.cols, snapshot.rows) and c not in others for c in slots + clear):
                continue
            steps, far = _to_slots({i: places[i] for i in icons}, slots)
            if best is None or far < best[0]:
                best = far, Plan(snapshot, shape, (x, y), steps)
    if best is None:
        return None, "no room"
    return (best[1], "") if best[1].steps else (None, "already")


def _to_slots(places: dict, slots: tuple) -> tuple:
    """(steps, how far in all): each free slot gets the nearest icon that needs one."""
    todo = [i for i, place in places.items() if place not in slots]
    steps, far = [], 0
    for slot in slots:
        if not todo or slot in places.values():
            continue

        def way(i):
            return abs(places[i][0] - slot[0]) + abs(places[i][1] - slot[1])

        nearest = min(todo, key=way)
        todo.remove(nearest)
        steps.append(Step(nearest, places[nearest], slot))
        far += way(nearest)
    return tuple(steps), far


def corrections(record: Record, snapshot: Snapshot) -> dict:
    """{id: where it is now} for what the owner put elsewhere after the companion moved
    it. The caller keeps these and gives them to plan_layout as `stay`, so the companion
    doesn't do it again. Ask before undo(). An icon that is gone, or of which it isn't
    sure that it was moved, says nothing about what the owner wants."""
    if not _good_record(record) or not _good_snapshot(snapshot) or record.desktop != snapshot.desktop:
        return {}
    places = _places(snapshot)
    return {m.id: places[m.id] for m in record.moves if m.sure and m.id in places and places[m.id] != m.to}


# ── Moving ───────────────────────────────────────────────────────────────────


def arrange(plan: Plan, desk, guards: Guards, keep: Callable[[Record], None]) -> Result:
    """Carry out a plan, only on the exact layout it was made for.

    desk    read() gives a Snapshot. move(id, x, y, revision) moves that icon only if the
            layout still has that revision, and gives the new one, or None when it hasn't.
    keep    stores a Record, replacing the one before of this arrangement. An error in it
            ends the arranging."""
    if not _good_plan(plan):
        return Result("refused", "plan")
    if type(guards) is not Guards:
        return Result("refused", "guards")

    def may(steps) -> str:
        if not _no_game(guards.gaming):     # first: looking for a game can take seconds
            return "gaming"
        allowed, pins = _ask_ids(guards.allowed), _ask_ids(guards.pins)
        if pins is None or allowed is None:
            return "ids"
        if any(s.id in pins for s in steps):
            return "pinned"
        return "not allowed" if any(s.id not in allowed for s in steps) else ""

    why = may(plan.steps)
    if why:
        return Result("refused", why)
    now = _read(desk)
    if now is None:
        return Result("refused", "snapshot")
    if not _same(now, plan.base):
        return Result("refused", "changed")

    def notes(record, step) -> tuple:
        def with_it(sure):
            return replace(record, moves=record.moves + (Move(step.id, step.start, step.to, sure),))
        return with_it(False), with_it(True)

    result = _carry_out(desk, now, plan.steps, may, keep, Record(now.desktop, now.revision), notes)
    return result if result.record.moves else replace(result, record=None)


def preview_undo(record: Record, snapshot: Snapshot, pins) -> tuple:
    """(steps, skipped, why not) of undoing in this layout. Moves nothing. For showing the
    owner what they agree to, when undo() says that something changed."""
    pinned = _ids(pins)
    if not _good_record(record):
        return (), (), "record"
    if pinned is None:
        return (), (), "ids"
    if not _good_snapshot(snapshot):
        return (), (), "snapshot"
    if snapshot.desktop != record.desktop:
        return (), (), "another desktop"
    steps, skipped, _, why = _way_back(record, snapshot, pinned)
    return steps, skipped, why


def undo(record: Record, desk, guards: Guards, keep: Callable[[Record], None], agreed: Optional[str] = None) -> Result:
    """Put back what an arrangement moved. Only the owner starts this, so it doesn't matter
    what the companion may play with. Without a clear answer that there is no game it waits.

    agreed      the revision of the layout the owner has looked at (preview_undo) and said
                yes to. Needed when anything changed since the record was made: an icon
                can lie where we put it because the owner wants it there.

    An icon that is pinned, that was moved since, or that is gone, is skipped. Only the
    pinned ones stay in the record, for when the pin is taken off. When an old place is
    taken, nothing is moved at all."""
    if not _good_record(record):
        return Result("refused", "record")
    if type(guards) is not Guards:
        return Result("refused", "guards", record)
    if not record.moves:
        return Result("refused", "nothing", record)

    def may(steps) -> str:
        if not _no_game(guards.gaming):
            return "gaming"
        pinned = _ask_ids(guards.pins)
        return "ids" if pinned is None else "pinned" if any(s.id in pinned for s in steps) else ""

    why = may(())
    if why:
        return Result("refused", why, record)
    pinned, now = _ask_ids(guards.pins), _read(desk)
    if pinned is None:
        return Result("refused", "ids", record)
    if now is None:
        return Result("refused", "snapshot", record)
    if now.desktop != record.desktop:
        return Result("refused", "another desktop", record)
    if now.revision not in (record.revision, agreed):
        return Result("refused", "changed", record)
    steps, skipped, left, why = _way_back(record, now, pinned)
    if why:
        return Result("refused", why, record, skipped)

    def notes(record, step) -> tuple:
        return (replace(record, moves=tuple(replace(m, sure=False) if m.id == step.id else m for m in record.moves)),
                replace(record, moves=tuple(m for m in record.moves if m.id != step.id)))

    result = _carry_out(desk, now, steps, may, keep, Record(now.desktop, now.revision, left), notes)
    if result.status == "refused":
        _kept(keep, record)                 # as if it was never asked, also the agreement
        return replace(result, record=record)
    return replace(result, skipped=skipped, record=result.record if result.record.moves else None)


def _way_back(record: Record, now: Snapshot, pinned: frozenset) -> tuple:
    """(steps, skipped, the moves that are not skipped or only for a pin, why not)"""
    places, steps, skipped, left = _places(now), [], [], []
    for m in reversed(record.moves):        # backwards, so each old place is free again in time
        place = places.get(m.id)
        if place is None:
            skipped.append((m.id, "missing"))
        elif place == m.start and not m.sure:
            pass                            # it never moved, or was put back already
        elif place != m.to:
            skipped.append((m.id, "moved"))
        elif m.id in pinned:
            skipped.append((m.id, "pinned"))
            left.append(m)
        elif not _is_cell(m.start, now.cols, now.rows):
            return (), (), (), "outside"
        elif m.start in places.values():
            return (), (), (), "collision"
        else:
            left.append(m)
            steps.append(Step(m.id, m.to, m.start))
            places[m.id] = m.start
    why = "" if steps else "pinned" if left else "nothing"
    return tuple(steps), tuple(skipped), tuple(reversed(left)), why


def _carry_out(desk, now: Snapshot, steps: tuple, may, keep, record: Record, notes) -> Result:
    """notes(record, step): (the record while it is moved, the record after that).

    The record only gets the new revision when the layout is exactly as expected. After
    any surprise it keeps the older one, so that undo asks the owner first."""
    touched = False

    def end(why: str, record: Record) -> Result:
        return Result("stopped" if touched else "refused", why, record)

    for n, step in enumerate(steps):
        during, after = notes(record, step)
        if not _kept(keep, during):
            return end("keep", record)
        why = may(steps[n:])                # after keeping, which takes time; right before moving
        if why:
            _kept(keep, record)             # if this fails, `during` is still true
            return end(why, record)
        try:
            revision = desk.move(step.id, *step.to, now.revision)
        except Exception:
            touched = True
            return end("move failed", during)
        if revision is None:
            _kept(keep, record)
            return end("changed", record)
        touched = True
        seen = _read(desk)
        if seen is None:
            return end("snapshot", during)
        there = seen.desktop == now.desktop and _places(seen).get(step.id) == step.to
        if _is_name(revision) and revision != now.revision:
            now = replace(now, revision=revision, icons=tuple(
                Icon(i.id, *step.to) if i.id == step.id else i for i in now.icons))
            as_expected = _same(seen, now)
        else:
            as_expected = False             # it doesn't keep its promise, so nothing it says counts
        record = replace(after, revision=now.revision) if as_expected else after if there else during
        if not _kept(keep, record):
            return end("keep", record)
        if not as_expected:
            return end("changed", record)
    return Result("done", "", record)
