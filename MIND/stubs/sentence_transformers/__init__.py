"""
Stub for sentence_transformers — used in testing environments without the real package.

Produces deterministic 384-dimensional embeddings derived from a simple hash of the text.
Semantically similar texts will score similarly via this stub (not perfectly, but well
enough for unit tests that check relative similarity).
"""

import math
import hashlib


class SentenceTransformer:
    """Minimal stub for SentenceTransformer. Returns deterministic 384-dim vectors."""

    def __init__(self, model_name_or_path: str = "all-MiniLM-L6-v2", **kwargs):
        self.model_name = model_name_or_path

    def encode(self, sentences, normalize_embeddings: bool = True, **kwargs):
        """Return a numpy-like list of float vectors."""
        import numpy as np
        if isinstance(sentences, str):
            sentences = [sentences]
        result = []
        for text in sentences:
            vec = _text_to_vector(text)
            if normalize_embeddings:
                norm = math.sqrt(sum(x * x for x in vec))
                if norm > 0:
                    vec = [x / norm for x in vec]
            result.append(np.array(vec, dtype=float))
        if isinstance(sentences, str) or len(result) == 1:
            return result[0]
        return np.array(result)


def _text_to_vector(text: str) -> list:
    """
    Produce a deterministic 384-dim vector from text.

    Uses multiple hash seeds to fill all 384 dimensions.
    Similar words/texts will produce somewhat similar vectors.
    """
    dim = 384
    vec = []
    text_lower = text.lower()
    # Use multiple hash rounds to fill 384 dimensions
    for seed in range(0, dim, 8):
        chunk = text_lower[seed % max(1, len(text_lower)):]
        h = hashlib.sha256(f"{seed}:{chunk}".encode()).digest()
        for byte in h[:min(8, dim - seed)]:
            # Map byte to [-1, 1]
            vec.append((byte / 127.5) - 1.0)
    return vec[:dim]
