"""
test_extractor.py — Tests for mind.memory.extractor (unittest version)

MIND v2: all LLM calls are served by a local Ollama model via
`call_reflection_model`. These tests patch that helper directly.
"""
import json, os, sys, tempfile, unittest
from unittest.mock import patch
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.memory.extractor import extract, _seed_extraction_prompt, _PROCEDURAL_NAME


class TestExtractor(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    @patch("mind.memory.extractor.call_reflection_model")
    def test_valid_json_parses(self, mock_call):
        candidates = [
            {"type":"SEMANTIC","source":"USER_STATED","content":"The user prefers Python.","confidence":0.9},
            {"type":"EPISODIC","source":"SYSTEM_INFERRED","content":"User decided to refactor the codebase today.","confidence":0.5},
        ]
        mock_call.return_value = json.dumps(candidates)
        result = extract(self.db, "I prefer Python", "That's a great choice!")
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["type"], "SEMANTIC")

    @patch("mind.memory.extractor.call_reflection_model", return_value="{broken not json")
    def test_malformed_json_returns_empty(self, mock_call):
        result = extract(self.db, "hello", "world")
        self.assertEqual(result, [])

    @patch("mind.memory.extractor.call_reflection_model", side_effect=Exception("Network error"))
    def test_api_error_returns_empty(self, mock_call):
        result = extract(self.db, "hello", "world")
        self.assertEqual(result, [])

    @patch("mind.memory.extractor.call_reflection_model", return_value="[]")
    def test_empty_array_returns_empty(self, mock_call):
        self.assertEqual(extract(self.db, "nothing", "indeed"), [])

    @patch("mind.memory.extractor.call_reflection_model")
    def test_invalid_type_dropped(self, mock_call):
        candidates = [
            {"type":"INVALID","source":"USER_STATED","content":"Some content here.","confidence":0.8},
            {"type":"SEMANTIC","source":"USER_STATED","content":"Valid memory content here.","confidence":0.9},
        ]
        mock_call.return_value = json.dumps(candidates)
        result = extract(self.db, "test", "test")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["type"], "SEMANTIC")

    @patch("mind.memory.extractor.call_reflection_model")
    def test_missing_fields_dropped(self, mock_call):
        candidates = [
            {"type":"SEMANTIC","content":"Missing source field.","confidence":0.8},
            {"type":"EPISODIC","source":"USER_STATED","content":"User wants to build great things today.","confidence":0.9},
        ]
        mock_call.return_value = json.dumps(candidates)
        result = extract(self.db, "test", "test")
        self.assertEqual(len(result), 1)

    def test_extraction_prompt_seeded(self):
        _seed_extraction_prompt(self.db)
        conn = get_connection(self.db)
        row = conn.execute("SELECT content FROM procedural WHERE name=?", (_PROCEDURAL_NAME,)).fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertGreater(len(row["content"]), 50)

    def test_extraction_prompt_seed_idempotent(self):
        _seed_extraction_prompt(self.db)
        _seed_extraction_prompt(self.db)
        conn = get_connection(self.db)
        count = conn.execute("SELECT COUNT(*) FROM procedural WHERE name=?", (_PROCEDURAL_NAME,)).fetchone()[0]
        conn.close()
        self.assertEqual(count, 1)

    @patch("mind.memory.extractor.call_reflection_model")
    def test_markdown_fences_stripped(self, mock_call):
        candidates = [{"type":"SEMANTIC","source":"USER_STATED","content":"User likes clean code style.","confidence":0.85}]
        mock_call.return_value = f"```json\n{json.dumps(candidates)}\n```"
        result = extract(self.db, "I like clean code", "Great!")
        self.assertEqual(len(result), 1)

if __name__ == "__main__": unittest.main()
