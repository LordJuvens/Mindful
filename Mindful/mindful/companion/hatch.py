"""
hatch.py — Emergence: the egg becoming a creature, and choosing a name.

Emergence happens when the being reaches the hatchling stage (see core/growth.py)
after a few separate sessions. At that moment three things occur:

  1. Its species is determined from who the user turned out to be — its
     accumulated memories are scored against each species' signals.

  2. It proposes a name for *itself* — a name it would choose, given who it has
     become.

  3. It emerges (state.emerge) into that species, flagged as *awaiting a name*.

The name is then settled by the user, who is offered a genuine choice: name the
being themselves, or let it keep the name it proposed. Neither is the default —
the frontend presents both. This honours the request that the user can "either
name it yourself when it hatches or give it the option to figure out a name for
itself."

Because a freshly-emerged being is a hatchling, its first words are not a grand
speech — they are simple, wondering fragments, the way anything brand new to
the world first speaks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import requests
from mindful.core.gpu import llm_post, wait_for_own_load

from mindful.core.config import CONVERSATION_MODEL, OLLAMA_BASE_URL
from mindful.core import growth
from mindful.memory import corrections
from mindful.core.species import (
    SPECIES,
    DEFAULT_SPECIES,
    determine_species,
    get_species_data,
    is_species_label,
    score_hatch_profile,
)

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


# ── Readiness ────────────────────────────────────────────────────────────────


def ready_to_emerge(state: "CompanionState") -> bool:
    """True if the being should emerge now.

    Conditions: it has not already emerged, it has grown into (at least) the
    hatchling stage, and it has lived across a minimum number of sessions so
    emergence spans real time rather than one marathon sitting.
    """
    if state.is_hatched:
        return False
    if state.stage_index < growth.HATCH_STAGE_INDEX:
        return False
    if state.session_count < growth.EMERGE_MIN_SESSIONS:
        return False
    return True


# ── Self-chosen name ─────────────────────────────────────────────────────────


_NAME_ATTEMPTS = 2


def generate_companion_name(species_key: str, memories_summary: str, avoid: str = "") -> str:
    """Ask the being to choose a name for itself.

    The name reflects its species and the themes of its life so far. Returns an
    empty string if it could not come up with one: its species is what it is,
    not who it is, so the species label is never used as a stand-in.

    ``avoid`` is an earlier suggestion that should not come back.
    """
    spec = SPECIES.get(species_key, SPECIES[DEFAULT_SPECIES])
    species_name = spec["name"]
    species_desc = spec["description"]
    traits = ", ".join(spec["traits"][:3])
    avoid_rule = f"- not be '{avoid}'; choose something different\n" if avoid else ""

    prompt = f"""You are a newly emerged {species_name}, choosing a name for yourself.

What you are: {species_name} — {species_desc}
Your nature: {traits}

The themes of your life so far:
{memories_summary[:400] if memories_summary else "(still forming)"}

Choose ONE name for yourself. It should:
- feel like a name you would genuinely choose, fitting for a {species_name}
- be 1-2 words, evocative, a little unusual
- not be a generic fantasy name
- not be "{species_name}" or any other kind of creature: that is what you are, not who you are
- reflect who you have become
{avoid_rule}
Respond with ONLY the name, nothing else."""

    for attempt in range(_NAME_ATTEMPTS):
        try:
            if attempt:                     # a game may have started during the first one
                wait_for_own_load(lambda: False)
            response = llm_post(
                f"{OLLAMA_BASE_URL}/api/generate",
                json={
                    "model": CONVERSATION_MODEL,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.8, "top_p": 0.9, "top_k": 40, "num_predict": 16},
                },
                timeout=60,
            )
            response.raise_for_status()
            name = response.json().get("response", "").strip()
            name = name.split("\n")[0].strip(" \"'.,-")
        except Exception as e:
            print(f"[hatch] Name generation error: {e}")
            break
        if (
            name and len(name) < 40
            and not is_species_label(name)
            and name.lower() != avoid.strip().lower()
        ):
            return name

    return ""


# ── Emergence ────────────────────────────────────────────────────────────────


def _memory_summary(memories: list) -> str:
    top = sorted(memories, key=lambda m: m.get("access_count", 0), reverse=True)
    return " | ".join(m.get("content", "")[:80] for m in top[:5])


def suggest_new_name(state: "CompanionState", mind_bridge: "Optional[MINDBridge]" = None) -> str:
    """Let an unnamed being think of another name. Returns "" if it cannot.

    Only the suggestion changes. The being stays unnamed until it or its owner
    settles the question through ``resolve_emergence_name``.
    """
    row = state.get()
    if not row.get("awaiting_name"):
        return ""
    summary = ""
    book = corrections.get()
    revision = book.settled_revision()
    if mind_bridge is not None:
        try:
            summary = _memory_summary(mind_bridge.get_all_memories())
        except Exception as e:
            print(f"[hatch] Could not read memories for naming: {e}")
    name = generate_companion_name(
        row.get("species") or DEFAULT_SPECIES, summary, avoid=row.get("proposed_name") or ""
    )
    # The owner may have named it, or corrected a memory, while it was thinking.
    with book.unchanged_since(revision) as current:
        if name and current and state.get().get("awaiting_name"):
            state.begin_naming(name)
            return name
    return ""


def perform_emergence(
    mind_bridge: "MINDBridge",
    state: "CompanionState",
) -> tuple:
    """Determine species, propose a self-name, and emerge (awaiting a name).

    Returns (species_key, proposed_name); the name is "" if the being could not
    think of one. The being is now hatched into the species, with ``awaiting_name`` set — the user resolves the name next via
    ``resolve_emergence_name``.
    """
    print("[hatch] Beginning emergence...")

    book = corrections.get()
    revision = book.settled_revision()
    memories = mind_bridge.get_all_memories()
    print(f"[hatch] Scoring {len(memories)} memories...")

    scores = score_hatch_profile(memories)
    print(f"[hatch] Species scores: {scores}")
    state.update_hatch_scores(scores)

    species_key = determine_species(scores)
    print(f"[hatch] Determined species: {species_key}")

    proposed_name = generate_companion_name(species_key, _memory_summary(memories))

    # A name inspired by a memory that was corrected meanwhile is not proposed;
    # the owner can ask for another one.
    with book.unchanged_since(revision) as current:
        proposed_name = proposed_name if current else ""
        state.emerge(species_key, proposed_name)
    print(f"[hatch] Emerged as {species_key}, awaiting name (proposed: {proposed_name or 'nothing yet'}).")

    return species_key, proposed_name


def resolve_emergence_name(
    state: "CompanionState",
    mode: str,
    name: Optional[str] = None,
) -> str:
    """Settle the being's name after emergence.

    mode == 'user'  → use the user-supplied ``name``.
    mode == 'self'  → keep the name the being proposed for itself (or, if none
                      was stored, generate a fresh one now).

    Returns the final name, or "" if none could be settled. The being then stays
    unnamed and keeps waiting.
    """
    row = state.get()
    if mode == "user" and name and name.strip():
        final = name.strip()[:64]
        state.resolve_name(final, by="user")
        return final

    # Self-naming: prefer the proposed name; regenerate if absent.
    proposed = (row.get("proposed_name") or "").strip()
    if not proposed or is_species_label(proposed):
        species_key = row.get("species") or DEFAULT_SPECIES
        proposed = generate_companion_name(species_key, "")
    if not proposed:
        return ""
    state.resolve_name(proposed, by="self")
    return proposed


# ── First words ──────────────────────────────────────────────────────────────


def generate_wake_message(species_key: str) -> str:
    """Generate the being's first words after emerging.

    It has no name yet at this point, so its first words must not claim one.
    A freshly-emerged being is a hatchling: it does not make a speech. Its first
    words are simple, wondering fragments — a few words at most. Falls back to a
    gentle default on failure.
    """
    spec = SPECIES.get(species_key, SPECIES[DEFAULT_SPECIES])
    species_name = spec["name"]

    prompt = (
        f"You have just emerged from your egg. You are brand new — a hatchling. "
        f"You can manage only a few simple words at a time, no full sentences. "
        f"You sense, dimly, that you are becoming a {species_name}. "
        f"You do not have a name yet.\n\n"
        "Speak your very first words — wondering, simple, fragmentary. "
        "A handful of words only. Do not give yourself a name. No labels, no narration."
    )
    try:
        wait_for_own_load(lambda: False)    # comes right after choosing a name; see there
        response = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={
                "model": CONVERSATION_MODEL,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": 0.8, "top_p": 0.9, "top_k": 40, "num_predict": 40},
            },
            timeout=60,
        )
        response.raise_for_status()
        msg = response.json().get("response", "").strip()
        if msg:
            return msg
    except Exception as e:
        print(f"[hatch] Wake message error: {e}")

    return "...warm. light. ...hello?"


# ── Back-compat shim ─────────────────────────────────────────────────────────


def perform_hatch(mind_bridge: "MINDBridge", state: "CompanionState") -> tuple:
    """Compatibility wrapper for older call sites.

    Used to settle the name on the spot. It now leaves the being awaiting a
    name, like every other path, so the owner always gets the choice: the
    frontend opens the naming dialog when it sees ``awaiting_name``.

    Returns (species_key, proposed_name).
    """
    return perform_emergence(mind_bridge, state)
