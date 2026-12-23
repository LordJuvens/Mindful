"""
feeder.py — Document ingestion for the /feed command.

Accepts .txt and .md files, chunks them into ~500-word segments with 50-word
overlapping tails to prevent context loss at chunk boundaries, then runs each
chunk through extraction → admission gates → storage.

Overlap strategy:
  Each chunk ends with the last 50 words of the previous chunk prepended to
  avoid losing context about sentences that span a boundary.

Progress reporting:
  Prints per-chunk status and a final summary to stdout.
"""

from __future__ import annotations

import sys
from pathlib import Path

from mind.memory.extractor import extract
from mind.memory.gates import admit
from mind.memory.store import save_memory

_ALLOWED_EXTENSIONS = {".txt", ".md"}
_CHUNK_WORDS = 500
_OVERLAP_WORDS = 50


def _chunk_text(text: str) -> list[str]:
    """
    Split text into overlapping word-based chunks.

    Each chunk is approximately _CHUNK_WORDS words. The first _OVERLAP_WORDS
    words of each chunk are the last _OVERLAP_WORDS words of the previous chunk
    (except for the first chunk).

    Args:
        text: Full document text.

    Returns:
        list[str]: List of chunk strings.
    """
    words = text.split()
    if not words:
        return []

    chunks: list[str] = []
    step = _CHUNK_WORDS - _OVERLAP_WORDS
    start = 0

    while start < len(words):
        end = start + _CHUNK_WORDS
        chunk_words = words[start:end]
        chunks.append(" ".join(chunk_words))
        if end >= len(words):
            break
        start += step

    return chunks


def feed_file(db_path: str, file_path: str, session_id: int) -> None:
    """
    Ingest a .txt or .md file into the MIND memory store.

    Steps per chunk:
      1. Run extraction (source forced to DOC_EXTRACTED)
      2. Run each candidate through all three admission gates
      3. Store admitted candidates

    Progress is printed to stdout after each chunk.
    Final summary is printed on completion.

    Args:
        db_path: Path to the SQLite database.
        file_path: Path to the file to ingest.
        session_id: Current session id for memory attribution.
    """
    path = Path(file_path)

    if not path.exists():
        print(f"[feed] File not found: {file_path}")
        return

    if path.suffix.lower() not in _ALLOWED_EXTENSIONS:
        print(
            f"[feed] Unsupported file type '{path.suffix}'. "
            f"Only {', '.join(_ALLOWED_EXTENSIONS)} files are accepted."
        )
        return

    try:
        text = path.read_text(encoding="utf-8")
    except Exception as exc:
        print(f"[feed] Could not read file: {exc}")
        return

    chunks = _chunk_text(text)
    if not chunks:
        print("[feed] File appears to be empty.")
        return

    total_stored = 0
    total_rejected = 0
    total_chunks = len(chunks)

    print(f"[feed] Processing '{path.name}' — {total_chunks} chunk(s)...")

    for i, chunk in enumerate(chunks, start=1):
        # Extraction with source forced to DOC_EXTRACTED
        candidates = extract(db_path, f"[document chunk {i}]", chunk)

        # Override source to DOC_EXTRACTED for all extracted candidates
        for c in candidates:
            c["source"] = "DOC_EXTRACTED"

        chunk_stored = 0
        chunk_rejected = 0
        for candidate in candidates:
            admitted = admit(db_path, candidate)
            if admitted is None:
                chunk_rejected += 1
            else:
                save_memory(db_path, admitted, session_id)
                chunk_stored += 1

        total_stored += chunk_stored
        total_rejected += chunk_rejected
        print(f"  Chunk {i}/{total_chunks} — {chunk_stored} stored, {chunk_rejected} rejected")

    print(
        f"\n[feed] Done. {total_chunks} chunk(s) processed. "
        f"{total_stored} memories stored. {total_rejected} rejected."
    )
