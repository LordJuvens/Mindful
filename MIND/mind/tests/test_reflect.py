"""Tests for reading model answers and comparing beliefs during reflection."""
import unittest
from unittest.mock import patch

from mind.memory import reflect


class ParseJsonObjectsTest(unittest.TestCase):
    def names(self, raw):
        return [x["pattern"] for x in reflect.parse_json_objects(raw, "pattern")]

    def test_plain_and_fenced(self):
        self.assertEqual(self.names('[{"pattern": "a"}]'), ["a"])
        self.assertEqual(self.names('```json\n[{"pattern": "a"}]\n```'), ["a"])

    def test_several_arrays_or_objects(self):
        self.assertEqual(self.names('[{"pattern": "a"}]\n[{"pattern": "b"}]'), ["a", "b"])
        self.assertEqual(self.names('{"pattern": "a"}\n{"pattern": "b"}'), ["a", "b"])

    def test_cut_off_keeps_complete_objects(self):
        self.assertEqual(self.names('[{"pattern": "a"}, {"pattern": "b'), ["a"])

    def test_nothing_usable(self):
        self.assertEqual(self.names("[]"), [])
        self.assertEqual(self.names("No patterns found."), [])


class DetectContradictionsTest(unittest.TestCase):
    def test_each_stored_belief_is_embedded_once(self):
        new = [{"content": f"[BELIEF] new {i}"} for i in range(3)]
        old = [{"content": f"[BELIEF] old {i}"} for i in range(4)]
        with patch.object(reflect, "embed", return_value=[1.0]) as embed, \
                patch.object(reflect, "call_reflection_model", return_value="YES they clash"):
            found = reflect.detect_contradictions(new, old)
        self.assertEqual(embed.call_count, 7)
        self.assertEqual(len(found), 12)


if __name__ == "__main__":
    unittest.main()
