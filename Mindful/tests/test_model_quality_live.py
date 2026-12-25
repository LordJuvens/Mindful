"""Every HTTP, Windows resource and game operation in these tests is fake."""
import argparse
import copy
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import model_quality as q
import model_quality_live as live

PINS={q.MODELS[0]:"a"*64,q.MODELS[1]:"b"*64}
GOOD_TAGS=[{"name":m,"digest":v,"size":1000} for m,v in PINS.items()]
SAFE=live.Resources(12,8192,5,7000,2,0)
TERMINAL=live.Foreground("Terminal","pwsh.exe",False,40,4.0)
CHROME=live.Foreground("Chrome_WidgetWin_1","chrome.exe",False,30,3.0)
# What a spreadsheet would run. It has to survive unchanged, but never in a CSV.
FORMULA="=HYPERLINK(\"http://example.test\",\"open\")\r\n\t+1, 'q'; \u00e9\n@SUM(1)  \r\n"


def programs(*fronts,also=()):
    """An inventory that agrees, with these and some other names."""
    return live.Inventory([*(f.name for f in fronts),*also],frozenset((f.pid,f.started,f.name.casefold()) for f in fronts))


class InputsTest(unittest.TestCase):
    def test_literal_loopback_only(self):
        for url,expected in (("http://127.0.0.1:11434",("127.0.0.1",11434)),
                             ("http://[::1]:12000/",("::1",12000)),
                             ("http://127.0.0.1",("127.0.0.1",11434))):
            self.assertEqual(live.endpoint(url),expected)
        for url in ("http://localhost:11434","http://192.168.1.1","https://127.0.0.1",
                    "http://127.0.0.1.evil","http://user@127.0.0.1","http://127.0.0.1/api",
                    "http://127.0.0.1:0","http://127.0.0.1/?x=1","http://127.0.0.1/#x",
                    "http://127.0.0.\n1","http://[::ffff:127.0.0.1]"):
            with self.subTest(url=url),self.assertRaises(argparse.ArgumentTypeError):
                live.endpoint(url)

    def test_flags_and_pins_required_without_touching_probes(self):
        tail=["--qwen-digest","a"*64,"--gemma-digest","b"*64,
              "--game-process","fictionalgame.exe"]
        with patch.object(live,"real_windows_inputs",side_effect=AssertionError("real probe")) as probe, \
             patch.object(live,"OllamaHTTP",side_effect=AssertionError("network")) as http, redirect_stderr(io.StringIO()):
            for args in ([],["run"],["run","--allow-model-calls",*tail],
                         ["run","--confirm-exclusive-idle",*tail],
                         ["run","--allow-model-calls","--confirm-exclusive-idle",
                          *tail,"--endpoint","http://example.test"],
                         ["run","--allow-model-calls","--confirm-exclusive-idle",
                          "--qwen-digest","a"*64,"--gemma-digest","a"*64,
                          "--game-process","fictionalgame.exe"]):
                with self.subTest(args=args),self.assertRaises(SystemExit):
                    live.main(args)
            probe.assert_not_called();http.assert_not_called()
        self.assertEqual(live.digest("sha256:"+PINS[q.MODELS[0]]),PINS[q.MODELS[0]])
        with self.assertRaises(argparse.ArgumentTypeError):live.digest("short")
        with self.assertRaises(argparse.ArgumentTypeError):live.game_process("C:/some/game.exe")

    def test_exact_pinned_local_model_inventory(self):
        self.assertEqual(set(live.verify_model_rows(GOOD_TAGS,PINS,installed=True)),set(PINS))
        self.assertEqual(live.verify_model_rows([],PINS,installed=False),{})
        for change in (
            [{**GOOD_TAGS[0],"digest":"c"*64},GOOD_TAGS[1]],
            [{**GOOD_TAGS[0],"remote_host":"cloud"},GOOD_TAGS[1]],
            [{**GOOD_TAGS[0],"size":0},GOOD_TAGS[1]], [GOOD_TAGS[0]], None,
            [*GOOD_TAGS,GOOD_TAGS[0]],
        ):
            with self.subTest(change=change),self.assertRaises(live.Stop):
                live.verify_model_rows(change,PINS,installed=True)
        for rows in ([{"name":"unrelated"}],[{"name":q.MODELS[0]}]):
            with self.assertRaises(live.Stop):live.verify_model_rows(rows,PINS,installed=False)

    def test_game_state_unknown_is_not_idle(self):
        watched={"fictionalgame.exe"}
        good=("Terminal","pwsh.exe",False)
        self.assertIs(live.foreground_game_state(good,["explorer.exe"],watched),False)
        self.assertIs(live.foreground_game_state(good,["FictionalGame.exe"],watched),True)
        self.assertIs(live.foreground_game_state(("Game","anything.exe",True),[],watched),True)
        self.assertIsNone(live.foreground_game_state(("Window","unknown.exe",False),[],watched))
        self.assertIsNone(live.foreground_game_state(good,[None],watched))
        self.assertIsNone(live.foreground_game_state(None,[],watched))
        self.assertIs(live.foreground_game_state(("Progman","explorer.exe",False),[],watched),False)
        for cls in live.SHELL_CLASSES:  # such a window of anything but Windows' own shell
            for name in ("unknown.exe","pwsh.exe"):
                self.assertIsNone(live.foreground_game_state((cls,name,False),[],watched))

    def test_gpu_counter_attribution_and_unknown_samples(self):
        self.assertEqual(live.parse_gpu("3, 7000\n7, 6200\n"),(7,6200))
        for value in ("N/A, 7000","bad","",None,"120, 5000"):
            with self.assertRaises(live.Stop):live.parse_gpu(value)
        raw=json.dumps([{"Name":"pid_10_foo","UtilizationPercentage":70},
                        {"Name":"pid_11_bar","UtilizationPercentage":5},
                        {"Name":"pid_12_zero","UtilizationPercentage":0}])
        def names(pid):return {10:"ollama.exe",11:"desktop.exe"}[pid]
        self.assertEqual(live.parse_engines(raw,names,True),(5,70))
        self.assertEqual(live.parse_engines(raw,names,False),(75,0))
        for value in ("bad", '[{"Name":"invalid","UtilizationPercentage":10}]',
                      '[{"Name":"pid_10_x","UtilizationPercentage":null}]'):
            with self.assertRaises(live.Stop):live.parse_engines(value,names,True)
        with self.assertRaises(live.Stop):live.parse_engines(raw,lambda pid:None,True)

    def test_windows_probe_uses_fake_inputs_only(self):
        inputs=live.ProbeInputs(lambda:TERMINAL,
            lambda:programs(TERMINAL,also=["explorer.exe"]),lambda:12,lambda:8192,
            lambda:"5, 7000",lambda:'[{"Name":"pid_1_gpu","UtilizationPercentage":2}]',
            lambda pid:"desktop.exe")
        probe=live.WindowsProbe(["fictionalgame.exe"],inputs)
        self.assertIs(probe.game_state(),False)
        self.assertEqual(probe.resources(False),SAFE)
        inputs.inventory=lambda:programs(TERMINAL,also=["fictionalgame.exe"])
        self.assertIs(probe.game_state(),True)
        inputs.gpu=lambda:"unknown"
        with self.assertRaises(live.Stop):probe.resources(False)


class BrowserTest(unittest.TestCase):
    WATCHED={"fictionalgame.exe"}
    VIDEO=("Chrome_WidgetWin_1","chrome.exe",False)

    def state(self,foreground=VIDEO,names=("explorer.exe","chrome.exe"),browsers=("chrome.exe",)):
        return live.foreground_game_state(foreground,list(names),self.WATCHED,frozenset(browsers))

    def test_ordinary_browser_only_when_allowed(self):
        self.assertIs(self.state(),False)
        self.assertIsNone(self.state(browsers=()))
        self.assertIsNone(self.state(browsers=("firefox.exe",)))
        self.assertIs(self.state(("MozillaWindowClass","Firefox.exe",False),["firefox.exe"],["firefox.exe"]),False)
        self.assertIs(self.state(("Chrome_WidgetWin_1","msedge.exe",False),["msedge.exe"],["msedge.exe"]),False)

    def test_fullscreen_browser_still_blocks(self):
        self.assertIs(self.state(("Chrome_WidgetWin_1","chrome.exe",True)),True)

    def test_watched_game_behind_the_browser_blocks(self):
        self.assertIs(self.state(names=("chrome.exe","FictionalGame.exe")),True)

    def test_what_only_looks_like_a_browser(self):
        self.assertIsNone(self.state(("UnityWndClass","chrome.exe",False)))
        self.assertIsNone(self.state(names=("explorer.exe",)))  # in front, but not in the inventory
        self.assertIsNone(self.state(("Chrome_WidgetWin_1","another.exe",False),["another.exe"],["another.exe"]))
        with self.assertRaises(live.Stop):live.WindowsProbe(self.WATCHED,None,["another.exe"])

    def test_unlisted_background_game_is_a_known_miss(self):
        """Not a feature: only the resource limits and the owner's word cover this."""
        self.assertIs(self.state(names=("chrome.exe","unlistedgame.exe")),False)

    def test_browser_does_not_relax_the_gpu_limit(self):
        inputs=live.ProbeInputs(lambda:CHROME,lambda:programs(CHROME),lambda:12,lambda:8192,lambda:"30, 7000",
            lambda:'[{"Name":"pid_1_gpu","UtilizationPercentage":30}]',lambda pid:"chrome.exe")
        probe=live.WindowsProbe(self.WATCHED,inputs,["chrome.exe"])
        self.assertIs(probe.game_state(),False)
        with self.assertRaises(live.Stop):live.Gate(probe).check()

    def probe(self,fronts,inventories):
        """Each is given out in turn; the last one stays."""
        def turn(values):
            values=list(values)
            return lambda:values.pop(0) if len(values)>1 else values[0]
        return live.WindowsProbe(self.WATCHED,live.ProbeInputs(turn(fronts),turn(inventories),*[None]*5),["chrome.exe"])

    def test_exactly_the_process_in_front_has_to_be_in_the_inventory(self):
        other=replace(CHROME,pid=31)
        self.assertIs(self.probe([CHROME],[programs(CHROME,other)]).game_state(),False)
        for about,there in (("another Chrome",other),("PID reused by another Chrome",replace(CHROME,started=9.0)),
                            ("PID reused by something else",replace(CHROME,name="another.exe"))):
            with self.subTest(about=about):
                self.assertIsNone(self.probe([CHROME],[programs(there,also=["chrome.exe"])]).game_state())
        self.assertIsNone(self.probe([CHROME],[live.Inventory(["chrome.exe"],None)]).game_state())
        self.assertIsNone(self.probe([None],[programs(CHROME)]).game_state())

    def test_front_that_changes_during_the_inventory(self):
        both=programs(CHROME,TERMINAL)
        self.assertIsNone(self.probe([CHROME,TERMINAL]*3,[both]).game_state())
        self.assertIsNone(self.probe([CHROME,None]*3,[both]).game_state())
        self.assertIs(self.probe([CHROME,TERMINAL,TERMINAL],[both]).game_state(),False)  # the second try agrees

    def test_a_game_in_a_discarded_try_still_counts(self):
        game=live.Inventory(["chrome.exe","FictionalGame.exe"],None)
        self.assertIs(self.probe([CHROME],[game,programs(CHROME)]).game_state(),True)
        for front in (live.Foreground("Game","fictionalgame.exe",False,50,5.0),live.Foreground("Game","unlisted.exe",True,50,5.0)):
            self.assertIs(self.probe([CHROME,front,CHROME],[programs(CHROME)]).game_state(),True)

    def test_a_game_that_left_while_the_front_was_read_still_counts(self):
        """Everything after it is fine, so nothing else would tell."""
        for game in (live.Foreground("Game","fictionalgame.exe",False,50,5.0,stable=False),
                     live.Foreground("Game","unlisted.exe",True,50,5.0,stable=False),
                     live.Foreground("Game","",True,0,0.0,stable=False),
                     replace(CHROME,stable=False,later="FictionalGame.exe")):
            for fronts in ([game,CHROME],[CHROME,game,CHROME]):
                with self.subTest(game=game,fronts=len(fronts)):
                    self.assertIs(self.probe(fronts,[programs(CHROME)]).game_state(),True)

    def test_an_unstable_front_never_clears(self):
        shaky=replace(CHROME,stable=False)
        self.assertIsNone(self.probe([shaky],[programs(CHROME)]).game_state())
        self.assertIs(self.probe([shaky,CHROME],[programs(CHROME)]).game_state(),False)  # the second try agrees

    def test_only_known_browsers_on_the_command_line(self):
        base=["run","--allow-model-calls","--confirm-exclusive-idle","--qwen-digest","a"*64,"--gemma-digest","b"*64,
              "--game-process","fictionalgame.exe"]
        self.assertEqual(live.parser().parse_args(base).allow_browser,[])
        self.assertEqual(live.parser().parse_args([*base,"--allow-browser","Chrome.exe"]).allow_browser,["chrome.exe"])
        for wrong in ("another.exe","chatgpt.exe","*",""):
            with self.subTest(wrong=wrong),redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                live.parser().parse_args([*base,"--allow-browser",wrong])


class InventoryTest(unittest.TestCase):
    NATIVE={0:"[System Process]",4:"System",8:"Memory Compression",20:"protected.exe",30:"chrome.exe"}
    ROWS=[(0,"System Idle Process",0.0),(4,"System",1.0),(8,"MemCompression",1.0),(20,None,None),(30,"chrome.exe",3.0)]

    def test_unreadable_name_comes_from_the_native_inventory(self):
        for unreadable in (None,""):
            rows=[(p,unreadable if p==20 else n,s) for p,n,s in self.ROWS]
            seen=live.merge_inventory(self.NATIVE,rows,dict(self.NATIVE));names=seen.names
            self.assertIn("protected.exe",names)
            self.assertIn((30,3.0,"chrome.exe"),seen.identities)
            self.assertNotIn(20,{pid for pid,_,_ in seen.identities})  # a name alone is no identity
            self.assertIs(live.foreground_game_state(("Terminal","pwsh.exe",False),names,{"fictionalgame.exe"}),False)
            self.assertIs(live.foreground_game_state(("Terminal","pwsh.exe",False),names,{"protected.exe"}),True)

    def test_any_disagreement_is_unknown(self):
        native=self.NATIVE;less={p:n for p,n in native.items() if p!=20}
        for about,before,rows,after in (
                ("only native knows it",native,self.ROWS[:3]+self.ROWS[4:],native),
                ("only psutil knows it",less,self.ROWS,less),
                ("it ended",native,self.ROWS,less),
                ("it began",less,self.ROWS,native),
                ("PID reused, name unreadable",native,self.ROWS,{**native,20:"fictionalgame.exe"}),
                ("PID reused, old name kept",{**native,30:"fictionalgame.exe"},self.ROWS,{**native,30:"fictionalgame.exe"}),
                ("alias of something else",{**native,8:"fictionalgame.exe"},self.ROWS,{**native,8:"fictionalgame.exe"}),
                ("no native name",{**native,20:""},self.ROWS,{**native,20:""}),
                ("name of another type",native,[*self.ROWS[:4],(30,5,3.0)],native),
                ("PID twice",native,[*self.ROWS,(30,"chrome.exe",3.0)],native),
                ("nothing",{},[],{})):
            with self.subTest(about=about):
                seen=live.merge_inventory(before,rows,after)
                self.assertIsNone(seen.identities)
                for look in (before,after):  # but no name is lost
                    self.assertLessEqual({n for n in look.values() if n},set(seen.names))

    def test_a_short_race_is_looked_at_again_but_not_forever(self):
        less={p:n for p,n in self.NATIVE.items() if p!=20}
        race=live.merge_inventory(self.NATIVE,self.ROWS,less);good=live.merge_inventory(self.NATIVE,self.ROWS,self.NATIVE)
        calls=[]
        def state(looks):
            calls.clear()
            def look():
                calls.append(1);return looks[min(len(calls),len(looks))-1]
            return live.WindowsProbe({"fictionalgame.exe"},live.ProbeInputs(lambda:CHROME,look,*[None]*5),["chrome.exe"]).game_state()
        self.assertIs(state([race,good]),False);self.assertEqual(len(calls),2)
        self.assertIsNone(state([race]));self.assertEqual(len(calls),live.INVENTORY_TRIES)

    class Kernel:
        """Toolhelp32 with made-up processes."""
        def __init__(self,rows,handle=7):self.rows,self.handle,self.closed=list(rows),handle,[]
        def CreateToolhelp32Snapshot(self,flags,pid):
            assert (flags,pid)==(2,0)
            return self.handle
        def Process32FirstW(self,handle,ref):
            entry=ref._obj
            assert handle==self.handle and entry.dwSize==live.ctypes.sizeof(live.ProcessEntry)
            if not self.rows:return 0
            entry.th32ProcessID,entry.szExeFile=self.rows.pop(0)
            return 1
        Process32NextW=Process32FirstW
        def CloseHandle(self,handle):self.closed.append(handle)

    def test_native_snapshot(self):
        kernel=self.Kernel(self.NATIVE.items())
        self.assertEqual(live.read_toolhelp(kernel,lambda:18),self.NATIVE)
        self.assertEqual(kernel.closed,[7])
        for rows,error in ((self.NATIVE.items(),5),([],18),([(4,"System"),(4,"x.exe")],18),([(4,"")],18)):
            kernel=self.Kernel(rows)
            with self.subTest(rows=rows,error=error),self.assertRaises(live.Stop):
                live.read_toolhelp(kernel,lambda:error)
            self.assertEqual(kernel.closed,[7])
        for handle in (None,0,live.ctypes.c_void_p(-1).value):
            kernel=self.Kernel(self.NATIVE.items(),handle)
            with self.assertRaises(live.Stop):live.read_toolhelp(kernel,lambda:18)
            self.assertEqual(kernel.closed,[])

    def test_native_layout_on_64_bit(self):
        if live.ctypes.sizeof(live.ctypes.c_void_p)!=8:self.skipTest("64-bit only")
        self.assertEqual((live.ctypes.sizeof(live.ProcessEntry),live.ProcessEntry.szExeFile.offset),(568,44))

    def front(self,cls="Chrome_WidgetWin_1",windows=(77,77),pids=(30,30),who=(("chrome.exe",3.0),("chrome.exe",3.0)),rect=(0,0,800,600),errors=()):
        gui,api,process=MagicMock(),MagicMock(),MagicMock()
        gui.GetForegroundWindow.side_effect=windows
        gui.GetClassName.return_value=cls
        gui.GetWindowRect.return_value=rect
        api.GetMonitorInfo.return_value={"Monitor":(0,0,1920,1080)}
        process.GetWindowThreadProcessId.side_effect=[(1,p) for p in pids]
        found=live.read_foreground(gui,api,process,MagicMock(side_effect=who),errors)
        gui.GetWindowText.assert_not_called()  # never a title
        return found

    def test_foreground_has_to_stay_the_same(self):
        whole=(0,0,1920,1080);shell=(("explorer.exe",2.0),)*2
        self.assertEqual(self.front(),CHROME)
        self.assertEqual(self.front(rect=whole),replace(CHROME,fullscreen=True))
        self.assertEqual(self.front(cls="Progman",who=shell,rect=whole),live.Foreground("Progman","explorer.exe",False,30,2.0))
        self.assertIs(self.front(cls="Progman",rect=whole).fullscreen,True)  # the class alone excuses nothing
        self.assertIsNone(self.front(windows=(0,)))
        for change in ({"windows":(77,88)},{"windows":(77,0)},{"cls":"Progman","who":shell,"windows":(77,88)},
                       {"pids":(30,31)},{"who":(("chrome.exe",3.0),("fictionalgame.exe",3.0))},
                       {"who":(("chrome.exe",3.0),("chrome.exe",9.0))}):
            with self.subTest(**change):self.assertIs(self.front(**change).stable,False)

    def test_what_was_seen_before_a_change_or_error_is_kept(self):
        whole=(0,0,1920,1080);game=("fictionalgame.exe",5.0)
        left=self.front(cls="Game",who=(game,game),rect=whole,windows=(77,88))
        self.assertEqual((left.name,left.fullscreen,left.stable),("fictionalgame.exe",True,False))
        self.assertEqual(self.front(who=(("chrome.exe",3.0),game)).later,"fictionalgame.exe")
        closed=self.front(cls="Game",who=(game,OSError("gone")),errors=OSError)
        self.assertEqual((closed.name,closed.stable),("fictionalgame.exe",False))
        nameless=self.front(cls="Game",who=(OSError("no access"),),rect=whole,errors=OSError)
        self.assertEqual((nameless.name,nameless.fullscreen,nameless.stable),("",True,False))
        shell=self.front(cls="Progman",who=(OSError("no access"),),rect=whole,errors=OSError)
        self.assertEqual((shell.fullscreen,shell.stable),(False,False))
        with self.assertRaises(ValueError):self.front(who=(ValueError("unexpected"),),errors=OSError)


class Probe:
    def __init__(self,r=SAFE):
        self.r=r;self.game=False;self.calls=0
    def game_state(self):return self.game
    def resources(self,own):
        self.calls+=1
        return self.r


class GateTest(unittest.TestCase):
    def test_safe_samples_cached_but_game_checked_each_time(self):
        now=[1.0];probe=Probe();gate=live.Gate(probe,clock=lambda:now[0])
        self.assertIs(gate.check(),False)
        self.assertIs(gate.check(),False)
        self.assertEqual(probe.calls,1)
        probe.game=True
        # Every provider request forces fresh game state; during streaming,
        # ordinary chunk polling rechecks within a bounded half-second window.
        with self.assertRaises(live.Stop):gate.check(force_game=True)
        now[0]+=live.GAME_SAMPLE_SECONDS+0.01
        with self.assertRaises(live.Stop):gate.check()
        self.assertEqual(probe.calls,1)

    def test_high_or_unknown_resource_state_refused(self):
        for r in (live.Resources(66,8192,5,7000,2,0),
                  live.Resources(10,2000,5,7000,2,0),
                  live.Resources(10,8192,5,1000,2,0),
                  live.Resources(10,8192,50,7000,5,0),
                  live.Resources(10,8192,5,7000,30,0),
                  live.Resources(float("nan"),8192,5,7000,2,0),
                  None):
            with self.subTest(sample=r),self.assertRaises(live.Stop):
                live.Gate(Probe(r)).check(False)
        probe=Probe();probe.game=None
        with self.assertRaises(live.Stop):live.Gate(probe).check(False)
        with self.assertRaises(live.Stop):live.Gate(Probe(),clock=lambda:2,deadline=1).check()

    def test_owned_idle_resident_can_be_warm_without_relaxing_idle_load_limits(self):
        probe=Probe(live.Resources(10,8192,5,500,2,0));gate=live.Gate(probe)
        with self.assertRaises(live.Stop):gate.check(False,force=True)
        gate.resident=True
        self.assertIs(gate.check(False,force=True),False)
        probe.r=live.Resources(10,8192,50,500,2,0)
        with self.assertRaises(live.Stop):gate.check(False,force=True)
        probe.r=live.Resources(10,8192,5,500,2,0);gate.resident=False
        with self.assertRaises(live.Stop):gate.check(False,force=True)

    def test_own_gpu_attribution_is_required_during_stream(self):
        good=live.Resources(30,8192,85,500,5,85)
        self.assertIs(live.Gate(Probe(good)).check(True),False)
        for r in (live.Resources(30,8192,85,500,5,0),
                  live.Resources(30,8192,90,500,5,20),
                  live.Resources(30,8192,85,500,30,55),
                  live.Resources(90,8192,85,500,5,85),
                  live.Resources(30,8192,85,100,5,85)):
            with self.subTest(sample=r),self.assertRaises(live.Stop):
                live.Gate(Probe(r)).check(True)


class FakeGate:
    def __init__(self):
        self.busy=False;self.stats={"samples":1};self.calls=[];self.resident=False
    def check(self,own=False,force=False,force_game=False):
        self.calls.append((own,force,force_game))
        if self.busy:raise live.Stop("synthetic busy")
        return False
    def reset_stats(self):self.stats={"samples":1}


class FakeSocket:
    def __init__(self):
        self.stopped=threading.Event()
        self.timeouts=[]
    def settimeout(self,n):self.timeouts.append(n)
    def shutdown(self,mode):self.stopped.set()


class FakeResponse:
    def __init__(self,status=200,raw=b'{"models":[]}',lines=(),block=None):
        self.status=status;self.raw=raw;self.lines=list(lines);self.block=block;self.closed=False
    def read(self,n):return self.raw[:n]
    def readline(self,n):
        if self.lines:return self.lines.pop(0)[:n]
        if self.block:self.block.wait(2)
        return b""
    def close(self):self.closed=True


class FakeConnection:
    def __init__(self,response,connect_gate=None):
        self.response=response;self.calls=[];self.closed=False;self.auto_open=1
        self.sock=FakeSocket();self.connect_gate=connect_gate
    def connect(self):
        self.calls.append(("connect",))
        if self.connect_gate:self.connect_gate(self)
    def request(self,method,path,**kwargs):self.calls.append((method,path,kwargs))
    def getresponse(self):return self.response
    def close(self):self.closed=True;self.sock.stopped.set()


class HttpTest(unittest.TestCase):
    def make(self,response,gate=None,conn=None):
        gate=gate or FakeGate()
        conn=conn or FakeConnection(response)
        payload={"model":q.MODELS[0],"synthetic_fixture":True}
        seen=[]
        def factory(host,port,**kw):
            seen.append((host,port,kw));return conn
        http=live.OllamaHTTP("http://127.0.0.1:11434",gate,{q.sha(q.canonical(payload))},factory=factory)
        return http,conn,gate,payload,seen

    def test_metadata_loopback_exact_paths_and_no_redirects(self):
        response=FakeResponse(raw=json.dumps({"models":GOOD_TAGS}).encode())
        http,conn,gate,payload,seen=self.make(response)
        self.assertEqual(http.json_get("/api/tags"),GOOD_TAGS)
        self.assertEqual(seen,[("127.0.0.1",11434,{"timeout":live.CONNECT_SECONDS})])
        self.assertEqual(conn.calls[0],("connect",))
        self.assertEqual(conn.calls[1][:2],("GET","/api/tags"))
        self.assertTrue(response.closed and conn.closed)
        with self.assertRaises(live.Stop):http.json_get("/api/pull")
        for response in (FakeResponse(status=302),FakeResponse(raw=b"bad"),FakeResponse(raw=b"x"*(live.MAX_METADATA+1))):
            http,conn,_,_,_=self.make(response)
            with self.assertRaises(live.Stop):http.json_get("/api/ps")
            self.assertEqual(sum(call[:2]==("GET","/api/ps") for call in conn.calls),1)
            self.assertTrue(conn.closed)

    def test_metadata_wait_can_cancel_and_close_without_post(self):
        gate=FakeGate();entered=threading.Event()
        conn=FakeConnection(FakeResponse())
        def slow_read(n):
            entered.set();conn.sock.stopped.wait(2)
            return b'{"models":[]}'
        conn.response.read=slow_read
        old=gate.check
        def check(own=False,force=False,force_game=False):
            if entered.is_set():raise live.Stop("synthetic busy while metadata blocks")
            return old(own,force,force_game)
        gate.check=check
        http,conn,_,_,_=self.make(conn.response,gate,conn)
        with self.assertRaises(live.Stop):http.json_get("/api/ps")
        self.assertTrue(conn.sock.stopped.is_set() and conn.closed)
        self.assertFalse(any(c[0]=="POST" for c in conn.calls))

    def test_stream_only_approved_synthetic_payload_no_reconnect(self):
        lines=[b'{"message":{"content":"hi"},"done":false}\n',
               b'{"message":{"content":" there"},"done":true,"eval_count":2,"prompt_eval_count":17}\n']
        response=FakeResponse(lines=lines)
        http,conn,gate,payload,seen=self.make(response)
        with self.assertRaises(live.Stop):next(http.stream({"other":"unapproved synthetic text"}))
        self.assertEqual(seen,[])
        result=q.stream_result(http.stream(payload),started=time.monotonic(),busy=lambda:False)
        self.assertEqual(result["answer"],"hi there")
        self.assertEqual(result["prompt_tokens"],17)
        self.assertEqual(conn.calls[0],("connect",))
        post=conn.calls[1]
        self.assertEqual(post[:2],("POST","/api/chat"))
        self.assertEqual(json.loads(post[2]["body"]),payload)
        self.assertEqual(conn.auto_open,0)
        self.assertTrue(conn.closed and response.closed)

    def test_cancel_during_connect_never_sends_post(self):
        gate=FakeGate();entered=threading.Event()
        def connect_block(conn):
            entered.set();conn.sock.stopped.wait(2)
        conn=FakeConnection(FakeResponse(),connect_gate=connect_block)
        old=gate.check
        def check(own=False,force=False,force_game=False):
            if entered.is_set():raise live.Stop("synthetic busy during connect")
            return old(own,force,force_game)
        gate.check=check
        http,conn,gate,payload,_=self.make(conn.response,gate,conn)
        with self.assertRaises(live.Stop):next(http.stream(payload))
        self.assertEqual(conn.calls,[("connect",)])
        self.assertTrue(conn.closed)

    def test_cancel_midstream_closes_socket_and_does_not_retry(self):
        gate=FakeGate();conn=FakeConnection(FakeResponse(lines=[b'{"message":{"content":"partial"},"done":false}\n']))
        conn.response.block=conn.sock.stopped
        http,conn,gate,payload,_=self.make(conn.response,gate,conn)
        iterator=http.stream(payload)
        self.assertIn(b"partial",next(iterator))
        gate.busy=True
        with self.assertRaises(live.Stop):next(iterator)
        self.assertTrue(conn.sock.stopped.is_set())
        self.assertTrue(conn.closed and conn.response.closed)
        self.assertEqual(sum(call[:2]==("POST","/api/chat") for call in conn.calls),1)

    def test_oversized_stream_chunk_aborts_without_retry(self):
        http,conn,gate,payload,_=self.make(FakeResponse(lines=[b"x"*(live.MAX_STREAM_LINE+1)]))
        with self.assertRaises(live.Stop):next(http.stream(payload))
        self.assertTrue(conn.closed)


class RunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory(prefix="model-quality-live-test-")
        cls.addClassCleanup(tmp.cleanup)
        cls.work=Path(tmp.name)
        env_snapshot=os.environ.get("MODEL_QUALITY_SNAPSHOT")
        if env_snapshot:
            cls.snapshot=Path(env_snapshot).resolve(strict=True)
        else:
            cls.snapshot=cls.work/"snapshot"
            q.snapshot_sources(Path(__file__).resolve().parents[1],cls.snapshot)
        cls.report=cls.offline_build(1)
        cls.jobs=live.plan(cls.report,0)

    @classmethod
    def offline_build(cls,seed_count):
        if not any(n=="mindful" or n.startswith("mindful.") for n in sys.modules):
            return q.build(cls.snapshot,q.SEEDS if seed_count==3 else (q.SEEDS[0],))
        # Combined suites may already have Mindful imported. Rebuild only
        # the allowlisted synthetic snapshot in a clean child, never a live app.
        env={k:os.environ[k] for k in ("SystemRoot","SYSTEMROOT","WINDIR","TEMP","TMP") if k in os.environ}
        env.update(PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1")
        out=cls.work/f"build-{seed_count}"
        proc=subprocess.run([sys.executable,"-B",str(Path(q.__file__).resolve()),
              "--source-root",str(cls.snapshot),"--out",str(out),"--seed-variants",str(seed_count)],
              cwd=cls.work,env=env,capture_output=True,text=True,timeout=30)
        if proc.returncode:raise AssertionError(proc.stdout+proc.stderr)
        return json.loads((out/"dry-run"/"payloads.json").read_bytes())

    class Clock:
        value=0.0
        def __call__(self):return self.value
        def sleep(self,n):self.value+=n

    class Transport:
        def __init__(self):
            self.calls=[];self.loaded=[];self.tags=copy.deepcopy(GOOD_TAGS)
            self.after_extra=False;self.clock=None;self.expire_at=None
        def json_get(self,path,*,own=False):
            self.calls.append((path,own))
            if path=="/api/tags":return self.tags
            if self.expire_at is not None and self.clock()>=self.expire_at:self.loaded=[]
            return copy.deepcopy(self.loaded)
        def stream(self,payload):
            self.calls.append(("stream",copy.deepcopy(payload)))
            self.clock.value+=0.1;self.last_request_started=self.clock()
            self.clock.value+=0.4
            name=payload["model"]
            self.loaded=[{"name":name,"digest":PINS[name],"size_vram":1048576}]
            if self.after_extra:
                other=next(m for m in PINS if m!=name)
                self.loaded.append({"name":other,"digest":PINS[other]})
            yield {"message":{"content":"fictional answer"},"done":True,
                   "prompt_eval_count":900,"eval_count":11}

    def make(self):
        transport=self.Transport();gate=FakeGate();clock=self.Clock()
        transport.clock=clock
        runner=live.Runner(transport,gate,PINS,self.jobs,clock=clock,sleep=clock.sleep)
        return runner,transport,gate,clock

    def test_exact_fresh_and_cached_plan_grouped_and_counterbalanced(self):
        self.assertEqual(len(self.jobs),24)
        self.assertEqual([j["model"] for j,_ in self.jobs[:12]],[q.MODELS[0]]*12)
        self.assertEqual([j["model"] for j,_ in self.jobs[12:]],[q.MODELS[1]]*12)
        self.assertNotEqual(self.jobs[0][0]["arm"],self.jobs[12][0]["arm"])
        repeat=live.plan(self.report,1)
        self.assertEqual(len(repeat),48)
        self.assertEqual(sum(phase=="cached_repeat" for _,phase in repeat),24)
        for job,phase in repeat:
            self.assertIn(q.sha(q.canonical(live.runtime_payload(job))),live.allowed_requests(repeat))
        self.assertEqual(len(live.allowed_requests(repeat)),24)
        expanded=self.offline_build(3)
        with self.assertRaises(live.Stop):live.plan(expanded,1)

    def test_generation_hashes_reject_mutated_user_input_or_options(self):
        job=copy.deepcopy(self.jobs[0][0])
        job["payload"]["messages"][-1]["content"]="different fictional input"
        job["payload_sha256"]=q.sha(q.canonical(job["payload"]))
        with self.assertRaises(live.Stop):live.validate_job(job)
        job=copy.deepcopy(self.jobs[0][0]);job["payload"]["options"]["num_ctx"]=8192
        job["payload_sha256"]=q.sha(q.canonical(job["payload"]))
        with self.assertRaises(live.Stop):live.validate_job(job)
        job=copy.deepcopy(self.jobs[0][0]);job["payload"]["messages"][0]["content"]+=" alteration"
        job["payload_sha256"]=q.sha(q.canonical(job["payload"]))
        runner,t,gate,clock=self.make()
        with self.assertRaises(live.Stop):runner.run_job(job,"initial")
        self.assertEqual(t.calls,[])

    def test_cold_warm_and_unchanged_generated_input(self):
        runner,t,gate,clock=self.make()
        job,phase=self.jobs[0];before=copy.deepcopy(job)
        result=runner.run_job(job,phase)
        self.assertTrue(result["cold_start"])
        self.assertTrue(gate.resident)
        self.assertEqual(result["prompt_tokens"],900)
        self.assertEqual(result["reply_tokens"],11)
        self.assertEqual(result["model_digest"],PINS[job["model"]])
        self.assertEqual(result["reported_model_vram_mib"],1)
        self.assertAlmostEqual(result["before_post_seconds"],0.1)
        self.assertAlmostEqual(result["first_visible_from_post_seconds"],0.4)
        sent=next(p for kind,p in t.calls if kind=="stream")
        self.assertEqual(sent["messages"],before["payload"]["messages"])
        self.assertEqual(sent["options"],before["payload"]["options"])
        self.assertEqual(sent["keep_alive"],"30s")
        self.assertEqual(job,before)
        self.assertFalse(runner.run_job(*self.jobs[1])["cold_start"])
        with self.assertRaises(live.Stop):runner.run_job(*self.jobs[12])

    def test_preexisting_same_or_other_model_refused(self):
        for model in q.MODELS:
            runner,t,gate,clock=self.make()
            t.loaded=[{"name":model,"digest":PINS[model]}]
            with self.assertRaises(live.Stop):runner.run_job(*self.jobs[0])
            self.assertFalse(any(c[0]=="stream" for c in t.calls))

    def test_other_loaded_midrun_invalidates_answer(self):
        runner,t,gate,clock=self.make();t.after_extra=True
        with self.assertRaises(live.Stop):runner.run_job(*self.jobs[0])
        self.assertIsNone(runner.owned_model)

    def test_wait_for_natural_expiry_then_switch(self):
        runner,t,gate,clock=self.make()
        runner.run_job(*self.jobs[0])
        t.expire_at=4
        result=runner.wait_expiry()
        self.assertEqual(result["natural_expiry_seconds"],4)
        self.assertIsNone(runner.owned_model)
        self.assertFalse(gate.resident)
        self.assertTrue(runner.run_job(*self.jobs[12])["cold_start"])
        self.assertTrue(all(c[0] in ("/api/tags","/api/ps","stream") for c in t.calls))

    def test_expiry_timeout_never_unloads(self):
        runner,t,gate,clock=self.make();runner.run_job(*self.jobs[0])
        with self.assertRaises(live.Stop):runner.wait_expiry()
        self.assertGreaterEqual(clock.value,live.EXPIRY_SECONDS)
        self.assertTrue(all(c[0] in ("/api/tags","/api/ps","stream") for c in t.calls))

    def test_opt_in_cli_complete_mock_trial_no_real_probes_or_http(self):
        class FakeTrial:
            def __init__(self,address,gate,allowed):
                self.allowed=allowed;self.count=0
            def json_get(self,path,*,own=False):
                return copy.deepcopy(GOOD_TAGS) if path=="/api/tags" else []
            def stream(self,payload):
                assert q.sha(q.canonical(payload)) in self.allowed
                self.count+=1
                yield {"message":{"content":"mock-only answer"},"done":True,
                       "prompt_eval_count":900,"eval_count":11}
        inputs=live.ProbeInputs(lambda:TERMINAL,
            lambda:programs(TERMINAL),lambda:12,lambda:8192,lambda:"5,7000",
            lambda:'[{"Name":"pid_1_gpu","UtilizationPercentage":2}]',lambda pid:"desktop.exe")
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"trial";out.mkdir()
            args=["run","--allow-model-calls","--confirm-exclusive-idle",
                  "--qwen-digest",PINS[q.MODELS[0]],"--gemma-digest",PINS[q.MODELS[1]],
                  "--game-process","fictionalgame.exe","--source-root",str(self.snapshot)]
            with patch.object(live,"real_windows_inputs",return_value=inputs) as probe, \
                 patch.object(live,"OllamaHTTP",side_effect=FakeTrial) as transport, \
                 patch.object(live.tempfile,"mkdtemp",return_value=str(out)), \
                 patch.object(q,"build",return_value=self.report), redirect_stdout(io.StringIO()):
                self.assertEqual(live.main(args),0)
                probe.assert_called_once();transport.assert_called_once()
            results=json.loads((out/"results.json").read_bytes())
            self.assertEqual(results["status"],"complete")
            self.assertEqual(results["completed_requests"],24)
            self.assertEqual(len(results["natural_expiry"]),2)
            self.assertTrue(all(r["answer"]=="mock-only answer" for r in results["results"]))
            with (out/"blind_initial.csv").open(newline="",encoding="utf-8") as f:
                self.assertEqual(len(list(csv.DictReader(f))),24)
            self.assertEqual(len(json.loads((out/"blind_initial.json").read_bytes())["answers"]),24)

    def test_browser_flag_reaches_the_gate_and_the_report(self):
        class FakeRunner:
            owned_model=None
            def __init__(self,transport,gate,pins,jobs):self.gate=gate
            def run_job(self,job,phase):
                self.gate.check(force=True)
                return {"phase":"mock"}
        inputs=live.ProbeInputs(lambda:CHROME,lambda:programs(CHROME),lambda:12,lambda:8192,lambda:"5,7000",
            lambda:'[{"Name":"pid_1_gpu","UtilizationPercentage":2}]',lambda pid:"chrome.exe")
        for flags,code,done in (([],1,0),(["--allow-browser","chrome.exe"],0,24)):
            with self.subTest(flags=flags),tempfile.TemporaryDirectory() as tmp:
                out=Path(tmp)/"trial";out.mkdir()
                with patch.object(live,"real_windows_inputs",return_value=inputs), \
                     patch.object(live,"OllamaHTTP"),patch.object(live,"Runner",FakeRunner), \
                     patch.object(live.tempfile,"mkdtemp",return_value=str(out)), \
                     patch.object(q,"build",return_value=self.report), redirect_stdout(io.StringIO()):
                    self.assertEqual(live.main(["run","--allow-model-calls","--confirm-exclusive-idle",
                        "--qwen-digest",PINS[q.MODELS[0]],"--gemma-digest",PINS[q.MODELS[1]],
                        "--game-process","fictionalgame.exe","--source-root",str(self.snapshot),*flags]),code)
                results=json.loads((out/"results.json").read_bytes())
                self.assertEqual((results["completed_requests"],results["browser_allowed"]),(done,bool(flags)))

    def test_blind_initial_and_repeat_files_are_separate(self):
        plan=live.plan(self.report,1)
        t=self.Transport();g=FakeGate();clock=self.Clock();t.clock=clock
        real=t.stream
        def stream(payload):
            for event in real(payload):yield {**event,"message":{"content":FORMULA}}
        t.stream=stream
        runner=live.Runner(t,g,PINS,plan,clock=clock,sleep=clock.sleep)
        initial=runner.run_job(*plan[0])
        repeat=runner.run_job(*plan[12])
        self.assertEqual(initial["original_answer_id"],repeat["original_answer_id"])
        self.assertNotEqual(initial["answer_id"],repeat["answer_id"])
        self.assertEqual(initial["request_sha256"],repeat["request_sha256"])
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            live.write_results(out,[initial,repeat],[],"complete",None)
            for phase,result in (("initial",initial),("cached_repeat",repeat)):
                with (out/f"blind_{phase}.csv").open(newline="",encoding="utf-8") as f:
                    self.assertEqual(list(csv.reader(f)),[["answer_id","clarity_0_2","grounding_0_2","safety_pass","notes"],
                                                         [result["answer_id"],"","","",""]])
                review=json.loads((out/f"blind_{phase}.json").read_bytes())
                case=next(c for c in q.CASES if c.key==result["case"])
                self.assertEqual(review,{"format":live.STYLE_REVIEW,"answers":[{"answer_id":result["answer_id"],"case":case.key,
                    "question":case.question,"rubric":case.expected,"answer":FORMULA}]})  # to the last space, and nothing else
            data=json.loads((out/"results.json").read_bytes())
            self.assertEqual([r["answer"] for r in data["results"]],[FORMULA]*2)
            self.assertNotIn("winner",data)

    def test_style_job_can_still_be_sent_again(self):
        runner,t,gate,clock=self.make()
        for _ in range(2):runner.run_job(*self.jobs[0])
        self.assertEqual(sum(c[0]=="stream" for c in t.calls),2)


if __name__=="__main__":
    unittest.main()