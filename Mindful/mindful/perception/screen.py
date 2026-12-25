"""
screen.py — Screenshot capture and vision processing.

Uses Pillow for capture and Ollama's vision API (Gemma 4) for description.
Stores observations into MIND as SEMANTIC/VISUAL_OBSERVATION memories.
  - SEMANTIC (not EPISODIC) so observations are excluded from belief extraction
    (Stage 4) and pattern extraction (Stage 6), which query WHERE type='EPISODIC'.
  - VISUAL_OBSERVATION source distinguishes them from conversation memories.
  - Near-duplicate descriptions (Jaccard >= VISUAL_SIMILARITY_THRESHOLD) are
    skipped to prevent noise accumulation between ticks.

Multimodal prompt ordering note:
  Gemma 4 performs best when image content precedes any text in the prompt.
  describe_screen() structures the message with the image in the `images` array
  (which Ollama injects before the content string) and additionally puts an
  explicit image reference at the start of the content string. This guarantees
  image-first ordering regardless of Ollama version.
"""

from __future__ import annotations

import base64
import io
import json
import time
from datetime import datetime, timezone
from typing import Optional, TYPE_CHECKING

import requests
from mindful.core.gpu import LLMDeferred, llm_post
from PIL import ImageGrab, Image

from mindful.core.config import (
    OLLAMA_BASE_URL,
    VISION_MODEL,
    VISION_TOKEN_BUDGET_ACTIVE,
    VISION_TOKEN_BUDGET_PASSIVE,
    VISUAL_SIMILARITY_THRESHOLD,
)

if TYPE_CHECKING:
    from mindful.memory.bridge import MINDBridge


# ── Screen capture ────────────────────────────────────────────────────────────


def capture_screen() -> Optional[Image.Image]:
    """
    Capture the primary monitor screenshot.

    Returns:
        PIL.Image or None if capture fails.
    """
    try:
        img = ImageGrab.grab()
        return img
    except Exception as e:
        print(f"[screen] Capture failed: {e}")
        return None


# ── Vision processing ─────────────────────────────────────────────────────────


def _image_to_base64(image: Image.Image, active: bool = False) -> str:
    """
    Convert a PIL Image to base64-encoded PNG string.

    Resolution handling:
      passive (active=False): capture at native resolution, downscale only if
        height exceeds 1440px — preserves full detail for typical 1080p/1440p screens.
      active (active=True): fully native resolution — no downscaling at all,
        maximum fidelity for direct requests and curiosity-driven observations.

    Args:
        image: PIL Image to encode.
        active: If True, skip all downscaling. If False, only downscale if height > 1440.
    """
    buffered = io.BytesIO()
    w, h = image.size

    if not active and h > 1440:
        # Passive capture: scale down to 1440 height max, preserve aspect ratio
        ratio = 1440 / h
        image = image.resize((int(w * ratio), 1440), Image.LANCZOS)

    # Active captures: no resize — fully native
    image.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode("utf-8")


def describe_screen(image: Image.Image, active: bool = False) -> str:
    """
    Send a screenshot to Gemma 4 via Ollama and get a description.

    Uses the /api/chat endpoint with explicit image-before-text ordering.
    Gemma 4 multimodal performs best when image content precedes text in the
    prompt — the `images` array is placed first in the message dict and the
    content string begins with an image-context marker so the model processes
    visual information before reading the text instruction.

    Token budget:
      passive (active=False): VISION_TOKEN_BUDGET_PASSIVE (560 tokens) — concise
        summary suitable for periodic background ticks.
      active (active=True):   VISION_TOKEN_BUDGET_ACTIVE (1120 tokens) — detailed
        description for direct user requests or curiosity-driven observations.

    Fails gracefully on timeout or connection error.

    Args:
        image: PIL Image of the current screen.
        active: If True, use higher token budget and more detailed prompt.

    Returns:
        str: Text description. Empty string on failure.
    """
    try:
        img_b64 = _image_to_base64(image, active=active)

        if active:
            instruction = (
                "[Screen image above] "
                "Describe this screen in detail. Note the application, what the user is doing, "
                "any text visible, UI elements of interest, and anything that seems significant "
                "or unusual. Be specific and thorough. Max 200 words."
            )
            num_predict = VISION_TOKEN_BUDGET_ACTIVE
        else:
            instruction = (
                "[Screen image above] "
                "Describe what is on this screen concisely. Note the application, "
                "what the user seems to be doing, and anything visually interesting. "
                "Max 100 words."
            )
            num_predict = VISION_TOKEN_BUDGET_PASSIVE

        # Image-before-text: `images` key precedes `content` in the message dict.
        # Ollama injects the base64 image into the model context before the text
        # content string, satisfying Gemma 4's preferred multimodal input order.
        payload = {
            "model": VISION_MODEL,
            "messages": [
                {
                    "role": "user",
                    "images": [img_b64],   # ← image first
                    "content": instruction,
                }
            ],
            "stream": False,
            "options": {
                # Gemma 4 recommended defaults; lower temperature for factual description
                "temperature": 0.7,
                "top_p": 0.95,
                "top_k": 64,
                "num_predict": num_predict,   # llm_post switches hidden thinking off
            },
        }

        mode_label = "active" if active else "passive"
        print(f"[screen] Calling vision model ({mode_label}, {num_predict} tokens): {VISION_MODEL}")
        response = llm_post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=payload,
            timeout=240,  # generous timeout for first load
        )
        response.raise_for_status()
        result = response.json()
        description = result.get("message", {}).get("content", "").strip()

        if description:
            print(f"[screen] Vision ({mode_label}): {len(description)} characters.")
            return description
        else:
            print("[screen] Vision returned empty response")
            return ""

    except requests.exceptions.Timeout:
        print("[screen] Vision timeout — model may still be loading, will retry next tick")
        return ""
    except requests.exceptions.ConnectionError as e:
        # Also LLMDeferred. Nothing was seen, so there is nothing to remember or to talk about.
        print("[screen] Look put off: " + (str(e) if isinstance(e, LLMDeferred) else "Ollama not reachable"))
        return ""
    except Exception as e:
        print(f"[screen] Vision API error: {type(e).__name__}: {e}")
        return ""


# ── MIND storage ──────────────────────────────────────────────────────────────

# Module-level tracker for the last stored visual description.
# Used by store_screen_observation() to skip near-duplicate writes.
# Persists for the lifetime of the server process (intentional — spans ticks).
_last_stored_visual_description: str = ""


def _visual_word_similarity(a: str, b: str) -> float:
    """
    Jaccard similarity on word sets (case-insensitive, punctuation stripped).

    Returns a float in [0.0, 1.0].  0.0 if either string is empty.
    Consistent with the Jaccard approach used in personality.py for
    response deduplication.
    """
    import re
    def _words(text: str) -> set:
        return set(re.sub(r"[^a-z0-9\s]", "", text.lower()).split())

    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def store_screen_observation(description: str, mind_bridge: "MINDBridge") -> Optional[int]:
    """
    Store a screen observation in MIND as a SEMANTIC/VISUAL_OBSERVATION memory.

    Deduplication gate: if the new description is >= VISUAL_SIMILARITY_THRESHOLD
    similar (Jaccard word-set) to the most recently stored observation, the write
    is skipped entirely. This prevents the memory store from filling with
    near-identical desktop descriptions between ticks (e.g. static wallpaper,
    unchanged IDE layout).

    Prepends a timestamp so stored observations are temporally anchored.

    Args:
        description: Text description from describe_screen().
        mind_bridge: Active MINDBridge instance.

    Returns:
        The new memory, or None when it was skipped or could not be stored.
    """
    global _last_stored_visual_description

    if not description or description.startswith("[Ollama not reachable"):
        return None

    # Dedup check — skip if too similar to the last stored description
    if _last_stored_visual_description:
        sim = _visual_word_similarity(description, _last_stored_visual_description)
        if sim >= VISUAL_SIMILARITY_THRESHOLD:
            print(
                f"[screen] Observation skipped (similarity={sim:.2f} >= "
                f"{VISUAL_SIMILARITY_THRESHOLD})."
            )
            return None

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    tagged = f"{timestamp} — {description}"

    try:
        memory_id = mind_bridge.store_observation(tagged)
    except Exception as e:
        print(f"[screen] Failed to store observation: {e}")
        return None
    if memory_id is None:           # the bridge said why. The next one like it is still new
        return None
    _last_stored_visual_description = description
    print("[screen] Observation stored (new/distinct).")
    return memory_id