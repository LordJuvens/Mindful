"""
test_triggers.py — Tests for mind.memory.triggers (unittest version)
"""
import os, sys, tempfile, unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from mind.tests.stub_setup import install_stubs, setup_env
install_stubs()
setup_env()

from mind.core.schema import get_connection, initialise_db
from mind.memory.triggers import (
    CONFLICT_THRESHOLD,
    DRIFT_SAMPLE_SIZE,
    DRIFT_THRESHOLD,
    MEMORY_THRESHOLD,
    _check_conflict_accumulation,
    _check_memory_threshold,
    _check_semantic_drift,
    _get_state,
    _set_state,
    check_reflection_triggers,
    get_pending_reflection,
    record_reflection_timestamp,
)
from mind.retrieval.embedder import embed, store_embedding


# ── Helpers ────────────────────────────────────────────────────────────────────


def _insert_mem(db_path, content, mem_type="SEMANTIC", status="ACTIVE"):
    conn = get_connection(db_path)
    with conn:
        cursor = conn.execute(
            "INSERT INTO memories (type, source, content, status, created_at, last_accessed) "
            "VALUES (?, 'USER_STATED', ?, ?, '2024-01-01', '2024-01-01')",
            (mem_type, content, status),
        )
        mid = cursor.lastrowid
    # Store embedding so drift check can load it
    store_embedding(db_path, mid, embed(content))
    return mid


# ── Tests: system_state helpers ───────────────────────────────────────────────


class TestStateHelpers(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_get_nonexistent_key_returns_none(self):
        result = _get_state(self.db, "no_such_key")
        self.assertIsNone(result)

    def test_set_and_get_round_trip(self):
        _set_state(self.db, "test_key", "hello")
        self.assertEqual(_get_state(self.db, "test_key"), "hello")

    def test_upsert_overwrites(self):
        _set_state(self.db, "test_key", "first")
        _set_state(self.db, "test_key", "second")
        self.assertEqual(_get_state(self.db, "test_key"), "second")


# ── Tests: memory threshold ────────────────────────────────────────────────────


class TestMemoryThreshold(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_below_threshold_false(self):
        for i in range(MEMORY_THRESHOLD - 1):
            _insert_mem(self.db, f"Memory {i} about various software topics.")
        self.assertFalse(_check_memory_threshold(self.db))

    def test_at_threshold_true(self):
        for i in range(MEMORY_THRESHOLD):
            _insert_mem(self.db, f"Memory {i} about programming techniques.")
        self.assertTrue(_check_memory_threshold(self.db))

    def test_above_threshold_true(self):
        for i in range(MEMORY_THRESHOLD + 5):
            _insert_mem(self.db, f"Memory {i} about technology and coding.")
        self.assertTrue(_check_memory_threshold(self.db))

    def test_identity_memories_excluded(self):
        # IDENTITY memories should not count toward the threshold
        for i in range(MEMORY_THRESHOLD):
            _insert_mem(self.db, f"Identity trait {i}.", mem_type="IDENTITY")
        self.assertFalse(_check_memory_threshold(self.db))

    def test_archived_memories_excluded(self):
        for i in range(MEMORY_THRESHOLD):
            _insert_mem(self.db, f"Archived memory {i}.", status="ARCHIVED")
        self.assertFalse(_check_memory_threshold(self.db))


# ── Tests: conflict accumulation ──────────────────────────────────────────────


class TestConflictAccumulation(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_zero_conflicts_false(self):
        self.assertFalse(_check_conflict_accumulation(self.db, 0))

    def test_increments_and_fires_at_threshold(self):
        # Add one below threshold
        _check_conflict_accumulation(self.db, CONFLICT_THRESHOLD - 1)
        self.assertFalse(_check_conflict_accumulation(self.db, 0))
        # Add one more to reach threshold
        result = _check_conflict_accumulation(self.db, 1)
        self.assertTrue(result)

    def test_exact_threshold_fires(self):
        result = _check_conflict_accumulation(self.db, CONFLICT_THRESHOLD)
        self.assertTrue(result)

    def test_above_threshold_fires(self):
        result = _check_conflict_accumulation(self.db, CONFLICT_THRESHOLD + 2)
        self.assertTrue(result)

    def test_count_persists_across_calls(self):
        _check_conflict_accumulation(self.db, 1)
        _check_conflict_accumulation(self.db, 1)
        stored = _get_state(self.db, "conflict_count")
        self.assertEqual(stored, "2")


# ── Tests: semantic drift ──────────────────────────────────────────────────────


class TestSemanticDrift(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_insufficient_data_returns_false(self):
        # Fewer than 2 * DRIFT_SAMPLE_SIZE memories
        for i in range(DRIFT_SAMPLE_SIZE - 1):
            _insert_mem(self.db, f"Memory about software engineering topic {i}.")
        self.assertFalse(_check_semantic_drift(self.db))

    def test_identical_recent_old_returns_false(self):
        # Only exactly DRIFT_SAMPLE_SIZE memories → recent_ids == old_ids
        for i in range(DRIFT_SAMPLE_SIZE):
            _insert_mem(self.db, f"Memory about consistent topic {i}.")
        result = _check_semantic_drift(self.db)
        # Should return False since recent and old are the same memories
        self.assertFalse(result)

    def test_returns_bool(self):
        for i in range(DRIFT_SAMPLE_SIZE * 2):
            _insert_mem(self.db, f"Memory {i} about software engineering and Python.")
        result = _check_semantic_drift(self.db)
        self.assertIsInstance(result, bool)


# ── Tests: check_reflection_triggers ──────────────────────────────────────────


class TestCheckReflectionTriggers(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_no_triggers_returns_empty_list(self):
        result = check_reflection_triggers(self.db)
        self.assertEqual(result, [])

    def test_memory_threshold_fires(self):
        for i in range(MEMORY_THRESHOLD):
            _insert_mem(self.db, f"Memory {i} about Python and software engineering.")
        result = check_reflection_triggers(self.db)
        self.assertIn("memory_threshold", result)

    def test_conflict_threshold_fires(self):
        result = check_reflection_triggers(self.db, new_conflict_count=CONFLICT_THRESHOLD)
        self.assertIn("conflict_count", result)

    def test_pending_flag_set_on_trigger(self):
        for i in range(MEMORY_THRESHOLD):
            _insert_mem(self.db, f"Memory {i} about machine learning techniques.")
        check_reflection_triggers(self.db)
        self.assertTrue(get_pending_reflection(self.db))

    def test_no_trigger_does_not_set_pending(self):
        check_reflection_triggers(self.db)
        self.assertFalse(get_pending_reflection(self.db))

    def test_multiple_triggers_all_reported(self):
        for i in range(MEMORY_THRESHOLD):
            _insert_mem(self.db, f"Memory {i} about diverse software topics.")
        result = check_reflection_triggers(self.db, new_conflict_count=CONFLICT_THRESHOLD)
        self.assertIn("memory_threshold", result)
        self.assertIn("conflict_count", result)


# ── Tests: record_reflection_timestamp ────────────────────────────────────────


class TestRecordReflectionTimestamp(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_clears_pending_flag(self):
        _set_state(self.db, "pending_reflection", "1")
        record_reflection_timestamp(self.db)
        self.assertFalse(get_pending_reflection(self.db))

    def test_resets_conflict_count(self):
        _set_state(self.db, "conflict_count", "5")
        record_reflection_timestamp(self.db)
        self.assertEqual(_get_state(self.db, "conflict_count"), "0")

    def test_writes_last_reflection_at(self):
        record_reflection_timestamp(self.db)
        val = _get_state(self.db, "last_reflection_at")
        self.assertIsNotNone(val)
        # Should be a valid ISO timestamp
        self.assertIn("T", val)


# ── Tests: get_pending_reflection ─────────────────────────────────────────────


class TestGetPendingReflection(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db = os.path.join(self.tmpdir, "test.db")
        initialise_db(self.db)

    def test_false_when_not_set(self):
        self.assertFalse(get_pending_reflection(self.db))

    def test_true_when_set_to_one(self):
        _set_state(self.db, "pending_reflection", "1")
        self.assertTrue(get_pending_reflection(self.db))

    def test_false_when_set_to_zero(self):
        _set_state(self.db, "pending_reflection", "0")
        self.assertFalse(get_pending_reflection(self.db))


# ── Tests: threshold constants ────────────────────────────────────────────────


class TestThresholdConstants(unittest.TestCase):
    def test_memory_threshold_positive(self):
        self.assertGreater(MEMORY_THRESHOLD, 0)

    def test_conflict_threshold_positive(self):
        self.assertGreater(CONFLICT_THRESHOLD, 0)

    def test_drift_threshold_between_0_and_1(self):
        self.assertGreater(DRIFT_THRESHOLD, 0.0)
        self.assertLess(DRIFT_THRESHOLD, 1.0)

    def test_drift_sample_size_positive(self):
        self.assertGreater(DRIFT_SAMPLE_SIZE, 0)


if __name__ == "__main__":
    unittest.main()
