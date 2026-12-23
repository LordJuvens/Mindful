"""
needs.py — the Tamagotchi layer: what the pet needs from you, day to day.

Three needs drift down in real time (also while Mindful is closed):

    fullness   — restored by treats
    affection  — restored by petting (for an egg this is "warmth")
    fun        — restored by play

Around them sit the long-term hooks: a treat pouch that refills slowly, a
daily visit streak, a lifetime bond score, and one small daily wish.

Design rules:
  * Kind, not punishing. Nothing dies. While the app is closed needs never
    drop below OFFLINE_FLOOR, so coming back after a holiday means a pet that
    missed you, not a guilt trip.
  * Care earns XP, but only up to CARE_XP_DAILY_CAP per day — growth is a
    matter of days together, not of grinding clicks.
  * Pure SQLite + arithmetic. No model, no GPU.
"""

from __future__ import annotations

import random
import sqlite3
import threading
import time
from datetime import date, timedelta
from typing import Optional

from mindful.core.config import DB_PATH

DECAY_PER_HOUR = {"fullness": 4.0, "affection": 2.5, "fun": 5.0}
OFFLINE_FLOOR = 25.0
OFFLINE_GAP_S = 180            # a gap longer than this means the app was closed
TREAT_MAX = 5
TREAT_REFILL_S = 20 * 60
CARE_XP_DAILY_CAP = 120
WISH_REWARD_XP = 40
WISH_REWARD_BOND = 5

# action -> (need, gain, xp, bond)
ACTIONS = {
    "pet":  ("affection", 4.0, 1, 1),
    "feed": ("fullness", 25.0, 4, 1),
    "play": ("fun", 18.0, 3, 1),
}

# kind -> (target, text for a hatched pet, text for an egg)
WISHES = {
    "pet":  (8, "wants a good long stroke", "wants to be kept warm"),
    "feed": (2, "is craving a couple of treats", None),
    "play": (2, "wants to play a couple of rounds", None),
    "chat": (3, "wants to hear about your day", None),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS needs (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    fullness REAL, affection REAL, fun REAL, updated_at REAL,
    treats INTEGER, treats_at REAL,
    streak INTEGER, best_streak INTEGER, last_day TEXT, bond INTEGER,
    wish_day TEXT, wish_kind TEXT, wish_progress INTEGER, wish_done INTEGER,
    care_xp_day TEXT, care_xp_today INTEGER
)
"""


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


class Needs:
    def __init__(self, state=None, db_path: str = DB_PATH):
        self._state = state
        self._db = db_path
        self._lock = threading.RLock()
        with self._conn() as c:
            c.execute(_SCHEMA)
            if c.execute("SELECT 1 FROM needs WHERE id=1").fetchone() is None:
                now = time.time()
                c.execute(
                    "INSERT INTO needs VALUES (1,70,60,60,?,3,?,0,0,NULL,0,NULL,NULL,0,0,NULL,0)",
                    (now, now),
                )
        self.events: list[dict] = []   # one-shot notices for the UI (streak, wish done)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def _is_egg(self) -> bool:
        try:
            return not bool(self._state.is_hatched)
        except Exception:
            return False

    def _xp(self, points: int, reason: str) -> None:
        if self._state is None or points <= 0:
            return
        try:
            self._state.add_xp(points, reason=reason)
        except Exception as e:
            print(f"[needs] xp award failed (non-fatal): {e}")

    # ── Lazy simulation: bring the row up to "now" ───────────────────────────

    def _advance(self, c: sqlite3.Connection) -> dict:
        r = dict(c.execute("SELECT * FROM needs WHERE id=1").fetchone())
        now = time.time()
        gap = max(0.0, now - (r["updated_at"] or now))
        offline = gap > OFFLINE_GAP_S
        for need, rate in DECAY_PER_HOUR.items():
            v = r[need] - rate * gap / 3600.0
            if offline:
                v = max(v, min(r[need], OFFLINE_FLOOR))
            r[need] = _clamp(v)
        r["updated_at"] = now

        if r["treats"] < TREAT_MAX:
            earned = int((now - r["treats_at"]) // TREAT_REFILL_S)
            if earned > 0:
                r["treats"] = min(TREAT_MAX, r["treats"] + earned)
                r["treats_at"] += earned * TREAT_REFILL_S
        else:
            r["treats_at"] = now

        today = date.today().isoformat()
        if r["last_day"] != today:
            yesterday = (date.today() - timedelta(days=1)).isoformat()
            r["streak"] = (r["streak"] or 0) + 1 if r["last_day"] == yesterday else 1
            r["best_streak"] = max(r["best_streak"] or 0, r["streak"])
            r["last_day"] = today
            r["treats"] = min(TREAT_MAX, r["treats"] + 2)
            bonus = 10 * min(r["streak"], 7)
            self._xp(bonus, f"streak:{r['streak']}")
            self.events.append({"kind": "streak", "streak": r["streak"], "xp": bonus})
        if r["wish_day"] != today:
            kinds = ["pet"] if self._is_egg() else list(WISHES)
            r["wish_kind"] = random.Random(today).choice(kinds)
            r["wish_day"], r["wish_progress"], r["wish_done"] = today, 0, 0
        if r["care_xp_day"] != today:
            r["care_xp_day"], r["care_xp_today"] = today, 0
        return r

    def _save(self, c: sqlite3.Connection, r: dict) -> None:
        cols = [k for k in r if k != "id"]
        c.execute(
            f"UPDATE needs SET {', '.join(k + '=?' for k in cols)} WHERE id=1",
            [r[k] for k in cols],
        )

    def _wish_step(self, r: dict, kind: str) -> None:
        if r["wish_done"] or r["wish_kind"] != kind:
            return
        r["wish_progress"] += 1
        if r["wish_progress"] >= WISHES[kind][0]:
            r["wish_done"] = 1
            r["bond"] += WISH_REWARD_BOND
            self._xp(WISH_REWARD_XP, "wish")
            self.events.append({"kind": "wish_done", "xp": WISH_REWARD_XP})

    # ── Public API ───────────────────────────────────────────────────────────

    def care(self, action: str) -> dict:
        """Apply a care action. Returns {'ok', 'reason'?, ...snapshot}."""
        if action not in ACTIONS:
            return {"ok": False, "reason": "unknown action", **self.snapshot()}
        need, gain, xp, bond = ACTIONS[action]
        with self._lock, self._conn() as c:
            r = self._advance(c)
            if action == "feed":
                if r["treats"] <= 0:
                    self._save(c, r)
                    return {"ok": False, "reason": "no treats", **self._shape(r)}
                if r["treats"] == TREAT_MAX:
                    r["treats_at"] = time.time()
                r["treats"] -= 1
            r[need] = _clamp(r[need] + gain)
            r["bond"] += bond
            room = CARE_XP_DAILY_CAP - r["care_xp_today"]
            award = max(0, min(xp, room))
            r["care_xp_today"] += award
            self._wish_step(r, action)
            self._save(c, r)
        self._xp(award, f"care:{action}")
        return {"ok": True, "xp": award, **self._shape(r)}

    def note(self, kind: str) -> None:
        """Count a non-care event (e.g. a chat message) toward the daily wish."""
        with self._lock, self._conn() as c:
            r = self._advance(c)
            self._wish_step(r, kind)
            self._save(c, r)

    def snapshot(self) -> dict:
        with self._lock, self._conn() as c:
            r = self._advance(c)
            self._save(c, r)
        return self._shape(r)

    def _shape(self, r: dict) -> dict:
        egg = self._is_egg()
        feeling = self._feeling(r, egg)
        target, text, egg_text = WISHES[r["wish_kind"]]
        events, self.events = self.events, []
        return {
            "fullness": round(r["fullness"]),
            "affection": round(r["affection"]),
            "fun": round(r["fun"]),
            "is_egg": egg,
            "feeling": feeling,
            "treats": r["treats"],
            "treat_max": TREAT_MAX,
            "next_treat_s": None if r["treats"] >= TREAT_MAX
            else max(0, int(TREAT_REFILL_S - (time.time() - r["treats_at"]))),
            "streak": r["streak"],
            "best_streak": r["best_streak"],
            "bond": r["bond"],
            "care_xp_left": max(0, CARE_XP_DAILY_CAP - r["care_xp_today"]),
            "wish": {
                "kind": r["wish_kind"],
                "text": (egg_text or text) if egg else text,
                "progress": min(r["wish_progress"], target),
                "target": target,
                "done": bool(r["wish_done"]),
                "reward_xp": WISH_REWARD_XP,
            },
            "events": events,
        }

    @staticmethod
    def _feeling(r: dict, egg: bool) -> str:
        if egg:
            return "cold" if r["affection"] < 30 else "warm" if r["affection"] > 65 else "resting"
        low = min(("fullness", "affection", "fun"), key=lambda k: r[k])
        if r[low] < 25:
            return {"fullness": "hungry", "affection": "lonely", "fun": "bored"}[low]
        if all(r[k] > 65 for k in ("fullness", "affection", "fun")):
            return "happy"
        return "content"

    def prompt_line(self) -> str:
        """One sentence for the system prompt so its words match its body."""
        s = self.snapshot()
        if s["is_egg"]:
            return ""
        words = {
            "hungry": "You are hungry and it colours your mood a little.",
            "lonely": "You have been missing attention and are glad of company.",
            "bored": "You are restless and would love to play.",
            "happy": "You are well fed, well loved and in bright spirits.",
            "content": "You feel settled and comfortable.",
        }
        return words.get(s["feeling"], "")


_instance: Optional[Needs] = None


def init(state) -> Needs:
    global _instance
    _instance = Needs(state)
    return _instance


def get() -> Optional[Needs]:
    return _instance
