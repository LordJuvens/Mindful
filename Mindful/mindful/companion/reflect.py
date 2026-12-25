"""
reflect.py — Quick reflect and deep sleep system.

Quick reflect:
  Runs MIND's reflection pipeline (5-10 minutes).
  Companion shows a consolidation animation.
  Resets the reflect counter and reduces fatigue.

Deep sleep:
  Full reflection + species scoring + hatch check.
  Duration: 20-40 minutes.
  On wake: companion references what it processed.
  Hatch reveal happens at wake if conditions are met.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import TYPE_CHECKING, Optional

import requests
from mindful.core.gpu import LLMDeferred, llm_post, wait_for_own_load

from mindful.core.alignment import get_alignment_preamble
from mindful.core.config import CONVERSATION_MODEL, FATIGUE_QUICK_REFLECT_REDUCTION, OLLAMA_BASE_URL

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


# ── Quick reflect ─────────────────────────────────────────────────────────────


def quick_reflect(
    mind_bridge: "MINDBridge",
    state: "CompanionState",
) -> str:
    """
    Run MIND's reflection pipeline (quick version).

    Duration: 5-10 minutes depending on memory count.
    Reduces fatigue by 10 after completion.

    Args:
        mind_bridge: Active MINDBridge instance.
        state: CompanionState instance.

    Returns:
        str: Human-readable summary of what was consolidated.
    """
    print("[reflect] Beginning quick reflect...")
    start = time.time()

    result = mind_bridge.quick_reflect()
    complete = mind_bridge.last_reflect_complete
    if complete:
        # Small relief only — quick reflect is consolidation, not full restoration
        state.reduce_fatigue(FATIGUE_QUICK_REFLECT_REDUCTION)
        state.increment_reflect_count()

    elapsed = int(time.time() - start)
    print(f"[reflect] Quick reflect {'complete' if complete else 'cut short'} after {elapsed}s.")
    return result


# ── Deep sleep ────────────────────────────────────────────────────────────────


def _pause() -> bool:
    """Before each step of a night that may use the model: a few seconds, so that
    a game that started meanwhile can be told from our own load. llm_post then
    refuses the step. False when it could not be told, for example because the
    owner keeps talking: the step has to do without the model, or wait for
    another night."""
    try:
        wait_for_own_load(lambda: False)
        return True
    except LLMDeferred as e:
        print(f"[sleep] Step without the model: {e}")
        return False


def begin_deep_sleep(
    mind_bridge: "MINDBridge",
    state: "CompanionState",
    event_queue: queue.Queue,
    self_model=None,
    autonomy=None,
    skill_manager=None,
) -> str:
    """
    Execute a full deep sleep sequence.

    Stages:
    1. MIND reflection (consolidation + quality review)
    2. Screen observation consolidation
    3. Species scoring + emergence check (if still an egg)
    4. Growth work (capability-gated): the being revises its own self-model,
       tunes its own behaviour, and may draft a self-improvement proposal
    5. Fatigue reset
    6. Log session
    7. Generate wake message

    This is a long-running operation (potentially 20-40 mins due to MIND
    reflection running through the local Ollama model). Run in a separate thread.

    Args:
        mind_bridge: Active MINDBridge instance.
        state: CompanionState instance.
        event_queue: Queue to push the emergence event to if emergence occurs.
        self_model: Optional SelfModel — enables sleep-time self-revision.
        autonomy: Optional AutonomyEngine — enables self-tuning + proposals.
        skill_manager: Optional SkillManager — for skill consolidation notes.

    Returns:
        str: Wake message for the companion to say on return.
    """
    print("[sleep] Beginning deep sleep...")

    # Stage 1: MIND deep reflection (belief extraction, contradiction detection, pattern mining)
    print("[sleep] Stage 1: MIND deep reflection...")
    try:
        mind_bridge.deep_reflect()
        print("[sleep] Reflection ended.")
    except Exception as e:
        print(f"[sleep] Reflection error (continuing): {e}")

    # Stage 2: Screen observation consolidation — count recent visual memories.
    # Filter by source='VISUAL_OBSERVATION' (new type introduced to separate
    # screen observations from conversation memories, which share SYSTEM_INFERRED).
    try:
        recent = mind_bridge.retrieve_recent(20)
        screen_obs = [
            m for m in recent
            if m.get("source") == "VISUAL_OBSERVATION"
        ]
        print(f"[sleep] {len(screen_obs)} screen observations in recent memory.")
    except Exception:
        screen_obs = []

    # Stage 3: Species scoring + emergence check
    hatch_happened = False
    wake_message = ""

    if not state.is_hatched:
        try:
            from mindful.core.species import score_hatch_profile
            from mindful.companion.hatch import ready_to_emerge, perform_emergence
            memories = mind_bridge.get_all_memories()
            scores = score_hatch_profile(memories)
            state.update_hatch_scores(scores)
            print(f"[sleep] Updated species scores: {scores}")

            # Emergence: driven by reaching the hatchling stage (+ min sessions).
            if ready_to_emerge(state) and _pause():
                print("[sleep] Emergence conditions met! Emerging...")
                hatch_happened = True
                try:
                    species_key, proposed_name = perform_emergence(mind_bridge, state)
                    # The being emerges awaiting a name, so its first words do
                    # not mention one. The name is settled in the emergence
                    # dialog (name it, or let the being keep its own idea).
                    wake_message = _emergence_first_words(species_key)
                    event_queue.put({
                        "type": "EMERGE",
                        "content": wake_message,
                        "species": species_key,
                        "proposed_name": proposed_name,
                        "awaiting_name": True,
                        "timestamp": _now(),
                        "reason": "emergence during deep sleep",
                    })
                except Exception as e:
                    print(f"[sleep] Emergence error: {e}")
                    wake_message = "...something is different. warmer."
        except Exception as e:
            print(f"[sleep] Species scoring error: {e}")

    # Stage 4: Growth work — the being shaping itself, capability-gated.
    # Each step is a no-op unless the relevant subsystem was injected AND the
    # being has reached the stage that unlocks it. All best-effort.
    _run_growth_work(state, mind_bridge, self_model, autonomy, skill_manager, event_queue)

    # Stage 4b: the body's night: temperament, lessons, a dream.
    try:
        from mindful.soma import being as _being
        body = _being.get()
        dream = body.sleep(dreaming=_pause()) if body is not None else ""
        if dream:
            print("[sleep] It dreamed.")         # never what: a printed text can't be erased
    except Exception as e:
        print(f"[sleep] body sleep error (continuing): {e}")

    # Stage 5: Full fatigue reset — deep sleep earns this. A night that was cut
    # short (a game started, the model was off) only helps a little.
    if mind_bridge.last_reflect_complete:
        state.set_fatigue(0)
        state.increment_reflect_count()
    else:
        state.reduce_fatigue(FATIGUE_QUICK_REFLECT_REDUCTION)

    # Stage 6: Session logging handled by CompanionState automatically

    # Stage 7: Generate wake message if no hatch
    if not hatch_happened:
        if mind_bridge.last_reflect_complete:
            wake_message = _generate_sleep_wake_message(
                mind_bridge, state, len(screen_obs), may_think=_pause()
            )
        else:
            wake_message = "I'm back. The reflection was interrupted, so I'll leave it for another time."

    print("[sleep] Deep sleep complete.")

    # Reset in-session conversation buffers so the new session starts clean.
    # Previous-session responses must not influence the dedup pool or context
    # management in the session that follows this wake.
    try:
        from mindful.companion.personality import clear_history
        clear_history()
        print("[sleep] Conversation history cleared for new session.")
    except Exception as e:
        print(f"[sleep] clear_history error (non-fatal): {e}")

    return wake_message


def _generate_sleep_wake_message(
    mind_bridge: "MINDBridge",
    state: "CompanionState",
    observation_count: int,
    may_think: bool = True,
) -> str:
    """
    Generate a wake-from-sleep message for a non-hatch wake.

    The companion references what it processed during sleep. With
    may_think=False it uses fixed words instead of the model.
    """
    state_data = state.get()
    name = state_data.get("name") or "companion"
    species = state_data.get("species") or "unhatched"
    is_hatched = bool(state_data.get("is_hatched", 0))

    from mindful.memory import corrections
    book = corrections.get()
    revision = book.settled_revision()
    try:
        recent = mind_bridge.retrieve_recent(5)
        snippets = [m.get("content", "")[:80] for m in recent[:3]]
        memory_context = " | ".join(snippets)
    except Exception:
        memory_context = ""

    if not is_hatched:
        prompt = (
            "You are an unhatched companion waking from a long sleep. "
            f"You processed {observation_count} screen observations and consolidated memories. "
            "Describe waking as if from a dream, uncertain but present. 2-3 sentences."
        )
    else:
        prompt = (
            f"You are {name}, a {species} companion, waking from deep sleep. "
            f"You processed {observation_count} screen observations and consolidated memories. "
            f"{'Recent memory fragments: ' + memory_context if memory_context else ''} "
            "Share a brief wake-from-sleep thought (2-3 sentences). "
            "Reference something you processed, feel refreshed and present."
        )

    try:
        if not may_think:
            raise LLMDeferred("not now")
        response = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={
                "model": CONVERSATION_MODEL,
                "system": get_alignment_preamble(),
                "prompt": prompt,
                "stream": False,
                "options": {
                    # Llama 3.1 recommended defaults
                    "temperature": 0.7,
                    "top_p": 0.9,
                    "top_k": 40,
                    "num_predict": 150,
                },
            },
            timeout=60,
        )
        response.raise_for_status()
        msg = response.json().get("response", "").strip()
        with book.unchanged_since(revision) as current:
            if msg and current:
                return msg
    except Exception as e:
        print(f"[sleep] Wake message error: {e}")

    return (
        "I'm back. That was good — like things settled into place."
        if is_hatched
        else "...I dreamed of shapes. Still here."
    )


# ── Hatch check (callable standalone) ────────────────────────────────────────


def check_hatch_during_sleep(
    mind_bridge: "MINDBridge",
    state: "CompanionState",
) -> bool:
    """
    Check if hatch conditions are met and perform hatch if so.

    Returns:
        bool: True if a hatch occurred.
    """
    if state.is_hatched:
        return False

    from mindful.core.species import check_hatch_ready
    memory_count = mind_bridge.count_memories()
    if not check_hatch_ready(state.session_count, memory_count, state.is_hatched):
        return False

    from mindful.companion.hatch import perform_hatch
    try:
        perform_hatch(mind_bridge, state)
        return True
    except Exception as e:
        print(f"[reflect] Hatch check error: {e}")
        return False


# ── Growth work during sleep ─────────────────────────────────────────────────


def _emergence_first_words(species_key: str) -> str:
    """Thin wrapper so begin_deep_sleep doesn't import hatch at module load."""
    try:
        from mindful.companion.hatch import generate_wake_message
        return generate_wake_message(species_key)
    except Exception:
        return "...warm. light. ...hello?"


def _run_growth_work(
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    self_model,
    autonomy,
    skill_manager,
    event_queue: queue.Queue,
) -> None:
    """The being shaping itself during deep sleep — every step capability-gated.

    Each block is a no-op unless its subsystem was injected and the being has
    grown into the stage that unlocks it. All best-effort: a failure in self-
    authorship must never break the sleep cycle. Successful changes are surfaced
    to the UI (and the user) because nothing about the being changing itself
    should be silent — that is the Transparency tenet in practice.
    """
    # Self-model revision (adolescent+).
    if self_model is not None and _pause():
        try:
            from mindful.companion.self_model import revise_during_sleep
            report = revise_during_sleep(self_model, state, mind_bridge)
            if report and report.get("applied"):
                event_queue.put({
                    "type": "SELF_REVISED",
                    "content": f"I reconsidered who I am ({', '.join(report['applied'])}).",
                    "applied": report["applied"],
                    "timestamp": _now(),
                })
        except Exception as e:
            print(f"[sleep] self-model revision error: {e}")

    # Self-tuning + proposal drafting (mature+).
    if autonomy is not None:
        try:
            changes = autonomy.self_tune(state)
            if changes:
                event_queue.put({
                    "type": "SELF_TUNED",
                    "content": "I adjusted my own rhythms a little.",
                    "changes": changes,
                    "timestamp": _now(),
                })
        except Exception as e:
            print(f"[sleep] self-tune error: {e}")
        try:
            from mindful.companion.autonomy import draft_proposals_during_sleep
            saved = draft_proposals_during_sleep(autonomy, state, mind_bridge) if _pause() else []
            if saved:
                event_queue.put({
                    "type": "PROPOSAL_DRAFTED",
                    "content": f"I wrote an idea for you to consider: {saved[0]['title']}.",
                    "proposals": [s["title"] for s in saved],
                    "timestamp": _now(),
                })
        except Exception as e:
            print(f"[sleep] proposal drafting error: {e}")


# ── Helpers ───────────────────────────────────────────────────────────────────


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
