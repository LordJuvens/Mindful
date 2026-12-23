"""
test_embedder.py — Tests for mind.retrieval.embedder (unittest version)
"""
import json, math, os, sys, tempfile, unittest
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.retrieval.embedder import (cosine_similarity, embed, get_all_active_embeddings,
                                       load_embedding, store_embedding)
_EXPECTED_DIM = 384

def _insert_memory(db_path, status="ACTIVE"):
    conn = get_connection(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO memories (type,source,content,created_at,last_accessed,status) VALUES ('SEMANTIC','USER_STATED','test','2024-01-01','2024-01-01',?)",
            (status,))
        return cursor.lastrowid

class TestEmbedder(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_embed_returns_correct_dim(self):
        vec = embed("Hello, world!")
        self.assertIsInstance(vec, list)
        self.assertEqual(len(vec), _EXPECTED_DIM)
        self.assertTrue(all(isinstance(x, float) for x in vec))

    def test_embed_returns_normalised_vector(self):
        vec = embed("Normalisation test sentence.")
        magnitude = math.sqrt(sum(x*x for x in vec))
        self.assertAlmostEqual(magnitude, 1.0, places=4)

    def test_cosine_similarity_identical(self):
        vec = embed("The quick brown fox")
        sim = cosine_similarity(vec, vec)
        self.assertAlmostEqual(sim, 1.0, places=5)

    def test_cosine_similarity_orthogonal(self):
        dim = 8
        a = [1.0] + [0.0]*(dim-1)
        b = [0.0, 1.0] + [0.0]*(dim-2)
        sim = cosine_similarity(a, b)
        self.assertLess(sim, 0.01)

    def test_cosine_similarity_length_mismatch(self):
        with self.assertRaises(ValueError):
            cosine_similarity([1.0, 0.0], [1.0, 0.0, 0.0])

    def test_store_and_load_roundtrip(self):
        mid = _insert_memory(self.db)
        vec = embed("Round-trip test")
        store_embedding(self.db, mid, vec)
        loaded = load_embedding(self.db, mid)
        self.assertIsNotNone(loaded)
        self.assertEqual(len(loaded), len(vec))
        for a, b in zip(vec, loaded):
            self.assertAlmostEqual(a, b, places=9)

    def test_load_missing_returns_none(self):
        self.assertIsNone(load_embedding(self.db, 9999))

    def test_get_all_active_only(self):
        active_id = _insert_memory(self.db, "ACTIVE")
        archived_id = _insert_memory(self.db, "ARCHIVED")
        store_embedding(self.db, active_id, embed("Active memory"))
        store_embedding(self.db, archived_id, embed("Archived memory"))
        results = get_all_active_embeddings(self.db)
        ids = {r[0] for r in results}
        self.assertIn(active_id, ids)
        self.assertNotIn(archived_id, ids)

    def test_store_embedding_idempotent(self):
        mid = _insert_memory(self.db)
        store_embedding(self.db, mid, embed("First"))
        store_embedding(self.db, mid, embed("Second — update"))
        loaded = load_embedding(self.db, mid)
        self.assertIsNotNone(loaded)

if __name__ == "__main__": unittest.main()
