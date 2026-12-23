"""
test_gates.py — Tests for mind.memory.gates (unittest version)
"""
import os, sys, tempfile, unittest
from unittest.mock import MagicMock, patch
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.memory.gates import admit, _gate_novelty, _gate_relevance, _gate_grounding
from mind.retrieval.embedder import embed, store_embedding

def _insert_mem_with_emb(db_path, content, mem_type="SEMANTIC", source="USER_STATED"):
    conn = get_connection(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO memories (type,source,content,created_at,last_accessed,status) VALUES (?,?,?,'2024-01-01','2024-01-01','ACTIVE')",
            (mem_type, source, content))
        mid = cursor.lastrowid
    store_embedding(db_path, mid, embed(content))
    return mid

def _mock_resp(text):
    m = MagicMock(); m.content = [MagicMock(text=text)]; return m

class TestGate1Novelty(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_rejects_near_duplicate(self):
        content = "The user is a software engineer who loves Python and coding"
        _insert_mem_with_emb(self.db, content)
        candidate = {"type":"SEMANTIC","source":"USER_STATED","content":content,"confidence":0.9}
        self.assertIsNone(_gate_novelty(self.db, candidate))

    def test_passes_novel(self):
        _insert_mem_with_emb(self.db, "The user enjoys hiking in mountains during summer")
        candidate = {"type":"SEMANTIC","source":"USER_STATED","content":"Quantum computing will change cryptography fundamentally within a decade","confidence":0.8}
        self.assertIsNotNone(_gate_novelty(self.db, candidate))

    def test_reinforces_existing_on_duplicate(self):
        mid = _insert_mem_with_emb(self.db, "The user prefers dark mode in all text editors")
        before = get_connection(self.db).execute("SELECT access_count FROM memories WHERE id=?", (mid,)).fetchone()
        candidate = {"type":"SEMANTIC","source":"USER_STATED","content":"The user prefers dark mode in all text editors","confidence":0.9}
        _gate_novelty(self.db, candidate)
        after = get_connection(self.db).execute("SELECT access_count FROM memories WHERE id=?", (mid,)).fetchone()
        self.assertGreater(after["access_count"], before["access_count"])

    def test_empty_db_passes(self):
        candidate = {"type":"SEMANTIC","source":"USER_STATED","content":"First memory ever stored in this fresh database","confidence":0.9}
        self.assertIsNotNone(_gate_novelty(self.db, candidate))

class TestGate2Relevance(unittest.TestCase):
    def test_rejects_short(self):
        self.assertIsNone(_gate_relevance({"type":"SEMANTIC","source":"USER_STATED","content":"ok","confidence":0.9}))

    def test_rejects_low_confidence_inferred(self):
        self.assertIsNone(_gate_relevance({"type":"SEMANTIC","source":"SYSTEM_INFERRED","content":"User might be feeling uncertain about this direction","confidence":0.3}))

    def test_rejects_unanchored_episodic(self):
        self.assertIsNone(_gate_relevance({"type":"EPISODIC","source":"USER_STATED","content":"something interesting happened earlier today","confidence":0.8}))

    def test_passes_anchored_episodic(self):
        self.assertIsNotNone(_gate_relevance({"type":"EPISODIC","source":"USER_STATED","content":"The user decided to use PostgreSQL for the database backend","confidence":0.85}))

    def test_passes_normal_semantic(self):
        self.assertIsNotNone(_gate_relevance({"type":"SEMANTIC","source":"USER_STATED","content":"The user is building a personal knowledge management system called MIND","confidence":0.9}))

class TestGate3Grounding(unittest.TestCase):
    def test_skipped_for_user_stated(self):
        candidate = {"type":"SEMANTIC","source":"USER_STATED","content":"I work as a data scientist at a research lab","confidence":0.9}
        result = _gate_grounding(candidate)
        self.assertIs(result, candidate)

    def test_skipped_for_doc_extracted(self):
        candidate = {"type":"SEMANTIC","source":"DOC_EXTRACTED","content":"The Ebbinghaus forgetting curve describes memory retention over time","confidence":0.95}
        result = _gate_grounding(candidate)
        self.assertIs(result, candidate)

    @patch("mind.memory.gates.call_reflection_model", return_value="SPECULATIVE")
    def test_speculative_caps_confidence(self, mock_call):
        candidate = {"type":"SEMANTIC","source":"SYSTEM_INFERRED","content":"The user is probably working at a startup in San Francisco Bay Area","confidence":0.55}
        result = _gate_grounding(candidate)
        self.assertIsNotNone(result)
        self.assertLessEqual(result["confidence"], 0.35)
        self.assertTrue(result["flagged"])

    @patch("mind.memory.gates.call_reflection_model", return_value="GROUNDED")
    def test_grounded_passes_unchanged(self, mock_call):
        candidate = {"type":"SEMANTIC","source":"SYSTEM_INFERRED","content":"The user seems to prefer functional programming paradigms based on discussion","confidence":0.55}
        result = _gate_grounding(candidate)
        self.assertIsNotNone(result)
        self.assertNotEqual(result.get("flagged"), True)

class TestAdmitPipeline(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    @patch("mind.memory.gates.call_reflection_model", return_value="GROUNDED")
    def test_rejects_short_content(self, mock_call):
        candidate = {"type":"SEMANTIC","source":"USER_STATED","content":"too short","confidence":0.9}
        self.assertIsNone(admit(self.db, candidate))

if __name__ == "__main__": unittest.main()
