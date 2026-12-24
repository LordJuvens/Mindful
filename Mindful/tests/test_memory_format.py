"""Bounded rendering of already retrieved memories; no models or databases."""
import unittest
from mindful.companion import personality as p


class FormatTest(unittest.TestCase):
    def test_eight_facts_in_rank_order(self):
        rows = [{"content": f"family fact {i}"} for i in range(10)]
        text = p._format_memories(rows, adaptive=True)
        self.assertEqual([x.removeprefix("  \u2022 ") for x in text.splitlines()], [f"family fact {i}" for i in range(8)])

    def test_short_rows_release_space_to_recipe(self):
        recipe = "a" * 225 + " cardamom"
        rows = [{"content": recipe}] + [{"content": str(i) * 60} for i in range(7)]
        text = p._format_memories(rows, adaptive=True)
        self.assertIn(recipe, text)
        self.assertEqual(len(text.splitlines()), 8)
        self.assertLessEqual(len(text), 1200)

    def test_long_rows_share_budget_fairly(self):
        rows = [{"content": str(i) * 500} for i in range(8)]
        lines = p._format_memories(rows, adaptive=True).splitlines()
        values = [line.removeprefix("  \u2022 ") for line in lines]
        self.assertEqual(len(lines), 8)
        self.assertLessEqual(len("\n".join(lines)), 1200)
        self.assertLessEqual(max(map(len, values)) - min(map(len, values)), 1)
        self.assertEqual([v[0] for v in values], list("01234567"))

    def test_single_memory_and_embedded_metadata(self):
        raw = "2026-01-01 12:00 [user] " + "x" * 500
        text = p._format_memories([{"content": raw}], adaptive=True)
        self.assertEqual(text.removeprefix("  \u2022 "), raw[:400])

    def test_empty_and_missing(self):
        for rows in ([], [{}], [{"content": ""}]):
            self.assertEqual(p._format_memories(rows, adaptive=True), "")
        self.assertEqual(p._format_memories([{}, {"content": "one fact"}], adaptive=True), "  \u2022 one fact")

    def test_default_preserves_legacy_limits(self):
        rows = [{"content": str(i) * 500} for i in range(8)]
        self.assertEqual(p._format_memories(rows), "\n".join("  \u2022 " + str(i) * 200 for i in range(6)))

    def test_deterministic_without_mutating_input(self):
        rows = [{"content": str(i) * (i * 50 + 10)} for i in range(8)]
        original = [dict(row) for row in rows]
        self.assertEqual(p._format_memories(rows, adaptive=True), p._format_memories(rows, adaptive=True))
        self.assertEqual(rows, original)