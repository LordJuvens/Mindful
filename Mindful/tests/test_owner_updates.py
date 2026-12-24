"""What the owner replaced stays out of a prompt, and nothing else does (Y4).
Throwaway databases, no model, no torch. Run: python -m pytest tests/test_owner_updates.py"""
import os
import sys
import tempfile
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mindful.companion import personality  # noqa: E402
from mindful.core import needs  # noqa: E402
from mindful.soma import being  # noqa: E402
from mindful.memory import bridge as bridge_mod, corrections, recall  # noqa: E402  (bridge makes MIND importable)
from mindful.memory.owner_updates import current, understand  # noqa: E402
from mind.core import schema  # noqa: E402
from mind.memory import store  # noqa: E402


def row(number, text, source="USER_STATED", day=None):
    return {"id": number, "source": source, "content": text, "created_at": f"2026-01-{day or number:02d}T12:00:00.000001+00:00"}


def left(*texts, query="", source="USER_STATED"):
    """The oldest first. Read the other way round and back, the answer is the same."""
    rows = [row(n, text, source) for n, text in enumerate(texts, 1)]
    found = [m["content"] for m in current(rows, query)]
    assert found == [m["content"] for m in reversed(current(rows[::-1], query))]
    return found


class ReplacedTest(unittest.TestCase):
    def test_plain_changes(self):
        for old, new in (
            ("I live in Oslo", "I moved house and live in Bergen"),
            ("I live in Oslo", "I live in Bergen now."),
            ("I currently live in New York", "I've moved house to St.Louis last month!"),
            ("I live in Oslo", "By the way, I moved house from Oslo to Bergen last week"),
            ("I drink tea", "I gave up tea and I drink juice now"),
            ("I drink black tea every morning", "I drink juice now, no more tea"),
            ("I usually drink tea", "I drink juice instead of tea"),
            ("I drink tea", "I switched from tea to juice"),
            ("I drink green tea", "I stopped drinking tea, it\u2019s juice these days"),
            ("I write everything in the editor Vim", "I switched from Vim to Emacs"),
            ("I code in Vim", "I moved from Vim to the editor Emacs"),
            ("My favourite editor is Vim", "My editor is now Emacs"),
        ):
            with self.subTest(old=old, new=new):
                self.assertEqual(left(old, new), [new])

    def test_time_and_speaker_in_front(self):
        old, new = "2026-01-01 12:00 [user] I live in Oslo", "2026-01-02 12:00 [user] I moved house and live in Bergen"
        self.assertEqual(left(old, new), [new])

    def test_a_chain_leaves_only_the_last(self):
        self.assertEqual(left("I drink black tea", "I drink juice now, no more tea", "I stopped with juice, it is milk these days"),
                         ["I stopped with juice, it is milk these days"])

    def test_going_back_to_the_first(self):
        self.assertEqual(left("I live in Oslo", "I moved house and live in Bergen", "I moved house and live in Oslo"), ["I moved house and live in Oslo"])


class KeptTest(unittest.TestCase):
    def test_what_can_both_be_true_or_is_not_understood(self):
        for old, new in (
            ("I drink tea", "I drink juice"),                                       # no change is said
            ("I drink tea", "I drink juice now"),
            ("I drink tea and juice", "I drink milk now, no more tea"),             # more than one thing
            ("I drink tea in the morning", "I drink juice in the evening, no more tea"),
            ("I drink tea", "I drink juice now, no more green tea"),
            ("I drink tea", "I drink juice today instead of tea"),
            ("I live in Oslo", "I live in Norway"),
            ("I live in Oslo", "I live in a small house now"),
            ("I live in Oslo", "I moved to Linux"),
            ("I live in Java", "I switched from Java to Python"),                   # M19: another Java
            ("I live in Java", "I moved from Java to Python"),
            ("I live in Java", "I stopped with Java, it is Python now"),
            ("I live in Java", "I moved from Java to the editor Vim"),
            ("I live in Java", "I drink tea now, no more java"),
            ("I moved from Oslo to Java", "I switched from Java to Python"),
            ("I moved from Oslo to Java", "I drink tea now, no more java"),
            ("I code in Java", "I drink tea now, no more java"),
            ("I live in Oslo", "I moved from Oslo to Bergen"),                      # true, but it looks the same as Java
            ("I live in Oslo", "My sister moved from Oslo to Bergen"),
            ("I live in Oslo", "Maybe I moved from Oslo to Bergen in a dream"),
            ("I live in Oslo", "I moved from Oslo to Bergen but came back"),
            ("I live in Oslo", "I moved house and live in Bergen. Just kidding"),
            ("I live in Oslo", "Should I say I live in Bergen now?"),
            ("I live in Oslo", "My editor is now Emacs"),
            ("I write in Dutch", "My editor is now Emacs"),
            ("I live in Oslo. I am allergic to nuts", "I moved house and live in Bergen"),      # more than what changed
            ("My sister lives in Oslo", "I moved house and live in Bergen"),
        ):
            with self.subTest(old=old, new=new):
                self.assertEqual(left(old, new), [old, new])

    def test_only_the_owner_replaces_and_only_the_owner_is_replaced(self):
        old, new = "I live in Oslo", "I moved house and live in Bergen"
        for source in ("SYSTEM_INFERRED", "SELF_NOTED", "INNER_MONOLOGUE", "VISUAL_OBSERVATION", None):
            with self.subTest(source=source):
                for rows in ([row(1, old), row(2, new, source)], [row(1, old, source), row(2, new)]):
                    self.assertEqual(current(rows), rows)
        for new in ("[companion] " + new, "[BELIEF] " + new, "[inner] " + new):         # also when the source is wrong
            self.assertEqual(left(old, new), [old, new])

    def test_older_words_never_replace_newer_ones(self):
        rows = [row(1, "I moved house and live in Bergen"), row(2, "I live in Oslo")]
        self.assertEqual(current(rows), rows)

    def test_the_time_decides_and_not_the_number(self):
        rows = [row(9, "I live in Oslo", day=1), row(3, "I moved house and live in Bergen", day=2)]
        self.assertEqual(current(rows), rows[1:])

    def test_unknown_time(self):
        for broken in ({"created_at": None}, {"created_at": "now"}, {"id": None}):
            rows = [row(1, "I live in Oslo"), {**row(2, "I moved house and live in Bergen"), **broken}]
            self.assertEqual(current(rows), rows)
        bare = [{"content": "I live in Oslo"}, {}, {"source": "USER_STATED"}, {"source": "USER_STATED", "content": None}]
        self.assertEqual(current(bare), bare)

    def test_a_question_about_the_past(self):
        both = ("I live in Oslo", "I moved house and live in Bergen")
        for query in ("Where did I live?", "Where did I use to live before Bergen?", "What was my previous city?", "Have I ever moved?",
                      "Where was I in 2025?"):
            with self.subTest(query=query):
                self.assertEqual(left(*both, query=query), list(both))
        for query in ("", "Where do I live?", "Do I live in Oslo?"):
            with self.subTest(query=query):
                self.assertEqual(left(*both, query=query), [both[1]])

    def test_input_is_not_changed_and_order_is_kept(self):
        rows = [row(4, "The sky is blue"), row(1, "I live in Oslo"), row(3, "I moved house and live in Bergen"), row(2, "I play chess")]
        before = [dict(m) for m in rows]
        self.assertEqual([m["id"] for m in current(rows)], [4, 3, 2])
        self.assertEqual(rows, before)

    def test_long_text_is_left_alone(self):
        self.assertIsNone(understand("I live in " + "Oslo " * 200))


class BridgeTest(unittest.TestCase):
    """Through the real bridge, MIND's store and Mindful's search."""

    OLD, NEW = "I live in Oslo", "I moved house and live in Bergen"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mind_db, self.own_db = os.path.join(folder.name, "mind.db"), os.path.join(folder.name, "own.db")
        schema.initialise_db(self.mind_db)
        from mind.retrieval import retriever

        def embed(text):                                    # the old one is more like the question
            return [0.8, 0.6] if "Bergen" in text else [1.0, 0.0]

        self.book = corrections.Corrections(self.own_db)
        for p in (patch.object(corrections, "_instance", self.book), patch.object(store, "embed", embed), patch.object(retriever, "embed", embed)):
            p.start()
            self.addCleanup(p.stop)
        recall.forget()
        self.addCleanup(recall.forget)
        self.open()
        self.bridge.store_conversation(self.OLD, "Noted.")
        self.bridge.store_conversation(self.NEW, "How nice.")

    def open(self):
        self.bridge = bridge_mod.MINDBridge.__new__(bridge_mod.MINDBridge)
        self.bridge._db_path, self.bridge._session_id, self.bridge._memories_since_reflect = self.mind_db, None, 0
        self.bridge._open_session()

    def shown(self, query="Where do I live?"):
        """(found by a search, among the recent ones): which of the two are there."""
        return tuple("".join(name for name, text in (("old ", self.OLD), ("new", self.NEW)) if any(m["content"].endswith(text) for m in rows))
                     for rows in (self.bridge.retrieve_for_context(query), self.bridge.retrieve_recent(10)))

    def test_replaced_in_a_search_and_among_recent_ones(self):
        self.assertEqual(self.shown(), ("new", "new"))
        self.assertEqual(self.shown("Where did I live?")[0], "old new")

    def test_nothing_is_removed_from_the_database(self):
        self.shown()
        self.assertEqual(len(self.bridge.get_all_memories()), 4)
        with closing(schema.get_connection(self.mind_db)) as c:
            self.assertEqual([tuple(r) for r in c.execute("SELECT status, COUNT(*) FROM memories GROUP BY status")], [("ACTIVE", 4)])

    def test_after_a_restart(self):
        self.book = corrections._instance = corrections.Corrections(self.own_db)
        self.open()
        self.assertEqual(self.shown(), ("new", "new"))

    def test_a_corrected_change_replaces_nothing_until_it_is_undone(self):
        number = self.book.add(self.NEW)["id"]
        self.bridge.apply_corrections()
        self.assertEqual(self.shown(), ("old ", "old "))
        self.book.undo(number)
        self.bridge.apply_corrections()
        self.assertEqual(self.shown(), ("new", "new"))

    def test_an_erased_change_replaces_nothing(self):
        with closing(schema.get_connection(self.mind_db)) as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM memories WHERE content LIKE '%Bergen%'")]
        journal = self.bridge.erasure()
        self.assertEqual(journal.start("test", journal.scope(ids), None).status, "done")
        self.assertEqual(self.shown(), ("old ", "old "))
        self.assertEqual(self.in_prompt("Where do I live?", unfound=self.NEW), "old ")

    def in_prompt(self, query, unfound):
        """Which of the two the model gets, when the search misses one of them.
        The recent ones hold both."""
        text = self.prompt(query, unfound=(unfound,))
        return "".join(name for name, wanted in (("old ", self.OLD), ("new", self.NEW)) if wanted in text)

    def prompt(self, query, unfound=(), not_recent=()):
        """The real prompt, when these are missing from the search or the recent ones."""
        def without(read, missing):
            return lambda *args, **kwargs: [m for m in read(*args, **kwargs) if not m["content"].endswith(tuple(missing))]

        state = SimpleNamespace(get=lambda: {"xp_total": 20000, "is_hatched": 1, "name": "Testling", "mood": "content", "fatigue": 0},
                                can=lambda capability: False)
        personality.clear_history()
        with (patch.object(recall, "retrieve", without(recall.retrieve, unfound)),
              patch.object(store, "get_active_memories", without(store.get_active_memories, not_recent)),
              patch.object(needs, "get", lambda: None), patch.object(being, "prompt_text", lambda: ""), patch.object(being, "question_text", lambda: "")):
            text = personality._build_response_context(query, state, self.bridge, [], {"name": "test", "description": "", "traits": []})["system_prompt"]
        self.assertIn("[Relevant memories", text)
        return text

    def test_a_chain_spread_over_both_parts_of_the_prompt(self):
        """M22: every way to divide coffee, tea and cocoa. Tea is what ends coffee,
        also when it is replaced itself."""
        chain = ("I drink black coffee every morning", "I drink green tea now, no more coffee", "I stopped with tea, it is cocoa these days")
        for text in chain:
            self.bridge.store_conversation(text, "Noted.")
        for found in range(1, 7):                               # as bits: which of the three the search finds
            unfound = [text for n, text in enumerate(chain) if not found >> n & 1]
            not_recent = [text for text in chain if text not in unfound]
            for query, expected in (("What do I drink?", [chain[2]]), ("What did I drink before?", list(chain))):
                with self.subTest(found=not_recent, query=query):
                    prompt = self.prompt(query, unfound, not_recent)
                    self.assertEqual([text for text in chain if text in prompt], expected)

    def test_both_parts_of_the_prompt_are_compared_together(self):
        """M18: the search finds only the old one, the new one is a recent one."""
        self.assertEqual(self.in_prompt("Where do I live?", unfound=self.NEW), "new")

    def test_the_past_in_both_parts_of_the_prompt(self):
        """M20, whichever of the two the search misses."""
        for unfound in (self.OLD, self.NEW):
            self.assertEqual(self.in_prompt("Where did I live?", unfound), "old new")

    def test_repeats_leave_room_in_the_prompt(self):
        """Y13: said twelve times, all more like the question than the new home."""
        kettle = "I like my green kettle " + "very much " * 20
        for _ in range(12):
            self.bridge.store_conversation(kettle, "Noted.")
        rows = self.bridge.retrieve_for_context("Where do I live?")
        self.assertEqual(sum("kettle" in m["content"] for m in rows), 1)
        prompt = self.prompt("Where do I live?", not_recent=(self.NEW,))
        self.assertIn(self.NEW, prompt)
        self.assertEqual(prompt.count("green kettle"), 1)
        self.assertLessEqual(len(personality._format_memories(rows, adaptive=True)), 1200)

    def test_going_back_to_what_it_was(self):
        """Y13: coffee, tea, coffee. The newest repeat is the one that is compared."""
        coffee, tea = "I drink coffee now, no more tea", "I drink tea now, no more coffee"
        for text in (coffee, tea, coffee):
            self.bridge.store_conversation(text, "Noted.")
        said = [m["content"].split("[user] ")[-1] for m in self.bridge.retrieve_for_context("What do I drink?")]
        self.assertEqual((said.count(coffee), said.count(tea)), (1, 0))

    def test_the_prompt_after_a_correction(self):
        """M21: the older one is back, and what was corrected doesn't show."""
        self.book.add(self.NEW)
        self.bridge.apply_corrections()
        self.assertEqual(self.in_prompt("Where do I live?", unfound=self.NEW), "old ")


if __name__ == "__main__":
    unittest.main()
