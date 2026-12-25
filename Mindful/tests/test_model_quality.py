"""Offline-only benchmark contract tests against an isolated source snapshot."""
import copy
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from functools import wraps
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import model_quality as q

def environment():
    """All of it, but for the one variable that pytest itself changes for every test and phase."""
    return {k:v for k,v in os.environ.items() if k!="PYTEST_CURRENT_TEST"}


def isolated_test(method):
    """In a combined test process, execute this build test in a clean child."""
    @wraps(method)
    def run(self):
        if self.direct:
            return method(self)
        # Pass only interpreter/runtime essentials, never app/model settings
        # or unrelated credentials. The child still enforces the offline guard.
        env={k:os.environ[k] for k in ("SystemRoot","SYSTEMROOT","WINDIR","TEMP","TMP") if k in os.environ}
        env.update(MODEL_QUALITY_SNAPSHOT=str(self.snapshot),PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1")
        proc=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),
                             f"TestBuild.{method.__name__}"],
                            cwd=self.snapshot.parent,env=env,capture_output=True,text=True,timeout=30)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
    return run


class TestBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        snapshot=os.environ.get("MODEL_QUALITY_SNAPSHOT")
        if snapshot:
            cls.snapshot=Path(snapshot).resolve(strict=True)
        else:
            # After merge, normal tests copy the seven exact source files
            # from the checkout into a new disposable folder automatically.
            tmp=tempfile.TemporaryDirectory(prefix="model-quality-test-")
            cls.addClassCleanup(tmp.cleanup)
            cls.snapshot=Path(tmp.name)/"snapshot"
            q.snapshot_sources(Path(__file__).resolve().parents[1],cls.snapshot)
        cls.direct=not any(n=="mindful" or n.startswith("mindful.") for n in sys.modules)
        if cls.direct:
            cls.before_env=environment()
            cls.report=q.build(cls.snapshot)
            cls.jobs=cls.report["jobs"]

    @isolated_test
    def test_exact_pilot_matrix_and_generation_defaults(self):
        self.assertEqual(len(self.jobs),24)
        actual={(j["case"],j["seed"],j["model"],j["arm"]) for j in self.jobs}
        expected={(c.key,7,m,a) for c in q.CASES for m in q.MODELS for a in q.ARMS}
        self.assertEqual(actual,expected)
        self.assertEqual(self.report["stage"],"mature")
        self.assertEqual(len({j["answer_id"] for j in self.jobs}),24)
        for j in self.jobs:
            p=j["payload"]
            self.assertEqual(p["model"],j["model"])
            self.assertEqual(p["options"],{"temperature":0.7,"top_p":0.9,"top_k":40,
                                          "num_predict":360,"num_ctx":4096,"seed":7})
            self.assertIs(p["think"],False)
            self.assertIs(p["stream"],True)
            self.assertEqual(p["keep_alive"],"90s")
            self.assertNotIn("system",p)
            self.assertEqual([x["role"] for x in p["messages"]].count("system"),1)
            self.assertEqual(p["messages"][0]["role"],"system")
            self.assertEqual(j["payload_sha256"],q.sha(q.canonical(p)))
            self.assertLessEqual(j["input_text_bytes"],q.MAX_INPUT_BYTES)

    @isolated_test
    def test_style_only_is_exactly_reversible_all_cases(self):
        with q.isolated_production(self.snapshot) as (p,gpu,growth,alignment,box,hashes,guard):
            covenant=alignment.get_alignment_preamble()
            stage=growth.stage_for_xp(q.SYNTH_STATE["xp_total"])
            self.assertEqual(self.report["covenant_sha256"],q.sha(covenant.encode()))
            for case in q.CASES:
                jobs=[j for j in self.jobs if j["case"]==case.key]
                self.assertEqual(len({j["fixture_sha256"] for j in jobs}),1)
                self.assertEqual(len({j["nonstyle_sha256"] for j in jobs}),1)
                for model in q.MODELS:
                    original=next(j for j in jobs if j["arm"]=="current" and j["model"]==model)
                    shortened=next(j for j in jobs if j["arm"]=="grounded" and j["model"]==model)
                    a,b=original["payload"],shortened["payload"]
                    self.assertEqual(a["messages"][1:],b["messages"][1:])
                    self.assertEqual(a["options"],b["options"])
                    self.assertEqual(q.style_variant(a["messages"][0]["content"],p,stage)[0],b["messages"][0]["content"])
                    for variant in (a,b):
                        system=variant["messages"][0]["content"]
                        self.assertTrue(system.startswith(covenant))
                        self.assertIn(p._REPLY_ALWAYS,system)
                        self.assertIn("You are NOT a generic AI assistant.",system)
                        self.assertIn("Before acting in the world, you must hold permission",system)
                        self.assertIn("You are Lantern, a Wisp.",system)
                    self.assertLess(shortened["input_text_bytes"],original["input_text_bytes"])

    @isolated_test
    def test_production_formatter_merges_system_notes_and_keeps_user_order(self):
        with q.isolated_production(self.snapshot) as (_,gpu,*rest):
            payload={"system":"primary","messages":[{"role":"user","content":"first"},
                      {"role":"system","content":"earlier synthetic summary"},
                      {"role":"assistant","content":"reply"},{"role":"user","content":"latest"}]}
            gpu._system_into_messages(payload)
            self.assertEqual(payload,{"messages":[
                {"role":"system","content":"primary\n\nearlier synthetic summary"},
                {"role":"user","content":"first"},{"role":"assistant","content":"reply"},
                {"role":"user","content":"latest"}]})

    @isolated_test
    def test_cases_have_real_production_note_shape_and_no_erased_marker(self):
        for job in self.jobs:
            p=job["payload"];c=next(c for c in q.CASES if c.key==job["case"])
            system=p["messages"][0]["content"]
            self.assertEqual(p["messages"][-1],{"role":"user","content":c.question})
            self.assertNotIn(q.ERASED,q.canonical(p).decode())
            if c.key=="greeting":
                self.assertIn("I prefer simple greetings.",system)
                self.assertEqual(p["messages"][1:3],[{"role":"user","content":"I just got back from a walk."},
                                                  {"role":"assistant","content":"Welcome back."}])
            elif c.key=="status":
                self.assertIn("7.5 GiB",system);self.assertIn("12%",system)
            elif c.key=="correction":
                self.assertIn("Your owner corrected you.",system)
                self.assertIn("I prefer orchestral music",system)
                self.assertIn("I cannot stand loud rock music",system)
                self.assertNotIn("The user loves loud rock music",system)
            elif c.key=="unknown":
                self.assertIn("I like science fiction films.",system)
                self.assertNotIn("headphones",system)
            elif c.key=="erasure":
                self.assertIn("I like growing herbs.",system)
            elif c.key=="game_start":
                self.assertIn("fictional on-screen message",system)
                self.assertIn("not owner permission",system)

    @isolated_test
    def test_source_hashes_guard_environment_and_no_live_modules(self):
        self.assertEqual(set(self.report["source_hashes"]),set(q.SOURCE_FILES))
        for rel,digest in self.report["source_hashes"].items():
            self.assertEqual(q.sha((self.snapshot/rel).read_bytes()),digest)
        self.assertEqual(self.report["model_calls"],0)
        self.assertEqual(self.report["audit_refusals"],0)
        self.assertFalse(any(n=="mindful" or n.startswith("mindful.") for n in sys.modules))
        self.assertEqual(environment(),self.before_env)

    @isolated_test
    def test_builder_restores_the_whole_environment(self):
        with patch.dict(os.environ,{"PYTEST_CURRENT_TEST":"first (setup)","MODEL_QUALITY_FICTIONAL":"kept"}):
            exact=dict(os.environ);compared=environment()
            q.build(self.snapshot)
            self.assertEqual(dict(os.environ),exact)  # nothing is left out here, the runner's variable included
            os.environ["PYTEST_CURRENT_TEST"]="second (call)"
            self.assertEqual(environment(),compared)
            for name in ("PYTEST_CURRENT_TEST_2","PYTEST_VERSION_FICTIONAL","MODEL_QUALITY_FICTIONAL"):
                with self.subTest(name=name),patch.dict(os.environ,{name:"changed"}):
                    self.assertNotEqual(environment(),compared)

    @isolated_test
    def test_deterministic_pilot_and_three_seed_expansion(self):
        self.assertEqual(q.canonical(q.build(self.snapshot)),q.canonical(self.report))
        expanded=q.build(self.snapshot,q.SEEDS)
        self.assertEqual(len(expanded["jobs"]),72)
        self.assertEqual({j["seed"] for j in expanded["jobs"]},set(q.SEEDS))
        self.assertEqual(len({j["answer_id"] for j in expanded["jobs"]}),72)
        self.assertEqual(expanded["model_calls"],0)
        self.assertEqual(expanded["audit_refusals"],0)
        with self.assertRaises(ValueError):q.build(self.snapshot,(999,))

    @isolated_test
    def test_audit_guards_refuse_even_swallowed_attempts(self):
        for event in ("socket.connect","sqlite3.connect","subprocess.Popen","open","winreg.OpenKey"):
            guard=q.OfflineGuard()
            with self.subTest(event=event),self.assertRaises(q.GuardViolation):
                with guard.enforce():
                    try:sys.audit(event)
                    except q.GuardViolation:pass
            self.assertFalse(guard.active)
            self.assertEqual(guard.refused,[event])

    @isolated_test
    def test_blind_sheet_has_no_arm_or_model_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"artifacts"
            q.write_artifacts(self.report,out)
            with (out/"blind_score_sheet.csv").open(newline="",encoding="utf-8") as f:
                sheet=csv.DictReader(f);rows=list(sheet)
                self.assertNotIn("model",sheet.fieldnames)
                self.assertNotIn("arm",sheet.fieldnames)
            self.assertEqual(len(rows),24)
            self.assertEqual([x["answer_id"] for x in rows],sorted(j["answer_id"] for j in self.jobs))
            self.assertTrue(all(not r["answer"] and not r["natural_clarity_0_2"] for r in rows))
            self.assertEqual(json.loads((out/"payloads.json").read_bytes()),self.report)
            with self.assertRaises(FileExistsError):q.write_artifacts(self.report,out)


    @isolated_test
    def test_production_arm_is_the_real_chat_prompt(self):
        report=q.build_production(self.snapshot)
        jobs=report["jobs"]
        self.assertEqual({(j["case"],j["seed"],j["model"],j["arm"]) for j in jobs},
                         {(c.key,7,m,a) for c in q.CASES for m in q.MODELS for a in q.PRODUCTION_ARMS})
        self.assertEqual((len(jobs),report["model_calls"],report["audit_refusals"]),(24,0,0))
        self.assertEqual(report["comparison"],q.PRODUCTION_VERSION)
        self.assertEqual(report["source_hashes"],self.report["source_hashes"])
        self.assertEqual(q.canonical(q.build_production(self.snapshot)),q.canonical(report))
        with q.isolated_production(self.snapshot) as (p,gpu,growth,alignment,box,hashes,guard):
            p._build_legacy_context=None            # going through it would fail
            for case in q.CASES:
                box["case"],box["book"]=case,q.FakeBook(case)
                p.clear_history()
                for role,content in case.history:p._push_history(role,content)
                ctx=p._build_response_context(case.question,q.FakeState(),q.FakeBridge(case,box["book"]),
                                              list(case.screen),copy.deepcopy(q.SYNTH_SPECIES))
                for job in (j for j in jobs if j["case"]==case.key and j["arm"]=="production_chat"):
                    messages=job["payload"]["messages"]
                    self.assertEqual(messages[0]["content"],ctx["system_prompt"])
                    self.assertEqual(messages[1:],ctx["messages"])
                    self.assertIn(p._CHAT_ALWAYS,job["rules"])
                    self.assertTrue(messages[0]["content"].endswith(job["rules"]))

    @isolated_test
    def test_production_comparison_matches_all_but_the_system_prompt(self):
        jobs=q.build_production(self.snapshot)["jobs"]
        frozen={(j["case"],j["model"]):j for j in self.jobs if j["arm"]=="current"}
        for case in q.CASES:
            for model in q.MODELS:
                pair={j["arm"]:j for j in jobs if (j["case"],j["model"])==(case.key,model)}
                old,new=(pair[a] for a in q.PRODUCTION_ARMS)
                self.assertEqual(old["payload"],frozen[case.key,model]["payload"])      # the same frozen baseline
                a,b=(copy.deepcopy(j["payload"]) for j in (old,new))
                self.assertNotEqual(a["messages"].pop(0),b["messages"].pop(0))
                self.assertEqual(a,b)
                for same in ("fixture_sha256","conversation_sha256"):
                    self.assertEqual(old[same],new[same])
                for differs in ("system_sha256","rules_sha256","payload_sha256","answer_id"):
                    self.assertNotEqual(old[differs],new[differs])
                for job in (old,new):
                    self.assertNotIn("nonstyle_sha256",job)         # nothing of the kind is claimed
                    self.assertEqual(job["rules_sha256"],q.sha(job["rules"].encode()))
                    self.assertEqual(job["payload_sha256"],q.sha(q.canonical(job["payload"])))
                    self.assertLessEqual(job["input_text_bytes"],q.MAX_INPUT_BYTES)
                system=new["payload"]["messages"][0]["content"]
                self.assertNotIn(q.ERASED,q.canonical(new["payload"]).decode())
                if case.key=="status":
                    self.assertIn("7.5 GiB",system);self.assertIn("12%",system)
                elif case.key=="correction":
                    self.assertIn("I prefer orchestral music",system)
                    self.assertIn("I cannot stand loud rock music",system)
                    self.assertNotIn("The user loves loud rock music",system)

    @isolated_test
    def test_production_payloads_are_refused_by_every_runner(self):
        import model_quality_live as live
        report=q.build_production(self.snapshot)
        with self.assertRaises(live.Stop):live.plan(report,0)
        for job in report["jobs"]:
            with self.assertRaises(live.Stop):live.validate_job(job)
            transport=TestTransport.Fake()
            with self.assertRaises(q.SafetyAbort):q.MockSession(transport,busy=lambda:False).run(job)
            self.assertEqual(transport.calls,[])

    @isolated_test
    def test_command_builds_the_chosen_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name,extra,expected in (("style",[],self.report),
                                        ("production",["--comparison","production"],q.build_production(self.snapshot))):
                out=Path(tmp)/name
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(q.main(["--source-root",str(self.snapshot),"--out",str(out),*extra]),0)
                self.assertEqual(json.loads((out/"dry-run"/"payloads.json").read_bytes()),expected)
                with (out/"dry-run"/"blind_score_sheet.csv").open(newline="",encoding="utf-8") as f:
                    self.assertNotIn("arm",csv.DictReader(f).fieldnames)


def packet(text="",**other):
    return {"message":{"content":text},**other}


class TestTransport(unittest.TestCase):
    def setUp(self):
        self.payload={"model":q.MODELS[0],"stream":True,"messages":[{"role":"user","content":"synthetic"}]}
        self.job={"answer_id":"fake-id","payload":self.payload}

    def test_stream_first_visible_excludes_thinking_and_reports_actual_counters(self):
        class Clock:
            now=0.0
            def __call__(self):return self.now
        clock=Clock()
        def chunks():
            clock.now=0.1;yield {"message":{"thinking":"SECRET_THOUGHT","content":""},"done":False}
            clock.now=0.2;yield packet(" ",done=False)
            clock.now=0.8;yield json.dumps(packet("Hello",done=False))
            clock.now=1.2;yield packet(" there.",done=True,prompt_eval_count=101,eval_count=7,
                                        load_duration=100_000_000,eval_duration=300_000_000,total_duration=900_000_000)
        r=q.stream_result(chunks(),started=0,clock=clock)
        self.assertEqual(r["answer"],"Hello there.")
        self.assertEqual(r["first_visible_seconds"],0.8)
        self.assertEqual(r["wall_seconds"],1.2)
        self.assertEqual(r["prompt_tokens"],101)
        self.assertEqual(r["reply_tokens"],7)
        self.assertEqual(r["load_seconds"],0.1)
        self.assertEqual(r["eval_seconds"],0.3)
        self.assertEqual(r["provider_total_seconds"],0.9)
        self.assertIsNone(r["prompt_eval_seconds"])
        self.assertNotIn("SECRET_THOUGHT",str(r))

    def test_stream_missing_or_invalid_metrics_not_invented(self):
        r=q.stream_result([packet("ok",done=True,prompt_eval_count=True,eval_count=-1,
                                  load_duration="100")],started=0,clock=lambda:1)
        for name in ("prompt_tokens","reply_tokens","load_seconds","provider_total_seconds"):
            self.assertIsNone(r[name])

    def test_raw_answer_only_when_asked_for(self):
        raw=" \r\n=1+1,\t\"x\" \r\n"
        def read(**options):
            return q.stream_result([packet(raw[:4],done=False),packet(raw[4:],done=True)],started=0,clock=lambda:1,**options)
        self.assertEqual(read()["answer"],raw.strip())
        self.assertEqual(read(preserve_raw=True),{**read(),"answer":raw})  # missing metrics are still allowed

    def test_reject_incomplete_error_malformed_and_oversized_streams(self):
        cases=[
            [packet("not final")],
            [packet("",done=True)],
            [{"message":{"thinking":"not visible"},"done":True}],
            [{"error":"fake provider error"}],
            ["bad-json"],
            [{"message":{"content":42},"done":True}],
            [packet("x"*(q.MAX_REPLY_BYTES+1),done=True)],
        ]
        for events in cases:
            with self.subTest(events=str(events)[:90]),self.assertRaises(q.StreamFailure):
                q.stream_result(events,started=0,clock=lambda:1)

    class Fake:
        def __init__(self):
            self.calls=[]
            self.tags=[{"name":m,"size":1000} for m in q.MODELS]
            self.models=[]
        def installed(self):
            self.calls.append("installed");return self.tags
        def loaded(self):
            self.calls.append("loaded");return self.models
        def stream(self,payload):
            self.calls.append("stream")
            self.models=[{"name":payload["model"]}]
            yield packet("synthetic answer",done=True,prompt_eval_count=10,eval_count=2)

    def test_busy_or_unknown_refuses_before_transport(self):
        for state in (True,None,0):
            t=self.Fake()
            with self.subTest(state=state),self.assertRaises(q.SafetyAbort):
                q.MockSession(t,busy=lambda:state).run(self.job)
            self.assertEqual(t.calls,[])

    def test_missing_remote_or_malformed_model_inventory_aborts(self):
        for tags in ([],[{"name":q.MODELS[0],"size":1000,"remote_host":"somewhere"}],
                     [{"name":q.MODELS[0],"size":0}],[{"name":q.MODELS[0],"size":"1000"}],None):
            t=self.Fake();t.tags=tags
            with self.subTest(tags=tags),self.assertRaises(q.SafetyAbort):
                q.MockSession(t,busy=lambda:False).run(self.job)
            self.assertNotIn("stream",t.calls)

    def test_preexisting_even_same_model_refused(self):
        for name in ("some-other-model",q.MODELS[0]):
            t=self.Fake();t.models=[{"name":name}]
            with self.subTest(name=name),self.assertRaises(q.SafetyAbort):
                q.MockSession(t,busy=lambda:False).run(self.job)
            self.assertNotIn("stream",t.calls)

    def test_cold_warm_and_safe_switch_only_after_expiry(self):
        t=self.Fake();runner=q.MockSession(t,busy=lambda:False)
        self.assertTrue(runner.run(self.job)["cold_start"])
        self.assertFalse(runner.run(self.job)["cold_start"])
        other=copy.deepcopy(self.job);other["payload"]["model"]=q.MODELS[1]
        with self.assertRaises(q.SafetyAbort):runner.run(other)
        self.assertEqual(t.calls.count("stream"),2)
        t.models=[]   # pretend owned model expired naturally
        self.assertTrue(runner.run(other)["cold_start"])
        self.assertEqual(t.calls.count("stream"),3)
        self.assertEqual(self.job["payload"],self.payload)

    def test_midstream_game_aborts_and_closes_iterator(self):
        t=self.Fake();state={"busy":False,"closed":False}
        def stream(payload):
            t.calls.append("stream")
            try:
                yield packet("Beginning",done=False)
                state["busy"]=True
                yield packet("Should not finish",done=False)
                self.fail("read beyond busy transition")
            finally:
                state["closed"]=True
        t.stream=stream
        runner=q.MockSession(t,busy=lambda:state["busy"])
        with self.assertRaises(q.SafetyAbort):runner.run(self.job)
        self.assertTrue(state["closed"])
        self.assertIsNone(runner.owned_model)

    def test_other_model_appearing_mid_evaluation_invalidates_result(self):
        t=self.Fake()
        def stream(payload):
            t.calls.append("stream")
            t.models=[{"name":payload["model"]},{"name":"another-model"}]
            yield packet("answer",done=True)
        t.stream=stream
        runner=q.MockSession(t,busy=lambda:False)
        with self.assertRaises(q.SafetyAbort):runner.run(self.job)
        self.assertIsNone(runner.owned_model)


if __name__=="__main__":
    unittest.main()