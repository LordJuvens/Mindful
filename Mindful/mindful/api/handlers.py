"""
handlers.py — Event handlers for the Mindful API.

Utility functions used by the FastAPI routes for common operations.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional


def format_state_for_frontend(state_data: dict) -> dict:
    """
    Format companion state data for frontend consumption.

    Ensures all fields have safe defaults for the JS layer.

    Args:
        state_data: Raw dict from CompanionState.get().

    Returns:
        dict: Cleaned, frontend-ready state dict.
    """
    return {
        "species": state_data.get("species") or "egg",
        "name": state_data.get("name") or "?",
        "fatigue": int(state_data.get("fatigue", 0)),
        "mood": state_data.get("mood", "curious"),
        "is_hatched": bool(state_data.get("is_hatched", 0)),
        "session_count": int(state_data.get("session_count", 0)),
        "hatch_date": state_data.get("hatch_date"),
    }


def make_event(
    event_type: str,
    content: str,
    reason: str = "",
    extra: Optional[dict] = None,
) -> dict:
    """
    Build a standard event dict for the SSE stream.

    Args:
        event_type: One of SILENT, OBSERVE, MUSE, TIRED, SLEEP, HATCH, REFLECT.
        content: Message content to display.
        reason: Internal reason note (not shown to user).
        extra: Additional fields to merge (e.g. species, name for HATCH).

    Returns:
        dict: Event dict ready for JSON serialisation.
    """
    event = {
        "type": event_type,
        "content": content,
        "reason": reason,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        event.update(extra)
    return event


def clamp_fatigue(value: int) -> int:
    """Clamp fatigue value to 0-100 range."""
    return max(0, min(100, value))


def mood_from_fatigue(fatigue: int) -> str:
    """
    Derive a mood label from current fatigue level.

    Args:
        fatigue: Integer 0-100.

    Returns:
        str: Mood label.
    """
    if fatigue >= 80:
        return "tired"
    elif fatigue >= 60:
        return "restless"
    elif fatigue >= 40:
        return "pensive"
    elif fatigue >= 20:
        return "content"
    else:
        return "curious"
