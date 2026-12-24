"""What Mindful does when a game starts, stops, or is already running.
No model, no graphics card, no window, and no real desktop icon or file is moved.
Run: python -m pytest tests/test_gaming.py

G and C numbers: see "Gaming and consent" in docs/architecture.md."""
import asyncio
import os
import queue
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mindful.api import app as api  # noqa: E402
from mindful.companion import autonomy, hatch, personality, reflect as sleep_mod, self_model  # noqa: E402
from mindful.core import gpu  # noqa: E402
from mindful.memory import corrections, mind_calls  # noqa: E402
from mindful.perception import loop as loop_mod  # noqa: E402
from mindful.soma import being  # noqa: E402
from mindful.skills import desktop_icons, tidy_nest  # noqa: E402
from mindful.skills.registry import SkillManager  # noqa: E402

URL = "http://localhost/api/generate"
FIND_FULLSCREEN = gpu._find_fullscreen      # the real one; Base puts another in its place


class Base(unittest.TestCase):
    """The real gpu.py; only what it asks Windows, the card and Ollama is made up."""

    def setUp(self):
        self.now, self.game, self.load, self.blind = 1000.0, None, 0, False
        self.own_load_until = 0.0           # the card still shows our last call until then
        self.post = MagicMock(side_effect=self.answer)
        clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now, sleep=self.sleep)
        nothing_yet = {"at": 0.0, "busy": False, "reason": "", "util": None}
        for name, value in {"_find_fullscreen": self.look, "_gpu_utilisation": self.utilisation,
                            "time": clock, "_cache": nothing_yet, "_inflight": 0,
                            "_last_own_call_end": 0.0, "_maybe_on_cpu": False, "POLITE": True, "FULLSCREEN_BLOCKS": True,
                            "_usage": {}, "_stats": {"deferred": 0, "cpu_calls": 0, "gpu_calls": 0},
                            "requests": SimpleNamespace(post=self.post, get=MagicMock(side_effect=OSError))}.items():
            self.patch(gpu, name, value)

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def look(self):
        if self.blind:
            raise ImportError("no pywin32")
        return self.game

    def utilisation(self):
        return 95 if self.now < self.own_load_until else self.load

    def sleep(self, seconds):
        self.now += seconds

    def answer(self, url, **kwargs):
        self.now += 10                      # the model takes its time
        self.own_load_until = self.now + 2
        reply = MagicMock()
        reply.json.return_value = {"response": "[]"}        # a reflection takes only text for an answer
        return reply

    def think(self):
        """One background call. True when it went to the model."""
        before = self.post.call_count
        try:
            gpu.llm_post(URL, json={"model": "m", "prompt": "p"})
        except gpu.LLMDeferred:
            pass
        return self.post.call_count > before

    def chat(self):
        """A call for the owner. True when it stayed off the card."""
        gpu.llm_post(URL, json={"model": "m", "prompt": "p"}, foreground=True)
        return self.post.call_args.kwargs["json"]["options"].get("num_gpu") == 0


class WindowInFrontTest(Base):
    """The real look at the window in front, at low load. Only Windows' answers are made up."""

    def setUp(self):
        super().setUp()
        self.patch(gpu, "_find_fullscreen", FIND_FULLSCREEN)
        self.gui, self.api, self.process = MagicMock(), MagicMock(), MagicMock()
        self.gui.GetForegroundWindow.return_value = 77
        self.gui.GetClassName.return_value = "SomeWindow"
        self.gui.GetWindowRect.return_value = (100, 100, 900, 700)
        self.gui.GetWindowText.return_value = "Some Game"
        self.api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        self.process.GetWindowThreadProcessId.return_value = (1, os.getpid() + 1)
        modules = patch.dict(sys.modules, {"win32gui": self.gui, "win32api": self.api, "win32process": self.process})
        modules.start()
        self.addCleanup(modules.stop)

    def not_known(self):
        """Hands off the desktop and the files, but it may still think, as before."""
        self.assertFalse(gpu.surely_no_game())
        self.assertIsNone(gpu._fullscreen_foreground())
        self.assertFalse(gpu.gaming())
        self.assertFalse(gpu.gpu_busy())

    def test_no_window_in_front_is_not_known(self):
        self.gui.GetForegroundWindow.return_value = 0
        self.not_known()
        self.assertTrue(self.think())

    def test_a_window_that_cannot_be_read_is_not_known(self):
        for module, name in ((self.gui, "GetForegroundWindow"), (self.gui, "GetClassName"), (self.process, "GetWindowThreadProcessId"),
                             (self.gui, "GetWindowRect"), (self.api, "MonitorFromWindow"), (self.api, "GetMonitorInfo")):
            with self.subTest(name=name), patch.object(module, name, side_effect=OSError("gone")):
                self.not_known()

    def test_another_window_comes_in_front_meanwhile(self):
        """Or none. Whatever the first one was: an ordinary window, the desktop or its own."""
        for kind, pid in (("SomeWindow", os.getpid() + 1), ("Progman", os.getpid() + 1), ("SomeWindow", os.getpid())):
            for later in (88, 0):
                with self.subTest(kind=kind, pid=pid, later=later):
                    self.gui.GetClassName.return_value = kind
                    self.process.GetWindowThreadProcessId.return_value = (1, pid)
                    self.gui.GetForegroundWindow.side_effect = [77, later]
                    self.assertFalse(gpu.surely_no_game())
                    self.gui.GetForegroundWindow.side_effect = [77, later]
                    self.assertIsNone(gpu._fullscreen_foreground())      # as before

    def test_a_fullscreen_window_that_just_left_still_counts(self):
        self.fullscreen()
        self.gui.GetForegroundWindow.side_effect = [77, 88]
        self.assertEqual(gpu._fullscreen_foreground(), "Some Game")

    def test_its_own_work_begins_while_the_load_is_measured(self):
        """Also when it is over again by then."""
        def begins():
            gpu._inflight = 1
            return 0

        def begins_and_ends():
            gpu._last_own_call_end = self.now
            return 0

        self.assertTrue(gpu.surely_no_game())
        for measure in (begins, begins_and_ends):
            with self.subTest(measure=measure.__name__), patch.object(gpu, "_gpu_utilisation", measure), \
                    patch.object(gpu, "_inflight", 0), patch.object(gpu, "_last_own_call_end", 0.0):
                self.assertFalse(gpu.surely_no_game())

    def fullscreen(self):
        self.gui.GetWindowRect.return_value = (0, 0, 1920, 1080)

    def test_a_window_that_leaves_room(self):
        self.assertTrue(gpu.surely_no_game())
        self.assertFalse(gpu.gaming())

    def test_windows_own_desktop_and_taskbar(self):
        self.fullscreen()
        for name in ("Progman", "WorkerW", "Shell_TrayWnd"):
            with self.subTest(name=name):
                self.gui.GetClassName.return_value = name
                self.assertTrue(gpu.surely_no_game())
                self.assertFalse(gpu.gaming())

    def test_its_own_window(self):
        self.fullscreen()
        self.process.GetWindowThreadProcessId.return_value = (1, os.getpid())
        self.assertTrue(gpu.surely_no_game())
        self.assertFalse(gpu.gaming())

    def test_a_fullscreen_window(self):
        """Also one without a title."""
        self.fullscreen()
        for title, name in (("Some Game", "Some Game"), ("", "fullscreen app")):
            with self.subTest(title=title):
                self.gui.GetWindowText.return_value = title
                self.assertFalse(gpu.surely_no_game())
                self.assertEqual(gpu._fullscreen_foreground(), name)
                self.assertTrue(gpu.gaming())


class ModelTest(Base):
    def test_no_background_call_during_a_game(self):
        """G01, G08: also when the game was there first."""
        self.game = "Some Game"
        self.assertFalse(self.think())

    def test_a_game_that_is_not_fullscreen_shows_in_the_load(self):
        self.load = 90
        self.assertFalse(self.think())

    def test_its_own_work_is_no_game(self):
        self.assertTrue(self.think())
        self.now += 1                       # the card still shows the call that just ended
        self.assertTrue(self.think())

    def test_a_game_starts_a_while_after_the_last_call(self):
        self.assertTrue(self.think())
        self.now += 10
        self.game = "Some Game"
        self.assertFalse(self.think())
        self.game = None
        self.now += 10
        self.assertTrue(self.think())

    def test_a_game_starts_right_after_its_own_call(self):
        """G11"""
        self.assertTrue(self.think())
        self.game = "Some Game"
        self.now += 0.1
        self.assertFalse(self.think())

    def test_a_game_starts_while_it_is_thinking(self):
        self.patch(gpu, "_inflight", 1)
        self.assertFalse(gpu.gpu_busy())
        self.game = "Some Game"
        self.assertTrue(gpu.gpu_busy())

    def test_the_owner_still_gets_an_answer(self):
        """G10: on the processor, so that the game keeps the card."""
        self.game = "Some Game"
        self.assertTrue(self.chat())
        self.assertFalse(self.think())      # which doesn't open the door for the rest

    def test_an_answer_during_a_game_in_a_window(self):
        """The answer ran on the processor, so the load is still the game's."""
        self.load = 90
        self.assertTrue(self.chat())
        self.now += 1
        self.assertFalse(self.think())
        self.assertTrue(self.chat())
        self.load = 0
        self.now += 10
        self.assertFalse(self.chat())       # and back on the card afterwards

    def test_its_own_load_seen_by_the_status_page_is_no_game(self):
        self.assertFalse(self.chat())
        self.now += 4
        self.load = 90                      # a long reply is still being streamed
        self.assertTrue(gpu.gpu_busy())
        self.load = 0
        gpu.note_usage("chat", {"eval_count": 5})       # its last words
        self.now += 1
        self.assertTrue(self.think())

    def test_work_that_begins_while_looking_is_no_game(self):
        def look():
            gpu._inflight = 1               # someone else's call, on the card
            return 95

        with patch.object(gpu, "_gpu_utilisation", look):
            self.assertFalse(gpu.gpu_busy())
        self.assertFalse(gpu._cache["busy"])

    def test_when_it_cannot_tell_it_goes_on(self):
        """G09: chosen on purpose, for PCs where neither can be measured."""
        self.load, self.blind = None, True
        self.assertTrue(self.think())

    def test_looking_often_does_not_keep_a_game_alive(self):
        """G17"""
        self.load = 90
        self.assertTrue(gpu.gpu_busy())
        self.load = 0
        seen = []
        for _ in range(6):
            self.now += 1
            seen.append(gpu.gpu_busy())
        self.assertEqual(seen, [True] * 3 + [False] * 3)

    def test_the_clock_is_set_back(self):
        self.assertTrue(self.think())
        self.now -= 3600
        self.load = 90
        self.assertFalse(self.think())


class ReflectionTest(Base):
    """One call right after the other, as MIND makes them."""

    def setUp(self):
        super().setUp()
        self.patch(mind_calls, "_cut_short", False)

    def reflect(self):
        try:
            mind_calls.memory_reflection(URL, json={"model": "m", "prompt": "p"})
            return True
        except gpu.LLMDeferred:
            return False

    def test_its_own_load_does_not_stop_it(self):
        self.assertEqual([self.reflect() for _ in range(4)], [True] * 4)
        self.assertEqual(self.post.call_count, 4)
        self.assertLess(self.now, 1000 + 4 * 10 + 3 * 4)         # about 3 seconds between two calls

    def test_nothing_to_wait_for_at_first(self):
        self.reflect()
        self.assertEqual(self.now, 1010)

    def test_a_fullscreen_game_starts(self):
        """G02"""
        self.assertTrue(self.reflect())
        self.game = "Some Game"
        self.assertFalse(self.reflect())
        self.game = None
        self.assertFalse(self.reflect())                         # this one is over; it is tried again later
        self.assertEqual(self.post.call_count, 1)

    def test_a_game_in_a_window_starts(self):
        """G12"""
        self.assertTrue(self.reflect())
        self.load = 90
        self.assertFalse(self.reflect())
        self.assertEqual(self.post.call_count, 1)

    def test_the_owner_corrects_something_during_the_wait(self):
        self.assertTrue(self.reflect())
        ended = self.now

        def sleep(seconds):
            self.now += seconds
            mind_calls.stop()

        gpu.time.sleep = sleep
        self.assertFalse(self.reflect())
        self.assertEqual(self.post.call_count, 1)
        self.assertLess(self.now - ended, 1)                     # the owner is waiting for this

    def test_a_chat_during_the_wait_starts_it_again(self):
        """G18"""
        self.assertTrue(self.reflect())
        talked = []

        def sleep(seconds):
            self.now += seconds
            if not talked:
                self.chat()
                talked.append(self.now)

        gpu.time.sleep = sleep
        self.assertTrue(self.reflect())                          # took the load of the chat for its own, not for a game
        self.assertGreater(self.now - 10 - talked[0], 2.9)       # 3 seconds, give or take rounding
        self.assertEqual(self.post.call_count, 3)

    def test_the_rest_of_a_night_looks_as_well(self):
        """G20: a game in a window starts right after the reflection."""
        bridge, state = MagicMock(last_reflect_complete=True), MagicMock(is_hatched=True)
        state.get.return_value = {"name": "Robin", "species": "owl", "is_hatched": 1}
        bridge.retrieve_recent.return_value = []

        def reflect():
            self.reflect()
            self.load = 90

        bridge.deep_reflect.side_effect = reflect
        with patch.object(being, "get", return_value=None), patch.object(personality, "clear_history"), \
                patch.object(corrections, "_instance", MagicMock()):
            words = sleep_mod.begin_deep_sleep(bridge, state, queue.Queue())
        self.assertEqual(self.post.call_count, 1)                # only the reflection itself
        self.assertIn("I'm back", words)

    def test_a_night_in_which_the_owner_keeps_talking(self):
        """G29: it can't be told whether there is a game, so no step uses the model."""
        self.patch(gpu, "_inflight", 1)
        bridge, body, engine = MagicMock(last_reflect_complete=True), MagicMock(), MagicMock()
        bridge.retrieve_recent.return_value = bridge.get_all_memories.return_value = []
        body.sleep.return_value = ""
        engine.self_tune.return_value = {}
        for hatched, words in ((True, "I'm back"), (False, "I dreamed of shapes")):
            with self.subTest(hatched=hatched), patch.object(being, "get", return_value=body), \
                    patch.object(personality, "clear_history"), patch.object(corrections, "_instance", MagicMock()), \
                    patch.object(self_model, "revise_during_sleep") as revise, \
                    patch.object(autonomy, "draft_proposals_during_sleep") as draft, \
                    patch.object(hatch, "ready_to_emerge", return_value=True), patch.object(hatch, "perform_emergence") as emerge:
                state = MagicMock(is_hatched=hatched)
                state.get.return_value = {"name": "Robin", "species": "owl", "is_hatched": int(hatched)}
                self.assertIn(words, sleep_mod.begin_deep_sleep(bridge, state, queue.Queue(), MagicMock(), engine))
                for step in (revise, draft, emerge, self.post):
                    step.assert_not_called()
                body.sleep.assert_called_with(dreaming=False)           # the rest of its night goes on
                state.set_fatigue.assert_called_once_with(0)

    def test_a_postponed_emergence_happens_once(self):
        events, state = queue.Queue(), MagicMock(is_hatched=False)
        state.get.return_value = {"name": None, "species": None, "is_hatched": 0}
        bridge = MagicMock(last_reflect_complete=True)
        bridge.retrieve_recent.return_value = bridge.get_all_memories.return_value = []
        self.load = 90                                           # so that it wakes up with fixed words

        def emerge(*args):
            state.is_hatched = True
            return "owl", "Tarn"

        with patch.object(being, "get", return_value=None), patch.object(personality, "clear_history"), \
                patch.object(corrections, "_instance", MagicMock()), patch.object(hatch, "ready_to_emerge", lambda s: not s.is_hatched), \
                patch.object(hatch, "perform_emergence", side_effect=emerge) as emerged, \
                patch.object(hatch, "generate_wake_message", return_value="...oh."):
            with patch.object(gpu, "_inflight", 1):              # the owner talks all night
                sleep_mod.begin_deep_sleep(bridge, state, events)
            self.assertTrue(events.empty())
            self.assertFalse(state.is_hatched)
            for _ in range(2):
                sleep_mod.begin_deep_sleep(bridge, state, events)
        emerged.assert_called_once()
        event = events.get_nowait()
        self.assertEqual((event["type"], event["proposed_name"], event["awaiting_name"]), ("EMERGE", "Tarn", True))
        self.assertTrue(events.empty())

    def name(self, load_afterwards):
        """The first answer is no name; what then?"""
        def answer(url, **kwargs):
            reply = self.answer(url, **kwargs)
            reply.json.return_value = {"response": "" if self.post.call_count == 1 else "Tarn"}
            self.load = load_afterwards
            return reply

        self.post.side_effect = answer
        return hatch.generate_companion_name("fennec", "")

    def test_a_second_try_at_a_name_looks_for_a_game(self):
        """G30"""
        self.assertEqual(self.name(load_afterwards=90), "")
        self.assertEqual(self.post.call_count, 1)

    def test_a_second_try_at_a_name_without_a_game(self):
        self.assertEqual(self.name(load_afterwards=0), "Tarn")
        self.assertEqual(self.post.call_count, 2)

    def test_first_words_right_after_the_name_look_for_a_game(self):
        self.assertTrue(self.think())
        self.load = 90
        self.assertEqual(hatch.generate_wake_message("owl"), "...warm. light. ...hello?")
        self.assertEqual(self.post.call_count, 1)

    def test_it_does_not_wait_forever(self):
        self.patch(gpu, "_inflight", 1)
        self.assertFalse(self.reflect())
        self.assertEqual(self.post.call_count, 0)
        self.assertLess(self.now, 1070)


REMARKS = [{"type": kind, "content": f"about {kind}"} for kind in ("OBSERVE", "MUSE", "TIRED", "SLEEP", "STIR", "SKILL_PRACTICE")]
LATER = [{"type": kind, "content": f"about {kind}"} for kind in ("REFLECT", "REQUEST_SLEEP", "EMERGE")]
ALWAYS = [{"type": kind, "content": f"about {kind}"} for kind in ("TRANSCRIPTION", "RECORDING_STOP", "XP_GAINED")]


class SpeakingTest(Base):
    def listen(self, waiting, *moments):
        """What the window gets, in order, after each of these moments."""
        async def run():
            stream, heard = (await api.sse_events()).body_iterator, []
            try:
                await stream.__anext__()                         # CONNECTED
                for moment in moments:
                    moment()
                    got = [await stream.__anext__() for _ in range(2 * len(REMARKS + LATER + ALWAYS) + 2)]
                    heard.append([word.strip('"}') for text in got for word in text.split("about ")[1:] for word in word.split()[:1]])
            finally:
                await stream.aclose()
            return heard

        events = queue.Queue()
        for event in waiting:
            events.put(event)
        with patch.object(api, "_event_queue", events), patch.object(api.asyncio, "sleep", AsyncMock()):
            return asyncio.run(run())

    def set_game(self, name):
        def change():
            self.game = name
        return change

    def kinds(self, events):
        return [e["type"] for e in events]

    def test_everything_in_order_without_a_game(self):
        events = REMARKS + LATER + ALWAYS
        self.assertEqual(self.listen(events, self.set_game(None)), [self.kinds(events)])

    def test_a_remark_that_waited_is_not_shown_over_a_game(self):
        """G03, G14: nor afterwards. What the owner does goes on, and what
        lasts comes when the game is over, once."""
        heard = self.listen(REMARKS + LATER + ALWAYS, self.set_game("Some Game"), self.set_game(None), self.set_game(None))
        self.assertEqual(heard, [self.kinds(ALWAYS), self.kinds(LATER), []])

    def test_a_game_in_a_window(self):
        self.load = 90
        self.assertEqual(self.listen(REMARKS + ALWAYS, lambda: None), [self.kinds(ALWAYS)])

    def test_also_when_the_card_need_not_be_shared(self):
        """That setting is about the graphics card, not about interrupting."""
        self.patch(gpu, "POLITE", False)
        self.assertEqual(self.listen(REMARKS, self.set_game("Some Game")), [[]])

    def test_the_card_is_only_asked_when_it_matters(self):
        with patch.object(gpu, "gaming", side_effect=AssertionError("not needed")):
            self.assertEqual(self.listen(ALWAYS, lambda: None), [self.kinds(ALWAYS)])

    def test_waiting_events_do_not_keep_it_busy(self):
        """G24: one look every 2 seconds, however long they wait."""
        self.game = "Some Game"

        async def run():
            stream = (await api.sse_events()).body_iterator
            for _ in range(11):                                  # CONNECTED, and 10 times nothing to show
                await stream.__anext__()
            await stream.aclose()

        events = queue.Queue()
        for event in LATER:
            events.put(event)
        with patch.object(api, "_event_queue", events), patch.object(api.asyncio, "sleep", AsyncMock()) as pause, \
                patch.object(gpu, "gaming", return_value=True) as looked:
            asyncio.run(run())
        self.assertEqual((looked.call_count, pause.await_count), (10, 9))
        pause.assert_awaited_with(2)
        self.assertEqual(events.qsize(), len(LATER))

    def test_the_window_disconnects_during_the_check(self):
        """G21: nothing has been taken from the queue by then."""
        events = queue.Queue()
        events.put(LATER[0])
        started, go = threading.Event(), threading.Event()

        def gaming():
            started.set()
            go.wait(timeout=10)
            return False

        async def run():
            taking = asyncio.create_task(api._take_event(events))
            await asyncio.to_thread(started.wait, 10)
            taking.cancel()
            go.set()
            with self.assertRaises(asyncio.CancelledError):
                await taking
            return await api._take_event(events)

        with patch.object(gpu, "gaming", gaming):
            self.assertEqual(asyncio.run(run()), LATER[0])

    def test_two_windows_ask_at_the_same_time(self):
        """G22"""
        events = queue.Queue()
        events.put(LATER[0])

        async def run():
            return await asyncio.gather(api._take_event(events), api._take_event(events))

        self.assertCountEqual(asyncio.run(run()), [LATER[0], None])

    def test_a_remark_that_arrives_unchecked_stays(self):
        events = queue.Queue()
        events.put(REMARKS[0])
        self.assertIsNone(api._next_event(events, None))
        self.assertEqual(events.qsize(), 1)
        self.assertEqual(api._next_event(events, False), REMARKS[0])


class PlayTest(Base):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.state = MagicMock()
        self.skills = SkillManager(self.state, db_path=str(self.folder / "own.db"))
        self.patch(self.skills, "stage_allows", lambda key: True)
        self.desktop = MagicMock(available=True)                 # stands in for the real desktop
        self.desktop.count.return_value = 1
        self.desktop.get_position.return_value = (100, 100)
        self.patch(desktop_icons, "_backend", lambda: self.desktop)
        self.nest = self.folder / "nest"
        self.nest.mkdir()
        (self.nest / "note.txt").write_text("hello")
        self.patch(tidy_nest, "NEST_DIR", str(self.nest))
        for key in ("desktop_icons", "tidy_nest"):
            self.skills.set_permission(key, "granted")

    def played(self):
        skills = MagicMock()
        loop = loop_mod.PerceptionLoop(state=MagicMock(), mind_bridge=MagicMock(), event_queue=queue.Queue(), skill_manager=skills)
        with patch("random.random", return_value=0.0):
            loop._maybe_play()
        return skills.practice_one.called

    def test_it_plays_in_a_quiet_moment_only(self):
        self.assertTrue(self.played())
        self.game = "Some Game"
        self.assertFalse(self.played())
        self.game, self.load = None, 90
        self.now += 10
        self.assertFalse(self.played())

    def test_with_permission_and_no_game_it_acts(self):
        self.assertTrue(self.skills.practice("desktop_icons")["real"])
        self.desktop.set_position.assert_called_once()
        self.assertTrue(self.skills.practice("tidy_nest")["real"])
        self.assertTrue((self.nest / "documents" / "note.txt").exists())

    def refuses(self, meanwhile):
        """It has begun, and just before it acts something changes."""
        def look(index):
            meanwhile()
            return (100, 100)

        self.desktop.get_position.side_effect = look
        result = self.skills.practice("desktop_icons")
        self.assertEqual((result["ok"], result["real"]), (False, False))
        self.desktop.set_position.assert_not_called()
        self.state.add_xp.assert_not_called()

    def test_a_game_starts_just_before_it_moves_an_icon(self):
        """G13"""
        def start():
            self.game = "Some Game"

        self.refuses(start)
        self.assertFalse(self.skills.practice("tidy_nest")["real"])
        self.assertTrue((self.nest / "note.txt").exists())

    def test_permission_is_withdrawn_just_before_it_moves_an_icon(self):
        """C07"""
        self.refuses(lambda: self.skills.set_permission("desktop_icons", "denied"))

    def test_permission_is_withdrawn_while_it_looks_for_a_game(self):
        def look():
            self.skills.set_permission("tidy_nest", None)
            return 0

        with patch.object(gpu, "_gpu_utilisation", look):
            self.assertFalse(self.skills.practice("tidy_nest")["real"])
        self.assertTrue((self.nest / "note.txt").exists())

    def test_when_it_cannot_see_a_game_it_touches_nothing(self):
        """G27: stricter than for thinking (G09)."""
        self.blind = True
        self.assertFalse(self.skills.practice("desktop_icons")["real"])
        self.assertFalse(self.skills.practice("tidy_nest")["real"])
        self.desktop.set_position.assert_not_called()
        self.assertTrue((self.nest / "note.txt").exists())

    def leaves_everything_alone(self):
        self.assertFalse(self.skills.practice("desktop_icons")["real"])
        self.assertFalse(self.skills.practice("tidy_nest")["real"])
        self.desktop.set_position.assert_not_called()
        self.assertTrue((self.nest / "note.txt").exists())
        self.state.add_xp.assert_not_called()

    def test_without_a_measurable_load_it_touches_nothing(self):
        """G28, G32: no window in the way, and permission is still granted."""
        self.load = None
        self.leaves_everything_alone()
        self.assertEqual(self.skills.permission("desktop_icons"), "granted")
        self.load = 0
        self.assertTrue(self.skills.practice("desktop_icons")["real"])

    def test_the_load_can_no_longer_be_measured_just_before_it_moves_an_icon(self):
        """G31"""
        def lose():
            self.load = None

        self.refuses(lose)

    def test_its_own_load_hides_a_game_so_it_waits(self):
        """G32: the load can't be told apart then."""
        self.assertFalse(self.chat())
        self.leaves_everything_alone()
        self.now += 4
        self.assertTrue(self.skills.practice("desktop_icons")["real"])

    def test_sharing_the_card_switched_off_is_no_licence(self):
        self.patch(gpu, "POLITE", False)
        self.patch(gpu, "FULLSCREEN_BLOCKS", False)
        self.load = 90
        self.leaves_everything_alone()
        self.load, self.game = 0, "Some Game"
        self.leaves_everything_alone()

    def test_a_game_starts_while_the_load_is_measured(self):
        def measure():
            self.game = "Some Game"
            return 0

        with patch.object(gpu, "_gpu_utilisation", measure):
            self.assertFalse(gpu.surely_no_game())

    def test_the_owner_can_put_things_back_during_a_game(self):
        self.skills.practice("tidy_nest")
        self.game = "Some Game"
        self.assertEqual(self.skills.undo_all_real("tidy_nest"), 1)
        self.assertTrue((self.nest / "note.txt").exists())


if __name__ == "__main__":
    unittest.main()
