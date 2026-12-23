"""
test_suggestions.py — Tests for mind.memory.suggestions (unittest version)
"""
import os
import sys
import tempfile
import unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env

install_stubs()
setup_env()

from mind.memory.suggestions import (
    SUGGESTION_TYPES,
    append_suggestion,
    get_pending_suggestions,
    mark_suggestion_accepted,
    mark_suggestion_declined,
)


# ── Helpers ────────────────────────────────────────────────────────────────────


def _set_log_path(path: str) -> None:
    """Override the suggestions log path via environment variable."""
    os.environ["MIND_SUGGESTIONS_LOG"] = path


def _clear_log_path() -> None:
    """Remove the override so tests don't bleed into one another."""
    os.environ.pop("MIND_SUGGESTIONS_LOG", None)


# ── Tests ──────────────────────────────────────────────────────────────────────


class TestAppendSuggestion(unittest.TestCase):
    """Tests for append_suggestion()."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.log_path = os.path.join(self.tmpdir, "suggestions.log")
        _set_log_path(self.log_path)

    def tearDown(self):
        _clear_log_path()

    def test_creates_file_if_not_exists(self):
        """append_suggestion must create the log file on first call."""
        self.assertFalse(os.path.exists(self.log_path))
        append_suggestion("FOCUS", "Test content", "Test rationale", "test", 1)
        self.assertTrue(os.path.exists(self.log_path))

    def test_entry_contains_type(self):
        append_suggestion("FOCUS", "Content here", "Some reason", "test", 2)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("FOCUS", text)

    def test_entry_contains_content(self):
        append_suggestion("FOCUS", "Unique content phrase", "reason", "test", 1)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("Unique content phrase", text)

    def test_entry_contains_rationale(self):
        append_suggestion("FOCUS", "Content", "Unique rationale phrase", "test", 1)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("Unique rationale phrase", text)

    def test_entry_defaults_to_pending(self):
        append_suggestion("FOCUS", "Content", "reason", "test", 1)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("Status: PENDING", text)

    def test_entry_can_be_written_as_accepted_directly(self):
        """Passing status='ACCEPTED' records an already-resolved entry."""
        append_suggestion("FOCUS", "Content", "reason", "focus_inference", 1,
                          status="ACCEPTED")
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("Status: ACCEPTED", text)
        self.assertNotIn("Status: PENDING", text)

    def test_entry_contains_session_id(self):
        append_suggestion("FOCUS", "Content", "reason", "test", 42)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("session 42", text)

    def test_entry_contains_source(self):
        append_suggestion("FOCUS", "Content", "reason", "quality_review", 1)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("quality_review", text)

    def test_multiple_entries_coexist(self):
        append_suggestion("FOCUS", "First content", "reason1", "src", 1)
        append_suggestion("MEMORY_REVIEW", "Second content", "reason2", "src", 2)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("First content", text)
        self.assertIn("Second content", text)

    def test_memory_review_type_accepted(self):
        append_suggestion("MEMORY_REVIEW", "A memory content", "reason", "quality_review", 3)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("MEMORY_REVIEW", text)

    def test_suggestion_types_constant(self):
        self.assertIn("FOCUS", SUGGESTION_TYPES)
        self.assertIn("MEMORY_REVIEW", SUGGESTION_TYPES)
        self.assertIn("PROCEDURAL", SUGGESTION_TYPES)


class TestGetPendingSuggestions(unittest.TestCase):
    """Tests for get_pending_suggestions()."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.log_path = os.path.join(self.tmpdir, "suggestions.log")
        _set_log_path(self.log_path)

    def tearDown(self):
        _clear_log_path()

    def test_returns_empty_list_when_file_absent(self):
        """Should return [] without raising if the log file does not exist."""
        self.assertFalse(os.path.exists(self.log_path))
        result = get_pending_suggestions()
        self.assertEqual(result, [])

    def test_returns_pending_entries(self):
        append_suggestion("FOCUS", "Pending entry content", "reason", "test", 1)
        result = get_pending_suggestions()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["status"], "PENDING")

    def test_returns_content_correctly(self):
        append_suggestion("FOCUS", "Specific content value", "reason", "test", 1)
        result = get_pending_suggestions()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["content"], "Specific content value")

    def test_returns_type_correctly(self):
        append_suggestion("MEMORY_REVIEW", "Content", "reason", "test", 1)
        result = get_pending_suggestions()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["type"], "MEMORY_REVIEW")

    def test_returns_rationale_correctly(self):
        append_suggestion("FOCUS", "Content", "The rationale text", "test", 1)
        result = get_pending_suggestions()
        self.assertEqual(result[0]["rationale"], "The rationale text")

    def test_returns_session_id_correctly(self):
        append_suggestion("FOCUS", "Content", "reason", "test", 7)
        result = get_pending_suggestions()
        self.assertEqual(result[0]["session_id"], "7")

    def test_excludes_accepted_entries(self):
        """ACCEPTED entries must not appear in the pending list."""
        append_suggestion("FOCUS", "Content A", "reason", "test", 1,
                          status="ACCEPTED")
        result = get_pending_suggestions()
        self.assertEqual(result, [])

    def test_excludes_declined_entries(self):
        """DECLINED entries must not appear in the pending list."""
        append_suggestion("FOCUS", "Content B", "reason", "test", 1,
                          status="DECLINED")
        result = get_pending_suggestions()
        self.assertEqual(result, [])

    def test_multiple_pending_entries_returned(self):
        append_suggestion("FOCUS", "Alpha entry", "reason1", "test", 1)
        append_suggestion("MEMORY_REVIEW", "Beta entry", "reason2", "test", 2)
        result = get_pending_suggestions()
        self.assertEqual(len(result), 2)

    def test_only_pending_returned_when_mixed(self):
        """Mix of PENDING and ACCEPTED — only PENDING returned."""
        append_suggestion("FOCUS", "Keep this", "reason", "test", 1)
        append_suggestion("FOCUS", "Skip this", "reason", "test", 2,
                          status="ACCEPTED")
        result = get_pending_suggestions()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["content"], "Keep this")

    def test_source_field_parsed(self):
        append_suggestion("FOCUS", "Content", "reason", "focus_inference", 1)
        result = get_pending_suggestions()
        self.assertEqual(result[0]["source"], "focus_inference")

    def test_empty_file_returns_empty_list(self):
        """An empty log file should return [] without error."""
        open(self.log_path, "w").close()
        result = get_pending_suggestions()
        self.assertEqual(result, [])


class TestMarkSuggestionAccepted(unittest.TestCase):
    """Tests for mark_suggestion_accepted()."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.log_path = os.path.join(self.tmpdir, "suggestions.log")
        _set_log_path(self.log_path)

    def tearDown(self):
        _clear_log_path()

    def test_updates_status_to_accepted(self):
        content = "This content gets accepted"
        append_suggestion("FOCUS", content, "reason", "test", 1)
        result = mark_suggestion_accepted(content)
        self.assertTrue(result)
        pending = get_pending_suggestions()
        self.assertEqual(pending, [])

    def test_accepted_entry_visible_in_file(self):
        content = "Accept this one"
        append_suggestion("FOCUS", content, "reason", "test", 1)
        mark_suggestion_accepted(content)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("Status: ACCEPTED", text)

    def test_returns_true_on_match(self):
        content = "Match me"
        append_suggestion("FOCUS", content, "reason", "test", 1)
        self.assertTrue(mark_suggestion_accepted(content))

    def test_returns_false_when_no_match(self):
        result = mark_suggestion_accepted("Nonexistent content string")
        self.assertFalse(result)

    def test_no_match_appends_note_to_file(self):
        """When no match found, a NOTE block should be appended."""
        mark_suggestion_accepted("Content that does not exist")
        self.assertTrue(os.path.exists(self.log_path))
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("NOTE", text)

    def test_only_first_pending_entry_updated(self):
        """When two identical entries exist, only the first is updated."""
        content = "Duplicate content"
        append_suggestion("FOCUS", content, "reason", "test", 1)
        append_suggestion("FOCUS", content, "reason", "test", 2)
        mark_suggestion_accepted(content)
        pending = get_pending_suggestions()
        # Second entry should still be PENDING
        self.assertEqual(len(pending), 1)

    def test_does_not_update_already_accepted(self):
        """A non-PENDING entry must not be updated."""
        content = "Already accepted"
        append_suggestion("FOCUS", content, "reason", "test", 1, status="ACCEPTED")
        result = mark_suggestion_accepted(content)
        self.assertFalse(result)


class TestMarkSuggestionDeclined(unittest.TestCase):
    """Tests for mark_suggestion_declined()."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.log_path = os.path.join(self.tmpdir, "suggestions.log")
        _set_log_path(self.log_path)

    def tearDown(self):
        _clear_log_path()

    def test_updates_status_to_declined(self):
        content = "This content gets declined"
        append_suggestion("FOCUS", content, "reason", "test", 1)
        result = mark_suggestion_declined(content)
        self.assertTrue(result)
        pending = get_pending_suggestions()
        self.assertEqual(pending, [])

    def test_declined_entry_visible_in_file(self):
        content = "Decline this one"
        append_suggestion("FOCUS", content, "reason", "test", 1)
        mark_suggestion_declined(content)
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("Status: DECLINED", text)

    def test_returns_true_on_match(self):
        content = "Match me for decline"
        append_suggestion("FOCUS", content, "reason", "test", 1)
        self.assertTrue(mark_suggestion_declined(content))

    def test_returns_false_when_no_match(self):
        result = mark_suggestion_declined("Content that was never logged")
        self.assertFalse(result)

    def test_no_match_appends_note_to_file(self):
        mark_suggestion_declined("Missing entry content here")
        self.assertTrue(os.path.exists(self.log_path))
        with open(self.log_path, "r") as fh:
            text = fh.read()
        self.assertIn("NOTE", text)

    def test_does_not_update_already_declined(self):
        """A non-PENDING entry must not be updated."""
        content = "Already declined"
        append_suggestion("FOCUS", content, "reason", "test", 1, status="DECLINED")
        result = mark_suggestion_declined(content)
        self.assertFalse(result)


class TestSuggestionsIntegration(unittest.TestCase):
    """Integration tests — write, then read back, then update status."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.log_path = os.path.join(self.tmpdir, "suggestions.log")
        _set_log_path(self.log_path)

    def tearDown(self):
        _clear_log_path()

    def test_full_accept_lifecycle(self):
        content = "Build a persistent memory system"
        append_suggestion("FOCUS", content, "Supported by 5 memories.", "focus_inference", 3)
        pending_before = get_pending_suggestions()
        self.assertEqual(len(pending_before), 1)

        mark_suggestion_accepted(content)
        pending_after = get_pending_suggestions()
        self.assertEqual(len(pending_after), 0)

    def test_full_decline_lifecycle(self):
        content = "Explore graph neural networks"
        append_suggestion("FOCUS", content, "Supported by 2 memories.", "focus_inference", 1)
        mark_suggestion_declined(content)
        self.assertEqual(get_pending_suggestions(), [])

    def test_accept_one_decline_another(self):
        c1 = "First focus candidate"
        c2 = "Second focus candidate"
        append_suggestion("FOCUS", c1, "reason", "test", 1)
        append_suggestion("FOCUS", c2, "reason", "test", 1)
        mark_suggestion_accepted(c1)
        mark_suggestion_declined(c2)
        self.assertEqual(get_pending_suggestions(), [])

    def test_memory_review_entry_lifecycle(self):
        content = "System inferred the user might prefer coffee."
        append_suggestion(
            "MEMORY_REVIEW", content,
            "Low confidence (0.32), never accessed.",
            "quality_review", 2,
        )
        pending = get_pending_suggestions()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["type"], "MEMORY_REVIEW")


if __name__ == "__main__":
    unittest.main()
