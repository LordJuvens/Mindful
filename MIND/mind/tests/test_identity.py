"""
test_identity.py — Tests for mind.core.identity (unittest version)
"""
import os, sys, tempfile, unittest
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs(); setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.core.identity import (DEFAULT_CORE, add_focus, get_identity_prompt,
                                  list_identity, load_identity, remove_focus, seed_identity)

class TestIdentity(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_seed_inserts_core(self):
        seed_identity(self.db)
        data = load_identity(self.db)
        self.assertEqual(len(data["core"]), len(DEFAULT_CORE))
        stored = {m["content"] for m in data["core"]}
        for trait in DEFAULT_CORE:
            self.assertIn(trait, stored)

    def test_seed_idempotent(self):
        seed_identity(self.db)
        seed_identity(self.db)
        data = load_identity(self.db)
        self.assertEqual(len(data["core"]), len(DEFAULT_CORE))

    def test_core_decay_score_is_one(self):
        seed_identity(self.db)
        conn = get_connection(self.db)
        rows = conn.execute("SELECT decay_score FROM memories WHERE type='IDENTITY' AND source='USER_STATED'").fetchall()
        conn.close()
        for r in rows:
            self.assertEqual(r["decay_score"], 1.0)

    def test_core_status_active(self):
        seed_identity(self.db)
        conn = get_connection(self.db)
        rows = conn.execute("SELECT status FROM memories WHERE type='IDENTITY' AND source='USER_STATED'").fetchall()
        conn.close()
        for r in rows:
            self.assertEqual(r["status"], "ACTIVE")

    def test_add_focus(self):
        seed_identity(self.db)
        fid = add_focus(self.db, "Building MIND system")
        self.assertIsInstance(fid, int)
        data = load_identity(self.db)
        self.assertIn("Building MIND system", [m["content"] for m in data["focus"]])

    def test_focus_decay_score_is_one(self):
        seed_identity(self.db)
        fid = add_focus(self.db, "Test focus")
        conn = get_connection(self.db)
        row = conn.execute("SELECT decay_score FROM memories WHERE id=?", (fid,)).fetchone()
        conn.close()
        self.assertEqual(row["decay_score"], 1.0)

    def test_remove_focus(self):
        seed_identity(self.db)
        fid = add_focus(self.db, "Temporary focus")
        self.assertTrue(remove_focus(self.db, fid))
        data = load_identity(self.db)
        self.assertNotIn(fid, [m["id"] for m in data["focus"]])

    def test_remove_focus_cannot_remove_core(self):
        seed_identity(self.db)
        conn = get_connection(self.db)
        core_row = conn.execute("SELECT id FROM memories WHERE type='IDENTITY' AND source='USER_STATED' LIMIT 1").fetchone()
        conn.close()
        self.assertFalse(remove_focus(self.db, core_row["id"]))

    def test_remove_focus_nonexistent(self):
        seed_identity(self.db)
        self.assertFalse(remove_focus(self.db, 99999))

    def test_identity_prompt_contains_core(self):
        seed_identity(self.db)
        prompt = get_identity_prompt(self.db)
        for trait in DEFAULT_CORE:
            self.assertIn(trait, prompt)

    def test_identity_prompt_includes_focus(self):
        seed_identity(self.db)
        add_focus(self.db, "Work on MIND project")
        prompt = get_identity_prompt(self.db)
        self.assertIn("Work on MIND project", prompt)

    def test_core_unchanged_after_focus_operations(self):
        seed_identity(self.db)
        original = [m["content"] for m in load_identity(self.db)["core"]]
        fid = add_focus(self.db, "Temporary")
        remove_focus(self.db, fid)
        final = [m["content"] for m in load_identity(self.db)["core"]]
        self.assertEqual(original, final)

if __name__ == "__main__": unittest.main()
