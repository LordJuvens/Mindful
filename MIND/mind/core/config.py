"""
config.py — Central configuration loader for MIND.

Reads all settings from environment variables (via python-dotenv).
Exposes a single `Config` dataclass that every other module imports.
Call `load_config()` once at startup; subsequent calls return the same instance.

MIND v2 (local-only): all LLM calls are served by a local Ollama instance.
There is no cloud dependency — ANTHROPIC_API_KEY is no longer required or used.

Never hardcode values here — all defaults live in this file as fallbacks only.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Load .env file if present (silently ignored if missing)
load_dotenv()


# ── Local reflection model (Ollama) ──────────────────────────────────────────
#
# These module-level constants mirror the per-request defaults used by
# `call_reflection_model()`. They are defined here so any module can import
# them without pulling in the whole Config dataclass, and so tests can patch
# them easily.
REFLECTION_MODEL = os.getenv("MIND_REFLECTION_MODEL", "qwen3.5:4b")
REFLECTION_OLLAMA_URL = os.getenv("MIND_OLLAMA_URL", "http://127.0.0.1:11434")


@dataclass(frozen=True)
class Config:
    """Immutable configuration derived from environment variables."""

    db_path: str
    model: str
    top_k: int
    decay_rate_base: float
    session_log: bool
    embed_model: str
    reflection_model: str
    reflection_ollama_url: str

    @property
    def db_dir(self) -> Path:
        """Return the directory containing the database file."""
        return Path(self.db_path).parent


def _parse_bool(value: str) -> bool:
    """Parse a string boolean value ('true'/'false', '1'/'0', 'yes'/'no')."""
    return value.strip().lower() in ("true", "1", "yes", "on")


def load_config() -> Config:
    """
    Load and validate configuration from environment variables.

    All variables fall back to documented defaults. MIND no longer requires
    an ANTHROPIC_API_KEY — local reflection via Ollama replaces all cloud
    LLM calls. Any legacy ANTHROPIC_API_KEY in the environment is ignored.

    Returns:
        Config: Validated, immutable configuration instance.
    """
    db_path = os.environ.get("MIND_DB_PATH", "./data/mind.db").strip()
    # `model` is retained for backward compatibility with callers that
    # expect a model string; it now names the local reflection model.
    model = os.environ.get(
        "MIND_MODEL",
        os.environ.get("MIND_REFLECTION_MODEL", "qwen3.5:4b"),
    ).strip()
    top_k = int(os.environ.get("MIND_TOP_K", "5"))
    decay_rate_base = float(os.environ.get("MIND_DECAY_RATE_BASE", "0.1"))
    session_log = _parse_bool(os.environ.get("MIND_SESSION_LOG", "true"))
    embed_model = os.environ.get("MIND_EMBED_MODEL", "all-MiniLM-L6-v2").strip()
    reflection_model = os.environ.get("MIND_REFLECTION_MODEL", "qwen3.5:4b").strip()
    reflection_ollama_url = os.environ.get(
        "MIND_OLLAMA_URL", "http://127.0.0.1:11434"
    ).strip()

    # Ensure the data directory exists
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    return Config(
        db_path=db_path,
        model=model,
        top_k=top_k,
        decay_rate_base=decay_rate_base,
        session_log=session_log,
        embed_model=embed_model,
        reflection_model=reflection_model,
        reflection_ollama_url=reflection_ollama_url,
    )


# Module-level singleton — populated on first call to get_config()
_config: Config | None = None


def get_config() -> Config:
    """
    Return the global Config singleton.

    Loads from environment on first call; subsequent calls are free.
    Safe to call from any module without worrying about re-loading .env.

    Returns:
        Config: The global configuration instance.
    """
    global _config
    if _config is None:
        _config = load_config()
    return _config
