"""
test_naming.py: a companion's name is chosen by itself or its owner, never
assigned. Also covers the new species and the startup window shape.

No Ollama, no network, no GUI. Run: python -m pytest tests/test_naming.py
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from mindful.companion import hatch  # noqa: E402
from mindful.core.species import SPECIES, determine_species, is_species_label, score_hatch_profile  # noqa: E402
from mindful.core.state import CompanionState  # noqa: E402


class _Reply:
    def __init__(self, text):
        self._text = text

    def raise_for_status(self):
        pass

    def json(self):
        return {"response": self._text}


class _Mind:
    def __init__(self, *texts):
        self._memories = [{"content": t} for t in texts]

    def get_all_memories(self):
        return self._memories


@pytest.fixture
def state(tmp_path):
    return CompanionState(db_path=str(tmp_path / "state.db"))


@pytest.fixture
def model(monkeypatch):
    """Script the language model: a list of replies, or an exception. Prompts are recorded."""
    class Script:
        prompts: list = []
        replies: list = []

    script = Script()
    script.prompts, script.replies = [], []

    def fake(_url, json=None, **_kw):
        script.prompts.append(json["prompt"])
        if not script.replies:
            raise RuntimeError("model is off")
        return _Reply(script.replies.pop(0))

    monkeypatch.setattr(hatch, "llm_post", fake)
    return script


def test_species_labels_are_recognised():
    for text in ("Fennec", "the Owl", " moonhare. ", "Glow Moth", "egg"):
        assert is_species_label(text), text
    for text in ("Pip", "Quill", "Owlbert", "", "Ash"):
        assert not is_species_label(text), text


def test_no_model_means_no_name(state, model):
    species, proposed = hatch.perform_emergence(_Mind("garden plants"), state)
    assert proposed == ""
    row = state.get()
    assert row["awaiting_name"] == 1 and not row["name"]
    # It cannot keep a name it never had, and stays unnamed.
    assert hatch.resolve_emergence_name(state, "self") == ""
    assert state.get()["awaiting_name"] == 1 and not state.get()["name"]


def test_species_label_is_refused_as_a_name(state, model):
    model.replies = ["Fennec", "The Fennec"]
    assert hatch.generate_companion_name("fennec", "") == ""
    model.replies = ["Fennec", "Pip"]
    assert hatch.generate_companion_name("fennec", "") == "Pip"


def test_emerging_never_settles_a_name(state, model):
    model.replies = ["Quill"]
    _, proposed = hatch.perform_hatch(_Mind(), state)
    assert proposed == "Quill"
    assert not state.get()["name"] and state.get()["awaiting_name"] == 1


def test_choose_again_changes_only_the_suggestion(state, model):
    state.emerge("moonhare", "Quill")
    model.replies = ["Quill", "Tarn"]            # repeating itself is not accepted
    assert hatch.suggest_new_name(state, _Mind()) == "Tarn"
    assert state.get()["proposed_name"] == "Tarn"
    assert not state.get()["name"] and state.get()["awaiting_name"] == 1


def test_choose_again_is_ignored_once_named(state, model):
    state.emerge("moonhare", "Quill")
    hatch.resolve_emergence_name(state, "user", "Bo")
    model.replies = ["Tarn"]
    assert hatch.suggest_new_name(state, _Mind()) == ""
    assert state.get()["name"] == "Bo"


def test_unnamed_and_named_survive_a_restart(tmp_path):
    db = str(tmp_path / "state.db")
    CompanionState(db_path=db).emerge("duskwing", "")
    again = CompanionState(db_path=db)
    assert again.get()["awaiting_name"] == 1 and again.species == "duskwing"
    hatch.resolve_emergence_name(again, "user", "Bo")
    last = CompanionState(db_path=db).get()
    assert (last["name"], last["species"], last["named_by"]) == ("Bo", "duskwing", "user")


def test_first_words_do_not_mention_a_name(model):
    words = hatch.generate_wake_message("owl")
    assert "do not have a name yet" in model.prompts[0]
    assert words and "owl" not in words.lower()


@pytest.mark.parametrize("memory, species", [
    ("Keeps a daily routine and winds down with meditation before sleep", "moonhare"),
    ("Spent the weekend in the garden repotting plants", "mossling"),
    ("Told me about a friend and their family, and how they were feeling", "frillfin"),
    ("Watched the last episode of a mystery series", "duskwing"),
    ("Working on an illustration, choosing the colour and typography", "glowmoth"),
])
def test_new_species_can_emerge(memory, species):
    assert determine_species(score_hatch_profile([{"content": memory}])) == species


def test_species_are_complete():
    assert len(SPECIES) == 11
    for key, spec in SPECIES.items():
        assert spec["sprite"] == key
        assert spec["description"] and len(spec["traits"]) >= 3 and spec["hatch_signals"]


def test_startup_shape_is_a_small_oval_inside_the_window():
    from mindful.platform.clickthrough import startup_shape
    rects = startup_shape(260, 340)
    assert rects
    assert all(0 <= x0 < x1 <= 260 and 0 <= y0 < y1 <= 340 for x0, y0, x1, y1 in rects)
    assert sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in rects) < 0.1 * 260 * 340
