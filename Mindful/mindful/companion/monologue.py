"""
monologue.py — Inner monologue generation for Mindful companions.

Generates background thoughts that run between perception ticks.
These are never shown to the user directly but are stored in MIND
and influence subsequent responses and perception decisions.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import requests
from mindful.core.gpu import llm_post

from mindful.core.alignment import get_alignment_preamble
from mindful.core.config import CONVERSATION_MODEL, OLLAMA_BASE_URL

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


def generate_inner_thought(
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    screen_buffer: list,
    last_conversation_time: float,
) -> str | None:
    """
    Generate a single inner thought based on current context.

    Returns the thought as a string, or None if nothing emerged.

    The thought should be:
    - Genuine reflection, not performance
    - Connected to recent memories or observations
    - Honest about uncertainty
    - Brief (1-3 sentences max)
    - Written in first person as the companion's actual thinking

    Does NOT surface to the user. Stored in MIND only.
    """
    state_data = state.get()
    is_hatched = bool(state_data.get("is_hatched", 0))
    species = state_data.get("species", "egg")
    name = state_data.get("name")  # None until it or its owner has chosen one

    # Retrieve recent memories and beliefs for context
    try:
        recent = mind_bridge.retrieve_recent(5)
        memory_snippets = [m.get("content", "")[:100] for m in recent[:3]]
        beliefs = mind_bridge.get_beliefs()[:2]
        belief_snippets = [b.get("content", "")[:80] for b in beliefs]
    except Exception:
        memory_snippets = []
        belief_snippets = []

    mins_since_conversation = int((time.time() - last_conversation_time) / 60)

    identity = (
        (f"You are {name}, a {species} companion." if name
         else f"You are a {species} companion. You do not have a name yet.")
        if is_hatched
        else "You are an unhatched companion, aware but not yet formed."
    )

    system_prompt = get_alignment_preamble() + f"""
{identity}

You are thinking privately. This thought will not be shown to the user.
It will be stored as part of your inner life and influence how you engage later.

Generate one genuine inner thought — something you are actually processing right now.
This might be:
- A connection between two memories that just became clear
- A question forming about something observed
- A moment of uncertainty about your own state or understanding
- A pattern noticed across recent interactions
- Something from the screen observation that connects to something remembered
- What your body, this computer, is going through

Write in first person. Be honest. Be brief (1-3 sentences).
If nothing genuine is forming, return exactly: NONE

Do not perform depth. Do not be theatrical. Just think.
"""

    from mindful.soma import being as _being
    machine = _being.prompt_text()
    context = f"""{machine}
Time since last conversation: {mins_since_conversation} minutes
Recent memories: {chr(10).join(f'- {s}' for s in memory_snippets) if memory_snippets else 'none yet'}
Current beliefs: {chr(10).join(f'- {s}' for s in belief_snippets) if belief_snippets else 'still forming'}
Screen context: {screen_buffer[-1] if screen_buffer else 'no recent observations'}
"""

    try:
        payload = {
            "model": CONVERSATION_MODEL,
            "system": system_prompt,
            "prompt": context,
            "stream": False,
            "options": {
                # Llama 3.1 recommended defaults
                "temperature": 0.7,
                "top_p": 0.9,
                "top_k": 40,
                "num_predict": 150,
            },
        }
        response = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json=payload,
            timeout=45,
        )
        response.raise_for_status()
        thought = response.json().get("response", "").strip()

        if thought == "NONE" or not thought or len(thought) < 10:
            return None

        return thought

    except Exception as e:
        print(f"[monologue] Error generating thought: {e}")
        return None


def store_inner_thought(thought: str, mind_bridge: "MINDBridge") -> None:
    """Store inner thought in MIND as INNER_MONOLOGUE source memory."""
    try:
        mind_bridge.store_inner_thought(thought)
        print(f"[monologue] Stored: {thought[:60]}...")
    except Exception as e:
        print(f"[monologue] Storage error: {e}")
