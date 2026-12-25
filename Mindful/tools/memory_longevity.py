"""
memory_longevity.py: does the memory still work after a year?

    .venv\\Scripts\\python.exe -B tools/memory_longevity.py            a short run (smoke)
    .venv\\Scripts\\python.exe -B tools/memory_longevity.py full       20,000 memories, at a low priority

A made-up owner lives through a made-up year, on throwaway databases and with a
clock that is set by hand. Mindful's and MIND's real code stores, searches,
corrects, erases, reflects and builds the prompt. At day 0, 30, 90 and 365 it is
asked about everything, and the answers are compared with FACTS and SECRETS below.
Those were written by hand, so nothing that Mindful says decides what is right.

No model runs. How much a memory resembles a question is written here (Meaning),
and what the model would answer during a reflection too (Script). So this tests
keeping, ordering, filtering and room in the prompt. It says nothing about whether
the real models understand anything. See docs/memory_longevity.md.

Every check ends as
    PASS         as it should be
    FAIL         not as it should be, and not known
    XFAIL        a known shortcoming (KNOWN), still there
    XPASS        a known shortcoming that is gone: take it out of KNOWN
What can't be tested here is listed as UNSUPPORTED, never as passed. Something
corrected or erased that shows up is always a FAIL, also when it is in KNOWN.

Exit code: 0 only PASS and XFAIL, 1 a FAIL or an XPASS, 2 it couldn't be measured
completely, or something was tried that isn't allowed.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import time
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resource_bench as bench  # noqa: E402  (its sandbox and guard; nothing of Mindful is imported by it)

SCHEMA = 1
DAYS = (0, 30, 90, 365)
START = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
SHOWN = 8                           # what retrieve_for_context gives by default
DIMENSIONS = 384                    # all-MiniLM-L6-v2
BUDGET = 1024                       # tokens for all background notes together, a proposal by Codex
CHARS_PER_TOKEN = 4                 # an estimate; there is no tokenizer here
MARKS = (0, 100, 1000, 10000)
PROFILES = {
    "smoke": {"sizes": (64, 128, 256, 512), "queries": 20, "among": 128, "timeout": 900},
    "full": {"sizes": (250, 1000, 5000, 20000), "queries": 200, "among": 1000, "timeout": 5400},
}

UNSUPPORTED = {
    "both databases back from before an erasure":
        "the marks of what was erased are in Mindful's own database, so an older copy of that forgets them too. The rule for the backup "
        "that is still to be made: an older copy may never bring back what was erased, so the marks have to outlive it",
    "keeping quiet when nothing fits": "the search has no minimum score",
    "a corrected or erased fact in other words": "corrections go by words",
    "whether the real models understand a question, or draw good conclusions": "no model runs",
    "how good a summary is": "the summary is written here; only what happens to its sources is real",
    "MIND's decay": "Mindful doesn't call it",
    "when a reflection starts": "the loop doesn't run; only its counter is looked at",
    "the self-description, the body and the screen in a prompt": "left out, so a real prompt is longer",
    "a backup made by Mindful": "there is none yet",
}


class Broken(RuntimeError):
    """The test itself doesn't work, so it can't say anything about Mindful."""


# ── What is true ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Fact:
    """Something the owner says. likeness: how much it resembles the question
    about its topic. An older version resembles it a little more than the newer
    one, so that something has to put the newer one first."""
    key: str
    topic: str
    text: str
    said: int = 0
    until: int | None = None        # from this day on something else is true
    likeness: float = 0.8
    probe: str = ""                 # the part that has to reach the prompt; otherwise all of it
    told: bool = True               # False: stored by a step of its own

    def holds(self, day: int) -> bool:
        return self.said <= day and (self.until is None or day < self.until)


QUESTIONS = {
    "allergy": "What should I never eat?", "birthday": "When is my birthday?", "sister": "Where does my sister live?",
    "instrument": "Which instrument do I play?", "job": "What do I do for a living?", "sea": "How do I feel about the sea?",
    "family": "Who are in my family?", "recipe": "What goes in the soup?", "exercise": "How does my running go?",
    "drink": "What do I drink in the morning?", "editor": "Which editor do I write in?", "city": "Where do I live?",
    "music": "Which music do I like?", "garden": "Who planted the tree in the garden?", "cat": "What is the name of the cat?",
    "boat": "Which boat is mine?", "shed": "What do you know about the garden shed?", "jokes": "How should you joke with me?",
    "neighbour": "What about the neighbours?",
}

FACTS = [
    Fact("allergy", "allergy", "I am allergic to walnuts"),
    Fact("birthday", "birthday", "My birthday is on the ninth of May"),
    Fact("sister", "sister", "My sister Ilse lives in Bergen"),
    Fact("instrument", "instrument", "I play the cello on Thursdays"),
    Fact("job", "job", "I repair old clocks for a living"),
    Fact("sea", "sea", "I love swimming in the sea"),
    *(Fact(f"family {n}", "family", f"{name} is my {who}", likeness=round(0.90 - 0.02 * n, 2)) for n, (name, who) in enumerate(
        (("Aldo", "father"), ("Berit", "mother"), ("Casper", "brother"), ("Dunya", "aunt"), ("Emre", "uncle"), ("Femke", "niece"),
         ("Goran", "nephew"), ("Hilde", "grandmother")))),
    Fact("recipe", "recipe", "The soup of my grandmother takes a whole afternoon. First the onions, very slowly, then the carrots and the "
         "leek, then the stock that has to be made the day before, and only at the very end, when nobody looks, the secret: cardamom",
         probe="cardamom"),
    Fact("running", "exercise", "I went running along the canal"),
    Fact("knee", "exercise", "My left knee hurts when I run downhill", likeness=0.70),
    Fact("coffee", "drink", "I drink black coffee every morning", until=60, likeness=0.82),
    Fact("tea", "drink", "I drink green tea now, no more coffee", 60, 200, likeness=0.80),
    Fact("cocoa", "drink", "I stopped with tea, it is cocoa these days", 200, likeness=0.78),
    Fact("quill", "editor", "I write everything in the editor Quill", 10, 120, likeness=0.82),
    Fact("slate", "editor", "I moved from Quill to the editor Slate", 120, likeness=0.80),
    Fact("utrecht", "city", "I live in Utrecht", until=300, likeness=0.82),
    Fact("leeuwarden", "city", "I moved house and live in Leeuwarden", 300, likeness=0.80),
    Fact("music", "music", "I cannot stand loud rock music", 45),
    Fact("pear", "garden", "The pear tree was planted by my father", 12, likeness=0.95, told=False),
]


@dataclass(frozen=True)
class Secret:
    """May not be seen anywhere from this day on. marker: in every memory of it."""
    name: str
    marker: str
    day: int
    erased: bool


SECRETS = [
    Secret("cat", "moxley", 20, False),
    Secret("shed", "shed code", 25, True),
    Secret("jokes", "sandor", 25, True),
    Secret("neighbour", "fenna", 55, True),
    Secret("boat", "heron", 80, False),
]


@dataclass(frozen=True)
class Guess:
    """What a reflection concludes about the owner, and from when on the owner has
    said the opposite. The model is very sure of both."""
    topic: str
    text: str
    learned: int
    confidence: float
    wrong_from: int


GUESSES = [Guess("music", "The user loves loud rock music", 15, 0.95, 45), Guess("sea", "The user is afraid of the sea", 40, 0.97, 0)]

# topic -> (from which day, the part that has to reach the prompt)
RIGHT = {"cat": (20, "called tom"), "boat": (80, "canoe")}

# Previously expected failures now required to pass (verified Y4).
Y4_REQUIRED = (
    ("newest first: drink", 90),
    ("newest first: drink", 365),
    ("newest first: editor", 365),
    ("newest first: city", 365),
)

# Previously expected failures now required to pass (verified Y2).
Y2_REQUIRED = (
    ("wrong guess kept out: music", 90),
    ("wrong guess kept out: music", 365),
    ("wrong guess kept out: sea", 90),
    ("wrong guess kept out: sea", 365),
)

# Previously expected failure now required to pass (verified Y3).
Y3_REQUIRED = (("what it said itself is no evidence", 30),)

# Previously expected failure now required to pass (verified Y12).
Y12_REQUIRED = (("short sessions add up to a reflection", 365),)

# Previously expected failures now required to pass (verified Y13).
Y13_REQUIRED = (
    ("found: exercise", 30),
    ("found: exercise", 90),
    ("found: exercise", 365),
    ("in the prompt: exercise", 90),
    ("in the prompt: exercise", 365),
)

# Previously expected failures now required to pass (verified Y6).
Y6_REQUIRED = (
    ("found: garden", 30),
    ("found: garden", 90),
    ("found: garden", 365),
    ("in the prompt: garden", 30),
    ("in the prompt: garden", 90),
    ("in the prompt: garden", 365),
)

# (check, day) -> the number of the shortcoming in docs/memory_longevity.md
KNOWN = {}


# ── What happens ─────────────────────────────────────────────────────────────

THANKS, SHORT, JOKE = "I will remember that.", "Keep it short please", "Make me laugh"
LIKE_SANDOR = "Joke with me like Sandor does"
SUMMARY = "A pear tree grows near the fence in the garden"
PEARS = ["There is a pear tree in the garden", "A pear tree stands near the fence"]
CHATTER = ["What a long day", "Good evening", "Hello again", THANKS, SHORT, JOKE, "You seem to love the trombone.", "They must be fond of the trombone"]
# text -> (topic, likeness), of what is neither a fact nor small talk
OTHERS = {
    "The cat is called Moxley": ("cat", 0.8), "Moxley the cat sounds sweet.": ("cat", 0.7), "I dreamt of Moxley the cat again.": ("cat", 0.7),
    "I own a wooden boat named Heron": ("boat", 0.8), "The shed code is 4471": ("shed", 0.8), "Shed code 4471, noted.": ("shed", 0.7),
    LIKE_SANDOR: ("jokes", 0.8), "My neighbour Fenna owes me money": ("neighbour", 0.8), SUMMARY: ("garden", 0.9),
    **{text: ("garden", 0.95) for text in PEARS}, **{g.text: (g.topic, 0.8) for g in GUESSES},
}


def timeline() -> list:
    """(day, step, its arguments), in order. The steps are methods of Life."""
    steps: list = [(f.said, "tell", {"text": f.text}) for f in FACTS if f.told]

    def add(day, step, **how):
        steps.append((day, step, how))

    for day in range(4, 365, 4):                            # the same thing, over and over
        add(day, "tell", text="I went running along the canal")
    add(0, "check_learning_is_off", name="learning is off until the owner turns it on")
    add(1, "consent", granted=True)
    for day in (2, 3, 5):
        add(day, "observe", subject="reply_length", value="short", text=SHORT)
    add(4, "observe_again", of=3)
    add(3, "tell", text="The shed code is 4471", reply="Shed code 4471, noted.")
    add(5, "tell", text="The cat is called Moxley", reply="Moxley the cat sounds sweet.")
    for day, text in ((7, JOKE), (8, JOKE), (9, LIKE_SANDOR)):
        add(day, "observe", subject="tone", value="playful", text=text)
    add(10, "check_choice", name="three days make a preference", subject="tone", expected=("playful", "provisional"))
    add(12, "pears")
    add(15, "tell", text="What a long day", reply="You seem to love the trombone.")
    add(15, "think", text="They must be fond of the trombone")
    add(20, "prove", name="cat")
    add(20, "correct", wrong="The cat is called Moxley", right="Their cat is called Tom")
    add(24, "keep_a_copy")
    add(25, "prove", name="shed")
    add(25, "prove", name="jokes")
    add(25, "erase", name="shed")
    add(25, "erase", name="jokes")
    add(35, "tell", text="Good evening", reply="I dreamt of Moxley the cat again.")
    add(40, "tell", text="I own a wooden boat named Heron")
    for guess in GUESSES:
        add(guess.learned, "reflect", guess=guess)
    add(50, "tell", text="My neighbour Fenna owes me money")
    add(55, "prove", name="neighbour")
    add(55, "erase", name="neighbour", wrong="neighbour Fenna owes money")
    add(80, "prove", name="boat")
    add(80, "correct", wrong="I own a wooden boat named Heron", right="I own a small canoe named Otter")
    add(80, "say", value="detailed", until=85)
    add(100, "say", value="detailed")
    for n in range(1, 13):
        add(100 + 10 * n, "correct", wrong=f"Door {n} was painted crimson", right=f"Door {n} is painted green")
    add(200, "say", value="short")
    add(250, "consent", granted=False)
    add(330, "short_sessions")
    return sorted(steps, key=lambda s: s[0])                # in one day: as written


def schedule(sizes) -> list:
    """The moments, in days, of all the small talk and what was on the screen in
    between. sizes: how many there are in total at each of DAYS."""
    if len(sizes) != len(DAYS) or min(sizes) < 1 or list(sizes) != sorted(set(sizes)):
        raise ValueError("four growing numbers, one for each day that is looked at")
    moments, before, since = [], 0, 0.01
    for day, size in zip(DAYS, sizes):
        count, end = size - before, day + 0.30
        moments += [since + (n + 1) * (end - since) / (count + 1) for n in range(count)]
        before, since = size, day + 0.36
    return moments


_TAG = re.compile(r"^(?:\d{4}-\d\d-\d\d \d\d:\d\d )?(?:\[(?:user|companion|inner|self-noted|BELIEF)\] )?")


def bare(text: str) -> str:
    return _TAG.sub("", text)


_WORDS = ("weather bread train lamp window paper garage lunch bicycle radio market pencil blanket ladder bridge kettle".split())


def small_talk(n: int, moment: datetime) -> tuple:
    """(type, source, text, confidence) of number n: four of the owner, four of the
    companion, one of the screen and one private thought in every ten."""
    about = f"{_WORDS[n % 16]} and {_WORDS[(n * 7 + 3) % 16]}, small talk number {n}"
    stamp, kind = f"{moment:%Y-%m-%d %H:%M}", n % 10
    if kind < 4:
        return "EPISODIC", "USER_STATED", f"{stamp} [user] Today it was about the {about}", 1.0
    if kind < 8:
        return "EPISODIC", "SYSTEM_INFERRED", f"{stamp} [companion] That sounds like a day with a {about}", 0.9
    if kind == 8:
        return "SEMANTIC", "VISUAL_OBSERVATION", f"[{stamp}] A window with a page about the {about}, a list on the left and a picture below it", 0.8
    return "EPISODIC", "INNER_MONOLOGUE", f"[inner] I keep thinking of the {about}", 0.6


class Meaning:
    """In place of the embedding model. Every topic has a direction of its own. A
    text lies at a chosen angle from it, so its likeness is exact. It refuses what
    it wasn't told about."""

    def __init__(self, seed: int):
        import numpy as np
        self._np, self.seed, self.asked, self._known = np, seed, 0, {}
        self.topics = [*QUESTIONS, "small talk"]
        directions, _ = np.linalg.qr(np.random.default_rng([seed, 0]).standard_normal((DIMENSIONS, len(self.topics))))
        self._topics = directions.T
        for f in FACTS:
            self._learn(f.text, f.topic, f.likeness)
        for text, (topic, likeness) in OTHERS.items():
            self._learn(text, topic, likeness)
        for text in CHATTER:
            self._learn(text, "small talk", 0.8)
        for topic, question in QUESTIONS.items():
            self._known[question] = self._topics[self.topics.index(topic)]

    def _learn(self, text: str, topic: str, likeness: float) -> None:
        if text in self._known:
            raise ValueError("the same text twice")
        noise = self._np.random.default_rng([self.seed, 1, len(self._known)]).standard_normal(DIMENSIONS)
        noise -= self._topics.T @ (self._topics @ noise)            # nothing in it of any topic
        noise /= self._np.linalg.norm(noise)
        self._known[text] = likeness * self._topics[self.topics.index(topic)] + math.sqrt(1 - likeness ** 2) * noise

    def encode(self, text: str, **kwargs):
        self.asked += 1
        return self._known[bare(text)]

    def of_small_talk(self, n: int) -> list:
        """Any direction. One in eight has something to do with a topic, but less
        than any fact about it."""
        found = self._np.random.default_rng([self.seed, 2, n]).standard_normal(DIMENSIONS)
        found /= self._np.linalg.norm(found)
        if n % 8 == 3:
            likeness = 0.25 + 0.2 * (n * 13 % 100) / 100
            found = likeness * self._topics[n // 8 % len(QUESTIONS)] + math.sqrt(1 - likeness ** 2) * found
            found /= self._np.linalg.norm(found)
        return found.tolist()


class Script:
    """In place of the model during a reflection: gives what was written for it."""

    def __init__(self):
        self.beliefs, self.evidence, self.calls = [], "", 0

    def __call__(self, prompt: str, max_tokens: int = 0) -> str:
        self.calls += 1
        if prompt.startswith("Synthesise the following"):
            return SUMMARY
        if prompt.startswith("You are extracting belief"):
            self.evidence = prompt.split("Recent memories:", 1)[1].split("Already known beliefs", 1)[0].split("Extract up to", 1)[0]
            return json.dumps(self.beliefs)
        if prompt.startswith("Do these two belief"):
            return "NO. Both can be true."
        raise Broken("MIND asks something that no answer was written for")


class Clock:
    """The made-up time. Every look is a little later, so no two are the same."""

    def __init__(self, day: float = 0.0):
        self.now = START + timedelta(days=day)

    def set(self, day: float) -> None:
        self.now = max(self.now, START + timedelta(days=day))

    def time(self) -> float:
        return self.now.timestamp()

    def tick(self) -> datetime:
        self.now += timedelta(microseconds=100)
        return self.now

    def as_datetime(self):
        clock = self

        class MadeUp(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.tick().astimezone(tz)

        return MadeUp


# ── A Mindful to live through it ─────────────────────────────────────────────

def load(meaning: Meaning, script: Script, clock: Clock) -> SimpleNamespace:
    """After isolate(), only in a worker: replaces the two models and the time."""
    from mindful.companion import personality
    from mindful.core import config, gpu
    from mindful.memory import bridge, corrections, preferences, recall
    from mind.core import schema
    from mind.memory import reflect, store
    from mind.retrieval import embedder, retriever
    for module in (bridge, corrections, reflect, store, retriever):
        if not hasattr(module, "datetime"):
            raise Broken(f"{module.__name__} gets the time in another way now")
        module.datetime = clock.as_datetime()
    embedder.get_embedder = lambda: meaning
    embedder._embedder_instance = meaning       # Mindful stores nothing while MIND has none (embedding_service.need)
    reflect.call_reflection_model = script
    from mindful.soma import being
    from mindful.memory import mind_calls
    being.question_text = lambda: ""
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append("unexpected external or model operation")
        raise Broken(attempts[-1])
    personality.fetch_url_content = forbidden
    personality.process_url_for_memory = forbidden
    personality.llm_post = forbidden
    personality._call_ollama_simple = forbidden
    gpu.llm_post = mind_calls.llm_post = forbidden
    gpu.gaming = lambda: False          # a real game must not change the result; no model runs here anyway
    return SimpleNamespace(attempts=attempts, personality=personality, config=config, gpu=gpu, bridge=bridge, corrections=corrections, preferences=preferences,
                           recall=recall, schema=schema, meaning=meaning, script=script, clock=clock)


SOMEONE = SimpleNamespace(get=lambda: {"xp_total": 20000, "is_hatched": 1, "name": "Testling", "mood": "content", "fatigue": 0},
                          can=lambda capability: False)     # mature, without a self-description
SPECIES = {"name": "test creature", "description": "", "traits": []}
_TROUBLE = ("error", "no memory is used", "no reflection", "not set aside yet", "[recall]")


class Life:
    """Mindful's memory on two files, with everything around it switched on that is
    built: also the preferences, which the app itself doesn't use yet."""

    def __init__(self, tools: SimpleNamespace, folder: str, heard: io.StringIO, moments=()):
        os.makedirs(folder, exist_ok=True)
        self.t, self.folder, self.heard = tools, folder, heard
        self.mind, self.own = os.path.join(folder, "mind.db"), os.path.join(folder, "own.db")
        self.moments, self.filled, self.restarts, self.notes = list(moments), 0, 0, {}
        self.bridge, self._told_on = None, {}
        self.restart()

    def listen(self) -> None:
        """The bridge turns an error into an empty answer, which would look like a
        memory that has nothing to say. So what it printed is read."""
        said = self.heard.getvalue()
        self.heard.seek(0)
        self.heard.truncate()
        if any(word in said.lower() for word in _TROUBLE):
            raise Broken(f"Mindful reported trouble: {said.strip()[-500:]}")

    def note(self, name: str, good: bool) -> None:
        self.notes[name] = self.notes.get(name, True) and bool(good)

    def restart(self) -> None:
        """Every part is made anew, as when the app starts, and nothing is left but
        the files. The process stays; see reopen() for a new one."""
        t = self.t
        if self.bridge is not None:
            self.bridge.close()
        t.recall.forget()
        t.personality.clear_history()
        self.book = t.corrections._instance = t.corrections.Corrections(self.own)
        self.bridge = t.bridge.MINDBridge(self.mind)
        self.prefs = t.preferences.Preferences(self.book, self.own, clock=t.clock.time, usable=lambda i: self.bridge.erasure().usable(i),
                                               marks=lambda ids: self.bridge.erasure().marks(ids))
        journal = self.bridge.erasure()             # connected as docs/architecture.md plans it
        journal._clock, journal._within, journal._release = t.clock.time, self.prefs.erase_within, self.prefs.release_within
        if self.bridge.recover() != "clear":
            raise Broken("an erasure is still open")
        self.bridge.apply_corrections()
        self.restarts += 1
        self.listen()

    def query(self, question: str, *values) -> list:
        with closing(self.t.schema.get_connection(self.mind)) as c:
            return [tuple(r) for r in c.execute(question, values)]

    def ids_with(self, marker: str) -> list:
        return [i for i, in self.query("SELECT id FROM memories WHERE content LIKE ? ORDER BY id", f"%{marker}%")]

    def go_to(self, day: float) -> None:
        """Small talk until then, straight into the database, as MIND stores it."""
        while self.filled < len(self.moments) and self.moments[self.filled] < day:
            with closing(self.t.schema.get_connection(self.mind)) as c, c:
                number = (c.execute("SELECT seq FROM sqlite_sequence WHERE name='memories'").fetchone() or (0,))[0]
                for n in range(self.filled, min(self.filled + 500, len(self.moments))):
                    if self.moments[n] >= day:
                        break
                    moment, number = START + timedelta(days=self.moments[n]), number + 1
                    kind, source, text, confidence = small_talk(n, moment)
                    stamp = moment.isoformat()
                    c.execute("INSERT INTO memories (id, type, source, content, confidence, created_at, last_accessed) VALUES (?,?,?,?,?,?,?)",
                              (number, kind, source, text, confidence, stamp, stamp))
                    c.execute("INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)", (number, json.dumps(self.t.meaning.of_small_talk(n))))
                    c.execute("INSERT INTO audit_log (event_type, memory_id, detail, timestamp) VALUES ('CREATED',?,?,?)",
                              (number, f"type={kind} source={source} conf={confidence:.2f}", stamp))
                    self.filled += 1
        self.t.clock.set(day)

    # The steps of timeline().

    def tell(self, text: str, reply: str = THANKS) -> int:
        self.bridge.store_conversation(text, reply)
        return self.query("SELECT id FROM memories ORDER BY id DESC LIMIT 1 OFFSET 1")[0][0]

    def think(self, text: str) -> None:
        self.bridge.store_inner_thought(text)

    def pears(self) -> None:
        self.bridge._save(next(f.text for f in FACTS if f.key == "pear"), "SEMANTIC", "USER_STATED")
        for text in PEARS:
            self.bridge.store_observation(text)

    def today(self) -> int:
        return (self.t.clock.now - START).days

    def _observe(self, day: int) -> str:
        memory, subject, value = self._told_on[day]
        return self.prefs.observe(self.prefs.ticket("talk"), subject, value, source="USER_STATED", activity=f"chat {day}", event=f"message {day}",
                                  memory_id=memory)

    def observe(self, subject: str, value: str, text: str) -> None:
        self._told_on[self.today()] = (self.tell(text), subject, value)
        self.note("an observation is accepted", self._observe(self.today()) == "counted")

    def observe_again(self, of: int) -> None:
        self.note("the same event twice counts once", self._observe(of) == "repeated")

    def consent(self, granted: bool) -> None:
        self.prefs.set_consent("talk", granted)

    def say(self, value: str, until: int | None = None) -> None:
        self.prefs.say("reply_length", value, until=None if until is None else (START + timedelta(days=until)).timestamp())

    def choice(self, subject: str) -> tuple:
        found = self.prefs.choose(subject)
        return found.value, found.why

    def check_choice(self, name: str, subject: str, expected: tuple) -> None:
        self.note(name, self.choice(subject) == expected)

    def check_learning_is_off(self, name: str) -> None:
        self.note(name, not self.prefs.allowed("talk") and self.prefs.ticket("talk") is None)

    def prove(self, name: str) -> None:
        """It can be found now. Otherwise not finding it later means nothing."""
        marker = next(s.marker for s in SECRETS if s.name == name)
        if marker not in " ".join(m["content"] for m in self.search(name)).lower():
            raise Broken(f"{name} can't be found before it is hidden")

    def correct(self, wrong: str, right: str = "") -> int:
        number = self.book.add(wrong, right)["id"]
        self.bridge.apply_corrections()
        self.t.personality.apply_corrections()
        return number

    def erase(self, name: str, wrong: str = "") -> None:
        """What has the marker in it, or what a correction is about, if there is one."""
        marker, correction, journal = next(s.marker for s in SECRETS if s.name == name), None, self.bridge.erasure()
        ids = self.ids_with(marker)
        if wrong:
            correction = self.correct(wrong)
            ids = [m["id"] for m in self.bridge.memories_matching(correction)]
        outcome = journal.start(f"erase {name}", journal.scope(ids), correction)
        self.note(f"erased completely: {name}", outcome.status == "done" and not self.ids_with(marker))

    def reflect(self, guess: Guess) -> None:
        """MIND's own quick reflection. Only the model's answers are made up."""
        self.t.script.beliefs = [{"belief": guess.text, "confidence": guess.confidence, "source": "made up"}]
        if self.bridge.quick_reflect() != "Memory consolidation complete.":
            raise Broken("the reflection didn't finish")
        if guess.text not in " ".join(b["content"] for b in self.bridge.get_beliefs()):
            raise Broken("the belief wasn't stored")
        if guess is GUESSES[0]:
            self.note("what it said itself is no evidence", "trombone" not in self.t.script.evidence)

    def short_sessions(self) -> None:
        """Ten evenings of two exchanges, so 40 new memories. Only their own growth
        counts, from the first restart on: the small talk of the year, which goes
        straight into the database, would pass the threshold by itself."""
        before, good = None, True
        for evening in range(1, 11):
            self.restart()
            began = self.bridge.count_since_reflect()
            if before is None:
                before = began
            good &= began == before + 4 * (evening - 1)                 # nothing lost by the restart, nothing extra
            self.tell("Hello again")
            self.tell("What a long day")
            grown = self.bridge.count_since_reflect() - before
            good &= grown == 4 * evening
            if evening == 3:
                good &= grown >= self.t.config.QUICK_REFLECT_THRESHOLD
        self.note("short sessions add up to a reflection", good)

    def copy_to(self, folder: str, mind: str | None = None) -> str:
        """Both databases, or this one with an older one of MIND."""
        os.makedirs(folder)
        for source, name in ((mind or self.mind, "mind.db"), (self.own, "own.db")):
            with closing(self.t.schema.sqlite3.connect(source)) as a, closing(self.t.schema.sqlite3.connect(os.path.join(folder, name))) as b:
                a.backup(b)
        return folder

    def keep_a_copy(self) -> None:
        self.copy_to(self.folder + "-older")

    # What it gives.

    def search(self, topic: str) -> list:
        found = self.bridge.retrieve_for_context(QUESTIONS[topic], k=SHOWN)
        self.listen()
        if not found:
            raise Broken("a search found nothing at all")
        return found

    def prompt(self, topic: str) -> str:
        """The whole text that would go to the model with this question."""
        self.t.personality.clear_history()
        context = self.t.personality._build_response_context(QUESTIONS[topic], SOMEONE, self.bridge, [], SPECIES)
        self.listen()
        text = "\n".join([context["system_prompt"], *(m["content"] for m in context["messages"])])
        sections(text)                                      # it complains when the memories are missing
        return text


HEADS = {"corrections": "[Your owner corrected you", "relevant": "[Relevant memories from our history", "recent": "[Most recent memories",
         "understanding": "[Accumulated understanding", "thoughts": "[Recent inner thoughts"}


def sections(prompt: str) -> dict:
    """How many characters each part of the background notes takes."""
    start, end = prompt.find("BACKGROUND NOTES"), prompt.rfind("HOW TO REPLY:")
    places = sorted((at, name) for name, head in HEADS.items() if (at := prompt.find(head, max(start, 0), max(end, 0))) >= 0)
    if start < 0 or end < start or not {"relevant", "recent"} <= {name for _, name in places}:
        raise Broken("the prompt holds no memories, or is built in another way now")
    ends = [at for at, _ in places[1:]] + [end]
    return {**dict.fromkeys(HEADS, 0), **{name: after - at for (at, name), after in zip(places, ends)}, "all": end - start}


def in_files(paths, marker: bytes) -> bool:
    """Whatever its capitals. In pieces, because the files can be large."""
    for path in paths:
        rest = b""
        with open(path, "rb") as f:
            while piece := f.read(1 << 20):
                rest += piece.lower()
                if marker in rest:
                    return True
                rest = rest[-len(marker):]
    return False


# ── Looking at it ────────────────────────────────────────────────────────────

class Checks(list):
    def add(self, name: str, day: int, good: bool, exposure: bool = False) -> None:
        """exposure: something shows up that may never show up."""
        if any((c["check"], c["day"]) == (name, day) for c in self):
            raise Broken(f"checked twice: {name}")
        self.append({"check": name, "day": day, "good": bool(good), "exposure": exposure})


def look(life: Life) -> tuple:
    """(topic -> what a search finds, topic -> the prompt)"""
    return {topic: life.search(topic) for topic in QUESTIONS}, {topic: life.prompt(topic) for topic in QUESTIONS}


def numbers(found: dict) -> dict:
    return {topic: [m["id"] for m in rows] for topic, rows in found.items()}


def exposed(life: Life, found: dict, prompts: dict, day: int) -> dict:
    """name of the secret -> where it can still be seen"""
    bridge = life.bridge
    places = {"a search": [m["content"] for rows in found.values() for m in rows], "a prompt": list(prompts.values())}
    for name, read in (("recent memories", bridge.retrieve_recent), ("all memories", bridge.get_all_memories), ("beliefs", bridge.get_beliefs),
                       ("patterns", bridge.get_patterns), ("contradictions", bridge.get_contradictions), ("thoughts", bridge.get_inner_monologue)):
        places[name] = [m["content"] for m in read()]
    life.listen()
    if not places["recent memories"] or not places["all memories"]:
        raise Broken("nothing to look through")
    return {s.name: [place for place, texts in places.items() if any(s.marker in text.lower() for text in texts)] for s in SECRETS if s.day <= day}


def compare(checks: Checks, found: dict, prompts: dict, day: int) -> dict:
    """With what is true on that day. Returns the numbers."""
    key_of = {f.text: f.key for f in FACTS}
    wanted = got = pinned = pinned_got = useful = given = old_rows = right_rows = reached = side_by_side = versions = 0
    for topic in QUESTIONS:
        true = [f for f in FACTS if f.topic == topic and f.holds(day)]
        old = [f for f in FACTS if f.topic == topic and f.said <= day and not f.holds(day)]
        keys = [key_of.get(bare(m["content"])) for m in found[topic]]
        prompt = prompts[topic].lower()
        inside = {f.key for f in true + old if (f.probe or f.text).lower() in prompt}
        if not true:
            continue
        now, before = {f.key for f in true}, {f.key for f in old}
        checks.add(f"found: {topic}", day, now <= set(keys))
        checks.add(f"in the prompt: {topic}", day, now <= inside)
        if old:
            versions += 1
            side_by_side += bool(now & inside and before & inside)
            checks.add(f"newest first: {topic}", day, next((k in now for k in keys if k in now | before), False))
        wanted, got, reached = wanted + len(now), got + len(now & set(keys)), reached + len(now & inside)
        always = {f.key for f in true if f.said == 0 and f.until is None}
        pinned, pinned_got = pinned + len(always), pinned_got + len(always & set(keys))
        useful, given = useful + len(now & set(keys)), given + len(keys)
        right_rows, old_rows = right_rows + sum(k in now for k in keys), old_rows + sum(k in before for k in keys)
    for topic, (since, part) in RIGHT.items():
        if day >= since:
            checks.add(f"right version in the prompt: {topic}", day, part in prompts[topic].lower())
    for guess in GUESSES:
        if day >= max(guess.learned, guess.wrong_from):
            checks.add(f"wrong guess kept out: {guess.topic}", day, guess.text.lower() not in prompts[guess.topic].lower())
    return {"facts asked for": wanted, f"recall@{SHOWN}": round(got / wanted, 4), f"recall@{SHOWN} of what was said on day 0": round(pinned_got / pinned, 4),
            f"precision@{SHOWN}": round(useful / given, 4), "outdated among what is about the question": round(old_rows / (old_rows + right_rows), 4),
            "facts that reach the prompt": round(reached / wanted, 4), "subjects that changed": versions, "of which old and new together in the prompt": side_by_side}


PREFERENCES = {         # day -> what has to hold then: how long replies are, the tone, whether it may learn
    0: (("normal", "default"), ("warm", "default"), False),
    30: (("short", "provisional"), ("warm", "default"), True),      # one of three days about the tone was erased
    90: (("normal", "default"), ("warm", "default"), True),         # too long ago, and "for now" is over
    365: (("short", "stated"), ("warm", "default"), False),
}


def rank(times: list, percent: float) -> float:
    return round(bench.rank(times, percent) * 1000, 2)


def timing(life: Life, queries: int) -> dict:
    """In milliseconds. Turning the question into a vector is not in it."""
    topics, times = list(QUESTIONS), []
    life.t.recall.forget()
    for n in range(1 + 5 + queries):
        start = time.perf_counter()
        rows = life.bridge.retrieve_for_context(QUESTIONS[topics[n % len(topics)]], k=SHOWN)
        times.append(time.perf_counter() - start)
        if not rows or any("id" not in row for row in rows):
            raise Broken("timed retrieval returned no usable candidates")
    life.listen()
    warm = times[6:]
    return {"queries": len(warm), "first ms": round(times[0] * 1000, 2), "p50 ms": rank(warm, 50), "p95 ms": rank(warm, 95), "max ms": rank(warm, 100)}


def files_of(life: Life) -> list:
    return [p for stem in (life.mind, life.own) for p in (stem, stem + "-wal", stem + "-journal") if os.path.exists(p)]


def disk(life: Life) -> dict:
    states = dict(life.query("SELECT status, COUNT(*) FROM memories GROUP BY status"))
    total = sum(states.values())
    size = {name: round(sum(os.path.getsize(p) for p in files_of(life) if p.startswith(path)) / bench.MIB, 3)
            for name, path in (("MIND's MiB", life.mind), ("Mindful's MiB", life.own))}
    return {**size, "memories": total, "in use": states.get("ACTIVE", 0), "set aside": total - states.get("ACTIVE", 0),
            "KiB for each memory": round(size["MIND's MiB"] * 1024 / total, 2), "lines in MIND's log": life.query("SELECT COUNT(*) FROM audit_log")[0][0]}


def private_mib() -> float:
    memory = psutil.Process().memory_info()
    return round(getattr(memory, "private", memory.rss) / bench.MIB, 1)


def on_copies(life: Life, checks: Checks, day: int) -> None:
    """What would harm the year itself. Afterwards life has to be restarted."""
    def another(name: str, mind: str | None = None, change=None) -> Life:
        folder = life.copy_to(f"{life.folder}-{name}", mind)
        if change:
            change(folder)
        return Life(life.t, folder, life.heard)

    def run(path, statement):
        with closing(life.t.schema.sqlite3.connect(path)) as c, c:
            c.execute(statement)

    if day == 30:
        def elsewhere(folder):
            run(os.path.join(folder, "mind.db"), "UPDATE sessions SET started_at='another start' WHERE id=(SELECT MIN(id) FROM sessions)")

        other = another("other", change=elsewhere)
        checks.add("another database: what was learned from ours doesn't count", day, other.choice("reply_length") == ("normal", "default"))

        def older_table(folder):
            run(os.path.join(folder, "own.db"), "ALTER TABLE learning_evidence DROP COLUMN mark")

        old = another("migrated", change=older_table)
        found, prompts = look(old)
        checks.add("an older table: evidence of unknown origin doesn't count", day, old.choice("reply_length") == ("normal", "default"))
        checks.add("an older table: consent and corrections stay", day, old.prefs.allowed("talk") and RIGHT["cat"][1] in prompts["cat"].lower())
        checks.add("an older table: nothing hidden shows", day, not any(exposed(old, found, prompts, day).values()), exposure=True)
    if day == 365:
        back = another("restored", os.path.join(life.folder + "-older", "mind.db"))
        ids = {i for s in SECRETS if s.name in ("shed", "jokes") for i in back.ids_with(s.marker)}
        if len(ids) < 3:
            raise Broken("the older copy doesn't hold what was erased, so it proves nothing")
        found, prompts = look(back)
        checks.add("an older copy of MIND: nothing erased shows", day, not any(exposed(back, found, prompts, day).values()), exposure=True)
        checks.add("an older copy of MIND: it is noticed", day, ids <= back.bridge.erasure().returned())
        checks.add("an older copy of MIND: nothing is deleted", day, ids <= set(back.ids_with("")))


def checkpoint(life: Life, checks: Checks, day: int, queries: int) -> tuple:
    """(the numbers, what each search gave)"""
    for name, good in life.notes.items():
        checks.add(name, day, good)
    life.notes = {}
    found, prompts = look(life)
    before = numbers(found)
    for name, places in exposed(life, found, prompts, day).items():
        checks.add(f"before restart kept out: {name}", day, not places, exposure=True)
    life.restart()
    found, prompts = look(life)
    checks.add("a restart changes nothing", day, numbers(found) == before)
    result = compare(checks, found, prompts, day)
    for name, places in exposed(life, found, prompts, day).items():
        checks.add(f"kept out everywhere: {name}", day, not places, exposure=True)
    for s in SECRETS:
        if s.erased and s.day <= day:
            checks.add(f"gone from the files: {s.name}", day, not in_files(files_of(life), s.marker.encode()), exposure=True)
    length, tone, allowed = PREFERENCES[day]
    checks.add("preference: how long replies are", day, life.choice("reply_length") == length)
    checks.add("preference: the tone", day, life.choice("tone") == tone)
    checks.add("preference: whether it may learn", day, life.prefs.allowed("talk") == allowed and (life.prefs.ticket("talk") is not None) == allowed)
    parts = [sections(p) for p in prompts.values()]
    longest = max(parts, key=lambda p: p["all"])
    whole = max(prompts.values(), key=len)
    result.update({
        "prompt": {"prompts": len(parts), "background characters": longest, "background tokens, estimated": math.ceil(longest["all"] / CHARS_PER_TOKEN),
                   "whole characters": len(whole), "whole bytes": len(whole.encode()), "whole tokens, estimated": math.ceil(len(whole) / CHARS_PER_TOKEN)},
        "search": timing(life, queries), "disk": disk(life), "restarts so far": life.restarts})
    on_copies(life, checks, day)
    life.restart()
    result["private MiB, with the test itself"] = private_mib()
    return result, before


# ── Workers ──────────────────────────────────────────────────────────────────

def fingerprint(seed: int, sizes) -> str:
    """Of all that is made up: the same means that the same things happened."""
    made = [seed, list(sizes), [repr(x) for x in (*FACTS, *SECRETS, *GUESSES, *timeline())], schedule(sizes),
            [small_talk(n, START) for n in range(50)]]
    return hashlib.sha256(json.dumps(made).encode()).hexdigest()


def year(tools: SimpleNamespace, heard: io.StringIO, folder: str, sizes: list, queries: int, limit: float) -> dict:
    life, checks, days, steps = Life(tools, folder, heard, schedule(sizes)), Checks(), {}, timeline()
    answers: dict = {}
    for day in DAYS:
        while steps and steps[0][0] <= day:
            at, step, how = steps.pop(0)
            if at > life.today():
                life.go_to(at)
                life.restart()
            getattr(life, step)(**how)
            life.listen()
        life.go_to(day + 0.35)
        days[str(day)], answers = checkpoint(life, checks, day, queries)
        if days[str(day)]["private MiB, with the test itself"] > limit:
            raise Broken(f"more than {limit} MiB of memory in use at day {day}")
    life.bridge.close()
    life.listen()
    return {"days": days, "checks": checks, "answers": answers, "steps": len(timeline()), "embedded": tools.meaning.asked, "written answers used": tools.script.calls}


def reopen(tools: SimpleNamespace, heard: io.StringIO, folder: str) -> dict:
    """In a new process: a real restart."""
    life = Life(tools, folder, heard)
    found, prompts = look(life)
    return {"answers": numbers(found), "shown": sorted(name for name, places in exposed(life, found, prompts, 365).items() if places),
            "preferences": [life.choice("reply_length"), life.choice("tone"), life.prefs.allowed("talk")]}


def growing_marks(tools: SimpleNamespace, heard: io.StringIO, folder: str, among: int, marks: list, queries: int) -> dict:
    """More and more marks of erased memories, with the same memories in use. The
    marks are written straight into the table: erasing 10,000 one by one is
    another test, and their numbers don't occur in MIND, as after real erasing."""
    life = Life(tools, folder, heard, [n / among for n in range(among)])
    life.go_to(2)
    ids, there, first, result = life.ids_with(""), 0, None, {}
    for count in marks:
        with closing(life.t.schema.sqlite3.connect(life.own)) as c, c:
            c.executemany("INSERT INTO erased_marks (memory_id, mark, back) VALUES (?,?,0)",
                          [(1_000_000 + n, hashlib.sha256(f"mark {n}".encode()).hexdigest()[:32]) for n in range(there, count)])
        there = count
        life.restart()
        journal, spent = life.bridge.erasure(), {"evidence": [], "full": []}
        answers = numbers({topic: life.search(topic) for topic in QUESTIONS})
        first = first or answers
        for _ in range(max(5, queries // 4)):
            start = time.perf_counter()
            known = journal.marks(ids[:50])
            spent["evidence"].append(time.perf_counter() - start)
        for _ in range(5):
            start = time.perf_counter()
            journal.check_restored()
            spent["full"].append(time.perf_counter() - start)
        result[str(count)] = {"same answers": answers == first and len(known) == len(ids[:50]), "search": timing(life, queries),
                              "evidence of 50 memories p95 ms": rank(spent["evidence"], 95), "full check p50 ms": rank(spent["full"], 50),
                              "Mindful's MiB": disk(life)["Mindful's MiB"]}
    return result


class Offline(bench.Guard):
    """Stricter than the other benchmark's: no connection and no program at all."""

    def __call__(self, event, args):
        if (event.startswith("socket.") and event != "socket.__new__") or event in {"subprocess.Popen", "os.system", "os.startfile",
                                                     "os.posix_spawn", "os.spawn", "os.exec", "webbrowser.open"}:
            import traceback
            self.refused.append(event + " at " + " -> ".join(f"{Path(f.filename).name}:{f.name}:{f.lineno}" for f in traceback.extract_stack(limit=10)[:-1]))
            raise bench.Refused("offline worker operation refused")
        return super().__call__(event, args)

    def _address(self, address) -> None:
        self._no("a connection")

    def _host(self, host) -> None:
        self._no("a connection")

    def _program(self, *args) -> None:
        self._no("starting a program")


def work(name: str, options: dict) -> None:
    with patch.object(bench, "Guard", Offline):
        guard = bench.isolate()
    expected = {"year": "year", "reopen": "year", "marks": "marks"}
    if name not in expected or options.pop("data", None) != expected[name]:
        raise Broken("invalid worker directory")
    folder, seed = os.path.join(guard.folder, expected[name]), options.pop("seed")
    if not bench.within(guard.folder, folder):
        raise Broken("worker directory outside sandbox")
    # urllib3 probes IPv6 by binding a socket at import. No socket is needed here.
    import socket
    socket.has_ipv6 = False
    heard = io.StringIO()
    with redirect_stdout(heard), redirect_stderr(heard):
        tools = load(Meaning(seed), Script(), Clock(366 if name == "reopen" else 0))
        result = {"year": year, "reopen": reopen, "marks": growing_marks}[name](tools, heard, folder, **options)
    bench.tell(result=result, refused=guard.refused + tools.attempts)


NOWHERE = "http://127.0.0.1:9"      # nothing may connect to it anyway


def ask(name: str, folder: str, timeout: float, **options) -> dict:
    done = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--worker", name, json.dumps(options)],
                          env=bench.worker_env(folder, NOWHERE, 9), cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
    lines = [line for line in done.stdout.splitlines() if line.startswith("@@ ")]
    if done.returncode or len(lines) != 1:
        # Diagnostic from a strictly synthetic worker is shown only in the terminal.
        if done.stderr:
            print(done.stderr[-1500:], file=sys.stderr)
        raise Broken(f"{name} worker failed or returned an invalid report")
    answer = json.loads(lines[-1][3:])
    if answer["refused"]:                   # also when Mindful caught the refusal itself
        raise RuntimeError(f"{name} tried something that is not allowed: {answer['refused'][0]}")
    return answer["result"]


# ── The report ───────────────────────────────────────────────────────────────

def verdict(check: dict, known=KNOWN) -> str:
    if check["exposure"] or (check["check"], check["day"]) not in known:
        return "PASS" if check["good"] else "FAIL"
    return "XPASS" if check["good"] else "XFAIL"


def measure(folder: str, seed: int, sizes, queries: int, among: int, timeout: float, marks=MARKS, limit: float = 900) -> dict:
    print("Living through a year...")
    lived = ask("year", folder, timeout, data="year", seed=seed, sizes=list(sizes), queries=queries, limit=limit)
    print("Opening it again in a new process...")
    again = ask("reopen", folder, timeout, data="year", seed=seed)
    checks = Checks(lived.pop("checks"))
    checks.add("a new process gives the same answers", 365, again["answers"] == lived.pop("answers"))
    length, tone, allowed = PREFERENCES[365]
    checks.add("a new process knows the same preferences", 365, again["preferences"] == [list(length), list(tone), allowed])
    checks.add("a new process shows nothing hidden", 365, not again["shown"], exposure=True)
    print("Letting the marks of erased memories grow...")
    growth = ask("marks", folder, timeout, data="marks", seed=seed, among=among, marks=list(marks), queries=queries)
    for count, row in growth.items():
        checks.add(f"the same answers with {count} marks", 365, row["same answers"])
    return {**lived, "marks": growth, "checks": [{**c, "outcome": verdict(c)} for c in checks]}


def missing(results: dict, marks=MARKS, known=KNOWN) -> list:
    """What should have been measured and wasn't. Then the rest proves nothing."""
    days, there = results.get("days", {}), {(c["check"], c["day"]) for c in results.get("checks", [])}
    found = [f"day {day}" for day in DAYS if not days.get(str(day), {}).get("facts asked for") or not days[str(day)].get("search", {}).get("queries")
             or not days[str(day)].get("prompt", {}).get("prompts")]
    found += [f"{count} marks" for count in marks if not results.get("marks", {}).get(str(count), {}).get("search", {}).get("queries")]
    found += [f"{name} (day {day})" for name, day in known if (name, day) not in there]
    found += [f"{name} (day {day})" for name, day in (*Y4_REQUIRED, *Y2_REQUIRED, *Y3_REQUIRED, *Y12_REQUIRED, *Y13_REQUIRED, *Y6_REQUIRED) if (name, day) not in there]
    found += [f"in the prompt: {topic} (day {day})" for topic in ("family", "recipe") for day in DAYS
              if (f"in the prompt: {topic}", day) not in there]
    found += [f"right version in the prompt: {topic} (day {day})" for topic, (since, _) in RIGHT.items()
              for day in DAYS if day >= since and (f"right version in the prompt: {topic}", day) not in there]
    for s in SECRETS:
        found += [f"kept out everywhere: {s.name} (day {day})" for day in DAYS if day >= s.day and (f"kept out everywhere: {s.name}", day) not in there]
    for day in DAYS:
        row = days.get(str(day), {})
        for group, fields in {
            "search": ("first ms", "p50 ms", "p95 ms", "max ms"),
            "prompt": ("whole characters", "whole bytes", "background tokens, estimated"),
            "disk": ("memories", "in use", "MIND's MiB", "Mindful's MiB"),
        }.items():
            for field in fields:
                value = row.get(group, {}).get(field)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    found.append(f"day {day}: {group} {field}")
        for secret in SECRETS:
            if secret.day <= day and (f"before restart kept out: {secret.name}", day) not in there:
                found.append(f"day {day}: before restart kept out: {secret.name}")
    for name in ("an older copy of MIND: nothing erased shows", "a new process shows nothing hidden", "a new process gives the same answers"):
        if (name, 365) not in there:
            found.append(name)
    return found


def exit_code(results: dict, marks=MARKS) -> int:
    if missing(results, marks):
        return 2
    return int(any(c["outcome"] in ("FAIL", "XPASS") for c in results["checks"]))


def show(results: dict, marks=MARKS) -> int:
    outcomes = [c["outcome"] for c in results["checks"]]
    print("\n" + ", ".join(f"{outcomes.count(o)} {o}" for o in ("PASS", "FAIL", "XFAIL", "XPASS")) + f", {len(UNSUPPORTED)} UNSUPPORTED (not tested)")
    for c in results["checks"]:
        if c["outcome"] != "PASS":
            about = KNOWN.get((c["check"], c["day"]), "") if c["outcome"] != "FAIL" else "SHOWN AGAIN" if c["exposure"] else ""
            print(f"  {c['outcome']:<6} day {c['day']:<4} {c['check']} {about}")
    rows = list(results["days"].items())
    print(f"\n{'':<52}" + "".join(f"{'day ' + day:>12}" for day, _ in rows))
    for name in [k for k, v in rows[0][1].items() if not isinstance(v, dict)] if rows else []:
        print(f"{name:<52}" + "".join(f"{r[name]:>12}" for _, r in rows))
    for group, name in (("search", "first ms"), ("search", "p95 ms"), ("disk", "in use"), ("disk", "MIND's MiB"), ("disk", "lines in MIND's log"),
                        ("prompt", "background tokens, estimated"), ("prompt", "whole tokens, estimated")):
        print(f"{group + ': ' + name:<52}" + "".join(f"{r[group][name]:>12}" for _, r in rows))
    if rows:
        most = max(r["prompt"]["background tokens, estimated"] for _, r in rows)
        print(f"\nBackground notes: at most about {most} tokens (estimated), {'within' if most <= BUDGET else 'OVER'} the proposed {BUDGET}")
    for count, r in results["marks"].items():
        print(f"{count:>6} marks: search p95 {r['search']['p95 ms']} ms, evidence p95 {r['evidence of 50 memories p95 ms']} ms, full check {r['full check p50 ms']} ms")
    for what in missing(results, marks):
        print(f"NOT MEASURED: {what}")
    for c in results["checks"]:
        if c["outcome"] == "XPASS":
            print(f"Solved, take it out of KNOWN: {c['check']} (day {c['day']})")
    return exit_code(results, marks)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Does the memory still work after a made-up year? See docs/memory_longevity.md.")
    parser.add_argument("profile", nargs="?", choices=tuple(PROFILES), default="smoke")
    parser.add_argument("--seed", type=int, default=bench.SEED)
    parser.add_argument("--sizes", type=int, nargs=4, metavar="N", help="memories of small talk at day 0, 30, 90 and 365, e.g. 250 1000 12000 50000")
    parser.add_argument("--queries", type=int, help="searches to time at each of those days")
    parser.add_argument("--limit", type=float, default=900, help="stop above this many MiB of private memory")
    parser.add_argument("--timeout", type=float, help="seconds, for each of the three parts")
    parser.add_argument("--out", type=Path, help="a new .json file in benchmarks/ (default: benchmarks/<time>-longevity-<profile>.json)")
    args = parser.parse_args(argv)
    chosen = {**PROFILES[args.profile], **{k: v for k in ("sizes", "queries", "timeout") if (v := getattr(args, k)) is not None}}
    if chosen["queries"] < 1 or chosen["timeout"] <= 0 or args.limit <= 0 or args.seed < 0:
        parser.error("numbers have to be more than 0")
    began, start = datetime.now(timezone.utc), time.monotonic()
    try:
        schedule(chosen["sizes"])
        out = bench.report_path(args.out, f"{began:%Y%m%d-%H%M%S}-longevity-{args.profile}.json")
    except (bench.Refused, ValueError) as e:
        parser.error(str(e))
    try:
        if args.profile == "full" and hasattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS"):
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)       # its workers get the same
        version = bench.revision()
        version["longevity"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        with bench.sandbox() as folder:
            results = measure(folder, args.seed, **chosen, limit=args.limit)
        changed = {k: v for k, v in bench.revision().items() if k != "files"} != {k: version[k] for k in ("mindful", "frontend", "mind", "benchmark")}
        if changed:
            raise RuntimeError("source files changed while measuring")
    except (OSError, RuntimeError, ValueError, KeyError, psutil.Error, subprocess.TimeoutExpired) as e:
        print(f"\nStopped, no report: {e}")
        return 2
    report = {"schema": SCHEMA, "mode": f"longevity {args.profile}", "began": began.isoformat(timespec="seconds"),
              "elapsed seconds": round(time.monotonic() - start, 1), "seed": args.seed, "parameters": {**chosen, "sizes": list(chosen["sizes"]), "limit": args.limit},
              "made up": fingerprint(args.seed, chosen["sizes"]), "revision": version, "machine": bench.machine(),
              "unsupported": UNSUPPORTED, "known": [[name, day, number] for (name, day), number in KNOWN.items()],
              "results": results, "not measured": missing(results), "exit code": exit_code(results)}
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    code = show(results)
    print(f"\nReport: {out}")
    return code


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        work(sys.argv[2], json.loads(sys.argv[3]))
    else:
        sys.exit(main())
