"""
base.py — Skill abstraction and the context a skill receives when practising.

A Skill is a small, self-contained ability. The contract is intentionally tiny
so new skills are easy to add:

  • metadata: key, label, description, the stage skill-list it belongs to,
    whether it needs permission, and whether it acts on the world or is purely
    expressive (in-window).
  • can_practice(ctx): a cheap readiness check.
  • practice(ctx): perform ONE practice repetition and return a PracticeResult.

Skills never touch the database or award XP themselves — the SkillManager does
that around them. Skills also never bypass permission: anything that acts on
the user's machine must check ``ctx.permission_granted`` and refuse otherwise,
and ask ``ctx.still_allowed()`` right before it acts.
That keeps the safety story in one obvious place per skill.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class PracticeResult:
    """The outcome of one practice repetition.

    ok           whether the rep succeeded (counts toward proficiency)
    detail       short human-readable note (shown in logs / inner life)
    real         True if it actually acted on the world; False if it was
                 'practised in imagination' (simulation / no real surface)
    undo_token   optional opaque token the manager logs so the action can be
                 reversed later (e.g. an icon's original position)
    """

    ok: bool
    detail: str = ""
    real: bool = False
    undo_token: Optional[dict] = None


@dataclass
class PracticeContext:
    """Everything a skill might need to practise, passed in by the manager.

    Kept as a simple bag of optional services so skills degrade gracefully:
    a skill that wants to move the OS window checks ``window_move`` is present;
    one that wants to tell the frontend to animate calls ``emit``.
    """

    state: object                                   # CompanionState
    proficiency: float = 0.0                        # current skill proficiency 0–1
    permission_granted: bool = False                # for world-acting skills
    mind_bridge: object = None                      # MINDBridge | None
    emit: Optional[Callable[[dict], None]] = None   # push an SSE event
    window_move: Optional[Callable[[int, int], bool]] = None
    services: dict = field(default_factory=dict)    # misc extras
    may_act: Optional[Callable[[], bool]] = None    # asks again, see still_allowed

    def still_allowed(self) -> bool:
        """To be asked right before touching the user's machine. Since practice
        began, the permission may have been withdrawn or a game started."""
        return self.permission_granted and (self.may_act is None or self.may_act())

    def announce(self, event: dict) -> None:
        """Best-effort SSE emit — never raises into the skill."""
        if self.emit is None:
            return
        try:
            self.emit(event)
        except Exception:
            pass


class Skill:
    """Base class for all skills.

    Subclasses set the class-level metadata and implement ``practice``.
    """

    key: str = "skill"
    label: str = "Skill"
    description: str = ""
    # True if the skill acts on the user's machine (and so needs permission
    # before it may do anything real). Expressive in-window skills are False.
    needs_permission: bool = False
    # True if the skill is realised by the frontend (animation) rather than by
    # the backend acting directly. Informational, for the UI.
    interactive: bool = False

    def can_practice(self, ctx: PracticeContext) -> bool:  # noqa: D401
        """Cheap readiness check. Default: always ready."""
        return True

    def practice(self, ctx: PracticeContext) -> PracticeResult:
        """Perform one practice repetition. Must be overridden."""
        raise NotImplementedError

    # ── Optional reversal hook ────────────────────────────────────────────────
    def undo(self, token: dict, ctx: PracticeContext) -> bool:
        """Reverse a previously-logged real action. Default: nothing to undo."""
        return False
