"""
local_model.py — Local Ollama model helper for MIND.

MIND v2 replaced all cloud LLM calls (Anthropic Haiku) with a local model
served by Ollama. Every module that used to call `anthropic.Anthropic` now
calls `call_reflection_model()` defined here.

The helper is intentionally small, synchronous, and dependency-light so it
can be unit-tested easily via `unittest.mock.patch`:

    @patch("mind.core.local_model.call_reflection_model", return_value="YES")
    def test_something(self, mock_call): ...

Or by patching `requests.post` directly for integration-style tests.
"""

from __future__ import annotations

import sys
from typing import Any

import requests

from mind.core.config import REFLECTION_MODEL, REFLECTION_OLLAMA_URL


def call_reflection_model(
    prompt: str,
    max_tokens: int = 500,
    temperature: float = 0.3,
    model: str | None = None,
    base_url: str | None = None,
    timeout: int = 120,
    system: str | None = None,
) -> str:
    """
    Send a prompt to the local Ollama reflection model and return the response.

    This replaces the prior `anthropic.Anthropic().messages.create(...)` call.
    It is deliberately forgiving: on any network or parse error it returns an
    empty JSON array `"[]"` so downstream JSON parsers short-circuit cleanly
    rather than crashing the reflection pipeline.

    Args:
        prompt: The user prompt text.
        max_tokens: Maximum tokens the model may generate (Ollama `num_predict`).
        temperature: Sampling temperature (0.0 = deterministic, 1.0 = creative).
        model: Override the configured reflection model (default: `REFLECTION_MODEL`).
        base_url: Override the configured Ollama URL (default: `REFLECTION_OLLAMA_URL`).
        timeout: Per-request timeout in seconds.
        system: Optional system prompt, prepended to the user prompt because
                Ollama's `/api/generate` endpoint does not have a dedicated
                system channel.

    Returns:
        str: The model's response text, or "[]" on any failure.
    """
    use_model = model or REFLECTION_MODEL
    use_url = (base_url or REFLECTION_OLLAMA_URL).rstrip("/")

    full_prompt = f"{system}\n\n{prompt}" if system else prompt

    payload: dict[str, Any] = {
        "model": use_model,
        "prompt": full_prompt,
        "stream": False,
        "think": False,  # thinking models would spend max_tokens on hidden reasoning
        "options": {
            "num_predict": max_tokens,
            "temperature": temperature,
        },
    }
    try:
        response = requests.post(
            f"{use_url}/api/generate",
            json=payload,
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json().get("response", "[]")
    except Exception as exc:
        print(f"[reflect] Local model error: {exc}", file=sys.stderr)
        return "[]"
