"""
app.py — FastAPI application for Mindful's local API layer.

Endpoints:
  POST /api/chat              Chat with the companion (blocking)
  POST /api/chat/stream       Chat with the companion (streaming SSE)
  GET  /api/state             Current companion state
  GET  /api/status            Session status
  POST /api/reflect/quick     Trigger quick reflect
  POST /api/reflect/sleep     Trigger deep sleep
  GET  /api/events            SSE stream of companion-initiated events
  POST /api/screen/peek       Immediate screen capture + observation
  POST /api/memory/feed       Feed a text document into MIND memory + award XP

The SSE /api/events endpoint is how the frontend receives companion-initiated
messages — unprompted observations, fatigue cues, sleep suggestions.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional, TYPE_CHECKING

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

# Resolve the frontend directory once — used by the "/" handler and the
# /static mount below. Mindful ships its UI as plain static files next to
# the Python package, so the path is relative to this module.
_FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"

if TYPE_CHECKING:
    pass

# These are injected by the entry point (app.py) before the FastAPI app starts
_state = None
_mind_bridge = None
_perception_loop = None
_event_queue: Optional[queue.Queue] = None
_mouse_tracker = None
_microphone = None
_window = None  # pywebview Window, used for runtime resize/move
_self_model = None
_autonomy = None
_skill_manager = None
_is_sleeping: bool = False
_sleep_lock = threading.Lock()


def inject_dependencies(
    state,
    mind_bridge,
    perception_loop,
    event_queue,
    *,
    mouse_tracker=None,
    microphone=None,
    window=None,
    self_model=None,
    autonomy=None,
    skill_manager=None,
):
    """Called by the entry point to inject runtime dependencies.

    The ``mouse_tracker``, ``microphone``, ``window``, and growth subsystems
    (``self_model``, ``autonomy``, ``skill_manager``) are optional — headless
    environments or API-only runs may not have them, and the relevant endpoints
    degrade to 503s rather than crashing at import time.
    """
    global _state, _mind_bridge, _perception_loop, _event_queue
    global _mouse_tracker, _microphone, _window
    global _self_model, _autonomy, _skill_manager
    _state = state
    _mind_bridge = mind_bridge
    _perception_loop = perception_loop
    _event_queue = event_queue
    _mouse_tracker = mouse_tracker
    _microphone = microphone
    _window = window
    _self_model = self_model
    _autonomy = autonomy
    _skill_manager = skill_manager


def set_window(window) -> None:
    """Attach (or replace) the pywebview window handle after startup.

    The entry point can't pass the window to ``inject_dependencies``
    because the FastAPI server has to be running before pywebview
    creates the window (the window loads the API's ``/`` route). Call
    this once ``webview.create_window`` returns.
    """
    global _window
    _window = window


# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(title="Mindful API", version="1.0.0")


class LocalOnly:
    """Refuse every request that does not come from Mindful's own window.

    The API can read memories, open the microphone and grant permissions, and
    a web page in the user's browser can reach localhost. So the Host must be
    this computer (which stops DNS rebinding), and a request that names an
    Origin must name this server.
    """

    _HOSTS = {"localhost", "127.0.0.1"}

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            host = headers.get("host", "")
            origin = headers.get("origin")
            foreign = origin is not None and origin != f"http://{host}"
            cross = headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none")
            if host.rsplit(":", 1)[0] not in self._HOSTS or foreign or cross:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await send({"type": "http.response.start", "status": 403, "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"Mindful only answers its own window."})
                return
        await self.app(scope, receive, send)


app.add_middleware(LocalOnly)


# ── Static assets ─────────────────────────────────────────────────────────────
# The frontend references sprite code at /static/sprites/*.js. Mount the
# whole frontend folder so any future CSS, images, or JS modules can be
# served without another mount. We mount only if the directory actually
# exists, so `from mindful.api.app import app` still works in test
# environments that don't ship the frontend.
if _FRONTEND_DIR.is_dir():
    app.mount(
        "/static",
        StaticFiles(directory=str(_FRONTEND_DIR)),
        name="static",
    )


# ── Pydantic models ───────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    response: str
    mood: str


class RenameRequest(BaseModel):
    name: str


class XpAwardRequest(BaseModel):
    """Body for POST /api/xp/add.

    ``points`` is the raw XP to grant. ``reason`` is an optional tag
    used purely for the server-side log and the SSE event payload.
    """
    points: int
    reason: Optional[str] = None


class SpritePositionRequest(BaseModel):
    """Body for POST /api/sprite/position.

    The frontend reports the sprite's live X (in viewport pixels) and
    facing direction every ~2s so the backend can persist a soft
    position hint across restarts and feed perception-log features.
    """
    x: float
    facing: Optional[str] = None
    screen_w: Optional[int] = None


class WindowResizeRequest(BaseModel):
    """Body for POST /api/window/resize.

    Callers may either pass ``mode`` (a named preset — "pet" or
    "expanded") OR explicit ``width`` + ``height``. Named presets are
    preferred from the frontend so the authoritative dimensions live in
    Python and both sides can't drift.
    """
    mode: Optional[str] = None         # "pet" | "expanded"
    width: Optional[int] = None
    height: Optional[int] = None
    recenter: bool = True              # keep the window bottom-centred


class WindowMoveRequest(BaseModel):
    """Body for POST /api/window/move. Absolute screen pixel coordinates."""
    x: int
    y: int


# ── Routes ────────────────────────────────────────────────────────────────────


@app.get("/")
async def root():
    """Serve the frontend HTML (the overlay shell).

    The window is intentionally small (pet-sized) when collapsed, so we
    don't need any colour-key transparency trick — any background colour
    WebView2 paints is just behind the sprite, not across the whole
    desktop. When the chat panel opens, the frontend calls
    ``/api/window/resize`` to grow the OS window.
    """
    index_path = _FRONTEND_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return JSONResponse({"status": "Mindful API running"})


@app.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    """
    Send a message to the companion and receive a response.

    The response may take 10-15 seconds (quality over speed).
    Also awards per-conversation XP (memory XP is granted separately
    via ``state.increment_memory_count`` inside the personality layer).
    """
    if _state is None or _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Companion not initialised")

    from mindful.companion.personality import NoReply, generate_response
    from mindful.core.species import get_species_data
    from mindful.core.config import XP_PER_CONVERSATION

    # Get recent screen observations from perception loop buffer
    screen_buffer = []
    if _perception_loop is not None:
        screen_buffer = list(_perception_loop.screen_buffer)
        _perception_loop.record_conversation()

    state_data = _state.get()
    species_key = state_data.get("species") or "fennec"
    species_data = get_species_data(species_key if state_data.get("is_hatched") else None)

    # Generate response (blocking — run in thread pool)
    loop = asyncio.get_event_loop()
    response_text = await loop.run_in_executor(
        None,
        generate_response,
        request.message,
        _state,
        _mind_bridge,
        screen_buffer,
        species_data,
    )

    # Grant conversation XP. This runs regardless of whether the
    # personality layer chose to write a memory — the exchange itself
    # is valuable. LEVEL_UP events are emitted automatically by add_xp.
    # Without an answer there was no exchange, as in the streaming endpoint.
    if not isinstance(response_text, NoReply):
        try:
            _state.add_xp(XP_PER_CONVERSATION, reason="conversation")
            _note_chat()
        except Exception as e:
            print(f"[api] conversation XP grant error: {e}")

    return ChatResponse(
        response=str(response_text),
        mood=_state.mood,
    )


@app.post("/api/chat/stream")
async def chat_stream(request: ChatRequest):
    """
    Stream a chat response as Server-Sent Events.

    Tokens arrive as they are generated so the UI can display them immediately
    instead of waiting for the full response (typically 10-15s on a cold start).

    Event shapes (each line: ``data: <json>``):
      {"t": "..."}              token chunk — append to the chat bubble
      {"retry": true}           quality check failed; clear bubble, wait for done
      {"done": true,            generation committed; replace bubble with this text
       "text": "...",
       "mood": "..."}
      {"error": "..."}          hard failure (Ollama unreachable, etc.)
    """
    if _state is None or _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Companion not initialised")

    from mindful.companion.personality import generate_response_stream
    from mindful.core.species import get_species_data
    from mindful.core.config import XP_PER_CONVERSATION

    screen_buffer = []
    if _perception_loop is not None:
        screen_buffer = list(_perception_loop.screen_buffer)
        _perception_loop.record_conversation()

    state_data = _state.get()
    species_key = state_data.get("species") or "fennec"
    species_data = get_species_data(species_key if state_data.get("is_hatched") else None)

    async def _stream_generator():
        """Run the blocking generator in a thread pool, yield SSE lines."""
        loop = asyncio.get_event_loop()
        gen_queue: asyncio.Queue = asyncio.Queue()
        done_event = asyncio.Event()

        def _run_in_thread():
            try:
                for chunk in generate_response_stream(
                    request.message, _state, _mind_bridge, screen_buffer, species_data
                ):
                    loop.call_soon_threadsafe(gen_queue.put_nowait, chunk)
            finally:
                loop.call_soon_threadsafe(done_event.set)

        threading.Thread(target=_run_in_thread, daemon=True).start()

        xp_granted = False
        while not (done_event.is_set() and gen_queue.empty()):
            try:
                chunk = await asyncio.wait_for(gen_queue.get(), timeout=0.1)
                yield chunk
                # Grant conversation XP once we know generation succeeded (on done event)
                if not xp_granted and '"done"' in chunk and '"done": true' in chunk:
                    xp_granted = True
                    try:
                        _state.add_xp(XP_PER_CONVERSATION, reason="conversation")
                        _note_chat()
                    except Exception as e:
                        print(f"[api] conversation XP grant error: {e}")
            except asyncio.TimeoutError:
                continue

    return StreamingResponse(
        _stream_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/state")
async def get_state():
    """Return current companion state."""
    if _state is None:
        raise HTTPException(status_code=503, detail="State not initialised")
    state_data = _state.get()
    try:
        growth = _state.growth_snapshot()
    except Exception:
        growth = {}
    return JSONResponse({
        "species": state_data.get("species"),
        "name": state_data.get("name"),
        "fatigue": int(state_data.get("fatigue", 0)),
        "mood": state_data.get("mood", "curious"),
        "resting": bool(_perception_loop is not None and _perception_loop.resting()),
        "is_hatched": bool(state_data.get("is_hatched", 0)),
        "session_count": int(state_data.get("session_count", 0)),
        "hatch_date": state_data.get("hatch_date"),
        # Growth / stage info for the UI.
        "stage": growth.get("stage"),
        "stage_label": growth.get("stage_label"),
        "stage_index": growth.get("stage_index"),
        "is_egg": growth.get("is_egg"),
        "awaiting_name": bool(state_data.get("awaiting_name", 0)),
        "proposed_name": state_data.get("proposed_name"),
        "named_by": state_data.get("named_by"),
    })


@app.get("/api/status")
async def get_status():
    """Return session status."""
    if _state is None or _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")

    memory_count = 0
    try:
        memory_count = _mind_bridge.count_memories()
    except Exception:
        pass

    return JSONResponse({
        "awake": not _is_sleeping,
        "session_minutes": _state.session_minutes(),
        "memory_count": memory_count,
        "fatigue": _state.fatigue,
        "sleeping": _is_sleeping,
    })


@app.post("/api/reflect/quick")
async def trigger_quick_reflect():
    """Trigger a quick memory reflect."""
    if _state is None or _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")

    from mindful.companion.reflect import quick_reflect

    loop = asyncio.get_event_loop()
    summary = await loop.run_in_executor(
        None, quick_reflect, _mind_bridge, _state
    )

    return JSONResponse({"summary": summary})


@app.post("/api/reflect/sleep")
async def trigger_deep_sleep():
    """
    Trigger a deep sleep and full reflection.

    Long-running operation. Returns wake message when complete.
    """
    global _is_sleeping

    if _state is None or _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")

    with _sleep_lock:
        if _is_sleeping:
            return JSONResponse({"wake_message": "Already sleeping."})
        _is_sleeping = True

    # Pause perception loop
    if _perception_loop is not None:
        _perception_loop.stop()

    from mindful.companion.reflect import begin_deep_sleep
    from mindful.core.config import (
        XP_PER_BELIEF,
        XP_PER_CONTRADICTION,
        XP_PER_DEEP_REFLECT,
        XP_PER_PATTERN,
    )

    # Snapshot the knowledge totals before sleep so we can grant XP for
    # anything the reflect pipeline consolidates. Deep sleep is where
    # real understanding happens — beliefs crystallise, patterns emerge,
    # contradictions get resolved. Each of those deserves its own award.
    def _safe_len(fn):
        try:
            return len(fn() or [])
        except Exception:
            return 0

    beliefs_before        = _safe_len(_mind_bridge.get_beliefs)
    patterns_before       = _safe_len(_mind_bridge.get_patterns)
    contradictions_before = _safe_len(_mind_bridge.get_contradictions)

    try:
        loop = asyncio.get_event_loop()
        wake_message = await loop.run_in_executor(
            None,
            begin_deep_sleep,
            _mind_bridge, _state, _event_queue,
            _self_model, _autonomy, _skill_manager,
        )
    finally:
        with _sleep_lock:
            _is_sleeping = False
        # Restart perception loop
        if _perception_loop is not None:
            _perception_loop.start()

    # Award XP for the reflect itself, plus deltas for anything that
    # crystallised. These are granted *after* the loop restart so the
    # frontend sees LEVEL_UP events cleanly outside the sleep window.
    try:
        gained = {
            "deep_reflect": XP_PER_DEEP_REFLECT if _mind_bridge.last_reflect_complete else 0,
            "belief":        max(0, _safe_len(_mind_bridge.get_beliefs)        - beliefs_before)        * XP_PER_BELIEF,
            "pattern":       max(0, _safe_len(_mind_bridge.get_patterns)       - patterns_before)       * XP_PER_PATTERN,
            "contradiction": max(0, _safe_len(_mind_bridge.get_contradictions) - contradictions_before) * XP_PER_CONTRADICTION,
        }
        for reason, points in gained.items():
            if points > 0:
                _state.add_xp(points, reason=reason)
    except Exception as e:
        print(f"[api] deep-reflect XP grant error: {e}")

    return JSONResponse({"wake_message": wake_message, "reflection_complete": bool(_mind_bridge.last_reflect_complete)})


def _still_right(event: dict) -> Optional[dict]:
    """What may be shown of a queued event. Words based on memories from before a
    correction are dropped; a request to sleep or reflect goes on without them.
    Doesn't wait for a running change: this runs on the server's event loop."""
    from mindful.memory import corrections
    event = dict(event)
    revision = event.pop("_revision", None)
    if revision is None or revision == corrections.get().revision:
        return event
    if event.get("type") in ("REQUEST_SLEEP", "DEEP_REFLECT"):
        return {**event, "content": "", "reason": ""}
    return None


def _rateable(event: dict) -> dict:
    """The event as the window gets it, right before it is sent. Only a curiosity question
    has a handle (memory/curiosity.py), and it works from here on."""
    from mindful.memory import curiosity
    event = dict(event)
    handle = event.pop("_feedback", None)
    if handle is not None and event.get("type") == "MUSE" and curiosity.offer(handle):
        event["feedback"] = handle
    return event


# While a game is on, these are dropped: afterwards they would be out of date.
_NOT_OVER_A_GAME = frozenset({"OBSERVE", "MUSE", "TIRED", "SLEEP", "STIR", "SKILL_PRACTICE"})
# These wait until it is over. They start a reflection, or are about something
# that lasts. Dropping REQUEST_SLEEP would also leave the loop waiting for it.
# Everything else goes on: what the owner says into the microphone, for example.
_AFTER_A_GAME = frozenset({"REFLECT", "DEEP_REFLECT", "REQUEST_SLEEP", "EMERGE", "HATCH", "STAGE_UP", "CHAPTER"})


def _depends_on_game(event: dict) -> bool:
    return event.get("type") in _NOT_OVER_A_GAME or event.get("type") in _AFTER_A_GAME


def _next_event(events: queue.Queue, gaming: Optional[bool]) -> Optional[dict]:
    """The next event that may be shown now, taken from the queue. gaming None
    means that nobody looked: what depends on it then stays where it is."""
    with events.mutex:
        if gaming:
            events.queue = type(events.queue)(e for e in events.queue if e.get("type") not in _NOT_OVER_A_GAME)
        for i, event in enumerate(events.queue):
            if gaming is False or not _depends_on_game(event):
                del events.queue[i]
                return event
    return None


async def _take_event(events: queue.Queue) -> Optional[dict]:
    """Looks for a game only when it matters, and not on the event loop: asking
    the graphics card can take seconds. Nothing is taken from the queue before
    that, so an event can't get lost when the window disconnects meanwhile."""
    from mindful.core import gpu
    with events.mutex:
        matters = any(_depends_on_game(e) for e in events.queue)
    return _next_event(events, await asyncio.to_thread(gpu.gaming) if matters else None)


@app.get("/api/events")
async def sse_events():
    """
    SSE endpoint for companion-initiated events.

    The frontend connects here and receives events pushed by the
    perception loop: observations, thoughts, fatigue cues, sleep suggestions.
    """
    async def event_generator():
        # Send initial connection confirmation
        yield "data: " + json.dumps({"type": "CONNECTED", "content": ""}) + "\n\n"

        while True:
            try:
                event = await _take_event(_event_queue) if _event_queue else None
                event = _still_right(event) if event else None
                if event:
                    yield "data: " + json.dumps(_rateable(event)) + "\n\n"

                # Heartbeat every 15 seconds to keep connection alive
                yield ": heartbeat\n\n"
                await asyncio.sleep(2)

            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"[sse] Error: {e}")
                await asyncio.sleep(5)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.post("/api/companion/rename")
async def companion_rename(request: RenameRequest):
    """
    Rename the companion.

    Persists the new name to the state database immediately.
    """
    if _state is None:
        raise HTTPException(status_code=503, detail="State not initialised")

    name = request.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name cannot be empty")
    if len(name) > 64:
        raise HTTPException(status_code=400, detail="Name too long (max 64 characters)")

    _state.set_name(name)
    return JSONResponse({"ok": True, "name": name})


@app.get("/api/memory/summary")
def memory_summary():
    """
    Return a summary of the companion's memory and session state. It reads all beliefs
    and patterns, so in a thread of its own and not in the loop that serves the rest.

    Returns counts of memories by type plus session count.
    """
    if _state is None or _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")

    try:
        memory_count = _mind_bridge.count_memories()
    except Exception:
        memory_count = 0

    try:
        belief_count = len(_mind_bridge.get_beliefs())
    except Exception:
        belief_count = 0

    try:
        pattern_count = len(_mind_bridge.get_patterns())
    except Exception:
        pattern_count = 0

    try:
        contradiction_count = len(_mind_bridge.get_contradictions())
    except Exception:
        contradiction_count = 0

    state_data = _state.get()
    session_count = int(state_data.get("session_count", 0))

    return JSONResponse({
        "memory_count": memory_count,
        "belief_count": belief_count,
        "pattern_count": pattern_count,
        "contradiction_count": contradiction_count,
        "session_count": session_count,
    })


class CorrectionRequest(BaseModel):
    """Body for POST /api/memory/corrections. An empty ``right`` means: forget it."""
    wrong: str
    right: str = ""


@app.get("/api/memory/corrections")
def list_corrections():
    """What the owner has corrected, newest first.

    ``erasing`` is "clear", "open" while something is being erased, or
    "unavailable" when that can't be told and so no memory is used at all.
    ``restored`` counts erased memories that came back with a backup.
    """
    from mindful.memory import corrections
    from mindful.memory.erasure import JournalUnavailable
    erasing, restored = "unavailable", 0
    if _mind_bridge is not None:
        erasing = _mind_bridge.memory_condition()
        try:
            restored = len(_mind_bridge.erasure().returned())
        except JournalUnavailable:
            erasing = "unavailable"
    return JSONResponse({"corrections": corrections.get().all(), "erasing": erasing, "restored": restored})


@app.post("/api/memory/corrections")
def add_correction(request: CorrectionRequest):
    """Hide a wrong memory from the companion, and optionally say what is right.

    ``hidden`` tells how many stored memories this takes out of its sight, so the
    owner notices when a correction was too broad.
    """
    from mindful.companion.personality import apply_corrections
    from mindful.memory import corrections, mind_calls
    book = corrections.get()
    begun = _begin_owner_action("MEMORY_REVIEW")
    with book.changing:
        try:
            row = book.add(request.wrong, request.right)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        mind_calls.stop()       # it may be thinking about the wrong version right now
        apply_corrections()
        hidden = _sort_corrected_memories()
        if hidden:              # it was about something that is really stored
            _finish_owner_action(begun)
        return JSONResponse({**row, "hidden": hidden})


def _begin_owner_action(kind: str) -> Optional[tuple]:
    """Something the owner does that counts for its chapters when it succeeds; kind
    is the name of a progression.Kind. Only the endpoints themselves know whether
    it really happened; none takes it as input."""
    from mindful.core.progression import Kind
    return _state.begin_completion(Kind[kind]) if _state is not None else None


def _finish_owner_action(begun: Optional[tuple]) -> None:
    if _state is not None:
        _state.finish_completion(begun)


def _sort_corrected_memories() -> int:
    """Bring MIND's database in line with the corrections. The correction itself
    already counts at this point: every read is filtered."""
    if _mind_bridge is None:
        return 0
    try:
        return _mind_bridge.apply_corrections()
    except Exception as e:
        print(f"[api] corrections could not be applied to MIND yet: {e}")
        raise HTTPException(status_code=503, detail="Saved. Its memory is busy, so the stored copies are sorted at its next reflection.")


@app.delete("/api/memory/corrections/{correction_id}")
def undo_correction(correction_id: int):
    from mindful.memory import corrections
    book = corrections.get()
    with book.changing:
        if not book.undo(correction_id):
            raise HTTPException(status_code=404, detail="No such correction")
        _sort_corrected_memories()
    return JSONResponse({"ok": True})


class EraseRequest(BaseModel):
    """Body for POST .../erase: the memories the owner was shown and agreed to.

    ``operation`` is made once per confirmation, so that a request that is sent
    twice is carried out once. ``description``: the parts of its self-description
    the owner was told about. If it would be more by now, or if they were not told,
    nothing is erased."""
    ids: list[int]
    description: Optional[list[str]] = Field(default=None, max_length=5)
    operation: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[A-Za-z0-9-]{8,64}$")


_CANT_TELL = "It can't read its own notes about what is being erased, so nothing can be erased now. Until then it uses no memories."


def _erasable(correction_id: Optional[int]) -> JSONResponse:
    from mindful.memory.erasure import JournalUnavailable
    if _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")
    try:
        memories = _mind_bridge.erasable(correction_id)
    except JournalUnavailable:
        raise HTTPException(status_code=503, detail=_CANT_TELL)
    return JSONResponse({"memories": memories, **_mind_bridge.made_of([m["id"] for m in memories], correction_id)})


def _erase(correction_id: Optional[int], request: EraseRequest) -> JSONResponse:
    """Always through the journal, see erasure.Outcome for what ``status`` means."""
    from mindful.memory.erasure import JournalUnavailable, OperationConflict
    if _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")
    try:
        outcome = _mind_bridge.erasure().start(request.operation, request.ids, correction_id,
                                                restored=correction_id is None, agreed=request.description or [])
    except JournalUnavailable:
        raise HTTPException(status_code=503, detail=_CANT_TELL)
    except OperationConflict:
        raise HTTPException(status_code=409, detail="This was used for another list already. Please look at the list again.")
    except ValueError:
        raise HTTPException(status_code=400, detail="There is nothing to erase.")
    if outcome.status == "unknown":
        raise HTTPException(status_code=503, detail=_CANT_TELL)
    if outcome.status == "not_started":
        if outcome.reason == "no such correction":
            raise HTTPException(status_code=404, detail="No such correction")
        if outcome.reason in ("the memories changed", "Unseen"):
            raise HTTPException(status_code=409, detail="Its memories changed meanwhile. Please look at the list again.")
        raise HTTPException(status_code=503, detail="Its memory is busy. Nothing was erased; please try again in a minute.")
    if _perception_loop is not None:
        _perception_loop.screen_buffer = []     # what it saw last can show the same thing, and no correction hides it now
    return JSONResponse({"status": outcome.status, "erased": outcome.erased, "remaining": outcome.remaining,
                         "clean": outcome.status == "done"})


@app.get("/api/memory/corrections/{correction_id}/matches")
def correction_matches(correction_id: int):
    """Exactly what "erase for good" would delete, summaries made of it included.

    What was made of it: ``description`` has the parts of its self-description that
    start over, ``diary`` how many entries of its body's diary go. How many
    ``projects`` and ``proposals`` contain the same words; those stay. None: it
    can't be told, and the owner is told that."""
    return _erasable(correction_id)


@app.post("/api/memory/corrections/{correction_id}/erase")
def erase_corrected(correction_id: int, request: EraseRequest):
    """Delete the memories behind a correction for good, and the wrong text itself.

    The correction goes too, so from then on nothing would hide the fact. That is
    why a running reflection has to end first: it could still write it back. A
    reply that is being written now is not stored (Corrections.unchanged_since).
    """
    return _erase(correction_id, request)


@app.get("/api/memory/restored/matches")
def restored_matches():
    """Memories that were erased, and are back since MIND's database was replaced."""
    return _erasable(None)


@app.post("/api/memory/restored/erase")
def erase_restored(request: EraseRequest):
    return _erase(None, request)


@app.post("/api/memory/restored/keep")
def keep_restored(request: EraseRequest):
    """The owner wants them after all. Until then they are in no answer and no reflection."""
    from mindful.memory.erasure import JournalUnavailable
    if _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")
    begun = _begin_owner_action("MEMORY_REVIEW")
    try:
        kept = _mind_bridge.erasure().keep(request.ids)
    except JournalUnavailable:
        raise HTTPException(status_code=503, detail=_CANT_TELL)
    except Exception as e:
        print(f"[api] restored memories not kept yet: {type(e).__name__}")
        raise HTTPException(status_code=503, detail="Its memory is busy. Please try again in a minute.")
    if not kept:
        raise HTTPException(status_code=409, detail="Its memories changed meanwhile. Please look at the list again.")
    _finish_owner_action(begun)
    return JSONResponse({"kept": len(request.ids)})


@app.get("/api/monologue/recent")
async def monologue_recent():
    """
    Return the last 5 inner monologue thoughts.

    These are the companion's private background thoughts, stored in MIND
    with source='INNER_MONOLOGUE'. Intended for developer observation only —
    not shown in the normal UI.

    Returns:
        {"thoughts": ["...", "...", ...]} — up to 5 recent inner thoughts.
    """
    if _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")

    try:
        thoughts = _mind_bridge.get_inner_monologue(limit=5)
        thought_texts = [t.get("content", "") for t in thoughts if t.get("content")]
    except Exception as e:
        print(f"[api] monologue/recent error: {e}")
        thought_texts = []

    return JSONResponse({"thoughts": thought_texts})


@app.get("/api/debug/beliefs")
async def debug_beliefs():
    """
    Diagnostic endpoint — returns counts and samples of belief-related memories.

    Useful for verifying that the reflection pipeline is extracting beliefs,
    that the API key is present, and that MIND is storing data correctly.
    """
    import os
    try:
        beliefs = _mind_bridge.get_beliefs() if _mind_bridge else []
        patterns = _mind_bridge.get_patterns() if _mind_bridge else []
        contradictions = _mind_bridge.get_contradictions() if _mind_bridge else []
        inner = _mind_bridge.get_inner_monologue() if _mind_bridge else []
        recent = _mind_bridge.retrieve_recent(5) if _mind_bridge else []

        return JSONResponse({
            "belief_count": len(beliefs),
            "pattern_count": len(patterns),
            "contradiction_count": len(contradictions),
            "inner_monologue_count": len(inner),
            "recent_memory_count": len(recent),
            "local_runtime": "ollama",
            "sample_beliefs": [b.get("content", "")[:120] for b in beliefs[:3]],
            "sample_recent": [m.get("content", "")[:80] for m in recent[:3]],
        })
    except Exception as e:
        return JSONResponse({"error": str(e)})


@app.post("/api/screen/peek")
async def screen_peek():
    """Trigger an immediate screen capture and observation."""
    if _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Not initialised")

    from mindful.perception.screen import capture_screen, describe_screen, store_screen_observation

    loop = asyncio.get_event_loop()

    def _do_peek():
        img = capture_screen()
        if img is None:
            return "Could not capture screen."
        description = describe_screen(img, active=True)
        if description:
            store_screen_observation(description, _mind_bridge)
            if _perception_loop is not None:
                _perception_loop.screen_buffer.append(description)
                if len(_perception_loop.screen_buffer) > 3:
                    _perception_loop.screen_buffer = _perception_loop.screen_buffer[-3:]
        return description or "Screen captured but no description generated."

    description = await loop.run_in_executor(None, _do_peek)
    return JSONResponse({"description": description})


# ── XP / level endpoints ──────────────────────────────────────────────────────
#
# The frontend uses these to paint the XP bar in the collapsed UI and to
# drive level-up celebrations. LEVEL_UP events are already emitted on the
# SSE stream by add_xp — these routes are for polling and for manual
# grants (e.g. a future "feed Echo this document" flow will POST here).


@app.get("/api/xp")
async def get_xp():
    """Return the companion's current XP snapshot."""
    if _state is None:
        raise HTTPException(status_code=503, detail="State not initialised")
    return JSONResponse(_state.xp_snapshot())


@app.post("/api/xp/add")
async def add_xp(request: XpAwardRequest):
    """Grant XP to the companion.

    Intended for manual / scripted awards — the perception loop,
    reflect pipeline, hatch, and chat endpoints all grant XP
    internally without going through this route.
    """
    if _state is None:
        raise HTTPException(status_code=503, detail="State not initialised")
    if request.points <= 0:
        raise HTTPException(status_code=400, detail="points must be positive")
    if request.points > 10_000:
        # Sanity cap: the biggest legitimate single grant is the hatch
        # bonus (500). Anything past 10k is a bug or an attack.
        raise HTTPException(status_code=400, detail="points too large")

    result = _state.add_xp(int(request.points), reason=request.reason or "manual")
    return JSONResponse(result)


# ── Document feed endpoint ────────────────────────────────────────────────────
#
# "Feed" lets the user drop a piece of text (copy-paste or file upload) into
# the companion's MIND as SEMANTIC/DOCUMENT memories. It is chunked so a long
# article doesn't become a single unwieldy memory row, then XP_PER_DOCUMENT_FED
# is awarded once per feed operation regardless of chunk count.


class FeedDocumentRequest(BaseModel):
    """Body for POST /api/memory/feed.

    ``content``  Plain text to store (required).
    ``title``    Optional label prepended to each chunk so retrieval context
                 shows where a memory came from (e.g. "Article: Why Sleep Matters").
    """
    content: str
    title: Optional[str] = None


@app.post("/api/memory/feed")
async def feed_document(request: FeedDocumentRequest):
    """Store a text document in MIND and award XP.

    The text is split into overlapping ~400-character chunks. Each chunk is
    stored as a SEMANTIC / DOCUMENT_FED memory. Chunking keeps individual
    memories at a size the retriever handles well, and overlap ensures
    sentences at chunk boundaries are fully represented in both neighbours.

    XP_PER_DOCUMENT_FED (default 75) is awarded once per call regardless of
    chunk count — feeding a 10-paragraph article earns the same XP as a single
    paragraph, because the value is the act of sharing, not the volume.
    """
    if _state is None or _mind_bridge is None:
        raise HTTPException(status_code=503, detail="Companion not initialised")

    from mindful.core.config import XP_PER_DOCUMENT_FED

    content = (request.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="content must not be empty")
    if len(content) > 200_000:
        raise HTTPException(status_code=400, detail="content too large (max 200 000 chars)")

    title_prefix = f"[{request.title.strip()}] " if request.title and request.title.strip() else ""

    # Chunk into ~400-char segments with ~80-char overlap so boundary sentences
    # appear fully in at least one chunk.
    chunk_size = 400
    overlap = 80
    chunks = []
    start = 0
    while start < len(content):
        end = min(start + chunk_size, len(content))
        chunk = content[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(content):
            break
        start = end - overlap

    loop = asyncio.get_event_loop()

    def _store_chunks():
        stored = 0
        for i, chunk in enumerate(chunks):
            label = f"{title_prefix}[chunk {i+1}/{len(chunks)}] " if len(chunks) > 1 else title_prefix
            try:
                _mind_bridge._save(
                    label + chunk,
                    mem_type="SEMANTIC",
                    source="DOCUMENT_FED",
                    confidence=0.9,
                )
                stored += 1
            except Exception as e:
                print(f"[api/feed] Chunk {i+1} store error: {e}")
        return stored

    stored_count = await loop.run_in_executor(None, _store_chunks)

    # Award XP once for the whole document
    xp_result = {}
    try:
        xp_result = _state.add_xp(XP_PER_DOCUMENT_FED, reason="document_fed")
    except Exception as e:
        print(f"[api/feed] XP grant error: {e}")

    return JSONResponse({
        "ok": True,
        "chunks_stored": stored_count,
        "xp_awarded": XP_PER_DOCUMENT_FED,
        "level": xp_result.get("level"),
        "xp": xp_result.get("xp"),
    })


# ── Microphone / push-to-talk endpoints ───────────────────────────────────────
#
# The frontend mic button POSTs to these. Hotkey-driven recording goes
# straight through the Microphone object bypassing HTTP, but the UX
# needs the REST endpoints too (button click while hotkey library is
# missing, for example).


@app.post("/api/mic/start")
async def mic_start():
    """Begin capturing audio from the default input device."""
    if _microphone is None:
        raise HTTPException(status_code=503, detail="Microphone not available")
    ok = _microphone.start_recording()
    caps = _microphone.capabilities()
    return JSONResponse({
        "ok": bool(ok),
        "recording": bool(ok),
        "error": None if ok else caps.get("last_error"),
        "capabilities": caps,
    })


@app.post("/api/mic/stop")
async def mic_stop():
    """Stop recording and kick off transcription.

    Transcription runs asynchronously on a background thread. The
    transcribed text is pushed to the SSE stream as a TRANSCRIPTION
    event — the frontend picks it up there.
    """
    if _microphone is None:
        raise HTTPException(status_code=503, detail="Microphone not available")
    _microphone.stop_recording()
    return JSONResponse({
        "ok": True,
        "recording": False,
        "capabilities": _microphone.capabilities(),
    })


@app.get("/api/mic/status")
async def mic_status():
    """Return the microphone subsystem's current capabilities + state."""
    if _microphone is None:
        return JSONResponse({
            "available": False,
            "capabilities": {
                "sounddevice": False,
                "whisper": False,
                "pynput": False,
                "recording": False,
                "model_size": None,
                "hotkey": None,
            },
        })
    return JSONResponse({
        "available": True,
        "capabilities": _microphone.capabilities(),
    })


# ── Activity endpoint ─────────────────────────────────────────────────────────
#
# Returns a snapshot of the mouse activity tracker. The perception loop
# can call this internally too, but it's exposed over HTTP mainly for
# debugging and for future UI nudges ("you've been idle 20 minutes").


@app.get("/api/activity")
async def get_activity():
    """Return the current mouse-activity snapshot.

    Shape matches ``MouseActivityTracker.snapshot()``. If no tracker is
    bound (headless environments) we return a zeroed dict rather than
    503, so the frontend can safely poll this on any build.
    """
    if _mouse_tracker is None:
        return JSONResponse({
            "running": False,
            "activity": 0,
            "moves_window": 0,
            "clicks_window": 0,
            "scrolls_window": 0,
            "seconds_since_last_event": None,
            "lifetime_moves": 0,
            "lifetime_clicks": 0,
            "lifetime_scrolls": 0,
        })
    try:
        return JSONResponse(_mouse_tracker.snapshot())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


# ── Sprite position endpoints ─────────────────────────────────────────────────
#
# The sprite's authoritative position lives in the frontend (the RAF loop
# in sprite_engine.js). The backend accepts position reports so that:
#   • future features (e.g. "Echo wandered to the left today") can
#     aggregate motion patterns without re-deriving them;
#   • on restart the overlay can spawn the sprite near its last spot
#     rather than always at screen-centre.
#
# Position is kept purely in memory here — no DB writes. If Mindful
# exits ungracefully the sprite simply respawns at the default spot.


# Module-level cache: {"x": float, "facing": str, "screen_w": int, "updated_at": str}
_sprite_position: dict = {
    "x": None,
    "facing": "right",
    "screen_w": None,
    "updated_at": None,
}


@app.get("/api/sprite/position")
async def get_sprite_position():
    """Return the most recently reported sprite position.

    The frontend calls this once on load so the sprite can respawn
    near where it was last seen. Falls back to the DB-persisted position
    when the in-memory cache is empty (i.e. first request after restart).
    """
    from datetime import datetime, timezone

    # Populate in-memory cache from DB on first call after restart
    if _sprite_position["x"] is None and _state is not None:
        persisted = _state.get_sprite_position()
        if persisted["x"] is not None:
            _sprite_position["x"] = persisted["x"]
            _sprite_position["facing"] = persisted["facing"]
            _sprite_position["updated_at"] = datetime.now(timezone.utc).isoformat()

    return JSONResponse(_sprite_position)


@app.post("/api/sprite/position")
async def set_sprite_position(request: SpritePositionRequest):
    """Record the sprite's current viewport X and facing direction."""
    from datetime import datetime, timezone

    x = float(request.x)
    facing = (request.facing or "right").lower()
    if facing not in ("left", "right"):
        facing = "right"

    _sprite_position["x"] = x
    _sprite_position["facing"] = facing
    if request.screen_w is not None:
        _sprite_position["screen_w"] = int(request.screen_w)
    _sprite_position["updated_at"] = datetime.now(timezone.utc).isoformat()

    # Persist to DB so position survives restarts
    if _state is not None:
        _state.set_sprite_position(x, facing)

    return JSONResponse({"ok": True})


# ── Window resize / move ─────────────────────────────────────────────────────
# The pet-sized collapsed window needs to grow when the user clicks the sprite
# to open the chat panel, then shrink again on close. The frontend calls these
# endpoints whenever it toggles state. Python owns the authoritative size/pos
# so the two halves can't drift apart.


def _resize_pywebview_window(width: int, height: int) -> bool:
    """Resize the attached pywebview window, returning True on success."""
    if _window is None:
        return False
    for method_name in ("resize",):
        method = getattr(_window, method_name, None)
        if callable(method):
            try:
                method(width, height)
                return True
            except Exception as e:
                print(f"[api] window.{method_name} failed: {e}")
                return False
    return False


def _move_pywebview_window(x: int, y: int) -> bool:
    """Move the attached pywebview window, returning True on success."""
    if _window is None:
        return False
    method = getattr(_window, "move", None)
    if not callable(method):
        return False
    try:
        method(x, y)
        return True
    except Exception as e:
        print(f"[api] window.move failed: {e}")
        return False


@app.post("/api/window/resize")
async def resize_window(request: WindowResizeRequest):
    """Resize the pywebview window.

    Two calling styles:

      • ``{"mode": "pet"}`` or ``{"mode": "expanded"}`` — uses the
        authoritative dimensions from ``mindful.platform.geometry``. This
        is the preferred path from the frontend.
      • ``{"width": W, "height": H}`` — explicit override, useful for
        testing or user customisation.

    When ``recenter`` is true (default), the window is repositioned so
    its bottom edge stays anchored to the bottom of the work area and
    its horizontal centre stays where it was, which looks like "the
    panel grew out of the egg" rather than a jarring jump.
    """
    from mindful.platform.geometry import (
        pet_geometry,
        expanded_geometry,
        _bottom_center,
    )

    if request.mode == "pet":
        geom = pet_geometry()
        w, h = geom.width, geom.height
    elif request.mode == "expanded":
        geom = expanded_geometry()
        w, h = geom.width, geom.height
    elif request.width and request.height:
        w, h = int(request.width), int(request.height)
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide either 'mode' (pet|expanded) or both 'width' and 'height'.",
        )

    ok = _resize_pywebview_window(w, h)
    moved = False
    if ok and request.recenter:
        x, y = _bottom_center(w, h)
        moved = _move_pywebview_window(x, y)

    return JSONResponse({
        "ok": ok,
        "width": w,
        "height": h,
        "moved": moved,
        "mode": request.mode,
    })


@app.post("/api/window/move")
async def move_window(request: WindowMoveRequest):
    """Move the pywebview window to absolute screen coordinates."""
    ok = _move_pywebview_window(int(request.x), int(request.y))
    return JSONResponse({"ok": ok, "x": request.x, "y": request.y})


# ── Growth / stage ────────────────────────────────────────────────────────────


@app.get("/api/growth")
async def get_growth():
    """Return the being's developmental stage + capability snapshot."""
    if _state is None:
        raise HTTPException(status_code=503, detail="State not initialised")
    return JSONResponse(_state.growth_snapshot())


# ── Naming (emergence) ──────────────────────────────────────────────────────────


class NameChoiceRequest(BaseModel):
    """Body for POST /api/name.

    mode == 'user' → use ``name`` supplied by the user.
    mode == 'self' → let the being keep the name it proposed for itself.
    """
    mode: str
    name: Optional[str] = None


@app.post("/api/name")
async def choose_name(request: NameChoiceRequest):
    """Settle the being's name after emergence.

    Offered as a genuine choice: the user can name the being themselves, or
    let it keep the name it chose for itself.
    """
    if _state is None:
        raise HTTPException(status_code=503, detail="State not initialised")
    mode = (request.mode or "").lower()
    if mode not in ("user", "self"):
        raise HTTPException(status_code=400, detail="mode must be 'user' or 'self'")
    if mode == "user" and not (request.name and request.name.strip()):
        raise HTTPException(status_code=400, detail="a name is required for mode 'user'")
    from mindful.companion.hatch import resolve_emergence_name
    # May ask the language model for a name, so keep it off the event loop.
    final = await asyncio.get_running_loop().run_in_executor(
        None, resolve_emergence_name, _state, mode, request.name
    )
    if not final:
        raise HTTPException(
            status_code=503,
            detail="It could not think of a name just now. Try again, or name it yourself.",
        )
    return JSONResponse({"ok": True, "name": final, "named_by": mode})


@app.post("/api/name/suggest")
async def suggest_name():
    """Ask an unnamed being to think of another name. Settles nothing."""
    if _state is None:
        raise HTTPException(status_code=503, detail="State not initialised")
    if not _state.get().get("awaiting_name"):
        raise HTTPException(status_code=409, detail="It already has a name.")
    from mindful.companion.hatch import suggest_new_name
    name = await asyncio.get_running_loop().run_in_executor(
        None, suggest_new_name, _state, _mind_bridge
    )
    if not name:
        raise HTTPException(
            status_code=503,
            detail="It could not think of a name just now. Try again, or name it yourself.",
        )
    return JSONResponse({"ok": True, "proposed_name": name})


# ── Self-model ──────────────────────────────────────────────────────────────────


@app.get("/api/selfmodel")
async def get_self_model():
    """Return the being's self-authored identity and its revision history."""
    if _self_model is None:
        return JSONResponse({"available": False, "model": {}, "revisions": []})
    try:
        return JSONResponse({
            "available": True,
            "model": _self_model.get(),
            "revisions": _self_model.revisions(limit=30),
            "review": _self_model.for_review(),
        })
    except Exception as e:
        return JSONResponse({"available": False, "error": str(e)}, status_code=500)


class SelfReviewRequest(BaseModel):
    """Body for POST /api/selfmodel/review. ``revision`` is the change the owner was
    shown. keep=False: those parts start over from its first words."""
    revision: int
    keep: bool


@app.post("/api/selfmodel/review")
def review_self_model(request: SelfReviewRequest):
    """The owner decides about the last change it made to its self-description."""
    import sqlite3
    if _self_model is None:
        raise HTTPException(status_code=503, detail="Not initialised")
    begun = _begin_owner_action("PROGRESS_REVIEW")
    try:
        decided = _self_model.decide(request.revision, request.keep)
    except sqlite3.Error:
        raise HTTPException(status_code=503, detail="That could not be saved. Please try again in a minute.")
    if not decided:
        raise HTTPException(status_code=409, detail="This was decided already, or it changed again. Please look once more.")
    _finish_owner_action(begun)
    return JSONResponse({"ok": True})


# ── How the owner wants it to talk ───────────────────────────────────────────


class StyleRequest(BaseModel):
    """Body for POST /api/style. Both come from the fixed lists in preferences.py."""
    subject: str
    value: str


def _style() -> JSONResponse:
    from mindful.memory import preferences
    prefs = preferences.get()
    return JSONResponse({"subjects": [
        {"id": name, "value": prefs.choose(name).value, "values": list(preferences.SUBJECTS[name].values)}
        for name in preferences.STYLE]})


@app.get("/api/style")
def get_style():
    """What the owner chose. Read when the growth panel opens."""
    import sqlite3
    try:
        return _style()
    except sqlite3.Error:
        raise HTTPException(status_code=503, detail="That can't be read now.")


@app.post("/api/style")
def set_style(request: StyleRequest):
    """The owner chooses. Every following reply goes by it."""
    import sqlite3
    from mindful.memory import preferences
    begun = _begin_owner_action("PREFERENCE")
    try:
        changed = preferences.state_style(request.subject, request.value)
        if changed:
            _finish_owner_action(begun)
        return _style()
    except ValueError:
        raise HTTPException(status_code=400, detail="Unknown choice")
    except sqlite3.Error:
        raise HTTPException(status_code=503, detail="That could not be saved. Please try again in a minute.")


# ── What it is curious about ─────────────────────────────────────────────────


@app.get("/api/curiosity")
def get_curiosity():
    """Whether it is on, what the last look led to, and its cues: numbers of memories and
    how interesting each is, no text. Only to read; the setting is in docs/curiosity.md."""
    import sqlite3
    from mindful.memory import curiosity
    try:
        return JSONResponse(curiosity.get().overview(_mind_bridge))
    except (sqlite3.Error, ValueError):
        raise HTTPException(status_code=503, detail="That can't be read now.")


async def _question_rating(request: Request) -> tuple[str, bool]:
    """(handle, whether it was worth asking) from exactly {"handle": ..., "choice":
    "positive" or "negative"}. Read here and not by pydantic, whose answer to a wrong
    request repeats what was sent."""
    raw = b""
    async for part in request.stream():
        if len(part) > 200 - len(raw):          # before it is copied
            raise HTTPException(status_code=400, detail="Unknown choice")
        raw += part
    try:
        pairs = json.loads(raw, object_pairs_hook=tuple)
    except ValueError:
        pairs = None
    given = dict(pairs) if type(pairs) is tuple and len(pairs) == 2 else {}
    handle, choice = given.get("handle"), given.get("choice")
    if (type(handle) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{32}", handle)
            or type(choice) is not str or choice not in ("positive", "negative")):
        raise HTTPException(status_code=400, detail="Unknown choice")
    return handle, choice == "positive"


@app.post("/api/curiosity/feedback")
def rate_question(rating: tuple = Depends(_question_rating)):
    """The owner says whether one question was worth asking, once, with the handle that
    came with it. Counts for nothing else: no XP and no chapter."""
    import sqlite3
    from mindful.memory import curiosity
    try:
        counted = curiosity.rate(*rating, _mind_bridge)
    except (sqlite3.Error, ValueError):
        raise HTTPException(status_code=503, detail="That could not be saved.")
    if not counted:
        raise HTTPException(status_code=409, detail="This question can't be rated any more.")
    return JSONResponse({"ok": True})


# ── What it changed about itself ─────────────────────────────────────────────


@app.get("/api/autonomy")
def get_autonomy():
    """The last changes to its own settings, and the titles of its proposals. Only to
    read: a proposal is a file for the owner, and nothing carries it out."""
    import sqlite3
    from mindful.memory import corrections
    if _autonomy is None:
        return JSONResponse({"available": False, "tuning_log": [], "proposals": []})
    try:
        tuned, proposals = _autonomy.tuning_log(limit=5), _autonomy.list_proposals(limit=20)
    except sqlite3.Error:
        raise HTTPException(status_code=503, detail="That can't be read now.")
    hides = corrections.get().hides         # a title is made by the model, so it can repeat something corrected
    return JSONResponse({
        "available": True,
        "tuning_log": [{k: t[k] for k in ("param", "before", "after", "rationale")} for t in tuned],
        "proposals": [{"title": p["title"], "filename": p["filename"]} for p in proposals if not hides(p["title"] or "")][:5],
    })


# ── Planning together: the pretend nest and projects (companion/planning.py) ─


class NestPlanRequest(BaseModel):
    """Body for POST /api/nest: the plan the owner is looking at. ``revision`` is that
    of the plan that was kept before."""
    place: int
    pinned: list[str] = Field(max_length=4)
    revision: int


class ProjectRequest(BaseModel):
    title: str = Field(max_length=500)
    steps: list[str] = Field(max_length=20)


class ProjectStepRequest(BaseModel):
    revision: int
    step: int
    state: str


class LookBackRequest(BaseModel):
    """Both answers come from the fixed lists in planning.py."""
    revision: int
    went: str
    helped: str


def _today():
    from mindful.core import progression_store
    return progression_store.utc_today()


def _planned(work):
    """work(planning.get()), with what can go wrong in words for the owner."""
    import sqlite3
    from mindful.companion import planning
    try:
        return work(planning.get())
    except planning.Outdated:
        raise HTTPException(status_code=409, detail="This was changed meanwhile. Please look once more.")
    except planning.NotNow as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (ValueError, OverflowError):
        raise HTTPException(status_code=400, detail="Unknown choice")
    except sqlite3.Error:
        raise HTTPException(status_code=503, detail="That could not be read or saved. Please try again in a minute.")


@app.get("/api/nest")
def get_nest():
    """The plan the owner kept, or one it suggests. A drawing, not the desktop."""
    return JSONResponse(_planned(lambda p: p.nest()))


@app.get("/api/nest/look")
def look_at_nest(pinned: str = "", place: Optional[int] = None):
    """Another plan to look at. Stores nothing."""
    from mindful.companion import planning
    return JSONResponse({"plan": _planned(lambda _: planning.plan(place, [n for n in pinned.split(",") if n]))})


@app.post("/api/nest")
def keep_nest(request: NestPlanRequest):
    """The owner keeps this plan. Only another plan than before is a decision."""
    begun = _begin_owner_action("MOCK_NEST_REVIEW")
    if _planned(lambda p: p.keep_nest(request.place, request.pinned, request.revision)):
        _finish_owner_action(begun)
    return get_nest()


@app.get("/api/projects")
def get_projects():
    return JSONResponse(_planned(lambda p: p.projects(_today())))


@app.post("/api/projects")
def add_project(request: ProjectRequest):
    _planned(lambda p: p.add(request.title, request.steps, _today()))
    return get_projects()


@app.post("/api/projects/{project_id}/step")
def tick_project_step(project_id: int, request: ProjectStepRequest):
    _planned(lambda p: p.tick(project_id, request.revision, request.step, request.state))
    return get_projects()


@app.post("/api/projects/{project_id}/look-back")
def look_back_on_project(project_id: int, request: LookBackRequest):
    """The owner looks back on a project of which every step is settled, once."""
    begun = _begin_owner_action("PROJECT_REVIEW")
    _planned(lambda p: p.look_back(project_id, request.revision, request.went, request.helped, _today()))
    _finish_owner_action(begun)
    return get_projects()


@app.delete("/api/projects/{project_id}")
def remove_project(project_id: int):
    if not _planned(lambda p: p.remove(project_id)):
        raise HTTPException(status_code=404, detail="No such project")
    return get_projects()


# ── Skills ──────────────────────────────────────
#
# The frontend skills panel reads skill status and lets the user grant or revoke
# permission for world-acting skills (desktop_icons, tidy_nest).


class SkillPermissionRequest(BaseModel):
    """Body for POST /api/skills/permission."""
    key: str
    value: Optional[str] = None  # 'granted' | 'denied' | None (clear)


@app.get("/api/skills")
async def get_skills():
    """Return the being's skills, proficiency, availability, and permissions."""
    if _skill_manager is None:
        return JSONResponse({"available": False})
    try:
        return JSONResponse({
            "available": True,
            "skills": _skill_manager.status(),
            "log": _skill_manager.recent_log(20),
        })
    except Exception as e:
        return JSONResponse({"available": False, "error": str(e)}, status_code=500)


@app.post("/api/skills/permission")
async def set_skill_permission(request: SkillPermissionRequest):
    """Grant, deny, or clear permission for a world-acting skill."""
    if _skill_manager is None:
        raise HTTPException(status_code=503, detail="Skills not initialised")
    value = request.value
    if value == "":
        value = None
    ok = _skill_manager.set_permission(request.key, value)
    if not ok:
        raise HTTPException(status_code=400, detail="unknown skill or invalid value")
    return JSONResponse({"ok": True})


@app.post("/api/skills/{key}/practice")
async def practice_skill(key: str):
    """Ask the being to practise a specific skill once (manual nudge)."""
    if _skill_manager is None:
        raise HTTPException(status_code=503, detail="Skills not initialised")
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, _skill_manager.practice, key)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="skill not found, not available at current stage, or missing permission",
        )
    return JSONResponse(result)


@app.post("/api/skills/undo")
async def undo_skill_actions(key: Optional[str] = None):
    """Reverse the being's real-world actions (put everything back).

    Passing ``key`` limits the undo to one specific skill.
    """
    if _skill_manager is None:
        raise HTTPException(status_code=503, detail="Skills not initialised")
    loop = asyncio.get_event_loop()
    n = await loop.run_in_executor(None, _skill_manager.undo_all_real, key)
    return JSONResponse({"ok": True, "reversed": n})


# ── Tamagotchi layer: needs, care, senses, routines ──────────────────────────
#
# Everything below is model-free and cheap enough to poll several times a
# second. The frontend "body" (frontend/sprites/body.js) drives the pet's
# moment-to-moment life from these.

from mindful.core import needs as _needs_mod
from mindful.core import gpu as _gpu
from mindful.perception import window as _window_mod
from mindful.platform.clickthrough import WindowShaper

_shaper = WindowShaper(lambda: _window)


def _note_chat() -> None:
    try:
        if _needs_mod.get() is not None:
            _needs_mod.get().note("chat")
    except Exception:
        pass


class CareRequest(BaseModel):
    action: str


@app.get("/api/needs")
async def get_needs():
    n = _needs_mod.get()
    if n is None:
        raise HTTPException(status_code=503, detail="needs not initialised")
    return JSONResponse(n.snapshot())


@app.post("/api/care")
async def post_care(request: CareRequest):
    n = _needs_mod.get()
    if n is None:
        raise HTTPException(status_code=503, detail="needs not initialised")
    return JSONResponse(n.care(request.action))


def _window_rect() -> Optional[dict]:
    if _window is None:
        return None
    try:
        return {"x": int(_window.x), "y": int(_window.y),
                "w": int(_window.width), "h": int(_window.height)}
    except Exception:
        return None


@app.get("/api/pet/sense")
async def pet_sense():
    """What the body can feel right now: cursor, its own window, the user."""
    from mindful.platform.geometry import _windows_work_area, primary_screen_size, pet_geometry
    home = pet_geometry()
    cur = _window_mod.cursor_pos()
    w = _window_mod.get()
    area = None
    try:
        area = _windows_work_area()
    except Exception:
        pass
    if not area:
        sw, sh = primary_screen_size()
        area = (0, 0, sw, sh)
    return JSONResponse({
        "cursor": {"x": cur[0], "y": cur[1]} if cur else None,
        "window": _window_rect(),
        "shaped": _shaper.shaped(),     # false: Windows made the window anew, so the page sends its shape again
        "home": {"x": home.x, "y": home.y, "w": home.width, "h": home.height},
        "work_area": {"left": area[0], "top": area[1], "right": area[2], "bottom": area[3]},
        "idle_s": int(_window_mod.idle_seconds()),
        "away": bool(w.away) if w else False,
        "app": w.current()["app"] if w else None,
        "switches": w.switches if w else 0,
    })


@app.get("/api/soma")
def get_soma():
    """The body's state for the screen (docs/coop/visual_contract.md). Cheap."""
    from mindful.soma import being
    b = being.get()
    return JSONResponse(b.snapshot() if b else {"live": False, "moments": []})


@app.get("/api/soma/story")
def get_soma_story():
    """Its life so far: events, wants, lessons, temperament, last dream."""
    from mindful.soma import being
    b = being.get()
    return JSONResponse(b.story() if b else {"life": [], "learned": [], "wants": []})


@app.get("/api/routines")
async def get_routines():
    w = _window_mod.get()
    data = w.routines() if w else {"hours_observed": 0, "top_apps": [], "facts": []}
    data["now"] = w.current() if w else None
    data["gpu"] = await asyncio.get_event_loop().run_in_executor(None, _gpu.status)
    return JSONResponse(data)


class WindowShapeRequest(BaseModel):
    rects: list[list[float]]
    inner_w: float
    inner_h: float


@app.post("/api/window/shape")
async def window_shape(request: WindowShapeRequest):
    """Cut the OS window to the pet's silhouette (see clickthrough.WindowShaper)."""
    return JSONResponse({"ok": _shaper.apply(request.rects, request.inner_w, request.inner_h)})
