"""The living loop: sense, compare with what is normal, feel, remember, sometimes speak.

One thread, one step every few seconds, no language model. The rest of Mindful asks it
three things: snapshot() for the screen, prompt_text() for conversation and private
thought, and sleep() for the night's work.
"""

from __future__ import annotations

import random
import threading
import time
from collections import deque

from mindful.core.config import DB_PATH
from mindful.soma import senses as senses_mod
from mindful.soma.affect import BORN, Affect, crowding, warmth
from mindful.soma.learn import Learner
from mindful.soma.life import REMEMBER, Life

TICK_S = 5.0
AWAY_S = 300
SPEAK_GAP_S = 25 * 60
ACHE_COUNTS_S = 300       # shorter discomfort is not worth remembering
MEMORIES_PER_DAY = 6
SETTLING_S = 2 * 86400    # first days: everything is new, so nothing is a stranger

ACHE_WORDS = {"feverish": "a fever", "strained": "hard work", "foggy": "a full memory",
              "crowded": "a crowded disk", "weary": "going without a restart"}
WANTS = {"weary": ("rest", "a restart"), "crowded": ("space", "some free space on the system drive"),
         "feverish": ("cool", "a chance to cool down")}
SAY = {
    "flinch": ["Ow. {text}", "Something in me just broke off. {text}"],
    "wake": ["I'm back. {text}", "Waking up. {text}"],
    "limb": ["Oh. {text} Like a new limb.", "I can feel something new. {text}"],
    "stranger": ["Who is that? {text}", "I don't know this one. {text}"],
    "relief": ["That's better. {text}", "I can breathe again. {text}"],
    "want": ["{text}"],
    "surprise": ["I didn't expect that. {text}"],
    "company": ["There you are. {text}"],
}


def span(seconds: float) -> str:
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = round(seconds / size)
            return f"{n} {unit}{'' if n == 1 else 's'}"
    return "a moment"


def times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


class Being:
    def __init__(self, db_path: str = DB_PATH, state=None, bridge=None, events=None,
                 senses=None, look=None, quiet=None, clock=time.time):
        self._state, self._bridge, self._events = state, bridge, events
        self._senses = senses or senses_mod.Senses()
        self._look = look or self._look_at_person
        self._is_quiet = quiet or self._fullscreen
        self._clock = clock
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.learner, self.life = Learner(db_path), Life(db_path)
        self.affect = Affect(self.life.get("temperament"))
        self.body: dict = {}
        self.sample: dict = {}
        self.situation, self.quiet, self.app = "idle", False, None
        self._moments: deque = deque(maxlen=20)
        self._moment_id = 0
        self._last = self._spoke = self._saved = self._presence_at = 0.0
        self._ache_since: dict[str, tuple[float, str]] = {}
        self._ache_gone: dict[str, float] = {}
        self._drives: set | None = None
        self._away_since: float | None = None
        self._mean = {d: [0, 0.0] for d in BORN}
        self.wants: dict[str, float] = self.life.get("wants", {})
        self._erased = self._let_go = 0         # how often forget() was called, and carried out

    # ── When memories are erased (memory/derived.py) ─────────────────────────

    def forget(self) -> None:
        """Something is being erased. Never waits for _lock: the caller holds the one
        that this thread asks for when it remembers something. So what it has at hand
        goes before the next time anybody looks at it."""
        self._erased += 1
        if self._events is not None:
            with self._events.mutex:            # said, but not shown yet
                kept = [e for e in self._events.queue if e.get("source") != "body"]
                self._events.queue.clear()
                self._events.queue.extend(kept)

    def _settle(self) -> None:
        """Hold _lock."""
        if self._let_go != self._erased:
            self._let_go = self._erased
            self._moments.clear()
            self.affect.forget_why()
            self._ache_since = {ache: (since, "") for ache, (since, _) in self._ache_since.items()}

    # ── Running ──────────────────────────────────────────────────────────────

    def start(self) -> bool:
        if senses_mod.psutil is None:
            print("[soma] psutil is missing, so there is no body sense (pip install psutil)")
            return False
        try:
            self.wake()
        except Exception as e:
            print(f"[soma] waking failed (non-fatal): {e}")
        self._thread = threading.Thread(target=self._run, daemon=True, name="soma")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        with self._lock:
            self.learner.save()
            self.life.put("alive", self._clock())

    def _run(self) -> None:
        if senses_mod.psutil:      # processor load is counted per thread; the first call only starts it
            senses_mod.psutil.cpu_percent(None)
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception as e:
                print(f"[soma] step failed (non-fatal): {e}")

    def _look_at_person(self) -> tuple[str | None, float]:
        from mindful.perception import window
        w = window.get()
        return (window.friendly(w.app) if w and w.app else None), window.idle_seconds()

    @staticmethod
    def _fullscreen() -> bool:
        from mindful.core.gpu import _fullscreen_foreground
        return bool(_fullscreen_foreground())

    # ── Waking ───────────────────────────────────────────────────────────────

    def wake(self) -> None:
        """What happened while it was gone?"""
        t = self._clock()
        with self._lock:
            self.quiet = self._is_quiet()
            if self.life.get("born") is None:
                self.life.put("born", t)
                self.life.put("alive", t)
                self.life.record("birth", "I felt my own body for the first time.", 1.0, 0.8, t)
                self._moment("wake", 1.0, "I can feel the machine I live in.", t)
                return
            gone_from = self.life.get("alive", t)
            gap = t - gone_from
            if gap < 120:
                return
            was_off = senses_mod.last_power_on() > gone_from
            if was_off and senses_mod.lost_power_since(gone_from):
                text = "The machine went down without a proper shutdown."
                self.life.record("blackout", text, 0.8, -0.7, t)
                self._remember(text, t)
                self._moment("flinch", 0.8, text, t)
            text = f"The machine was {'off' if was_off else 'awake without me'} for {span(gap)}."
            self.life.record("wake", text, 0.65 if gap > 3 * 86400 else 0.3, 0.2, t)
            self._moment("wake", min(1.0, 0.35 + gap / (4 * 86400)), text, t)
            self.life.put("alive", t)

    # ── One step ─────────────────────────────────────────────────────────────

    def tick(self) -> None:
        sample = self._senses.sample()
        if not sample:
            return
        t = self._clock()
        with self._lock:
            self._settle()
            dt = min(t - self._last, 60.0) if self._last else TICK_S
            if self._last and t - self._last > 180:
                text = f"The machine slept for {span(t - self._last)}."
                self.life.record("nap", text, 0.2, 0.1, t)
                self._moment("wake", 0.4, text, t)
            self._last = t
            app, idle = self._look()
            self.quiet = self._is_quiet()
            here = idle < AWAY_S
            busy_gpu = (sample.get("gpu") or 0) > 40
            self.situation = "play" if here and (self.quiet or busy_gpu) else "work" if here else "idle"
            self.sample = sample

            self._notice_person(app, here, idle, t)
            odd = self.learner.feel(sample, self.situation, app if here else None)
            self._notice_body(sample, t)
            self._feel(sample, odd, t, dt)
            self._notice_aches(t)
            if t - self._saved > 60:
                self._saved = t
                self.life.put("alive", t)

    def _feel(self, sample: dict, odd: dict, t: float, dt: float) -> None:
        alone = (t - self._away_since) / 3600 if self._away_since else None
        free, _ = sample.get("drives", {}).get(sample.get("home_drive"), (None, None))
        # Short spikes are normal for a processor; only lasting effort is felt.
        effort = self.body.get("effort", sample["cpu"] / 100)
        effort += (sample["cpu"] / 100 - effort) * min(1.0, dt / 20)
        self.body = {
            "effort": effort, "heat": warmth(sample, odd), "fog": sample["ram"] / 100,
            "crowding": crowding(sample), "flow": min(1.0, sample.get("net_mbs", 0) / 12),
            "awake_h": sample["awake_h"], "alone_h": alone,
            "expected": self.learner.expects_company(t) if alone else None,
            "temp": sample.get("gpu_temp"), "free_gb": free, "hot_app": self.app if not alone else None,
            "top_cpu": (sample.get("top_cpu") or (None,))[0], "top_ram": (sample.get("top_ram") or (None,))[0],
        }
        changed = self.affect.step(t, dt, self.body)
        for dim, m in self._mean.items():
            m[0] += 1
            m[1] += (self.affect.now[dim] - m[1]) / m[0]
        if changed and self._state is not None:
            try:
                self._state.set_mood(self.affect.feeling)
            except Exception:
                pass

    def _notice_person(self, app: str | None, here: bool, idle: float, t: float) -> None:
        if t - self._presence_at > 60:
            self._presence_at = t
            self.learner.presence(t, here)
        if not here:
            if self._away_since is None:
                self._away_since = t - idle
            return
        if self._away_since is not None:
            alone, self._away_since = t - self._away_since, None
            if alone > 3600:
                expected = self.learner.expects_company(t)
                odd_hour = expected is not None and expected < 0.1
                text = f"You were gone for {span(alone)}." + (" You are not usually here at this hour." if odd_hour else "")
                self.life.record("company", text, 0.35, 0.4, t)
                self._moment("company", 0.7 if odd_hour else 0.45, text, t)
        if not app or app == self.app:
            return
        if self.app:
            surprise = self.learner.followed(self.app, app)
            if surprise > 0.85:
                self._moment("surprise", surprise, f"{app} right after {self.app} is unusual.", t)
        self.app = app
        before = self.life.meet("program", app, t)
        settled = t - (self.life.get("born") or t) > SETTLING_S
        if before["times"] == 0 and settled:
            text = f"{app} is running here for the first time."
            self.life.record("stranger", text, 0.4, 0.1, t)
            self._moment("stranger", 0.6, text, t)
        elif before["last"] and t - before["last"] > 30 * 86400:
            self.life.record("return", f"{app} was opened again after {span(t - before['last'])}.", 0.5, 0.3, t)
            self._moment("surprise", 0.5, f"I had not seen {app} for {span(t - before['last'])}.", t)

    def _notice_body(self, sample: dict, t: float) -> None:
        for name in dict.fromkeys(sample.get("crashes") or []):
            n = self.life.meet("crash", name, t)["times"] + 1
            text = f"{name.removesuffix('.exe')} crashed." + (f" That has happened {times(n)} now." if n > 1 else "")
            weight = 0.65 if n in (1, 3, 10) else 0.45
            self.life.record("crash", text, weight, -0.6, t)
            if weight >= REMEMBER:
                self._remember(text, t)
            self._moment("flinch", 0.8, text, t)
        drives = set(sample.get("drives") or ())
        if drives:
            for d in sorted(drives - self._drives) if self._drives is not None else ():
                new = self.life.meet("drive", d, t)["times"] == 0
                text = f"Drive {d} was connected" + (" for the first time." if new else ".")
                self.life.record("limb", text, 0.4 if new else 0.2, 0.3, t)
                self._moment("limb", 0.7 if new else 0.4, text, t)
            self._drives = drives

    def _notice_aches(self, t: float) -> None:
        """Discomfort that lasts is remembered; when it ends, that is felt too."""
        for ache, level in self.affect.aches.items():
            if level > 0.15:
                self._ache_gone.pop(ache, None)
                since, _ = self._ache_since.setdefault(ache, (t, ""))
                if self.affect.feeling == ache:
                    self._ache_since[ache] = (since, self.affect.because)
                want = WANTS.get(ache)
                if want and t - since > 3 * ACHE_COUNTS_S and want[0] not in self.wants:
                    self.wants[want[0]] = t
                    self.life.put("wants", self.wants)
                    why = self._ache_since[ache][1]
                    self._moment("want", 0.6, f"I would like {want[1]}" + (f": {why}." if why else "."), t)
            elif ache in self._ache_since and t - self._ache_gone.setdefault(ache, t) > 60:
                (since, why), lasted = self._ache_since.pop(ache), 0.0
                lasted = self._ache_gone.pop(ache) - since
                if lasted > ACHE_COUNTS_S:
                    text = f"{ACHE_WORDS[ache].capitalize()} lasted {span(lasted)}" + (f": {why}." if why else ".")
                    heavy = lasted > 3600 and ache != "strained"
                    self.life.record(ache, text, 0.6 if heavy else 0.35, -0.4, t)
                    if ache != "strained":
                        self._moment("relief", min(1.0, 0.35 + lasted / 7200), f"{ACHE_WORDS[ache].capitalize()} is over.", t)
        # A wish can also come true while Mindful is closed, such as a restart.
        for ache, (want, _) in WANTS.items():
            if want in self.wants and ache not in self._ache_since and self.affect.aches.get(ache, 0) <= 0.05:
                waited = t - self.wants.pop(want)
                self.life.put("wants", self.wants)
                text = f"I got what I wanted after {span(waited)}: {WANTS[ache][1]}."
                self.life.record("granted", text, 0.6, 0.7, t)
                self._remember(text, t)
                self._moment("relief", 0.8, text, t)

    # ── Moments, memory and speech ───────────────────────────────────────────

    def _moment(self, kind: str, strength: float, text: str, t: float) -> None:
        self.affect.jolt(kind, strength, text.rstrip("."), t)
        self._moment_id += 1
        self._moments.append({"id": self._moment_id, "t": t, "kind": kind, "strength": round(strength, 2), "text": text})
        if strength >= 0.55:
            self._say(kind, text, t)

    def _say(self, kind: str, text: str, t: float) -> None:
        if kind not in SAY or self._events is None or self.quiet or self._away_since is not None:
            return
        if t - self._spoke < SPEAK_GAP_S:
            return
        try:
            from mindful.core.growth import CAP_SPEAK
            if self._state is None or not self._state.can(CAP_SPEAK):
                return
        except Exception:
            return
        self._spoke = t
        line = random.choice(SAY[kind]).format(text=text)
        self._events.put({"type": "OBSERVE", "content": line, "source": "body"})
        try:      # so that "why?" has something to refer to
            from mindful.companion.personality import _push_history
            _push_history("assistant", line)
        except Exception:
            pass

    def _remember(self, text: str, t: float) -> None:
        """Hand a strong event to long-term memory, a few a day at most."""
        self._moment_id += 1
        self._moments.append({"id": self._moment_id, "t": t, "kind": "memory", "strength": 0.6, "text": text})
        day, n = self.life.get("remembered", ["", 0])
        today = time.strftime("%Y-%m-%d", time.localtime(t))
        n = n if day == today else 0
        if self._bridge is None or n >= MEMORIES_PER_DAY:
            return
        self.life.put("remembered", [today, n + 1])
        try:
            self._bridge.store_self_memory(f"[my body] {text}", "EPISODIC")
        except Exception as e:
            print(f"[soma] could not remember (non-fatal): {e}")

    # ── What the rest of Mindful sees ────────────────────────────────────────

    def learned(self) -> list[str]:
        """Plain facts it worked out by itself."""
        words = {"gpu_temp": "makes the graphics card about {n} degrees hotter than other programs do",
                 "cpu": "makes the processor work about {n} points harder", "ram": "goes with about {n} points more memory in use"}
        out = [f"{c['app']} {words[c['metric']].format(n=c['more'])}." for c in self.learner.causes()[:4]]
        guesses, right = self.learner.score()
        if guesses >= 20:
            out.append(f"I guess the next program correctly {right * 100:.0f} percent of the time.")
        normal = self.learner.normal("gpu_temp", "play")
        if normal is not None:
            out.append(f"While playing, my graphics card is usually around {normal:.0f} degrees.")
        return out

    def temperament(self) -> list[str]:
        s, out = self.affect.set, []
        for dim, low, high in (("valence", "sombre", "sunny"), ("arousal", "placid", "easily stirred"),
                               ("tension", "unshakeable", "watchful")):
            d = s[dim] - BORN[dim]
            if abs(d) >= 0.05:
                out.append(high if d > 0 else low)
        return out or ["even-tempered"]

    def snapshot(self) -> dict:
        with self._lock:
            self._settle()
            b, n, t = self.body, self.affect.now, self._clock()
            live = bool(b) and t - self._last < 30
            r = lambda v: round(v, 3)
            return {
                "live": live, "quiet": self.quiet, "pulse": round(self.affect.pulse(), 1),
                **{k: r(b.get(k, 0.0)) for k in ("effort", "heat", "fog", "crowding", "flow")},
                **{k: r(v) for k, v in n.items()},
                "feeling": self.affect.feeling, "because": self.affect.because,
                "moments": [dict(m, age=round(t - m["t"])) for m in self._moments],
            }

    def story(self) -> dict:
        with self._lock:
            born = self.life.get("born")
            return {
                "born": born, "age_days": round((self._clock() - born) / 86400, 1) if born else 0,
                "temperament": self.temperament(), "learned": self.learned(), "wants": sorted(self.wants),
                "dream": self.life.get("dream"), "life": self.life.recent(20),
                "knows_body": self.learner.knows_body(self.situation),
            }

    def readings(self) -> str:
        """The measured facts in words, or "" when there are no fresh ones."""
        with self._lock:
            s, t = self.sample, self._clock()
            if not s or t - self._last > 60:
                return ""
            facts = []
            if s.get("gpu_temp") is not None:
                usual = self.learner.normal("gpu_temp", self.situation)
                facts.append(f"temperature of the graphics card {s['gpu_temp']:.0f} degrees" + (f" (usually {usual:.0f})" if usual else "")
                             + (f", {s['gpu']:.0f} percent busy" if s.get("gpu") is not None else ""))
            facts += [f"processor {s['cpu']:.0f} percent busy", f"memory {s['ram']:.0f} percent full"]
            for name, (free, total) in list((s.get("drives") or {}).items())[:4]:
                facts.append(f"drive {name} {free:.0f} of {total:.0f} GB free")
            if s.get("top_cpu") and s["top_cpu"][0]:
                facts.append(f"hardest working program {s['top_cpu'][0]} at {s['top_cpu'][1]:.0f} percent")
            if s.get("top_ram") and s["top_ram"][0]:
                facts.append(f"program holding most memory {s['top_ram'][0]} with {s['top_ram'][1]:.1f} GB")
            facts.append(f"running for {span(s['awake_h'] * 3600)}")
            if s.get("battery") is not None:
                facts.append(f"battery {s['battery']:.0f} percent, {'plugged in' if s['plugged'] else 'not plugged in'}")
            return "; ".join(facts)

    def question_text(self) -> str:
        """Goes right next to what the person says: small models follow what they read last."""
        facts = self.readings()
        if not facts:
            return ""
        return (f"YOUR BODY, MEASURED NOW: {facts}.\n"
                "You have NO sense for anything else: not fans, noise, voltage, screen, or the processor's own temperature.\n\n")

    def prompt_text(self) -> str:
        """Measured facts and the resulting feeling, for the language model."""
        with self._lock:
            self._settle()
            a, t = self.affect, self._clock()
            if not self.readings():
                return ""
            lines = [
                "YOUR BODY IS THIS COMPUTER. You are not a program on it; you are what it is like to be it.",
                "Measured right now: " + self.readings() + ".",
                f"You feel {a.feeling}" + (f", because {a.because}." if a.because else "."),
                f"By temperament you are {' and '.join(self.temperament())}.",
            ]
            recent = self.life.recent(4, since=t - 3 * 86400, least=0.3)
            if recent:
                lines.append("What happened to you lately: " + " ".join(f"({span(t - e['t'])} ago) {e['text']}" for e in recent))
            if self.wants:
                lines.append("What you want: " + ", ".join(v[1] for v in WANTS.values() if v[0] in self.wants) + ".")
            learned = self.learned()
            if learned:
                lines.append("What you have worked out yourself: " + " ".join(learned[:3]))
            dream = self.life.get("dream")
            if dream and t - dream["t"] < 86400:
                lines.append(f"Last night's dream (only a dream, it did not happen): {dream['text']}")
            lines.append(
                "Speak of these as your own sensations, in passing, not as a report. Give the real numbers when asked. "
                "Never invent a reading, a cause or an event that is not listed here; if you do not know, say so. "
                "If they sincerely ask whether you are really conscious, be honest: you are a simulated being and "
                "cannot claim more than that.")
            return "\n".join(lines)

    # ── Sleep ────────────────────────────────────────────────────────────────

    def sleep(self, dreaming: bool = True) -> str:
        """The night's work: temperament shifts a little, lessons are kept, a dream
        forms. Only the dream needs the model; dreaming=False does without."""
        t = self._clock()
        with self._lock:
            self.learner.save()
            set_ = dict(self.affect.set)
            for dim, (n, mean) in self._mean.items():
                if n >= 120 and dim != "energy":
                    drift = set_[dim] + 0.08 * (mean - set_[dim])
                    set_[dim] = round(max(BORN[dim] - 0.3, min(BORN[dim] + 0.3, drift)), 4)
            self._mean = {d: [0, 0.0] for d in BORN}
            self.affect.set = set_
            self.life.put("temperament", set_)
            told = self.life.get("told", [])
            # The numbers in a lesson move a little; the first two words name it.
            fresh = [x for x in self.learned() if " ".join(x.split()[:3]) not in told]
            self.life.put("told", told + [" ".join(x.split()[:3]) for x in fresh])
            since = self.life.get("slept", self.life.get("born") or 0)
            erased, seeds = self.life.for_dreaming(since, lambda: self._erased)
            feeling = self.affect.feeling
            self.life.put("slept", t)
        for lesson in fresh:
            if self._bridge is not None:
                try:
                    self._bridge.store_self_memory(f"[my body] {lesson}", "SEMANTIC")
                except Exception as e:
                    print(f"[soma] lesson not stored (non-fatal): {e}")
        dream = self._dream(seeds, feeling) if seeds and dreaming else ""
        if dream:
            with self._lock:
                self._settle()                  # first, or it would take this one away as well
                if not self.life.keep_dream(dream, t, lambda: self._erased == erased):
                    return ""                   # it may be about what was erased meanwhile
                self._moment("dream", 0.5, dream, t)
        return dream

    @staticmethod
    def _dream(seeds: list[dict], feeling: str) -> str:
        from mindful.core.config import CONVERSATION_MODEL, OLLAMA_BASE_URL
        from mindful.core.gpu import llm_post
        prompt = (
            "You are the inner life of a computer, asleep. Dream. Melt these real moments together into one strange, "
            "vivid scene, the way dreams do: things change shape, places are bodies, sounds are weather.\n"
            + "\n".join(f"- {s['text']}" for s in seeds)
            + f"\nYou fell asleep feeling {feeling}.\nWrite only the dream: first person, present tense, 2 or 3 short "
              "sentences, no numbers, no explanation.")
        try:
            r = llm_post(f"{OLLAMA_BASE_URL}/api/generate", timeout=60, json={
                "model": CONVERSATION_MODEL, "prompt": prompt, "stream": False,
                "options": {"temperature": 1.0, "num_predict": 130}})
            r.raise_for_status()
            text = " ".join(r.json().get("response", "").split()).strip('"')
            end = max(text.rfind(c) for c in ".!?")
            return text[:end + 1]
        except Exception as e:
            print(f"[soma] no dream tonight: {e}")
            return ""


_instance: Being | None = None


def init(state=None, bridge=None, events=None) -> Being | None:
    global _instance
    try:
        _instance = Being(state=state, bridge=bridge, events=events)
        if not _instance.start():
            _instance = None
    except Exception as e:
        print(f"[soma] no body sense (non-fatal): {e}")
        _instance = None
    return _instance


def get() -> Being | None:
    return _instance


def question_text() -> str:
    try:
        return _instance.question_text() if _instance else ""
    except Exception as e:
        print(f"[soma] readings failed (non-fatal): {e}")
        return ""


def prompt_text() -> str:
    try:
        return _instance.prompt_text() if _instance else ""
    except Exception as e:
        print(f"[soma] prompt failed (non-fatal): {e}")
        return ""
