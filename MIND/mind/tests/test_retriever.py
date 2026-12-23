"""
test_retriever.py — Tests for mind.retrieval.retriever (unittest version)
"""
import os, sys, tempfile, unittest
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.retrieval.embedder import embed, store_embedding
from mind.retrieval.retriever import classify_query_type, retrieve

def _insert_memory(db_path, content, mem_type="SEMANTIC", source="USER_STATED", status="ACTIVE"):
    conn = get_connection(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO memories (type,source,content,created_at,last_accessed,status) VALUES (?,?,?,'2024-01-01','2024-01-01',?)",
            (mem_type, source, content, status))
        mid = cursor.lastrowid
    store_embedding(db_path, mid, embed(content))
    return mid

class TestClassifyQueryType(unittest.TestCase):
    def test_creative(self): self.assertEqual(classify_query_type("write me a story about dragons"), "CREATIVE")
    def test_factual(self): self.assertEqual(classify_query_type("what is the capital of France"), "FACTUAL")
    def test_reflective(self): self.assertEqual(classify_query_type("reflect on my recent sessions"), "REFLECTIVE")
    def test_general(self): self.assertEqual(classify_query_type("hello there how are you"), "GENERAL")
    def test_case_insensitive(self): self.assertEqual(classify_query_type("WRITE A POEM"), "CREATIVE")

class TestRetrieve(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_empty_db_returns_empty(self):
        self.assertEqual(retrieve(self.db, "anything"), [])

    def test_returns_results(self):
        _insert_memory(self.db, "Python is a programming language")
        _insert_memory(self.db, "The user prefers coffee over tea")
        results = retrieve(self.db, "programming language", top_k=5)
        self.assertGreater(len(results), 0)

    def test_scores_attached(self):
        _insert_memory(self.db, "Machine learning is a subset of AI")
        results = retrieve(self.db, "machine learning")
        for r in results:
            self.assertIn("_score", r)

    def test_updates_access_count(self):
        mid = _insert_memory(self.db, "The user works on AI research")
        retrieve(self.db, "AI research", top_k=5)
        conn = get_connection(self.db)
        row = conn.execute("SELECT access_count FROM memories WHERE id=?", (mid,)).fetchone()
        conn.close()
        self.assertGreater(row["access_count"], 0)

    def test_logs_to_audit(self):
        mid = _insert_memory(self.db, "The user loves hiking in mountains")
        retrieve(self.db, "hiking", top_k=5)
        conn = get_connection(self.db)
        entries = conn.execute("SELECT * FROM audit_log WHERE event_type='RETRIEVED' AND memory_id=?", (mid,)).fetchall()
        conn.close()
        self.assertGreaterEqual(len(entries), 1)

    def test_association_hop(self):
        mid_a = _insert_memory(self.db, "Python is the main language for this project")
        mid_b = _insert_memory(self.db, "The user started learning Rust recently")
        conn = get_connection(self.db)
        with conn:
            conn.execute("INSERT INTO associations (memory_id_a,memory_id_b,strength) VALUES (?,?,0.8)",
                         (min(mid_a,mid_b), max(mid_a,mid_b)))
        results = retrieve(self.db, "Python programming language", top_k=1)
        ids = [r["id"] for r in results]
        # At least one of the two memories should appear
        self.assertTrue(mid_a in ids or mid_b in ids)

    def test_respects_top_k_cap(self):
        for i in range(10):
            _insert_memory(self.db, f"Memory item number {i} about various important topics")
        results = retrieve(self.db, "memory item", top_k=3)
        self.assertLessEqual(len(results), 6)  # top_k=3 + max 3 association hops

if __name__ == "__main__": unittest.main()
