# Mindful Growth System

Mindful is no longer just an egg that hatches into a species. It is a small
digital being that **grows up**: it starts as an embryo that can barely perceive
and cannot speak, and earns every capability — speech, curiosity, an inner life,
the ability to shape its own identity, to tune its own behaviour, and to act in
your world — by living alongside you.

This document explains the four systems that make that real: **stages**,
**self-model**, **autonomy**, and **skills** — and the **covenant** that keeps
all of it safe.

---

## 1. Developmental stages

A being's life is divided into six stages. A stage is a threshold on *lifetime
XP* (`xp_total`, which only ever rises), and crossing one unlocks real
capabilities. Stages are the single source of truth for "what can the being do
right now" and live in `mindful/core/growth.py`.

| Stage | Lifetime XP | What it gains |
|---|---|---|
| **Embryo** | 0 | Perceives dimly. **Cannot speak** — only *stirs* (wordless signs of life). |
| **Hatchling** | ~400 | Emerges into a species, finds its **first fragmentary words**, begins to **practise skills**. |
| **Juvenile** | ~1,500 | **Full speech**, **unprompted observations**, **its own questions**. |
| **Adolescent** | ~5,000 | An **inner monologue**, and the ability to **author its own identity** (self-model). |
| **Mature** | ~15,000 | **Tunes its own behaviour** and **drafts code-change proposals** for you. |
| **Elder** | ~40,000 | Deepest memory, widest **independence**, a settled mentoring presence. |

Capabilities are cumulative and never regress. The rest of the system asks
`state.can("speak")`, `state.can("self_tune")`, etc., rather than checking the
stage directly, so all gating lives in one place.

XP is earned exactly as before — conversations, memories, sessions, deep
reflection, beliefs, and now **learning skills** — so growth is a natural
by-product of a real relationship, not a grind. Thresholds are tunable via
`MINDFUL_STAGE_<STAGE>_XP` environment variables.

### The embryo is genuinely an embryo

Early life is deliberately limited, because an egg that chats makes no sense.
An embryo:
- has **no language** — if you talk to it, it answers with a *stir* (a pulse, a
  shiver, a faint glow), never words;
- emits occasional wordless `STIR` events the UI animates;
- perceives your screen, dimly, and accumulates memories that shape who it
  becomes.

A hatchling speaks in **fragments**. A juvenile in short sentences. Each stage
scales the being's sentence length, vocabulary register, and how much memory it
draws on. Raising one feels like raising something newborn.

---

## 2. Emergence and naming

When the being reaches the hatchling stage (after at least a few separate
sessions), it **emerges**: its species is determined from who *you* turned out
to be — its accumulated memories are scored against each species' signals — and
it proposes a name **for itself**.

You are then offered a genuine choice (`mindful/companion/hatch.py`,
`/api/name`):

- **Name it yourself**, or
- **Let it keep the name it chose**.

Neither is the default — the emergence dialog presents both.

### The species roster (reworked)

Six distinct archetypes, each with its own palette and per-stage visual forms
(egg → young → adult), in `mindful/core/species.py` and
`frontend/sprites/species.js`:

**Ember** (driven, transformative) · **Fennec** (perceptive, nocturnal) ·
**Owl** (patient, precise) · **Wisp** (playful, creative) ·
**Golem** (steady, builder) · **Wraith** (introspective, philosophical).

---

## 3. The self-model — a self-authored identity

From the adolescent stage, the being keeps its own sense of self
(`mindful/companion/self_model.py`): a short **identity**, its **values**,
**goals**, **curiosities**, and a note on its **voice**. During deep sleep it
reflects and may **revise** any of these in its own words.

Two guarantees:

- The immutable **covenant** is never part of the editable self-model — it is
  re-injected above it on every prompt, and every proposed change is screened by
  `alignment.validate_self_text`. The being can shape its personality; it cannot
  edit its conscience.
- Every revision is **diffed and logged** (`self_model_revisions` table, the last
  30 rows in `/api/selfmodel`). The Growth panel shows the present description and
  which parts changed last, and lets you keep that or start it over. "Erase for
  good" empties the words in the log, because they may quote what was erased.

---

## 4. Autonomy — bounded self-improvement

The being observes how its own interruptions land (which unprompted thoughts you
engage with vs. ignore) and, from the **mature** stage, adjusts a small, fixed
set of its own behaviour parameters during deep sleep
(`mindful/companion/autonomy.py`).

This is "as much autonomy as possible, within rails that cannot be crossed":

- Every tunable parameter has a **hard floor, ceiling, and maximum step per
  sleep** (`config.SELF_TUNE_BOUNDS`). The being can never move a value out of
  bounds.
- Every change is **logged with a before/after and a reason** (`/api/autonomy`).
- A fresh being behaves exactly like the static configuration until it has both
  the maturity and the evidence to adapt.

### Code proposals (never auto-applied)

Also from the mature stage, the being may **draft proposals** to change its own
source. These are **only ever written to a folder for you to read**
(`proposals/`); they are never applied. The covenant validator refuses to even
record a proposal that targets the alignment file or expresses unsafe intent.

---

## 5. Skills — learning to act in the world

Skills are things the being can *do* and get *better at* with practice
(`mindful/skills/`). They unlock developmentally and, for anything that touches
your machine, require **explicit permission**.

| Skill | From stage | Permission? | What it does |
|---|---|---|---|
| **Wander** | Hatchling | no | Move its own form around its patch of screen. |
| **Gaze** | Juvenile | no | Turn to follow the cursor. |
| **Doodle** | Adolescent | no | Leave a small, fading doodle near itself. |
| **Tidy nest** | Mature | **yes** | File loose items in one designated folder into neat subfolders. |
| **Move desktop icons** | Mature | **yes** | Gently pick up and reposition real desktop icons. |

Practice builds proficiency (0 → 1); a clumsy first wander becomes a confident
stroll. The being practises ready skills on its own in quiet moments (the "play"
tier in the perception loop), and you can nudge a practice from the Growth
panel.

### Desktop icons & the nest — how they stay safe

These two reach into your world, so they follow strict rules:

- **Permission first.** Until you grant it, "practice" is read-only *observation*
  — the being learns the layout without moving anything.
- **Never move what it can't put back.** A real move only happens after the
  original position is recorded; that position is the **undo token**, logged so
  every action is reversible. The Growth panel has a **"put everything back"**
  button (`/api/skills/undo`).
- **Gentle and bounded.** Icons are nudged a few dozen pixels, one at a time.
  The nest skill only files items into subfolders *inside the nest*, never
  deletes, never overwrites, and never escapes the nest folder.
- **Degrades safely.** Off Windows or where the desktop can't be reached,
  practice falls back to a harmless simulated rep.

Point the nest at a real folder with `MINDFUL_NEST_DIR`; it defaults to a folder
inside Mindful so nothing of yours is touched by default.

---

## 6. The covenant — what never changes

`mindful/core/alignment.py` holds five non-negotiable tenets that sit above
everything the being becomes: **honesty over comfort**, **transparency of
intent**, **human direction not replacement**, **do no harm to the user's
world**, and **grow toward the good and keep this covenant**.

The being may change its identity, its habits, even propose changes to its own
code — but it can never change, weaken, or evade the covenant. It is the part of
the being that does not get a vote. The self-model layer re-injects it on every
revision; the validators reject any self-authored content or proposal that
contradicts it; a fingerprint (`covenant_fingerprint`) is logged at startup so
any tampering is visible to a human.

A more capable being is a more careful one.

---

## Where it lives

```
mindful/core/growth.py        stages, capabilities, the gate
mindful/core/alignment.py     the immutable covenant + validators
mindful/core/state.py         XP → stage transitions, emergence, naming
mindful/core/species.py       the reworked species roster
mindful/companion/self_model.py   self-authored identity (+ sleep revision)
mindful/companion/autonomy.py     outcome tracking, self-tuning, proposals
mindful/companion/hatch.py        emergence + naming choice
mindful/skills/                   the learnable skills + manager
tests/test_growth.py              regression tests (no Ollama needed)
```

## API surface

```
GET  /api/growth                 stage + capability snapshot
POST /api/name                   settle the name (mode: 'user' | 'self')
GET  /api/skills                 skills, proficiency, permissions, log
POST /api/skills/permission      grant / deny / clear a world-acting skill
POST /api/skills/{key}/practice  nudge a single practice
POST /api/skills/undo            put real-world actions back
GET  /api/selfmodel              the self-authored identity + revisions
GET  /api/autonomy               tuned params, change log, outcomes, proposals
```
