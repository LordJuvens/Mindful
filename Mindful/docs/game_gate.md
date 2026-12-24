# The game gate: may a benchmark go on right now?

`tools/game_gate.py` is a prototype for benchmarks. Nothing uses it yet: not the app, not `resource_bench.py`, not `model_quality_live.py`. It has been verified in 28 mock-only checks, and it looks at nothing itself: no windows, processes, graphics card, clock or files.

**It can't guarantee that no game runs.** A game that isn't on the list, hardly loads the graphics card and isn't in front gives "clear". `test_an_unlisted_game_at_low_load_is_not_seen` keeps that on record. Only the owner knows, so their agreement is always needed.

## How it works

`judge(sample, agreement, watched, own, now, servers)` gives a `Verdict`:

| State | Meaning |
|---|---|
| `clear` | nothing speaks against it, until `until` |
| `unsafe` | something does: a game, other work, or no valid agreement |
| `unknown` | something is missing, old, malformed or contradicts something else |

Only `clear` may go on. `unsafe` goes before `unknown`, and all reasons are given, without names of programs. Ask with `verdict.allows(now)`; using a verdict as yes or no raises an error. A `clear` ends 2 seconds after its oldest reading, or when the agreement ends if that is sooner. It doesn't notice that the agreement was taken back meanwhile, so judge anew before each step that could disturb the owner, such as opening a window or asking the model.

## What it wants to know

| What | Clear only when |
|---|---|
| Agreement | the owner said that the PC is idle, for at most an hour, and it hasn't expired or been taken back. It ends by itself, whatever the app or model does |
| Listed games | none is running, anywhere, at any load. The list can't be empty |
| Inventory | every program can be read, no number is there twice, and none started after it was looked at. The last also goes for the programs in each other reading, by that reading's own time |
| In front | one of the benchmark's own processes, or a known harmless program, not covering the screen. No window in front is unknown |
| Own processes | all still run, told by number and starting time together |
| Notification state | Windows accepts notifications. It can only stop a benchmark, never approve one |
| Model | nobody but the benchmark asks any model server something. A server may only work when it is named in `servers` and the benchmark is asking it at that moment. Having started the server is not enough. A model server that asks something itself is always `unknown` |
| Load | processor below 65% and 4096 MiB free. Of the graphics card, other programs together with what nobody accounts for stay below 25%. The whole card and all programs together differ by at most 15%, and no program is counted twice |

Each reading has its own time and has to be less than 2 seconds old. All times, also when a process started, come from one clock that never goes back. Windows gives starting times by the ordinary clock, so whoever collects them has to convert them. The limits are those of `model_quality_live.py`; they were not tuned by measuring.

## Limits

- It trusts what it is given. A game that calls itself `explorer.exe` passes.
- It can't check that the processes in `servers` really belong to one server, the one the benchmark asks. Whoever fills that in has to establish it separately.
- A game can start right after a `clear`. How quickly a benchmark stops depends on how often it asks.
- Nothing collects these readings yet. Two are hard: who is asking the model something, and the load per program within 2 seconds. In `model_quality_live.py` its two commands for the graphics card may take 3 seconds each. If that can't be done faster, the gate says `unknown`; a longer limit needs a decision of its own.
- After an answer the model server can show load for a moment while nobody asks anything. That gives `unknown`.
- Within those 15% the load of the benchmark's own programs can be measured too high, and hide as much of somebody else's.
- Programs that Windows doesn't let us read make every verdict `unknown`. It is not known yet how often that happens on a real PC.

Before it may guard anything real, it needs readings that work, a controlled trial with the owner's agreement, and that trial has to include a listed game in a window at low load.

## Tests

`tests/test_game_gate.py`, made-up data only:

```
.venv\Scripts\python.exe -B -m pytest tests/test_game_gate.py -p no:cacheprovider
```
