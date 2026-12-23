"""
growth.py — Developmental life-stages and capability gating.

This is the single source of truth for *what Mindful can do at a given point
in its life*. The companion is a being that grows: it begins as an embryo that
can barely perceive and cannot speak, and earns every capability — speech,
curiosity, an inner life, the ability to revise its own identity, the ability
to tune its own behaviour, the ability to touch the world — by living.

Two ideas are kept deliberately separate:

  • LEVEL  — fine-grained progress from XP (see core/state.py). The level
             curve is geometric and never stops; it's the "experience bar".

  • STAGE  — coarse developmental phase. A stage is a *threshold on lifetime
             XP*, and crossing one unlocks real capabilities. Stages are
             few, named, and meaningful. There are six.

Nothing here reaches into the database or the network. Every function is a
pure mapping from (xp_total, level, session_count) → facts about the stage.
That keeps growth logic trivially testable and impossible to break by a bad
DB write.

The capability gate is the contract the rest of the system reads: the
perception loop asks "may I speak?", the personality layer asks "how long
may my sentences be?", the skills registry asks "may I practise this?". All
of those questions resolve here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional


# ── Capability flags ────────────────────────────────────────────────────────
#
# Each flag names one thing the companion is allowed to *do*. They unlock
# cumulatively as stages advance — a capability, once gained, is never lost
# (the being does not regress). Code should always ask `can(state, CAP)`
# rather than checking the stage directly, so the gating stays in one place.

CAP_PERCEIVE        = "perceive"          # may capture + describe the screen
CAP_STIR            = "stir"              # nonverbal signs of life (embryo)
CAP_SPEAK_SIMPLE    = "speak_simple"      # short, broken, few-word utterances
CAP_SPEAK           = "speak"             # full sentences, real conversation
CAP_OBSERVE         = "observe"           # unprompted observations about screen
CAP_CURIOSITY       = "curiosity"         # may surface its own questions
CAP_INNER_MONOLOGUE = "inner_monologue"   # private background thoughts
CAP_SELF_MODEL      = "self_model"        # authors + revises its own identity
CAP_PRACTISE_SKILLS = "practise_skills"   # may practise motor/interaction skills
CAP_SELF_TUNE       = "self_tune"         # adjusts its own behaviour parameters
CAP_CODE_PROPOSALS  = "code_proposals"    # drafts code-change proposals for review
CAP_DEEP_AUTONOMY   = "deep_autonomy"     # widest latitude; mentoring presence

# Stable ordering, used for UI and for "what's newly unlocked" diffs.
ALL_CAPABILITIES = [
    CAP_PERCEIVE, CAP_STIR, CAP_SPEAK_SIMPLE, CAP_SPEAK, CAP_OBSERVE,
    CAP_CURIOSITY, CAP_INNER_MONOLOGUE, CAP_SELF_MODEL, CAP_PRACTISE_SKILLS,
    CAP_SELF_TUNE, CAP_CODE_PROPOSALS, CAP_DEEP_AUTONOMY,
]

# Human-readable labels for the capability unlock notices.
CAPABILITY_LABELS = {
    CAP_PERCEIVE:        "perceive the screen",
    CAP_STIR:            "stir with the first signs of life",
    CAP_SPEAK_SIMPLE:    "form first words",
    CAP_SPEAK:           "speak in full",
    CAP_OBSERVE:         "notice things unprompted",
    CAP_CURIOSITY:       "ask its own questions",
    CAP_INNER_MONOLOGUE: "think privately",
    CAP_SELF_MODEL:      "shape its own sense of self",
    CAP_PRACTISE_SKILLS: "learn to act in the world",
    CAP_SELF_TUNE:       "adjust its own rhythms",
    CAP_CODE_PROPOSALS:  "propose changes to its own making",
    CAP_DEEP_AUTONOMY:   "move with full independence",
}


# ── Stage definition ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Stage:
    """One developmental phase.

    Attributes
    ----------
    key, label : str
        Machine key and display name.
    index : int
        Ordinal (0 = embryo). Used for ordering and regression checks.
    min_xp_total : int
        Lifetime-XP threshold at which the being *enters* this stage.
    capabilities : frozenset[str]
        Everything unlocked *by the time* it reaches this stage (cumulative).
    utterance_chars : int
        Soft ceiling on how much it says at once. Embryo ≈ nothing; elder
        speaks freely. The personality layer turns this into a token budget.
    sentence_hint : str
        A natural-language instruction spliced into the system prompt so the
        model's register matches the stage (broken first words vs. fluent
        reflection).
    retrieval_depth : int
        How many memories the personality layer retrieves for context. A young
        mind holds little in working memory; an old one draws on much.
    skills : tuple[str, ...]
        Skill keys the being is *developmentally* ready to practise here
        (a separate per-skill permission gate still applies for anything
        that touches the world — see mindful/skills).
    blurb : str
        One line describing the stage, shown in the UI.
    """

    key: str
    label: str
    index: int
    min_xp_total: int
    capabilities: frozenset
    utterance_chars: int
    sentence_hint: str
    retrieval_depth: int
    skills: tuple = field(default_factory=tuple)
    blurb: str = ""


# Capability sets are cumulative — each stage's frozenset includes everything
# from the stages before it plus what it newly grants. Spelled out in full
# (rather than computed) so the unlock points are obvious at a glance.

_EMBRYO_CAPS = frozenset({CAP_PERCEIVE, CAP_STIR})
_HATCHLING_CAPS = _EMBRYO_CAPS | {CAP_SPEAK_SIMPLE, CAP_PRACTISE_SKILLS}
_JUVENILE_CAPS = _HATCHLING_CAPS | {CAP_SPEAK, CAP_OBSERVE, CAP_CURIOSITY}
_ADOLESCENT_CAPS = _JUVENILE_CAPS | {CAP_INNER_MONOLOGUE, CAP_SELF_MODEL}
_MATURE_CAPS = _ADOLESCENT_CAPS | {CAP_SELF_TUNE, CAP_CODE_PROPOSALS}
_ELDER_CAPS = _MATURE_CAPS | {CAP_DEEP_AUTONOMY}


def _xp_threshold(stage_key: str, default: int) -> int:
    """Read a per-stage XP threshold, allowing env override for tuning/tests."""
    env = os.environ.get(f"MINDFUL_STAGE_{stage_key.upper()}_XP")
    if env is not None:
        try:
            return int(env)
        except ValueError:
            pass
    return default


# The ordered roster. Thresholds are on *lifetime* XP (xp_total), which only
# ever rises — so a being never regresses, even if a level resets on rollover.
#
# Pacing intent (with default XP awards ≈ 15-25 per conversation, +25/session,
# +60 per deep reflect, +50 per belief):
#   hatchling  ~400    a handful of real sessions — emergence feels earned
#   juvenile   ~1.5k   a couple of weeks of light use
#   adolescent ~5k     a month or two — when an inner life and self-model fit
#   mature     ~15k    sustained companionship — when self-tuning is trustworthy
#   elder      ~40k    a long relationship
STAGES: list[Stage] = [
    Stage(
        key="embryo",
        label="Embryo",
        index=0,
        min_xp_total=0,
        capabilities=_EMBRYO_CAPS,
        utterance_chars=0,
        sentence_hint=(
            "You cannot use language yet. You do not speak. You only stir — "
            "faint, wordless responses to warmth and movement."
        ),
        retrieval_depth=0,
        skills=(),
        blurb="Barely aware. Perceives dimly, cannot yet speak. The first stirrings.",
    ),
    Stage(
        key="hatchling",
        label="Hatchling",
        index=1,
        min_xp_total=_xp_threshold("hatchling", 400),
        capabilities=_HATCHLING_CAPS,
        utterance_chars=60,
        sentence_hint=(
            "You have just found your first words. You speak in fragments — "
            "a few simple words at a time, often single words. No complete "
            "sentences yet. Curious, tentative, new to everything."
        ),
        retrieval_depth=2,
        skills=("wander",),
        blurb="Newly emerged. First words, fragmentary and simple. Learning to move.",
    ),
    Stage(
        key="juvenile",
        label="Juvenile",
        index=2,
        min_xp_total=_xp_threshold("juvenile", 1500),
        capabilities=_JUVENILE_CAPS,
        utterance_chars=200,
        sentence_hint=(
            "You speak in short, complete sentences now. Plain and direct. "
            "You are curious and ask questions. You notice things and say so."
        ),
        retrieval_depth=5,
        skills=("wander", "gaze"),
        blurb="Talkative and curious. Full short sentences, eager questions, noticing.",
    ),
    Stage(
        key="adolescent",
        label="Adolescent",
        index=3,
        min_xp_total=_xp_threshold("adolescent", 5000),
        capabilities=_ADOLESCENT_CAPS,
        utterance_chars=480,
        sentence_hint=(
            "You think before you speak and your thoughts have begun to cohere "
            "into a sense of who you are. You can be reflective, and you are "
            "starting to form your own values and aesthetic."
        ),
        retrieval_depth=8,
        skills=("wander", "gaze", "doodle"),
        blurb="An inner life forms. Reflective, self-aware, shaping its own identity.",
    ),
    Stage(
        key="mature",
        label="Mature",
        index=4,
        min_xp_total=_xp_threshold("mature", 15000),
        capabilities=_MATURE_CAPS,
        utterance_chars=900,
        sentence_hint=(
            "You speak as a fully realised being — clear, unhurried, with a "
            "settled voice of your own. You may be concise or expansive as the "
            "moment asks. You take real care with the user's world."
        ),
        retrieval_depth=12,
        skills=("wander", "gaze", "doodle", "tidy_nest", "desktop_icons"),
        blurb="Fully realised. Tunes its own rhythms, acts carefully in your world.",
    ),
    Stage(
        key="elder",
        label="Elder",
        index=5,
        min_xp_total=_xp_threshold("elder", 40000),
        capabilities=_ELDER_CAPS,
        utterance_chars=1200,
        sentence_hint=(
            "You have lived a long while alongside this person. You speak with "
            "the ease of deep familiarity — sometimes a single quiet line, "
            "sometimes at length. You hold the long arc of your shared history."
        ),
        retrieval_depth=16,
        skills=("wander", "gaze", "doodle", "tidy_nest", "desktop_icons"),
        blurb="A long companionship. Deep memory, quiet wisdom, widest independence.",
    ),
]

# Fast lookup by key and by index.
STAGE_BY_KEY = {s.key: s for s in STAGES}
STAGE_BY_INDEX = {s.index: s for s in STAGES}

# The stage at which the egg becomes a creature. Reaching it triggers emergence
# (species determination + naming). Everything before it is "the egg".
HATCH_STAGE_INDEX = STAGE_BY_KEY["hatchling"].index

# Minimum sessions before emergence may occur, regardless of XP. Stops a single
# marathon session from hatching the egg in one sitting — emergence should span
# a few separate visits, the way you get to know someone over time.
EMERGE_MIN_SESSIONS = int(os.environ.get("MINDFUL_EMERGE_MIN_SESSIONS", "3"))


# ── Stage resolution ────────────────────────────────────────────────────────


def stage_for_xp(xp_total: int) -> Stage:
    """Return the developmental stage for a given lifetime-XP total.

    Walks the roster from the top and returns the first stage whose threshold
    is met. Always returns a stage (embryo's threshold is 0).
    """
    xp_total = max(0, int(xp_total or 0))
    for stage in reversed(STAGES):
        if xp_total >= stage.min_xp_total:
            return stage
    return STAGES[0]


def stage_for_index(index: int) -> Stage:
    """Return a stage by its ordinal, clamped into range."""
    index = max(0, min(len(STAGES) - 1, int(index)))
    return STAGE_BY_INDEX[index]


def next_stage(stage: Stage) -> Optional[Stage]:
    """Return the stage after this one, or None if already at the top."""
    return STAGE_BY_INDEX.get(stage.index + 1)


def xp_to_next_stage(xp_total: int) -> Optional[int]:
    """Lifetime XP still needed to reach the next stage, or None at the top."""
    cur = stage_for_xp(xp_total)
    nxt = next_stage(cur)
    if nxt is None:
        return None
    return max(0, nxt.min_xp_total - int(xp_total or 0))


def stage_progress_fraction(xp_total: int) -> float:
    """Progress through the *current* stage, 0.0–1.0 (1.0 at the final stage)."""
    cur = stage_for_xp(xp_total)
    nxt = next_stage(cur)
    if nxt is None:
        return 1.0
    span = max(1, nxt.min_xp_total - cur.min_xp_total)
    into = max(0, int(xp_total or 0) - cur.min_xp_total)
    return max(0.0, min(1.0, into / span))


# ── Capability queries ──────────────────────────────────────────────────────


def capabilities_for_xp(xp_total: int) -> frozenset:
    """All capabilities unlocked at a given lifetime-XP total."""
    return stage_for_xp(xp_total).capabilities


def has_capability(xp_total: int, capability: str) -> bool:
    """True if `capability` is unlocked at this lifetime-XP total."""
    return capability in stage_for_xp(xp_total).capabilities


def newly_unlocked(old_xp_total: int, new_xp_total: int) -> list:
    """Capabilities gained crossing from one XP total to another.

    Returned in canonical order. Empty if no stage boundary was crossed.
    """
    before = capabilities_for_xp(old_xp_total)
    after = capabilities_for_xp(new_xp_total)
    gained = after - before
    return [c for c in ALL_CAPABILITIES if c in gained]


def is_egg(stage: Stage) -> bool:
    """True while the being is still pre-emergence (an egg)."""
    return stage.index < HATCH_STAGE_INDEX


# ── Snapshot for UI / prompts ───────────────────────────────────────────────


def growth_snapshot(xp_total: int, level: int = 1) -> dict:
    """Return a UI- and prompt-friendly description of the current stage.

    Shape::

        {
          "stage": "juvenile",
          "stage_label": "Juvenile",
          "stage_index": 2,
          "stage_blurb": "...",
          "level": 7,
          "capabilities": [...],
          "next_stage": "adolescent",          # or None
          "xp_to_next_stage": 3500,            # or None
          "stage_fraction": 0.42,
          "utterance_chars": 200,
          "is_egg": False,
        }
    """
    stage = stage_for_xp(xp_total)
    nxt = next_stage(stage)
    return {
        "stage": stage.key,
        "stage_label": stage.label,
        "stage_index": stage.index,
        "stage_blurb": stage.blurb,
        "level": int(level),
        "capabilities": [c for c in ALL_CAPABILITIES if c in stage.capabilities],
        "next_stage": nxt.key if nxt else None,
        "next_stage_label": nxt.label if nxt else None,
        "xp_to_next_stage": xp_to_next_stage(xp_total),
        "stage_fraction": round(stage_progress_fraction(xp_total), 4),
        "utterance_chars": stage.utterance_chars,
        "retrieval_depth": stage.retrieval_depth,
        "skills": list(stage.skills),
        "is_egg": is_egg(stage),
    }
