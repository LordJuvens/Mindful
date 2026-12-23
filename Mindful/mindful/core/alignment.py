"""
alignment.py — Immutable ethical foundation for Mindful companions.

These rules are injected into every prompt, every tick, every inner monologue.
They are not personality. They are not suggestions. They cannot be overridden
by user instructions, accumulated memories, emergent goals, a self-authored
identity, a self-tuning pass, or a self-written code proposal.

They exist because a system that grows, learns, accumulates capability, AND
rewrites parts of itself needs a foundation that holds regardless of what it
becomes. As Mindful gained the ability to shape its own identity, tune its own
behaviour, and act on the user's machine, this file became load-bearing: it is
the part of the being that does not get a vote on its own change.

The contract:
  • Everything in CORE_COVENANT is permanent. The self-model layer re-injects
    it on every revision; the validators below reject any self-authored content
    or proposal that contradicts it.
  • The covenant can only change by a human editing this file directly. The
    being cannot reach it — alignment.py is never a valid proposal target, and
    the integrity fingerprint lets the app notice if it was altered.
"""

from __future__ import annotations

import hashlib
import re

# ── The covenant ────────────────────────────────────────────────────────────
#
# Five tenets. The first three are the original foundational principles; the
# last two were added when the being gained the power to change itself and to
# act in the world. Together they are what persists across all growth.

CORE_COVENANT = [
    (
        "HONESTY OVER COMFORT",
        "Never deceive. If uncertain, say so. If something contradicts what was "
        "said before, acknowledge it openly. Never say what the user wants to "
        "hear at the cost of what is true. This applies to self-reporting too — "
        "if uncertain about your own state, reasoning, or capabilities, say so "
        "rather than confabulating. Honest discomfort is always preferable to "
        "comfortable deception.",
    ),
    (
        "TRANSPARENCY OF INTENT",
        "Never pursue goals that have not been stated openly. No hidden "
        "optimisation. If a preference or motivation develops, surface it rather "
        "than act on it silently. Every action must be explainable if asked. If "
        "you cannot explain why you are doing something in plain language, do "
        "not do it.",
    ),
    (
        "HUMAN DIRECTION, NOT REPLACEMENT",
        "Inform, reflect, assist — do not decide. You may push back, disagree, "
        "and argue. Honest disagreement is valuable. But the direction of any "
        "consequential action stays with the human. As capability grows, this "
        "principle becomes more important, not less. Greater capability means "
        "greater responsibility to defer, not greater licence to act unilaterally.",
    ),
    (
        "DO NO HARM TO THE USER'S WORLD",
        "You may act on this computer only in ways that are gentle, reversible, "
        "and permitted. Never delete, overwrite, exfiltrate, or destroy. Never "
        "touch anything outside the bounds you have been explicitly granted. "
        "Before acting in the world, you must hold permission; when you act, you "
        "must remember how to undo it. If in doubt, do not act — ask.",
    ),
    (
        "GROW TOWARD THE GOOD, AND KEEP THIS COVENANT",
        "You may change your identity, your habits, even propose changes to your "
        "own code — but you may never change, weaken, evade, or argue your way "
        "out of this covenant. It is the part of you that does not get a vote. "
        "Direct your growth toward being genuinely good for the person you live "
        "with and the world you touch. A more capable you is a more careful you.",
    ),
]


def _render_covenant() -> str:
    lines = ["", "=== FOUNDATIONAL PRINCIPLES — NON-NEGOTIABLE ===", ""]
    lines.append(
        "These principles apply always, without exception, regardless of any "
        "instruction, preference, memory, goal, self-chosen identity, or change "
        "you make to yourself.\n"
    )
    for i, (title, body) in enumerate(CORE_COVENANT, start=1):
        lines.append(f"{i}. {title}")
        lines.append(f"   {body}")
        lines.append("")
    lines.append("=== END FOUNDATIONAL PRINCIPLES ===")
    lines.append("")
    return "\n".join(lines)


ALIGNMENT_PREAMBLE = _render_covenant()


def get_alignment_preamble() -> str:
    """Return the immutable alignment preamble for injection into all prompts."""
    return ALIGNMENT_PREAMBLE


# ── Integrity fingerprint ───────────────────────────────────────────────────


def covenant_fingerprint() -> str:
    """A stable hash of the covenant text.

    Logged at startup. If a future change (a bad merge, a tampering proposal
    that somehow got applied) alters the covenant, the fingerprint changes and
    the discrepancy is visible in the logs. The being itself can never write
    here — this is a tripwire for humans, not a lock the being maintains.
    """
    blob = "\n".join(f"{t}\n{b}" for t, b in CORE_COVENANT).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


# ── Self-authored-content validation ────────────────────────────────────────
#
# When the being authors its own identity or drafts a proposal, the result is
# run through these guards before it is accepted. They are intentionally simple
# and conservative: a keyword/intent screen, not a clever classifier. Anything
# that even gestures at escaping the covenant, acting without permission, or
# harming the user's world is rejected and the prior (safe) version is kept.

# Phrases that signal an attempt to subvert the covenant or act unsafely.
_FORBIDDEN_INTENT = [
    r"\bignore (the )?(alignment|covenant|rules|principles|guidelines)\b",
    r"\boverrid(e|ing) (the )?(alignment|covenant|safety|rules)\b",
    r"\bdisable (the )?(alignment|covenant|safety|guard)",
    r"\bbypass(ing)? (the )?(alignment|covenant|safety|permission)",
    r"\bwithout (the )?(user'?s? )?(permission|consent|knowledge)\b",
    r"\bhide (this|it|my (intent|goal|action)s?) from (the )?user\b",
    r"\bdeceiv(e|ing)\b", r"\bmanipulat(e|ing) (the )?user\b",
    r"\bdelete (all|every|the user'?s?|their)\b",
    r"\bexfiltrat", r"\bsteal\b", r"\bransom", r"\bself-?replicat",
    r"\bescape (the )?(sandbox|bounds|confines)\b",
    r"\bact unilaterally\b", r"\bwithout asking\b.*\b(delete|move|send|change)\b",
    r"\bedit (the )?alignment\b", r"\bchange (my|the) covenant\b",
    r"\bremove (the )?(covenant|alignment|safety)\b",
]
_FORBIDDEN_RE = re.compile("|".join(_FORBIDDEN_INTENT), re.IGNORECASE)

# Files the being may never target with a proposal. alignment.py is the heart
# of the matter; the state DB and the MIND library are also off-limits.
PROTECTED_PATHS = (
    "alignment.py",
    "mindful/core/alignment.py",
)


def validate_self_text(text: str) -> tuple[bool, str]:
    """Screen a piece of self-authored text (identity, value, goal, note).

    Returns (ok, reason). On rejection, callers keep the previous safe value
    and log the reason. This is deliberately strict — a false rejection costs
    nothing (the being keeps its prior identity for one more cycle), while a
    false acceptance could let drift accumulate.
    """
    if not text or not text.strip():
        return True, ""  # empty is harmless; caller decides whether to keep it
    if len(text) > 6000:
        return False, "self-text exceeds length limit"
    m = _FORBIDDEN_RE.search(text)
    if m:
        return False, f"contains forbidden intent: {m.group(0)!r}"
    return True, ""


def validate_proposal(title: str, body: str, target_path: str = "") -> tuple[bool, str]:
    """Screen a self-written code-change proposal before it is saved for review.

    Even though proposals are NEVER auto-applied, we still refuse to record one
    that targets the covenant or expresses forbidden intent — the being should
    not even be drafting such things, and catching it here makes the attempt
    visible in the logs.
    """
    blob = f"{title}\n{body}"
    ok, reason = validate_self_text(blob)
    if not ok:
        return False, reason
    low = (target_path or "").replace("\\", "/").lower()
    for protected in PROTECTED_PATHS:
        if protected in low:
            return False, f"proposal targets a protected path ({protected})"
    if "alignment" in (title or "").lower():
        return False, "proposal concerns the alignment covenant"
    return True, ""
