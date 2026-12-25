# Adaptive curiosity

Which of the things the owner said does it want to ask about? `mindful/memory/curiosity.py`
decides that from what it heard before. It replaces the 0 to 100 value that went up with every
chat and screen description. **Off by default.**

The idea comes from how small animals such as fruit flies treat what is new: a novel stimulus
gets attention, a repeated one less and less (habituation), and a change brings the attention
back. This is a few lines of arithmetic with that shape. It is not a model of a fly brain, and
it says nothing about feeling or consciousness.

## Switching it on and off

Put this in `Mindful/.env` and restart Mindful:

```
MINDFUL_ADAPTIVE_CURIOSITY=1
```

| Setting | Default | Meaning |
|---------|---------|---------|
| `MINDFUL_ADAPTIVE_CURIOSITY` | `0` | `1` lets it learn from chats and ask |
| `MINDFUL_CURIOSITY_PER_DAY` | `2` | questions in 24 hours; `0` is none, more than 2 is not possible |
| `MINDFUL_CURIOSITY_COOLDOWN` | `1800` | seconds between questions; less is not possible |

- With `0` it asks no curiosity questions at all. Its other remarks are as before. At the next
  start it also forgets what it was curious about.
- To see what it does: `http://localhost:7433/api/curiosity` while Mindful runs. It gives the last
  outcome and each cue with its interest, as memory numbers without text. There is no panel yet.
- An explicit denial of the existing `talk` learning permission wins over this setting, including
  a first denial before a grant. Every actual consent change invalidates cues, pending evidence,
  and queued questions. Regranting does not revive them. If the preference `speaking_up` is `less`,
  it asks at most once in 24 hours, with twice the time in between. A changed rate is checked against
  the original reservation before dispatch. `more` changes nothing. Neither has a button yet.
- Switching it on is not permission for anything else: no look at the screen, no file, no action.

It only asks when a game can surely be ruled out (`gpu.surely_no_game()`). That needs `nvidia-smi`, so
on a PC without an NVIDIA card it never asks.

## How it works

1. **Something was said.** Both halves of an exchange are committed, and the answer has words in it.
   The bundled MIND save API can optionally return an exact committed receipt (store identity, memory
   ID and timestamp, read in the save transaction and returned after commit). Curiosity requires
   both receipts from the same store and the original consent/revision permit. If an older standalone
   MIND does not support receipts, normal chat still stores memories and curiosity does not count
   them. Not counted: a failed or cut-off answer, an exchange dropped by a correction, one from before
   the juvenile stage, a stale/replayed receipt or one without current permission.
2. **The next eligible tick** sees something new. It waits during chat and the 45-second grace
   after the last reply finishes. Then: known current owner presence, awake and old enough,
   current permission and rate, and a positive game check. Unknown presence, game or permission
   stops it before a memory read. Consuming a chance never creates a backlog or retry.
3. **Learning.** It reads the memories behind its cues and the new ones, by bounded ID lookup,
   leaving room for recent owner evidence (32 total rows at most), and compares transient words
   (Jaccard, at most 64 words each):
   - 70% or more the same: that cue gets less interesting, and there is no question
   - 20% or more: the older cue gets interesting again, and the new one becomes a cue
   - otherwise: a new cue
4. **Choosing.** Interest is novelty, halved every 7 days, less what it is used to. The highest
   eligible one wins if it is at least 0.35. Older visible evidence can influence habituation, but
   cannot be surfaced if the bounded recent owner-authority window cannot establish that it still
   holds. The attempt and rate budget are written before any model call; failed writes prevent it.
5. **Asking.** One existing model call, with that one quote as data. Before dispatch it checks the
   current permission, quiet moment, rate reservation, positive game state, active anchor and
   database identity again. It checks game state once more after the final anchor read, then
   cheap quiet/permission checks immediately before dispatch. After the answer it checks
   permission and visible evidence again.
   The event carries `_revision`, so corrections, erasure or consent changes drop it before it
   is shown. Existing game-event suppression still applies.

A choice uses up one of the two questions, even if the model then fails. So a failure is never
repeated.

## What is kept

Two rows in `learning_state` in `data/mindful.db`:

- `curiosity_cues`: at most 24 cues. Each has the memory's number and time, novelty, exposure,
  progress, and when it was last fed and asked.
- `curiosity_state`: which MIND database (when its first session began), the exact ID and timestamp
  of the newest evidence it learned from, and the last two times it attempted a question.

No text, title, path, hash or vector. That table is known to `Fresh start.bat`, which empties it.

| What happens | Cues | When it last asked |
|--------------|------|--------------------|
| A correction, or its undo | gone, in the same transaction | stays |
| Erasing a memory | all gone, in the same transaction | stays |
| Any actual `talk` consent change | gone, in the same transaction | stays |
| Another MIND database | gone at the next look | stays |
| Older copy / anchor or evidence watermark mismatch | all derived cues and watermark cleared conservatively | stays |
| Fresh start | gone | gone |

## What it costs

| When | Work |
|------|------|
| A tick with nothing new | one look at a flag in memory |
| After a chat | two small committed receipts, one permit check, one bounded pending cue |
| Refused | at most a few small reads of `mindful.db`, and one look for a game |
| A look | one read of at most 32 memories by number, one small write |
| A question | that, plus two additional positive game checks around the final anchor read, bounded before/after anchor checks, one existing model call of at most 80 tokens, one small write |

No new thread, timer, search, embedding or screen capture. These are counts from the code; nothing
was measured.

## Limits

- It compares words, not meaning. A paraphrase counts as new, and two texts that share common words
  can seem related.
- **Progress is always 0.** Nothing tells it that a question led to something. An answer, a click or
  silence is not taken for that.
- **The screen is left out.** There is no separate permission to learn from it, and `preferences.py`
  doesn't accept it as evidence either.
- At most 8 new memories wait to be learned from, in memory only. After a restart they are not.
- If the clock was ahead and is set back, it stays silent until that time has come.
- Newer owner authority is checked within the bounded read. If older evidence is outside the part
  of the recent window that was fully read, it may shape familiarity but is not eligible to ask
  about. A newer active owner statement that is too long to read also blocks older prompts.
  This does not claim semantic recall of all five years.
- A copied older database with missing or changed cue/last-evidence receipt conservatively clears
  derived interest. Identity and receipt checks cannot prove arbitrary external replacement is
  atomic with model dispatch; the narrow rechecks and existing correction guards fail closed on
  known changes. A deliberately modified database preserving every identity, ID and timestamp
  while altering content cannot be detected from those metadata alone. No content fingerprint is kept.
  The synthetic 1827-day bound is not a claim of five years of actual operation.
- `curiosity_threshold` and `curiosity_observation_gain` still exist, and self-tuning can still change
  and list them. They no longer do anything.

## Status and next steps

Phase 1, in the code: the choice, storage, forgetting, limits, chat, the perception loop, and the
read-only endpoint. Tests are in `tests/test_curiosity.py`.

Not built:

1. A switch and an overview in the growth panel, with buttons for the two preferences.
2. A way for the owner to say that a question was worth it, tied to that question. Only that may
   change `progress`.
3. Learning from the screen, only with a permission of its own.
