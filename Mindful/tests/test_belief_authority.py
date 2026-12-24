"""Y2: narrow reversible prompt privilege for the owner's own affect statements.

Offline fixtures only; temporary databases and scripted embeddings.
"""
import copy
import os
import tempfile
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from mindful.companion import personality as p
from mindful.core import needs
from mindful.soma import being
from mindful.memory import belief_authority as a, bridge as bridge_mod, corrections, recall
from mind.core import schema
from mind.memory import store


def owner(text, source="USER_STATED", **changes):
    return {"source":source, "type":"EPISODIC", "content":"2026-01-01 12:00 [user] "+text, **changes}


def guess(text, source="SYSTEM_INFERRED", **changes):
    return {"source":source, "type":"BELIEF", "content":"[BELIEF] "+text, "confidence":0.99, **changes}


def preference(query, fact, belief):
    stated=a.owner_statement(fact)
    return a.omit(guess(belief), a.query_scope(query), frozenset([stated]) if stated else frozenset())


def notes(query, relevant, recent, messages=None, *, current=None, adaptive=True):
    messages = messages if messages is not None else [{"role":"user","content":query}]
    told={p._bare(m["content"]) for m in messages}
    return p._authoritative_memory_notes(relevant, recent, messages, told, query,
                                        current=query if current is None else current, adaptive=adaptive)


class RuleTest(unittest.TestCase):
    def test_owner_precedes_opposite_guess_on_exact_target_or_category(self):
        for query, fact, belief in (
            ("Which music do I like?", "I cannot stand loud rock music", "The user loves loud rock music"),
            ("Which soup do I like?", "I hate lentil soup", "The owner enjoys lentil soup"),
            ("Do I like jazz?", "I love jazz", "The user hates jazz"),
            ("Do I love spicy noodles?", "I don't like spicy noodles", "User likes spicy noodles"),
            ("Do I like the colour red?", "I now like the colour red", "The user dislikes colour red"),
            ("Am I afraid of heights?", "I am not afraid of heights", "The user fears heights"),
            ("Do I fear spiders?", "I fear spiders", "The owner does not fear spiders"),
            ("How do I feel about the sea?", "I love swimming in the sea", "The user is afraid of the sea"),
            ("How do I feel about forests?", "I enjoy hiking in forests", "User fears forests"),
            ("I dislike jazz", "I dislike jazz", "The user loves jazz"),
        ):
            with self.subTest(query=query,fact=fact,belief=belief):
                self.assertTrue(preference(query,fact,belief))

    def test_unrelated_or_compatible_beliefs_not_suppressed(self):
        for query, fact, belief in (
            ("Which music do I like?", "I cannot stand loud rock music", "The user loves classical music"),
            ("Which music do I like?", "I love rock climbing", "The user hates rock music"),
            ("Which food do I like?", "I hate lentil soup", "The owner enjoys lentil soup"),  # no food taxonomy
            ("Which music do I like?", "I cannot stand loud rock music", "The user loves rock music"),
            ("Which music do I like?", "I love jazz music", "The user enjoys jazz music"),
            ("Which editor do I use?", "I cannot stand loud rock music", "The user loves loud rock music"),
            ("What did I like before?", "I hate jazz", "The user loves jazz"),
            ("How did I feel about the sea?", "I love swimming in the sea", "The user is afraid of the sea"),
            ("Am I afraid of the sea?", "I love swimming in the sea", "The user is afraid of the sea"),
            ("Do I love hiking in forests?", "I enjoy hiking in forests", "The user is afraid of forests"),
            ("How do I feel about forests?", "I do not fear forests", "The user dislikes forests"),
            ("Which music do I like?", "My sister cannot stand loud rock music", "The user loves loud rock music"),
            ("Which music do I like?", "I cannot stand loud rock music in the morning", "The user loves loud rock music"),
            ("Which music do I like?", "I cannot stand loud rock music, but my sister loves it", "The user loves loud rock music"),
            ("Which music do I like?", "I said 'I hate loud rock music' as a joke", "The user loves loud rock music"),
            ("Which music do I like?", "I might hate loud rock music", "The user loves loud rock music"),
            ("Which music do I like?", "I used to hate loud rock music", "The user loves loud rock music"),
        ):
            with self.subTest(query=query,fact=fact,belief=belief):
                self.assertFalse(preference(query,fact,belief))

    def test_source_and_type_not_text_establish_guess_and_owner(self):
        q="Do I like jazz?"
        fact=owner("I hate jazz")
        belief=guess("The user likes jazz")
        for changed in (
            {**fact,"source":"SYSTEM_INFERRED"},
            {**fact,"source":"SELF_NOTED"},
            {**fact,"source":"VISUAL_OBSERVATION"},
            {**fact,"content":"2026-01-01 12:00 [companion] I hate jazz"},
            {**fact,"content":None},
        ):
            self.assertFalse(notes(q,[changed,belief],[])[2](belief))
        _,_,omit=notes(q,[fact,belief],[])
        for changed in ({**belief,"type":"EPISODIC"},{**belief,"source":"USER_STATED"},
                        {**belief,"source":"VISUAL_OBSERVATION"},{**belief,"content":None},{}):
            self.assertFalse(omit(changed))

    def test_ambiguous_visible_owner_claims_kept(self):
        q="Which music do I like?"
        belief=guess("The user loves jazz music")
        both=[owner("I hate jazz music"),owner("I love jazz music")]
        self.assertFalse(notes(q,both+[belief],[])[2](belief))
        sea=guess("User fears the sea")
        self.assertFalse(notes("How do I feel about the sea?",
                               [owner("I love swimming in the sea"),owner("I am afraid of the sea"),sea],[])[2](sea))
        self.assertFalse(notes("How do I feel about the sea?",
                               [owner("I love swimming in the sea"),owner("I hate the sea"),sea],[])[2](sea))

    def test_exact_owner_evidence_in_relevant_recent_or_current_text(self):
        fact=owner("I hate jazz");belief=guess("The user likes jazz")
        q="Do I like jazz?"
        for relevant,recent in (([fact,belief],[belief]),([belief],[fact,belief])):
            before=copy.deepcopy((relevant,recent))
            r,s,omit=notes(q,relevant,recent)
            self.assertIn("I hate jazz",r+s)
            self.assertNotIn("The user likes jazz",r+s)
            self.assertTrue(omit(belief))
            self.assertEqual((relevant,recent),before)
        q="I hate jazz"
        r,s,omit=notes(q,[owner("I love jazz"),belief],[belief])
        self.assertTrue(omit(belief))
        self.assertNotIn("The user likes jazz",r+s)
        self.assertFalse(notes(q,[fact,belief],[],current="")[2](belief))

    def test_no_authority_from_clipped_unshown_or_assistant_only(self):
        fact=owner("I hate jazz");belief=guess("User likes jazz")
        q="Do I like jazz?"
        # The ninth row cannot reach the mature relevant notes or count as
        # authority merely because the search returned it.
        filler=[owner(f"I know item {i}") for i in range(7)]
        r,s,omit=notes(q,[belief,*filler,fact],[])
        self.assertNotIn("I hate jazz",r+s);self.assertFalse(omit(belief))
        self.assertIn("User likes jazz",r+s)
        # Exact text deduplicated against an assistant/system message is not
        # equivalent to the owner having said it in the final prompt.
        for role in ("assistant","system"):
            msgs=[{"role":role,"content":"I hate jazz"},{"role":"user","content":q}]
            self.assertFalse(notes(q,[fact,belief],[],messages=msgs)[2](belief))
        msgs=[{"role":"user","content":"I hate jazz"},{"role":"user","content":q}]
        self.assertTrue(notes(q,[fact,belief],[],messages=msgs)[2](belief))

    def test_guesses_kept_if_rerender_crowds_out_authoritative_fact(self):
        # Adversarial future formatter: once the guess is gone it admits
        # more large rows, cutting the owner fact. Revert that suppression.
        q="Do I like jazz?"
        fact=owner("I hate jazz");belief=guess("User likes jazz")
        def format_rows(rows,**kwargs):
            if not rows:return ""
            if belief in rows:return "  \u2022 "+fact["content"]+"\n  \u2022 "+belief["content"]
            return "  \u2022 "+fact["content"][:-2]
        with patch.object(p,"_format_memories",side_effect=format_rows):
            r,s,omit=notes(q,[fact,belief],[])
        self.assertIn(fact["content"],r)
        self.assertIn(belief["content"],r)
        self.assertFalse(omit(belief))

    def test_budget_and_order_preserved_after_filter(self):
        q="Which music do I like?"
        fact=owner("I hate jazz music")
        bad=guess("User loves jazz music")
        good=guess("User loves classical music")
        others=[owner(f"I recorded topic {i} "+"x"*390) for i in range(10)]
        relevant=[bad,fact,good,*others]
        before=copy.deepcopy(relevant)
        r,s,omit=notes(q,relevant,[bad,good])
        self.assertTrue(omit(bad));self.assertFalse(omit(good))
        self.assertIn("I hate jazz music",r)
        self.assertIn("User loves classical music",r)
        self.assertNotIn("User loves jazz music",r+s)
        self.assertLessEqual(len(r),1200)
        self.assertLessEqual(len(r.splitlines()),8)
        self.assertLessEqual(len(s.splitlines()),6)
        self.assertEqual(relevant,before)


class BridgeTest(unittest.TestCase):
    FACT="I cannot stand loud rock music"
    GUESS="The user loves loud rock music"
    QUERY="Which music do I like?"

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mind_db=os.path.join(tmp.name,"mind.db")
        self.own_db=os.path.join(tmp.name,"own.db")
        schema.initialise_db(self.mind_db)
        self.book=corrections.Corrections(self.own_db)
        from mind.retrieval import retriever
        for patcher in (
            patch.object(corrections,"_instance",self.book),
            patch.object(store,"embed",return_value=[1.0,0.0]),
            patch.object(retriever,"embed",return_value=[1.0,0.0]),
            patch.object(needs,"get",return_value=None),
            patch.object(being,"prompt_text",return_value=""),
            patch.object(being,"question_text",return_value=""),
            patch.object(p,"_call_ollama_simple",side_effect=AssertionError("model called")),
            patch.object(p,"llm_post",side_effect=AssertionError("model called")),
            patch.object(p,"detect_urls",return_value=[]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        recall.forget();self.addCleanup(recall.forget)
        self.addCleanup(p.clear_history)
        self.open()
        self.guess_id=self.bridge._save("[BELIEF] "+self.GUESS,"BELIEF","SYSTEM_INFERRED",0.99)
        self.fact_id=self.bridge._save(self.FACT,"SEMANTIC","USER_STATED",0.51)
        self.assertIsNotNone(self.fact_id);self.assertIsNotNone(self.guess_id)

    def open(self):
        self.bridge=bridge_mod.MINDBridge.__new__(bridge_mod.MINDBridge)
        self.bridge._db_path,self.bridge._session_id,self.bridge._memories_since_reflect=self.mind_db,None,0
        self.bridge._open_session()

    def prompt(self,query=None):
        state=SimpleNamespace(get=lambda: {"xp_total":20000,"is_hatched":1,"name":"Testling","mood":"content","fatigue":0},
                              can=lambda capability:False)
        p.clear_history()
        query=query or self.QUERY
        context=p._build_response_context(query,state,self.bridge,[],{"name":"test","description":"","traits":[]})
        return "\n".join([context["system_prompt"],*(m["content"] for m in context["messages"])])

    def test_actual_bridge_filters_all_prompt_surfaces_but_never_mutates_database(self):
        self.assertIn(self.GUESS," ".join(r["content"] for r in self.bridge.get_beliefs()))
        self.assertIn(self.GUESS," ".join(r["content"] for r in self.bridge.retrieve_recent(10)))
        self.assertIn(self.GUESS," ".join(r["content"] for r in self.bridge.retrieve_for_context(self.QUERY)))
        prompt=self.prompt()
        self.assertIn(self.FACT,prompt)
        self.assertNotIn(self.GUESS,prompt)
        self.assertIn(self.GUESS,self.prompt("Which music did I like before?"))
        self.book=corrections._instance=corrections.Corrections(self.own_db)
        self.open()
        self.assertNotIn(self.GUESS,self.prompt())
        with closing(schema.get_connection(self.mind_db)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM memories WHERE status='ACTIVE'").fetchone()[0],2)

    def test_accumulated_belief_limit_refills_from_next_unrelated_guesses(self):
        for i in range(6):
            self.bridge._save(f"[BELIEF] The user likes topic {i}","BELIEF","SYSTEM_INFERRED",0.9-i*0.01)
        prompt=self.prompt()
        self.assertIn(self.FACT,prompt)
        self.assertNotIn(self.GUESS,prompt)
        understanding=prompt.split("[Accumulated understanding:\n",1)[1].split("]",1)[0]
        self.assertEqual(sum(line.startswith("  * ") for line in understanding.splitlines()),5)
        for i in range(5):self.assertIn(f"The user likes topic {i}",understanding)
        self.assertNotIn("The user likes topic 5",understanding)

    def test_correction_of_evidence_and_undo_is_reversible(self):
        number=self.book.add(self.FACT)["id"]
        self.bridge.apply_corrections()
        prompt=self.prompt()
        self.assertNotIn(self.FACT,prompt);self.assertIn(self.GUESS,prompt)
        self.book.undo(number);self.bridge.apply_corrections()
        prompt=self.prompt()
        self.assertIn(self.FACT,prompt);self.assertNotIn(self.GUESS,prompt)

    def test_erased_owner_evidence_cannot_hide_a_remaining_guess(self):
        journal=self.bridge.erasure()
        self.assertEqual(journal.start("synthetic owner evidence",journal.scope({self.fact_id}),None).status,"done")
        prompt=self.prompt()
        self.assertNotIn(self.FACT,prompt)
        self.assertIn(self.GUESS,prompt)
        self.assertIn(self.GUESS," ".join(r["content"] for r in self.bridge.get_beliefs()))

    def test_reversed_recency_and_confidence_does_not_override_owner(self):
        old="I love swimming in the sea";new="The user is afraid of the sea"
        self.bridge._save(old,"SEMANTIC","USER_STATED",0.5)
        self.bridge._save("[BELIEF] "+new,"BELIEF","SYSTEM_INFERRED",0.99)
        prompt=self.prompt("How do I feel about the sea?")
        self.assertIn(old,prompt);self.assertNotIn(new,prompt)
        self.assertIn(new,self.prompt("Am I afraid of the sea?"))


if __name__=="__main__":
    unittest.main()