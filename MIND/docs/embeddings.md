# Embeddings

## Model

**Model:** `all-MiniLM-L6-v2` (from `sentence-transformers`)

**Why this model:**
- 384-dimensional output — compact but highly capable
- Strong semantic similarity performance on general text
- Fast inference without GPU; suitable for a local CLI tool
- ~90 MB download (one-time, cached by HuggingFace)
- Well-tested multilingual generalisation

**Configurable:** Set `MIND_EMBED_MODEL` in `.env` to use a different model.

## Singleton

The model is loaded once via `get_embedder()` and cached as a module-level singleton. Subsequent calls are instant. This avoids the significant startup cost (~1–3 seconds) of reloading the model on every embed call.

## Normalisation

All embeddings are L2-normalised at embed time. This means:
- Vector magnitude ≈ 1.0
- Cosine similarity = dot product (cheaper to compute)
- `cosine_similarity(a, a) == 1.0` exactly

## Serialisation

Embeddings are stored as JSON arrays of floats in `memory_embeddings.embedding`:

```json
[0.0231, -0.1847, 0.0553, ...]
```

This is human-inspectable with standard SQLite tooling (`sqlite3 data/mind.db`), avoids BLOB complexity, and is fast enough for the target scale (hundreds to low thousands of memories).

## Functions

| Function | Description |
|---|---|
| `get_embedder()` | Returns singleton SentenceTransformer; downloads model on first call |
| `embed(text)` | Returns normalised 384-dim `list[float]` |
| `cosine_similarity(a, b)` | Dot product of normalised vectors, clamped to [0, 1] |
| `store_embedding(db_path, memory_id, embedding)` | Serialises and writes to `memory_embeddings` |
| `load_embedding(db_path, memory_id)` | Deserialises and returns `list[float]` or `None` |
| `get_all_active_embeddings(db_path)` | Returns `list[(memory_id, embedding)]` for all ACTIVE memories |
