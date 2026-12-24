"""
app.py — Mindful entry point.

Startup sequence:
1. Check Ollama is running
2. Check MIND directory exists and is valid
3. Initialise MIND bridge
4. Initialise companion state (load from DB or create fresh)
5. Increment session count
6. Inject dependencies into FastAPI app
7. Start FastAPI on port 7433
8. Start perception loop daemon thread
9. Open pywebview window pointing at http://localhost:7433
10. On window close: stop perception loop, run mini-reflect, save state

Run via:
  python app.py
  — or double-click Mindful.bat (after .venv setup)
"""

from __future__ import annotations

import os
import sys
import queue
import threading
import time
from pathlib import Path

# ── Ensure project root is on sys.path ─────────────────────────────────────────
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Load Mindful's own .env if present
# Windows consoles default to cp1252, which crashes on the arrows / dashes in
# our log lines. Force UTF-8 and never let a log line take the app down.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from dotenv import load_dotenv
load_dotenv(_ROOT / ".env", override=False)

import requests
import uvicorn

from mindful.core.config import (
    MIND_PATH, PORT, OLLAMA_BASE_URL, CONVERSATION_MODEL, VISION_MODEL, DB_PATH
)


# ── First-run detection ───────────────────────────────────────────────────────


def is_first_run() -> bool:
    """Return True when Mindful has never been run before.

    The test is intentionally simple: if Mindful's own database file does
    not yet exist, we are on a fresh install. This is what lets a new user
    experience Mindful "starting as an egg" — no memories, no species, no
    companion state, completely empty.

    MIND's database is created lazily by the bridge on first write, so we
    only inspect Mindful's file here.
    """
    return not Path(DB_PATH).exists()


def print_first_run_welcome() -> None:
    """Friendly first-run greeting — the 'you've just hatched an egg' message."""
    print()
    print("=" * 50)
    print("  Welcome to Mindful!")
    print("=" * 50)
    print()
    print("  This is your first run. Mindful starts as an egg:")
    print("  no memories, no personality, no name. Everything")
    print("  it becomes will come from the time you spend together.")
    print()
    print("  Everything runs on your own computer — nothing is")
    print("  sent to the cloud, and no internet is required after")
    print("  the installer finished downloading the models.")
    print()
    print("=" * 50)
    print()


# ── Pre-flight checks ──────────────────────────────────────────────────────────


def check_ollama() -> bool:
    """Ping Ollama and report available models."""
    try:
        from mindful.core.ollama_startup import ensure
        models = ensure(OLLAMA_BASE_URL)
        if models is None:
            raise ConnectionError("Ollama did not become ready")
        print(f"[startup] Ollama running. Models: {', '.join(models) if models else 'none'}")

        # Check required models
        warnings = []
        if not any(CONVERSATION_MODEL in m for m in models):
            warnings.append(
                f"  WARNING: Conversation model '{CONVERSATION_MODEL}' not found. "
                f"Run: ollama pull {CONVERSATION_MODEL}"
            )
        if not any(VISION_MODEL in m for m in models):
            warnings.append(
                f"  WARNING: Vision model '{VISION_MODEL}' not found. "
                f"Run: ollama pull {VISION_MODEL}"
            )
        for w in warnings:
            print(w)
        return True
    except Exception as e:
        print(f"[startup] WARNING: Ollama not reachable at {OLLAMA_BASE_URL}")
        print(f"  Mindful will start but LLM features will be unavailable.")
        print(f"  Install Ollama from https://ollama.com and run 'ollama serve'")
        return False


def _warmup_model(model: str, label: str) -> None:
    """Pre-load a model into Ollama so the first real request doesn't stall.

    Ollama lazy-loads models on first use, which on a cold machine can
    take 10-20 s for an 8B quantised model. Running a throwaway 1-token
    completion here gets that out of the way before the user sees the
    overlay and starts chatting.
    """
    try:
        print(f"[startup] Warming up {label} model ({model})...")
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": False,
            "options": {"num_predict": 1},
        }
        requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=300)
        print(f"[startup] {label.capitalize()} model ready")
    except Exception as e:
        print(f"[startup] {label.capitalize()} warmup failed (non-fatal): {e}")


def warmup_vision_model() -> None:
    """Preload the vision model used for screen observations."""
    _warmup_model(VISION_MODEL, "vision")


def warmup_conversation_model() -> None:
    """Preload the conversation model used by the chat / reply loop.

    Without this, the user's very first message hangs for 10-20 s while
    Ollama loads the 8B conversation model into RAM. We run this on a
    background thread in parallel with the vision warmup so startup time
    doesn't simply add the two together.
    """
    _warmup_model(CONVERSATION_MODEL, "conversation")


def check_mind() -> bool:
    """Check that MIND exists and has the expected structure."""
    mind_path = Path(MIND_PATH)
    if not mind_path.exists():
        print(f"[startup] ERROR: MIND not found at {MIND_PATH}")
        print(f"  Expected: {mind_path.resolve()}")
        print(f"  Ensure MIND is installed at ../MIND relative to this directory.")
        return False

    mind_module = mind_path / "mind" / "__init__.py"
    if not mind_module.exists():
        print(f"[startup] ERROR: MIND module structure not found in {MIND_PATH}")
        return False

    print(f"[startup] MIND found at {mind_path.resolve()}")
    return True


# ── Server startup ─────────────────────────────────────────────────────────────


def start_server(ready_event: threading.Event) -> None:
    """Start FastAPI/uvicorn in a daemon thread."""
    from mindful.api.app import app

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=PORT,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)

    # Signal that we're starting
    def _on_startup():
        time.sleep(1.5)
        ready_event.set()

    threading.Thread(target=_on_startup, daemon=True).start()
    server.run()


# ── Main ───────────────────────────────────────────────────────────────────────


def main() -> None:
    first_run = is_first_run()
    if first_run:
        print_first_run_welcome()
    else:
        print("=" * 50)
        print("  Mindful — A Living Desktop Companion")
        print("=" * 50)

    # ── Pre-flight ─────────────────────────────────────────────────────────────
    ollama_ok = check_ollama()
    if ollama_ok:
        # Warm up both models in parallel so first chat and first screen
        # observation both respond promptly. Ollama serialises model loads
        # internally anyway, but the threading keeps the log tidy and lets
        # the vision warmup proceed even if the conversation warmup stalls.
        # GPU-polite: nothing is preloaded. Models load on first use and leave
        # VRAM again shortly after (see mindful/core/gpu.py). Set
        # MINDFUL_WARMUP=1 to restore the old preload-at-startup behaviour.
        if os.environ.get("MINDFUL_WARMUP", "0") == "1":
            warmup_conversation_model()
    mind_ok = check_mind()
    if not mind_ok:
        input("\n[startup] Cannot continue without MIND. Press Enter to exit.")
        sys.exit(1)

    # ── Initialise MIND bridge ─────────────────────────────────────────────────
    print("[startup] Initialising MIND bridge...")
    from mindful.memory.bridge import MINDBridge
    mind_bridge = MINDBridge()
    print(f"[startup] MIND bridge ready. {mind_bridge.count_memories()} memories.")

    # ── Initialise companion state ─────────────────────────────────────────────
    print("[startup] Loading companion state...")
    from mindful.core.state import CompanionState
    state = CompanionState()
    state.increment_session()
    state_data = state.get()
    print(
        f"[startup] Session {state.session_count}. "
        f"Hatched: {state.is_hatched}. "
        f"Species: {state.species or 'egg'}. "
        f"Name: {state.name or '?'}."
    )
    # First finish an erasure that was interrupted. Before anything reads a memory,
    # and before the corrections below, which bring undone ones back into use.
    print(f"[startup] Erased memories: {mind_bridge.recover()}.")
    # Memories stored after a correction that repeat the wrong fact, from before
    # new ones were set aside at once. Nothing is deleted, and undo brings them back.
    try:
        print(f"[startup] Corrections: {mind_bridge.apply_corrections()} more memories set aside.")
    except Exception as e:
        print(f"[startup] Corrections not applied to MIND yet (non-fatal): {e}")

    # ── Create event queue ─────────────────────────────────────────────────────
    event_queue: queue.Queue = queue.Queue()
    # Let the state layer push LEVEL_UP / STAGE_UP / XP_GAINED events to the SSE
    # stream without threading the queue through every XP-granting call site.
    state.bind_event_queue(event_queue)

    # ── Initialise growth subsystems ───────────────────────────────────────────
    # The being's self-authored identity, its self-observation/tuning engine,
    # and its learnable skills. All persist in Mindful's own DB. They unlock
    # developmentally (see core/growth.py) but are constructed up front.
    print("[startup] Initialising growth subsystems...")
    from mindful.companion.self_model import SelfModel
    from mindful.companion.autonomy import AutonomyEngine
    from mindful.skills import SkillManager
    self_model = SelfModel()
    autonomy = AutonomyEngine()
    skill_manager = SkillManager(
        state, mind_bridge=mind_bridge, event_queue=event_queue
    )
    snap = state.growth_snapshot()
    print(
        f"[startup] Stage: {snap['stage_label']} (level {snap['level']}). "
        f"Capabilities: {', '.join(snap['capabilities'])}."
    )
    from mindful.core.alignment import covenant_fingerprint
    print(f"[startup] Alignment covenant fingerprint: {covenant_fingerprint()}")

    # ── Initialise perception loop ─────────────────────────────────────────────
    from mindful.perception.loop import PerceptionLoop
    # Tamagotchi layer + cheap (model-free) perception. Both are singletons the
    # API and the perception loop look up on demand.
    from mindful.core import needs as needs_mod
    from mindful.perception import window as window_mod
    needs_mod.init(state)
    window_mod.init()
    print("[startup] Needs + window watcher running (no GPU involved)")
    from mindful.soma import being as being_mod
    if being_mod.init(state, mind_bridge, event_queue) is not None:
        print("[startup] Body sense running: this computer is its body")

    perception_loop = PerceptionLoop(
        state, mind_bridge, event_queue,
        autonomy=autonomy, skill_manager=skill_manager,
    )

    # ── Initialise mouse activity tracker ──────────────────────────────────────
    # Best-effort — if pynput isn't available (headless CI, missing system
    # deps) the tracker reports zero activity and everything else works.
    from mindful.perception.mouse_tracker import MouseActivityTracker
    mouse_tracker = MouseActivityTracker()
    if mouse_tracker.start():
        print("[startup] Mouse activity tracker running")
    else:
        print("[startup] Mouse activity tracker unavailable (non-fatal)")

    # ── Initialise microphone (push-to-talk) ───────────────────────────────────
    # Best-effort — dev machines often lack sounddevice/whisper, and Windows
    # users may have microphone access blocked at the OS-privacy level.
    from mindful.audio.microphone import Microphone
    microphone = Microphone(event_queue=event_queue)
    caps = microphone.capabilities()
    print(
        "[startup] Microphone capabilities: "
        f"sounddevice={caps['sounddevice']}, "
        f"whisper={caps['whisper']}, "
        f"pynput={caps['pynput']}"
    )
    missing = [k for k in ("sounddevice", "whisper", "pynput") if not caps[k]]
    if missing:
        print(
            "[startup]   Missing: " + ", ".join(missing)
            + " — mic/transcription features will be unavailable until installed."
        )
    if caps["pynput"]:
        if microphone.install_hotkey():
            print(f"[startup]   Push-to-talk hotkey: {caps['hotkey']} "
                  "(press once to start, again to stop)")

    # ── Inject into FastAPI app ────────────────────────────────────────────────
    from mindful.api.app import inject_dependencies
    inject_dependencies(
        state, mind_bridge, perception_loop, event_queue,
        mouse_tracker=mouse_tracker,
        microphone=microphone,
        self_model=self_model,
        autonomy=autonomy,
        skill_manager=skill_manager,
    )

    # ── Start FastAPI server ───────────────────────────────────────────────────
    print(f"[startup] Starting API server on port {PORT}...")
    ready_event = threading.Event()
    server_thread = threading.Thread(
        target=start_server, args=(ready_event,), daemon=True
    )
    server_thread.start()

    # Wait for server to be ready
    ready_event.wait(timeout=10)
    print(f"[startup] Server ready at http://localhost:{PORT}")

    # ── Start perception loop ──────────────────────────────────────────────────
    perception_loop.start()
    print("[startup] Perception loop started.")

    # ── Launch pywebview as a desktop-pet overlay ─────────────────────────────
    #
    # The window is full-width, thin, docked to the bottom of the primary
    # screen, transparent, frameless, and always-on-top. Click-through is
    # initially enabled and toggled off only while the cursor is over the
    # sprite or chat panel (the frontend reports these hover transitions
    # via window.pywebview.api.set_clickthrough).
    try:
        import webview

        from mindful.platform.clickthrough import ClickthroughController
        from mindful.platform.bridge_api import MindfulJSAPI
        from mindful.platform.geometry import overlay_geometry

        geom = overlay_geometry()
        print(
            f"[startup] Screen {geom.screen_width}x{geom.screen_height} — "
            f"overlay {geom.width}x{geom.height} at ({geom.x},{geom.y})"
        )

        clickthrough = ClickthroughController()
        js_api = MindfulJSAPI(clickthrough)

        print("[startup] Opening Mindful overlay...")

        def _on_closed():
            print("[shutdown] Window closed. Saving state...")
            _shutdown(perception_loop, mind_bridge, state, mouse_tracker, microphone)

        # pywebview's create_window kwargs vary across versions.
        # - Some builds don't accept `transparent`, `frameless`, or `easy_drag`
        #   (they raise TypeError).
        # - Some builds only accept 6-digit hex for `background_color` and
        #   reject 8-digit (alpha) values with a ValueError saying
        #   "#00000000 is not a valid hex triplet color" — transparency
        #   is controlled purely by `transparent=True` on those builds.
        #
        # We try the full modern kwarg set first, then degrade. Only the
        # `transparent` flag actually matters for the overlay look — the
        # rest is polish.
        base_kwargs = dict(
            title="Mindful",
            url=f"http://localhost:{PORT}",
            width=geom.width,
            height=geom.height,
            x=geom.x,
            y=geom.y,
            resizable=False,
            on_top=True,
            frameless=True,
            easy_drag=False,
            transparent=True,
            background_color="#000000",   # 6-digit hex; alpha handled by transparent=True
            js_api=js_api,
        )

        def _try_create(kwargs):
            """Call create_window and return (window, error) — error is None on success."""
            try:
                return webview.create_window(**kwargs), None
            except TypeError as e:
                return None, ("type", e)
            except ValueError as e:
                return None, ("value", e)

        window = None
        attempt_kwargs = dict(base_kwargs)
        # Ordered degradation steps — stop as soon as one works.
        degradation = [
            None,                                # 1. try the full modern set
            ("pop", "background_color"),         # 2. drop background_color entirely
            ("pop", "easy_drag"),                # 3. drop easy_drag
            ("pop", "transparent"),              # 4. drop transparent
            ("pop", "frameless"),                # 5. drop frameless
            ("pop", "on_top"),                   # 6. drop on_top as a last resort
        ]
        for step in degradation:
            if step is not None:
                op, key = step
                if op == "pop":
                    attempt_kwargs.pop(key, None)
            window, err = _try_create(attempt_kwargs)
            if window is not None:
                break
            if err is not None:
                kind, exc = err
                print(f"[startup] create_window rejected kwargs ({kind}): {exc} — retrying")

        if window is None:
            # Truly last resort: minimal kwargs. If this fails, the outer
            # try/except falls through to headless mode.
            window = webview.create_window(
                title="Mindful",
                url=f"http://localhost:{PORT}",
                width=geom.width,
                height=geom.height,
                x=geom.x,
                y=geom.y,
                js_api=js_api,
            )

        js_api.bind_window(window)

        # Hand the window handle to the API layer so /api/window/resize
        # and /api/window/move can grow/shrink the OS window when the
        # chat panel toggles.
        try:
            from mindful.api.app import set_window
            set_window(window)
        except Exception as exc:
            print(f"[startup] could not register window with API: {exc}")

        window.events.closed += _on_closed

        def _on_shown():
            """Before the page has loaded: avoid flashing the full rectangle."""
            try:
                if sys.platform.startswith("win"):
                    from mindful.platform.clickthrough import apply_startup_shape
                    apply_startup_shape(clickthrough.hwnd)      # None, and so nothing, when it isn't surely ours
            except Exception as exc:
                print(f"[startup] startup shape skipped: {exc}")

        try:
            window.events.shown += _on_shown
        except Exception:
            pass

        def _on_loaded():
            """Runs once the DOM is ready — apply overlay styles + click-through."""
            try:
                clickthrough.apply_overlay_styles()
                clickthrough.use_window_shape()
                clickthrough.set(True)  # start in click-through mode
            except Exception as exc:
                print(f"[startup] clickthrough bootstrap error: {exc}")

        # pywebview exposes either `loaded` or `shown` depending on version.
        try:
            window.events.loaded += _on_loaded
        except Exception:
            try:
                window.events.shown += _on_loaded
            except Exception:
                pass

        webview.start(debug=False)

    except ImportError:
        print("[startup] pywebview not installed. Running in headless mode.")
        print(f"[startup] Open http://localhost:{PORT} in a browser.")
        print("[startup] Press Ctrl+C to quit.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            _shutdown(perception_loop, mind_bridge, state, mouse_tracker, microphone)

    except Exception as e:
        print(f"[startup] Window error: {e}")
        print(f"[startup] Open http://localhost:{PORT} in a browser.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            _shutdown(perception_loop, mind_bridge, state, mouse_tracker, microphone)


def _shutdown(perception_loop, mind_bridge, state,
              mouse_tracker=None, microphone=None) -> None:
    """Graceful shutdown sequence."""
    print("[shutdown] Stopping perception loop...")
    perception_loop.stop()
    try:
        from mindful.perception import window as window_mod
        if window_mod.get() is not None:
            window_mod.get().stop()
    except Exception as e:
        print(f"[shutdown] Window watcher stop error: {e}")
    try:
        from mindful.soma import being as being_mod
        if being_mod.get() is not None:
            being_mod.get().stop()
    except Exception as e:
        print(f"[shutdown] Body sense stop error: {e}")

    if mouse_tracker is not None:
        try:
            mouse_tracker.stop()
        except Exception as e:
            print(f"[shutdown] Mouse tracker stop error: {e}")

    if microphone is not None:
        try:
            microphone.shutdown()
        except Exception as e:
            print(f"[shutdown] Microphone shutdown error: {e}")

    print("[shutdown] Saving session...")
    try:
        memory_count = mind_bridge.count_memories()
        state.close_session()
        mind_bridge.close(memory_count=memory_count)
    except Exception as e:
        print(f"[shutdown] Save error: {e}")

    print("[shutdown] Goodbye.")


if __name__ == "__main__":
    main()
