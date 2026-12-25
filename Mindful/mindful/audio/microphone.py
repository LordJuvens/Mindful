"""
microphone.py — Push-to-talk audio capture + local Whisper transcription.

The Microphone class encapsulates three concerns:

  1. Audio capture via ``sounddevice.InputStream`` at 16 kHz mono
     float32 (exactly what faster-whisper expects).
  2. Optional global push-to-talk hotkey via ``pynput`` (default: the
     Right-Ctrl key). Press-and-hold to record; release to transcribe.
  3. Local transcription via ``faster-whisper`` (tiny model by default,
     ~39 MB, runs on CPU in a few seconds for a 10-second clip).

All three dependencies (sounddevice, pynput, faster-whisper) are
optional. Each is imported lazily and the whole subsystem degrades
gracefully — ``Microphone.start_recording`` etc. simply return False
if the required module is missing.

Events pushed to the event_queue (if one is bound):
    {"type": "RECORDING_START",  "content": ""}
    {"type": "RECORDING_STOP",   "content": ""}
    {"type": "TRANSCRIPTION",    "content": "<text>"}

The frontend listens for these over the SSE stream and populates the
chat input with the transcribed text, auto-sending after a short delay.
"""

from __future__ import annotations

import importlib.util
import os
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional


# ── Configuration ─────────────────────────────────────────────────────────────
# faster-whisper expects 16 kHz mono float32.
SAMPLE_RATE = 16_000
CHANNELS = 1

# Whisper tiny is the pragmatic sweet spot: ~39 MB, runs in real time on
# any laptop, and is good enough for the short utterances ("what am I
# looking at?", "remind me later", "hey Echo") that a desktop companion
# actually hears. Users can override via env var.
DEFAULT_MODEL_SIZE = os.environ.get("MINDFUL_WHISPER_MODEL", "tiny")
DEFAULT_LANGUAGE   = os.environ.get("MINDFUL_WHISPER_LANG", "en")
DEFAULT_DEVICE     = os.environ.get("MINDFUL_WHISPER_DEVICE", "cpu")
DEFAULT_COMPUTE    = os.environ.get("MINDFUL_WHISPER_COMPUTE", "int8")

# Max recording length before the capture auto-cuts itself off. Prevents
# a stuck hotkey from DOS-ing the user's RAM.
MAX_RECORD_SECONDS = float(os.environ.get("MINDFUL_MIC_MAX_SECONDS", "45"))

# Min recording length below which we don't bother transcribing — helps
# filter accidental taps of the hotkey.
MIN_RECORD_SECONDS = float(os.environ.get("MINDFUL_MIC_MIN_SECONDS", "0.4"))

# Default push-to-talk hotkey. Users can override via env var — anything
# pynput can parse (e.g. "<ctrl>+<shift>+m", "<f9>", "<ctrl_r>").
DEFAULT_HOTKEY = os.environ.get("MINDFUL_MIC_HOTKEY", "<ctrl_r>")


class Microphone:
    """Push-to-talk microphone + local Whisper transcription.

    Not thread-safe across ``start_recording`` / ``stop_recording``
    (they're expected to be driven either from the API thread or
    from the pynput listener thread, never both simultaneously).
    """

    def __init__(
        self,
        event_queue=None,
        *,
        on_transcription: Optional[Callable[[str], None]] = None,
        model_size: str = DEFAULT_MODEL_SIZE,
        language: str = DEFAULT_LANGUAGE,
        device: str = DEFAULT_DEVICE,
        compute_type: str = DEFAULT_COMPUTE,
        hotkey: str = DEFAULT_HOTKEY,
    ) -> None:
        self._event_queue = event_queue
        self._on_transcription = on_transcription

        self._model_size = model_size
        self._language = language
        self._device = device
        self._compute_type = compute_type
        self._hotkey = hotkey

        # Lazy-loaded whisper model — the import + first load takes a
        # couple of seconds, so we defer it until the first recording.
        self._model = None
        self._model_lock = threading.Lock()

        # Audio-capture state.
        self._stream = None
        self._frames: list = []         # list of float32 numpy arrays
        self._recording = False
        self._record_start: float = 0.0
        self._capture_lock = threading.RLock()

        # Last diagnostic message, surfaced via ``capabilities()`` so the
        # API / frontend can tell the user WHY recording failed instead of
        # the UI silently doing nothing. Cleared on every successful start.
        self._last_error: Optional[str] = None
        # Only deliberate activation verifies native imports. Presence alone is
        # unverified; remember import outcomes until the next deliberate retry.
        self._dependency_imports: dict[str, str] = {}

        # Hotkey listener.
        self._hotkey_listener = None
        self._hotkey_active = False

    # ── Availability helpers ──────────────────────────────────────────────────

    @staticmethod
    def _package_present(name: str) -> bool:
        """Probe a top-level module's presence without importing its runtime."""
        try:
            return importlib.util.find_spec(name) is not None
        except Exception:
            return False

    @staticmethod
    def is_sounddevice_available() -> bool:
        return Microphone._package_present("sounddevice")

    @staticmethod
    def is_whisper_available() -> bool:
        return Microphone._package_present("faster_whisper")

    @staticmethod
    def is_pynput_available() -> bool:
        return Microphone._package_present("pynput")

    def capabilities(self) -> dict:
        """Report package presence or actual import results, without imports.

        Existing booleans remain usable for deciding which controls to show.
        An installed package is only a potential capability until deliberate
        activation successfully imports it. Device/model availability is
        still checked by actual use, with diagnostics in last_error.
        """
        probes = {"sounddevice": self.is_sounddevice_available,
                  "whisper": self.is_whisper_available,
                  "pynput": self.is_pynput_available}
        availability = {}
        for name, present in probes.items():
            known = self._dependency_imports.get(name)
            availability[name] = known if known is not None else (
                "present_unverified" if present() else "missing")
        return {
            **{name: status in ("present_unverified", "import_verified")
               for name, status in availability.items()},
            "dependency_status": availability,
            "recording":   self._recording,
            "model_size":  self._model_size,
            "hotkey":      self._hotkey,
            "hotkey_installed": self._hotkey_listener is not None,
            "last_error":  self._last_error,
        }

    # ── Model loading ─────────────────────────────────────────────────────────

    def _load_model(self):
        """Load the faster-whisper model, caching across recordings."""
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            try:
                from faster_whisper import WhisperModel  # type: ignore
                self._dependency_imports["whisper"] = "import_verified"
            except Exception as e:
                self._dependency_imports["whisper"] = "import_failed"
                self._last_error = f"Whisper runtime unavailable: {e}"
                print(f"[mic] {self._last_error}")
                return None
            try:
                print(f"[mic] Loading Whisper '{self._model_size}' "
                      f"({self._device}/{self._compute_type})...")
                t0 = time.time()
                self._model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type=self._compute_type,
                )
                print(f"[mic] Whisper ready in {time.time() - t0:.1f}s")
            except Exception as e:
                self._last_error = f"Whisper model load failed: {e}"
                print(f"[mic] {self._last_error}")
                self._model = None
            return self._model

    # ── Capture ───────────────────────────────────────────────────────────────

    def start_recording(self) -> bool:
        """Open the microphone stream. Returns False if unavailable.

        When we return False, ``self._last_error`` holds a short, user-
        facing reason the API can surface in the UI.
        """
        with self._capture_lock:
            if self._recording:
                return True
            attempting_sounddevice = False
            try:
                import numpy as np  # noqa: F401
                attempting_sounddevice = True
                import sounddevice as sd  # type: ignore
                self._dependency_imports["sounddevice"] = "import_verified"
            except Exception as e:
                if attempting_sounddevice:
                    self._dependency_imports["sounddevice"] = "import_failed"
                msg = f"Audio library missing or failed to load ({e}). `pip install sounddevice numpy`."
                print(f"[mic] {msg}")
                self._last_error = msg
                return False

            def _cb(indata, frames, time_info, status):
                if status:
                    # Overflow / underflow — log once and keep going.
                    print(f"[mic] stream status: {status}")
                self._frames.append(indata.copy())
                # Auto-cutoff for safety.
                if (time.time() - self._record_start) > MAX_RECORD_SECONDS:
                    try:
                        if self._stream is not None:
                            self._stream.stop()
                    except Exception:
                        pass

            try:
                self._frames = []
                self._record_start = time.time()
                self._stream = sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="float32",
                    callback=_cb,
                )
                self._stream.start()
                self._recording = True
                self._last_error = None
            except Exception as e:
                # Turn the raw sounddevice error into something a user can
                # act on. The most common failures are:
                #   • PortAudioError "Error opening InputStream" → no default
                #     input device, or Windows privacy setting blocking it.
                #   • "Invalid number of channels" → exotic device defaults.
                raw = str(e)
                if "PortAudioError" in raw or "Error opening" in raw:
                    msg = (
                        "Could not open microphone. Check that a default input "
                        "device is selected in Windows Sound settings and that "
                        "microphone access is enabled for desktop apps "
                        f"(Settings → Privacy → Microphone). Raw: {raw}"
                    )
                else:
                    msg = f"Microphone start failed: {raw}"
                print(f"[mic] {msg}")
                self._last_error = msg
                self._stream = None
                self._recording = False
                return False

        self._emit({"type": "RECORDING_START", "content": ""})
        return True

    def stop_recording(self) -> Optional[str]:
        """Close the stream and return the transcribed text (or None)."""
        with self._capture_lock:
            if not self._recording:
                return None
            try:
                if self._stream is not None:
                    self._stream.stop()
                    self._stream.close()
            except Exception as e:
                print(f"[mic] stream close error: {e}")
            self._stream = None
            self._recording = False
            duration = time.time() - self._record_start
            frames = self._frames
            self._frames = []

        self._emit({"type": "RECORDING_STOP", "content": f"{duration:.1f}s"})

        if duration < MIN_RECORD_SECONDS or not frames:
            return None

        # Transcribe off-thread — caller may be the pynput listener
        # thread, and we don't want to block hotkey processing while
        # Whisper runs (can take ~1-3s on CPU for a 10s clip).
        threading.Thread(
            target=self._transcribe_frames,
            args=(frames,),
            daemon=True,
        ).start()
        return None

    def toggle_recording(self) -> str:
        """Flip recording state. Returns 'started' / 'stopped' / 'unavailable'."""
        if self._recording:
            self.stop_recording()
            return "stopped"
        return "started" if self.start_recording() else "unavailable"

    # ── Transcription ─────────────────────────────────────────────────────────

    def _transcribe_frames(self, frames) -> None:
        """Run Whisper over the captured audio and emit TRANSCRIPTION."""
        try:
            import numpy as np
        except Exception as e:
            self._last_error = f"Transcription runtime unavailable: {e}"
            print(f"[mic] {self._last_error}")
            return

        try:
            audio = np.concatenate(frames, axis=0).flatten().astype("float32")
        except Exception as e:
            self._last_error = f"Audio preparation failed: {e}"
            print(f"[mic] {self._last_error}")
            return

        model = self._load_model()
        if model is None:
            return

        try:
            segments, _info = model.transcribe(
                audio,
                language=self._language,
                beam_size=1,           # fast path; "tiny" doesn't benefit from wide beams
                vad_filter=True,       # drop leading/trailing silence
                condition_on_previous_text=False,
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
        except Exception as e:
            self._last_error = f"Transcription failed: {e}"
            print(f"[mic] {self._last_error}")
            return

        if not text:
            return

        print(f"[mic] transcribed {len(text)} characters")       # never the words
        self._emit({
            "type": "TRANSCRIPTION",
            "content": text,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        cb = self._on_transcription
        if cb is not None:
            try:
                cb(text)
            except Exception as e:
                print(f"[mic] on_transcription error: {e}")

    # ── Hotkey ────────────────────────────────────────────────────────────────

    def install_hotkey(self) -> bool:
        """Install a global press-to-toggle hotkey via pynput.

        Behaviour: a single press toggles recording (press once to
        start, press again to stop). This is simpler to drive from a
        pynput listener than true press-and-hold, and matches what
        most desktop voice clients do in practice.

        Returns False if pynput isn't available.
        """
        if self._hotkey_listener is not None:
            return True
        try:
            from pynput import keyboard  # type: ignore
            self._dependency_imports["pynput"] = "import_verified"
        except Exception as e:
            self._dependency_imports["pynput"] = "import_failed"
            print(f"[mic] pynput unavailable: {e}")
            return False

        try:
            hk_spec = {self._hotkey: self._on_hotkey}
            listener = keyboard.GlobalHotKeys(hk_spec)
            listener.daemon = True
            listener.start()
            self._hotkey_listener = listener
            print(f"[mic] Hotkey '{self._hotkey}' installed "
                  f"(toggle push-to-talk)")
            return True
        except Exception as e:
            print(f"[mic] hotkey install error: {e}")
            self._hotkey_listener = None
            return False

    def _on_hotkey(self) -> None:
        """Called by pynput when the configured hotkey fires."""
        # pynput guarantees this runs on its own thread.
        try:
            self.toggle_recording()
        except Exception as e:
            print(f"[mic] hotkey toggle error: {e}")

    # ── Shutdown ──────────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        """Stop hotkey and any in-flight recording. Safe to call repeatedly."""
        try:
            if self._recording:
                with self._capture_lock:
                    try:
                        if self._stream is not None:
                            self._stream.stop()
                            self._stream.close()
                    except Exception:
                        pass
                    self._stream = None
                    self._recording = False
        except Exception:
            pass

        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None

    # ── Event emission ────────────────────────────────────────────────────────

    def _emit(self, event: dict) -> None:
        q = self._event_queue
        if q is None:
            return
        try:
            q.put_nowait(event)
        except Exception:
            pass
