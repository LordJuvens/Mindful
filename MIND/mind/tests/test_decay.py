"""
test_decay.py — Tests for mind.memory.decay (unittest version)
"""
import math, os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.memory.decay import apply_decay, _apply_formula, _get_rate

def _insert(db_path, mem_type, source, status="ACTIVE", decay_score=1.0, days_ago=0):
    last = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
    conn = get_connection(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO memories (type,source,content,decay_score,status,created_at,last_accessed) VALUES (?,?,'Test memory content',?,?,?,?)",
            (mem_type, source, decay_score, status, last, last))
        return cursor.lastrowid

class TestFormula(unittest.TestCase):
    def test_no_time(self):
        self.assertAlmostEqual(_apply_formula(1.0, 0.1, 0), 1.0, places=9)
    def test_decreases(self):
        s = _apply_formula(1.0, 0.1, 1)
        self.assertLess(s, 1.0); self.assertGreater(s, 0.0)
    def test_ebbinghaus(self):
        expected = 0.8 * math.exp(-0.2 * 10)
        self.assertAlmostEqual(_apply_formula(0.8, 0.2, 10), expected, places=9)
    def test_rate_identity(self): self.assertEqual(_get_rate("IDENTITY","USER_STATED"), 0.0)
    def test_rate_schema(self): self.assertEqual(_get_rate("SCHEMA","SYSTEM_INFERRED"), 0.05)
    def test_rate_user_stated(self): self.assertEqual(_get_rate("SEMANTIC","USER_STATED"), 0.1)
    def test_rate_system_inferred(self): self.assertEqual(_get_rate("SEMANTIC","SYSTEM_INFERRED"), 0.2)

class TestApplyDecay(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_identity_never_touched(self):
        mid = _insert(self.db, "IDENTITY", "USER_STATED", days_ago=365)
        conn = get_connection(self.db)
        before = conn.execute("SELECT decay_score,status FROM memories WHERE id=?", (mid,)).fetchone()
        apply_decay(self.db)
        after = conn.execute("SELECT decay_score,status FROM memories WHERE id=?", (mid,)).fetchone()
        conn.close()
        self.assertEqual(before["decay_score"], after["decay_score"])
        self.assertEqual(before["status"], after["status"])

    def test_active_to_archived(self):
        # SYSTEM_INFERRED rate=0.2, days=10: 1.0*e^(-2) ≈ 0.135 < 0.3 → ARCHIVED
        mid = _insert(self.db, "SEMANTIC", "SYSTEM_INFERRED", days_ago=10)
        apply_decay(self.db)
        row = get_connection(self.db).execute("SELECT status FROM memories WHERE id=?", (mid,)).fetchone()
        self.assertEqual(row["status"], "ARCHIVED")

    def test_archived_to_deleted(self):
        mid = _insert(self.db, "SEMANTIC", "SYSTEM_INFERRED", "ARCHIVED", 0.09, 0)
        apply_decay(self.db)
        row = get_connection(self.db).execute("SELECT status FROM memories WHERE id=?", (mid,)).fetchone()
        self.assertEqual(row["status"], "DELETED")

    def test_user_stated_archived_never_deleted(self):
        mid = _insert(self.db, "SEMANTIC", "USER_STATED", "ARCHIVED", 0.05, 0)
        apply_decay(self.db)
        row = get_connection(self.db).execute("SELECT status FROM memories WHERE id=?", (mid,)).fetchone()
        self.assertEqual(row["status"], "ARCHIVED")

    def test_returns_counts(self):
        _insert(self.db, "SEMANTIC", "SYSTEM_INFERRED", days_ago=10)
        result = apply_decay(self.db)
        self.assertIn("archived", result)
        self.assertIn("deleted", result)
        self.assertIn("untouched", result)

    def test_score_decreases(self):
        mid = _insert(self.db, "SEMANTIC", "USER_STATED", days_ago=30)
        apply_decay(self.db)
        row = get_connection(self.db).execute("SELECT decay_score FROM memories WHERE id=?", (mid,)).fetchone()
        self.assertLess(row["decay_score"], 1.0)

if __name__ == "__main__": unittest.main()
