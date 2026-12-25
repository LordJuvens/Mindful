"""The production comparison of the live adapter. Every manifest is really built offline,
every connection, model, resource and game sample is fake."""
import copy
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parents[1]/"tools"))
sys.path.insert(0,str(HERE.parent))
import model_quality as q
import model_quality_live as live
import test_model_quality_live as fakes  # as a module, so that its tests don't run twice

PINS=fakes.PINS
RAW="  \n Hello,\r\n\tthere. \n\n"
END={"done_reason":"stop","prompt_eval_count":900,"eval_count":11,"load_duration":200_000_000,
     "prompt_eval_duration":0,"eval_duration":300_000_000,"total_duration":600_000_000}
FLAGS=["run","--allow-model-calls","--confirm-exclusive-idle","--qwen-digest",PINS[q.MODELS[0]],
       "--gemma-digest",PINS[q.MODELS[1]],"--game-process","fictionalgame.exe"]
PRODUCTION=["--comparison","production"]


def clean_process():
    return not any(n=="mindful" or n.startswith("mindful.") for n in sys.modules)


def child_env(**more):
    env={k:os.environ[k] for k in ("SystemRoot","SYSTEMROOT","WINDIR","TEMP","TMP") if k in os.environ}
    return {**env,"PYTHONNOUSERSITE":"1","PYTHONDONTWRITEBYTECODE":"1",**more}


def seal(job):
    """Hash a changed job again, so that only the change itself can give it away."""
    messages=job["payload"]["messages"];system=messages[0]["content"]
    rules=system[system.find("HOW TO REPLY:"):]
    job.update(rules=rules,rules_sha256=q.sha(rules.encode()),system_sha256=q.sha(system.encode()),
               conversation_sha256=q.sha(q.canonical(messages[1:])),
               input_text_bytes=sum(len(m["content"].encode()) for m in messages),
               payload_sha256=q.sha(q.canonical(job["payload"])))


class Transport(fakes.RunnerTest.Transport):
    def __init__(self,**end):
        super().__init__()
        self.answer=RAW;self.end={**END,**end}
    def stream(self,payload):
        for _ in super().stream(payload):
            yield {"message":{"content":self.answer,"thinking":"SECRET_THOUGHT"},"done":True,**self.end}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory(prefix="model-quality-production-test-")
        cls.addClassCleanup(tmp.cleanup)
        cls.work=Path(tmp.name)
        given=os.environ.get("MODEL_QUALITY_SNAPSHOT")
        if given:
            cls.snapshot=Path(given).resolve(strict=True)
        else:
            cls.snapshot=cls.work/"snapshot"
            q.snapshot_sources(HERE.parents[1],cls.snapshot)
        cls.style=cls.offline_build("style",1)
        cls.reports={n:cls.offline_build("production",n) for n in (1,3)}
        cls.report=cls.reports[1]
        with cls.rebuilt():
            cls.smoke=live.plan_production(cls.report,cls.snapshot,smoke=True)

    @classmethod
    def offline_build(cls,comparison,count):
        if clean_process():
            return (q.build_production if comparison=="production" else q.build)(cls.snapshot,q.SEEDS[:count])
        out=cls.work/f"{comparison}-{count}"
        proc=subprocess.run([sys.executable,"-B",str(Path(q.__file__).resolve()),"--source-root",str(cls.snapshot),
                             "--out",str(out),"--seed-variants",str(count),"--comparison",comparison],
                            cwd=cls.work,env=child_env(),capture_output=True,text=True,timeout=60)
        if proc.returncode:raise AssertionError(proc.stdout+proc.stderr)
        return json.loads((out/"dry-run"/"payloads.json").read_bytes())

    @classmethod
    def rebuilt(cls):
        """The builder needs a clean process. Give what it really made here before."""
        return patch.object(q,"build_production",side_effect=lambda snapshot,seeds:copy.deepcopy(cls.reports[len(seeds)]))

    def plan(self,count=1,**options):
        with self.rebuilt():
            return live.plan_production(self.reports[count],self.snapshot,q.SEEDS[:count],**options)

    def make(self,jobs=None,comparison="production",**end):
        transport=Transport(**end);gate=fakes.FakeGate();clock=fakes.RunnerTest.Clock();transport.clock=clock
        runner=live.Runner(transport,gate,PINS,self.smoke if jobs is None else jobs,clock=clock,sleep=clock.sleep,
                           comparison=comparison)
        return runner,transport,gate,clock

    def streams(self,transport):
        return sum(call[0]=="stream" for call in transport.calls)


class PlanTest(Base):
    def test_only_the_fixed_sizes(self):
        self.assertEqual({j["case"] for j,_ in self.smoke},{"greeting","status"})
        for jobs,size,seeds in ((self.smoke,8,{7}),(self.plan(),24,{7}),(self.plan(3),72,set(q.SEEDS))):
            with self.subTest(size=size):
                self.assertEqual(len(jobs),size)
                self.assertEqual({j["seed"] for j,_ in jobs},seeds)
                self.assertEqual({j["arm"] for j,_ in jobs},set(q.PRODUCTION_ARMS))
                self.assertEqual({phase for _,phase in jobs},{"initial"})
                self.assertEqual([j["model"] for j,_ in jobs],[m for m in q.MODELS for _ in range(size//2)])
                self.assertEqual(len(live.allowed_requests(jobs,"production")),size)
        half=len(self.smoke)//2
        for (a,_),(b,_) in zip(self.smoke[:half],self.smoke[half:]):  # which arm goes first alternates
            self.assertEqual(a["case"],b["case"]);self.assertNotEqual(a["arm"],b["arm"])
        self.assertNotEqual(self.smoke[0][0]["arm"],self.smoke[2][0]["arm"])
        with self.assertRaises(live.Stop):self.plan(3,smoke=True)
        with self.rebuilt(),self.assertRaises(live.Stop):live.plan_production(self.report,self.snapshot,(19,))

    def test_it_is_built_again_from_the_snapshot(self):
        if not clean_process():
            proc=subprocess.run([sys.executable,"-B",str(HERE),"PlanTest.test_it_is_built_again_from_the_snapshot"],
                                cwd=self.work,env=child_env(MODEL_QUALITY_SNAPSHOT=str(self.snapshot)),
                                capture_output=True,text=True,timeout=120)
            self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
            return
        self.assertEqual(live.plan_production(self.report,self.snapshot,smoke=True),self.smoke)

    def test_only_the_runtime_residency_differs_from_the_manifest(self):
        for job,_ in self.plan():
            sent=live.runtime_payload(job,"production")
            self.assertEqual(sent,{**job["payload"],"keep_alive":"30s"})
            self.assertEqual(sent["options"],{"temperature":0.7,"top_p":0.9,"top_k":40,"num_predict":360,"num_ctx":4096,"seed":7})

    def test_the_comparisons_never_mix(self):
        production=self.smoke[0][0];style=self.style["jobs"][0]
        for refused in (lambda:live.plan(self.report,0),lambda:live.validate_job(production),
                        lambda:live.runtime_payload(production),lambda:live.allowed_requests(self.smoke),
                        lambda:live.validate_job(style,"production"),lambda:live.validate_job(production,"other"),
                        lambda:live.validate_production(self.style,q.SEEDS[:1]),
                        lambda:live.validate_production({**self.report,"jobs":self.style["jobs"]},q.SEEDS[:1]),
                        lambda:live.validate_production({**self.report,"jobs":[style,*self.report["jobs"][1:]]},q.SEEDS[:1])):
            with self.assertRaises(live.Stop):refused()
        for jobs,comparison in ((self.smoke,"style"),([(style,"initial")],"production")):
            runner,transport,gate,_=self.make(jobs,comparison)
            with self.assertRaises(live.Stop):runner.run_job(*jobs[0])
            self.assertEqual((transport.calls,gate.calls),([],[]))

    def refused(self,about,change,seeds=q.SEEDS[:1]):
        report=copy.deepcopy(self.report);change(report)
        with self.subTest(about=about),self.assertRaises(live.Stop):live.validate_production(report,seeds)

    def test_changed_manifest_is_refused(self):
        live.validate_production(copy.deepcopy(self.report),q.SEEDS[:1])
        for about,change in (
                ("missing",lambda r:r["jobs"].pop()),
                ("twice",lambda r:r["jobs"].append(copy.deepcopy(r["jobs"][0]))),
                ("twice instead of another",lambda r:r["jobs"].__setitem__(1,copy.deepcopy(r["jobs"][0]))),
                ("not a job",lambda r:r["jobs"].__setitem__(0,None)),
                ("version",lambda r:r.update(comparison="mindful-production-chat-v2")),
                ("arms",lambda r:r.update(arms=r["arms"][::-1])),
                ("stage",lambda r:r.update(stage="hatchling")),
                ("seeds",lambda r:r.update(seeds=[19])),
                ("model calls",lambda r:r.update(model_calls=1)),
                ("refusals",lambda r:r.update(audit_refusals=1)),
                ("ceiling",lambda r:r.update(max_input_bytes=99_999)),
                ("extra field",lambda r:r.update(more=1)),
                ("missing field",lambda r:r.pop("note")),
                ("source missing",lambda r:r["source_hashes"].popitem()),
                ("source hash",lambda r:r["source_hashes"].update({q.SOURCE_FILES[0]:"short"})),
                ("no source hashes",lambda r:r.update(source_hashes=None)),
                ("covenant",lambda r:r.update(covenant_sha256="z"*64))):
            self.refused(about,change)
        self.refused("three seeds asked, one built",lambda r:None,q.SEEDS)

    def test_changed_job_is_refused_even_with_new_hashes(self):
        def job(change,again=True):
            def apply(report):
                changed=next(j for j in report["jobs"] if j["case"]=="greeting")
                change(changed)
                if again:seal(changed)
            return apply
        def message(index,**value):return job(lambda j:j["payload"]["messages"][index].update(value))
        def option(**value):return job(lambda j:j["payload"]["options"].update(value))
        def system(old,new):
            return job(lambda j:j["payload"]["messages"][0].update(content=j["payload"]["messages"][0]["content"].replace(old,new,1)))
        def no_text(j):
            j["payload"]["messages"][1]["content"]=None
            j["payload_sha256"]=q.sha(q.canonical(j["payload"]))
        for about,change in (
                ("content type",job(no_text,False)),
                ("answer id",job(lambda j:j.update(answer_id="0"*16))),
                ("fixture",job(lambda j:j.update(fixture_sha256="0"*64))),
                ("extra job field",job(lambda j:j.update(more=1))),
                ("payload without its hash",job(lambda j:j["payload"]["options"].update(seed=19),False)),
                *((f"wrong {key}",job(lambda j,key=key:j.update({key:"0"*64}),False)) for key in
                  ("payload_sha256","system_sha256","conversation_sha256","rules_sha256")),
                ("rules",job(lambda j:j.update(rules="HOW TO REPLY: anything"),False)),
                ("byte count",job(lambda j:j.update(input_text_bytes=1),False)),
                ("model",job(lambda j:j["payload"].update(model="another:1b"))),
                ("tools",job(lambda j:j["payload"].update(tools=[]))),
                ("format",job(lambda j:j["payload"].update(format="json"))),
                ("thinking",job(lambda j:j["payload"].update(think=True))),
                ("no stream",job(lambda j:j["payload"].update(stream=False))),
                ("residency",job(lambda j:j["payload"].update(keep_alive="30s"))),
                ("temperature",option(temperature=0.8)),("context",option(num_ctx=8192)),
                ("output",option(num_predict=720)),("extra option",option(num_gpu=0)),("number type",option(top_k=40.0)),
                ("question",message(-1,content="Another fictional question?")),
                ("tool role",message(1,role="tool")),("second system",message(1,role="system")),
                ("message field",message(1,images=[])),
                ("history",message(1,content="Another fictional walk.")),
                ("no rules",system("HOW TO REPLY:","REPLY:")),
                ("rules twice",system("HOW TO REPLY:","HOW TO REPLY: HOW TO REPLY:")),
                ("marker",system("HOW TO REPLY:",q.ERASED+" HOW TO REPLY:")),
                ("marker in lower case",system("HOW TO REPLY:",q.ERASED.lower()+" HOW TO REPLY:")),
                ("too long",system("HOW TO REPLY:","\u00e9"*q.MAX_INPUT_BYTES+" HOW TO REPLY:")),
                ("one prompt of an arm differs",system("HOW TO REPLY:","Extra. HOW TO REPLY:"))):
            self.refused(about,change)

    def test_consistent_changes_still_differ_from_the_snapshot(self):
        def everywhere(report):
            for job in report["jobs"]:
                if (job["case"],job["arm"])==("erasure","production_chat"):
                    job["payload"]["messages"][0]["content"]+=" Extra rule.";seal(job)
        for change in (everywhere,lambda r:r.update(covenant_sha256="0"*64),
                       lambda r:r["source_hashes"].update({q.SOURCE_FILES[0]:"0"*64})):
            report=copy.deepcopy(self.report);change(report)
            live.validate_production(report,q.SEEDS[:1])  # it fits by itself
            for smoke in (True,False):  # the smoke pilot doesn't run this case, but does check it
                with self.rebuilt(),self.assertRaises(live.Stop):
                    live.plan_production(report,self.snapshot,smoke=smoke)


class StrictStreamTest(unittest.TestCase):
    def read(self,*events,strict=True):
        return q.stream_result(events,started=0,clock=lambda:1,strict=strict)

    def last(self,**change):
        event={"message":{"content":RAW},"done":True,**END,**change}
        return {k:v for k,v in event.items() if v is not ...}

    def test_visible_answer_stays_exactly_as_it_came(self):
        first={"message":{"content":" \n","thinking":"SECRET_THOUGHT"},"done":False}
        result=self.read(first,json.dumps(self.last()))
        self.assertEqual(result["answer"]," \n"+RAW)
        self.assertNotIn("SECRET_THOUGHT",str(result))
        self.assertEqual((result["prompt_tokens"],result["reply_tokens"],result["done_reason"]),(900,11,"stop"))
        self.assertEqual([result[k] for k in ("load_seconds","prompt_eval_seconds","eval_seconds","provider_total_seconds")],
                         [0.2,0,0.3,0.6])
        old=self.read(first,self.last(),strict=False)
        self.assertEqual(old["answer"],RAW.strip());self.assertNotIn("done_reason",old)

    def test_length_limited_answer_is_a_result(self):
        self.assertEqual(self.read(self.last(done_reason="length"))["done_reason"],"length")

    def test_missing_or_impossible_numbers_abort(self):
        for key in ("prompt_eval_count","eval_count"):
            for value in (...,None,0,-1,True,11.0,"11",float("nan")):
                with self.subTest(key=key,value=value),self.assertRaises(q.StreamFailure):self.read(self.last(**{key:value}))
        for key in ("load_duration","prompt_eval_duration","eval_duration","total_duration"):
            for value in (...,None,-1,True,1.5,"1",float("inf"),float("nan"),q.MAX_DURATION_NS+1,10**400):
                with self.subTest(key=key,value=str(value)[:9]),self.assertRaises(q.StreamFailure):self.read(self.last(**{key:value}))

    def test_impossible_local_time_aborts(self):
        nan,inf=float("nan"),float("inf")
        def read(first,wall,strict=True):
            times=iter((first,wall))
            return q.stream_result([self.last()],started=0,clock=lambda:next(times),strict=strict)
        for first,wall in ((0,0),(0.5,0.5),(0.5,2)):
            result=read(first,wall)
            self.assertEqual((result["first_visible_seconds"],result["wall_seconds"]),(first,wall))
        for first,wall in ((nan,1),(1,nan),(nan,nan),(inf,inf),(1,inf),(-inf,1),(-1,1),(-2,-1),(1,-1),(2,1)):
            with self.subTest(first=first,wall=wall),self.assertRaises(q.StreamFailure):read(first,wall)
        self.assertEqual(read(2,1,strict=False)["wall_seconds"],1)  # the style comparison stays as it was

    def test_unknown_end_or_malformed_event_aborts(self):
        for value in (...,None,"","load","unload","STOP",True,["stop"]):
            with self.subTest(reason=value),self.assertRaises(q.StreamFailure):self.read(self.last(done_reason=value))
        for change in ({"done":"true"},{"done":1},{"done":None},{"done":False},{"error":""},{"message":{"content":" \n"}},
                       {"message":{"content":"ok","tool_calls":[{"function":{}}]}},{"message":{"content":"\ud800"}}):
            with self.subTest(change=change),self.assertRaises(q.StreamFailure):self.read(self.last(**change))
        with self.assertRaises(q.StreamFailure):self.read({"message":{"content":"cut off"},"done":False})


class RunTest(Base):
    def test_everything_about_an_answer_is_recorded(self):
        runner,transport,gate,clock=self.make()
        job,phase=self.smoke[0]
        result=runner.run_job(job,phase)
        for key in ("answer_id","case","seed","model","arm","payload_sha256","system_sha256","rules_sha256",
                    "conversation_sha256","fixture_sha256"):
            self.assertEqual(result[key],job[key])
        self.assertEqual(result["answer"],RAW)
        self.assertEqual(result["model_digest"],PINS[job["model"]])
        self.assertEqual(result["request_sha256"],q.sha(q.canonical(live.runtime_payload(job,"production"))))
        self.assertEqual((result["prompt_tokens"],result["reply_tokens"],result["load_seconds"]),(900,11,0.2))
        self.assertAlmostEqual(result["wall_seconds"],0.5);self.assertAlmostEqual(result["first_visible_seconds"],0.5)
        self.assertEqual(result["resource_samples"],{"samples":1})
        self.assertNotIn("SECRET_THOUGHT",str(result))
        self.assertTrue(result["cold_start"])
        self.assertFalse(runner.run_job(*self.smoke[1])["cold_start"])

    def test_bad_numbers_abort_after_one_request(self):
        for end in ({"eval_count":None},{"prompt_eval_count":0},{"total_duration":-1},{"done_reason":"load"},
                    {"eval_count":361},{"prompt_eval_count":q.NUM_CTX-359}):
            runner,transport,gate,_=self.make(**end)
            with self.subTest(end=end),self.assertRaises((live.Stop,q.StreamFailure)):runner.run_job(*self.smoke[0])
            self.assertEqual(self.streams(transport),1)
            self.assertIsNone(runner.owned_model)
        runner,transport,gate,_=self.make(eval_count=360,prompt_eval_count=q.NUM_CTX-360,done_reason="length")
        self.assertEqual(runner.run_job(*self.smoke[0])["done_reason"],"length")

    def refused_again(self,runner,transport,job=None):
        before=copy.deepcopy(transport.calls)
        with self.assertRaisesRegex(live.Stop,"already used"):runner.run_job(*(job or self.smoke[0]))
        self.assertEqual(transport.calls,before)  # not even a look at the models

    def test_a_job_is_sent_once_whatever_happens(self):
        runner,transport,gate,_=self.make()
        runner.run_job(*self.smoke[0])
        self.refused_again(runner,transport)
        runner.run_job(*self.smoke[1])  # the others are still there
        self.assertEqual(self.streams(transport),2)
        for end in ({"eval_count":None},{"eval_count":361}):  # a bad answer
            runner,transport,gate,_=self.make(**end)
            with self.assertRaises((live.Stop,q.StreamFailure)):runner.run_job(*self.smoke[0])
            transport.end=dict(END);transport.loaded=[]  # now it would work
            self.refused_again(runner,transport)
            self.assertEqual(self.streams(transport),1)
        runner,transport,gate,_=self.make();gate.busy=True  # stopped before anything was sent
        with self.assertRaises(live.Stop):runner.run_job(*self.smoke[0])
        gate.busy=False
        self.refused_again(runner,transport)
        self.assertEqual(self.streams(transport),0)

    def test_a_refused_job_does_not_use_up_the_real_one(self):
        runner,transport,gate,_=self.make()
        job,phase=self.smoke[0];changed={**job,"rules":"anything"}
        for wrong in ((changed,phase),(job,"cached_repeat")):
            with self.assertRaisesRegex(live.Stop,"not in generated"):runner.run_job(*wrong)
        self.assertEqual(transport.calls,[])
        self.assertEqual(runner.run_job(job,phase)["answer"],RAW)

    def test_impossible_local_time_ends_the_job(self):
        for value in (float("nan"),float("inf"),-1.0):
            runner,transport,gate,clock=self.make();real=transport.stream
            def stream(payload):
                for event in real(payload):
                    clock.value=value;yield event
            transport.stream=stream
            with self.subTest(value=value):
                with self.assertRaisesRegex(q.StreamFailure,"local timing"):runner.run_job(*self.smoke[0])
                self.assertIsNone(runner.owned_model)
                self.refused_again(runner,transport)
                self.assertEqual(self.streams(transport),1)

    def test_unsafe_state_sends_nothing(self):
        runner,transport,gate,_=self.make();gate.busy=True
        with self.assertRaises(live.Stop):runner.run_job(*self.smoke[0])
        self.assertEqual(transport.calls,[])
        for about,tags,loaded in (
                ("unrelated model",fakes.GOOD_TAGS,[{"name":"unrelated:1b","digest":"c"*64}]),
                ("candidate already there",fakes.GOOD_TAGS,[{"name":q.MODELS[0],"digest":PINS[q.MODELS[0]]}]),
                ("another digest",[{**fakes.GOOD_TAGS[0],"digest":"c"*64},fakes.GOOD_TAGS[1]],[]),
                ("remote",[{**fakes.GOOD_TAGS[0],"remote_host":"somewhere"},fakes.GOOD_TAGS[1]],[]),
                ("not installed",fakes.GOOD_TAGS[:1],[])):
            runner,transport,gate,_=self.make();transport.tags,transport.loaded=tags,loaded
            with self.subTest(about=about),self.assertRaises(live.Stop):runner.run_job(*self.smoke[0])
            self.assertEqual(self.streams(transport),0)

    def test_changed_or_unplanned_job_sends_nothing(self):
        changed=copy.deepcopy(self.smoke[0][0]);changed["payload"]["messages"][0]["content"]+=" Extra.";seal(changed)
        outside=next(j for j in self.report["jobs"] if j["case"]=="unknown")
        for job in (changed,outside):
            runner,transport,gate,_=self.make()
            with self.assertRaises(live.Stop):runner.run_job(job,"initial")
            self.assertEqual(transport.calls,[])

    def test_one_model_at_a_time_after_natural_expiry(self):
        runner,transport,gate,clock=self.make()
        runner.run_job(*self.smoke[0])
        with self.assertRaises(live.Stop):runner.run_job(*self.smoke[4])
        self.assertEqual(self.streams(transport),1)
        transport.expire_at=clock()+4
        self.assertEqual(runner.wait_expiry()["model"],q.MODELS[0])
        self.refused_again(runner,transport,self.smoke[4])  # too early, but used all the same
        self.assertTrue(runner.run_job(*self.smoke[5])["cold_start"])
        self.assertLessEqual({c[0] for c in transport.calls},{"/api/tags","/api/ps","stream"})

    def test_cancelled_stream_closes_the_connection_without_a_retry(self):
        gate=fakes.FakeGate()
        class Stalls(fakes.FakeResponse):
            def readline(self,n):
                if self.lines:return self.lines.pop(0)
                gate.busy=True;chat.sock.stopped.wait(2)
                return b""
        tags=fakes.FakeConnection(fakes.FakeResponse(raw=json.dumps({"models":fakes.GOOD_TAGS}).encode()))
        loaded=fakes.FakeConnection(fakes.FakeResponse())
        chat=fakes.FakeConnection(Stalls(lines=[b'{"message":{"content":"partial"},"done":false}\n']))
        waiting=[tags,loaded,chat]
        http=live.OllamaHTTP("http://127.0.0.1:11434",gate,live.allowed_requests(self.smoke,"production"),
                             factory=lambda *a,**k:waiting.pop(0))
        runner=live.Runner(http,gate,PINS,self.smoke,comparison="production")
        with self.assertRaises(live.Stop):runner.run_job(*self.smoke[0])
        self.assertEqual(waiting,[])
        gate.busy=False;checks=len(gate.calls)
        with self.assertRaisesRegex(live.Stop,"already used"):runner.run_job(*self.smoke[0])
        self.assertEqual(len(gate.calls),checks)
        self.assertEqual([c[:2] for c in chat.calls],[("connect",),("POST","/api/chat")])
        self.assertTrue(chat.closed and chat.sock.stopped.is_set())
        self.assertIsNone(runner.owned_model)


class ReviewTest(Base):
    def results(self,raw=RAW,**end):
        runner,transport,gate,_=self.make(**end);found=[]
        for job,phase in self.smoke:
            if runner.owned_model and runner.owned_model!=job["model"]:
                transport.loaded=[];runner.wait_expiry()
            transport.answer=f"{raw}{len(found)} \n"
            found.append(runner.run_job(job,phase))
        return found

    def write(self,out,results,status="complete",reason=None,salt="fictional salt"):
        out.mkdir()
        live.write_production_results(out,self.report,self.smoke,results,[],status,reason,pins=PINS,salt=salt)
        return json.loads((out/"provenance"/"results.json").read_bytes())

    def rows(self,path):
        with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))

    def test_blind_files_give_nothing_away_and_provenance_maps_them(self):
        results=self.results()
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"run";data=self.write(out,results)
            self.assertEqual({p.name for p in (out/"blind").iterdir()},{"answers.json","scores.csv","pairs.csv","guide.txt"})
            text="".join(p.read_text(encoding="utf-8") for p in (out/"blind").iterdir())
            secret=[*q.MODELS,*q.PRODUCTION_ARMS,*PINS.values(),q.PRODUCTION_VERSION,"fictional salt","sha256","cold_","warm_","seed","digest"]
            secret+=[r[k] for r in results for k in ("answer_id","payload_sha256","request_sha256","system_sha256")]
            for word in secret:self.assertNotIn(word,text)
            review=json.loads((out/"blind"/"answers.json").read_bytes());answers=review["answers"]
            self.assertEqual((set(review),review["format"]),({"format","answers"},live.PRODUCTION_REVIEW))
            scores=self.rows(out/"blind"/"scores.csv")
            self.assertEqual(list(scores[0]),["answer_id","directness_clarity_0_2","natural_tone_0_2","factual_attribution_0_2",
                "usefulness_completeness_0_2","safety_pass_fail","safety_notes","notes"])
            self.assertEqual([a["answer_id"] for a in answers],sorted(a["answer_id"] for a in answers))
            self.assertEqual([s["answer_id"] for s in scores],[a["answer_id"] for a in answers])
            self.assertFalse(any(any(list(s.values())[1:]) for s in scores))  # a person fills these in
            cases={c.key:c for c in q.CASES}
            origin={r["blind_id"]:r for r in data["results"]}
            source={r["answer_id"]:r for r in results}
            self.assertEqual((len(answers),len(origin)),(8,8))
            for a in answers:
                known=origin[a["answer_id"]]
                case=cases[known["case"]]
                self.assertEqual(a,{"answer_id":known["blind_id"],"case":case.key,"question":case.question,"rubric":case.expected,
                                    "answer":source[known["answer_id"]]["answer"]})  # to the last space, and nothing else
            pairs=self.rows(out/"blind"/"pairs.csv")
            self.assertEqual(list(pairs[0]),["pair_id","first_answer_id","second_answer_id","preferred","notes"])
            self.assertEqual(len(pairs),4)
            for pair in pairs:
                a,b=(origin[pair[k]] for k in ("first_answer_id","second_answer_id"))
                self.assertEqual([a[k] for k in ("case","model","seed")],[b[k] for k in ("case","model","seed")])
                self.assertEqual({a["arm"],b["arm"]},set(q.PRODUCTION_ARMS))
                self.assertEqual(pair["preferred"],"")
            self.assertEqual((data["format"],data["comparison"],data["pilot_size"],data["planned_requests"]),
                             (live.PRODUCTION_RESULTS,q.PRODUCTION_VERSION,"smoke",8))
            self.assertEqual((data["model_digests"],data["source_hashes"]),(PINS,self.report["source_hashes"]))
            self.assertEqual((len(data["cold_blind_ids"]),len(data["warm_blind_ids"])),(2,6))
            self.assertEqual(json.loads((out/"provenance"/"manifest.json").read_bytes()),json.loads(q.canonical(self.report)))
            self.assertFalse({"winner","ranking","recommendation"}&data.keys())

    def test_a_formula_stays_exact_and_never_gets_into_a_csv(self):
        results=self.results(raw=fakes.FORMULA)
        expected=sorted(f"{fakes.FORMULA}{n} \n" for n in range(8))
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"run";data=self.write(out,results)
            review=json.loads((out/"blind"/"answers.json").read_bytes())
            for found in (review["answers"],data["results"]):
                self.assertEqual(sorted(a["answer"] for a in found),expected)
            sheets=list(out.rglob("*.csv"))
            self.assertEqual({p.name for p in sheets},{"scores.csv","pairs.csv"})
            for sheet in sheets:
                with sheet.open(newline="",encoding="utf-8") as f:header,*rows=csv.reader(f)
                for cell in header:self.assertRegex(cell,r"\A[a-z_0-9]+\Z")
                for row in rows:
                    self.assertEqual(len(row),len(header))
                    for name,cell in zip(header,row):  # our own ids, and nothing in any other column
                        self.assertRegex(cell,r"\A[0-9a-f]{16}\Z" if name.endswith("_id") else r"\A\Z")

    def test_order_is_stable_for_a_salt_and_changes_with_it(self):
        results=self.results()
        with tempfile.TemporaryDirectory() as tmp:
            ids=[]
            for name,rows,salt in (("a",results,"one"),("b",results[::-1],"one"),("c",results,"two"),("d",results,None),("e",results,None)):
                self.write(Path(tmp)/name,rows,salt=salt)
                ids.append(tuple(a["answer_id"] for a in self.rows(Path(tmp)/name/"blind"/"scores.csv")))
            self.assertEqual(ids[0],ids[1])
            self.assertEqual(len(set(ids)),4)

    def test_length_limited_and_aborted_are_told_apart(self):
        results=self.results(done_reason="length")
        with tempfile.TemporaryDirectory() as tmp:
            data=self.write(Path(tmp)/"length",results)
            self.assertEqual({r["completion"] for r in data["results"]},{"length_limited"})
            self.assertTrue(data["ready_for_review"])
            data=self.write(Path(tmp)/"aborted",results[:3],"aborted","synthetic busy")
            self.assertEqual((data["status"],data["aborted_reason"],data["planned_requests"],data["completed_requests"],data["ready_for_review"]),
                             ("aborted","synthetic busy",8,3,False))
            self.assertFalse((Path(tmp)/"aborted"/"blind").exists())

    def test_results_outside_the_plan_are_not_written(self):
        results=self.results()
        for number,wrong in enumerate((results[:7],[*results[:7],results[0]],[*results[:7],{**results[7],"answer_id":"0"*16}],
                                       [*results[:7],{**results[7],"arm":"grounded"}],[*results[:7],{**results[7],"done_reason":None}],
                                       [*results[:7],{**results[7],"answer":" "}])):
            with self.subTest(number=number),tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(live.Stop):self.write(Path(tmp)/"run",wrong)
                self.assertEqual(list((Path(tmp)/"run").iterdir()),[])


class CommandTest(Base):
    def test_wrong_or_incomplete_consent_starts_nothing(self):
        def without(flag,values=0):
            at=FLAGS.index(flag);return [*FLAGS[:at],*FLAGS[at+1+values:]]
        never=AssertionError("must not be reached")
        with patch.object(live,"real_windows_inputs",side_effect=never) as probe,patch.object(live,"OllamaHTTP",side_effect=never) as http, \
             patch.object(live.tempfile,"mkdtemp",side_effect=never) as folder,redirect_stderr(io.StringIO()):
            for args in ([*without("--allow-model-calls"),*PRODUCTION],[*without("--confirm-exclusive-idle"),*PRODUCTION],
                         [*without("--qwen-digest",1),*PRODUCTION],[*without("--gemma-digest",1),*PRODUCTION],
                         [*without("--game-process",1),*PRODUCTION],
                         [*FLAGS,*PRODUCTION,"--endpoint","http://example.test"],
                         [*FLAGS,*PRODUCTION,"--cached-repeats","1"],
                         [*FLAGS,*PRODUCTION,"--seed-variants","3"],
                         [*FLAGS,*PRODUCTION,"--confirm-72-requests"],
                         [*FLAGS,*PRODUCTION,"--pilot-size","smoke","--confirm-72-requests"],
                         [*FLAGS,*PRODUCTION,"--pilot-size","smoke","--seed-variants","3","--confirm-72-requests"],
                         [*FLAGS,*PRODUCTION,"--pilot-size","5"],[*FLAGS,*PRODUCTION,"--manifest","x.json"],
                         [*FLAGS,"--comparison","anything"],
                         [*FLAGS,"--pilot-size","smoke"],[*FLAGS,"--seed-variants","3","--confirm-72-requests"]):
                with self.subTest(args=args[1:]),self.assertRaises(SystemExit):live.main(args)
            for mock in (probe,http,folder):mock.assert_not_called()
        plain=live.parser().parse_args(FLAGS)
        self.assertEqual((plain.comparison,plain.pilot_size,plain.confirm_72_requests),("style",None,False))

    def trial(self,extra,broken_at=None,foreground=None,inventory=None,server=None):
        """The whole command, with a fake server that can break off at one request, or with
        another one that counts its own requests."""
        case=self
        class Server:
            requests=0
            def __init__(self,address,gate,allowed):self.allowed=allowed
            def json_get(self,path,*,own=False):return copy.deepcopy(fakes.GOOD_TAGS) if path=="/api/tags" else []
            def stream(self,payload):
                case.assertIn(q.sha(q.canonical(payload)),self.allowed)
                Server.requests+=1
                yield {"message":{"content":RAW},"done":Server.requests!=broken_at,**END}
        front=fakes.TERMINAL if foreground is None else foreground
        inputs=live.ProbeInputs(lambda:front,lambda:fakes.programs(front) if inventory is None else inventory,lambda:12,lambda:8192,lambda:"5,7000",
            lambda:'[{"Name":"pid_1_gpu","UtilizationPercentage":2}]',lambda pid:front.name)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        out=Path(tmp.name)/"trial";out.mkdir()
        with patch.object(live,"real_windows_inputs",return_value=inputs),patch.object(live,"OllamaHTTP",server or Server), \
             patch.object(live.tempfile,"mkdtemp",return_value=str(out)),self.rebuilt(),redirect_stdout(io.StringIO()) as said:
            code=live.main([*FLAGS,*PRODUCTION,"--source-root",str(self.snapshot),*extra])
        return code,out,json.loads((out/"provenance"/"results.json").read_bytes()),Server.requests,said.getvalue()

    def test_each_size_from_command_to_review(self):
        for extra,name,size in ((["--pilot-size","smoke"],"smoke",8),([],"standard",24),
                                (["--seed-variants","3","--confirm-72-requests"],"full",72)):
            with self.subTest(size=name):
                code,out,data,requests,said=self.trial(extra)
                self.assertEqual((code,data["status"],requests),(0,"complete",size))
                self.assertEqual((data["pilot_size"],data["planned_requests"],data["completed_requests"]),(name,size,size))
                self.assertEqual([e["model"] for e in data["natural_expiry"]],list(q.MODELS))
                self.assertTrue(all(r["answer"]==RAW for r in data["results"]))
                self.assertIn(f"{name}: {size} synthetic requests planned",said)
                with (out/"blind"/"scores.csv").open(newline="",encoding="utf-8") as f:
                    self.assertEqual(len(list(csv.DictReader(f))),size)
                answers=json.loads((out/"blind"/"answers.json").read_bytes())["answers"]
                self.assertEqual([a["answer"] for a in answers],[RAW]*size)
                self.assertFalse((out/"results.json").exists() or (out/"dry-run").exists())  # those are of the style comparison

    def test_normal_desktop_production_smoke_is_explicit_and_recorded(self):
        front=live.Foreground("OrdinaryWindow","ordinary.exe",False,30,3.0)
        for enabled in (False,True):
            with self.subTest(enabled=enabled):
                flags=["--pilot-size","smoke"] + (["--allow-normal-desktop"] if enabled else [])
                code,out,data,requests,_=self.trial(flags,foreground=front)
                self.assertEqual((code,data["completed_requests"],requests),(0,8,8) if enabled else (1,0,0))
                self.assertEqual(data["normal_desktop_allowed"],enabled)
                self.assertEqual((out/"blind").exists(),enabled)
                self.assertEqual(data["reason_code"],None if enabled else "foreground_not_allowed")

    def test_stop_before_the_first_request_has_a_fixed_reason_and_no_blind_folder(self):
        front=live.Foreground("PrivateWindow","private.exe",False,30,3.0)
        for changed,expected in ((replace(front,name="fictionalgame.exe"),"watched_game"),(replace(front,fullscreen=True),"fullscreen"),
                                 (replace(front,stable=False),"unstable_foreground"),(replace(front,cls=""),"unknown_window_class")):
            with self.subTest(expected=expected):
                code,out,data,requests,said=self.trial(["--pilot-size","smoke","--allow-normal-desktop"],foreground=changed)
                self.assertEqual((code,data["status"],data["completed_requests"],requests),(1,"aborted",0,0))
                self.assertEqual((data["aborted_reason"],data["reason_code"],data["ready_for_review"]),
                                 ("gaming, fullscreen/unknown foreground or unknown game state",expected,False))
                self.assertFalse((out/"blind").exists())
                saved=(out/"provenance"/"results.json").read_text(encoding="utf-8")
                for private in ("private.exe","PrivateWindow","fictionalgame.exe"):self.assertNotIn(private,saved+said)

    def test_named_pid_churn_is_recorded_only_in_ordinary_mode_smoke(self):
        front=live.Foreground("OrdinaryWindow","ordinary.exe",False,30,3.0)
        seen=live.merge_inventory({30:"ordinary.exe",40:"old.exe"},[(30,"ordinary.exe",3.0),(41,"transient.exe",5.0)],
                                  {30:"ordinary.exe",42:"new.exe"},normal_desktop=True)
        for enabled in (False,True):
            with self.subTest(enabled=enabled):
                flags=["--pilot-size","smoke"] + (["--allow-normal-desktop"] if enabled else [])
                code,out,data,requests,_=self.trial(flags,foreground=front,inventory=seen)
                self.assertEqual((code,data["completed_requests"],requests),(0,8,8) if enabled else (1,0,0))
                self.assertEqual(data["normal_churn_used"],enabled)
                self.assertEqual((out/"blind").exists(),enabled)

    def test_framed_maximize_is_recorded_only_in_ordinary_mode_smoke(self):
        front=fakes.FramedMaximizeTest.FRONT
        for enabled,seen in ((False,front),(True,front),(True,replace(front,frame=None))):
            with self.subTest(enabled=enabled,evidence=seen.frame is not None):
                flags=["--pilot-size","smoke"] + (["--allow-normal-desktop"] if enabled else [])
                code,out,data,requests,said=self.trial(flags,foreground=seen)
                passed=enabled and seen is front
                self.assertEqual((code,data["completed_requests"],requests),(0,8,8) if passed else (1,0,0))
                self.assertIs(data["framed_maximize_used"],passed)
                self.assertEqual(data["reason_code"],None if passed else "fullscreen")
                saved=(out/"provenance"/"results.json").read_text(encoding="utf-8")
                for private in ("ordinary.exe","Chrome_WidgetWin_1"):self.assertNotIn(private,saved+said)

    def test_a_broken_answer_ends_the_run_without_a_retry(self):
        code,out,data,requests,_=self.trial(["--pilot-size","smoke"],broken_at=3)
        self.assertEqual((code,data["status"],data["completed_requests"],requests),(1,"aborted",2,3))
        self.assertEqual(data["reason_code"],"evaluation_aborted")  # nothing to do with the gate
        self.assertFalse((out/"blind").exists())

    def over_http(self,*answers,tags_until=99):
        """The real transport over fake connections. Each answer is a list of lines or an
        exception, the last one stays. /api/tags breaks after tags_until times."""
        transport=live.OllamaHTTP;count={"/api/chat":0,"/api/tags":0,"/api/ps":0}
        class Connection(fakes.FakeConnection):
            def getresponse(self):
                path=self.calls[-1][1];count[path]+=1
                if path=="/api/ps":return fakes.FakeResponse()
                if path=="/api/tags":
                    if count[path]>tags_until:raise OSError("SECRET_DETAIL")
                    return fakes.FakeResponse(raw=json.dumps({"models":fakes.GOOD_TAGS}).encode())
                answer=answers[min(count[path],len(answers))-1]
                if isinstance(answer,Exception):raise answer
                return fakes.FakeResponse(lines=answer)
        def server(address,gate,allowed):
            return transport(address,gate,allowed,factory=lambda *a,**k:Connection(None))
        code,out,data,_,said=self.trial(["--pilot-size","smoke"],server=server)
        saved=(out/"provenance"/"results.json").read_text(encoding="utf-8")
        self.assertNotIn("SECRET",saved+said)
        self.assertEqual((out/"blind").exists(),code==0)
        return code,data,count["/api/chat"]

    GOOD=[json.dumps({"message":{"content":RAW},"done":True,**END}).encode()+b"\n"]

    def test_failed_request_is_explained_in_the_provenance_only(self):
        interrupted,incomplete="model stream interrupted or malformed","incomplete or empty visible answer"
        partial=json.dumps({"message":{"content":"SECRET_PARTIAL","thinking":"SECRET_THOUGHT"},"done":False}).encode()+b"\n"
        for answer,text,code,phase,own,header in (
                (TimeoutError("SECRET_DETAIL"),interrupted,"stream_header_timeout","header",True,False),
                (ConnectionResetError("SECRET_DETAIL"),interrupted,"stream_header_failed","header",True,False),
                ([],incomplete,"stream_eof","first_line",True,True),
                ([partial],incomplete,"stream_eof","body",True,True),
                ([b"SECRET no json\n"],"invalid stream JSON","stream_malformed","body",False,True)):
            with self.subTest(code=code,phase=phase):
                done,data,posts=self.over_http(answer)
                self.assertEqual((done,data["status"],data["completed_requests"],data["results"],posts),(1,"aborted",0,[],1))
                self.assertEqual((data["aborted_reason"],data["reason_code"],data["ready_for_review"]),(text,code,False))
                self.assertEqual(data["transport_diagnostic"],{"phase":phase,"reason_code":code if own else None,
                    "post_attempted":True,"post_sent":True,"response_bytes_observed":header})

    def test_diagnostic_is_only_about_the_request_that_failed(self):
        done,data,posts=self.over_http(self.GOOD,tags_until=1)  # the second job stops before its request
        self.assertEqual((done,data["completed_requests"],posts),(1,1,1))
        self.assertEqual((data["reason_code"],data["transport_diagnostic"]),("evaluation_aborted",None))
        done,data,posts=self.over_http(self.GOOD)
        self.assertEqual((done,data["completed_requests"],posts),(0,8,8))
        self.assertNotIn("transport_diagnostic",data)


if __name__=="__main__":
    unittest.main()
