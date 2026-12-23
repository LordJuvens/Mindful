"""
test_focus_inference.py — Tests for mind.memory.focus_inference and
                           related identity.py changes (unittest version)
"""
import os, sys, tempfile, unittest
from unittest.mock import MagicMock, patch

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs()
setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.core.identity import add_focus, get_focus_entries, seed_identity
from mind.memory.focus_inference import (
    _get_existing_focus_texts,
    _get_recent_memories,
    apply_focus_inference,
    infer_focus_candidates,
)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _insert_mem(db_path, content, mem_type="SEMANTIC", source="USER_STATED"):
    conn = get_connection(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO memories (type, source, content, created_at, last_accessed, status) "
            "VALUES (?, ?, ?, '2024-01-01', '2024-01-01', 'ACTIVE')",
            (mem_type, source, content),
        )
        return cursor.lastrowid


def _mock_resp(text):
    m = MagicMock()
    m.content = [MagicMock(text=text)]
    return m


# ── Tests: get_recent_memories ────────────────────────────────────────────────


class TestGetRecentMemories(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_empty_db_returns_empty(self):
        result = _get_recent_memories(self.db, 50)
        self.assertEqual(result, [])

    def test_excludes_identity(self):
        seed_identity(self.db)
        _insert_mem(self.db, "A regular memory about Python skills.")
        result = _get_recent_memories(self.db, 50)
        for m in result:
            self.assertNotEqual(m["type"], "IDENTITY")

    def test_excludes_archived(self):
        conn = get_connection(self.db)
        with conn:
            conn.execute(
                "INSERT INTO memories (type, source, content, status, created_at, last_accessed) "
                "VALUES ('SEMANTIC','USER_STATED','Archived content','ARCHIVED','2024-01-01','2024-01-01')"
            )
        result = _get_recent_memories(self.db, 50)
        self.assertEqual(result, [])

    def test_respects_n_limit(self):
        for i in range(10):
            _insert_mem(self.db, f"Memory number {i} about various topics.")
        result = _get_recent_memories(self.db, 3)
        self.assertLessEqual(len(result), 3)

    def test_returns_dicts(self):
        _insert_mem(self.db, "The user is building a memory framework.")
        result = _get_recent_memories(self.db, 50)
        self.assertIsInstance(result[0], dict)
        self.assertIn("content", result[0])


# ── Tests: get_existing_focus_texts ───────────────────────────────────────────


class TestGetExistingFocusTexts(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_empty_returns_empty_set(self):
        result = _get_existing_focus_texts(self.db)
        self.assertIsInstance(result, set)
        self.assertEqual(len(result), 0)

    def test_returns_lowercase(self):
        add_focus(self.db, "Building MIND Framework")
        result = _get_existing_focus_texts(self.db)
        self.assertIn("building mind framework", result)

    def test_excludes_core_identity(self):
        seed_identity(self.db)  # seeds CORE (USER_STATED) entries
        result = _get_existing_focus_texts(self.db)
        # CORE entries should not appear (they are USER_STATED, not DOC_EXTRACTED)
        self.assertEqual(len(result), 0)


# ── Tests: add_focus duplicate guard ──────────────────────────────────────────


class TestAddFocusDuplicateGuard(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_exact_duplicate_returns_existing_id(self):
        id1 = add_focus(self.db, "Building a memory system")
        id2 = add_focus(self.db, "Building a memory system")
        self.assertEqual(id1, id2)

    def test_case_insensitive_duplicate(self):
        id1 = add_focus(self.db, "building a memory system")
        id2 = add_focus(self.db, "BUILDING A MEMORY SYSTEM")
        self.assertEqual(id1, id2)

    def test_whitespace_stripped_duplicate(self):
        id1 = add_focus(self.db, "  memory system  ")
        id2 = add_focus(self.db, "memory system")
        self.assertEqual(id1, id2)

    def test_different_content_creates_new(self):
        id1 = add_focus(self.db, "Building a memory system")
        id2 = add_focus(self.db, "Learning machine learning")
        self.assertNotEqual(id1, id2)


# ── Tests: get_focus_entries ──────────────────────────────────────────────────


class TestGetFocusEntries(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_empty_returns_empty_list(self):
        result = get_focus_entries(self.db)
        self.assertEqual(result, [])

    def test_returns_added_focus(self):
        add_focus(self.db, "Working on Python projects")
        result = get_focus_entries(self.db)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["content"], "Working on Python projects")

    def test_excludes_core(self):
        seed_identity(self.db)  # seeds CORE entries
        result = get_focus_entries(self.db)
        self.assertEqual(result, [])

    def test_multiple_entries_returned(self):
        add_focus(self.db, "Focus A")
        add_focus(self.db, "Focus B")
        result = get_focus_entries(self.db)
        self.assertEqual(len(result), 2)


# ── Tests: infer_focus_candidates ─────────────────────────────────────────────


class TestInferFocusCandidates(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_empty_db_returns_empty(self):
        result = infer_focus_candidates(self.db)
        self.assertEqual(result, [])

    @patch(
        "mind.memory.focus_inference.call_reflection_model",
        return_value=(
            "FOCUS: Building AI memory systems | SUPPORT: 1, 2, 3\n"
            "FOCUS: Python backend development | SUPPORT: 2, 3, 4"
        ),
    )
    def test_returns_list_of_dicts(self, mock_call):
        for i in range(5):
            _insert_mem(self.db, f"Memory {i} about Python and AI systems development.")
        result = infer_focus_candidates(self.db)
        self.assertIsInstance(result, list)
        for cand in result:
            self.assertIn("text", cand)
            self.assertIn("score", cand)
            self.assertIn("support_count", cand)
            self.assertIn("source_ids", cand)

    @patch(
        "mind.memory.focus_inference.call_reflection_model",
        side_effect=RuntimeError("model down"),
    )
    def test_api_error_returns_empty(self, mock_call):
        _insert_mem(self.db, "Memory about machine learning research.")
        result = infer_focus_candidates(self.db)
        self.assertEqual(result, [])

    @patch(
        "mind.memory.focus_inference.call_reflection_model",
        return_value="FOCUS: Single mention topic | SUPPORT: 1",
    )
    def test_low_support_candidates_excluded(self, mock_call):
        # SUPPORT has only 1 memory → below _MIN_SUPPORT=2 → excluded
        _insert_mem(self.db, "Just one memory about some topic.")
        result = infer_focus_candidates(self.db)
        self.assertEqual(result, [])

    @patch(
        "mind.memory.focus_inference.call_reflection_model",
        return_value="FOCUS: Already exists | SUPPORT: 1, 2",
    )
    def test_existing_focus_excluded(self, mock_call):
        add_focus(self.db, "Already exists")
        for i in range(3):
            _insert_mem(self.db, f"Memory {i} about existing topic.")
        result = infer_focus_candidates(self.db)
        # Already-existing focus should be excluded
        texts = [c["text"].lower() for c in result]
        self.assertNotIn("already exists", texts)

    @patch(
        "mind.memory.focus_inference.call_reflection_model",
        return_value=(
            "FOCUS: Low support topic | SUPPORT: 1, 2\n"
            "FOCUS: High support topic | SUPPORT: 1, 2, 3, 4"
        ),
    )
    def test_sorted_by_support_count(self, mock_call):
        for i in range(5):
            _insert_mem(self.db, f"Memory {i} about various AI and Python topics.")
        result = infer_focus_candidates(self.db)
        if len(result) >= 2:
            self.assertGreaterEqual(result[0]["support_count"], result[1]["support_count"])


# ── Tests: apply_focus_inference ──────────────────────────────────────────────


class TestApplyFocusInference(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_no_candidates_returns_empty(self):
        result = apply_focus_inference(self.db, candidates=[])
        self.assertEqual(result, [])

    @patch("builtins.input", return_value="y")
    def test_accepted_candidate_added(self, mock_input):
        candidates = [
            {"text": "Building AI memory systems", "score": 0.1, "support_count": 3, "source_ids": [1, 2, 3]}
        ]
        result = apply_focus_inference(self.db, candidates=candidates)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0], "Building AI memory systems")
        # Verify it was actually added to the DB
        entries = get_focus_entries(self.db)
        texts = [e["content"] for e in entries]
        self.assertIn("Building AI memory systems", texts)

    @patch("builtins.input", return_value="n")
    def test_rejected_candidate_not_added(self, mock_input):
        candidates = [
            {"text": "A rejected focus topic", "score": 0.1, "support_count": 2, "source_ids": [1, 2]}
        ]
        result = apply_focus_inference(self.db, candidates=candidates)
        self.assertEqual(result, [])

    @patch("builtins.input", side_effect=EOFError)
    def test_eof_breaks_gracefully(self, mock_input):
        candidates = [
            {"text": "Some focus topic here", "score": 0.1, "support_count": 2, "source_ids": [1, 2]}
        ]
        # Should not raise
        result = apply_focus_inference(self.db, candidates=candidates)
        self.assertIsInstance(result, list)

    @patch("builtins.input", return_value="y")
    def test_duplicate_candidate_skipped(self, mock_input):
        add_focus(self.db, "Existing focus topic")
        candidates = [
            {"text": "Existing focus topic", "score": 0.1, "support_count": 3, "source_ids": [1]}
        ]
        result = apply_focus_inference(self.db, candidates=candidates)
        # Duplicate should be silently skipped
        self.assertEqual(result, [])


if __name__ == "__main__":
    unittest.main()
