"""
expressive.py — In-window skills the being can practise without touching anything.

These are the safe, joyful skills: moving its own body, looking around, leaving
a little doodle near itself. None of them act on the user's files, windows, or
desktop, so none need permission. They are realised by the frontend — the
backend emits a ``SKILL_PRACTICE`` event and the sprite engine animates it — but
the proficiency, gating, and XP all flow through the normal skill machinery, so
practising them genuinely makes the being more capable (and a higher-proficiency
wander is visibly springier than a clumsy first attempt).

These are the first things a hatchling and juvenile learn — a body learning it
has a body.
"""

from __future__ import annotations

import random

from mindful.skills.base import PracticeContext, PracticeResult, Skill


class WanderSkill(Skill):
    """Move its own little form around its strip of screen.

    The very first motor skill. A clumsy hatchling at low proficiency takes
    small, hesitant steps; a practised one moves with confidence and the odd
    happy dash. Realised entirely inside Mindful's own window — it never moves
    anything that belongs to the user.
    """

    key = "wander"
    label = "Wander"
    description = "Move its own form around its patch of screen."
    needs_permission = False
    interactive = True

    def practice(self, ctx: PracticeContext) -> PracticeResult:
        # Confidence scales with proficiency: clumsy hops early, smooth strolls
        # later, the occasional dash once it's good at it.
        dash = ctx.proficiency > 0.5 and random.random() < (0.2 + ctx.proficiency * 0.4)
        style = "dash" if dash else ("stroll" if ctx.proficiency > 0.25 else "toddle")
        ctx.announce({
            "type": "SKILL_PRACTICE",
            "skill": self.key,
            "style": style,
            "proficiency": round(ctx.proficiency, 3),
            "content": "",
        })
        return PracticeResult(ok=True, detail=f"wandered ({style})", real=False)


class GazeSkill(Skill):
    """Notice and follow the cursor — the being learning where the user's
    attention is. Expressive only: it turns to look, nothing more."""

    key = "gaze"
    label = "Gaze"
    description = "Turn to follow the cursor, learning where attention goes."
    needs_permission = False
    interactive = True

    def practice(self, ctx: PracticeContext) -> PracticeResult:
        ctx.announce({
            "type": "SKILL_PRACTICE",
            "skill": self.key,
            "proficiency": round(ctx.proficiency, 3),
            "content": "",
        })
        return PracticeResult(ok=True, detail="followed the cursor a moment", real=False)


class DoodleSkill(Skill):
    """Leave a tiny, fleeting doodle near itself — a first creative act.

    The shape it can manage grows with proficiency: a dot, then a line, then a
    little loop or star. Drawn inside its own window; it fades on its own."""

    key = "doodle"
    label = "Doodle"
    description = "Leave a small, fading doodle near itself — a first creative act."
    needs_permission = False
    interactive = True

    _SHAPES_BY_SKILL = [
        (0.0, ["dot"]),
        (0.25, ["dot", "line"]),
        (0.5, ["dot", "line", "loop"]),
        (0.75, ["line", "loop", "star", "spiral"]),
    ]

    def _shapes_for(self, proficiency: float) -> list:
        allowed = ["dot"]
        for threshold, shapes in self._SHAPES_BY_SKILL:
            if proficiency >= threshold:
                allowed = shapes
        return allowed

    def practice(self, ctx: PracticeContext) -> PracticeResult:
        shape = random.choice(self._shapes_for(ctx.proficiency))
        ctx.announce({
            "type": "SKILL_PRACTICE",
            "skill": self.key,
            "shape": shape,
            "proficiency": round(ctx.proficiency, 3),
            "content": "",
        })
        return PracticeResult(ok=True, detail=f"doodled a {shape}", real=False)
