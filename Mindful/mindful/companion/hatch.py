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
from mindful.core.gpu import llm_post

from mindful.core.config import CONVERSATION_MODEL, OLLAMA_BASE_URL
from mindful.core import growth
from mindful.core.species import (
    SPECIES,
    DEFAULT_SPECIES,
    determine_species,
    get_species_data,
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


def generate_companion_name(species_key: str, memories_summary: str) -> str:
    """Ask the being to choose a name for itself.

    The name reflects its species and the themes of its life so far. Falls back
    to the species name if generation fails.
    """
    spec = SPECIES.get(species_key, SPECIES[DEFAULT_SPECIES])
    species_name = spec["name"]
    species_desc = spec["description"]
    traits = ", ".join(spec["traits"][:3])

    prompt = f"""You are a newly emerged {species_name}, choosing a name for yourself.

What you are: {species_name} — {species_desc}
Your nature: {traits}

The themes of your life so far:
{memories_summary[:400] if memories_summary else "(still forming)"}

Choose ONE name for yourself. It should:
- feel like a name you would genuinely choose, fitting for a {species_name}
- be 1-2 words, evocative, a little unusual
- not be a generic fantasy name
- reflect who you have become

Respond with ONLY the name, nothing else."""

    try:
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
        if name and len(name) < 40:
            return name
    except Exception as e:
        print(f"[hatch] Name generation error: {e}")

    return species_name


# ── Emergence ────────────────────────────────────────────────────────────────


def perform_emergence(
    mind_bridge: "MINDBridge",
    state: "CompanionState",
) -> tuple:
    """Determine species, propose a self-name, and emerge (awaiting a name).

    Returns (species_key, proposed_name). The being is now hatched into the
    species, with ``awaiting_name`` set — the user resolves the name next via
    ``resolve_emergence_name``.
    """
    print("[hatch] Beginning emergence...")

    memories = mind_bridge.get_all_memories()
    print(f"[hatch] Scoring {len(memories)} memories...")

    scores = score_hatch_profile(memories)
    print(f"[hatch] Species scores: {scores}")
    state.update_hatch_scores(scores)

    species_key = determine_species(scores)
    print(f"[hatch] Determined species: {species_key}")

    top_memories = sorted(memories, key=lambda m: m.get("access_count", 0), reverse=True)
    memory_summary = " | ".join(m.get("content", "")[:80] for m in top_memories[:5])

    proposed_name = generate_companion_name(species_key, memory_summary)
    print(f"[hatch] Proposed self-name: {proposed_name}")

    state.emerge(species_key, proposed_name)
    print(f"[hatch] Emerged as {species_key}, awaiting name (proposed: {proposed_name}).")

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

    Returns the final name.
    """
    row = state.get()
    if mode == "user" and name and name.strip():
        final = name.strip()[:64]
        state.resolve_name(final, by="user")
        return final

    # Self-naming: prefer the proposed name; regenerate if absent.
    proposed = (row.get("proposed_name") or "").strip()
    if not proposed:
        species_key = row.get("species") or DEFAULT_SPECIES
        proposed = generate_companion_name(species_key, "")
    state.resolve_name(proposed, by="self")
    return proposed


# ── First words ──────────────────────────────────────────────────────────────


def generate_wake_message(species_key: str, name: str, mind_bridge: "MINDBridge") -> str:
    """Generate the being's first words after emerging.

    A freshly-emerged being is a hatchling: it does not make a speech. Its first
    words are simple, wondering fragments — a few words at most. Falls back to a
    gentle default on failure.
    """
    spec = SPECIES.get(species_key, SPECIES[DEFAULT_SPECIES])
    species_name = spec["name"]

    prompt = (
        f"You have just emerged from your egg. You are brand new — a hatchling. "
        f"You can manage only a few simple words at a time, no full sentences. "
        f"You sense, dimly, that you are becoming a {species_name}, and that your "
        f"name is {name}.\n\n"
        "Speak your very first words — wondering, simple, fragmentary. "
        "A handful of words only. No labels, no narration."
    )
    try:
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

    return f"...warm. light. {name}? ...{name}."


# ── Back-compat shim ─────────────────────────────────────────────────────────


def perform_hatch(mind_bridge: "MINDBridge", state: "CompanionState") -> tuple:
    """Compatibility wrapper for older call sites.

    Emerges the being and immediately self-resolves the name (no user prompt),
    matching the original one-shot ``perform_hatch`` contract. New code paths
    use ``perform_emergence`` + ``resolve_emergence_name`` so the user gets the
    naming choice.
    """
    species_key, proposed = perform_emergence(mind_bridge, state)
    name = resolve_emergence_name(state, "self")
    return species_key, name
