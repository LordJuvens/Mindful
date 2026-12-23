"""
stub_setup.py — Install stub modules before any imports touch the real packages.

Import this at the top of every test file:
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'stubs'))
    from mind.tests.stub_setup import install_stubs
    install_stubs()

This replaces `sentence_transformers` in sys.modules with a lightweight stub
that doesn't require network access or GPU.

MIND v2 is fully local: there is no longer any Anthropic SDK dependency.
A leftover `anthropic` stub is kept in `stubs/` purely as a safety net so old
pytest invocations that still reference `@patch("...anthropic...")` won't error
out at import time; no production code imports it any more.
"""

import os
import sys


def install_stubs() -> None:
    """Add stubs directory to sys.path so stub packages shadow real ones."""
    stubs_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "stubs")
    )
    mind_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..")
    )
    # stubs must come before any real package paths
    if stubs_dir not in sys.path:
        sys.path.insert(0, stubs_dir)
    if mind_dir not in sys.path:
        sys.path.insert(0, mind_dir)

    # Force re-import from stubs if already loaded
    for mod in ("sentence_transformers", "anthropic"):
        if mod in sys.modules:
            del sys.modules[mod]
        # Also clear sub-modules
        for key in list(sys.modules.keys()):
            if key.startswith(mod + "."):
                del sys.modules[key]


def setup_env() -> None:
    """Configure the test environment for MIND's local-only runtime."""
    # Legacy variable kept only so any leftover reference in tests doesn't
    # blow up; nothing in production code reads it any more.
    os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-stub-do-not-use")
    os.environ.setdefault("MIND_DB_PATH", ":memory:")
    os.environ.setdefault("MIND_MODEL", "qwen3.5:4b")
    os.environ.setdefault("MIND_REFLECTION_MODEL", "qwen3.5:4b")
    os.environ.setdefault("MIND_OLLAMA_URL", "http://127.0.0.1:11434")
    os.environ.setdefault("MIND_EMBED_MODEL", "all-MiniLM-L6-v2")

    # Reset the config singleton so it picks up the test env
    try:
        import mind.core.config as _cfg
        _cfg._config = None
    except ImportError:
        pass
