"""bounded.py: histories that keep their newest rows.

Called in the transaction that adds a row, so there is nothing to clean up later and
no timer. Only for what nobody misses: never for corrections, for marks of what was
erased, for permissions, or for what is needed to put something back.
"""
from __future__ import annotations

REVISIONS = 100         # self_model_revisions: rows, one for each part that changed. The panel gets 30
TUNINGS = 100           # tuning_log. The panel gets 5
PROPOSALS = 200         # the list of proposals. The files are the owner's and stay
WAITING = 20            # proposals in the folder; with so many unread it writes no more
PRACTICES = 300         # skill_log, besides what can still be put back
SESSIONS = 1000         # session_log
MILESTONES = 1000       # heavy entries in the diary of its body, besides its birth. Light ones fade by time


def keep_newest(c, table: str, rows: int, only: str = "1") -> None:
    """Of the rows for which `only` holds, delete all but the newest. The others are
    not counted and not touched. table and only are never made of anybody's input."""
    c.execute(f"DELETE FROM {table} WHERE ({only}) AND id <= "
              f"(SELECT id FROM {table} WHERE ({only}) ORDER BY id DESC LIMIT 1 OFFSET ?)", (rows,))
