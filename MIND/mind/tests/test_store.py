"""
test_store.py — Tests for mind.memory.store (unittest version)
"""
import os, sys, tempfile, unittest
from unittest.mock import Mock, patch
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.memory.store import get_active_memories, get_memory, save_memory, update_association

def _open_session(db_path):
    conn = get_connection(db_path)
    with conn:
        return conn.execute("INSERT INTO sessions (started_at) VALUES ('2024-01-01T00:00:00+00:00')").lastrowid

def _cand(**kw):
    base = {"type":"SEMANTIC","source":"USER_STATED","content":"The user is building a persistent memory framework called MIND.","confidence":0.9}
    base.update(kw); return base

class TestSaveMemory(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)
        self.session_id = _open_session(self.db)

    def test_returns_int(self):
        mid = save_memory(self.db, _cand(), self.session_id)
        self.assertIsInstance(mid, int); self.assertGreater(mid, 0)

    def test_writes_to_memories(self):
        mid = save_memory(self.db, _cand(), self.session_id)
        row = get_connection(self.db).execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        self.assertIsNotNone(row); self.assertEqual(row["status"], "ACTIVE")

    def test_writes_embedding(self):
        mid = save_memory(self.db, _cand(), self.session_id)
        row = get_connection(self.db).execute("SELECT * FROM memory_embeddings WHERE memory_id=?", (mid,)).fetchone()
        self.assertIsNotNone(row)

    def test_logs_created(self):
        mid = save_memory(self.db, _cand(), self.session_id)
        entry = get_connection(self.db).execute("SELECT * FROM audit_log WHERE event_type='CREATED' AND memory_id=?", (mid,)).fetchone()
        self.assertIsNotNone(entry)

    def test_flagged_logs_flagged(self):
        mid = save_memory(self.db, _cand(source="SYSTEM_INFERRED", flagged=True, confidence=0.3), self.session_id)
        entry = get_connection(self.db).execute("SELECT * FROM audit_log WHERE event_type='FLAGGED' AND memory_id=?", (mid,)).fetchone()
        self.assertIsNotNone(entry)

class TestSaveReceipt(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)
        self.session_id = _open_session(self.db)

    def test_default_is_a_plain_int(self):
        self.assertIs(type(save_memory(self.db, _cand(), self.session_id)), int)
        self.assertIs(type(save_memory(self.db, _cand(), self.session_id, receipt=False)), int)

    def test_receipt_is_what_was_stored(self):
        conn = get_connection(self.db)
        with conn:
            conn.execute("INSERT INTO sessions (started_at) VALUES ('2025-01-01T00:00:00+00:00')")
        for _ in range(2):
            got = save_memory(self.db, _cand(), self.session_id, receipt=True)
            row = conn.execute("SELECT id, created_at FROM memories ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual(tuple(got), (f"{self.session_id} 2024-01-01T00:00:00+00:00", row["id"], row["created_at"]))
            self.assertNotIn("MIND", repr(got))
        conn.close()

    def test_no_receipt_without_a_commit(self):
        # Not by module name: other test files load MIND's modules again.
        with patch.dict(save_memory.__globals__, _audit=Mock(side_effect=OSError("disk full"))), self.assertRaises(OSError):
            save_memory(self.db, _cand(), self.session_id, receipt=True)
        conn = get_connection(self.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 0)
        conn.close()

    def test_no_session_is_no_identity(self):
        conn = get_connection(self.db)
        with conn:
            conn.execute("DELETE FROM sessions")
        conn.close()
        self.assertEqual(save_memory(self.db, _cand(), None, receipt=True).store, "")

class TestUpdateAssociation(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)
        self.session_id = _open_session(self.db)

    def test_creates_new(self):
        a = save_memory(self.db, _cand(content="Memory A about the user name and preferences."), self.session_id)
        b = save_memory(self.db, _cand(content="Memory B about the user home city location."), self.session_id)
        update_association(self.db, a, b)
        id_a, id_b = min(a,b), max(a,b)
        row = get_connection(self.db).execute("SELECT strength FROM associations WHERE memory_id_a=? AND memory_id_b=?", (id_a,id_b)).fetchone()
        self.assertIsNotNone(row); self.assertAlmostEqual(row["strength"], 0.5, places=9)

    def test_strengthens(self):
        a = save_memory(self.db, _cand(content="About Python language usage and patterns."), self.session_id)
        b = save_memory(self.db, _cand(content="About software engineering career decisions."), self.session_id)
        update_association(self.db, a, b); update_association(self.db, a, b)
        id_a, id_b = min(a,b), max(a,b)
        row = get_connection(self.db).execute("SELECT strength FROM associations WHERE memory_id_a=? AND memory_id_b=?", (id_a,id_b)).fetchone()
        self.assertAlmostEqual(row["strength"], 0.6, places=9)

    def test_capped_at_one(self):
        a = save_memory(self.db, _cand(content="Persistent memory is important for AI systems."), self.session_id)
        b = save_memory(self.db, _cand(content="The user believes memory compounds value over time."), self.session_id)
        for _ in range(20): update_association(self.db, a, b)
        id_a, id_b = min(a,b), max(a,b)
        row = get_connection(self.db).execute("SELECT strength FROM associations WHERE memory_id_a=? AND memory_id_b=?", (id_a,id_b)).fetchone()
        self.assertLessEqual(row["strength"], 1.0)

    def test_self_is_noop(self):
        a = save_memory(self.db, _cand(), self.session_id)
        update_association(self.db, a, a)
        count = get_connection(self.db).execute("SELECT COUNT(*) FROM associations").fetchone()[0]
        self.assertEqual(count, 0)

class TestGetters(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)
        self.session_id = _open_session(self.db)

    def test_get_memory_returns_dict(self):
        mid = save_memory(self.db, _cand(), self.session_id)
        mem = get_memory(self.db, mid)
        self.assertIsNotNone(mem); self.assertEqual(mem["id"], mid)

    def test_get_memory_nonexistent_returns_none(self):
        self.assertIsNone(get_memory(self.db, 9999))

    def test_get_active_excludes_archived(self):
        mid_active = save_memory(self.db, _cand(content="Active memory about user goals and objectives."), self.session_id)
        conn = get_connection(self.db)
        with conn:
            conn.execute("INSERT INTO memories (type,source,content,status,created_at,last_accessed) VALUES ('SEMANTIC','USER_STATED','Archived memory here','ARCHIVED','2024-01-01','2024-01-01')")
        results = get_active_memories(self.db)
        ids = [m["id"] for m in results]
        self.assertIn(mid_active, ids)
        for m in results: self.assertEqual(m["status"], "ACTIVE")

if __name__ == "__main__": unittest.main()
