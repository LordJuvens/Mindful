"""
test_schema.py — Tests for mind.core.schema (unittest version)
"""

import os, sys, sqlite3, tempfile, unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db

EXPECTED_TABLES = {"sessions","memories","memory_embeddings","associations","audit_log","procedural"}
EXPECTED_INDEXES = {"idx_memories_status","idx_memories_type","idx_memories_source","idx_memories_session_id","idx_memories_decay_score"}

class TestSchema(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")

    def test_tables_created(self):
        initialise_db(self.db_path)
        conn = get_connection(self.db_path)
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        conn.close()
        names = {r["name"] for r in rows}
        self.assertTrue(EXPECTED_TABLES.issubset(names), f"Missing: {EXPECTED_TABLES - names}")

    def test_indexes_created(self):
        initialise_db(self.db_path)
        conn = get_connection(self.db_path)
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        conn.close()
        names = {r["name"] for r in rows}
        self.assertTrue(EXPECTED_INDEXES.issubset(names), f"Missing: {EXPECTED_INDEXES - names}")

    def test_row_factory(self):
        initialise_db(self.db_path)
        conn = get_connection(self.db_path)
        conn.execute("INSERT INTO sessions (started_at) VALUES ('2024-01-01T00:00:00+00:00')")
        conn.commit()
        row = conn.execute("SELECT * FROM sessions").fetchone()
        conn.close()
        self.assertEqual(row["started_at"], "2024-01-01T00:00:00+00:00")

    def test_idempotent(self):
        initialise_db(self.db_path)
        initialise_db(self.db_path)
        conn = get_connection(self.db_path)
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        conn.close()
        names = [r["name"] for r in rows]
        self.assertEqual(len(names), len(set(names)))

    def test_foreign_keys_enforced(self):
        initialise_db(self.db_path)
        conn = get_connection(self.db_path)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO memories (type,source,content,created_at,last_accessed,session_id) VALUES ('SEMANTIC','USER_STATED','test','2024-01-01','2024-01-01',9999)")
            conn.commit()
        conn.close()

if __name__ == "__main__": unittest.main()
