# What Mindful costs: the resource benchmark

`tools/resource_bench.py` measures processor, memory, search times and model requests on throwaway data, so that a change can be compared with the version before it. Measured so far: searching with MIND's own search (`benchmarks/20261224-131805-retrieval.json`) and with the new one (`benchmarks/20261224-134813-retrieval.json`), and the computer without Mindful (`benchmarks/20261224-132356-closed.json`). The new search is 3.4 and 6.1 times faster when warm, but the first one after a start is about 160 ms slower; the numbers are under "Searching" in `architecture.md`. The app itself has not been measured yet, and at the moment it can't be: the `app` mode is refused until something can tell whether a real game runs (see "A real game").

## Run it

Close Mindful first. Run from the Mindful folder, in this order.

| Step | Command (after `.venv\Scripts\python.exe -B tools/resource_bench.py`) | Takes | Opens a window | Needs Ollama |
|---|---|---|---|---|
| 1 | `smoke` | a minute or so | no | no |
| 2 | `retrieval` | several minutes, depends on the PC | no | no |
| 3 | `closed` | 10 minutes | no | no |
| 4 | `app --show-window --minutes 0.5 --settle 10` | **refused for now**, else about 2.5 minutes | **yes** | no |
| 5 | `app --show-window` | **refused for now**, else about 37 minutes | **yes** | no |
| 6 | `model --ollama http://127.0.0.1:11434 --model qwen3.5:4b` | a few minutes | no | yes |

Step 4 is only to see whether the window mode works. A phase of less than 5 minutes or 30 looks gets the verdict "too short" and can't be compared; only too much memory still counts. Step 5 has three phases of 10 minutes, each after 2 minutes of rest: visible, hidden, and visible during a pretended game. Don't use the PC heavily during 3 and 5, and close games: the app doesn't get to see them, but it does measure the graphics card's load, and so does the report.

The report goes to `benchmarks/<time>-<mode>.json`. `--out` takes another name, but only for a new `.json` file in `benchmarks`; anything else is refused before measuring starts. The exit code is 0 when all is well, 1 when something is wrong (see "Faults"), 2 when it stopped without a report. Being over a target is shown, but is no fault. Being over the 900 MB maximum is one.

Before and after a change:

```
.venv\Scripts\python.exe -B tools/resource_bench.py compare benchmarks/old.json benchmarks/new.json
```

It rejects reports with a fault, also when both have the same one, reports in which something is missing, and reports of another mode, setting, computer or version of the benchmark. `closed` and `model` reports are for reading; they hold nothing that `compare` uses.

First compare two reports of the same version. The difference between those is what the numbers do by themselves; a smaller one says nothing about a change. `retrieval` does each size twice and gives this as `difference between equal runs %`.

## What keeps it away from your data

- Every part that imports Mindful runs in a process of its own. Before that import, it makes sure that all its paths are in a new temporary folder, and switches off reading `.env` files. That matters: Mindful lets `MIND/.env` win from other settings, and that file can name your real memories.
- After that Python itself refuses to open a database or write a file outside that folder, to make a link that leads out of it, to start any program except `nvidia-smi`, and to change the registry. Every database path is looked at again each time it is opened, because a link can lead elsewhere by then. That check is part of the search times, before and after a change alike.
- It also refuses every connection except to the stand-in for Ollama, to the app's own port, and to an address and port that the same process listens on (asyncio needs that). The real Ollama (11434) and a running Mindful (7433) are refused in any case. `smoke` tries most of this on harmless targets.
- That guard sees what Python does, not what Windows, a DLL or the window's own browser processes do.
- In place of Ollama there is a small counter on this computer. It refuses every request and keeps only how many there were.
- The `app` mode switches off the microphone key, the mouse listener, screenshots and the access to desktop icons. Which program is in front, whether it is fullscreen, the cursor and how long you did nothing are made up; the real ones are never asked for. `smoke` checks that.
- It also skips the click-through style. To find the window for it, Mindful reads the titles of other programs' windows.
- The body sense gets a made-up list of 300 programs and an empty Windows event log. It does read the real load, temperature, drives, battery and network traffic, as numbers without names of programs, and Mindful keeps what it notes in the temporary database.
- The folder is removed at the end, also after an error. If Windows still holds a file, it says so.

## What the numbers mean

| Number | Meaning |
|---|---|
| `app` | the Python process, its window (WebView2) and what it started, together. Another program's WebView2 is not counted |
| `ollama`, `sampler` | Ollama, and the benchmark itself, apart from the app. The counter that stands in for Ollama is part of the sampler |
| whole computer | everything, also what has nothing to do with Mindful |
| `cpu %` | part of the whole processor, so 100 is all cores |
| `private MiB` | memory that belongs to these processes alone, the middle (median) of all looks. Windows counts what it promised them, also when that is not in RAM at the moment. When one process doesn't give it, it is `null`; resident never takes its place |
| `private MiB sampled peak` | the highest sum at one look, every 5 seconds. Between two looks it can have been higher, so it is no true peak. In the list at the end and for the maximum, the time to settle counts too. Starting up doesn't: nobody looks until the page has loaded |
| `resident MiB` | what is in RAM. Counts shared pages more than once, so it is only shown |
| `seen in`, `unread`, `core ended` | in how many looks a group was there, how often a process couldn't be read, and how many of the app's own processes or the window's first one ended |
| cold | a new process. The files can still be in Windows' memory, so it is not a freshly started PC |
| warm p50, p95 | 1,000 searches per run, after 20 to warm up |
| `searches in MIND`, `candidates` | only searches done by MIND's own `retrieve()`. Since `recall.py` they should be 0; anything else means that it left searches to MIND. `after the filters` still counts everything found. `recall_bench.py` prints its candidates in the same way, so 0 there too |
| `full checks` | how often a search looked through all erasure marks |
| `model requests` | what would make a model work: `generate`, `chat` and `embedding`, apart under `by kind`. Embedding includes what MIND does in the app itself, without Ollama. Counted from the start of a phase, so with the time to settle. `of which while settling` tells that part. For the game, from right before it starts |
| graphics card | the whole card, once before and once after a phase. `null` means that it couldn't be read, not 0 |

The version is told by SHA-256 hashes of the source files of Mindful, the window, MIND and the benchmark, because there is no version control.

## Not in it

- Active use. All three phases are idle. Talking, thinking with a real model and MIND's embedding model in memory cost more, so staying below 900 MB here says nothing about that.
- A process whose parent ended isn't found any more as part of the app. For the window's first process that is a fault, for a smaller one it isn't noticed.
- What the graphics card and Windows' own window manager do to draw the transparent window.
- `nvidia-smi`, which Mindful starts now and then, mostly ends between two looks. Its cost is only in "whole computer".
- The parts that are switched off, listed under `omitted` in the report. Real use costs somewhat more.
- Turning a question into a vector. If the app stores a memory by itself during a phase, it does load the embedding model, from the files on this PC. That shows as a jump in memory.
- Whether search understands meaning. The quality cases use made-up vectors, and what it can't do yet is listed as unsupported, never as passed.
- Mindful has no way to hide itself. The hidden phase hides the window from outside, to see what that would save.
- How it reacts to you: following the cursor, noticing another program, you leaving and coming back.
- The thought it has at least every 15 minutes when nothing happens. A phase is shorter than that. `EventTest` in `tests/test_thrift.py` checks it with a made-up clock.
- With the counter in place of a model every thought fails at once. A real model takes longer, so the number of requests outside the pretended game is only an indication.

## Games

`smoke` runs the real rules (`gpu.py`, `mind_calls.py`) with a made-up clock, screen and card: a fullscreen game, one in a window, stopping, starting during a reflection, and talking during a game. The `app` mode then pretends a fullscreen game to the running app and counts requests. What the owner gets to see during a game is tested in `tests/test_gaming.py`. No real game, and nothing moves the mouse. A thought that was already on its way in the instant the game starts counts as a fault too; if that is the only one, run it again before looking for a cause.

## A real game

The app in the `app` mode only sees the pretended game, so it can't notice a real one. Something outside it has to look: `LOOK_FOR_GAMES` in `resource_bench.py`, a function that gives `True` only when there is surely no game. There is none yet, so the mode stops before it opens anything.

What is built around it, and tested only with made-up answers:

- It is asked before the window opens, before each command that shows, hides or pretends something, and about every 2 seconds while starting, settling and measuring.
- Anything but `True`, or an error, ends the app and what it started, and there is no report. No other window or program is touched.
- A report in which nobody looked has a fault.

Asking every 2 seconds is no promise that the window is gone within 2 seconds. Nobody asks while something else takes its time: one look at the processes, a command to the app being sent, or `nvidia-smi`, which gets up to 5 seconds before and after each phase. Right after `nvidia-smi` it is asked again, before anything else happens. The look itself and closing the app come on top. The function has to come back by itself: when it hangs, so does the benchmark. Whether a future one really recognises games has to be shown separately, also for a game in a window that hardly loads the graphics card, and for a card or screen that can't be read. Windows' own notification state together with the card's load is not enough for that by itself.

Closing goes by the process that was started, its number and starting time together. When the app has already ended, its number is not looked up again, because it can be another program's by then. What the app had started can't be found any more in that case, and may stay behind until it ends by itself.

The `model` mode doesn't look for a game, and does load a model on the graphics card. Close games before you start it.

## Ollama

The `model` mode refuses to start while any model is loaded, for example by CookingPot, which keeps its own for 2 minutes. If another one appears meanwhile, the result is marked as not usable. It never downloads or unloads anything, and leaves its model to go by itself after 90 seconds. The time of a call ends when the answer is there. Processor and memory are measured before, `while answering` (with the short questions in between about which models are loaded), and while the model is loaded and idle. It measures Ollama alone, so subtract nothing from the app's numbers.

## Targets

The memory limits are the current project targets; the others are proposals.

| What | At most |
|---|---|
| Processor when idle, visible or hidden | 1% on average, 3% at p95 when visible |
| Private memory of app and window without the model, target | 500 MB = 476.8 MiB, for the median of each phase |
| The same, maximum | 900 MB = 858.3 MiB, for the sampled peak of each phase with its time to settle |
| Warm search p95 | 100 ms with 1,000 memories, 250 ms with 5,000 |
| Model requests by itself during a game | 0 |
| Full checks in ordinary reads, forbidden memories shown | 0 |

1 MB is a million bytes, 1 MiB is 1,048,576. More than the target is a reason to look into it, not a fault. More than the maximum is a fault, by the exact number of bytes. No model requests by itself during a game is a hard rule, and breaking it is a fault.

What a change may add (`compare`): 0.1 percentage point processor, 10 MiB, 10% on search p95, no requests during a game.

## Faults

These make the exit code 1, whatever the speed: a quality case that fails, a corrected or erased memory that is shown, a model request during a pretended game, a full check in an ordinary read, something that should have been refused and wasn't, an app that tried something that isn't allowed or had to be ended, a look at what the owner does, something that should have been measured and wasn't, a page that didn't load, and model numbers with another model in between.

For the `app` mode also, in each phase and while settling:

- it was watched for less than the time asked, or nobody looked for more than twice the usual time plus a second;
- the app, its Python process or its window was missing in even one look;
- one of its processes couldn't be read, or gave no private memory;
- the app or the window's first process ended or was replaced, told by number and starting time together;
- a number is missing, negative, NaN or infinite;
- the numbers can't be true together: fewer looks than the time needs at that interval, a group seen more often than was looked, or a highest memory below the middle one;
- it doesn't tell which processes the app consisted of;
- the page wasn't visible, or hidden, both before and after, or the pretended game wasn't on or off as it should be;
- more than 900 MB.

A `closed` report is held to what is said here about time, looks and the whole computer. All of this is worked out again from the report's numbers, so something an older report doesn't tell counts as a fault.

## Tests

`tests/test_resource_bench.py`. Codex's cases:

| | Case | Test |
|---|---|---|
| B01, B02 | a live or outside path | `SandboxTest`, `test_isolation_and_the_apps_profile` |
| B03 | a model request by default | `test_the_stand_in_refuses_and_counts`, `test_a_short_search` |
| B04 | another computer | `test_only_this_computers_ollama` |
| B05 | desktop actions | `test_the_guard` |
| B06, B07 | another WebView2, a process that ends | `SamplerTest` |
| B08 | no graphics card to read | `test_a_card_that_cannot_be_read` |
| B09, B10 | a wrong memory, an unsupported ability | `test_quality_that_breaks_is_seen` |
| B11 | a model that is loaded already | `test_one_that_is_loaded_already_is_left_alone` |
| B12 | stopped halfway | `test_it_is_gone_afterwards` |
| B13 | a report over another file | `test_a_report_never_replaces_a_file` |
| B14 | another program on this computer | `test_the_guard`, `test_the_live_ports_stay_closed`, `test_isolation_and_the_apps_profile` |
| B15 | a path that leads elsewhere later, a link out | `test_a_path_that_leads_elsewhere_later`, `test_the_guard` |
| B16 | what the owner really does | `test_isolation_and_the_apps_profile` |
| B17 | a request while settling into a game | `PhasesTest` |
| B18 | comparing faulty or half reports | `test_a_faulty_report_is_no_measure`, `test_half_a_report` |
| B19 | the time of an answer, and its load | `test_what_it_measures`, `test_while_something_else_happens` |
| B20 | names of running programs, the event log | `test_isolation_and_the_apps_profile` |
| B21 | looking at the processes fails halfway | `test_looking_that_fails_gives_no_numbers` |
| B22 | embedding during a game | `test_the_stand_in_refuses_and_counts`, `test_embedding_in_the_app_itself_counts` |
| B23 | the same port on another address | `test_the_same_port_elsewhere`, `test_the_guard` |

Added with the stricter checks:

| | Case | Test |
|---|---|---|
| B24 | looks that are missing, late or too few, times that are no numbers | `test_a_whole_minute`, `test_looks_that_miss_the_app`, `test_a_look_that_comes_late`, `test_a_time_that_is_no_number`, `test_durations_that_are_no_numbers` |
| B25 | a process that can't be read, no private memory | `test_a_process_that_cannot_be_read`, `test_a_helper_that_ended_is_no_gap`, `test_resident_is_no_private_memory` |
| B26 | another process with the same number, no WebView2 | `test_another_process_with_the_same_number`, `test_no_window_at_all` |
| B27 | no way to see a real game, or no clear answer | `test_nothing_starts_without_a_clear_answer`, `test_no_window_as_long_as_games_cannot_be_seen` |
| B28 | a real game that starts meanwhile, also while settling | `test_a_real_game_ends_it`, `test_a_real_game_while_it_closes`, `test_a_real_game_while_the_card_is_read`, `test_no_window_over_a_real_game`, `test_waiting_for_the_app_stops_too`, `test_it_stops_between_two_looks` |
| B29 | the memory limits, and a short try-out | `test_the_memory_limits`, `test_a_short_try_out` |
| B30 | a page or a pretended game that was not as the phase says | `test_a_phase_that_was_not_what_it_says` |
| B31 | closing when the app's number belongs to another program | `test_closing_only_ends_its_own` |
| B32 | a report with numbers that can't be true | `test_a_report_that_cannot_be_true`, `test_thirty_looks_are_no_ten_minutes` |

The real `app` mode has no automatic test, because it opens a window. Its preparation and phases are tested with a made-up app: 63 resource-audit tests passed with one platform-specific skip in the frozen local source. The app mode remains unavailable until an independent real-game safety gate is implemented and verified. No actual app or renderer RAM was measured.

```
.venv\Scripts\python.exe -B -m pytest tests/test_resource_bench.py -p no:cacheprovider
```
