# Permanent companion progression, pure policy V1

The policy itself (`mindful/core/progression.py`) does not read or write a database, activate a model, open a window, or grant any real-action permissions. Its state is stored and shown, and all six kinds of evidence are recorded (see the next sections). So every chapter and every milestone can be earned, over real time.

## What is stored

`mindful/core/progression_store.py` keeps one row in `companion_progression`, in Mindful's own database. `CompanionState` creates it at the next start.

- **Old saves** start with an empty ledger. The stage and the creation date are taken over; XP, sessions and memories never count as evidence.
- **Changes** are one transaction that takes the write lock before reading. A change that breaks off did not happen.
- **Damage:** a row or table that is not exactly right is not used, repaired or replaced. Mindful still starts; `progression.available` is then false. A row that is plausible but was edited by hand cannot be recognised.
- **Generation token:** new for every companion, and never part of the snapshot. The row also names the companion it belongs to.
- **Reading:** `growth_snapshot()["progression"]`, also in `/api/growth`. Capabilities, skills and permissions do not depend on it.
- **Fresh start:** option 1 keeps chapters and eligibility, and drops the counters. If the row is damaged or of a newer version, option 1 refuses before anything is erased. Option 2 deletes the row, so the new egg gets a new token.

## What counts

| Kind | Recorded when | Where |
|---|---|---|
| `CONVERSATION` | the companion gave a real, whole answer, and nothing was corrected or erased meanwhile | `personality._run_response_postprocessing` |
| `MEMORY_REVIEW` | a correction of the owner set at least one stored memory aside, or the owner kept memories that came back with a backup | `add_correction`, `keep_restored` in `api/app.py` |
| `PREFERENCE` | the owner chose another reply length or tone than what held, and it was saved | `set_style` in `api/app.py` |
| `PROGRESS_REVIEW` | the owner kept, or had started over, the newest change the companion made to its self-description | `review_self_model` in `api/app.py` |
| `MOCK_NEST_REVIEW` | the owner kept another plan for the pretend nest than the one that was kept | `keep_nest` in `api/app.py` |
| `PROJECT_REVIEW` | the owner looked back on a project of which every step is done or dropped, on a later UTC day than it was made, once per project | `look_back_on_project` in `api/app.py` |

- **How it talks** (growth panel). Reply length and tone, from the fixed lists in `memory/preferences.py`. It adds one sentence to the chat prompt, from the juvenile stage on. The same choice again changes nothing and doesn't count. It is kept when memories are erased, as it holds no text; a fresh start removes it.
- **Its self-description** (growth panel, "Its sense of self"). It rewrites this in deep sleep, from adolescence. *Keep it* leaves the text. *Start this over* puts back the first words of the parts it changed, not the text from before, because that may quote something erased since. Each change can be decided about once, only the newest, and without a change there is no button. These changes depend on the model: when it revises nothing, there is nothing to decide.
- **All of these are real decisions,** not a button for progress. Opening the panel counts for nothing, and none gives a permission.
- **Not counted:** an egg's gesture, an error message, an empty answer or "...", an answer that was cut off, XP, observations, thoughts, sleep. There is no endpoint to claim a completion.
- **In two steps.** `begin_completion(kind)` notes the companion and the UTC day before the work; `finish_completion()` checks both again afterwards. Work that passes midnight does not count. After the first time in a day, `begin_completion` gives None and nothing is written.
- **It never breaks a chat.** If it can't be stored, it does not count, and the conversation goes on.
- **Limits:** a finished answer counts also when the window was closed before it was shown. A program on this computer that uses the chat endpoint can't be told apart from the owner.

## Planning together

`mindful/companion/planning.py`, shown in the growth panel. No model is used for it, and nothing runs when the panel is closed.

- **The pretend nest.** Four pretend folders on a grid of 12 by 6, the same as on the separate page `mock_nest.html`. It suggests the plan with the least walking. The owner says what stays where it is, looks at other places, and keeps one plan. Stored: a number for the place and the names of the pretend folders that stay. It doesn't know the real desktop, moves nothing and asks for no permission. It is not connected to the skill that moves icons.
- **Projects.** Up to 12, each with 2 to 6 steps. The owner makes them, ticks steps off, looks back with two answers from a fixed list, and removes them. After looking back only removing is possible. When one answer to "what helped" was given at least twice and more than any other, the panel says so. That is counting, not advice from a model.
- **The words stay there.** The words of a project go into no prompt, memory or log, so the companion doesn't know them. Erasing a memory doesn't erase a project. The list before "Erase for good" says how many projects contain the same words. Removing one overwrites it in the database file.
- **Two windows.** Each change names the revision it was based on. An older one gets 409 and the panel shows what is stored.
- **Damage.** A plan that can't be right counts as none. A project whose steps can't be read can only be removed.
- **What it can't tell:** whether a step was really done. Somebody who makes projects only to look back on them gets one counted day per real day, like with any other kind.

## Erasing memories

"Erase for good" drops the counters in the same transaction in which the erasure is written down (`within` in `memory/erasure.py`, `progression_store.forget_for_erasure`). So either both happened or neither, and repeating or finishing an erasure later drops nothing again. Chapters, eligibility, name and token stay. The rest of that UTC day is closed, and a conversation that began before the erasure doesn't count after it, also not past midnight.

- **What it costs:** the count of meaningful days starts at 0 again, for every erasure, also late in the five years. The kinds have to be shown again too, for the next chapter. For Ancient this means 600 meaningful days without an erasure in between. The counters hold no link to a memory, so a part can't be taken out. The panel says so before the owner confirms.
- **What it made of the memories** goes in the same transaction (`memory/derived.py`), and the owner sees it before confirming:
  - Its self-description. Every part that it wrote itself starts over from its first words, because nothing keeps which memories it used, and times can't be trusted for that (a clock set back, a backup). When only a note is erased, without memories, only the parts with its words. If more parts would go than the owner was shown, nothing is erased and they are asked to look again.
  - All words in the log of that description. Which part changed and when stays.
  - Entries of its body's diary that have the words of the correction, and then all its dreams, which are made of that diary. A dream or a self-description that was being written meanwhile is dropped. What its body had at hand, and the last things it saw on the screen, go too.
  - Projects and proposals stay. The owner is told how many have the words.
- **Not covered:** the same thing in other words elsewhere, backups, what was erased before this existed, and what a console or a saved log showed earlier. Mindful no longer prints what it heard, saw, thought or dreamed.
- **Chapters that can't be trusted** (damaged, or of a newer version) don't stop an erasure and are left as they are. In this version nothing counts with them.

## In the growth panel

`chapterHtml` in `frontend/index.html` shows the present chapter, the six chapters, what the next one takes, and the milestones. It is fetched with the rest of the panel, so there is no extra polling, and nothing in it can be clicked. When the next chapter needs a kind that is not recorded yet (`RECORDED` in `progression_store.py`), it says so. A new chapter or milestone gives one `CHAPTER` event for the usual toast, which waits until a game is over. If Mindful stops before that, the toast is lost but the chapter is not.

Tests: `.venv\Scripts\python.exe -B -m pytest tests/test_planning.py tests/test_progression_flow.py tests/test_progression_store.py tests/test_progression.py -p no:cacheprovider` and `node tests/chapters.test.js`

## Backward-compatible identity

The existing developmental stages keep their original keys, numeric indices and capabilities: embryo 0, hatchling 1, juvenile 2, adolescent 3, mature 4 and elder 5. Their existing XP thresholds, species, art, name, skills and owner-granted permissions are not replaced. This independent chapter track starts only after adolescence. Existing mature and elder companions retain their legacy title and visual floor; an elder can earn earlier chapters and abilities without losing elder status. The new chapter label is separate from stage index and should not be sent as a replacement sprite key. No new eligibility is granted just because a save is old or has high lifetime XP.

## Proposed five-year curve

These calendar and meaningful-day thresholds are provisional policy targets, not a measured real-world pacing guarantee. A distinct day with a trusted completed interaction counts once. Each different category also counts at most once that day. At least one real owner conversation is required, and category diversity admits alternatives rather than forcing one prescribed action.

| Chapter ID | Display | Minimum tenure | Meaningful days | Distinct evidence categories |
|---|---|---:|---:|---:|
| apprentice_v1 | Apprentice | 30 days | 12 | 1 |
| adept_v1 | Adept | 90 days | 30 | 2 |
| artisan_v1 | Artisan | 180 days | 60 | 2 |
| elder_v1 | Elder | 365 days | 120 | 3 |
| sage_v1 | Sage | 730 days | 240 | 3 |
| ancient_v1 | Ancient | 1,825 days | 600 | 4 |

A companion that goes unused does not lose progress, and no daily streak or catch-up timer exists. Time alone never grants a chapter. A person who returns after years can earn multiple qualifying chapters in one real meaningful transition, but no earlier milestones are invented. The UTC date is provided by a trusted caller; clock rollback, old/future completion dates, another generation or failed/cancelled outcomes are rejected. Manually awarded XP, routine automatic screen observations, background model replies, and session restarts are not evidence. The policy cannot establish that an event really came from an authenticated internal completion; wiring a public endpoint to arbitrary events would defeat the contract and is forbidden.

## Permanent eligibility, never permission

| Stable eligibility ID | Chapter | Evidence days | Future meaning |
|---|---|---:|---|
| chronicle_v1 | Apprentice | 3 conversation | Owner-visible progression diary with generic milestones, not copied memories |
| quiet_ritual_v1 | Adept | 2 acknowledged preference | Owner-selected quiet routine; no silent expansion of observation rights |
| memory_curator_v1 | Artisan | 3 confirmed memory review | Bounded suggestions for inspecting or correcting memories, not deletion |
| ghost_nest_blueprint_v1 | Artisan | 2 mock nest review | Saved fictional layouts, preview and undo; no real desktop access |
| mentor_v1 | Sage | 3 project review | Owner-triggered retrospective or checklist; no unattended model activity |
| legacy_export_v1 | Ancient | 2 progress review | Explicit, owner-selected export of generic progression only |

The pure evaluator records a unique stable eligibility ID only after its chapter and evidence tests hold. Late evidence may earn a missed eligibility after a higher chapter. Eligibility is not an implemented action, model capability, permission, or promise that it can run on a particular PC. In a later integration, actual actions still require separate owner consent, current settings, game safety, action-specific validation, and preview/undo as applicable. Denial, revocation or game state must never change rank to coerce the user. Owners can disable an available ability at any time. Cosmetic chapter accents may be species-specific, with the original silhouette and owner-chosen appearance preserved; no extra inference or wider memory context is required.

## Bounded state and lifecycle

State is immutable and versioned, with a generation token, UTC origin and most recent accepted day, legacy floor, count of at most 600 distinct meaningful days, current-day category bitmask, six category counters capped at 12, latest earned chapter and a finite ordered tuple of six eligibility IDs. There is no raw event text, memory identifier, transcript, file name, model output or growing history. The caller must pass actual UTC dates, not arbitrary event timestamps; advanced wall clocks remain a limitation and the distinct-day requirement prevents one large time advance from granting all chapters. The current policy does not save individual milestone dates. A later atomic commit can retain a small milestone timestamp list if necessary; never retain source text for earning proofs.

Migration starts empty, optionally keeping a known legacy creation date but never reconstructing old events from XP, sessions or memories. The existing stage is retained independently, and `keep_legacy_stage` cannot lower it or grant chapters by itself. `forget_experience` purges pending evidence counters, retains only generic permanent chapter/eligibility and the anti-replay day gate, and seals the current day against replay. This policy has no memory provenance, so arbitrary content erasure requires conservatively clearing pending evidence rather than pretending to reverse a specific source fact. `reset_progression` is a separate explicit earning-epoch reset retaining the legacy stage, and `reset_to_egg` is a distinct new-generation action that also resets that index. Both clear the chapter and eligibility ledger and reject the previous token. No safety permission is copied or granted by either helper. Persisted state corruption or unknown IDs fail strict validation, not a permissive migration. No real reset is implemented here.

## Integration plan

The storage, the reset schema, the snapshot field, all six producers, the toast and the panel are built. Not done: visuals on the companion itself and the abilities.

The versioned storage, six trusted completion producers, separate snapshot object, notifications and reset schema checks are integrated in source and synthetic tests. No additional idle polling or model call is required for chapter tracking. Existing API stage keys and sprite indices remain unchanged. Actual visual chapter accents and ability actions are not implemented. The running companion has not been restarted or tested against its actual state for this release. Project titles and steps stay in their own local storage; the sole non-planning-API access is the erasure preview, which counts matches using the same read-only connection and correction predicate, never returns project text or changes projects. The regression checks this count-only exception and preserves the deletion/erasure boundary.

Run the pure policy tests from the staged project root with `python -B tests/test_progression.py`. All dates are simulated values; there is no real waiting, model or external access.
