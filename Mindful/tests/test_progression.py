"""Pure staged policy checks: no companion database, model, UI or wall clock."""
import sys
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mindful.core import progression as p

GEN = "ab" * 16
NEW = "cd" * 16
START = date(2026, 12, 24)


def event(state, day, kind=p.Kind.CONVERSATION, outcome=p.Outcome.COMPLETE, generation=None):
    stamp = START + timedelta(days=day)
    return p.apply(state, p.Completion(generation or state.generation, stamp, kind, outcome), today=stamp)


class ProgressionTests(unittest.TestCase):
    def test_legacy_migration_preserves_stage_keys_without_fabricated_earning(self):
        self.assertEqual(p.LEGACY_KEYS, ("embryo", "hatchling", "juvenile", "adolescent", "mature", "elder"))
        for i, key in enumerate(p.LEGACY_KEYS):
            with self.subTest(stage=key):
                s = p.migrate(GEN, i, START, origin=START-timedelta(days=2000))
                self.assertEqual(s.legacy_index, i)
                self.assertEqual(p.display_label(s), key.capitalize())
                self.assertEqual(s.meaningful_days, 0)
                self.assertIsNone(s.chapter)
                self.assertEqual(s.eligible, ())
        self.assertEqual(p.migrate(GEN, 4, START).origin, START)

    def test_legacy_floor_is_monotonic_and_independent(self):
        s = p.migrate(GEN, 4, START)
        self.assertEqual(p.keep_legacy_stage(s, 3), s)
        elder = p.keep_legacy_stage(s, 5)
        self.assertEqual(elder.legacy_index, 5)
        self.assertEqual(p.display_label(elder), "Elder")
        self.assertEqual(elder.eligible, ())
        self.assertIsNone(elder.chapter)

    def test_before_adolescence_never_counts(self):
        s = p.migrate(GEN, 2, START)
        self.assertEqual(event(s, 1).reason, "before_adolescence")
        self.assertEqual(event(s, 1).state, s)
        self.assertTrue(event(p.keep_legacy_stage(s, 3), 1).accepted)

    def test_one_day_many_categories_but_no_grind(self):
        s = p.migrate(GEN, 3, START)
        a = event(s, 0)
        self.assertTrue(a.accepted)
        duplicate = event(a.state, 0)
        self.assertFalse(duplicate.accepted)
        self.assertEqual(duplicate.reason, "duplicate_category_day")
        self.assertIs(duplicate.state, a.state)
        b = event(a.state, 0, p.Kind.PREFERENCE)
        self.assertEqual(b.state.meaningful_days, 1)
        self.assertEqual(b.state.category_days[:2], (1, 1))
        c = event(b.state, 1)
        self.assertEqual(c.state.meaningful_days, 2)
        self.assertEqual(c.state.category_days[:2], (2, 1))
        for _ in range(500):
            self.assertEqual(event(c.state, 1).state, c.state)

    def test_untyped_manual_xp_and_background_events_do_not_enter_policy(self):
        for raw in ("manual_xp", "memory", "background_observation", "owner_conversation_completed"):
            with self.assertRaises(ValueError):
                p.Completion(GEN, START, raw, p.Outcome.COMPLETE)
        self.assertRaises(ValueError, p.Completion, GEN, START, p.Kind.CONVERSATION, "complete")
        self.assertRaises(ValueError, p.apply, p.migrate(GEN, 3, START), {"kind": "conversation"}, today=START)

    def test_failed_cancelled_wrong_generation_replayed_future_day_and_rollback(self):
        s = event(p.migrate(GEN, 3, START), 5).state
        for status in (p.Outcome.FAILED, p.Outcome.CANCELLED):
            result = event(s, 6, outcome=status)
            self.assertEqual(result.reason, "not_completed")
            self.assertIs(result.state, s)
        self.assertEqual(event(s, 6, generation=NEW).reason, "wrong_generation")
        self.assertEqual(event(s, 4).reason, "clock_rollback")
        for day in (4, 7):
            result = p.apply(s, p.Completion(GEN, START+timedelta(days=day), p.Kind.CONVERSATION, p.Outcome.COMPLETE), today=START+timedelta(days=6))
            self.assertEqual(result.reason, "not_current_day")
            self.assertIs(result.state, s)

    def test_tenure_without_days_and_days_without_tenure_do_not_grant(self):
        old = p.migrate(GEN, 5, START, origin=START-timedelta(days=4000))
        self.assertIsNone(event(old, 0).state.chapter)
        s = p.migrate(GEN, 4, START)
        for day in range(12):
            s = event(s, day).state
        self.assertEqual(s.meaningful_days, 12)
        self.assertIsNone(s.chapter)
        result = event(s, 30)
        self.assertEqual(result.chapters_gained, ("apprentice_v1",))
        self.assertEqual(result.eligible_gained, ("chronicle_v1",))
        self.assertEqual(event(result.state, 30).eligible_gained, ())

    def test_legacy_elder_title_is_not_earned_eligibility(self):
        s = p.migrate(GEN, 5, START, origin=START-timedelta(days=2000))
        for day in range(12):
            s = event(s, day).state
        self.assertEqual(s.chapter, "apprentice_v1")
        self.assertEqual(p.display_label(s), "Elder")
        self.assertEqual(s.eligible, ("chronicle_v1",))
        self.assertNotIn("legacy_export_v1", s.eligible)

    def test_counters_and_diversity_are_bounded_and_no_automatic_ranking(self):
        s = p.migrate(GEN, 4, START, origin=START-timedelta(days=3000))
        for day in range(1000):
            s = event(s, day).state
        self.assertEqual(s.meaningful_days, p.MAX_DAYS)
        self.assertEqual(s.category_days, (p.MAX_CATEGORY_DAYS,0,0,0,0,0))
        # Only one category means apprentice even after years and many days.
        self.assertEqual(s.chapter, "apprentice_v1")
        self.assertEqual(s.eligible, ("chronicle_v1",))

    def test_five_year_synthetic_timeline_and_late_eligibilities(self):
        s = p.migrate(GEN, 4, START)
        chapter_gains = []
        ability_gains = []
        used = (p.Kind.CONVERSATION,p.Kind.PREFERENCE,p.Kind.MEMORY_REVIEW,p.Kind.PROJECT_REVIEW)
        for day in range(0,1825,3):
            result = event(s, day, used[(day//3)%len(used)])
            self.assertTrue(result.accepted)
            chapter_gains.extend(result.chapters_gained)
            ability_gains.extend(result.eligible_gained)
            s = result.state
        self.assertEqual(s.chapter, "sage_v1")
        result = event(s, 1825)
        self.assertEqual(result.chapters_gained, ("ancient_v1",))
        chapter_gains.extend(result.chapters_gained)
        ability_gains.extend(result.eligible_gained)
        s = result.state
        self.assertEqual(tuple(chapter_gains),p.CHAPTER_IDS)
        self.assertEqual(len(set(ability_gains)),len(ability_gains))
        self.assertEqual(s.meaningful_days,p.MAX_DAYS)
        self.assertNotIn("ghost_nest_blueprint_v1",s.eligible)
        self.assertNotIn("legacy_export_v1",s.eligible)
        for day in (1826,1827):
            s=event(s,day,p.Kind.MOCK_NEST_REVIEW).state
        self.assertIn("ghost_nest_blueprint_v1",s.eligible)
        for day in (1828,1829):
            s=event(s,day,p.Kind.PROGRESS_REVIEW).state
        self.assertEqual(s.eligible,p.ELIGIBILITY_IDS)
        self.assertEqual(p.display_label(s),"Ancient")

    def test_erasure_purges_pending_evidence_keeps_rank_and_seals_day(self):
        s=p.migrate(GEN,4,START,origin=START-timedelta(days=90))
        for day in range(12): s=event(s,day).state
        self.assertEqual(s.eligible,("chronicle_v1",))
        clean=p.forget_experience(s,today=s.last_day)
        self.assertEqual(clean.chapter,s.chapter)
        self.assertEqual(clean.eligible,s.eligible)
        self.assertEqual(clean.meaningful_days,0)
        self.assertEqual(clean.category_days,(0,)*len(p.KINDS))
        self.assertEqual(event(clean,11,p.Kind.PREFERENCE).reason,"duplicate_category_day")
        self.assertEqual(event(clean,12).state.meaningful_days,1)
        self.assertRaises(ValueError,p.forget_experience,clean,today=START)

    def test_explicit_new_egg_resets_and_rejects_old_generation(self):
        s=p.migrate(GEN,5,START,origin=START-timedelta(days=500))
        for day in range(12):s=event(s,day).state
        self.assertRaises(ValueError,p.reset_to_egg,s,GEN,s.last_day)
        self.assertRaises(ValueError,p.reset_to_egg,s,NEW,START)
        egg=p.reset_to_egg(s,NEW,s.last_day)
        self.assertEqual((egg.legacy_index,egg.meaningful_days,egg.chapter,egg.eligible),(0,0,None,()))
        self.assertEqual(event(egg,12,generation=GEN).reason,"wrong_generation")
        self.assertEqual(event(egg,12).reason,"before_adolescence")

    def test_explicit_progression_reset_retains_legacy_identity_but_clears_earning(self):
        s=p.migrate(GEN,5,START,origin=START-timedelta(days=500))
        for day in range(12):s=event(s,day).state
        self.assertEqual(s.chapter,"apprentice_v1")
        reset=p.reset_progression(s,NEW,s.last_day)
        self.assertEqual(p.display_label(reset),"Elder")
        self.assertEqual((reset.legacy_index,reset.chapter,reset.eligible,reset.meaningful_days),(5,None,(),0))
        self.assertEqual(event(reset,12,generation=GEN).reason,"wrong_generation")
        self.assertRaises(ValueError,p.reset_progression,s,GEN,s.last_day)

    def test_bad_values_and_fake_goals_are_refused(self):
        s=p.migrate(GEN,4,START)
        for change in ({"generation":"fake"},{"version":2},{"last_day":START-timedelta(days=1)},
                       {"legacy_index":6},{"legacy_index":True},{"meaningful_days":999},
                       {"day_bits":p.ALL_DAY_BITS+1},{"category_days":(1,)*len(p.KINDS)},
                       {"meaningful_days":1},{"day_bits":1},
                       {"chapter":"made_up"},{"eligible":("chronicle_v1",)},
                       {"eligible":("unknown_permission",)},{"origin":datetime(2026,12,24)}):
            with self.subTest(change=change),self.assertRaises(ValueError):replace(s,**change)
        self.assertRaises(ValueError,p.migrate,GEN,4,START,origin=START+timedelta(days=1))


if __name__ == "__main__":
    unittest.main()
