"""Arranging icons on a made-up desk (mindful/core/icon_layout.py).
No desktop, no files, no window, no model. Run: python -m pytest tests/test_icon_layout.py"""
import ast
import os
import random
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from mindful.core import icon_layout as layout  # noqa: E402
from mindful.core.icon_layout import HOUSE, Guards, Icon, Move, Plan, Record, Shape, Snapshot, Step, arrange, corrections, plan_layout, preview_undo, undo  # noqa: E402

COLS, ROWS = 12, 6


def ID(n):
    return f"id:{n:016x}"


FOUR = tuple(ID(n) for n in range(4))
OTHER = ID(9)
# The top row can only be roof, so all four have to move for a house.
START = {FOUR[0]: (1, 0), FOUR[1]: (4, 0), FOUR[2]: (7, 0), FOUR[3]: (10, 0), OTHER: (11, 5)}


class Crash(BaseException):
    """The power goes out: nothing in the code under test may catch this."""


class Desk:
    """Keeps what icon_layout asks of a desk. before and after are called around each
    move, with how many there were."""

    def __init__(self, places=None, name="desk one"):
        self.places, self.name, self.changes = dict(START if places is None else places), name, 0
        self.moves, self.reads = [], 0
        self.before = self.after = lambda n: None

    @property
    def revision(self):
        return f"{self.name} {self.changes}"

    def read(self):
        self.reads += 1
        icons = [Icon(i, *place) for i, place in self.places.items()]
        random.shuffle(icons)                       # the order means nothing
        return Snapshot(self.name, self.revision, COLS, ROWS, tuple(icons))

    def owner_moves(self, icon, place):
        if place is None:
            del self.places[icon]
        else:
            assert place not in self.places.values()
            self.places[icon] = place
        self.changes += 1

    def move(self, icon, x, y, revision):
        self.before(len(self.moves))
        if revision != self.revision:
            return None
        assert (x, y) not in self.places.values(), "two icons in one place"
        self.places[icon] = (x, y)
        self.changes += 1
        self.moves.append(icon)
        given = self.revision
        self.after(len(self.moves))
        return given


class Base(unittest.TestCase):
    def setUp(self):
        self.desk, self.kept = Desk(), []
        self.pins, self.allowed, self.game = set(), set(FOUR), "no"
        self.guards = Guards(gaming=lambda: self.game, pins=lambda: self.pins, allowed=lambda: self.allowed)

    def plan(self, icons=FOUR, stay=frozenset(), shape=HOUSE):
        plan, why = plan_layout(self.desk.read(), shape, icons, self.allowed, self.pins | set(stay))
        self.assertEqual(why, "")
        return plan

    def arrange(self, plan=None):
        return arrange(plan or self.plan(), self.desk, self.guards, self.kept.append)

    def undo(self, record):
        return undo(record, self.desk, self.guards, self.kept.append)

    def undo_agreed(self, record, first="changed"):
        """It refuses, the owner looks at the layout and says yes. first: why it refuses."""
        places, moves = dict(self.desk.places), len(self.desk.moves)
        self.assertRefused(self.undo(record), first)
        self.assertEqual((self.desk.places, len(self.desk.moves)), (places, moves))
        return undo(record, self.desk, self.guards, self.kept.append, agreed=self.desk.revision)

    def built(self):
        result = self.arrange()
        self.assertEqual((result.status, result.why), ("done", ""))
        return result.record

    def assertRefused(self, result, why):
        self.assertEqual((result.status, result.why), ("refused", why))

    def assertStopped(self, result, why, moved):
        self.assertEqual((result.status, result.why, len(self.desk.moves)), ("stopped", why, moved))


class PlanTest(Base):
    def refused(self, why, snapshot=None, shape=HOUSE, icons=FOUR, allowed=None, stay=frozenset()):
        plan, reason = plan_layout(snapshot or self.desk.read(), shape, icons, self.allowed if allowed is None else allowed, stay)
        self.assertEqual((plan, reason), (None, why))

    def test_a_house(self):
        plan = self.plan()
        slots = {(plan.at[0] + x, plan.at[1] + y) for x, y in HOUSE.slots}
        self.assertEqual({s.to for s in plan.steps}, slots)
        self.assertEqual({s.id: s.start for s in plan.steps}, {i: START[i] for i in FOUR})
        self.assertEqual((self.desk.moves, self.desk.places), ([], START))
        again = self.plan()                         # read in another order, and still the same
        self.assertEqual((again.at, again.steps), (plan.at, plan.steps))

    def test_made_up_desks(self):
        """Whatever is planned can be carried out, and leaves the others alone."""
        dice, planned = random.Random(7), 0
        cells = [(x, y) for x in range(COLS) for y in range(ROWS)]
        for _ in range(150):
            count = dice.randrange(4, 24)
            start = dict(zip(map(ID, range(count)), dice.sample(cells, count)))
            self.desk = Desk(start)
            plan, why = plan_layout(self.desk.read(), HOUSE, FOUR, self.allowed, set())
            if plan is None:
                self.assertIn(why, ("no room", "already"))
                continue
            planned += 1
            result = self.arrange(plan)
            self.assertEqual(result.status, "done")
            self.assertEqual({i: p for i, p in self.desk.places.items() if i not in FOUR}, {i: p for i, p in start.items() if i not in FOUR})
            self.assertIsNone(plan_layout(self.desk.read(), HOUSE, FOUR, self.allowed, set())[0])
            self.assertEqual(self.undo(result.record).status, "done")
            self.assertEqual(self.desk.places, start)
        self.assertGreater(planned, 50)

    def test_which_icons(self):
        self.refused("partial", icons=FOUR[:3])
        self.refused("partial", icons=FOUR + (OTHER,))
        self.refused("partial", icons=FOUR[:3] + FOUR[:1])
        self.refused("missing", icons=FOUR[:3] + (ID(77),))
        self.refused("not allowed", allowed=set(FOUR[:3]))
        self.refused("not allowed", allowed=set())
        self.refused("pinned", stay={FOUR[2]})

    def test_a_row_number_or_a_name_is_no_id(self):
        for bad in (0, "0", "Books", None, "id:12", "id:" + "G" * 16, ID(1).upper(), ID(1) + "\n", b"id:0000000000000001"):
            with self.subTest(bad=bad):
                self.refused("ids", icons=FOUR[:3] + (bad,))
                self.refused("ids", stay={bad})
                self.refused("snapshot", snapshot=replace(self.desk.read(), icons=(Icon(bad, 0, 0),)))
        self.refused("ids", stay=[FOUR[0]])
        self.refused("ids", allowed="all")
        self.refused("ids", icons=None)

    def test_a_snapshot_that_makes_no_sense(self):
        good, icon = self.desk.read(), Icon(ID(1), 1, 1)
        for bad in (None, {}, replace(good, desktop=""), replace(good, desktop=None), replace(good, revision=""), replace(good, revision=5),
                    replace(good, cols=0), replace(good, cols=True), replace(good, cols=12.0), replace(good, rows=65), replace(good, icons=list(good.icons)),
                    replace(good, icons=(icon, icon)), replace(good, icons=(icon, replace(icon, x=2))), replace(good, icons=(icon, replace(icon, id=ID(2)))),
                    replace(good, icons=(replace(icon, x=-1),)), replace(good, icons=(replace(icon, x=COLS),)), replace(good, icons=(replace(icon, y=1.0),)),
                    replace(good, icons=(replace(icon, x=float("nan")),)), replace(good, icons=(None,)),
                    replace(good, icons=tuple(Icon(ID(n), n % 64, n // 64) for n in range(501)), cols=64, rows=64)):
            with self.subTest(bad=str(bad)[:80]):
                self.assertEqual(plan_layout(bad, HOUSE, FOUR, self.allowed, set()), (None, "snapshot"))
                self.assertEqual(corrections(Record("desk one", "1"), bad), {})
                self.assertEqual(preview_undo(Record("desk one", "1"), bad, set()), ((), (), "snapshot"))

    def test_a_shape_that_makes_no_sense(self):
        for bad in (None, Shape("none", ()), Shape("list", [(0, 0)]), Shape("twice", ((0, 0), (0, 0))), Shape("both", ((0, 0),), ((0, 0),)),
                    Shape("outside", ((-1, 0),)), Shape("text", (("0", 0),)), Shape("many", tuple((x, 0) for x in range(33)))):
            with self.subTest(bad=bad):
                self.refused("shape", shape=bad)

    def test_no_room(self):
        full = {(x, y): ID(100 + x + y * COLS) for x in range(COLS) for y in range(ROWS) if (x + y) % 2}
        self.desk = Desk({**{i: p for p, i in full.items()}, **dict(zip(FOUR, ((0, 0), (2, 0), (4, 0), (6, 0))))})
        self.refused("no room")
        self.desk = Desk()
        self.refused("no room", shape=Shape("wide", tuple((x * 4, 0) for x in range(4))))

    def test_already_there(self):
        self.built()
        self.refused("already")

    def test_one_on_a_slot_stays_there(self):
        plan = self.plan()
        self.arrange(plan)
        wall = (plan.at[0] + 3, plan.at[1] + 1)
        icon = next(i for i, place in self.desk.places.items() if place == wall)
        beside = (wall[0] + 1, wall[1])
        self.desk.owner_moves(icon, beside)
        self.assertEqual(self.plan().steps, (Step(icon, beside, wall),))


class ArrangeTest(Base):
    def test_it_is_kept_before_it_is_done(self):
        seen = []
        self.desk.before = lambda n: seen.append((n, self.kept[-1].moves[-1].sure, len(self.kept[-1].moves)))
        record = self.built()
        self.assertEqual(seen, [(n, False, n + 1) for n in range(4)])
        self.assertEqual(self.kept[-1], record)
        self.assertEqual([m.sure for m in record.moves], [True] * 4)
        self.assertEqual(self.desk.places[OTHER], START[OTHER])

    def test_a_game_or_not_knowing(self):
        def blind():
            raise OSError

        plan = self.plan()
        for game in ("yes", "unknown", None, "", "NO", False, 0, ["no"]):
            with self.subTest(game=game):
                self.game = game
                self.assertRefused(self.arrange(plan), "gaming")
        self.guards = replace(self.guards, gaming=blind)
        self.assertRefused(self.arrange(plan), "gaming")
        self.assertEqual((self.desk.moves, self.kept, self.desk.places), ([], [], START))

    def test_what_may_move_cannot_be_told(self):
        def broken():
            raise OSError

        plan = self.plan()
        for name in ("pins", "allowed"):
            for ask in (broken, lambda: None, lambda: list(FOUR), lambda: {"Books"}, lambda: {0}):
                self.assertRefused(arrange(plan, self.desk, replace(self.guards, **{name: ask}), self.kept.append), "ids")
        self.assertRefused(arrange(plan, self.desk, None, self.kept.append), "guards")
        self.assertEqual(self.desk.moves, [])

    def test_pinned_or_no_longer_allowed_since_the_plan(self):
        plan = self.plan()
        self.pins = {plan.steps[-1].id}
        self.assertRefused(self.arrange(plan), "pinned")
        self.pins, self.allowed = set(), set(FOUR[1:])
        self.assertRefused(self.arrange(plan), "not allowed")
        self.assertEqual(self.desk.moves, [])

    def test_only_for_the_layout_it_was_made_for(self):
        def back():
            self.desk.owner_moves(OTHER, (0, 0))
            self.desk.owner_moves(OTHER, START[OTHER])          # it looks the same, and yet someone was busy

        for change in (lambda: self.desk.owner_moves(FOUR[0], (0, 0)), lambda: self.desk.owner_moves(OTHER, (0, 0)), lambda: self.desk.owner_moves(OTHER, None),
                       lambda: self.desk.owner_moves(ID(50), (0, 0)), back, lambda: setattr(self.desk, "name", "desk two")):
            self.desk = Desk()
            plan = self.plan()
            change()
            places = dict(self.desk.places)
            self.assertRefused(self.arrange(plan), "changed")
            self.assertEqual((self.desk.places, self.desk.moves, self.kept), (places, [], []))

    def test_the_same_revision_with_other_places(self):
        """A desk that forgot to give a new one."""
        plan = self.plan()
        self.desk.places[OTHER] = (0, 0)
        self.assertRefused(self.arrange(plan), "changed")

    def test_a_desk_that_cannot_be_read(self):
        def broken():
            raise OSError

        plan = self.plan()
        for read in (broken, lambda: None, lambda: replace(plan.base, cols="12")):
            self.desk.read = read
            self.assertRefused(self.arrange(plan), "snapshot")
        self.assertEqual(self.desk.moves, [])

    def test_a_plan_that_was_changed(self):
        plan = self.plan()
        a, b, c, d = plan.steps
        clear = (plan.at[0] + 1, plan.at[1] + 1)
        for bad in (None, {}, replace(plan, steps=()), replace(plan, steps=[a, b, c, d]), replace(plan, steps=(a, b, c)), replace(plan, steps=(a, b, c, c)),
                    replace(plan, steps=(a, b, c, None)), replace(plan, steps=(a, b, c, replace(d, to=c.to))), replace(plan, steps=(a, b, c, replace(d, to=clear))),
                    replace(plan, steps=(a, b, c, replace(d, to=START[OTHER]))), replace(plan, steps=(a, b, c, replace(d, start=(0, 0)))),
                    replace(plan, steps=(a, b, c, replace(d, id=ID(77)))), replace(plan, steps=(a, b, c, replace(d, id="Books"))),
                    replace(plan, steps=(a, b, c, replace(d, to=list(d.to)))), replace(plan, at=(0, 0)), replace(plan, at=(11, 5)), replace(plan, at=None),
                    replace(plan, shape=None), replace(plan, base=None), Plan(plan.base, replace(HOUSE, clear=(HOUSE.clear + ((9, 9),))), plan.at, plan.steps)):
            with self.subTest(bad=str(bad)[-120:]):
                self.assertRefused(arrange(bad, self.desk, self.guards, self.kept.append), "plan")
        self.assertEqual((self.desk.moves, self.kept), ([], []))

    def test_something_changes_halfway(self):
        """Asked again right before each move. What was moved can be undone."""
        plan = self.plan()

        def pin():
            self.pins = {plan.steps[3].id}                      # also when its turn is only later

        def forbid():
            self.allowed = set()

        for why, change in (("gaming", lambda: setattr(self, "game", "unknown")), ("pinned", pin), ("not allowed", forbid)):
            with self.subTest(why=why):
                self.setUp()
                plan = self.plan()
                self.desk.after = lambda n: change() if n == 2 else None
                result = self.arrange(plan)
                self.assertStopped(result, why, 2)
                self.assertEqual([m.id for m in result.record.moves], [s.id for s in plan.steps[:2]])
                self.assertEqual(self.kept[-1], result.record)
                self.pins, self.game = set(), "no"
                self.assertEqual(self.undo(result.record).status, "done")       # also when nothing is allowed any more
                self.assertEqual(self.desk.places, START)

    def test_a_change_while_it_looks_for_a_game(self):
        """Codex's case: that look can take seconds, so the pins are asked after it."""
        for why in ("pinned", "not allowed"):
            for n in (0, 2):
                with self.subTest(why=why, n=n):
                    self.setUp()
                    plan = self.plan()

                    def look():
                        if len(self.desk.moves) == n:
                            if why == "pinned":
                                self.pins = {plan.steps[-1].id}
                            else:
                                self.allowed = set()
                        return "no"

                    self.guards = replace(self.guards, gaming=look)
                    result = self.arrange(plan)
                    self.assertEqual((result.status, result.why, len(self.desk.moves)), ("stopped" if n else "refused", why, n))

    def test_a_game_starts_while_it_is_kept(self):
        plan = self.plan()

        def keep(record):
            self.kept.append(record)
            self.game = "yes"

        self.assertRefused(arrange(plan, self.desk, self.guards, keep), "gaming")
        self.assertEqual((self.desk.moves, self.kept[-1].moves), ([], ()))

    def test_the_owner_moves_something_just_before_a_move(self):
        for n, status in ((0, "refused"), (2, "stopped")):
            with self.subTest(n=n):
                self.setUp()
                self.desk.before = lambda done: self.desk.owner_moves(OTHER, (0, 0)) if done == n and OTHER in self.desk.places and self.desk.places[OTHER] != (0, 0) else None
                result = self.arrange()
                self.assertEqual((result.status, result.why, len(self.desk.moves)), (status, "changed", n))
                self.assertEqual(len(result.record.moves) if result.record else 0, n)
                self.assertEqual(self.desk.places[OTHER], (0, 0))

    def test_the_owner_moves_something_just_after_a_move(self):
        self.desk.after = lambda n: self.desk.owner_moves(OTHER, (0, 0)) if n == 2 else None
        result = self.arrange()
        self.assertStopped(result, "changed", 2)
        self.assertEqual([m.sure for m in result.record.moves], [True, True])
        self.assertEqual(self.undo_agreed(result.record).status, "done")
        self.assertEqual(self.desk.places, {**START, OTHER: (0, 0)})

    def test_the_owner_takes_that_very_icon_away(self):
        self.desk.after = lambda n: self.desk.owner_moves(self.desk.moves[-1], (0, 0)) if n == 2 else None
        result = self.arrange()
        self.assertStopped(result, "changed", 2)
        self.assertEqual([m.sure for m in result.record.moves], [True, False])
        icon = self.desk.moves[-1]
        again = self.undo_agreed(result.record)
        self.assertEqual((again.status, again.skipped), ("done", ((icon, "moved"),)))
        self.assertEqual(self.desk.places[icon], (0, 0))

    def test_a_move_that_fails(self):
        """It may have happened all the same. When nothing changed it didn't; otherwise the
        owner is asked."""
        def fail(n):
            if n == wanted:
                raise OSError

        for when in ("before", "after"):
            for wanted in ((0, 2) if when == "before" else (1, 3)):
                with self.subTest(when=when, wanted=wanted):
                    self.setUp()
                    setattr(self.desk, when, fail)
                    result = self.arrange()
                    self.assertEqual((result.status, result.why), ("stopped", "move failed"))
                    self.assertFalse(result.record.moves[-1].sure)
                    self.assertEqual(self.kept[-1], result.record)
                    self.assertEqual(corrections(result.record, self.desk.read()), {})
                    self.desk.before = self.desk.after = lambda n: None
                    if when == "before":
                        self.undo(result.record)
                    else:
                        self.assertEqual(self.undo_agreed(result.record).status, "done")
                    self.assertEqual(self.desk.places, START)

    def test_a_move_that_fails_and_then_the_owner_puts_it_there(self):
        """Codex's case: where it lies doesn't tell who put it there."""
        def fail(n):
            if n == 2:
                raise OSError

        plan = self.plan()
        self.desk.before = fail
        result = self.arrange(plan)
        self.assertStopped(result, "move failed", 2)
        self.desk.before = lambda n: None
        step = plan.steps[2]
        self.desk.owner_moves(step.id, step.to)
        places = dict(self.desk.places)
        self.assertRefused(self.undo(result.record), "changed")
        self.assertEqual(self.desk.places, places)
        steps, skipped, why = preview_undo(result.record, self.desk.read(), set())      # what the owner gets to see
        self.assertEqual((steps[0], len(steps), skipped, why), (Step(step.id, step.to, step.start), 3, (), ""))
        self.pins = {step.id}                                   # their way to say no to that one
        self.assertEqual(self.undo_agreed(result.record).status, "done")
        self.assertEqual(self.desk.places, {**START, step.id: step.to})

    def test_a_desk_that_does_not_keep_its_promise(self):
        move = Desk.move
        for name, lie in {"nothing moved": lambda *a: "new", "the old revision": lambda *a: (move(self.desk, *a), a[3])[1],
                          "no revision": lambda *a: (move(self.desk, *a), 5)[1], "another one": lambda *a: (move(self.desk, *a), "other")[1]}.items():
            with self.subTest(name):
                self.setUp()
                self.desk.move = lie
                result = self.arrange()
                self.assertEqual((result.status, result.why, len(result.record.moves)), ("stopped", "changed", 1))
                del self.desk.move
                self.undo_agreed(result.record, first="nothing" if name == "nothing moved" else "changed")
                self.assertEqual(self.desk.places, START)

    def test_it_cannot_be_read_after_a_move(self):
        read = self.desk.read
        self.desk.after = lambda n: setattr(self.desk, "read", lambda: None) if n == 2 else None
        result = self.arrange()
        self.assertStopped(result, "snapshot", 2)
        self.assertEqual([m.sure for m in result.record.moves], [True, False])
        self.desk.read = read
        self.assertEqual(self.undo_agreed(result.record).status, "done")
        self.assertEqual(self.desk.places, START)

    def test_it_cannot_be_kept(self):
        for fails, moved in ((1, 0), (2, 1), (3, 1), (8, 4)):
            with self.subTest(fails=fails):
                self.setUp()
                calls = []

                def keep(record):
                    calls.append(record)
                    if len(calls) >= fails:
                        raise OSError

                result = arrange(self.plan(), self.desk, self.guards, keep)
                self.assertEqual((result.status, result.why, len(self.desk.moves)), ("stopped" if moved else "refused", "keep", moved))
                if moved:
                    self.assertEqual(self.undo(result.record).status, "done")
                self.assertEqual(self.desk.places, START)

    def test_the_power_goes_out(self):
        """Only what was kept is left."""
        def crash(n):
            if n == wanted:
                raise Crash

        for when in ("before", "after"):
            for wanted in range(4) if when == "before" else range(1, 5):
                with self.subTest(when=when, wanted=wanted):
                    self.setUp()
                    setattr(self.desk, when, crash)
                    with self.assertRaises(Crash):
                        self.arrange()
                    self.desk.before = self.desk.after = lambda n: None
                    if when == "before":
                        self.undo(self.kept[-1])
                    else:
                        self.assertEqual(self.undo_agreed(self.kept[-1]).status, "done")
                    self.assertEqual(self.desk.places, START)


class UndoTest(Base):
    def test_all_of_it_and_only_once(self):
        record = self.built()
        result = self.undo(record)
        self.assertEqual((result.status, result.record, result.skipped), ("done", None, ()))
        self.assertEqual(self.desk.places, START)
        self.assertEqual(self.kept[-1].moves, ())
        self.assertRefused(self.undo(self.kept[-1]), "nothing")
        self.assertRefused(self.undo_agreed(record), "nothing")         # an old record does no harm
        self.assertEqual(self.desk.places, START)

    def test_it_waits_for_a_clear_no_game(self):
        record = self.built()
        self.kept.clear()
        for game in ("yes", "unknown", None, "NO", False):
            with self.subTest(game=game):
                self.game = game
                result = self.undo(record)
                self.assertRefused(result, "gaming")
                self.assertEqual(result.record, record)
        self.assertEqual((len(self.desk.moves), self.kept), (4, []))
        self.game, self.allowed = "no", set()                   # what the companion may do doesn't matter
        self.assertEqual(self.undo(record).status, "done")

    def test_a_game_or_a_pin_halfway(self):
        for why in ("gaming", "pinned"):
            with self.subTest(why=why):
                self.setUp()
                record = self.built()

                def look():
                    if len(self.desk.moves) == 6 and why == "pinned":
                        self.pins = set(FOUR)
                    return "yes" if len(self.desk.moves) == 6 and why == "gaming" else "no"

                guards, self.guards = self.guards, replace(self.guards, gaming=look)
                result = self.undo(record)
                self.assertStopped(result, why, 6)
                self.assertEqual((len(result.record.moves), self.kept[-1]), (2, result.record))
                self.guards, self.pins = guards, set()
                self.assertEqual(self.undo(result.record).status, "done")
                self.assertEqual(self.desk.places, START)

    def test_moved_away_and_back(self):
        """Codex's case: it looks untouched, but the owner decided it stays."""
        record = self.built()
        there = self.desk.places[FOUR[0]]
        self.desk.owner_moves(FOUR[0], (0, 0))
        self.desk.owner_moves(FOUR[0], there)
        self.assertRefused(self.undo(record), "changed")
        self.assertEqual(len(self.desk.moves), 4)

    def test_agreed_to_another_layout(self):
        record = self.built()
        self.desk.owner_moves(OTHER, (0, 0))
        looked_at = self.desk.revision
        self.desk.owner_moves(OTHER, START[OTHER])
        for agreed in (looked_at, "", None, True, 5):
            self.assertRefused(undo(record, self.desk, self.guards, self.kept.append, agreed=agreed), "changed")
        self.assertEqual(len(self.desk.moves), 4)

    def test_the_owner_is_busy_just_after_agreeing(self):
        """Nothing was moved, so nothing of it is kept either."""
        record = self.built()
        self.desk.owner_moves(FOUR[0], (0, 0))
        self.desk.before = lambda n: self.desk.owner_moves(OTHER, (1, 5))
        result = self.undo_agreed(record)
        self.assertRefused(result, "changed")
        self.assertEqual((result.record, self.kept[-1]), (record, record))

    def test_the_preview(self):
        record, pins = self.built(), {FOUR[1]}
        steps, skipped, why = preview_undo(record, self.desk.read(), pins)
        self.assertEqual((len(steps), skipped, why, len(self.desk.moves)), (3, ((FOUR[1], "pinned"),), "", 4))
        self.assertEqual({s.id: s.to for s in steps}, {i: START[i] for i in FOUR if i != FOUR[1]})
        self.assertEqual(preview_undo(record, self.desk.read(), None), ((), (), "ids"))
        self.assertEqual(preview_undo(None, self.desk.read(), set()), ((), (), "record"))
        self.assertEqual(preview_undo(record, Desk(name="desk two").read(), set()), ((), (), "another desktop"))

    def test_a_pinned_one_stays_until_the_pin_is_off(self):
        record = self.built()
        there, self.pins = self.desk.places[FOUR[1]], {FOUR[1]}
        result = self.undo(record)
        self.assertEqual((result.status, result.skipped, [m.id for m in result.record.moves]), ("done", ((FOUR[1], "pinned"),), [FOUR[1]]))
        self.assertEqual(self.desk.places, {**START, FOUR[1]: there})
        self.assertRefused(self.undo(result.record), "pinned")
        self.pins = set()
        self.assertEqual(self.undo(result.record).status, "done")
        self.assertEqual(self.desk.places, START)

    def test_what_the_owner_changed_stays(self):
        record = self.built()
        self.desk.owner_moves(FOUR[0], (0, 0))
        self.desk.owner_moves(FOUR[1], None)
        self.assertEqual(corrections(record, self.desk.read()), {FOUR[0]: (0, 0)})
        result = self.undo_agreed(record)
        self.assertEqual((result.status, sorted(result.skipped)), ("done", [(FOUR[0], "moved"), (FOUR[1], "missing")]))
        self.assertEqual(self.desk.places, {FOUR[0]: (0, 0), FOUR[2]: START[FOUR[2]], FOUR[3]: START[FOUR[3]], OTHER: START[OTHER]})

    def test_something_in_an_old_place_moves_nothing(self):
        record = self.built()
        for taken in (OTHER, FOUR[1]):
            with self.subTest(taken=taken):
                before = self.desk.places[taken]
                self.desk.owner_moves(taken, START[FOUR[0]])
                places, moves = dict(self.desk.places), len(self.desk.moves)
                result = self.undo_agreed(record)
                self.assertRefused(result, "collision")
                self.assertEqual((result.record, self.desk.places, len(self.desk.moves)), (record, places, moves))
                self.desk.owner_moves(taken, before)

    def test_another_desktop_or_a_smaller_one(self):
        record = self.built()
        name, read = self.desk.name, self.desk.read
        self.desk.name = "desk two"
        self.assertRefused(self.undo(record), "another desktop")
        self.assertEqual(corrections(record, self.desk.read()), {})
        self.desk.name = name
        self.desk.places.pop(OTHER)
        far = replace(record, moves=tuple(replace(m, start=(40, 0)) if m.id == FOUR[0] else m for m in record.moves))
        self.assertRefused(self.undo(far), "outside")
        self.desk.read = lambda: None
        self.assertRefused(self.undo(record), "snapshot")
        self.desk.read = read
        self.assertEqual(self.undo(record).status, "done")

    def test_a_record_that_makes_no_sense(self):
        good = Move(FOUR[0], (2, 2), START[FOUR[0]], True)
        fine = Record("desk one", self.desk.revision, (good,))
        self.assertEqual(preview_undo(fine, self.desk.read(), set())[2], "")
        moves = ([good], (good, good), (replace(good, id="Books"),), (replace(good, start=good.to),), (replace(good, start=(-1, 0)),), (replace(good, sure=1),),
                 (Step(good.id, good.start, good.to),), (good, Move(FOUR[1], (3, 3), good.to, True)), (good, Move(FOUR[1], good.start, (4, 0), True)))
        for bad in (None, {}, replace(fine, desktop=""), replace(fine, revision=""), replace(fine, revision=None), *(replace(fine, moves=m) for m in moves)):
            with self.subTest(bad=bad):
                self.assertRefused(self.undo(bad), "record")
                self.assertEqual(corrections(bad, self.desk.read()), {})
        self.assertEqual(self.desk.moves, [])

    def test_the_pins_cannot_be_told(self):
        record = self.built()
        self.assertRefused(undo(record, self.desk, replace(self.guards, pins=lambda: None), self.kept.append), "ids")
        self.assertRefused(undo(record, self.desk, self.guards.pins, self.kept.append), "guards")
        self.assertEqual(len(self.desk.moves), 4)

    def test_stopped_halfway_and_finished_later(self):
        def crash(n):
            if n == 6:
                raise Crash

        def fail(n):
            if n == 6:
                raise OSError

        for name, event in {"crash": crash, "fail": fail, "owner": lambda n: self.desk.owner_moves(OTHER, (0, 0)) if n == 6 else None}.items():
            with self.subTest(name):
                self.setUp()
                record = self.built()
                self.desk.after = event
                if name == "crash":
                    with self.assertRaises(Crash):
                        self.undo(record)
                else:
                    result = self.undo(record)
                    self.assertEqual(result.status, "stopped")
                    self.assertEqual(result.record, self.kept[-1])
                self.assertEqual(len(self.desk.moves), 6)
                self.assertEqual(corrections(self.kept[-1], self.desk.read()), {})          # its own doing is no wish of the owner
                self.desk.after = lambda n: None
                self.assertEqual(self.undo_agreed(self.kept[-1]).status, "done")
                self.assertEqual({i: self.desk.places[i] for i in FOUR}, {i: START[i] for i in FOUR})

    def test_two_arrangements(self):
        """Each has its own record. The newest goes first."""
        first = self.built()
        middle = dict(self.desk.places)
        second = self.arrange(self.plan(shape=Shape("row", ((0, 0), (1, 0), (2, 0), (3, 0))))).record
        self.assertEqual(self.undo(second).status, "done")
        self.assertEqual(self.desk.places, middle)
        self.assertEqual(self.undo_agreed(first).status, "done")        # the second one changed the desk since
        self.assertEqual(self.desk.places, START)


class CorrectionTest(Base):
    def test_the_companion_does_not_do_it_again(self):
        record = self.built()
        self.desk.owner_moves(FOUR[0], (0, 0))
        learned = corrections(record, self.desk.read())
        self.assertEqual(learned, {FOUR[0]: (0, 0)})
        self.assertEqual(plan_layout(self.desk.read(), HOUSE, FOUR, self.allowed, set(learned)), (None, "pinned"))
        self.allowed.add(OTHER)
        self.arrange(self.plan(icons=FOUR[1:] + (OTHER,), stay=learned))
        self.assertEqual(self.desk.places[FOUR[0]], (0, 0))

    def test_nothing_to_learn(self):
        record = self.built()
        self.assertEqual(corrections(record, self.desk.read()), {})
        self.desk.owner_moves(OTHER, (0, 0))
        self.assertEqual(corrections(record, self.desk.read()), {})


class AloneTest(unittest.TestCase):
    def test_it_reaches_nothing(self):
        tree = ast.parse(Path(layout.__file__).read_text(encoding="utf-8"))
        used = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(used, {"__future__", "re", "dataclasses", "typing"})
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertFalse(names & {"open", "exec", "eval", "compile", "getattr", "globals", "__import__", "__builtins__"})

    def test_nothing_uses_it(self):
        for path in Path(ROOT, "mindful").rglob("*.py"):
            if path.name != "icon_layout.py":
                self.assertNotIn("icon_layout", path.read_text(encoding="utf-8", errors="replace"), path)


if __name__ == "__main__":
    unittest.main()
