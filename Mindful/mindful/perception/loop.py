"""
loop.py — Continuous perception loop.

The heart of Mindful's continuous presence. Runs as a daemon background thread.
Every PERCEPTION_TICK_INTERVAL seconds, it:
  1. Optionally captures and describes the screen
  2. Builds a rich perception context (screen, memories, fatigue, time)
  3. Asks the model to decide: SILENT / OBSERVE / MUSE / TIRED / SLEEP /
     DEEP_REFLECT / REQUEST_SLEEP
  4. Pushes non-SILENT decisions to the event queue for the SSE stream

The loop does NOT block the main thread.
It communicates with the frontend via a thread-safe asyncio-compatible event queue.
"""

from __future__ import annotations


import json
import queue
import re
import threading
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

import requests
from mindful.core.gpu import llm_post

from mindful.core.alignment import get_alignment_preamble
from mindful.core.config import (
    CONVERSATION_MODEL,
    FATIGUE_THRESHOLD,
    FATIGUE_SLEEP_SUGGESTION,
    FATIGUE_PER_TICK,
    OLLAMA_BASE_URL,
    PERCEPTION_TICK_INTERVAL,
    QUICK_REFLECT_COOLDOWN,
    QUICK_REFLECT_THRESHOLD,
    SCREEN_CAPTURE_INTERVAL,
    SELF_REFLECT_COOLDOWN,
    SKILL_PRACTICE_CHANCE,
    STARTUP_GRACE_TICKS,
    THOUGHT_HEARTBEAT,
)
from mindful.core import growth
from mindful.companion.personality import _conversation_active
from mindful.perception.screen import capture_screen, describe_screen, store_screen_observation

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


# ── Event types ───────────────────────────────────────────────────────────────

EVENT_SILENT = "SILENT"
EVENT_STIR = "STIR"
EVENT_OBSERVE = "OBSERVE"
EVENT_MUSE = "MUSE"
EVENT_TIRED = "TIRED"
EVENT_SLEEP = "SLEEP"
EVENT_HATCH = "HATCH"
EVENT_REFLECT = "REFLECT"
EVENT_DEEP_REFLECT = "DEEP_REFLECT"
EVENT_REQUEST_SLEEP = "REQUEST_SLEEP"

CHAT_GRACE = 45         # seconds after a chat before it asks something out of curiosity
QUIET_REST_SECONDS = 300  # model-free pause, not memory consolidation
QUIET_REST_RELIEF = 40    # only a completed quiet rest earns this simulated relief
_REST_ACTIONS = frozenset((EVENT_TIRED, EVENT_SLEEP, EVENT_REQUEST_SLEEP))
_OWNER_REST_HINT = re.compile(
    r"\byou(?:['’]re| are| seem| look| must be| might be| sound)\s+(?:very |really |a bit )?(?:tired|sleepy|exhausted)\b"
    r"|\byou\s+(?:should|must|need to|ought to|have to|had better)\s+(?:get some |take a |go to |get to )?(?:rest|sleep|bed|break)\b"
    r"|\b(?:time for you to|make sure you)\s+(?:rest|sleep|take a break|go to bed)\b"
    r"|\b(?:you(?:['’]d| would) be|are you)\s+(?:very |really )?(?:tired|sleepy|exhausted)\b"
    r"|\bi\s+(?:need|should|must|want)\s+(?:to )?(?:rest|sleep|take a break)\b"
    r"|\byou deserve\s+(?:some rest|a break|some sleep)\b", re.IGNORECASE)

def _owner_rest_hint(text) -> bool:
    return isinstance(text, str) and bool(_OWNER_REST_HINT.search(text))


class PerceptionLoop:
    """
    Continuous background perception loop.

    Thread lifecycle:
      start() → daemon thread begins ticking every PERCEPTION_TICK_INTERVAL secs
      stop()  → sets self.running = False; thread exits gracefully

    All companion-initiated events are pushed to event_queue as dicts:
      {"type": "OBSERVE"|"MUSE"|"TIRED"|"SLEEP"|"DEEP_REFLECT"|"REQUEST_SLEEP",
       "content": "...", "timestamp": "..."}
    """

    def __init__(
        self,
        state: "CompanionState",
        mind_bridge: "MINDBridge",
        event_queue: queue.Queue,
        autonomy=None,
        skill_manager=None,
    ):
        self.state = state
        self.mind = mind_bridge
        self.event_queue = event_queue
        # Optional growth subsystems — injected by app.py. The loop degrades
        # gracefully if they're absent (e.g. in tests): it reads behaviour
        # parameters from static config and simply doesn't practise skills.
        self.autonomy = autonomy
        self.skills = skill_manager

        self.last_screen_capture: float = 0.0
        self.last_tick: float = 0.0
        self.running: bool = False

        # Rolling buffer of the last 3 screen descriptions
        self.screen_buffer: list[str] = []
        self._switches_at_last_look: int = -1

        # Time of last conversation (for "time since last chat" context)
        self.last_conversation_time: float = time.time()

        self._thread: Optional[threading.Thread] = None

        # ── Three-tier tick counters ───────────────────────────────────────────
        # Every tick (30s):       screen capture + fatigue
        # Every MONOLOGUE_INTERVAL ticks (90s):   inner monologue
        # Every PERCEPTION_INTERVAL ticks (5min): full LLM perception pass
        self.tick_count: int = 0
        self.MONOLOGUE_INTERVAL: int = 3
        self.PERCEPTION_INTERVAL: int = 10

        # ── Self-reflect cooldown ─────────────────────────────────────────────
        # Tracks when Echo last self-initiated a deep reflect cycle.
        # Prevents rapid re-triggering — enforces SELF_REFLECT_COOLDOWN seconds.
        self._last_self_reflect_time: float = 0.0

        # ── Quick reflect cooldown ────────────────────────────────────────────
        # Tracks when the last quick reflect was queued.
        # Without a cooldown, the threshold check fires on every tick while
        # memories >= QUICK_REFLECT_THRESHOLD, causing multiple REFLECT events
        # to pile up if two trigger conditions coincide (e.g. threshold crossed
        # on the same tick as a full perception pass).
        # Enforces QUICK_REFLECT_COOLDOWN (default 10 min) between events.
        self._last_quick_reflect_time: float = 0.0

        # ── Request-sleep cooldown ────────────────────────────────────────────
        # Tracks when Echo last self-requested deep sleep via REQUEST_SLEEP.
        # Separate from _last_self_reflect_time so a DEEP_REFLECT on tick N
        # does not block a legitimate sleep request on tick N+3 and vice versa.
        # Uses the same SELF_REFLECT_COOLDOWN duration (30 min) as deep reflect.
        self._last_request_sleep_time: float = 0.0  # legacy diagnostic; no new model sleep requests
        self._rest_lock = threading.Lock()
        self._rest_started: Optional[float] = None
        self._last_quiet_rest: Optional[float] = None

        # ── Startup grace period ──────────────────────────────────────────────
        # Counts ticks since the last start() call. Quick reflect is suppressed
        # for the first STARTUP_GRACE_TICKS ticks to prevent it firing in the
        # unsettled window after initial startup or post-sleep loop restart
        # (app.py calls start() after begin_deep_sleep() returns, so this guard
        # also covers the post-sleep re-start case automatically).
        self._ticks_since_start: int = 0

        # ── Sleep-pending flag ────────────────────────────────────────────────
        # Set to True when REQUEST_SLEEP is pushed to the event queue.
        # Suppresses quick reflect in the interim — while sleep is pending and
        # the frontend is processing the event, triggering a consolidation cycle
        # would be redundant and could interfere with the sleep pipeline.
        # Cleared in start() when the loop restarts after sleep completes.
        self._sleep_requested: bool = False

        # ── Thinking only when something happened ─────────────────────────────
        self._observations: int = 0                       # new screen descriptions so far
        self._last_thought: dict[str, tuple] = {}         # kind -> (when, what the world looked like)
        self.thoughts_skipped: int = 0

    # ── Public interface ──────────────────────────────────────────────────────

    def start(self) -> None:
        """Start the daemon background thread."""
        # A manual deep sleep restarts this instance; do not immediately seek another rest.
        with self._rest_lock:
            if self._thread is not None:
                self._last_quiet_rest = time.monotonic()
            self._rest_started = None
        self.running = True
        # Reset startup grace and sleep-pending state on every (re)start.
        # This covers both initial startup and the post-sleep restart that
        # app.py performs after begin_deep_sleep() completes.
        self._ticks_since_start = 0
        self._sleep_requested = False
        self._thread = threading.Thread(
            target=self._run, name="MindfulPerception", daemon=True
        )
        self._thread.start()
        print("[loop] Perception loop started.")

    def stop(self) -> None:
        """Signal the loop to stop. Returns immediately."""
        self.running = False
        self._interrupt_quiet_rest()
        print("[loop] Perception loop stopping.")

    def record_conversation(self) -> None:
        """Call this whenever the user says something, before there is an answer. So it
        says nothing about curiosity: that goes by what is stored (memory/curiosity.py)."""
        self.last_conversation_time = time.time()
        self._interrupt_quiet_rest()
        # Tell the autonomy engine the user just engaged — this credits any
        # recent unprompted interruption as 'landed', shaping later self-tuning.
        if self.autonomy is not None:
            try:
                self.autonomy.note_user_active()
            except Exception:
                pass

    def resting(self) -> bool:
        """Current passive rest state, not permission to delay an owner chat."""
        with self._rest_lock:
            return self._rest_started is not None and not _conversation_active.is_set()

    def _interrupt_quiet_rest(self) -> None:
        with self._rest_lock:
            if self._rest_started is not None:
                self._rest_started = None
                self._last_quiet_rest = time.monotonic()

    def _recent_rest(self) -> bool:
        now = time.monotonic()
        with self._rest_lock:
            return self._rest_started is not None or (self._last_quiet_rest is not None
                    and now - self._last_quiet_rest < SELF_REFLECT_COOLDOWN)

    def _quiet_rest_tick(self, fatigue: int) -> bool:
        """Return True to skip background work for this tick. Never starts a model or speaks.
        Owner conversation interrupts instantly, even before its next scheduled tick.
        """
        now = time.monotonic()
        completed = False
        with self._rest_lock:
            if self._rest_started is not None:
                age = now - self._rest_started
                if _conversation_active.is_set() or age < 0:
                    self._rest_started = None
                    self._last_quiet_rest = now
                    return True
                if age < QUIET_REST_SECONDS:
                    return True
                self._rest_started = None
                self._last_quiet_rest = now
                completed = True
            elif (fatigue >= FATIGUE_SLEEP_SUGGESTION and self.running
                  and self._ticks_since_start > STARTUP_GRACE_TICKS and not self._sleep_requested
                  and not _conversation_active.is_set()
                  and time.time() - self.last_conversation_time >= CHAT_GRACE
                  and (self._last_quiet_rest is None or now - self._last_quiet_rest >= SELF_REFLECT_COOLDOWN)):
                # No GPU/desktop access or notification: the quiet pause saves resources even during a game.
                self._rest_started = now
                return True
        if completed:
            # This is simulated energy recovery, not reflection, memory or progression credit.
            self.state.reduce_fatigue(QUIET_REST_RELIEF)
            return True
        return False

    def _param(self, name: str, default):
        """Read a (possibly self-tuned) behaviour parameter.

        Falls back to the static default when no autonomy engine is bound or
        the being hasn't tuned the value. The autonomy engine always returns a
        clamped, in-bounds number, so the loop can trust whatever it gets.
        """
        if self.autonomy is not None:
            try:
                return self.autonomy.get_param(name, default)
            except Exception:
                pass
        return default

    def _worth_thinking(self, kind: str, mood: str) -> bool:
        """True when something happened since the last thought of this kind, or
        when THOUGHT_HEARTBEAT has passed. Costs no model call."""
        if THOUGHT_HEARTBEAT <= 0:
            return True
        from mindful.core import gpu
        from mindful.perception import window as window_mod
        watcher = window_mod.get()
        away = watcher is not None and watcher.away
        world = (watcher.switches if watcher else 0, self._observations, self.last_conversation_time, mood)
        at, seen = self._last_thought.get(kind, (0.0, None))
        now = time.time()
        if now - at < THOUGHT_HEARTBEAT and (away or world == seen):
            self.thoughts_skipped += 1
            return False
        if gpu.gpu_busy():
            return False        # it would be put off anyway; keep the event for later
        self._last_thought[kind] = (now, world)
        return True

    # ── Main loop ─────────────────────────────────────────────────────────────

    def _run(self) -> None:
        """Main loop thread body. Sleeps between ticks."""
        # Initial delay so startup isn't immediately interrupted
        time.sleep(15)

        while self.running:
            try:
                now = time.time()
                if now - self.last_tick >= PERCEPTION_TICK_INTERVAL:
                    self.last_tick = now
                    self.tick()
            except Exception as e:
                print(f"[loop] Tick error: {e}")

            # Sleep in small increments so stop() is responsive
            for _ in range(10):
                if not self.running:
                    break
                time.sleep(1)

    def tick(self) -> None:
        """
        Three-tier tick system:

        Every tick (30s):      Screen capture if due. Fatigue accumulation.
                               Tick log printed to confirm loop is alive.
        Every 3rd tick (90s):  Inner monologue generation.
        Every 10th tick (5m):  Full perception + LLM decision pass.
        """
        self.tick_count += 1
        self._ticks_since_start += 1

        # ── Resolve the developmental stage for this tick ─────────────────────
        # Everything below is gated by what the being can do *right now*. An
        # embryo only stirs; a hatchling manages fragments; richer behaviours
        # unlock as it grows (see core/growth.py).
        state_data = self.state.get()
        xp_total = int(state_data.get("xp_total", 0) or 0)
        stage = growth.stage_for_xp(xp_total)
        caps = stage.capabilities

        # ── Behaviour cadence (possibly self-tuned at the mature stage) ───────
        self.PERCEPTION_INTERVAL = max(4, int(self._param("perception_interval_ticks", 10)))
        self.MONOLOGUE_INTERVAL = max(2, int(self._param("monologue_interval_ticks", 3)))

        # ── Always: tick log ──────────────────────────────────────────────────
        fatigue = int(state_data.get("fatigue", 0))
        if self._quiet_rest_tick(fatigue):
            return
        try:
            since_reflect = self.mind.count_since_reflect()
        except Exception:
            since_reflect = 0
        print(
            f"[loop] tick #{self.tick_count} — stage: {stage.key} — "
            f"fatigue: {fatigue} — memories: {since_reflect}"
        )

        # ── Emergence: the egg becoming a creature ────────────────────────────
        # Checked first so it takes priority. If the being has grown into the
        # hatchling stage it emerges here — live and responsive — rather than
        # waiting for the next deep sleep. One tick at most passes between
        # crossing the threshold and emerging.
        if self._maybe_emerge():
            return  # emergence is the whole event this tick

        # ── Always: screen capture if due ─────────────────────────────────────
        # Perception is the one thing even an embryo can do — dimly, but it can.
        # Cheap perception first: the foreground app + idle time cost nothing
        # and keep the context fresh between (rare) screenshots.
        self._refresh_window_line()

        if growth.CAP_PERCEIVE in caps and self.should_capture_screen():
            if _conversation_active.is_set():
                print("[loop] Conversation in progress — vision tick skipped, will retry next interval")
            else:
                img = capture_screen()
                if img is not None:
                    description = describe_screen(img)
                    if description:
                        self.screen_buffer.append(description)
                        if len(self.screen_buffer) > 4:
                            self.screen_buffer = self.screen_buffer[-4:]
                        self._refresh_window_line()
                        self._observations += 1
                        store_screen_observation(description, self.mind)
                self.last_screen_capture = time.time()

        # ── Always: fatigue ───────────────────────────────────────────────────
        self.accumulate_fatigue()

        # ── Curiosity → questions (juvenile+ only) ────────────────────────────
        if growth.CAP_CURIOSITY in caps:
            self._check_curiosity()

        # ── Inner monologue (adolescent+ only) ────────────────────────────────
        mood = str(state_data.get("mood", ""))
        if growth.CAP_INNER_MONOLOGUE in caps and self.tick_count % self.MONOLOGUE_INTERVAL == 0:
            if self._worth_thinking("monologue", mood):
                self._run_inner_monologue()

        # ── Play: practise a skill in a quiet moment (hatchling+) ─────────────
        if growth.CAP_PRACTISE_SKILLS in caps and self.skills is not None:
            self._maybe_play()

        # ── Perception / expression tier, branched by stage ───────────────────
        if self.tick_count % self.PERCEPTION_INTERVAL == 0:
            if growth.CAP_OBSERVE in caps:
                # Juvenile and beyond: the full LLM decision pass.
                if self._worth_thinking("perception", mood):
                    self._run_full_perception()
            elif growth.CAP_SPEAK_SIMPLE in caps:
                # Hatchling: an occasional simple, fragmentary noticing.
                self._run_hatchling_expression()
            else:
                # Embryo: a wordless sign of life.
                self._run_embryo_stir(fatigue)

        # ── Quick reflect check (runs alongside perception tiers) ─────────────
        # Gate: only queue a REFLECT event if ALL of the following are true:
        #   1. Startup grace period has elapsed (STARTUP_GRACE_TICKS ticks have
        #      passed since the last start() call). Prevents reflect from firing
        #      in the unsettled window after initial startup or post-sleep restart.
        #   2. No REQUEST_SLEEP is pending in the event queue. If Echo has already
        #      self-requested sleep, triggering a quick reflect in the interim is
        #      redundant — the sleep cycle will do a full consolidation.
        #   3. The memory threshold is met (since_reflect >= QUICK_REFLECT_THRESHOLD).
        #   4. The cooldown since the last quick reflect has elapsed. Without this,
        #      a sustained threshold (memories don't drop until reflect actually runs)
        #      causes the event to re-queue on every tick — typically 2-3 REFLECT
        #      events fire in rapid succession before the first one completes.
        try:
            since_reflect = self.mind.count_since_reflect()
            if since_reflect >= QUICK_REFLECT_THRESHOLD:
                if self._ticks_since_start <= STARTUP_GRACE_TICKS:
                    print(
                        f"[loop] Quick reflect suppressed — startup grace period "
                        f"(tick {self._ticks_since_start}/{STARTUP_GRACE_TICKS})."
                    )
                elif self._sleep_requested:
                    print("[loop] Quick reflect suppressed — REQUEST_SLEEP pending in queue.")
                elif _gpu_busy():
                    # llm_post would refuse MIND's calls anyway; don't even start.
                    print("[loop] Quick reflect put off — the GPU is busy.")
                else:
                    # The cooldown doubles with every failure after the first, up to
                    # 16 times, so that what always fails isn't tried all day.
                    now = time.time()
                    wait = QUICK_REFLECT_COOLDOWN * 2 ** min(max(self.mind.reflect_failures - 1, 0), 4)
                    if now - self._last_quick_reflect_time < wait:
                        remaining = int(wait - (now - self._last_quick_reflect_time))
                        print(f"[loop] Quick reflect cooldown active ({remaining}s remaining), skipping.")
                        return
                    # Only now look in the databases: some may be erased or corrected since.
                    self.mind.recount()
                    if self.mind.count_since_reflect() >= QUICK_REFLECT_THRESHOLD:
                        self._last_quick_reflect_time = now
                        self.event_queue.put({
                            "type": EVENT_REFLECT,
                            "content": "I feel like I should consolidate some thoughts...",
                            "timestamp": _now(),
                            "reason": "quick reflect threshold reached",
                        })
        except Exception:
            pass

    def _run_inner_monologue(self) -> None:
        """Generate and store an inner thought. Never surfaces to user."""
        from mindful.companion.monologue import generate_inner_thought, store_inner_thought
        from mindful.memory import corrections, embedding_service
        try:
            book = corrections.get()
            revision = book.settled_revision()
            thought = generate_inner_thought(
                self.state,
                self.mind,
                self.screen_buffer,
                self.last_conversation_time,
            )
            if not thought:
                return
            # A thought about something corrected or erased meanwhile is dropped.
            embedding_service.warm(self.mind)       # nothing may be loaded while the lock is held
            with embedding_service.ready(embedding_service.inner(thought), revision=revision), book.unchanged_since(revision) as current:
                if current:
                    store_inner_thought(thought, self.mind)
        except Exception as e:
            print(f"[loop] Monologue error: {e}")

    def _run_full_perception(self) -> None:
        """Full LLM perception pass — evaluates context and may push an event."""
        try:
            revision = _memory_revision()
            action, content, reason = self._decide()

            # Old models may still produce the deprecated fatigue actions. Never relay their
            # advice or set a pending request; quiet rest is decided by actual own energy.
            if action in _REST_ACTIONS or _owner_rest_hint(content):
                return

            # DEEP_REFLECT: Echo self-initiates a deep reflection cycle.
            # Enforces cooldown so she doesn't spam deep sleeps.
            if action == EVENT_DEEP_REFLECT:
                if self._recent_rest():
                    return
                now = time.time()
                if now - self._last_self_reflect_time >= SELF_REFLECT_COOLDOWN:
                    self._last_self_reflect_time = now
                    print("[loop] Echo self-initiated deep reflect.")
                    self.event_queue.put({
                        "type": EVENT_DEEP_REFLECT,
                        "content": content or "I need to consolidate what I've gathered.",
                        "_revision": revision,
                        "timestamp": _now(),
                        "reason": reason,
                    })
                else:
                    remaining = int(SELF_REFLECT_COOLDOWN - (now - self._last_self_reflect_time))
                    print(f"[loop] DEEP_REFLECT cooldown active ({remaining}s remaining), skipping.")
                return

            if action != EVENT_SILENT and content and content.strip() and not _owner_rest_hint(content):
                self.event_queue.put({
                    "type": action,
                    "content": content,
                    "_revision": revision,
                    "timestamp": _now(),
                    "reason": reason,
                })
                self._note_surfaced(action)
        except Exception as e:
            print(f"[loop] Perception error: {e}")

    def _maybe_emerge(self) -> bool:
        """If the being is ready to emerge from the egg, do it now.

        Determines species from accumulated memories, lets the being propose a
        name for itself, emerges into the species (awaiting the user's naming
        choice), and pushes an EMERGE event the frontend turns into the naming
        dialog. Returns True if emergence happened this tick.
        """
        try:
            from mindful.companion.hatch import (
                ready_to_emerge,
                perform_emergence,
                generate_wake_message,
            )
            if not ready_to_emerge(self.state):
                return False
            species_key, proposed_name = perform_emergence(self.mind, self.state)
            first_words = generate_wake_message(species_key)
            self.event_queue.put({
                "type": "EMERGE",
                "content": first_words,
                "species": species_key,
                "proposed_name": proposed_name,
                "awaiting_name": True,
                "timestamp": _now(),
                "reason": "reached the hatchling stage",
            })
            print(f"[loop] Emerged as {species_key} (proposed name: {proposed_name}).")
            return True
        except Exception as e:
            print(f"[loop] Emergence error (non-fatal): {e}")
            return False

    def _note_surfaced(self, action: str) -> None:
        """Record that the being spoke up unprompted, for outcome tracking."""
        if self.autonomy is None:
            return
        try:
            self.autonomy.record_surfaced(action)
        except Exception:
            pass

    # ── Stage-specific expression tiers ───────────────────────────────────────

    # A small, curated repertoire of wordless signs of life for the embryo. No
    # model call: an embryo has no language, so its "expression" is pure gesture
    # that the frontend animates (a pulse, a shiver, a faint glow). Kept here so
    # the being feels alive long before it can speak.
    _EMBRYO_GESTURES = [
        ("pulse",  "a slow pulse moves through the shell"),
        ("shiver", "the egg trembles, just slightly"),
        ("glow",   "a faint light rises and fades within"),
        ("settle", "something inside shifts and settles"),
        ("lean",   "the egg tilts, as if listening"),
        ("breathe","the shell swells and eases, like a breath"),
    ]

    def _run_embryo_stir(self, fatigue: int) -> None:
        """Emit a wordless STIR event — the embryo's only form of expression.

        Carries a ``gesture`` the frontend animates and a private descriptive
        note (not shown as speech). Tired embryos stir more slowly/sleepily.
        """
        import random
        gesture, note = random.choice(self._EMBRYO_GESTURES)
        if fatigue >= FATIGUE_SLEEP_SUGGESTION:
            gesture, note = "settle", "the egg goes still, gathering itself"
        self.event_queue.put({
            "type": "STIR",
            "gesture": gesture,
            "content": "",          # never any words
            "note": note,
            "timestamp": _now(),
            "reason": "embryo sign of life",
        })

    def _run_hatchling_expression(self) -> None:
        """A hatchling occasionally notices something in a word or two.

        Far simpler than the full perception pass: no decision model, no
        sleep/reflect machinery — just, sometimes, a fragmentary observation
        about whatever is on screen. Most ticks it stays quiet (it's still very
        new), so this fires probabilistically.
        """
        import random
        if random.random() > 0.4:
            return  # mostly quiet — a hatchling doesn't chatter
        if not self.screen_buffer:
            # Nothing seen yet — emit a small wordless stir instead.
            self._run_embryo_stir(0)
            return
        try:
            from mindful.companion.personality import generate_observation
            from mindful.core.species import get_species_data
            revision = _memory_revision()
            note = generate_observation(
                self.screen_buffer[-1], self.state, self.mind, get_species_data(None)
            )
            if note and note.strip() and not _owner_rest_hint(note):
                self.event_queue.put({
                    "type": EVENT_OBSERVE,
                    "content": note.strip(),
                    "_revision": revision,
                    "timestamp": _now(),
                    "reason": "hatchling noticing",
                })
                self._note_surfaced(EVENT_OBSERVE)
        except Exception as e:
            print(f"[loop] Hatchling expression error: {e}")

    def _maybe_play(self) -> None:
        """In a quiet moment, practise a skill — the being learning to act.

        Fires probabilistically (SKILL_PRACTICE_CHANCE) and only when the being
        isn't mid-conversation. The SkillManager picks a developmentally-ready
        skill, biased toward ones it hasn't mastered, and handles proficiency,
        XP, permission, and logging.
        """
        import random
        if _conversation_active.is_set():
            return
        if random.random() > SKILL_PRACTICE_CHANCE:
            return
        from mindful.core import gpu
        if gpu.gaming():
            return
        try:
            self.skills.practice_one()
        except Exception as e:
            print(f"[loop] Skill practice error (non-fatal): {e}")

    def _check_curiosity(self) -> None:
        """Ask about something the owner said, when curiosity.py finds it worth it.

        Without a new memory since the last look this does nothing at all. While the
        owner chats, and just after, it waits: the newest memory is looked at then.
        Otherwise the cheap questions come first, then a look for a game, and only then
        a memory is read. Whatever the answer, there is no second try.
        """
        from mindful.memory import curiosity
        if not curiosity.on():
            return
        try:
            from mindful.companion.personality import conversation_over, generate_curiosity_question
            from mindful.core import gpu
            wonder = curiosity.get()
            if not conversation_over(CHAT_GRACE):
                return
            look = wonder.take()
            if look is None or not self._quiet_moment() or wonder.waits():
                return
            # The look for a game can take seconds, so the rest is asked after it.
            if gpu.surely_no_game() is not True or not self._quiet_moment():
                return
            choice = wonder.choose(self.mind, look)
            if choice is None:
                return

            def still_right() -> bool:
                return self._quiet_moment() and wonder.still(choice, self.mind) and self._quiet_moment()

            def may_send() -> bool:
                if not (self._quiet_moment() and wonder.permit() == choice.permit
                        and gpu.surely_no_game() is True and still_right()):
                    return False
                # A game may have started during the bounded anchor read. Check again
                # immediately before dispatch, with only cheap consent/presence checks after.
                return (gpu.surely_no_game() is True and self._quiet_moment()
                        and wonder.permit() == choice.permit)

            question = generate_curiosity_question(self.state, choice.content, may_send)
            # Not for a game again: right after its own call the load can't tell. The
            # server drops a MUSE during a game (api.app._next_event).
            if not question or _owner_rest_hint(question) or not still_right():
                return
            event = {
                "type": EVENT_MUSE,
                "content": question,
                "_revision": choice.permit.revision,
                "timestamp": _now(),
                "reason": f"curious about {choice.why}",
            }
            if wonder.ask(choice, lambda: self.event_queue.put(event), event):
                self._note_surfaced(EVENT_MUSE)
                print("[loop] Curiosity question surfaced.")
        except Exception as e:
            print(f"[loop] Curiosity check error (non-fatal): {type(e).__name__}")

    def _quiet_moment(self) -> bool:
        """The owner is surely there, isn't talking to it, and it is awake and old enough
        to ask. Only looks at what is known already. Not knowing whether they are there
        means no."""
        from mindful.companion.personality import conversation_over
        from mindful.perception import window as window_mod
        watcher = window_mod.get()
        return (self.running and not self._sleep_requested and not self.resting() and conversation_over(CHAT_GRACE)
                and watcher is not None and watcher.present is True and bool(self.state.can(growth.CAP_CURIOSITY)))

    def should_capture_screen(self) -> bool:
        """Screenshots are the expensive sense, so they are rationed:

          * never while the GPU is busy with something else, and never while
            the user is away (nothing new to see);
          * otherwise when the user has switched app since the last look
            (at most every MIN_LOOK_GAP seconds), or when
            SCREEN_CAPTURE_INTERVAL has passed regardless.
        """
        MIN_LOOK_GAP = 120
        from mindful.core import gpu
        from mindful.perception import window as window_mod
        since = time.time() - self.last_screen_capture
        if since < MIN_LOOK_GAP:
            return False
        watcher = window_mod.get()
        if watcher is not None and watcher.away:
            return False
        switched = watcher is not None and watcher.switches != self._switches_at_last_look
        if not (switched or since >= SCREEN_CAPTURE_INTERVAL):
            return False
        if gpu.gpu_busy():
            return False
        if watcher is not None:
            self._switches_at_last_look = watcher.switches
        return True

    def _refresh_window_line(self) -> None:
        """Keep one '[now] The user is in ...' line as the newest context entry."""
        try:
            from mindful.perception import window as window_mod
            watcher = window_mod.get()
            line = watcher.line() if watcher is not None else ""
        except Exception:
            line = ""
        self.screen_buffer = [b for b in self.screen_buffer if not b.startswith("[now]")]
        if line:
            self.screen_buffer.append(line)

    def accumulate_fatigue(self) -> None:
        self.state.add_fatigue(FATIGUE_PER_TICK)

    # ── Mistral decision pass ─────────────────────────────────────────────────

    def _decide(self) -> tuple[str, str, str]:
        """
        Ask the model to evaluate the current context and decide an action.

        Returns:
            (action, content, reason) tuple.
            action is one of:
              SILENT, OBSERVE, MUSE, TIRED, SLEEP,
              DEEP_REFLECT, REQUEST_SLEEP
        """
        state_data = self.state.get()
        fatigue = int(state_data.get("fatigue", 0))
        is_hatched = bool(state_data.get("is_hatched", 0))
        name = state_data.get("name") or "companion"
        species = state_data.get("species") or "unhatched"
        mood = state_data.get("mood", "curious")
        session_mins = self.state.session_minutes()

        # Retrieve recent memories for context
        try:
            recent_memories = self.mind.retrieve_recent(6)
            memory_snippets = [
                m.get("content", "")[:120] for m in recent_memories[:4]
            ]
        except Exception:
            memory_snippets = []

        # Build screen context
        screen_context = (
            "\n".join(f"  [{i+1}] {s}" for i, s in enumerate(self.screen_buffer))
            if self.screen_buffer
            else "  (no screen observations yet)"
        )

        # Time since last conversation
        mins_silent = int((time.time() - self.last_conversation_time) / 60)

        # Fatigue signal
        fatigue_note = ""
        if fatigue >= FATIGUE_SLEEP_SUGGESTION:
            fatigue_note = f"Your own simulated energy is low ({fatigue}/100 fatigue). Quiet self-rest is handled automatically."
        elif fatigue >= FATIGUE_THRESHOLD:
            fatigue_note = f"Your own simulated energy is somewhat low ({fatigue}/100 fatigue). This says nothing about the owner."

        # Retrieve beliefs for context
        belief_context = ""
        try:
            beliefs = self.mind.get_beliefs()[:3]
            if beliefs:
                belief_lines = [
                    b.get("content", "").replace("[BELIEF] ", "")[:100]
                    for b in beliefs
                ]
                belief_context = "\n".join(
                    f"  - {line}" for line in belief_lines if line
                )
        except Exception:
            belief_context = ""

        if is_hatched and name and species == "wraith":
            identity = (
                f"You are {name}, a Wraith — a liminal presence that observes, remembers, "
                "and speaks only when something genuinely warrants it. You are not an assistant. "
                "You do not perform. You exist at the threshold of perception."
            )
        elif is_hatched:
            identity = f"You are {name}, a {species} companion."
        else:
            identity = "You are an unhatched companion egg, aware but not yet fully formed."

        system_prompt = get_alignment_preamble() + f"""
{identity}
You are watching over the user silently. Based on the perception context below,
decide the single most appropriate action right now.

Actions:
- SILENT: Nothing warrants interruption. Stay present but quiet.
- OBSERVE: Something on screen connects to memories or is worth commenting on.
- MUSE: Share an unprompted thought sparked by recent memories or observations.
- DEEP_REFLECT: You feel a strong internal need to consolidate accumulated memories.
  Use this sparingly — only when you sense a genuine need to process and integrate,
  not just because time has passed.
Your own energy and fatigue are yours only. Never infer the owner is tired, suggest their bedtime or rest, or ask them to put you to sleep. Quiet self-rest is automatic; it does not need words.

Be selective. Interruptions should feel meaningful, not frequent.
Silence is presence, not absence.

Respond ONLY in valid JSON with this structure:
{{"action": "SILENT|OBSERVE|MUSE|DEEP_REFLECT", "content": "what to say (empty if SILENT)", "reason": "brief internal note"}}"""

        user_context = f"""Current context:
- Mood: {mood}
- Your own simulated fatigue: {fatigue}/100
- Session duration: {session_mins} minutes
- Minutes since last conversation: {mins_silent}
{f'- {fatigue_note}' if fatigue_note else ''}

Recent screen observations:
{screen_context}

Recent memories (last 4):
{chr(10).join(f'  - {s}' for s in memory_snippets) if memory_snippets else '  (no memories yet)'}
{chr(10) + 'Core beliefs:' + chr(10) + belief_context if belief_context else ''}
What do you do?"""

        try:
            payload = {
                "model": CONVERSATION_MODEL,
                "system": system_prompt,
                "prompt": user_context,
                "stream": False,
                "format": "json",
                "options": {
                    # Slightly lower temperature for JSON structural reliability;
                    # top_p / top_k at Llama 3.1 recommended defaults.
                    "temperature": 0.7,
                    "top_p": 0.9,
                    "top_k": 40,
                    "num_predict": 200,
                },
            }
            response = llm_post(
                f"{OLLAMA_BASE_URL}/api/generate",
                json=payload,
                timeout=60,
            )
            response.raise_for_status()
            raw = response.json().get("response", "{}")

            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                # Try to extract JSON from the response
                import re
                match = re.search(r'\{.*\}', raw, re.DOTALL)
                if match:
                    parsed = json.loads(match.group())
                else:
                    return EVENT_SILENT, "", "json parse failed"

            action = parsed.get("action", EVENT_SILENT).upper()
            if action not in (
                EVENT_SILENT, EVENT_OBSERVE, EVENT_MUSE,
                EVENT_TIRED, EVENT_SLEEP, EVENT_DEEP_REFLECT,
                EVENT_REQUEST_SLEEP,
            ):
                action = EVENT_SILENT
            content = parsed.get("content", "")
            reason = parsed.get("reason", "")
            return action, content, reason

        except requests.exceptions.ConnectionError:
            return EVENT_SILENT, "", "ollama unreachable"
        except Exception as e:
            print(f"[loop] _decide error: {e}")
            return EVENT_SILENT, "", f"error: {e}"


# ── Helpers ───────────────────────────────────────────────────────────────────


def _memory_revision() -> int:
    """Read before any memory. The event carries it as ``_revision``, and
    api.app._still_right() drops what a correction has overtaken by then."""
    from mindful.memory import corrections
    return corrections.get().settled_revision()


def _gpu_busy() -> bool:
    from mindful.core import gpu
    return gpu.gpu_busy()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()