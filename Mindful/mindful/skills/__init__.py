"""
mindful.skills — the being's learnable abilities to act in the world.

A skill is something the being can *do* and get *better at* with practice —
distinct from conversation or memory. Skills unlock developmentally (the
``practise_skills`` capability arrives at the hatchling stage, and each stage
makes more skills available), build proficiency through use, and — for anything
that touches the user's machine — require explicit permission.

Public surface:
    SkillManager      DB-backed registry + practice/permission engine
    PracticeContext   what a skill is handed when it practises
    build_registry()  constructs the catalogue of Skill instances
"""

from mindful.skills.base import PracticeContext, PracticeResult, Skill
from mindful.skills.registry import SkillManager, build_registry

__all__ = [
    "Skill",
    "PracticeContext",
    "PracticeResult",
    "SkillManager",
    "build_registry",
]
