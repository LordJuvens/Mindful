# Mindful Architecture

## Overview

Mindful is a Python desktop application with four major subsystems: a perception loop, a memory bridge to MIND, a companion personality engine, and a FastAPI/pywebview frontend layer.

```
app.py (entry point)
  ├── mindful/core/          — config, state, growth, species, alignment
  ├── mindful/perception/    — screen capture + continuous loop
  ├── mindful/memory/        — MIND integration bridge
  ├── mindful/companion/     — personality, hatch, reflect, self_model, autonomy
  ├── mindful/skills/        — learnable skills + the SkillManager
  ├── mindful/api/           — FastAPI endpoints + SSE
  └── frontend/index.html    — single-file UI
```

MIND lives at `../MIND/` and is imported as a library. Nothing in MIND is modified.

---

## The Growth System

Mindful is a being that develops over its lifetime rather than a fixed
companion. Four subsystems implement that, all gated by a single source of
truth — the developmental **stage** — and all bounded by an immutable
alignment covenant. The full design is in `docs/growth.md`; the architectural
shape is:

- **`core/growth.py`** — defines six stages (embryo → hatchling → juvenile →
  adolescent → mature → elder) as thresholds on lifetime XP, and the
  *capability* each unlocks. Pure functions of `(xp_total)`; no DB or network.
  Every other subsystem asks `state.can(CAPABILITY)` rather than checking a
  stage directly, so all gating lives here.

- **`core/state.py`** — `add_xp` now detects stage transitions and emits
  `STAGE_UP` events alongside `LEVEL_UP`. Adds emergence/naming bookkeeping
  (`emerge`, `begin_naming`, `resolve_name`) and a `growth_snapshot`. Stage is
  reconciled from `xp_total` on every startup, so it can never drift.

- **`core/alignment.py`** — five non-negotiable tenets, a `covenant_fingerprint`
  logged at startup, and two validators (`validate_self_text`,
  `validate_proposal`) that every piece of self-authored content must pass.
  This is the part of the being that does not get a vote on its own change.

- **`companion/self_model.py`** — the being's self-authored identity (identity,
  values, goals, curiosities, voice), revised by the being itself during deep
  sleep (adolescent+). Every revision is validated against the covenant and
  logged with a before/after diff (`self_model` + `self_model_revisions` tables).

- **`companion/autonomy.py`** — tracks how the being's interruptions land, and
  (mature+) adjusts a small fixed set of its own behaviour parameters during
  sleep, strictly within `config.SELF_TUNE_BOUNDS` (hard floor/ceiling/step),
  logging every change. Also drafts code-change *proposals* to a folder for the
  user — never applied. The perception loop reads tuned parameters via
  `get_param`.

- **`skills/`** — a `SkillManager` over a catalogue of `Skill` objects. Skills
  unlock by stage, build proficiency through practice, and (for world-acting
  ones: `desktop_icons`, `tidy_nest`) require explicit per-skill permission and
  log every real action with an undo token (`skills` + `skill_log` tables). The
  loop practises ready skills in quiet moments (the "play" tier).

### Emergence (the reworked hatch)

Emergence is now driven by reaching the hatchling stage (plus a minimum number
of sessions), checked live in the perception loop (`_maybe_emerge`) and during
deep sleep. The being determines its species from accumulated memories, proposes
a name for itself, and `emerge`s awaiting a name. The user then settles the name
via `/api/name` — naming it themselves, or letting the being keep its own choice.

---

## The Perception Loop

The perception loop is the heart of Mindful's continuous presence. It runs as a daemon background thread from startup to shutdown.

Every `PERCEPTION_TICK_INTERVAL` seconds (default 30), it executes a tick:

1. **Screen capture** (after an app switch, at most every 2 minutes, or after `SCREEN_CAPTURE_INTERVAL` seconds, default 600; never while the user is away or the GPU is busy): Captures the primary monitor as a PNG using Pillow's `ImageGrab.grab()`. Sends the image to `qwen3.5:4b` via Ollama for a 100–200-word description. Stores the description in MIND as a SEMANTIC/VISUAL_OBSERVATION memory. Near-duplicate descriptions (Jaccard ≥ 0.85) are skipped. Keeps the last 3 descriptions in a rolling buffer.

2. **Fatigue accumulation**: Adds `FATIGUE_PER_TICK` (1 point) to the companion's fatigue state.

3. **Quick reflect check**: If memories since last reflect exceed `QUICK_REFLECT_THRESHOLD` (12), pushes a REFLECT event to the event queue.

4. **LLM decision pass**: Builds a perception context including current time, session duration, the 3-screen buffer, 4 recent memories, fatigue level, and minutes since last conversation. Sends this context to `qwen3.5:4b` with a decision prompt using structured JSON output: `{"action": "SILENT|OBSERVE|MUSE|TIRED|SLEEP|DEEP_REFLECT|REQUEST_SLEEP", "content": "...", "reason": "..."}`.

5. **Event dispatch**: Non-SILENT events are pushed to the thread-safe event queue. The SSE endpoint picks them up and streams them to the frontend.

**Thinking only when something happened.** The decision pass and the private inner thoughts are skipped when nothing changed since the last one (same app, no chat, no new observation, same mood) or when the user is away. They still run once per `MINDFUL_THOUGHT_HEARTBEAT` seconds (default 900). Set it to `0` to run them on every interval, as before.

**Measuring it.** `/api/routines` returns `gpu.usage`: per purpose, the number of model calls, tokens, seconds, and the largest prompt compared to `num_ctx`. The growth panel shows the five most expensive. Only counts are kept, in memory. MIND's own calls appear as `memory_reflection`.

The loop runs in a daemon thread — it dies automatically when the main process exits. It can be paused (for deep sleep) and restarted.

---

## Memory Bridge

The `MINDBridge` class wraps MIND's modules and provides a clean interface. It:

- Injects MIND's root directory into `sys.path` at import time
- Optionally loads MIND's `.env` file (only for overrides like `MIND_MODEL` or `MIND_OLLAMA_URL`)
- Creates a session entry in MIND's `sessions` table on init
- Provides `store_conversation`, `store_observation`, `retrieve_for_context`, `retrieve_recent`, `quick_reflect`, and `get_all_memories`

**Owner corrections** (`mindful/memory/corrections.py`): the owner can mark something as wrong in the growth panel, and optionally say what is right. The rule is stored in Mindful's own database and applied to every read in the bridge, so it also covers beliefs MIND writes later, and holds after a restart. The right version is added to the chat prompt (at most 8), and the current chat summary is thrown away. Matching memories are also set to `ARCHIVED` in MIND, when they are stored and before and after every reflection, so that reflection cannot learn from them; undoing a correction brings them back (see "Memory benchmark"). Matching is on words: a paraphrase can slip through.

**Erasing.** "Erase for good" next to a correction lists the exact memories, and deletes them after a second click, with their embeddings, links and the wrong text itself. A running reflection is stopped first, and a model answer that was asked for before the change is not stored, so the fact cannot be written back. This holds for reflection, chat replies, the memory judgment after a reply, the chat summary, private thoughts, the self-description, the name it proposes and its words on waking. Remarks waiting in the event queue carry the revision as `_revision` and are checked just before they are shown (`_still_right` in `api/app.py`). The check is `Corrections.unchanged_since(revision)`; anything new that stores a model answer based on memories has to use it too. A chat exchange dropped this way stays visible in the window, but the companion does not remember it. The files are then rebuilt so that no old text stays in unused parts. What was made of an erased memory goes with it as far as that can be told (`memory/derived.py`, see `progression.md`). Not covered: paraphrases elsewhere, and backup folders. `Fresh start.bat` (with Mindful closed) empties recognized app-owned memory tables, keeping either the companion or only your settings and permissions. It previews exact standard database and generated suggestions-log paths and requires typing `ERASE`; custom paths, links, unknown schemas, and changed targets are refused.

Memory storage uses MIND's `save_memory(db_path, candidate, session_id)` directly. Retrieval by meaning gives what MIND's `retrieve(db_path, query, top_k)` gives (sentence-transformers for the vectors, cosine similarity for the order), calculated by Mindful's own `recall.py`; see "Searching".

**What the owner replaced** (`mindful/memory/owner_updates.py`): after erasing and corrections are filtered, `retrieve_for_context` and `retrieve_recent` leave out an older statement of the owner when a newer one among the same results says that it changed. The chat prompt asks for both lists with `replaced=True`, which skips only this step, and compares them once, together (`across`). Only `USER_STATED` memories count, on both sides. Nothing is changed in the database, and a question about the past gets both. See Y4 in `memory_longevity.md`.

Reflection delegates to MIND's `run_reflection(db_path, ...)` which runs entirely on a local Ollama model (`qwen3.5:4b` by default) for cluster consolidation, belief extraction, and pattern mining. No cloud API keys are required — everything runs offline.

While Mindful runs, `mindful/memory/mind_calls.py` sends MIND's model calls through `llm_post`, so reflection stops at the next call when a game starts (see "Gaming and consent"). MIND's files are not changed. A reflection that was cut short keeps its memory counter, gives no rest or XP, and is tried again later. The counter also survives a restart (`mindful/memory/reflection_progress.py`; see Y12 in `memory_longevity.md`). MIND's focus suggestions are switched off here: they cost a model call and only end up in a log file Mindful never reads.

### Model output that is kept, and whether the check applies

| Output | Based on memories | Check |
|--------|-------------------|-------|
| Reflection (beliefs, patterns) | yes | `mind_calls`, `apply_corrections` |
| Chat exchange, summary, memory judgment | yes | `unchanged_since` |
| Private thoughts, self-description, proposed name, words on waking | yes | `unchanged_since` |
| Remarks and questions it starts itself | yes | `_revision`, at delivery |
| Dreams and diary (`soma`) | no: PC measurements and program names | none |
| Screen descriptions | no: the screenshot | none |
| Web page notes, improvement proposals, skill notes | no: page and name, counts, fixed text | none |

Still open: words already streamed to the chat window are not taken back; an emergence event already in the queue, and a proposed name already saved, are not withdrawn; corrections are not applied to the diary.

### Learned preferences (built, only the owner's own choices connected)

`mindful/memory/preferences.py` decides, without a model, what the companion may conclude about how its owner likes things. **Only one part is in use:** the owner chooses the reply length and tone in the growth panel (`state_style`, `GET` and `POST /api/style`), and the chat prompt gets one sentence for it (`stated_style`). Nothing is observed, learned or asked, and consent stays off. Erasing doesn't reach this module yet. That is safe while there is no evidence in it, and has to be done before step 4 below. It has its own tables in `data/mindful.db`, created only when a `Preferences` object is made; a fresh start empties them.

- **What it can hold.** Subjects (`reply_length`, `tone`, `speaking_up`, `good_moment`), values and contexts (activity, part of the day) come from fixed lists. Free text, sensitive facts, app names, window titles and permissions cannot be stored. Event and activity keys are stored as hashes; a key that can be guessed can still be recognised, so callers use row numbers or random ids, never text.
- **Evidence.** Only the owner's own words (with the memory id), the owner's actions, and measured PC signals count. One continuous activity counts once, for as long as something in it still supports it, and the same event never counts twice. Activities that point both ways count for nothing. What is seen in one context never counts for another, or in general.
- **Provisional:** 3 different days within 14, and at least 75% of the last 30 days' observations agreeing. Gone after 30 days without a new one. Speaking up *more*, and preferred moments, only apply after a yes. Provisional preferences are computed on every read, never stored, so erased or set-aside memories take effect at once.
- **Asking:** from 5 different days within 30. At most 1 question a day and 2 a week, only in a conversation, never while gaming, focused, asleep or in quiet hours. Unanswered means nothing, and rests 14 days. *No* deletes the evidence and holds 90 days; *Don't ask again* holds until taken back; *Only sometimes* refuses it for that context and leaves more specific ones open; the UI then asks when, and uses `say()`.
- **Showing a question.** `next_question()` only looks. `deliver()` checks everything again at the moment of showing (moment, consent, evidence, limits), and only then it counts as asked. The moment comes from a function given to `Preferences`, so an old one cannot be passed along.
- **Answering** is possible for 7 days from when the question was shown (`Question.until`; the UI takes it away then). Too late means no answer, not *no*. A *yes* only counts when the question still holds, checked in the same transaction. A stale one is refused, and the owner can still set the preference by hand. The other answers only hold the companion back, so they count as long as the question is open.
- **Order:** temporary instruction, correction, stated or accepted, provisional, default. Within a level a more specific context wins, and in the same context the newest. More specific means: contains all the other's conditions. `{play}` and `{night}` are not comparable, whatever their number of conditions. If two such contradict each other within a level, it is the default (`conflict`) until the owner settles it. A correction gives way to something the owner says later for the same or a more specific context.
- **Consent** per category (`talk`, `routine`), off by default. Withdrawing it deletes the observations and voids open questions and tickets for good. What the owner said or agreed to stays until they remove it.
- **Work in progress** needs a `Ticket`, taken before looking at anything. A correction, a consent change, clearing or a fresh start in between voids it. A new ticket says nothing about an old memory, so an observation from a memory is also refused (`source gone`) when that memory is erased, being erased or archived. This goes by the function `usable`; without it, nothing is learned from memories.
- **The memory it came from** has to be there still, in the same database. With the function `marks`, evidence counts only while its memory has the hash it had when it was observed. When MIND's database is replaced by another one, that evidence stops counting at once, and counts again when its own is back. When it can't be told, it doesn't count. One question for all evidence of a subject. What the owner said or agreed to doesn't depend on it.

What removing means:

| Owner's action | Guess and evidence | Said or agreed by the owner |
|----------------|--------------------|-----------------------------|
| `forget(id)` | gone for this context and narrower ones; older observations that still arrive are refused | this one ends |
| `clear_evidence(subject, context)` | the same | stays, without the counts and dates |
| *No* / *Don't ask again* | gone, held back 90 days / until taken back; as an answer to a general question, in every context | stays, without the counts and dates |
| Erasing a memory | what rested on it is gone | stays, without the counts and dates |
| Undoing a correction | back as it was | back as it was |
| Withdrawing consent | gone for the whole category | stays, without the counts and dates |

Scope, to be made clear in the UI: forgetting or clearing something general also removes what was *observed* in every narrower context, such as while working. It never removes what the owner *said or agreed to* for such a context. Those are listed separately, and each is removed by itself. Forgetting something for one context leaves the general preference and its evidence alone.

After `forget`, something else the owner said that also applies can show again. The UI shows what holds now (`choose()`).

To connect it, in this order, once the race tests pass:

1. Erasing, through `erasure.py` (below), with `within=preferences.erase_within` and `release=preferences.release_within`. Both sides are built and tested together on throwaway databases, but `MINDBridge` doesn't pass them yet.
2. The growth panel: consent, `overview()`, `say`, `correct`, `forget`, `clear_evidence`, `ask_again`.
3. `choose()` for the chat prompt, as one line.
4. Observations, from explicit owner actions first. The caller supplies stable event and activity keys.
5. The function that tells the moment, then `next_question()` in a conversation and `deliver()` when it is really shown.

Built for step 1 (tests D01 to D17, under "Erasing that survives a crash"):

- **The tie to a correction** is only cut in the same transaction that drops the correction and closes the operation.
- **Erased evidence** is emptied in the first transaction. What stays, for 90 days after erasing, is the subject and the hash of the event, so that the same event can't be counted again.
- **Which memory it was:** evidence keeps the same hash as `erased_marks`, of the database, number and time. Erasing a memory with that number in another database leaves it alone.
- **A table from before that hash** gets the column when `Preferences` is made. Evidence from memories in it is emptied, because its database can't be told any more. All of it in one transaction. What the owner said or agreed to stays, without counts and dates.

Still to be done when `MINDBridge` is connected:

- **An unreadable journal.** `MINDBridge.erasure()` can raise before `usable()` or `marks()` can answer. The functions given to `Preferences` have to catch that and answer no and `{}`.
- **An observation and its database** (found by Codex). `observe()` asks `usable()` and `marks()` one after the other. If MIND's database is replaced in between, the observation could be tied to a memory with the same number in the new one. Has to be solved before learning can be turned on: the caller gives the mark of the memory it read, and `observe()` refuses when it is another one now.
- **A failure in the preference tables** also stops an erasure from beginning. That is safe, nothing is half done, but the owner has to be told.

What each step may cost (a proposal, nothing of it is built):

| Step | Runs when | Extra work | Model calls |
|------|-----------|------------|-------------|
| 1, erasing | the owner erases | part of a transaction that is there already | 0 |
| 2, panel | the panel is opened | one `overview()`; no polling | 0 |
| 3, prompt | a chat reply | `choose()` once per subject in use, at most one line of about 25 words; nothing when all are at their default | 0 extra |
| 4, observing | the owner does something explicit | one ticket and one small write; without consent it stops at the ticket | 0 |
| 5, asking | during a conversation only | one `next_question()` per conversation | 0, the question is fixed text |

No new thread, timer or polling, and nothing runs while a game does. Step 1 and 2 come first and together, because the owner has to be able to see and stop it before anything is learned. Each step waits for the tests of the one before.

### Measuring what it costs (plan)

**`tools/resource_bench.py` does most of this, see `docs/benchmark.md`, which has the current steps and targets.** Not in it yet: memory growth over 2 hours, and the wait for a write.

On a test PC, with throwaway databases. Always the same version twice, before and after a change, because the numbers differ per PC.

| What | How | Proposed target |
|------|-----|-----------------|
| CPU when idle | the average over 10 minutes after 5 minutes of rest, window visible and again hidden, for Python **and** its WebView2 processes together | below 1% of the whole processor hidden, 3% visible |
| Memory when idle | private bytes of the same processes, after 5 minutes and after 2 hours | no growth over 5% between the two; decide on a ceiling after the first measurement |
| Search, p95 | `tools/recall_bench.py --sizes 1000 5000` | 100 ms and 250 ms |
| Full checks | how often `check_restored()` and `apply_corrections()` run in an hour of normal use, how many rows, how long | `check_restored()` only at start-up and reflections; no repeat of `apply_corrections()` by a second equal search |
| Wait for a write | how long `mind_calls._Writes` holds its lock, with the embedding model loaded and not yet loaded | below 250 ms when loaded |
| Model calls during a game | the `usage` list of `gpu.status()` before and after 30 minutes with a fullscreen game | 0 in the background, chat only on the processor |

For connecting the preferences Codex proposes, compared with the version just before it: no extra model calls and no timers, at most 0.1 percentage point more CPU when idle, at most 10 MiB more memory, `choose()` within 5 ms (p95), and search at most 10% slower (p95). These are proposals too.

Counters for the fourth and fifth row are to be added when measuring starts, only in the benchmark, not in the app.

Verify: `.venv\Scripts\python.exe -B -m pytest tests/test_preferences.py -p no:cacheprovider`

### Erasing that survives a crash

Memories are in MIND's database, and corrections, evidence and preferences in Mindful's. No transaction covers both, so a crash halfway through "erase for good" could leave the rest undone without anyone noticing. `mindful/memory/erasure.py` therefore writes the intention down first. Mindful erases only through this journal. The evidence for its chapters is dropped in step 1 (see `progression.md`). Learned preferences are not connected to it yet.

| Step | Where | After a crash here |
|------|-------|--------------------|
| 1. Record the operation and its memories, void what rests on them | Mindful, one transaction | before the commit: nothing happened. After it: these memories stay excluded |
| 2. Delete, then look which are really gone | MIND | deleted again (harmless), and checked again |
| 3a. Set aside in MIND what corrections hide, look once more what this one hides and which database it is | MIND | done again (harmless) |
| 3b. Drop this correction, let go of the preference that was tied to it, close the operation | Mindful, one transaction | all of it happened, or nothing |
| 4. Clean both files | Mindful, MIND | only the cleaning is done again, never the deleting |

- **It only goes forward.** `reconcile()` finishes what was interrupted. Once begun, an erasure cannot be cancelled, also not by undoing the correction.
- **Summaries go too.** `scope()` gives the memories plus every summary reflection made of them, also summaries of summaries. That is the list the owner confirms, and `start()` refuses anything else. MIND's log has this link, so it works for paraphrases too. The other sources of a deleted summary, which MIND had archived, come back into use in the same transaction. Beliefs and patterns have no such link.
- **Fail closed.** While an operation is open, `visible()` leaves its memories out and `blocked()` holds back reflection and learning. If the journal can't be read, `visible()` raises `JournalUnavailable` and `condition()` says `unavailable`, so it can't be mistaken for an empty memory.
- **Identity.** The caller chooses the operation id, so a repeated request is harmless, and the same id for something else is refused. A memory is its number plus the time it was stored (microseconds). When a backup is put back while an operation is open, it has both, and then it is the same memory, so it goes.
- **The right database, at every step.** `MindStore.erase()` checks which database it is in the same transaction as the deleting, and `look()` tells at one moment which database it is and what is missing. So a database that was replaced in between is not touched, and an empty one doesn't count as "everything is gone".
- **Until an operation is finished it keeps all its memories out**, also those already gone, because a backup can bring them back. Before it ends, `check_restored()` lets their marks take over.
- **Another MIND database** (told by its first session) is left alone: the operation stays `pending` with reason `another store` until its own database is back, or the owner gives it up with `abandon()`. That deletes nothing and leaves the correction in force.
- **One worker at a time**, also when Mindful runs twice: a lock on the file `mindful.db.erasing`. The operating system releases it when a process ends, so there are no old claims to judge. It only works on a local disk.
- **No text.** Only numbers, times and states are stored. Of an error only its kind is kept.
- **`review`:** a new memory that the correction also hides was stored in the meantime. Dropping the correction would reveal it, so the correction stays and the owner looks again. Reflection goes on, but only once those memories are set aside in MIND; until then it is `pending`.
- **What is tied to the correction** (step 3b) is only let go when that correction was still in force and goes altogether. With a right version the correction stays, and so does the tie. When it ends in `review` or is given up, or the owner undid the correction meanwhile, also from another process, the preference still ends with the correction. Step 3b reads that from the database, not from memory.
- **Reading the corrections again** comes right after step 3b. If that fails, this program goes on hiding what the dropped correction hid, until the next `reconcile()`. Too much is hidden then, not too little.
- **Giving up** (`abandon()`) is one transaction too. Before, a crash halfway could leave an open operation without its times, and a memory that was still there would then have counted as gone.
- **`unclean`:** the memories are gone, but a file was in use or could not be cleaned. The next `reconcile()` cleans it and deletes nothing again. Mindful's own file isn't rebuilt again when only MIND's was in use. Only the database the operation was made for is cleaned. When another one is in its place, it stays `unclean` with reason `another store`: the old text can still be in the file that is gone. Reads and reflection don't wait for this.
- **Another memory with an erased number** may be used once a full check has shown that it is another one. That is remembered for that database only, so a read that finds an erased number also asks which database it is. Other reads don't.

How Mindful uses it:

- **It can't be left out.** `MINDBridge.erasure()` makes the journal at first use, and every read asks it. There is no switch, and `MINDBridge.erase` no longer exists.
- **Start-up.** `MINDBridge.recover()` runs before `apply_corrections()`, and before the body sense, the server and the loop. It finishes what was interrupted and looks for restored memories. It runs again before every reflection.
- **Setting aside.** `apply_corrections()` never brings back a memory the journal holds, also not after an undo. If the journal can't be read, it brings nothing back, but goes on hiding.
- **Reflection** only runs when `recover()` and, inside `mind_calls.reflecting()`, `memory_condition()` say `clear`. Otherwise it is tried again later.
- **The last moment of a reflection.** The model has answered and MIND is about to write. MIND's own `with conn:` block now takes `Corrections.changing` first (`mind_calls._Writes`). So a write is either finished before the owner's change, which then finds it, or it is refused. MIND's files are not changed; its connection function is replaced while Mindful runs. Each such write also asks the journal, for what another process did or when it can't be read any more.
- **The database a reflection writes in** (built, not yet run). Each such write first begins its transaction and looks, with the same connection, whether the newest memory from the start of the reflection is there, with the same first session. If not, nothing is written and the reflection counts as incomplete, but not as failed.
- **What goes into a summary** (Y6, built, not yet run). `mind_calls` gives MIND only the companion's own observations, notes and guesses to group. The owner's words, fed texts and anything of doubtful origin stay as they are. See Y6 in `memory_longevity.md`.
- **A failed `recover()`** drops the journal object, so no read goes by what was known before. The next read looks again, and gives nothing until that works.
- **Chat while the journal can't be read** goes on with only the owner's last message: no memories, no self-description, no earlier chat or summary. Nothing of those is thrown away. Other texts it makes by itself get no memories.
- **The self-description** is only revised during sleep when the journal says `clear`, both before the model is asked and before the result is kept. Otherwise it stays as it is until the next deep sleep.
- **Order of locks:** `mind_calls._running`, `Corrections.changing`, the file `mindful.db.erasing`, a transaction. A correction never waits for a reflection to end; it only stops it.
- **The window.** `/matches` shows the whole list with summaries marked. `/erase` gives `status`, and carries an operation id made once per list. `GET /api/memory/corrections` has `erasing` (`clear`, `open`, `unavailable`) and `restored`, so an unreadable journal is told and doesn't look like an empty memory.

**A backup that brings erased memories back.** The table `erased_marks` keeps, for good, one hash per erased memory of the database, the memory's number and the time it was stored. No text and no readable time, although someone who has those three can recognise a memory. `check_restored()` compares when Mindful starts and before each reflection, while it holds the journal for writing, so that another process can't erase or keep something in between. An ordinary read asks one small question and compares nothing, unless it finds an erased number: then it looks at once. What came back is left out of every read and set aside before a reflection, but **not deleted**: putting a backup back can be meant. The growth panel says how many there are, and the owner erases them again or keeps them. Both look again first, so an old list can't reach a memory that has the same number by now. Keeping is one transaction; it is refused for what is being erased again, and what a correction hides or MIND itself archived stays that way.

Codex's further cases:

| | Case | What happens | Test |
|---|---|---|---|
| I27, R29 | Crash during start-up, or an undo while something is being erased | it stays set aside and unread until the erasure is finished | `test_undone_while_open_and_started_again` |
| I28 | Something forgets the start-up steps while an erasure is open | every read and reflection still asks the journal | `test_the_protection_cannot_be_forgotten` |
| I29 | Interrupted while the journal's tables are made, or a part is missing | all tables are made in one transaction or none; a part is refused and not filled up | `TablesTest`, `test_a_damaged_journal_is_told_and_not_replaced` |
| I30 | Stops between deleting and cleaning | only the cleaning is done again | `test_stopped_between_deleting_and_cleaning` |
| I31 | Undo during the last step | the erasure is finished, other corrections still hold | `test_an_undo_during_the_last_step` |
| I32 | An older copy of MIND's database is put back | kept out of use, not deleted; the owner decides | `RestoredTest`, `test_a_backup_brings_it_back_but_not_into_use` and the ones after it |
| I33, I34 | MIND's database is replaced just before deleting, or by an empty one before the check | stays `pending`; the other database is not touched | `ReplacedTest`, `test_the_database_is_replaced_while_erasing` |
| I35, I36 | A part comes back before the operation is finished | it stays out all the time | `ReplacedTest` |
| I37, I38, I39 | Keeping during a check, after erasing again, or with a crash | the newest decision holds; all of it or nothing | `ReplacedTest` |
| I40, I41 | A write fails, or an erasure begins exactly then | the lock is free again; both end | `LastMomentTest` |
| I42, I43 | The journal becomes unreadable while running | nothing is read, written or put in a chat prompt | `test_the_journal_becomes_unreadable_during_a_reflection`, `test_nothing_made_of_memories_while_the_journal_cannot_be_read` |
| I44 | Many ordinary reads | no full check | `ReplacedTest` |
| I45, I46 | A row was read before the database was replaced, and now another memory has its number | only a row with the number **and** time of what is there now is used; a row without a time is not | `test_a_row_from_before_the_database_was_replaced`, `test_it_comes_back_right_after_the_look` |
| I47 | It comes back, or another database takes its place, between the last check and closing | its mark keeps it out; with another database the correction stays and the operation remains `pending` | `test_it_comes_back_just_before_or_after_closing`, `test_another_database_just_before_the_correction_goes` |
| I48, I49 | The journal can't be read before or during a revision of the self-description | the model isn't asked, or its answer is dropped; the description stays as it is | `test_no_revision_while_the_journal_cannot_be_read` |
| I50 | The journal fails and recovers while a reply is written, and something is erased | the reply is shown but not kept. A failure alone changes nothing about what was read validly before | `test_the_journal_fails_and_recovers_during_a_reply` |
| I51 | Two copies with the same first session | see the limits; not solved | `test_erase_and_look` (another time is left alone) |
| I52 | The journal fails and recovers during a reply, nothing else changed | recovering compares all marks again; nothing came back, so the reply is kept | `test_a_failure_in_which_nothing_changed` |
| I53 | The same, but something erased is back | that counts as a change: the reply is not kept | `test_a_failure_after_which_something_is_back` |
| I54 | The text of a memory changes, its number and time don't | doesn't occur: neither MIND nor Mindful ever changes the text of a memory. Rows are read anew each time and not kept | none; look again if MIND starts doing it |
| I55 | One number, erased twice, and one of the two is kept | only that one; the mark of the other stays | `test_keeping_one_says_nothing_about_another_with_that_number` |
| I56 | Very many marks of other memories (verified) | the filter after a read asks only about the numbers it was given, in one question and by index, with the same outcome. With more than 400 numbers, or one that is missing or strange, it reads all marks | `LookUpTest` |

The last step, and what was learned from an erased memory:

| | Case | Test in `tests/test_erasure.py` |
|---|---|---|
| D01, D02 | it ends in `review`, or is given up | `test_a_correction_that_has_to_stay`, `test_an_operation_that_is_given_up` |
| D03 | undone just before the last step, here or by another process | `test_undone_before_the_last_step` |
| D04 | a correction with a right version | `test_a_correction_with_a_right_version` |
| D05 | the last transaction fails, or stops at any point | `test_a_failure_in_the_last_transaction`, `test_a_crash_at_any_point_ends_the_same` |
| D06, D07 | cleaning, or reading the corrections again, fails | `test_only_the_cleaning_is_done_again`, `test_reading_the_corrections_again_fails` |
| D08 | an older version stopped between dropping the correction and closing | `test_a_correction_that_is_gone_already` |
| D09 | giving up fails halfway | `test_giving_up_is_all_or_nothing` |
| D10 | what stays of erased evidence | `test_nothing_readable_stays_of_erased_evidence` |
| D11 | the same number in another database | `test_the_same_number_in_another_database` |
| D12 | a backup brings the memory back | `test_a_backup_brings_no_evidence_back` |
| D13 | a number and time that is another memory in one database, and an erased one in the other | `test_what_is_known_of_one_database_says_nothing_about_another`, `test_which_database_it_is_cannot_be_told` |
| D14 | an evidence table from before the marks, also when the change is interrupted | `test_a_table_from_before_there_were_marks`, `test_the_change_of_the_table_is_all_or_nothing` |
| D15 | what was learned from a database that was replaced | `test_evidence_from_a_database_that_was_replaced`, `test_a_question_about_a_database_that_was_replaced`, `test_one_look_for_all_evidence`, `test_more_than_fit_in_one_question` |
| D16 | another database is there when it is time to clean, or MIND's file stays in use | `test_only_its_own_database_is_cleaned`, `test_our_own_file_is_not_rebuilt_each_time`, `test_cleaning_only_its_own_database` |
| D17 | undone before closing or during cleaning, and cleaned again | `test_undone_and_then_cleaned_later`, `test_undone_while_it_is_cleaned_again` |

`Fresh start.bat` clears the recognized app-owned tables, including the marks, only after path and schema validation and explicit confirmation. Unknown tables, an erasure journal with a table missing, and other columns than expected in the journal, `reflection_progress` or `companion_progression` make the reset refuse to proceed. An erasure that was not finished goes with the rest; if MIND's database was not there during the reset, it is not erased later either. The lock file `mindful.db.erasing` holds no data.

Limits:

- An older copy of Mindful's **own** database, or of both, has no newer marks. What was erased since then comes back unnoticed. The same when all journal tables are gone at once: that looks like a first start.
- A database that is replaced while Mindful runs is noticed as soon as a read finds an erased number, or before the next reflection. If that happens in the middle of a reflection, MIND itself may already have read it.
- Which database it is, is told by its first session. A copy with the same first session counts as the same database. Deleting there only reaches memories with the same number and time, so in practice those from before the copies went their own way. But "gone" may then have been seen in the other copy. When the first one returns, the marks keep the memory out of use until the owner decides.
- The last look at MIND's database (3a) and dropping the correction (3b) are two steps, in two files. No transaction covers both. A swap of the file in exactly that moment is not noticed until the next check; the marks still hold.
- Whether an answer is out of date (`unchanged_since`) is known within one running Mindful only. A second one would not be noticed by a reply the first is writing. The fixed port normally prevents two.
- Rows are read first, and which database it is is asked after. If the file is swapped exactly in between, and the new one has a memory with the same number and the same microsecond, the two can't be told apart in that one read. The same goes for an observation: a ticket doesn't say from which database the caller read.
- The request to erase (`EraseRequest`) has memory numbers and an operation id, not the times of what the owner saw. `start()` refuses a list that no longer matches, but can't prove that the owner saw exactly these memories.
- With a pending `another store`, reflection waits until that database is back. `abandon()` has no button yet.
- Going back to older code: only when `condition()` is `clear` and nothing is `restored`. Older code doesn't know the journal and would show such a memory.
- Beliefs and patterns made earlier have no link to their sources. Paraphrases, the diary, backup files themselves, and text that MIND's own command line puts in its session summaries and log are not covered.
- While MIND writes, a correction or a new reply waits. That includes making the embedding, which can take seconds when its model still has to be loaded. How long has not been measured.

To connect `Preferences`, afterwards: `within=preferences.erase_within`, `release=preferences.release_within`, `usable=` a function that gives `erasure.usable(id)`, and `marks=` one that gives `erasure.marks(ids)`. When `MINDBridge.erasure()` raises `JournalUnavailable`, those two answer False and `{}`. Without `marks` a memory is known by its number only; `tools/recall_bench.py` still does that, which is fine for its one database.

Verify: `.venv\Scripts\python.exe -B -m pytest tests/test_erasure.py tests/test_mind_calls.py -p no:cacheprovider`

### Searching

MIND's search turns every stored vector from JSON text into numbers at every question, and fetches every memory separately. Mindful's own way is faster once it runs, but **the first search after a start got slower**:

| | MIND's search | `recall.py` | Target |
|---|---|---|---|
| 1,000 memories, warm p95 | 212.3 ms | 62.6 ms | 100 ms |
| 5,000 memories, warm p95 | 1,181.6 ms | 192.2 ms | 250 ms |
| 1,000 memories, first search | 344.2 ms | **504.5 ms** | none |
| 5,000 memories, first search | 1,159.2 ms | **1,313.8 ms** | none |

From `benchmarks/20261224-131805-retrieval.json` and `benchmarks/20261224-134813-retrieval.json`, on one PC, with made-up vectors: making the vector of the question is not in it. The first search is about 160 ms slower with either number of memories. Why has not been measured; loading numpy and hashing every vector for the first time are likely. How much memory the app and its window use has not been measured either.

`mindful/memory/recall.py` gives the same answer as MIND's `retrieve()` with `check_conflicts=False`: the same memories, order and scores, the same counts of use and the same lines in MIND's log. MIND's files and functions are not changed. No index on disk, no guessing at neighbours, no extra model call or timer.

1. One question to the database reads number, type, source, time and vector text of all memories in use.
2. The numbers of the last search are kept in memory. Each vector is known by a hash of the text that is in the database **now**, not by the number of its memory. A changed vector, a backup or another database therefore can't give an old one; it is simply not recognised, and decoded.
3. All are compared at once in 32 bits, with a calculated limit on how far off that can be. Everything that could still belong to the best is calculated again by MIND's own function from the text itself. So rounding can't change the order, and equal scores stay in order of number, as with MIND.
4. In one write transaction it looks whether anyone wrote to the database since the comparison (SQLite's `data_version`), whether the best still are what they were, and whether the file is still the one at its place. If something changed, it opens the database again and searches again. The third and last time it holds the write lock from the start, so nothing can change and the order is right; other writers wait that long. Which file it is has to be known: if it is missing, can't be told, or is another one every time, that is an error, nothing is noted, and the kept vectors are let go. A missing database is not opened, because that would make an empty one. Fetching, counting, logging and linked memories go through MIND's own functions.

The filters for erasing and corrections come after it, unchanged, and have the last word.

**What it keeps.** Only vectors, no texts: about 1.5 KB for each memory, so 7.3 MiB for 5,000. The resident numeric matrix is capped at 48 MiB, not total process RSS. At 384 dimensions it can retain up to 32,768 vectors, with current transaction row hashes still verified each time. Beyond the cap the rest is decoded every time. When something is erased they are all let go at once. See [the scaling candidate notes](recall_scaling_candidate.md) for transient allocation and remaining full-scale qualification limits.

**What it needs while it works.** When nothing changed, no second copy of the vectors. When something did, the old and the new ones exist side by side for a moment, so at most 32 MiB, plus one block of 1,024 vectors (1.5 MiB) for what lies beyond the limit. Two searches at the same time can each need that. On top of it comes a short note about each memory (number, type, source, time, hash), which does grow with their number. `tools/recall_profile.py` shows what is kept and the most in use at once separately.

**A vector that can't be right** (unreadable, another length, not a number, infinite or absurdly large) is left out, and the console says once that there are some. This is the one deliberate difference from MIND: there the first two make every search fail, and NaN or infinity counts as a perfect match. When no stored vector or the question's own can be used, that is an error and not an empty result. Such a memory can still come along with one it is linked to: that goes by the link and not by its vector, and as with MIND it only has to be in use. The filters for erasing and corrections see it too.

**When MIND does it instead.** `recall.py` uses inner functions of MIND, so it only works with the exact files it was compared with (SHA-256 in `_KNOWN`). With another version, or without numpy, MIND's own search does the work: slower, and with MIND's own handling of such vectors. It says so once in the console. **After every change to MIND's `retriever.py`, `embedder.py` or `schema.py` the search is therefore slow again**, until `tests/test_recall.py` has been looked at and the hash replaced. `test_another_version_of_mind` fails then, so it can't go unnoticed. An error of the database itself is passed on.

| | Case | Test |
|---|---|---|
| S01 | every kind of question | `test_every_kind_of_question` |
| S02 | similarity below 0 or above 1 | `test_past_the_ends` |
| S03 | equal and almost equal scores | `test_equal_scores`, `test_almost_equal_scores` |
| S04 | linked memories that are archived, found already or linked twice | `test_associations` |
| S05 | counts of use and the log | every comparison in `ParityTest`, `test_what_was_noted_before_this_use` |
| S06 | erased or archived between comparing and fetching | `test_gone_in_between`, `test_archived_in_between`, `test_corrected_or_erased_in_between` |
| S07 | another vector for the same memory | `test_another_vector`, `test_a_mix_of_kept_and_new` |
| S08 | another database with the same numbers | `test_another_database_with_the_same_numbers` |
| S09 | vectors that make no sense, another version of MIND | `TrustTest` |
| S10 | a correction during the search | `test_corrected_or_erased_in_between` |
| S11 | the same again, and something that changes every time | `test_the_second_time_nothing_is_decoded`, `test_something_changes_every_time` |
| S12 | the unchanged benchmark uses it | `test_the_benchmark_as_it_is_uses_it`, `test_a_short_search` |
| S13 | another memory with the same number and vector | `test_another_memory_with_the_same_number_and_vector` |
| S14 | another type or source after comparing | `test_another_type_or_source_in_between` |
| S15 | NaN, infinity and other nonsense | `test_vectors_that_make_no_sense`, `test_no_vector_that_can_be_used` |
| S16 | really erased during a search | `test_erased_for_real_during_a_search`, `test_a_running_search_does_not_bring_them_back` |
| S17 | the database is replaced during a search | `test_the_database_is_replaced_in_between`, `test_another_file_takes_its_place` (made up: Windows doesn't allow it) |
| S18 | more memories than are kept | `test_no_more_than_allowed`; the amounts with `tools/recall_profile.py` |
| S19 | which file it is can't be told | `test_a_file_that_cannot_be_told` |
| S20 | one that wasn't chosen becomes the best | `test_another_one_becomes_the_best` |
| S21 | the last memory in use disappears | `test_the_last_one_disappears` |
| S22 | a linked memory whose vector can't be used | `test_a_linked_memory_with_such_a_vector` |

#### Each thing once (Y13, verified)

MIND gives a sentence that was told ten times ten places. With `standing`, which only the bridge's `retrieve_for_context` gives, `recall.retrieve` counts repeats as one before it chooses the best. Without it, nothing above changes. No model call and nothing stored.

- **A repeat** has the same type, the same source and the same words. Only the exact prefix the bridge writes is ignored (a real time and the speaker that fits the source, or that speaker alone), and the amount of white space. Capitals, punctuation, any other date and the time of a screen description count. The vector doesn't: the app makes it from the text with the time in it, so repeats have different ones, and different facts can have the same.
- **Its place** is that of the best score among the repeats, which is also the score it gets. **The newest one is shown**, because `owner_updates.py` goes by time: coffee, tea, coffee has to end with coffee. If one of the times can't be read, the best match is shown.
- **How far it looks.** It reads texts from the best score down, in the transaction of the comparison: at least 4 for each place, and at most 512. After 512 it gives fewer than asked for rather than repeats. No text is kept afterwards. Only what can still decide the order is calculated exactly.
- **Erased and corrected.** `standing` tells for each memory what the erasure journal and the corrections say of it, and only equal ones are put together. So a memory that may not be used never takes the place of a repeat that may. An erased number that is there again stands for itself only. If the journal can't be read, nothing is used. The filters after the search are unchanged.
- **Use is noted** only for the one that stands for its repeats, and not for what the journal or a correction hides, also when it is a linked one. When the bridge searches twice for one question, that is one use. Linked memories are those of the first one found.

Limits: what is hidden only after fetching, or left out because the owner replaced it, is still noted as used. Shown, but not noted: an erased number that proves to be another memory, and what came along with a hidden first one that couldn't be set aside. A hidden memory still takes a place in a search, as before. For a corrected one the bridge sets it aside and searches again; for one that is being erased, or came back, the place stays empty. The same thing in other words still takes several places. A newer repeat below the texts it read isn't seen. A linked memory can still be a repeat; the prompt leaves that out. When MIND searches by itself, repeats stay. Before each search all erasure marks are read once, which costs more with many erased memories; the filter after it only looks up what was found.

| | Case | Test (`OnceTest`) |
|---|---|---|
| D01 | repeats at other times, with other vectors | `test_repeats_at_other_times_with_other_vectors` |
| D02 | not asked for | `test_without_asking_for_it_repeats_stay` |
| D03 | other facts, types, sources or dates with one vector | `test_what_only_looks_the_same`, `test_the_prefix_the_bridge_writes` |
| D04 | the same as going through MIND's complete list | `test_the_same_as_going_through_all_of_them` |
| D05 | a time that can't be read | `test_a_time_that_cannot_be_read` |
| D06 | more than 512 repeats, or more than 512 asked for | `test_very_many_repeats`, `test_asked_for_more_than_it_reads` |
| D07 | few exact comparisons | `test_no_more_exact_comparisons_than_needed` |
| D08 | linked memories | `test_linked_memories_come_with_the_one_that_is_shown` |
| D09 | changed between comparing and fetching | `test_changed_in_between` |
| D10 | corrected, being erased, erased or back | `test_only_equal_standing_is_put_together`, `test_a_correction_that_hides_only_one_of_them`, `test_erased_ones_do_not_stand_for_others`, `test_hidden_ones_take_no_more_places_than_before`, `test_a_journal_that_cannot_be_read` |
| D12 | the use of hidden ones, and searching twice | `test_the_use_of_a_corrected_one_is_not_noted`, `test_what_came_along_with_a_hidden_one_is_not_noted`, `test_the_use_of_one_being_erased_is_not_noted` |
| D13 | all erasure marks are read once for a search | `test_all_marks_are_read_once_for_a_search` |
| D11 | through the bridge, and in the prompt | `test_through_the_bridge`; in `tests/test_owner_updates.py`: `test_repeats_leave_room_in_the_prompt`, `test_going_back_to_what_it_was` |

`tools/recall_profile.py` shows which part takes how long, also without the kept vectors, to see whether keeping them is worth it.

```
.venv\Scripts\python.exe -B -m pytest tests/test_recall.py -p no:cacheprovider
.venv\Scripts\python.exe -B tools/recall_profile.py --sizes 1000 5000
```

### Memory benchmark

`tools/recall_bench.py` checks whether the right memory comes back and the wrong one stays away. It runs the search Mindful uses (`recall.py`), the bridge's filter, corrections, `erasure.py` and `preferences.py` on throwaway databases with made-up memories (`tests/recall_fixtures.json`). No model runs: each case states how much a memory resembles the question, usually with the wrong one on top. It therefore tests the machinery, not how well the embedding model understands a question, and is no basis for choosing a minimum score.

An expectation ends as `PASS`, `FAIL` or `UNSUPPORTED`. The last means the search can't do it yet, and it is never counted as passed: keeping quiet when nothing fits (there is no minimum score), returning the same thing only once, preferring what holds in the present situation (Mindful's preferences do that, outside the search), recognising a corrected fact in other words (R15), and hiding only the wrong half of a memory (R17).

Known shortcomings are listed in `KNOWN`, now empty. Code 0 requires all required checks to pass, with no unexpected or missing results.

**Crowding out (R10, R20).** MIND chooses the best 8 before Mindful's filter, so every hidden memory that MIND still has in use takes a place, and enough repetitions of a wrong fact pushed the right one out. The filter stays; on top of it, such memories are now set aside in MIND at three moments:

| Moment | Where | For |
|--------|-------|-----|
| Right after storing | `MINDBridge._sort_new_memory` | what repeats a wrong fact after the correction (R20) |
| During a search with a limit | `MINDBridge._read`: if the filter had to drop something, sort, and search once more | what is already in the database, or could not be sorted before (R10) |
| At start-up | `app.py` | all of it at once |

If MIND's database is busy, the wrong fact is still filtered; the right one can then be missing until the next search. A second search for the same question doesn't count again in MIND's `access_count`, unless MIND searches by itself.

**What undo brings back (R21).** Only a memory that Mindful noted in `corrected_memories`, that no other correction hides, that is still `ARCHIVED`, and for which MIND's log gives `owner correction` as the last reason. What MIND summarised, let fade or deleted in the meantime stays that way. Without any reason in the log it stays archived too, and Mindful says so in its console.

**During a reflection.** A wrong fact that is told again could be read in the instant before it is set aside, and come back in other words. So the running reflection is stopped (`mind_calls.stop`), nothing it still gets from the model is stored, and it is done again later.

Times are for the search without turning the question into a vector, which takes the model. Targets still to be measured: p95 of at most 100 ms with 1,000 memories and 250 ms with 5,000.

```
.venv\Scripts\python.exe -B -m pytest tests/test_recall_bench.py -p no:cacheprovider
.venv\Scripts\python.exe -B tools/recall_bench.py --sizes 1000 5000
```

### Gaming and consent

Four separate questions. Passing one says nothing about the others:

| Question | Answered by |
|----------|-------------|
| May this be observed or learned? | `Preferences` consent, per category (not connected yet) |
| Is what it rests on still true? | `Corrections.unchanged_since`, `_revision` |
| May background work use the model now? | `gpu.gpu_busy()`, inside `llm_post` |
| May it speak up, play or touch the desktop now? | `gpu.gaming()`: the same, but it also holds when sharing the card is switched off (`MINDFUL_GPU_POLITE=0`) |
| May it touch the PC? | the skill's own permission, read again right before it acts (`ctx.still_allowed()`) |

A game never stops the owner from correcting, erasing or putting icons back. A "game" is a fullscreen window in front, or a graphics card at 40% or more.

| | Transition | Now | Test |
|---|---|---|---|
| G01, G08, G11 | Game before a background call, right after one, or before Mindful starts | refused | `test_gaming` |
| G02, G12 | Game during a reflection, fullscreen or in a window | the call that is running is finished; the next is refused, and with it the rest. The counter stays. A quick reflection then gives nothing; a deep sleep gives a little rest, and XP only for what it had already learned | `test_gaming`; `test_mind_calls` for what follows a refusal |
| G03, G14 | Game while a remark waits in the queue | dropped. A learned question is not shown, and not counted | `test_gaming`, `test_preferences` |
| G04 | Game while a question is visible | no such window yet. It should take the question away; silence already counts for nothing | none |
| G05 | Game during an erase | the erase is finished, cleaning included | none needed: erasing doesn't look at games |
| G06, G07 | Games start and stop | at most one reflection per 10 minutes, one thought per kind | `test_thrift`, partly |
| G09 | Neither can be measured | goes on as if there is no game, on purpose | `test_gaming` |
| G10 | Owner chats during a game | answered on the processor; the rest still waits | `test_gaming` |
| G13 | Playing with skills during a game | doesn't start. If the game starts meanwhile, no icon or file is moved, and it earns nothing | `test_gaming` |
| G27, G28, G31, G32 | It can't tell whether there is a game: no view of the window in front, no measurable load, or its own load in the way | no icon or file is moved, whatever the permission says | `test_gaming` |
| G29 | The owner keeps talking while it sleeps, so its own load never fades | after 60 seconds that step goes without the model: fixed words, no dream, no new self-description. Emerging waits for another moment | `test_gaming` |
| G30 | Game between two tries at a name, or before the first words | looked for again; no name, or fixed words | `test_gaming` |
| C01, C04, C06 | Consent withdrawn, also when it is given again, with work under way | that work is void | `test_preferences` |
| C02, C08 | Consent withdrawn with an open question, also after a restart | void, and not asked | `test_preferences` |
| C03 | Consent withdrawn during a reflection | not applicable: consent is about learned preferences. MIND's reflection has no consent switch | none |
| C05 | Consent withdrawn during an erase | the erase goes on | `test_erasure` |
| C07 | Skill permission withdrawn | counts at once: it is read again right before the move | `test_gaming` |

How it works:

- **Its own load is not a game.** A fullscreen window is looked for every time. The load of the card is not looked at during Mindful's own call and 3 seconds after it, because that load may be its own. MIND makes its calls right after each other, so `memory_reflection` first waits those 3 seconds (`wait_for_own_load`). The owner's corrections cut that wait short. The later steps of a deep sleep (name, self-description, ideas, dream, words on waking) wait in the same way (`_pause` in `reflect.py`). A reflection takes about 3 seconds longer per call; chat never waits for this.
- **Not knowing.** Thinking goes on when nothing can be measured (G09). Moving icons or files does not: `gpu.surely_no_game()` wants to see the window in front and a measured load below 40% that is not its own. The load is measured with `nvidia-smi`, so on a PC without an NVIDIA card it never moves anything by itself.
- **Waiting events** (`_take_event` in `api/app.py`). Dropped during a game: remarks and animations (`_NOT_OVER_A_GAME`). Kept until it is over: the start of a reflection, a request to sleep, and milestones (`_AFTER_A_GAME`). Everything else goes on, such as speech into the microphone.

Known limits:

- A game in a window counts by the load of the card alone. A light one is missed, and heavy work such as rendering a video counts as a game.
- An event is taken from the queue just before it is sent. When the window disconnects at that very moment, it is lost. It is never shown twice.
- During a long streamed reply Mindful can take its own load for a game. Then a remark is dropped, or a reflection put off, without need.
- What already stands on the screen when a game starts, stays until it fades.

Verify: `.venv\Scripts\python.exe -B -m pytest tests/test_gaming.py -p no:cacheprovider`

---

## Companion State

The `CompanionState` class manages Mindful's own SQLite database (`data/mindful.db`), which is separate from MIND's database. It stores:

- `companion_state` (singleton row): species, name, hatch date, fatigue, mood, is_hatched, session_count
- `session_log`: one row per Mindful session (start time, end time, memory count), the newest 1000. Histories that keep only their newest rows are listed in `core/bounded.py`
- `hatch_profile`: accumulated species scores from each session's memory analysis
- `companion_progression` (singleton row): the chapters after adolescence, see `progression.md`. Conversations and five kinds of owner decisions count for them, XP doesn't
- `nest_plan` (one row) and `projects` (at most 12): what the owner plans in the growth panel, see `progression.md`

State is loaded on startup and written through the class methods. The state file persists across sessions.

---

## Personality Engine

The personality engine (`mindful/companion/personality.py`) generates conversation responses with full context injection:

1. **System prompt**: Built from species traits, description, fatigue level, and mood. Egg and hatched companions have entirely different system prompts.

2. **Memory retrieval**: Semantically retrieves 8 relevant memories using MIND's retriever, keyed on the user's message.

3. **Screen context**: Injects the last 3 screen observations from the perception loop buffer.

4. **Conversation history**: Sends the last 8 to 16 turns word for word. Older turns are folded into a running summary, renewed about once per 9 turns. Memories that repeat those turns are left out of the prompt.

5. **LLM call**: Sends to `qwen3.5:4b` via Ollama's `/api/chat` endpoint. Not streaming — waits for full response. Timeout: 120 seconds.

6. **Post-processing**: Stores the exchange in MIND, accumulates 3 fatigue points, updates conversation history.

---

## Hatch System

The hatch system operates in two phases:

**Score accumulation** (per session): Every tick during deep sleep, all MIND memories are loaded and scored against each species' `hatch_signals` list. Multi-word signal phrases score higher than single words. Scores accumulate in `hatch_profile`.

**Hatch trigger**: During deep sleep, if the being has reached the hatchling stage (XP threshold) and `session_count >= EGG_SESSION_THRESHOLD` (5), `perform_emergence()` runs. This: determines the winning species from accumulated memory scores, generates a name via `qwen3.5:4b` (informed by dominant memory themes), writes the species and name to state, and pushes an EMERGE event to the SSE stream. That name is only a suggestion: the user then settles the name via the naming dialog (keep it, ask for another, or type one). If no name could be generated, the suggestion stays empty; the species label is never used as a name.

**Hatch reveal**: The HATCH event carries the wake message (generated by `generate_wake_message()`). The frontend displays a special overlay with the companion's new sprite, species name, and first words.

---

## FastAPI + pywebview

FastAPI runs on `localhost:7433` in a daemon thread. pywebview opens a native always-on-top window pointing at this local server. The frontend receives companion-initiated events via Server-Sent Events (SSE) at `/api/events`.

The SSE stream is how the perception loop communicates with the frontend. The loop pushes to a `queue.Queue`. The SSE generator polls this queue every 2 seconds and streams any pending events to the connected client.

Long-running operations (chat responses, sleep) use `asyncio.get_event_loop().run_in_executor(None, ...)` to avoid blocking the async FastAPI loop.

### Only its own window

`platform/clickthrough.py` changes the style, the shape and the backdrop of a window. It gets the handle from the pywebview window that `app.py` binds, never by searching the desktop. Right before each change it asks Windows whether that handle exists and belongs to this process. That leaves an instant between asking and changing, which Windows gives no way to close. If not, or if that can't be told, it changes nothing. It keeps no handle and no last state, so a window that Windows made anew is handled like the first one.

Earlier it searched for a window of a Chromium kind with "Mindful" in its title. That could be a browser tab or an editor, and as far as the source tells never the pet's own window. So the overlay styles (no taskbar button, never the active window, layered) may reach the pet for the first time now. A window that becomes layered gets full opacity at once, and its old styles back when that fails, because it could be invisible otherwise. Still to be checked on a real screen: whether the chat box gets the keyboard, because the window doesn't become active by a click. `MINDFUL_OVERLAY_STYLES=0` switches the styles off.

**The shape of a window that was made anew.** Windows can give the pet another native window while Mindful runs. That one has no outline and may have its backdrop back.

- `WindowShaper` looks up the handle at every request, and again right before the change. If the window was replaced in between, nothing is cut. It remembers the last handle only to see that there is a new one, whose backdrop it then switches off at once.
- `/api/pet/sense`, which the page already asked for several times a second, now also says whether the window has a shape (`shaped`). It asks Windows itself, so a new window with the same number is noticed too. On `false` the page sends its outline again, also when the pet sits still. It is not `false` when the shape was taken away on purpose, or when Windows sees no shape right after giving one: sending it over and over wouldn't help. No new timer or request, one small extra question to Windows each time. Until then, usually less than half a second, the whole rectangle can be seen.
- Sizes or rectangles that make no sense, and a window without a size, are refused before anything changes. The page tries again after half a second.
- Shaping never touches the overlay styles, so `MINDFUL_OVERLAY_STYLES=0` means the same as before.

Still to be checked on a real screen: that Windows does make the window anew in practice and it looks right afterwards, and the outline at 100, 125, 150 and 200%.

| | Case | Test in `tests/test_clickthrough.py` |
|---|---|---|
| W01, W04 | its own window, and another one of the same program | `test_its_own_window_gets_the_styles`, `test_another_window_of_the_same_program` |
| W02, W09, W11 | no window, no answer, a title with "Mindful" elsewhere | `test_no_window_of_its_own_to_be_found`, `test_not_knowing_whose_it_is` |
| W03, W10 | a window of another program | `test_a_window_of_another_program`, `test_shape_and_backdrop_of_another_window` |
| W05, W06 | a handle that is gone or reused, a window made anew | `test_a_handle_that_became_another_programs`, `test_a_window_made_anew` |
| W07 | a change that fails | `test_a_change_that_fails_can_be_tried_again` |
| W08 | click-through on a shaped window | `test_a_shaped_window_can_always_be_petted` |
| W12 | a 64-bit handle | `test_a_large_handle_stays_whole`, `test_nothing_is_cut_to_32_bits` |
| W13, W14 | another owner halfway a change | `test_another_owner_between_reading_and_writing`, `test_another_owner_while_the_region_is_made` |
| W15, W16 | Windows refuses a shape, or taking it away | `test_a_region_that_is_refused`, `test_taking_the_region_away_is_refused` |
| W17 | an ordinary start | `test_an_ordinary_start` |
| W18, W20 | another owner, or an error, when the opacity is set | `test_another_owner_right_after_the_style`, `test_opacity_that_raises` |
| W19 | the styles fail, click-through works | `test_styles_that_fail_are_told_and_tried_again` |

| | Case | Test in `tests/test_window_shape.py` |
|---|---|---|
| H01 | its own window, a 64-bit handle | `test_its_own_window_gets_the_shape` |
| H02 | no window, or one without a handle | `test_no_window_to_shape` |
| H03, H04 | the old handle belongs to another program, or to another window of Mindful | `test_a_handle_that_became_another_programs`, `test_the_old_handle_is_another_window_of_ours_now` |
| H05 | made anew, also with the same number | `test_a_window_made_anew` |
| H06, H07 | made anew, or another one bound, during a request | `test_made_anew_while_the_shape_is_worked_out`, `test_another_window_is_bound` |
| H08 | 100, 125, 150 and 200% | `test_screen_scaling` |
| H09 | numbers that make no sense | `test_numbers_that_make_no_sense` |
| H10 | a pet that sits still in a new window | `test_the_page_hears_that_the_shape_is_gone`, and `node tests/shape.test.js` for the page |
| H11 | the overlay styles, on or off | `test_the_overlay_styles_are_another_matter` |
| H12 | Windows refuses | `test_what_fails_can_be_tried_again` |
| H13 | made anew while looking whether it has a shape | `test_made_anew_while_looking_at_the_region` |
| H14 | the shape was taken away on purpose | `test_a_shape_that_was_taken_away_on_purpose` |
| H15 | it can't be told whether there is a shape | `test_looking_at_the_region_fails` |

---

## Fatigue and Reflect Thresholds

| Parameter | Default | Effect |
|-----------|---------|--------|
| FATIGUE_PER_TICK | 1 | Added each perception tick |
| FATIGUE_PER_CONVERSATION | 3 | Added per conversation exchange |
| FATIGUE_THRESHOLD | 40 | Sleep button appears; TIRED actions possible |
| QUICK_REFLECT_THRESHOLD | 12 | Memories since last reflect triggers auto-reflect |
| SCREEN_CAPTURE_INTERVAL | 60s | Seconds between screenshots |
| PERCEPTION_TICK_INTERVAL | 30s | Seconds between full tick cycles |
| EGG_SESSION_THRESHOLD | 5 | Sessions before hatch eligibility |
| EGG_MEMORY_THRESHOLD | 30 | Memories before hatch eligibility |

All thresholds are tunable via environment variables — see `mindful/core/config.py`.


## Dedicated Mindful model direction

See [Mindful model roadmap](mindful_model_roadmap.md): specialize a pretrained small model with measured, bounded adapter training while keeping private memories and action boundaries outside the weights. No training or model switch is implied by this plan.
