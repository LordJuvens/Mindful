"""
config.py — Settings, paths, and constants for Mindful.

All tuneable parameters live here. Edit freely.
"""

from __future__ import annotations

import os
from pathlib import Path

# ── Paths ─────────────────────────────────────────────────────────────────────

# Absolute path to the MIND project directory (sibling to Mindful/)
_HERE = Path(__file__).resolve().parent.parent.parent
MIND_PATH = str(_HERE.parent / "MIND")

# Mindful's own SQLite database (companion state, separate from MIND)
DB_PATH = os.environ.get("MINDFUL_DB_PATH", str(_HERE / "data" / "mindful.db"))  # override = throwaway test pet

# Where the being writes self-improvement proposals for the user to review.
# These are never auto-applied — they are drafts, kept for a human to read.
PROPOSALS_DIR = str(_HERE / "proposals")

# The being's "nest" — a single folder it may learn to tidy, once the skill is
# unlocked AND the user has granted permission. Defaults to a subfolder of the
# project so nothing outside Mindful is ever touched without an explicit
# override. Point MINDFUL_NEST_DIR at a real folder to let it keep that tidy.
NEST_DIR = os.environ.get("MINDFUL_NEST_DIR", str(_HERE / "data" / "nest"))

# ── Ollama ────────────────────────────────────────────────────────────────────

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

# Conversation model
#   Used for all text generation: responses, observations, monologue, reflection,
#   curiosity questions, hatch naming, memory judgment, and context summarisation.
#   Sampling: temperature 0.7 / top_p 0.9 / top_k 40.
#
# Vision model (must accept images)
#   Used exclusively for screen capture description in screen.py.
#
# GPU-polite default (2026-12): ONE small multimodal model, Qwen 3.5 4B, talks
# and sees, so only ~3 GB is loaded for both jobs. It is a thinking model; the
# hidden reasoning is switched off for every call in mindful/core/gpu.py,
# otherwise it uses up the short reply budgets and returns empty text.
# MIND uses the same model for reflection (MIND_REFLECTION_MODEL in its .env).
# Override either variable to go back to separate, larger models.
CONVERSATION_MODEL = os.environ.get("MINDFUL_CONV_MODEL", "qwen3.5:4b")
VISION_MODEL = os.environ.get("MINDFUL_VISION_MODEL", CONVERSATION_MODEL)

# ── Perception timing ─────────────────────────────────────────────────────────

# Seconds between automatic screenshot captures
# Slightly longer than tick interval to reduce vision model load
SCREEN_CAPTURE_INTERVAL: int = int(os.environ.get("MINDFUL_SCREEN_INTERVAL", "600"))

# Seconds between perception loop ticks.
# The loop now runs on a three-tier system:
#   Every tick (30s):       screen capture check + fatigue accumulation
#   Every 3rd tick (90s):   inner monologue generation
#   Every 10th tick (5min): full LLM perception decision pass
PERCEPTION_TICK_INTERVAL: int = int(os.environ.get("MINDFUL_TICK_INTERVAL", "30"))

# Private thoughts and the "shall I say something?" pass only run when something
# has happened since the last one: another app, a chat, a new observation, a
# change of mood. When nothing happens, or the user is away, they still run once
# per this many seconds. 0 = run on every interval, whatever happens.
THOUGHT_HEARTBEAT: int = int(os.environ.get("MINDFUL_THOUGHT_HEARTBEAT", "900"))

# ── Reflection thresholds ─────────────────────────────────────────────────────

# Number of new memories since last quick-reflect that triggers auto-reflect
# Raised to 12 to reduce over-triggering and allow fatigue to build naturally
QUICK_REFLECT_THRESHOLD: int = int(
    os.environ.get("MINDFUL_QUICK_REFLECT_THRESHOLD", "12")
)

# ── Fatigue system ────────────────────────────────────────────────────────────

# Fatigue points at which the companion suggests sleep (shows rest button)
FATIGUE_THRESHOLD: int = int(os.environ.get("MINDFUL_FATIGUE_THRESHOLD", "40"))

# Fatigue level where companion strongly suggests deep sleep
FATIGUE_SLEEP_SUGGESTION: int = int(os.environ.get("MINDFUL_FATIGUE_SLEEP_SUGGESTION", "65"))

# Fatigue gained per perception tick
FATIGUE_PER_TICK: int = 1

# Fatigue gained per conversation exchange
FATIGUE_PER_CONVERSATION: int = 3

# Fatigue relief from quick reflect — small consolidation, not full restoration
# Rest should mean something; quick reflect is a pause to process, not a reset
FATIGUE_QUICK_REFLECT_REDUCTION: int = 8

# Fatigue relief from deep sleep — full reset, the genuine restoration
FATIGUE_DEEP_SLEEP_REDUCTION: int = 100

# ── Hatch thresholds ──────────────────────────────────────────────────────────

# Number of Mindful sessions before hatch eligibility
EGG_SESSION_THRESHOLD: int = int(os.environ.get("MINDFUL_EGG_SESSIONS", "5"))

# Number of MIND memories before hatch eligibility
EGG_MEMORY_THRESHOLD: int = int(os.environ.get("MINDFUL_EGG_MEMORIES", "30"))

# ── Server ────────────────────────────────────────────────────────────────────

PORT: int = int(os.environ.get("MINDFUL_PORT", "7433"))

# ── Mood labels ───────────────────────────────────────────────────────────────

MOOD_LABELS = ["curious", "content", "pensive", "restless", "tired", "dreaming"]

# ── Curiosity system ──────────────────────────────────────────────────────────

# Questions it asks by itself about what the owner said (memory/curiosity.py and
# docs/curiosity.md). Off until the owner sets this to 1; off also forgets, at the
# next start, what it was curious about. It gives no other permission.
ADAPTIVE_CURIOSITY: bool = os.environ.get("MINDFUL_ADAPTIVE_CURIOSITY", "0") == "1"

# These can only make it ask less: 1800 seconds and 2 in 24 hours are the limits.
CURIOSITY_COOLDOWN: int = max(1800, int(os.environ.get("MINDFUL_CURIOSITY_COOLDOWN", "1800")))
CURIOSITY_PER_DAY: int = max(0, min(2, int(os.environ.get("MINDFUL_CURIOSITY_PER_DAY", "2"))))

# LEGACY, all below: the 0-100 value that was here before. It no longer decides
# anything. The names stay for the settings and the self-tuning log that use them.
CURIOSITY_THRESHOLD: float = float(
    os.environ.get("MINDFUL_CURIOSITY_THRESHOLD", "65")
)

# Passive decay per perception tick (curiosity fades slowly without stimulation)
CURIOSITY_PASSIVE_DECAY_PER_TICK: float = 1.5

# Gain each time a new screen observation is stored
CURIOSITY_OBSERVATION_GAIN: float = 8.0

# Gain each time a conversation exchange occurs (conversations spark curiosity)
CURIOSITY_CONVERSATION_GAIN: float = 5.0

# How much curiosity drops after Echo asks a question (prevents re-asking immediately)
CURIOSITY_QUESTION_DECAY: float = 40.0

# ── Vision token budgets (Gemma 4) ────────────────────────────────────────────

# Passive perception tick — concise description, moderate detail
VISION_TOKEN_BUDGET_PASSIVE: int = 560

# Active processing — direct request or curiosity-driven, higher detail
VISION_TOKEN_BUDGET_ACTIVE: int = 1120

# ── Self-triggered deep reflect ───────────────────────────────────────────────

# Minimum seconds between Echo-initiated deep reflect cycles (30 minutes)
SELF_REFLECT_COOLDOWN: int = int(
    os.environ.get("MINDFUL_SELF_REFLECT_COOLDOWN", "1800")
)

# ── Quick reflect cooldown ─────────────────────────────────────────────────────

# Minimum seconds between quick reflect events (10 minutes).
# Without this, the memory-count threshold fires on every tick while
# memories >= QUICK_REFLECT_THRESHOLD, causing multiple REFLECT events to
# queue before the first one completes (double/triple-fire issue).
QUICK_REFLECT_COOLDOWN: int = int(
    os.environ.get("MINDFUL_QUICK_REFLECT_COOLDOWN", "600")
)

# ── Startup grace period ──────────────────────────────────────────────────────

# Number of ticks after loop start (or restart after sleep) during which quick
# reflect is suppressed. Prevents reflect from firing in the unsettled window
# between sleep completing and the new session state loading cleanly.
STARTUP_GRACE_TICKS: int = int(
    os.environ.get("MINDFUL_STARTUP_GRACE_TICKS", "5")
)

# ── Experience / levelling ────────────────────────────────────────────────────
#
# Mindful's XP system is deliberately slow and generous: the companion is a
# long-term relationship, not a game with a grind. XP accrues from memory
# formation and knowledge consolidation (the things that *actually* make
# Echo smarter), not from raw interaction time.
#
# Awards are granted from a handful of well-defined hook points in the
# perception loop and reflect pipeline. See `CompanionState.add_xp()` for
# the mechanics — this block only holds the tuneables.

XP_PER_MEMORY: int         = int(os.environ.get("MINDFUL_XP_PER_MEMORY",        "10"))
XP_PER_BELIEF: int         = int(os.environ.get("MINDFUL_XP_PER_BELIEF",        "50"))
XP_PER_PATTERN: int        = int(os.environ.get("MINDFUL_XP_PER_PATTERN",       "100"))
XP_PER_CONTRADICTION: int  = int(os.environ.get("MINDFUL_XP_PER_CONTRADICTION", "30"))
XP_PER_DOCUMENT_FED: int   = int(os.environ.get("MINDFUL_XP_PER_DOCUMENT_FED",  "75"))
XP_PER_SESSION: int        = int(os.environ.get("MINDFUL_XP_PER_SESSION",       "25"))
XP_PER_CONVERSATION: int   = int(os.environ.get("MINDFUL_XP_PER_CONVERSATION",  "5"))
XP_PER_DEEP_REFLECT: int   = int(os.environ.get("MINDFUL_XP_PER_DEEP_REFLECT",  "60"))
XP_PER_HATCH: int          = int(os.environ.get("MINDFUL_XP_PER_HATCH",         "500"))

# XP required to reach level N is roughly `XP_BASE * XP_GROWTH ** (N-1)`.
# With the defaults (100 base, 1.4 growth) the curve goes:
#   L1→L2:  100    L2→L3:  140    L3→L4:  196
#   L5→L6:  384    L10→L11: 2,061  L20→L21: 59,568
# ...which keeps the first few levels rewarding without making high-level
# gains impossible.
XP_BASE: int       = int(os.environ.get("MINDFUL_XP_BASE",   "100"))
XP_GROWTH: float   = float(os.environ.get("MINDFUL_XP_GROWTH", "1.4"))

# ── Self-tuning bounds ──────────────────────────────────────────────────────────
#
# Once the being reaches the `mature` stage it may adjust a small set of its
# own behaviour parameters during deep sleep, based on what it observes about
# how its interruptions land. Autonomy is real but bounded: every tunable has
# a HARD floor and ceiling enforced here, and the being can never move a value
# outside [min, max]. The defaults match the static config above so a fresh
# being behaves identically until it has earned the right to adapt — and even
# then only within these rails.
#
# Format: param_name -> (floor, ceiling, max_step_per_sleep)
# `max_step_per_sleep` caps how far a single self-tune cycle may move a value,
# so adaptation is gradual and observable rather than abrupt.
SELF_TUNE_BOUNDS: dict[str, tuple] = {
    # Legacy, no longer has an effect (see "Curiosity system" above).
    "curiosity_threshold":        (45.0, 90.0, 8.0),
    # Seconds between full perception decision passes (× tick interval).
    "perception_interval_ticks":  (6,    20,   2),
    # Seconds between inner-monologue ticks (× tick interval).
    "monologue_interval_ticks":   (2,    8,    1),
    # Fatigue at which it starts hinting toward rest.
    "fatigue_threshold":          (30,   70,   6),
    # Legacy too.
    "curiosity_observation_gain": (3.0,  12.0, 1.5),
}

# Master switch: even at the mature stage, self-tuning can be disabled here.
SELF_TUNE_ENABLED: bool = os.environ.get("MINDFUL_SELF_TUNE", "1") == "1"

# ── Skill practice ──────────────────────────────────────────────────────────────
#
# Proficiency runs 0.0 → 1.0. A skill gains a little each time it is practised
# successfully; the curve is deliberately slow so mastery means something.
SKILL_PROFICIENCY_PER_PRACTICE: float = float(
    os.environ.get("MINDFUL_SKILL_GAIN", "0.04")
)
# XP awarded the first time a skill is practised, and (smaller) each practice after.
XP_PER_SKILL_LEARNED: int   = int(os.environ.get("MINDFUL_XP_PER_SKILL_LEARNED", "120"))
XP_PER_SKILL_PRACTICE: int  = int(os.environ.get("MINDFUL_XP_PER_SKILL_PRACTICE", "8"))
# Odds, per eligible perception tick, that the being practises a ready skill.
SKILL_PRACTICE_CHANCE: float = float(os.environ.get("MINDFUL_SKILL_PRACTICE_CHANCE", "0.18"))

# ── Visual memory deduplication ────────────────────────────────────────────────

# Jaccard word-set similarity threshold for screen observation deduplication.
# If the new description is >= this similar to the last stored observation,
# the write is skipped. Prevents repeated near-identical desktop descriptions
# from accumulating in MIND between ticks.
# Range: 0.0 (store everything) – 1.0 (only store exact duplicates).
VISUAL_SIMILARITY_THRESHOLD: float = float(
    os.environ.get("MINDFUL_VISUAL_SIMILARITY_THRESHOLD", "0.85")
)
