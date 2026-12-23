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

1. **Screen capture** (every `SCREEN_CAPTURE_INTERVAL` seconds, default 600): Captures the primary monitor as a PNG using Pillow's `ImageGrab.grab()`. Sends the image to `qwen3.5:4b` via Ollama for a 100–200-word description. Stores the description in MIND as a SEMANTIC/VISUAL_OBSERVATION memory. Near-duplicate descriptions (Jaccard ≥ 0.85) are skipped. Keeps the last 3 descriptions in a rolling buffer.

2. **Fatigue accumulation**: Adds `FATIGUE_PER_TICK` (1 point) to the companion's fatigue state.

3. **Quick reflect check**: If memories since last reflect exceed `QUICK_REFLECT_THRESHOLD` (12), pushes a REFLECT event to the event queue.

4. **LLM decision pass**: Builds a perception context including current time, session duration, the 3-screen buffer, 4 recent memories, fatigue level, and minutes since last conversation. Sends this context to `qwen3.5:4b` with a decision prompt using structured JSON output: `{"action": "SILENT|OBSERVE|MUSE|TIRED|SLEEP|DEEP_REFLECT|REQUEST_SLEEP", "content": "...", "reason": "..."}`.

5. **Event dispatch**: Non-SILENT events are pushed to the thread-safe event queue. The SSE endpoint picks them up and streams them to the frontend.

The loop runs in a daemon thread — it dies automatically when the main process exits. It can be paused (for deep sleep) and restarted.

---

## Memory Bridge

The `MINDBridge` class wraps MIND's modules and provides a clean interface. It:

- Injects MIND's root directory into `sys.path` at import time
- Optionally loads MIND's `.env` file (only for overrides like `MIND_MODEL` or `MIND_OLLAMA_URL`)
- Creates a session entry in MIND's `sessions` table on init
- Provides `store_conversation`, `store_observation`, `retrieve_for_context`, `retrieve_recent`, `quick_reflect`, and `get_all_memories`

Memory storage uses MIND's `save_memory(db_path, candidate, session_id)` directly. Retrieval uses MIND's semantic `retrieve(db_path, query, top_k)` function, which uses sentence-transformers for embedding and cosine similarity for ranking.

Reflection delegates to MIND's `run_reflection(db_path, ...)` which runs entirely on a local Ollama model (`qwen3.5:4b` by default) for cluster consolidation, belief extraction, and pattern mining. No cloud API keys are required — everything runs offline.

---

## Companion State

The `CompanionState` class manages Mindful's own SQLite database (`data/mindful.db`), which is separate from MIND's database. It stores:

- `companion_state` (singleton row): species, name, hatch date, fatigue, mood, is_hatched, session_count
- `session_log`: one row per Mindful session (start time, end time, memory count)
- `hatch_profile`: accumulated species scores from each session's memory analysis

State is loaded on startup and written through the class methods. The state file persists across sessions.

---

## Personality Engine

The personality engine (`mindful/companion/personality.py`) generates conversation responses with full context injection:

1. **System prompt**: Built from species traits, description, fatigue level, and mood. Egg and hatched companions have entirely different system prompts.

2. **Memory retrieval**: Semantically retrieves 8 relevant memories using MIND's retriever, keyed on the user's message.

3. **Screen context**: Injects the last 3 screen observations from the perception loop buffer.

4. **Conversation history**: Maintains the last 6 turns in a module-level buffer, included in every Ollama chat call.

5. **LLM call**: Sends to `qwen3.5:4b` via Ollama's `/api/chat` endpoint. Not streaming — waits for full response. Timeout: 120 seconds.

6. **Post-processing**: Stores the exchange in MIND, accumulates 3 fatigue points, updates conversation history.

---

## Hatch System

The hatch system operates in two phases:

**Score accumulation** (per session): Every tick during deep sleep, all MIND memories are loaded and scored against each species' `hatch_signals` list. Multi-word signal phrases score higher than single words. Scores accumulate in `hatch_profile`.

**Hatch trigger**: During deep sleep, if the being has reached the hatchling stage (XP threshold) and `session_count >= EGG_SESSION_THRESHOLD` (5), `perform_emergence()` runs. This: determines the winning species from accumulated memory scores, generates a name via `qwen3.5:4b` (informed by dominant memory themes), writes the species and name to state, and pushes an EMERGE event to the SSE stream. The user then settles the name via the naming dialog.

**Hatch reveal**: The HATCH event carries the wake message (generated by `generate_wake_message()`). The frontend displays a special overlay with the companion's new sprite, species name, and first words.

---

## FastAPI + pywebview

FastAPI runs on `localhost:7433` in a daemon thread. pywebview opens a native always-on-top window pointing at this local server. The frontend receives companion-initiated events via Server-Sent Events (SSE) at `/api/events`.

The SSE stream is how the perception loop communicates with the frontend. The loop pushes to a `queue.Queue`. The SSE generator polls this queue every 2 seconds and streams any pending events to the connected client.

Long-running operations (chat responses, sleep) use `asyncio.get_event_loop().run_in_executor(None, ...)` to avoid blocking the async FastAPI loop.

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
