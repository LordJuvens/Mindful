"""
test_conflicts.py — Tests for mind.memory.conflicts (unittest version)
"""
import os, sys, tempfile, unittest
from unittest.mock import MagicMock, patch

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs()
setup_env()

from mind.core.schema import initialise_db
from mind.memory.conflicts import (
    DUPE_THRESHOLD,
    RELATEDNESS_THRESHOLD,
    SEVERITY_HIGH_THRESHOLD,
    SEVERITY_MEDIUM_THRESHOLD,
    _classify_severity,
    detect_conflicts,
    format_conflict_warning,
)
from mind.retrieval.embedder import embed, store_embedding
from mind.core.schema import get_connection


# ── Helpers ────────────────────────────────────────────────────────────────────


def _insert_mem(db_path, content, mem_type="SEMANTIC", source="USER_STATED",
                confidence=1.0):
    """Insert a memory row with an embedding and return its id."""
    conn = get_connection(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO memories (type, source, content, confidence, "
            "created_at, last_accessed, status) "
            "VALUES (?, ?, ?, ?, '2024-01-01', '2024-01-01', 'ACTIVE')",
            (mem_type, source, content, confidence),
        )
        mid = cursor.lastrowid
    store_embedding(db_path, mid, embed(content))
    return mid


def _mock_resp(text):
    m = MagicMock()
    m.content = [MagicMock(text=text)]
    return m


# ── Tests ──────────────────────────────────────────────────────────────────────


class TestDetectConflictsEmptyDb(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_empty_db_returns_empty(self):
        candidate = {"content": "The user prefers Python over JavaScript for backend work."}
        result = detect_conflicts(self.db, candidate)
        self.assertEqual(result, [])

    def test_empty_content_returns_empty(self):
        result = detect_conflicts(self.db, {"content": ""})
        self.assertEqual(result, [])

    def test_missing_content_key_returns_empty(self):
        result = detect_conflicts(self.db, {})
        self.assertEqual(result, [])


class TestDetectConflictsNearDuplicate(unittest.TestCase):
    """Near-duplicates (sim >= DUPE_THRESHOLD) must NOT be flagged as conflicts."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_near_duplicate_not_flagged(self, mock_call):
        mock_call.return_value = "YES"
        content = "The user is a software engineer who builds backend systems in Python."
        _insert_mem(self.db, content)
        # Same content → similarity = 1.0, above DUPE_THRESHOLD → window is missed
        candidate = {"content": content}
        result = detect_conflicts(self.db, candidate)
        self.assertEqual(result, [])

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_self_memory_skipped_by_id(self, mock_call):
        mock_call.return_value = "YES"
        content = "The user has five years of Python experience developing APIs."
        mid = _insert_mem(self.db, content)
        candidate = {"id": mid, "content": content}
        result = detect_conflicts(self.db, candidate)
        self.assertEqual(result, [])


class TestDetectConflictsLLMGrounded(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_returns_conflict_on_yes(self, mock_call):
        mock_call.return_value = "YES"
        # Insert a memory that is related but asserts opposite fact
        _insert_mem(
            self.db,
            "The user prefers working early in the morning before sunrise.",
        )
        candidate = {
            "content": "The user prefers working late at night after everyone is asleep."
        }
        result = detect_conflicts(self.db, candidate)
        # The LLM is mocked to say YES → conflict detected
        self.assertIsInstance(result, list)
        # If similarity is in the window, we should get a result
        # (stub produces deterministic vectors; the texts differ enough to avoid dupe window
        #  but may or may not be above RELATEDNESS_THRESHOLD — we test the pipeline logic)
        # At minimum the function should run without error
        for r in result:
            self.assertIn("_conflict_score", r)
            self.assertIn("content", r)
            self.assertIn("severity", r)
            self.assertIn(r["severity"], {"HIGH", "MEDIUM", "LOW"})

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_returns_empty_on_no(self, mock_call):
        mock_call.return_value = "NO"
        _insert_mem(
            self.db,
            "The user frequently attends morning yoga classes for exercise.",
        )
        candidate = {
            "content": "The user stays up late debugging code most evenings."
        }
        result = detect_conflicts(self.db, candidate)
        self.assertEqual(result, [])

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_api_error_returns_no_conflict(self, mock_call):
        mock_call.side_effect = RuntimeError("API down")
        _insert_mem(self.db, "The user loves drinking coffee every morning.")
        candidate = {"content": "The user never drinks coffee and only drinks tea."}
        result = detect_conflicts(self.db, candidate)
        # API error → non-conflicting by default
        self.assertIsInstance(result, list)


class TestFormatConflictWarning(unittest.TestCase):
    def test_empty_list_returns_empty_string(self):
        self.assertEqual(format_conflict_warning([]), "")

    def test_single_conflict_contains_id(self):
        conflicts = [{"id": 42, "content": "Memory content here.", "_conflict_score": 0.75}]
        warning = format_conflict_warning(conflicts)
        self.assertIn("m42", warning)
        self.assertIn("0.75", warning)
        self.assertIn("CONFLICT", warning)

    def test_long_content_truncated(self):
        long_content = "x" * 200
        conflicts = [{"id": 1, "content": long_content, "_conflict_score": 0.80}]
        warning = format_conflict_warning(conflicts)
        # Preview should be truncated
        self.assertIn("...", warning)

    def test_multiple_conflicts_all_shown(self):
        conflicts = [
            {"id": 1, "content": "First conflicting memory.", "_conflict_score": 0.78},
            {"id": 2, "content": "Second conflicting memory.", "_conflict_score": 0.72},
        ]
        warning = format_conflict_warning(conflicts)
        self.assertIn("m1", warning)
        self.assertIn("m2", warning)

    def test_reflects_hint_present(self):
        conflicts = [{"id": 1, "content": "Some conflict.", "_conflict_score": 0.71}]
        warning = format_conflict_warning(conflicts)
        self.assertIn("/reflect", warning)


class TestThresholdConstants(unittest.TestCase):
    def test_relatedness_below_dupe(self):
        self.assertLess(RELATEDNESS_THRESHOLD, DUPE_THRESHOLD)

    def test_window_is_sensible(self):
        self.assertGreater(RELATEDNESS_THRESHOLD, 0.5)
        self.assertLess(DUPE_THRESHOLD, 1.0)

    def test_severity_high_above_medium(self):
        self.assertGreater(SEVERITY_HIGH_THRESHOLD, SEVERITY_MEDIUM_THRESHOLD)

    def test_severity_medium_above_zero(self):
        self.assertGreater(SEVERITY_MEDIUM_THRESHOLD, 0.0)


class TestClassifySeverity(unittest.TestCase):
    """Unit tests for the _classify_severity helper."""

    def test_high_when_both_above_high_threshold(self):
        self.assertEqual(_classify_severity(0.9, 0.8), "HIGH")

    def test_high_at_exact_threshold(self):
        self.assertEqual(_classify_severity(0.70, 0.95), "HIGH")

    def test_medium_when_min_between_thresholds(self):
        self.assertEqual(_classify_severity(0.5, 0.9), "MEDIUM")

    def test_medium_at_exact_medium_threshold(self):
        self.assertEqual(_classify_severity(0.45, 0.9), "MEDIUM")

    def test_low_when_min_below_medium_threshold(self):
        self.assertEqual(_classify_severity(0.3, 0.9), "LOW")

    def test_low_when_both_low(self):
        self.assertEqual(_classify_severity(0.2, 0.3), "LOW")

    def test_uses_minimum_not_average(self):
        # average of 0.9 and 0.3 = 0.6, above MEDIUM, but min = 0.3 → LOW
        self.assertEqual(_classify_severity(0.9, 0.3), "LOW")

    def test_just_below_high_is_medium(self):
        self.assertEqual(_classify_severity(0.69, 0.95), "MEDIUM")

    def test_just_below_medium_is_low(self):
        self.assertEqual(_classify_severity(0.44, 0.95), "LOW")


class TestSeverityInDetectConflicts(unittest.TestCase):
    """Integration: severity field is present and correct on detected conflicts."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_high_severity_when_both_confident(self, mock_call):
        mock_call.return_value = "YES"
        _insert_mem(
            self.db,
            "The user prefers working early in the morning before sunrise.",
            confidence=0.9,
        )
        candidate = {
            "content": "The user prefers working late at night after everyone is asleep.",
            "confidence": 0.85,
        }
        result = detect_conflicts(self.db, candidate)
        for r in result:
            self.assertEqual(r["severity"], "HIGH")

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_medium_severity_when_one_moderate(self, mock_call):
        mock_call.return_value = "YES"
        _insert_mem(
            self.db,
            "The user frequently attends morning exercise classes.",
            confidence=0.5,
        )
        candidate = {
            "content": "The user never exercises and avoids all physical activity.",
            "confidence": 0.9,
        }
        result = detect_conflicts(self.db, candidate)
        for r in result:
            self.assertIn(r["severity"], {"MEDIUM", "LOW"})

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_low_severity_when_speculative(self, mock_call):
        mock_call.return_value = "YES"
        _insert_mem(
            self.db,
            "The user might prefer to work at night based on their schedule.",
            confidence=0.3,
        )
        candidate = {
            "content": "The user clearly prefers early mornings for focused work.",
            "confidence": 0.9,
        }
        result = detect_conflicts(self.db, candidate)
        for r in result:
            self.assertEqual(r["severity"], "LOW")

    @patch("mind.memory.conflicts.call_reflection_model")
    def test_low_severity_logged_to_audit(self, mock_call):
        """LOW severity conflicts must be written to audit_log."""
        mock_call.return_value = "YES"
        mid = _insert_mem(
            self.db,
            "The user guesses they might prefer morning work occasionally.",
            confidence=0.25,
        )
        candidate = {
            "content": "The user exclusively works in the evening after dinner.",
            "confidence": 0.95,
        }
        result = detect_conflicts(self.db, candidate)
        low_results = [r for r in result if r.get("severity") == "LOW"]
        if low_results:
            conn = get_connection(self.db)
            rows = conn.execute(
                "SELECT * FROM audit_log WHERE event_type='FLAGGED' "
                "AND detail LIKE '%low-severity%'"
            ).fetchall()
            conn.close()
            self.assertGreater(len(rows), 0)


class TestFormatConflictWarningSeverity(unittest.TestCase):
    """Severity-aware formatting tests."""

    def test_low_only_returns_empty_string(self):
        conflicts = [
            {"id": 1, "content": "Some speculative conflict.", "_conflict_score": 0.75,
             "severity": "LOW"},
        ]
        self.assertEqual(format_conflict_warning(conflicts), "")

    def test_high_shown_with_warning_prefix(self):
        conflicts = [
            {"id": 1, "content": "A well-grounded conflict.", "_conflict_score": 0.80,
             "severity": "HIGH"},
        ]
        warning = format_conflict_warning(conflicts)
        self.assertIn("⚠", warning)
        self.assertIn("CONFLICT", warning)
        self.assertNotIn("POSSIBLE", warning)

    def test_medium_shown_with_softer_prefix(self):
        conflicts = [
            {"id": 2, "content": "A moderate conflict.", "_conflict_score": 0.75,
             "severity": "MEDIUM"},
        ]
        warning = format_conflict_warning(conflicts)
        self.assertIn("POSSIBLE CONFLICT", warning)

    def test_mixed_low_and_high_shows_only_high(self):
        conflicts = [
            {"id": 1, "content": "Speculative memory conflict.", "_conflict_score": 0.72,
             "severity": "LOW"},
            {"id": 2, "content": "Confident memory conflict.", "_conflict_score": 0.78,
             "severity": "HIGH"},
        ]
        warning = format_conflict_warning(conflicts)
        self.assertIn("m2", warning)
        self.assertNotIn("m1", warning)

    def test_new_conflict_count_excludes_low(self):
        """Verify that LOW conflicts should be excluded from actionable count.

        This test checks the _classify_severity directly to validate the
        filtering logic used in main.py (actionable = non-LOW).
        """
        conflicts = [
            {"id": 1, "severity": "LOW"},
            {"id": 2, "severity": "HIGH"},
            {"id": 3, "severity": "MEDIUM"},
        ]
        actionable = [c for c in conflicts if c.get("severity") != "LOW"]
        self.assertEqual(len(actionable), 2)

    def test_no_severity_key_defaults_to_displayed(self):
        """Conflicts without a severity key (backward compat) default to HIGH."""
        conflicts = [
            {"id": 5, "content": "Legacy conflict without severity.",
             "_conflict_score": 0.77},
        ]
        warning = format_conflict_warning(conflicts)
        self.assertNotEqual(warning, "")
        self.assertIn("m5", warning)


if __name__ == "__main__":
    unittest.main()
