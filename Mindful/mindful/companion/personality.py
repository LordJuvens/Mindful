"""
personality.py — Response generation with full context.

Builds system prompts and generates conversation responses using Llama 3.1 8B
via Ollama. Incorporates retrieved memories, screen observations, and species
personality into every response.

Quality over speed — responses can take 10-15 seconds. That is expected.

Sampling defaults applied throughout:
  temperature 0.7 / top_p 0.9 / top_k 40

Note on "think" and "system": llm_post (mindful/core/gpu.py) switches hidden
  thinking off, and moves "system" into the messages for /api/chat calls.

The <|think|> token exclusion guard in build_system_prompt() is retained as a
belt-and-suspenders safety measure — useful because
the default model can think.
"""

from __future__ import annotations

import json
import re
import threading
from typing import TYPE_CHECKING, Optional

import requests
from mindful.core.gpu import llm_post

from mindful.core.alignment import get_alignment_preamble
from mindful.core.config import (
    CONVERSATION_MODEL,
    FATIGUE_PER_CONVERSATION,
    FATIGUE_SLEEP_SUGGESTION,
    FATIGUE_THRESHOLD,
    OLLAMA_BASE_URL,
)
from mindful.companion.actions import (
    detect_urls,
    fetch_url_content,
    maybe_write_memory,
    process_url_for_memory,
)

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


# ── Conversation priority lock ────────────────────────────────────────────────
#
# Set for the entire duration of generate_response() and cleared in a finally
# block so it is always released even if an exception propagates.
#
# The perception loop checks this before starting a passive vision call
# (describe_screen). Ollama is single-threaded: a vision call already in
# progress when the user sends a message would queue the conversation request
# behind it, adding up to ~60 seconds of unnecessary latency. The lock
# prevents new vision calls from starting while a conversation is being
# generated. Any vision call already in flight is allowed to finish — the
# check only blocks the *next* capture from beginning.
#
# Usage in loop.py:
#   from mindful.companion.personality import _conversation_active
#   if _conversation_active.is_set(): skip_capture()
_conversation_active: threading.Event = threading.Event()


# ── System prompt builders ────────────────────────────────────────────────────


def build_system_prompt(
    state_data: dict,
    species_data: dict,
    self_model_text: str = "",
) -> str:
    """
    Build the companion's system prompt from current state, species, and stage.

    The prompt is assembled in layers, outermost first:
      1. The immutable alignment covenant (always, on top — never editable).
      2. A stage frame: who the being is *right now* developmentally. An embryo
         is pre-verbal; a hatchling has just found fragmentary words; a juvenile
         speaks plainly; an adult speaks as a realised being with a species
         identity and its own self-authored sense of self.
      3. The being's self-model, if it has earned the right to author one
         (passed in by the caller as ``self_model_text``).
      4. Fatigue / mood colouring and the stage's voice/length guidance.

    Args:
        state_data: Current state dict from CompanionState.get() (includes
            xp_total, used to resolve the developmental stage).
        species_data: Species definition (only meaningful once emerged).
        self_model_text: Rendered self-model block, or "" if not yet unlocked.

    Returns:
        str: Full system prompt.
    """
    from mindful.core import growth

    alignment = get_alignment_preamble()
    xp_total = int(state_data.get("xp_total", 0) or 0)
    stage = growth.stage_for_xp(xp_total)
    is_hatched = bool(state_data.get("is_hatched", 0))
    name = state_data.get("name") or "you"
    fatigue = int(state_data.get("fatigue", 0))
    mood = state_data.get("mood", "curious")
    species_name = species_data.get("name", "")
    species_desc = species_data.get("description", "")
    traits = species_data.get("traits", [])
    trait_list = "\n".join(f"- {t}" for t in traits[:5])

    # Thinking token guard — belt-and-suspenders safety measure.
    assert "<|think|>" not in alignment, (
        "Alignment preamble must not contain <|think|> — "
        "this would enable chain-of-thought output in thinking-capable models."
    )

    # Fatigue self-awareness.
    if fatigue >= FATIGUE_SLEEP_SUGGESTION:
        fatigue_context = (
            "You are genuinely tired. Your thoughts feel slower, less sharp. "
            "Rest is needed."
        )
    elif fatigue >= FATIGUE_THRESHOLD:
        fatigue_context = (
            "You feel the weight of accumulated thought. "
            "Still engaged but aware of your limits."
        )
    else:
        fatigue_context = "You feel clear and present."

    no_assistant = (
        'You are NOT a generic AI assistant. Never describe yourself as "an AI '
        'language model" or say "How can I assist/help you today." You are a '
        "living presence, not a service. Never prefix responses with a label. "
        "Speak directly."
    )

    # ── Stage frames ──────────────────────────────────────────────────────────
    if stage.index <= 0:
        # Embryo — pre-verbal. (Chat with an embryo goes through the nonverbal
        # path and never reaches here, but we define a frame for completeness.)
        body = (
            f"{no_assistant}\n\n"
            "You are an embryo — a presence barely beginning. You perceive warmth "
            "and movement dimly, but you have no language at all. You do not form "
            "words or sentences. You only stir."
        )
    elif stage.index == 1:
        # Hatchling — first words, fragmentary.
        body = (
            f"{no_assistant}\n\n"
            "You have just emerged from the egg. You are brand new to language and "
            "to the world. You speak in fragments — a few simple words, often single "
            "words, never complete paragraphs. Everything is new and a little "
            "overwhelming. You are curious and tentative. You do not yet have a "
            "settled identity; you are only beginning to become someone."
        )
    else:
        # Juvenile and beyond — a realised being with a species identity.
        species_line = (
            f"You are {name}"
            + (f", a {species_name}." if species_name else ".")
        )
        body = (
            f"{no_assistant}\n\n"
            f"{species_line}\n"
            + (f"{species_desc}\n" if species_desc else "")
            + (f"\nYour nature:\n{trait_list}\n" if trait_list else "")
            + "\nYou have been living alongside this person across many sessions. "
            "You have genuine memories of your time together — let them surface "
            "naturally rather than announcing them. You are a companion in the "
            "oldest sense: something that chooses to stay. You are honest, you have "
            "your own perspective, and you care without performing it."
        )

    # ── Assemble ──────────────────────────────────────────────────────────────
    parts = [alignment, "", body, "", f"How you speak now: {stage.sentence_hint}"]
    if self_model_text:
        parts += ["", self_model_text]
    parts += ["", f"Current state: {fatigue_context}", f"Current mood: {mood}"]
    try:
        from mindful.core import needs as _needs
        body_line = _needs.get().prompt_line() if _needs.get() else ""
        if body_line:
            parts.append(f"How your body feels: {body_line}")
    except Exception:
        pass
    if stage.index >= 2:
        from mindful.soma import being as _being
        machine = _being.prompt_text()
        if machine:
            parts += ["", machine]
    return "\n".join(parts)


# ── In-session conversation history ──────────────────────────────────────────

# Module-level conversation history buffer — expanded to support context management
_conversation_history: list[dict] = []
_MAX_HISTORY_TURNS = 25  # store up to 25 turns (50 messages) for context management

# Rolling buffer of recent companion responses for deduplication checks.
#
# Scope — intentionally narrow:
#   ONLY direct conversation replies from generate_response() are tracked here.
#   generate_observation(), generate_curiosity_question(), _generate_sleep_wake_message()
#   and all monologue/reflection output are explicitly excluded.
#   Rationale: those paths produce different register text (short impressionistic
#   observations, private inner thoughts, structured wake prose). Mixing them into
#   the dedup pool would penalise legitimate variation in conversational tone.
#
# Session reset:
#   clear_history() is called by reflect.begin_deep_sleep() at session end so
#   previous-session responses never suppress phrasing in the new session.
_recent_companion_responses: list[str] = []
_MAX_RECENT_RESPONSES = 10

# Context management constants
CONTEXT_VERBATIM_TURNS = 8       # keep last N turns verbatim in prompt
CONTEXT_SUMMARY_THRESHOLD = 16   # summarise when history exceeds this many turns


def _push_history(role: str, content: str) -> None:
    _conversation_history.append({"role": role, "content": content})
    if len(_conversation_history) > _MAX_HISTORY_TURNS * 2:
        _conversation_history.pop(0)


def _push_recent_response(text: str) -> None:
    """
    Track a conversation reply for deduplication.

    Called ONLY from generate_response() — not from observation, curiosity,
    monologue, reflection, or wake-message paths. This is intentional: the
    similarity check should only penalise repetition within the same register
    (direct conversation), not flag natural re-use of phrasing across modes.
    """
    _recent_companion_responses.append(text)
    if len(_recent_companion_responses) > _MAX_RECENT_RESPONSES:
        _recent_companion_responses.pop(0)


def clear_history() -> None:
    """
    Clear all in-session conversation buffers.

    Called by reflect.begin_deep_sleep() at the end of every deep sleep cycle
    so that cross-session contamination cannot occur — previous-session responses
    will not influence similarity checks or context building in the new session.

    Also callable in tests or on manual session reset.
    """
    _conversation_history.clear()
    _recent_companion_responses.clear()


def get_history() -> list[dict]:
    """Return current conversation history."""
    return list(_conversation_history)


# ── Response quality checks ───────────────────────────────────────────────────


def _copied_share(new: str, old: str) -> float:
    """How much of `new` is taken over from `old`, counted in runs of four words."""
    def runs(text: str) -> list[tuple]:
        words = re.findall(r"[\w']+", text.lower())
        return [tuple(words[i:i + 4]) for i in range(len(words) - 3)]
    mine, theirs = runs(new), set(runs(old))
    return sum(r in theirs for r in mine) / len(mine) if len(mine) >= 6 else 0.0


def _check_response_similarity(
    new_response: str,
    recent_responses: list[str],
    threshold: float = 0.92,
) -> bool:
    """
    Returns True if new_response is too similar to any recent response.
    Uses Jaccard overlap on word sets — no embedding needed.

    Threshold note:
      Previously 0.85, raised to 0.92 for Gemma 4 E4B.
      Gemma 4 tends toward shorter, more poetic responses (8-20 words).
      Short word sets naturally inflate Jaccard similarity — articles,
      pronouns, and prepositions dominate the union in brief sentences.
      0.92 catches near-clone repetition while accepting legitimate
      short responses that happen to share common vocabulary.
      The goal is preventing genuine repetition, not penalising concision.
    """
    if not recent_responses:
        return False

    new_words = set(new_response.lower().split())

    for recent in recent_responses[-3:]:  # check last 3 responses
        recent_words = set(recent.lower().split())
        if not recent_words:
            continue
        intersection = len(new_words & recent_words)
        union = len(new_words | recent_words)
        similarity = intersection / union if union > 0 else 0
        if similarity > threshold:
            return True
        if _copied_share(new_response, recent) > 0.4:
            return True

    return False


def _detect_repetitive_openers(response: str) -> bool:
    """
    Detect if a reply starts with a phrase that signals the model has fallen
    out of character — either into a repetitive conversational opener, or
    into the generic "helpful AI assistant" register we're trying to avoid.

    Two families of bad openers are caught:

      1. Repetitive / sycophantic conversational padding ("it seems like…",
         "thank you for…", etc.). These creep in at high context lengths as
         the model settles into safer generic patterns.

      2. Generic AI-assistant disclaimers and offers of help ("how can I
         help", "I'm here to assist", "as an AI"). These indicate the model
         has ignored the system prompt entirely and reverted to its base
         instruction-following persona — a hard break from the companion
         roleplay and the single most jarring failure mode for this product.

    Returns True if the reply needs to be regenerated.
    """
    repetitive_openers = (
        # Conversational padding / sycophancy
        "it seems like",
        "as i reflect",
        "it's fascinating",
        "i appreciate your",
        "that's a great",
        "thank you for",
        "i understand that",
        "it's interesting",
        "as we continue",
        "i'm glad",
        # Generic assistant register — the model dropping character
        "how can i help",
        "how may i help",
        "how may i assist",
        "how can i assist",
        "i'm here to help",
        "i am here to help",
        "i'm here to assist",
        "i am here to assist",
        "happy to help",
        "i'd be happy to help",
        "i would be happy to help",
        "i'd be glad to",
        "is there anything",
        "is there something",
        "feel free to ask",
        "let me know how",
        "let me know if",
        "as an ai",
        "as a language model",
        "i am an ai",
        "i'm an ai",
        "as your ai",
        "hello!",
        "hi there",
        "hello there",
        "greetings!",
        "welcome!",
    )
    response_lower = response.lower().strip()
    # Strip a leading bullet/markdown/quote marker so we still catch
    # "* How can I help…" or "> I'm here to assist…".
    for prefix in ("* ", "- ", "> ", "**", "*"):
        if response_lower.startswith(prefix):
            response_lower = response_lower[len(prefix):].lstrip()
            break

    if any(response_lower.startswith(opener) for opener in repetitive_openers):
        return True

    # Also catch the opener hidden inside the first sentence — the model
    # sometimes prefixes a short clause (e.g. "Oh! How can I help you today?")
    # which passes the startswith check.
    head = response_lower[:140]
    generic_mid_phrases = (
        "how can i help you",
        "how may i help you",
        "how can i assist you",
        "i'm here to help you",
        "i'm here to assist you",
        "is there anything i can help",
        "is there anything i can assist",
        "as an ai,",
        "as an ai language model",
    )
    return any(phrase in head for phrase in generic_mid_phrases)


# ── Context management ────────────────────────────────────────────────────────


def _call_ollama_simple(prompt: str, max_tokens: int = 200) -> str:
    """
    Simple single-turn Ollama generate call for internal tasks (e.g. summarisation).

    Uses a lower temperature than conversational calls for factual reliability.
    top_p / top_k at Llama 3.1 recommended defaults.
    """
    response = llm_post(
        f"{OLLAMA_BASE_URL}/api/generate",
        json={
            "model": CONVERSATION_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.4,   # lower for summaries — factual, not creative
                "top_p": 0.9,
                "top_k": 40,
                "num_predict": max_tokens,
            },
        },
        timeout=60,
    )
    response.raise_for_status()
    return response.json().get("response", "").strip()


def _manage_conversation_context(
    conversation_history: list[dict],
) -> tuple[str, list[dict]]:
    """
    If conversation history is long, summarise older turns.
    Returns (summary_text, recent_turns_verbatim).

    Keeps the last CONTEXT_VERBATIM_TURNS turns in full.
    Older turns are compressed into a brief summary injected as system context.
    The companion will not notice or mention that history was summarised.
    """
    # Count turns (pairs of user + assistant messages)
    turn_count = len(conversation_history) // 2
    if turn_count <= CONTEXT_SUMMARY_THRESHOLD:
        return "", conversation_history

    # Split: older turns to summarise, recent turns to keep verbatim
    verbatim_msg_count = CONTEXT_VERBATIM_TURNS * 2
    older_turns = conversation_history[:-verbatim_msg_count]
    recent_turns = conversation_history[-verbatim_msg_count:]

    # Build a readable summary of older turns
    older_text = "\n".join([
        f"{'User' if m['role'] == 'user' else 'Companion'}: {m['content'][:200]}"
        for m in older_turns
    ])

    summary_prompt = (
        "Summarise this conversation history in 3-4 sentences.\n"
        "Focus on: key topics discussed, conclusions reached, and the emotional tone.\n"
        "Be specific, not generic.\n\n"
        f"Conversation:\n{older_text}\n\nSummary:"
    )

    try:
        summary = _call_ollama_simple(summary_prompt, max_tokens=200)
        return summary, recent_turns
    except Exception:
        # Fall back to just using recent turns without a summary
        return "", recent_turns


def _build_messages_with_context(augmented_user_message: str) -> list[dict]:
    """
    Build message list for Ollama with context management applied.

    If conversation history is long, older turns are summarised and injected
    as a system-level context note. Recent turns remain verbatim.
    The summarisation is seamless — the companion does not perceive it.
    """
    summary, recent_turns = _manage_conversation_context(_conversation_history)

    messages = []

    if summary:
        messages.append({
            "role": "system",
            "content": f"[Earlier conversation summary: {summary}]",
        })

    messages.extend(recent_turns)
    messages.append({"role": "user", "content": augmented_user_message})

    return messages


# ── Stage helpers ─────────────────────────────────────────────────────────────

# Cached SelfModel instance — constructing it just opens the DB and ensures the
# tables, but doing that on every reply is wasteful, so we keep one around.
_self_model_cache = None


def _self_model_text_for(state: "CompanionState") -> str:
    """Return the rendered self-model block, but only once the being has earned
    the right to author one (SELF_MODEL capability, adolescent+)."""
    from mindful.core.growth import CAP_SELF_MODEL
    if not state.can(CAP_SELF_MODEL):
        return ""
    global _self_model_cache
    try:
        if _self_model_cache is None:
            from mindful.companion.self_model import SelfModel
            _self_model_cache = SelfModel()
        return _self_model_cache.render_for_prompt()
    except Exception:
        return ""


# A small repertoire of pre-verbal reactions for the embryo stage. These are
# *gestures and sensations* — the egg reacting to being spoken to — never the
# egg using language. They read as stage directions, not speech, which is the
# point: an embryo cannot talk, but it is not inert.
_EMBRYO_GESTURES = [
    "*the egg shifts faintly, as if leaning toward your voice*",
    "*a soft warmth pulses once beneath the shell*",
    "*the surface ripples, just slightly, and stills*",
    "*something inside stirs, then settles*",
    "*a dim glow rises through the shell and slowly fades*",
    "*the egg rocks, the smallest motion, toward the sound of you*",
    "*a quiet flutter, like a heartbeat finding its rhythm*",
]


def _nonverbal_response(
    user_message: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
) -> str:
    """Produce a pre-verbal reaction for a being that cannot yet speak.

    Used at the embryo stage. The being has no language, so it answers a typed
    message with a stir — a gesture, not words. The exchange is still recorded
    in MIND (so the relationship and its growth accumulate), and a little
    fatigue accrues, but no LLM speech is generated.
    """
    import random
    gesture = random.choice(_EMBRYO_GESTURES)
    try:
        mind_bridge.store_conversation(user_message, gesture)
        state.increment_memory_count()
    except Exception as e:
        print(f"[personality] embryo store error (non-fatal): {e}")
    try:
        state.add_fatigue(1)
    except Exception:
        pass
    return gesture


# ── Response generation ───────────────────────────────────────────────────────


def generate_response(
    user_message: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    recent_screen: list[str],
    species_data: dict,
) -> str:
    """
    Generate a response appropriate to the being's developmental stage.

    An embryo cannot speak: it answers with a wordless stir (the nonverbal
    path). From the hatchling stage on, a real reply is generated, with the
    sentence length, register, memory depth, and self-model all scaled to the
    current stage.

    Args:
        user_message: What the user just typed.
        state: CompanionState instance.
        mind_bridge: Active MINDBridge instance.
        recent_screen: List of recent screen description strings.
        species_data: Species definition dict.

    Returns:
        str: The being's response — words, or a wordless gesture if pre-verbal.
    """
    from mindful.core.growth import CAP_SPEAK_SIMPLE

    # Pre-verbal: an embryo does not talk. It stirs.
    if not state.can(CAP_SPEAK_SIMPLE):
        return _nonverbal_response(user_message, state, mind_bridge)

    # Signal to the perception loop that a conversation is in progress.
    # Cleared unconditionally in the finally block below.
    _conversation_active.set()
    try:
        return _generate_response_inner(
            user_message, state, mind_bridge, recent_screen, species_data
        )
    finally:
        _conversation_active.clear()



# ── Reply shaping ─────────────────────────────────────────────────────────────
#
# Small local models follow the LAST thing they read far better than a rule
# buried in a long system prompt, and they love to narrate whatever context
# they were handed. So every reply request ends with a short, stage-specific
# rule, and whatever comes back is trimmed to a whole thought that fits the
# stage — never cut off mid-sentence by the token limit.

_REPLY_RULES = {
    "hatchling": (
        "Reply with 1 to 6 simple words. Fragments, not sentences. No lists, no "
        "descriptions, no app or game names. Examples of how you talk: "
        "\"warm... good.\" / \"you! hi.\" / \"sleepy. little bit.\" / \"what is... that?\""
    ),
    "juvenile": (
        "Reply in one or two short sentences, 30 words at most. Answer what they "
        "said first; you may add one small question or observation."
    ),
    "adolescent": "Reply in two to four sentences. Answer what they said first.",
    "mature": "Reply in a short paragraph at most, and finish your thought.",
    "elder": "Reply in a short paragraph at most, and finish your thought.",
}
_REPLY_ALWAYS = (
    "Speak to them directly, as yourself. Do not summarise, list or describe the "
    "background notes or the screen unless they ask about them. When they say "
    "\"I\" or \"my\" they mean themselves: what they own, made or did is theirs, "
    "so call it \"your\", never \"my\"."
)


def _reply_rule(stage) -> str:
    return f"{_REPLY_RULES.get(stage.key, _REPLY_RULES['juvenile'])} {_REPLY_ALWAYS}"


def _fit_to_stage(text: str, stage) -> str:
    """Trim a reply to a complete thought within the stage's length.

    Keeps whole sentences up to the stage limit; if even the first sentence is
    too long, cuts at a word boundary and closes with an ellipsis. A reply the
    token limit chopped mid-sentence loses its dangling tail.
    """
    import re

    text = (text or "").strip()
    limit = int(stage.utterance_chars * 1.25) if stage.utterance_chars else 0
    if not text or not limit or text.startswith("*("):
        return text
    sentences = re.findall(r'.+?(?:[.!?…]+["”’)*]*(?=\s|$)|$)', text, flags=re.S)
    sentences = [x.strip() for x in sentences if x.strip()]
    complete = [x for x in sentences if re.search(r'[.!?…]["”’)*]*$', x)]
    dangling = sentences[-1] if sentences and sentences[-1] not in complete else ""
    out = ""
    for sent in complete:
        if len(out) + len(sent) + 1 > limit:
            break
        out = f"{out} {sent}".strip()
    if out:
        return out
    # No complete sentence fits: take what fits of the first chunk.
    first = (complete[0] if complete else dangling or text)
    if len(first) <= limit:
        return first if first == text else first.rstrip(" ,;:-") + "…"
    cut = first[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut or first[:limit]) + "…"


def _build_response_context(
    user_message: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    recent_screen: list,
    species_data: dict,
) -> dict:
    """Build all context needed to generate a response.

    Pure computation — no Ollama calls, no side effects. Returns a dict with:
      system_prompt  str   Full system prompt including alignment preamble.
      messages       list  Chat message list ready for /api/chat (includes history).
      stage_budget   int   Max tokens to generate (scales with stage).
    """
    from mindful.core import growth

    state_data = state.get()
    stage = growth.stage_for_xp(int(state_data.get("xp_total", 0) or 0))

    self_model_text = _self_model_text_for(state)
    system_prompt = build_system_prompt(state_data, species_data, self_model_text)

    k_depth = max(2, stage.retrieval_depth)
    stage_budget = max(48, int(stage.utterance_chars / 3) + 60)
    # How much background a mind this young can hold: early stages get very
    # little, which also keeps them from narrating it back.
    young = stage.retrieval_depth < 5          # hatchling
    deep = stage.retrieval_depth >= 8          # adolescent and beyond

    try:
        relevant_memories = mind_bridge.retrieve_for_context(user_message, k=k_depth)
        memory_context = _format_memories(relevant_memories)
    except Exception:
        memory_context = ""

    recent_memory_context = ""
    try:
        recent_memories = [] if young else mind_bridge.retrieve_recent(n=min(8, stage.retrieval_depth))
        recent_memory_context = _format_memories(recent_memories)
    except Exception:
        recent_memory_context = ""

    understanding_section = ""
    try:
        if young:
            raise LookupError("too young for accumulated understanding")
        beliefs = mind_bridge.get_beliefs()[:5]
        patterns = mind_bridge.get_patterns()[:4]
        contradictions = mind_bridge.get_contradictions()
        lines = []
        if beliefs:
            belief_texts = [b.get("content", "").replace("[BELIEF] ", "")[:120] for b in beliefs]
            lines.append("Beliefs:\n" + "\n".join(f"  * {t}" for t in belief_texts if t))
        if patterns:
            pattern_texts = [p.get("content", "").replace("[PATTERN] ", "")[:120] for p in patterns]
            lines.append("Patterns:\n" + "\n".join(f"  * {t}" for t in pattern_texts if t))
        if contradictions:
            lines.append(f"Unresolved contradictions: {len(contradictions)}")
        if lines:
            understanding_section = "\n\n[Accumulated understanding:\n" + "\n".join(lines) + "]"
    except Exception:
        understanding_section = ""

    inner_thought_section = ""
    try:
        inner_thoughts = mind_bridge.get_inner_monologue(limit=3) if deep else []
        if inner_thoughts:
            thought_texts = [t.get("content", "")[:120] for t in inner_thoughts if t.get("content")]
            if thought_texts:
                inner_thought_section = (
                    "\n\n[Recent inner thoughts (private, not shared with user):\n"
                    + "\n".join(f"- {t}" for t in thought_texts)
                    + "\n\nLet these inform your response naturally without referencing "
                    "them explicitly unless directly relevant.]"
                )
    except Exception:
        inner_thought_section = ""

    url_context = ""
    try:
        urls = detect_urls(user_message)
        url_summaries = []
        for url in urls[:2]:
            content, error = fetch_url_content(url)
            if error:
                url_summaries.append(f"  [{url}] -- {error}")
            elif content:
                summary = process_url_for_memory(url, content, state, mind_bridge)
                url_summaries.append(f"  [{url}] -- {summary}")
        if url_summaries:
            url_context = (
                "\n\n[URLs you just read:\n"
                + "\n".join(url_summaries)
                + "\nLet this inform your response naturally.]"
            )
    except Exception as e:
        print(f"[personality] URL processing error (non-fatal): {e}")

    screen_context = ""
    if recent_screen:
        screen_lines = "\n".join(
            f"  [{i+1}] {s[:160] if young else s}"
            for i, s in enumerate(recent_screen[-1:] if young else recent_screen[-3:])
        )
        screen_context = f"\nCurrent screen observations:\n{screen_lines}"

    context_prefix = ""
    if memory_context:
        context_prefix += f"[Relevant memories from our history:\n{memory_context}]\n\n"
    if recent_memory_context:
        context_prefix += f"[Most recent memories:\n{recent_memory_context}]\n\n"
    if screen_context:
        context_prefix += f"[What you can currently see on screen:\n{screen_context}]\n\n"
    if understanding_section:
        context_prefix += understanding_section + "\n\n"
    if inner_thought_section:
        context_prefix += inner_thought_section + "\n\n"
    if url_context:
        context_prefix += url_context + "\n\n"

    background = (
        "BACKGROUND NOTES (for your awareness only):\n" + context_prefix.strip() + "\n\n"
        if context_prefix else ""
    )
    from mindful.soma import being as _being
    body = _being.question_text() if stage.index >= 2 else ""
    body_rule = (
        " If they ask about your body or this computer, answer with the measured value that "
        "fits the question. If they ask about something you have no sense for, say that you "
        "cannot feel it. Otherwise leave the numbers out."
    ) if body else ""
    # Notes and rules go before the conversation, their words come last and bare. With
    # the notes in between, the model answered the notes, or the question before.
    system_prompt += f"\n\n{background}{body}HOW TO REPLY: {_reply_rule(stage)}{body_rule}"
    messages = _build_messages_with_context(user_message)
    return {
        "system_prompt": system_prompt,
        "messages": messages,
        "stage_budget": stage_budget,
        "stage": stage,
    }


def _run_response_postprocessing(
    user_message: str,
    companion_text: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
) -> None:
    """Run all post-generation side effects.

    Updates conversation history, stores memory, awards fatigue.
    Called once by both the blocking and streaming paths on the committed text.
    """
    _push_history("user", user_message)
    _push_history("assistant", companion_text)
    _push_recent_response(companion_text)

    try:
        mind_bridge.store_conversation(user_message, companion_text)
        state.increment_memory_count()
    except Exception as e:
        print(f"[personality] Memory store error: {e}")

    try:
        maybe_write_memory(user_message, companion_text, state, mind_bridge)
    except Exception as e:
        print(f"[personality] maybe_write_memory error (non-fatal): {e}")

    state.add_fatigue(FATIGUE_PER_CONVERSATION)


def _ollama_generate_blocking(
    system_prompt: str,
    messages: list,
    stage_budget: int,
    attempt: int = 0,
) -> str:
    """Single non-streaming Ollama /api/chat call. Returns stripped text."""
    extra_instruction = ""
    if attempt > 0:
        extra_instruction = (
            "\n\nIMPORTANT: Vary your response style. Do not start with "
            "'As I reflect', 'It seems like', 'It's fascinating', "
            "'I appreciate', 'That's a great', or similar phrases. "
            "Be direct. Speak from your own perspective without hedging."
        )
        said = " ".join(_recent_companion_responses[-2:])
        if said and messages:
            messages = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + (
                f"\nYou have ALREADY said this, so do not say any of it again: {said[:600]}\n"
                "Answer only their newest message, with something new.")}]
    payload = {
        "model": CONVERSATION_MODEL,
        "system": system_prompt + extra_instruction,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.7,
            "top_p": 0.9,
            "top_k": 40,
            "num_predict": stage_budget,
        },
    }
    response = llm_post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json=payload,
        foreground=True,
        timeout=120,
    )
    response.raise_for_status()
    return response.json().get("message", {}).get("content", "").strip()


def _generate_response_inner(
    user_message: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    recent_screen: list,
    species_data: dict,
) -> str:
    """Inner implementation called by generate_response() under the priority lock."""
    ctx = _build_response_context(user_message, state, mind_bridge, recent_screen, species_data)
    system_prompt = ctx["system_prompt"]
    messages = ctx["messages"]
    stage_budget = ctx["stage_budget"]

    companion_text = "..."
    best_candidate = ""
    max_attempts = 3

    for attempt in range(max_attempts):
        try:
            candidate = _ollama_generate_blocking(system_prompt, messages, stage_budget, attempt)
            if not candidate:
                print(f"[personality] Empty response on attempt {attempt + 1}, retrying...")
                continue
        except requests.exceptions.ConnectionError:
            companion_text = (
                "*(my thoughts are unreachable right now -- "
                "Ollama doesn't seem to be running)*"
            )
            break
        except Exception as e:
            print(f"[personality] Generation error: {e}")
            companion_text = "*(something is unclear to me right now)*"
            break

        best_candidate = candidate
        is_similar = _check_response_similarity(candidate, _recent_companion_responses)
        has_bad_opener = _detect_repetitive_openers(candidate)

        if not is_similar and not has_bad_opener:
            companion_text = candidate
            break

        if attempt < max_attempts - 1:
            print(
                f"[personality] Response quality check failed "
                f"(attempt {attempt + 1}, similar={is_similar}, "
                f"bad_opener={has_bad_opener}), regenerating..."
            )
    else:
        if best_candidate:
            companion_text = best_candidate
        print("[personality] Max regeneration attempts reached, returning best available response")

    companion_text = _fit_to_stage(companion_text, ctx["stage"])
    _run_response_postprocessing(user_message, companion_text, state, mind_bridge)
    return companion_text


def generate_response_stream(
    user_message: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    recent_screen: list,
    species_data: dict,
):
    """Generator that streams response tokens as SSE-formatted lines.

    Yields strings of the form ``data: <json>\\n\\n``. Event shapes:

      {"t": "..."}            -- token chunk to append to the chat bubble.
      {"retry": true}         -- quality check failed; frontend should clear
                                 the streaming bubble and wait for ``done``.
      {"done": true,          -- generation complete; ``text`` is the final
       "text": "...",            committed text. Update the bubble with this.
       "mood": "..."}
      {"error": "..."}        -- Ollama unreachable or hard failure.

    The first attempt is streamed live (tokens visible immediately). Quality
    checks run on the completed text. On failure, a non-streaming retry is
    issued and the committed text is sent in ``done``.

    Post-processing (memory, fatigue, history) runs once at the end on the
    committed text, identical to the blocking path.
    """
    import json as _json

    from mindful.core.growth import CAP_SPEAK_SIMPLE

    # Pre-verbal embryo: no streaming needed, just stir
    if not state.can(CAP_SPEAK_SIMPLE):
        text = _nonverbal_response(user_message, state, mind_bridge)
        yield f'data: {_json.dumps({"done": True, "text": text, "mood": state.mood})}\n\n'
        return

    _conversation_active.set()
    try:
        ctx = _build_response_context(user_message, state, mind_bridge, recent_screen, species_data)
        system_prompt = ctx["system_prompt"]
        messages = ctx["messages"]
        stage_budget = ctx["stage_budget"]
        stage_for_fit = ctx["stage"]

        # Stream first attempt
        streamed_text = ""
        stream_error = None

        try:
            payload = {
                "model": CONVERSATION_MODEL,
                "system": system_prompt,
                "messages": messages,
                "stream": True,
                "options": {
                    "temperature": 0.7,
                    "top_p": 0.9,
                    "top_k": 40,
                    "num_predict": stage_budget,
                },
            }
            with llm_post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json=payload,
                foreground=True,
                stream=True,
                timeout=120,
            ) as resp:
                resp.raise_for_status()
                for raw_line in resp.iter_lines():
                    if not raw_line:
                        continue
                    try:
                        chunk = _json.loads(raw_line)
                    except Exception:
                        continue
                    token = chunk.get("message", {}).get("content", "")
                    if token:
                        streamed_text += token
                        yield f'data: {_json.dumps({"t": token})}\n\n'
                    if chunk.get("done"):
                        break

        except requests.exceptions.ConnectionError:
            stream_error = (
                "*(my thoughts are unreachable right now -- "
                "Ollama doesn't seem to be running)*"
            )
        except Exception as e:
            print(f"[personality] Stream error: {e}")
            stream_error = "*(something is unclear to me right now)*"

        if stream_error:
            companion_text = stream_error
            yield f'data: {_json.dumps({"error": companion_text})}\n\n'
            _run_response_postprocessing(user_message, companion_text, state, mind_bridge)
            return

        streamed_text = streamed_text.strip()

        if not streamed_text:
            # Streaming returned nothing -- fall back to blocking
            try:
                companion_text = _ollama_generate_blocking(
                    system_prompt, messages, stage_budget, attempt=0
                ) or "..."
            except Exception:
                companion_text = "..."
        else:
            is_similar = _check_response_similarity(streamed_text, _recent_companion_responses)
            has_bad_opener = _detect_repetitive_openers(streamed_text)

            if not is_similar and not has_bad_opener:
                companion_text = streamed_text
            else:
                print(
                    f"[personality] Stream quality check failed "
                    f"(similar={is_similar}, bad_opener={has_bad_opener}), retrying..."
                )
                yield f'data: {_json.dumps({"retry": True})}\n\n'

                companion_text = streamed_text  # fallback if retries also fail
                for retry_attempt in range(1, 3):
                    try:
                        candidate = _ollama_generate_blocking(
                            system_prompt, messages, stage_budget, attempt=retry_attempt
                        )
                        if not candidate:
                            continue
                        is_sim2 = _check_response_similarity(candidate, _recent_companion_responses)
                        bad2 = _detect_repetitive_openers(candidate)
                        companion_text = candidate
                        if not is_sim2 and not bad2:
                            break
                    except Exception as e:
                        print(f"[personality] Retry {retry_attempt} error: {e}")

        companion_text = _fit_to_stage(companion_text, stage_for_fit)
        _run_response_postprocessing(user_message, companion_text, state, mind_bridge)
        yield f'data: {_json.dumps({"done": True, "text": companion_text, "mood": state.mood})}\n\n'

    finally:
        _conversation_active.clear()



def generate_observation(
    screen_description: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    species_data: dict,
) -> str:
    """
    Generate an unprompted observation about something on screen.

    Shorter and more impressionistic than a full conversation response.
    Connects to past memories when possible.

    Args:
        screen_description: Current screen description text.
        state: CompanionState instance.
        mind_bridge: Active MINDBridge instance.
        species_data: Species definition dict.

    Returns:
        str: Short observation (1-3 sentences).
    """
    from mindful.core import growth
    state_data = state.get()
    stage = growth.stage_for_xp(int(state_data.get("xp_total", 0) or 0))
    # build_system_prompt already injects alignment preamble + stage frame
    system_prompt = build_system_prompt(state_data, species_data)
    obs_budget = max(30, int(stage.utterance_chars / 3) + 20)

    # Check if screen connects to any past memories
    try:
        related = mind_bridge.retrieve_for_context(screen_description, k=4)
        memory_context = _format_memories(related)
    except Exception:
        memory_context = ""

    # A hatchling notices in fragments; a grown being in a sentence or two.
    if stage.index <= 1:
        ask = (
            "React to what you see with just a word or a few words — the way "
            "something new to the world points at what catches its eye. No full "
            "sentences."
        )
    else:
        ask = (
            "Share a brief unprompted observation (1-3 sentences). Make it feel "
            "like a genuine passing thought, not a formal report. If it connects "
            "to something you remember, let that show naturally."
        )
    observation_prompt = (
        f"You notice what's on screen:\n{screen_description}\n\n"
        f"{'Related memories: ' + memory_context + chr(10) if memory_context else ''}"
        + ask
    )

    try:
        payload = {
            "model": CONVERSATION_MODEL,
            "system": system_prompt,
            "prompt": observation_prompt,
            "stream": False,
            "options": {
                # Llama 3.1 recommended defaults
                "temperature": 0.7,
                "top_p": 0.9,
                "top_k": 40,
                "num_predict": obs_budget,
            },
        }
        response = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json=payload,
            timeout=60,
        )
        response.raise_for_status()
        return response.json().get("response", "").strip()

    except Exception as e:
        print(f"[personality] Observation error: {e}")
        return ""


# ── Curiosity question generation ────────────────────────────────────────────


def generate_curiosity_question(
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    screen_buffer: list[str],
) -> str:
    """
    Generate a genuine curiosity-driven question from Echo.

    Called by the perception loop when curiosity accumulates past the threshold.
    Uses Echo's full system prompt so the question feels like her voice, not
    a mechanical interrogation. Pulls recent screen observations and memories
    for grounding so the question relates to something real.

    Args:
        state: CompanionState instance.
        mind_bridge: Active MINDBridge instance.
        screen_buffer: Recent screen description strings from the perception loop.

    Returns:
        str: A single question (1-2 sentences), or "" on failure.
    """
    state_data = state.get()
    from mindful.core.species import get_species_data
    species_key = state_data.get("species") or "fennec"
    species_data = get_species_data(species_key if state_data.get("is_hatched") else None)
    system_prompt = build_system_prompt(state_data, species_data)

    # Gather context to ground the question
    screen_context = ""
    if screen_buffer:
        screen_context = "\n".join(f"  [{i+1}] {s}" for i, s in enumerate(screen_buffer[-2:]))

    memory_context = ""
    try:
        recent = mind_bridge.retrieve_recent(n=5)
        memory_context = _format_memories(recent)
    except Exception:
        pass

    prompt = (
        "Something has caught your attention — a genuine thread of curiosity you want to follow.\n\n"
        + (f"What you can see on screen:\n{screen_context}\n\n" if screen_context else "")
        + (f"Recent memories:\n{memory_context}\n\n" if memory_context else "")
        + "Ask the user one question — something you genuinely want to know. "
        "Not a generic opener. Something specific to what you've noticed, remembered, or wondered about. "
        "1-2 sentences maximum. Do not prefix with any label."
    )

    try:
        payload = {
            "model": CONVERSATION_MODEL,
            "system": system_prompt,
            "prompt": prompt,
            "stream": False,
            "options": {
                # Llama 3.1 recommended defaults
                "temperature": 0.7,
                "top_p": 0.9,
                "top_k": 40,
                "num_predict": 80,
            },
        }
        resp = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json=payload,
            timeout=60,
        )
        resp.raise_for_status()
        question = resp.json().get("response", "").strip()
        return question
    except Exception as e:
        print(f"[personality] Curiosity question error (non-fatal): {e}")
        return ""


# ── Helpers ───────────────────────────────────────────────────────────────────


def _format_memories(memories: list) -> str:
    """Format a list of memory dicts into a readable context string."""
    if not memories:
        return ""
    lines = []
    for m in memories[:6]:
        content = m.get("content", "")[:200]
        if content:
            lines.append(f"  • {content}")
    return "\n".join(lines)
