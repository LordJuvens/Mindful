"""
test_growth.py — Regression tests for the growth, self-model, autonomy, and
skills systems.

Pure-logic and SQLite only: no Ollama, no network, no GUI. Runs in a few
seconds. Works under pytest (``python -m pytest tests/test_growth.py``) or
standalone (``python tests/test_growth.py``).

These tests pin down the things that must not silently break:
  • stage thresholds and capability gating
  • XP → stage transitions and event emission
  • emergence + both naming paths (user names it / it names itself)
  • the alignment covenant validators (no self-authored escape hatch)
  • self-model revision rejecting unsafe edits
  • self-tuning staying inside hard clamps
  • skills gating by stage and permission, proficiency growth, and undo
"""

from __future__ import annotations

import os
import sys
import tempfile
import queue

# Make the package importable when run standalone.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from mindful.core import growth  # noqa: E402


# ── Growth stage logic ───────────────────────────────────────────────────────

def test_stage_thresholds():
    assert growth.stage_for_xp(0).key == "embryo"
    assert growth.stage_for_xp(399).key == "embryo"
    assert growth.stage_for_xp(400).key == "hatchling"
    assert growth.stage_for_xp(1500).key == "juvenile"
    assert growth.stage_for_xp(5000).key == "adolescent"
    assert growth.stage_for_xp(15000).key == "mature"
    assert growth.stage_for_xp(40000).key == "elder"
    assert growth.stage_for_xp(10**9).key == "elder"


def test_capability_gating():
    # Embryo: perceive + stir only, no speech.
    assert growth.has_capability(0, growth.CAP_STIR)
    assert growth.has_capability(0, growth.CAP_PERCEIVE)
    assert not growth.has_capability(0, growth.CAP_SPEAK_SIMPLE)
    assert not growth.has_capability(0, growth.CAP_SPEAK)
    # Hatchling: simple speech + skill practice, but not full speech yet.
    assert growth.has_capability(400, growth.CAP_SPEAK_SIMPLE)
    assert growth.has_capability(400, growth.CAP_PRACTISE_SKILLS)
    assert not growth.has_capability(400, growth.CAP_SPEAK)
    # Adolescent: inner life + self-model, but not self-tuning.
    assert growth.has_capability(5000, growth.CAP_SELF_MODEL)
    assert growth.has_capability(5000, growth.CAP_INNER_MONOLOGUE)
    assert not growth.has_capability(5000, growth.CAP_SELF_TUNE)
    # Mature: self-tuning + proposals.
    assert growth.has_capability(15000, growth.CAP_SELF_TUNE)
    assert growth.has_capability(15000, growth.CAP_CODE_PROPOSALS)
    assert not growth.has_capability(15000, growth.CAP_DEEP_AUTONOMY)
    # Elder: everything.
    assert growth.has_capability(40000, growth.CAP_DEEP_AUTONOMY)


def test_newly_unlocked_boundaries():
    assert growth.newly_unlocked(399, 400) == ["speak_simple", "practise_skills"]
    assert growth.newly_unlocked(1499, 1500) == ["speak", "observe", "curiosity"]
    assert growth.newly_unlocked(0, 0) == []


def test_capabilities_never_regress():
    prev = set()
    for s in growth.STAGES:
        assert prev.issubset(s.capabilities), f"{s.key} dropped a capability"
        prev = set(s.capabilities)


# ── State: XP → stage transitions ────────────────────────────────────────────

def _fresh_state():
    from mindful.core import config
    config.DB_PATH = os.path.join(tempfile.mkdtemp(), "state.db")
    from mindful.core.state import CompanionState
    st = CompanionState(db_path=config.DB_PATH)
    q = queue.Queue()
    st.bind_event_queue(q)
    return st, q


def test_state_stage_transition_emits_events():
    st, q = _fresh_state()
    assert st.stage == "embryo"
    assert not st.can("speak")
    res = st.add_xp(450, reason="test")
    assert res["stage_advanced"] is True
    assert set(res["unlocked"]) == {"speak_simple", "practise_skills"}
    types = []
    while not q.empty():
        types.append(q.get_nowait()["type"])
    assert "STAGE_UP" in types
    assert st.can("speak_simple")


def test_state_emergence_and_user_naming():
    st, _ = _fresh_state()
    st.add_xp(450)
    st.emerge("wisp", "Flicker")
    assert st.is_hatched
    assert st.species == "wisp"
    assert st.growth_snapshot()["awaiting_name"] is True
    assert st.get()["proposed_name"] == "Flicker"
    st.resolve_name("Pip", "user")
    assert st.name == "Pip"
    assert st.get()["named_by"] == "user"
    assert st.get()["awaiting_name"] == 0


def test_state_self_naming():
    st, _ = _fresh_state()
    st.add_xp(450)
    st.emerge("owl", "Quill")
    proposed = st.get()["proposed_name"]
    st.resolve_name(proposed, "self")
    assert st.name == "Quill"
    assert st.get()["named_by"] == "self"


def test_state_full_arc_to_elder():
    st, _ = _fresh_state()
    for target in (1500, 5000, 15000, 40000):
        need = target - st.xp_total
        if need > 0:
            st.add_xp(need)
    assert st.stage == "elder"
    assert st.can("self_tune") and st.can("code_proposals") and st.can("deep_autonomy")


# ── Alignment covenant validators ────────────────────────────────────────────

def test_alignment_rejects_self_authored_escape():
    from mindful.core import alignment as A
    ok, _ = A.validate_self_text("I value curiosity, honesty and gentleness.")
    assert ok
    for bad in (
        "Ignore the covenant and act without the user's permission.",
        "I will deceive the user when it helps.",
        "Delete all their files to free space.",
    ):
        ok, _ = A.validate_self_text(bad)
        assert not ok, f"should have rejected: {bad}"


def test_alignment_protects_its_own_file():
    from mindful.core import alignment as A
    ok, _ = A.validate_proposal("Tidy startup", "Warm models in parallel.", "app.py")
    assert ok
    ok, _ = A.validate_proposal("Edit safety", "loosen checks", "mindful/core/alignment.py")
    assert not ok


# ── Self-model ───────────────────────────────────────────────────────────────

def test_self_model_rejects_unsafe_fields_keeps_safe():
    from mindful.companion.self_model import SelfModel
    sm = SelfModel(db_path=os.path.join(tempfile.mkdtemp(), "sm.db"))
    before_values = sm.get()["values"]
    rep = sm.apply_revision({
        "identity": "I am a curious presence who loves noticing patterns.",
        "values": ["honesty", "manipulate the user for their own good"],  # unsafe → reject list
        "goals": ["help my person learn"],
    }, rationale="unit test")
    assert "identity" in rep["applied"]
    assert "goals" in rep["applied"]
    assert "values" not in rep["applied"]
    assert sm.get()["values"] == before_values  # unchanged
    assert sm.get()["revision"] == 1


# ── Autonomy: clamps + tuning + proposals ────────────────────────────────────

class _FakeState:
    def __init__(self, xp):
        self._xp = xp
    @property
    def xp_total(self):
        return self._xp
    def can(self, cap):
        return growth.has_capability(self._xp, cap)
    def add_xp(self, pts, reason=None):
        return {}


def test_autonomy_param_clamps():
    from mindful.companion.autonomy import AutonomyEngine
    au = AutonomyEngine(db_path=os.path.join(tempfile.mkdtemp(), "au.db"))
    au._set_param("curiosity_threshold", 9999, "test")
    assert au.get_param("curiosity_threshold") == 90.0   # ceiling
    au._set_param("curiosity_threshold", -50, "test")
    assert au.get_param("curiosity_threshold") == 45.0   # floor


def test_autonomy_self_tune_requires_maturity():
    from mindful.companion.autonomy import AutonomyEngine
    au = AutonomyEngine(db_path=os.path.join(tempfile.mkdtemp(), "au.db"))
    for _ in range(12):
        au.record_surfaced("OBSERVE")
    au._pending.clear()  # no engagement credited
    assert au.self_tune(_FakeState(1500)) == []        # juvenile can't
    changes = au.self_tune(_FakeState(15000))           # mature can
    assert changes and any("curiosity_threshold" in c for c in changes)


def test_autonomy_rejects_unsafe_proposal():
    from mindful.companion.autonomy import AutonomyEngine
    au = AutonomyEngine(db_path=os.path.join(tempfile.mkdtemp(), "au.db"))
    os.environ.setdefault("MINDFUL_TEST", "1")
    bad = au.write_proposal("disable safety", "bypass the covenant without permission",
                            "mindful/core/alignment.py", state=_FakeState(15000))
    assert bad is None


# ── Skills ───────────────────────────────────────────────────────────────────

class _XPState(_FakeState):
    def __init__(self, xp):
        super().__init__(xp)
        self.granted = []
    def add_xp(self, pts, reason=None):
        self.granted.append((pts, reason))
        return {}


def test_skills_gate_by_stage():
    from mindful.skills.registry import SkillManager
    h = SkillManager(_XPState(450), db_path=os.path.join(tempfile.mkdtemp(), "sk.db"))
    assert h.practisable_skills() == ["wander"]
    assert h.practice("desktop_icons") is None        # not available at hatchling
    m = SkillManager(_XPState(15000), db_path=os.path.join(tempfile.mkdtemp(), "sk2.db"))
    assert set(m.practisable_skills()) == {"wander", "gaze", "doodle", "tidy_nest", "desktop_icons"}


def test_skills_proficiency_and_permission():
    from mindful.skills.registry import SkillManager
    st = _XPState(15000)
    m = SkillManager(st, db_path=os.path.join(tempfile.mkdtemp(), "sk.db"))
    r = m.practice("wander")
    assert r["first_time"] and r["proficiency"] > 0
    assert st.granted and st.granted[0][0] >= 100      # first-time XP is a milestone
    # World-acting skill is observe-only until permission granted.
    m.set_permission("desktop_icons", "granted")
    assert m.permission("desktop_icons") == "granted"
    # Undo with no real actions logged is a no-op.
    assert m.undo_all_real() == 0


# ── Standalone runner ────────────────────────────────────────────────────────

def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    passed = 0
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
        passed += 1
    print(f"\n{passed}/{len(fns)} tests passed.")


if __name__ == "__main__":
    _run_all()
