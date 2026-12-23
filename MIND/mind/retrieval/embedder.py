"""
embedder.py — Sentence-transformer embedding wrapper for MIND.

Wraps the `sentence-transformers` library with:
  - A singleton model instance (loaded once, reused across calls)
  - Normalised embedding vectors (unit length, cosine similarity = dot product)
  - JSON serialisation for SQLite storage

Model: all-MiniLM-L6-v2 (default, configurable via MIND_EMBED_MODEL).
  - 384-dimensional output
  - ~90 MB download on first run (one-time, cached by HuggingFace)
  - Strong general-purpose semantic similarity performance
  - Fast inference; suits a local CLI tool

Serialisation: embeddings are stored as JSON arrays of floats in the
`memory_embeddings.embedding` column. This avoids binary BLOB complexity
and remains human-inspectable with standard SQLite tooling.
"""

from __future__ import annotations

import json
import math
import os
import sys
import warnings
from typing import TYPE_CHECKING

# Suppress noisy-but-harmless startup messages from HuggingFace and PyTorch
# before the embedding model is loaded.  Only these specific warning sources
# are silenced; all other warnings remain visible.
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
warnings.filterwarnings("ignore", category=UserWarning, module="huggingface_hub")
warnings.filterwarnings("ignore", category=UserWarning, module="torch")

from mind.core.schema import get_connection

if TYPE_CHECKING:
    pass

# ── Singleton ─────────────────────────────────────────────────────────────────

_embedder_instance = None
_embedder_model_name: str | None = None


def get_embedder():
    """
    Return the singleton SentenceTransformer embedder.

    Loads the model on first call; subsequent calls are instant.
    Prints a one-time notice if the model needs to be downloaded (~90 MB).

    Returns:
        SentenceTransformer: The loaded embedding model.
    """
    global _embedder_instance, _embedder_model_name

    from mind.core.config import get_config
    config = get_config()
    model_name = config.embed_model

    if _embedder_instance is not None and _embedder_model_name == model_name:
        return _embedder_instance

    # Lazy import — sentence-transformers is heavy; only load when needed
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        print(
            "[MIND] ERROR: sentence-transformers is not installed.\n"
            "  Run: pip install sentence-transformers",
            file=sys.stderr,
        )
        sys.exit(1)

    # Detect first-run download
    from pathlib import Path
    cache_root = Path.home() / ".cache" / "huggingface" / "hub"
    model_cache = cache_root / f"models--sentence-transformers--{model_name.replace('/', '--')}"
    if not model_cache.exists():
        print(
            f"[MIND] Downloading embedding model '{model_name}' (~90 MB, one-time)...",
            flush=True,
        )

    _embedder_instance = SentenceTransformer(model_name)
    _embedder_model_name = model_name
    return _embedder_instance


# ── Core functions ─────────────────────────────────────────────────────────────


def embed(text: str) -> list[float]:
    """
    Embed a text string and return a normalised float vector.

    The vector is L2-normalised so cosine similarity reduces to a dot product.

    Args:
        text: The text to embed.

    Returns:
        list[float]: Normalised embedding vector (length = model dimension).
    """
    model = get_embedder()
    vector = model.encode(text, normalize_embeddings=True)
    return vector.tolist()


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """
    Compute cosine similarity between two pre-normalised embedding vectors.

    Because vectors are L2-normalised at embed time, this is simply the
    dot product, clamped to [0.0, 1.0].

    Args:
        a: First embedding vector.
        b: Second embedding vector.

    Returns:
        float: Similarity score in [0.0, 1.0].
    """
    if len(a) != len(b):
        raise ValueError(f"Vector length mismatch: {len(a)} vs {len(b)}")

    dot = sum(x * y for x, y in zip(a, b))
    # Clamp to handle floating-point rounding beyond [-1, 1]
    return max(0.0, min(1.0, dot))


# ── Storage helpers ────────────────────────────────────────────────────────────


def store_embedding(db_path: str, memory_id: int, embedding: list[float]) -> None:
    """
    Serialise and store an embedding vector in the `memory_embeddings` table.

    Uses INSERT OR REPLACE so the call is idempotent for a given memory_id.

    Args:
        db_path: Path to the SQLite database.
        memory_id: The id of the parent memory record.
        embedding: The embedding vector to store.
    """
    serialised = json.dumps(embedding)
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO memory_embeddings (memory_id, embedding) VALUES (?,?)",
                (memory_id, serialised),
            )
    finally:
        conn.close()


def load_embedding(db_path: str, memory_id: int) -> list[float] | None:
    """
    Load and deserialise the embedding for a given memory.

    Args:
        db_path: Path to the SQLite database.
        memory_id: The id of the memory whose embedding to load.

    Returns:
        list[float] or None if no embedding exists for that memory.
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT embedding FROM memory_embeddings WHERE memory_id=?",
            (memory_id,),
        ).fetchone()
        if row is None:
            return None
        return json.loads(row["embedding"])
    finally:
        conn.close()


def get_all_active_embeddings(db_path: str) -> list[tuple[int, list[float]]]:
    """
    Return all embeddings for ACTIVE memories as (memory_id, vector) tuples.

    Used by the retriever and admission gate for batch cosine comparisons.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        list of (memory_id, embedding) tuples for all ACTIVE memories.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT me.memory_id, me.embedding
            FROM memory_embeddings me
            JOIN memories m ON me.memory_id = m.id
            WHERE m.status = 'ACTIVE'
            """,
        ).fetchall()
        return [(row["memory_id"], json.loads(row["embedding"])) for row in rows]
    finally:
        conn.close()
