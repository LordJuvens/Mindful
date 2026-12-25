"""
actions.py — Echo's agentic action capabilities.

Two capabilities live here:

1. Self-directed memory writing
   Echo judges whether an exchange contains something worth explicitly retaining,
   chooses the appropriate memory type, and writes it to MIND herself.
   This fires on a gated interval (every N exchanges) plus on content signals
   (personal facts, preferences, patterns) to avoid adding latency to every reply.

2. URL fetch and processing
   When a URL appears in conversation Echo can fetch the page, extract text, and
   optionally write relevant parts to MIND as typed memories. Passive capability —
   triggered by URL presence in the user's input, not autonomous browsing.
   Handles dead links, paywalls, timeouts, and non-text content gracefully.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Optional

import requests
from mindful.core.gpu import llm_post

from mindful.core.config import CONVERSATION_MODEL, OLLAMA_BASE_URL

if TYPE_CHECKING:
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge


# ── URL detection ─────────────────────────────────────────────────────────────

_URL_RE = re.compile(r"https?://[^\s<>\"{}|\\^`\[\]]{4,}")


def detect_urls(text: str) -> list[str]:
    """Return all HTTP/HTTPS URLs found in text."""
    return _URL_RE.findall(text)


# ── URL fetch ─────────────────────────────────────────────────────────────────

_PAYWALL_SIGNALS = [
    "subscribe to continue", "subscription required", "premium content",
    "log in to read", "sign up to read", "register to read",
    "to read this article", "members only", "paid subscribers",
    "create a free account", "this content is for subscribers",
]

_HTML_CLEANER = re.compile(r"<[^>]+>")
_ENTITY_CLEANER = re.compile(r"&(?:#\d+|[a-zA-Z]+);")
_WHITESPACE_NORMALISER = re.compile(r"\s+")


def fetch_url_content(url: str) -> tuple[str, str]:
    """
    Fetch a URL and return (text_content, error_reason).

    Returns (content, "") on success.
    Returns ("", reason) on any failure, with a human-readable reason so Echo
    can mention the problem naturally (e.g. "that link seems to be behind a paywall").

    Handles timeouts, dead links, non-text content types, and paywall detection.
    """
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
            "Accept-Language": "en-US,en;q=0.9",
        }
        resp = requests.get(url, headers=headers, timeout=15, allow_redirects=True)
        resp.raise_for_status()

        ct = resp.headers.get("content-type", "").lower()
        if "text" not in ct and "html" not in ct and "json" not in ct:
            return "", f"non-text content type ({ct.split(';')[0].strip()})"

        raw = resp.text

        # Strip scripts and style blocks before tag removal
        raw = re.sub(
            r"<script[^>]*>.*?</script>", " ", raw,
            flags=re.DOTALL | re.IGNORECASE,
        )
        raw = re.sub(
            r"<style[^>]*>.*?</style>", " ", raw,
            flags=re.DOTALL | re.IGNORECASE,
        )
        raw = _HTML_CLEANER.sub(" ", raw)
        raw = _ENTITY_CLEANER.sub(" ", raw)
        raw = _WHITESPACE_NORMALISER.sub(" ", raw).strip()

        # Paywall detection: short content with subscription language
        lower = raw.lower()
        if any(sig in lower for sig in _PAYWALL_SIGNALS) and len(raw) < 1200:
            return "", "paywall or login required"

        # Truncate to avoid massive prompts
        return raw[:8000], ""

    except requests.exceptions.Timeout:
        return "", "timeout (page took too long to respond)"
    except requests.exceptions.ConnectionError:
        return "", "connection failed — dead link or network issue"
    except requests.exceptions.HTTPError as e:
        code = e.response.status_code if e.response is not None else "?"
        return "", f"HTTP {code}"
    except Exception as e:
        return "", f"unexpected error: {type(e).__name__}"


# ── URL memory extraction ─────────────────────────────────────────────────────


def process_url_for_memory(
    url: str,
    content: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
) -> str:
    """
    Extract memory-worthy parts of a URL's content and store them.

    Asks Echo (via a short LLM call) to identify what's genuinely relevant
    to retain. Returns a one-sentence summary for use in the response context.
    Returns a neutral fallback string on any failure.
    """
    state_data = state.get()
    name = state_data.get("name") or "a companion without a name yet"

    prompt = (
        f"You are {name}. You just read a web page (URL: {url}).\n\n"
        f"Page content excerpt:\n{content[:4000]}\n\n"
        "Identify 1-3 things from this page genuinely worth remembering — "
        "facts, procedures, concepts, or anything relevant to ongoing context.\n\n"
        "For each item, choose the most fitting memory type:\n"
        "- SEMANTIC: a fact or concept about the world\n"
        "- PROCEDURAL: how to do something, steps, instructions\n"
        "- IDENTITY: something that connects to your perspective or sense of self\n"
        "- SCHEMA: a pattern, framework, or model for understanding something\n\n"
        "Return ONLY valid JSON:\n"
        "{\"memories\": [{\"content\": \"...\", \"type\": \"SEMANTIC\"}], "
        "\"summary\": \"one sentence about this page\"}\n\n"
        "If nothing is worth retaining: "
        "{\"memories\": [], \"summary\": \"page had nothing worth retaining\"}"
    )

    try:
        resp = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={
                "model": CONVERSATION_MODEL,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "options": {
                    "temperature": 0.4,   # lower for JSON extraction — factual, not creative
                    "top_p": 0.9,
                    "top_k": 40,
                    "num_predict": 400,
                },
            },
            timeout=60,
        )
        resp.raise_for_status()
        raw = resp.json().get("response", "{}")

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            data = json.loads(m.group()) if m else {}

        memories = data.get("memories", [])
        summary = str(data.get("summary", "visited a web page")).strip()

        stored = 0
        for mem in memories:
            mc = str(mem.get("content", "")).strip()
            mt = str(mem.get("type", "SEMANTIC")).upper()
            if mc:
                mind_bridge.store_self_memory(f"[from {url}] {mc}", mt)
                stored += 1

        if stored:
            print(f"[actions] Stored {stored} URL memories from: {url}")

        return summary

    except Exception as e:
        print(f"[actions] URL memory processing error (non-fatal): {e}")
        return "visited a web page"


# ── Self-directed memory judgment ─────────────────────────────────────────────

# Gate: run full LLM judgment every N exchanges, plus on strong content signals.
# Keeps per-response overhead minimal while still catching what matters.
_JUDGMENT_INTERVAL: int = 4
_exchange_counter: int = 0

# Phrases that strongly suggest personally salient content
_MEMORY_SIGNALS = re.compile(
    r"\b("
    r"i always|i never|i prefer|i hate|i love|i usually|i tend to|"
    r"my (?:name|job|work|project|cat|dog|family|partner|boss|team|"
    r"favourite|favorite|hobby|goal|plan)|"
    r"i\'m working on|i\'ve been|i find that|i realized|i noticed|"
    r"remember that|don\'t forget|important:|key insight|"
    r"turns out|it turns out"
    r")\b",
    re.IGNORECASE,
)


def _should_run_judgment(user_message: str) -> bool:
    """
    Return True if this exchange warrants running the memory judgment call.

    Triggers on: content signals (personal facts/preferences) regardless of
    interval, or on the interval gate to catch things the regex misses.
    """
    global _exchange_counter
    _exchange_counter += 1

    if _MEMORY_SIGNALS.search(user_message):
        return True

    return _exchange_counter % _JUDGMENT_INTERVAL == 0


def maybe_write_memory(
    user_message: str,
    companion_response: str,
    state: "CompanionState",
    mind_bridge: "MINDBridge",
    revision: int | None = None,
) -> None:
    """
    Echo decides whether this exchange is worth explicitly retaining in MIND.

    ``revision`` is that of the corrections when the reply was begun: nothing is
    written when the owner corrected or erased something since.

    This is Echo's own initiative — she chooses what matters, not a mechanical
    log of everything. Only runs when `_should_run_judgment` returns True to
    keep per-response overhead minimal.

    Failures are silent (non-fatal) since this is a best-effort capability.
    """
    if not _should_run_judgment(user_message):
        return

    state_data = state.get()
    name = state_data.get("name") or "a companion without a name yet"

    prompt = (
        f"You are {name}. You just had this exchange:\n\n"
        f"User: {user_message[:500]}\n"
        f"You: {companion_response[:500]}\n\n"
        "Is there anything in this exchange genuinely worth writing to long-term memory? "
        "Something that reveals a pattern, a preference, a specific fact about the user, "
        "or something about your own developing perspective?\n\n"
        "Choose the right type:\n"
        "- SEMANTIC: a fact or concept (user works at X, prefers Y)\n"
        "- EPISODIC: a specific moment or event worth remembering\n"
        "- PROCEDURAL: how something is done or should be done\n"
        "- IDENTITY: something about who you are or how you relate to this person\n"
        "- SCHEMA: a pattern or framework you've noticed\n\n"
        "Return ONLY valid JSON:\n"
        "{\"write\": true, \"content\": \"...\", \"type\": \"SEMANTIC\"}\n"
        "or if nothing worth writing:\n"
        "{\"write\": false, \"content\": \"\", \"type\": \"\"}"
    )

    try:
        resp = llm_post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={
                "model": CONVERSATION_MODEL,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "options": {
                    "temperature": 0.3,   # low for memory judgment — deterministic
                    "top_p": 0.9,
                    "top_k": 40,
                    "num_predict": 200,
                },
            },
            timeout=45,
        )
        resp.raise_for_status()
        raw = resp.json().get("response", "{}")

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            data = json.loads(m.group()) if m else {}

        if data.get("write") and data.get("content"):
            mem_type = str(data.get("type", "SEMANTIC")).upper()
            content = str(data["content"]).strip()
            if content:
                from mindful.memory import corrections, embedding_service
                embedding_service.warm(mind_bridge)
                with (embedding_service.ready(embedding_service.note(content), revision=revision),
                      corrections.get().unchanged_since(revision) as current):
                    if current:
                        mind_bridge.store_self_memory(content, mem_type)

    except Exception as e:
        print(f"[actions] Memory judgment error (non-fatal): {e}")
