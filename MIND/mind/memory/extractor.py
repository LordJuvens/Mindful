"""
extractor.py — LLM-powered memory extraction from conversation exchanges.

After each user+assistant exchange, `extract()` sends the pair to the local
reflection model and returns a list of candidate memory dicts for admission
gate processing.

Extraction prompt design:
  - Stored in the `procedural` table under name="extraction_prompt"
  - Seeded on first call if absent (procedural seeding pattern)
  - Reading from DB on every call means manual edits take effect immediately
    without code changes — this is the V3 self-improvement hook point

Error handling:
  - Malformed JSON from the model → log to stderr, return []
  - API errors → log to stderr, return []
  - Empty response → return []
  Never crash the main loop due to extraction failure.

TODO V3: procedural self-modification — humans can edit the extraction prompt
         via /audit or direct DB edit; the system monitors its own performance.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from mind.core.local_model import call_reflection_model
from mind.core.schema import get_connection

# ── Default extraction prompt ─────────────────────────────────────────────────

_DEFAULT_EXTRACTION_PROMPT = """\
You are a memory extraction system. Given a conversation exchange, identify information worth remembering in future sessions.

Return a JSON array only. No preamble, no explanation, no markdown fences.

Each item must have:
- "type": one of EPISODIC, SEMANTIC, SCHEMA
- "source": one of USER_STATED, DOC_EXTRACTED, SYSTEM_INFERRED
- "content": the memory as a clear, self-contained statement
- "confidence": float 0.0-1.0

Rules:
- Only extract things likely to matter in a future session
- Ignore passing mentions with no downstream relevance
- USER_STATED: user said it explicitly → confidence 0.7-1.0
- SYSTEM_INFERRED: you concluded it → confidence 0.3-0.6
- DOC_EXTRACTED: came from a fed document → confidence 0.8-1.0
- If nothing is worth remembering, return []\
"""

_PROCEDURAL_NAME = "extraction_prompt"


# ── Procedural seeding ────────────────────────────────────────────────────────


def _seed_extraction_prompt(db_path: str) -> None:
    """
    Insert the default extraction prompt into the procedural table if absent.

    Idempotent — if a row with name='extraction_prompt' already exists, no-op.

    Args:
        db_path: Path to the SQLite database.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            exists = conn.execute(
                "SELECT 1 FROM procedural WHERE name=?", (_PROCEDURAL_NAME,)
            ).fetchone()
            if exists:
                return
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO procedural (name, content, version, last_modified) VALUES (?,?,1,?)",
                (_PROCEDURAL_NAME, _DEFAULT_EXTRACTION_PROMPT, now),
            )
    finally:
        conn.close()


def _load_extraction_prompt(db_path: str) -> str:
    """
    Load the extraction prompt from the procedural table.

    Always reads from DB so that manual edits take effect immediately.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        str: The extraction prompt text.
    """
    _seed_extraction_prompt(db_path)
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT content FROM procedural WHERE name=?", (_PROCEDURAL_NAME,)
        ).fetchone()
        return row["content"] if row else _DEFAULT_EXTRACTION_PROMPT
    finally:
        conn.close()


# ── Public API ─────────────────────────────────────────────────────────────────


def extract(
    db_path: str,
    user_message: str,
    assistant_response: str,
) -> list[dict]:
    """
    Extract candidate memories from a single user+assistant exchange.

    Sends the exchange to the local reflection model with the extraction
    prompt and parses the JSON array response. Handles errors gracefully —
    never raises.

    Args:
        db_path: Path to the SQLite database (for loading the procedural prompt).
        user_message: The user's message text.
        assistant_response: The assistant's response text.

    Returns:
        list[dict]: Candidate memory dicts, each with keys:
                    type, source, content, confidence.
                    Empty list on any error or if nothing extracted.
    """
    extraction_prompt = _load_extraction_prompt(db_path)

    exchange_text = (
        f"USER: {user_message}\n\nASSISTANT: {assistant_response}"
    )

    try:
        raw = call_reflection_model(
            exchange_text,
            max_tokens=1024,
            system=extraction_prompt,
        ).strip()
    except Exception as exc:
        print(f"[MIND] Extraction model error: {exc}", file=sys.stderr)
        return []

    # Strip accidental markdown fences if model adds them
    if raw.startswith("```"):
        lines = raw.splitlines()
        # Remove first and last fence lines
        raw = "\n".join(
            line for line in lines
            if not line.startswith("```")
        )

    try:
        candidates = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"[MIND] Extraction JSON parse error: {exc}\nRaw: {raw[:200]}", file=sys.stderr)
        return []

    if not isinstance(candidates, list):
        print(
            f"[MIND] Extraction returned non-list JSON: {type(candidates).__name__}",
            file=sys.stderr,
        )
        return []

    # Validate each candidate has required fields; drop malformed entries silently
    valid: list[dict] = []
    required_keys = {"type", "source", "content", "confidence"}
    for item in candidates:
        if not isinstance(item, dict):
            continue
        if not required_keys.issubset(item.keys()):
            continue
        if item.get("type") not in {"EPISODIC", "SEMANTIC", "SCHEMA"}:
            continue
        if item.get("source") not in {"USER_STATED", "DOC_EXTRACTED", "SYSTEM_INFERRED"}:
            continue
        try:
            item["confidence"] = float(item["confidence"])
        except (TypeError, ValueError):
            continue
        valid.append(item)

    return valid
