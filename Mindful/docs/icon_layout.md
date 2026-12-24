# Arranging icons, the safe part

**Verified in 48 mock Python checks. Nothing in the live application uses it, and it cannot reach a real desktop.** `mindful/core/icon_layout.py` plans a playful arrangement (a house of four folders), carries it out step by step and undoes it. It only works on what it is given. So far that is a made-up desk in `tests/test_icon_layout.py`. The two existing skills, `desktop_icons` and `tidy_nest`, are not changed.

It can only ask for an icon to be put in another place. There is no way in it to delete, rename, open or move a file.

## What it does

| Function | |
|---|---|
| `plan_layout(snapshot, shape, icons, allowed, stay)` | the nearest place where it fits, or why not. Moves nothing |
| `arrange(plan, desk, guards, keep)` | carries it out, only on exactly the layout it was planned for |
| `undo(record, desk, guards, keep, agreed)` | puts back what was moved |
| `preview_undo(record, snapshot, pins)` | what undo would do in this layout, to show the owner. Moves nothing |
| `corrections(record, snapshot)` | what the owner put elsewhere since, so that it isn't done again |

## The rules

- **Ids, not names or row numbers.** An id has a fixed form (`id:` and 16 to 64 hexadecimal digits), so a row number or a name is refused.
- **Only with a yes for each icon.** `allowed` holds the ids the owner lets the companion play with. Empty means none.
- **Pins hold for everyone**, also for undo. An icon the owner moved after the companion did is a correction; given as `stay`, it is left alone too.
- **Exactly this layout.** Another desktop, revision, place, or an icon more or less, and nothing begins.
- **Asked again before every move:** whether a game is running, and after that `allowed` and the pins, because looking for a game can take seconds. Only a clear "no" counts. Not knowing means stopping. A game that starts while the pins are read is only seen before the next move.
- **All or nothing in the plan, not on the desk.** Too few icons, two in one place, or a plan with steps missing is refused before anything moves. The moves themselves come one after the other.

## When something goes wrong

| `status` | Means |
|---|---|
| `done` | everything in the plan was moved, and seen there afterwards |
| `refused` | nothing was moved |
| `stopped` | something was moved, or may have been. `record` has all of it |

- **Kept before it is done.** Each move is given to `keep` as "not sure" first, and as "sure" once it has been seen. After a crash the last kept record is enough for undo.
- **Nothing is put back by itself.** After a surprise the layout isn't what we thought, and more moves could make it worse. The owner can undo when they like.
- **Undo looks first.** It moves an icon only if it is still where it was put. A pinned one stays in the record for later. What the owner moved, or what is gone, is skipped and named. If an old place is taken, nothing moves.
- **Undo needs a layout nobody touched, or a yes from the owner.** Where an icon lies doesn't tell who put it there: the owner can have moved it away and back, or finished a move that failed. So after any change, also of another icon, undo refuses with `changed`. The owner then looks at `preview_undo` and agrees to exactly that layout: its revision goes in as `agreed`. If something changes again, they are asked again. The same after a crash or a move that failed, unless nothing changed.
- **Undo waits for a clear "no game" too.** The existing skills do put things back during a game when the owner asks. Whether this should as well is a choice for later. The record stays, so nothing is lost by waiting.

## What a real desk would have to promise

None of this exists, and `desktop_icons.py` offers none of it today: it knows icons only by row number, has no revision, and says a move worked without looking.

1. An id that belongs to the icon for as long as it exists, also after sorting, renaming or a restart, and is never given to another.
2. A revision that changes with every change, whoever makes it.
3. `move()` that checks the revision and moves in one step. **If Windows has no such thing, a change by the owner in exactly that moment can be missed.** Looking first makes that moment short, not gone.
4. Places in cells. "Auto arrange" and "align to grid" can move icons by themselves, and so can another screen or resolution. How that shows has not been looked into.

## Limits

- Tested with a made-up desk only, which keeps those promises except where a test breaks one on purpose. That says nothing about safety on a real desktop.
- The caller has to store the records, pins and corrections, and undo the newest arrangement first. `keep` replaces the record of one arrangement, not those of others.
- Ask `corrections()` before `undo()`; afterwards the record no longer has them. An icon the owner moved away and back is not in it, because it looks untouched.
- `undo` can't check that the owner really looked and agreed. Whoever calls it with `agreed` has to have asked. Never pass the current revision by itself.
- On a busy desktop almost any new file means asking the owner before an undo. The same for an older arrangement after a newer one was undone.
- An id made from a name would pass the check. That is up to the desk.
- At most 64 by 64 cells and 500 icons. Two icons in one cell, which a real desktop allows without the grid, are refused.
- Nothing limits how often it may be asked, and one move has no time limit.

Run: `.venv\Scripts\python.exe -B -m pytest tests/test_icon_layout.py -p no:cacheprovider`
