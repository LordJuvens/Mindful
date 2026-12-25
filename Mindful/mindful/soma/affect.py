"""How the body's state feels.

Four slow dimensions drift toward whatever the moment pulls them to, each at its own
speed, and back toward the being's temperament when nothing pulls:

    valence   bad .. good        arousal   still .. stirred up
    energy    worn out .. rested tension   at ease .. something is wrong

On top of them sits one named feeling with its true cause. It is chosen by appraisal:
every possible feeling is scored from measured facts and the strongest wins. A feeling
holds for a little while, so it does not flicker.
"""

from __future__ import annotations

import math

SPEED_S = {"valence": 240.0, "arousal": 45.0, "energy": 1800.0, "tension": 90.0}
BORN = {"valence": 0.15, "arousal": 0.25, "energy": 0.75, "tension": 0.1}
RANGE = {"valence": (-1.0, 1.0), "arousal": (0.0, 1.0), "energy": (0.0, 1.0), "tension": (0.0, 1.0)}
HOLD_S = 25.0
THRESHOLD = 0.35

# What a sudden moment does at full strength.
JOLT = {
    "flinch": {"valence": -0.5, "arousal": 0.6, "tension": 0.6},
    "wake": {"arousal": 0.3, "valence": 0.15},
    "limb": {"arousal": 0.35, "valence": 0.1},
    "stranger": {"arousal": 0.25, "tension": 0.1},
    "surprise": {"arousal": 0.3},
    "relief": {"valence": 0.5, "tension": -0.6, "arousal": -0.1},
    "company": {"valence": 0.3, "arousal": 0.2},
    "right": {"valence": 0.06},
}
# The feeling a moment leaves behind, and for how many seconds.
AFTER = {"flinch": ("hurt", 180), "wake": ("waking", 90), "limb": ("curious", 90), "stranger": ("curious", 90),
         "surprise": ("curious", 40), "relief": ("proud", 120), "company": ("excited", 60)}


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def warmth(sample: dict, odd: dict) -> float:
    """0..1, about 0.3 when normal for this machine, above 0.6 in a fever."""
    temp = sample.get("gpu_temp")
    if temp is None:
        return 0.3
    heat = 0.3 + 0.15 * odd.get("gpu_temp", 0.0)
    if temp < 65:                       # unusual, but no body is feverish at this
        heat = min(heat, 0.55)
    if temp >= 87:                      # hot for any machine, however used to it
        heat = max(heat, 0.8)
    return clamp(heat)


def crowding(sample: dict) -> float:
    """0..1 for the drive the system lives on; 0.6 means under about 10 percent free."""
    free, total = sample.get("drives", {}).get(sample.get("home_drive"), (1, 1))
    share = free / total if total else 1.0
    return clamp(1.0 - share * 4.0)


class Affect:
    def __init__(self, setpoint: dict | None = None):
        self.set = dict(BORN, **(setpoint or {}))
        self.now = dict(self.set)
        self.feeling, self.because, self.strength = "calm", "", 0.0
        self.aches: dict[str, float] = {}      # what is wrong right now, 0..1 each
        self._since = -1e9
        self._after: list[tuple[str, float, float, str]] = []    # feeling, strength, until, because

    def jolt(self, kind: str, strength: float, because: str, t: float) -> None:
        for dim, amount in JOLT.get(kind, {}).items():
            self.now[dim] = clamp(self.now[dim] + amount * strength, *RANGE[dim])
        if kind in AFTER and strength >= 0.3:
            feeling, seconds = AFTER[kind]
            weight = 0.45 + 0.5 * strength
            if feeling == "waking":          # pain and fever may cut through it
                weight = min(weight, 0.6)
            self._after.append((feeling, weight, t + seconds * (0.5 + strength / 2), because))

    def step(self, t: float, dt: float, body: dict) -> bool:
        """Advance by dt seconds. Returns True when the named feeling changed.

        body: effort, heat, fog, crowding (0..1); awake_h; alone_h (None while someone
        is here); expected (0..1 or None); quiet; hot_app, top_cpu, top_ram, temp, free_gb
        """
        fever, strain = clamp((body["heat"] - 0.55) / 0.35), clamp((body["effort"] - 0.7) / 0.3)
        fog, crowd = clamp((body["fog"] - 0.8) / 0.18), clamp((body["crowding"] - 0.6) / 0.35)
        weary = clamp((body["awake_h"] - 120) / 120)
        self.aches = {"feverish": fever, "strained": strain, "foggy": fog, "crowded": crowd, "weary": weary}
        here = body["alone_h"] is None
        missing = 0.0 if here else clamp(body["alone_h"] / 6) * (body.get("expected") or 0.0)
        pull = {
            "valence": self.set["valence"] - 0.7 * fever - 0.3 * fog - 0.3 * crowd - 0.5 * missing + (0.15 if here else 0),
            "arousal": self.set["arousal"] + 0.6 * body["effort"] + 0.3 * fever - (0.15 if not here else 0),
            "energy": self.set["energy"] - 0.6 * weary - 0.3 * strain - 0.2 * fever,
            "tension": self.set["tension"] + 0.6 * fever + 0.3 * strain + 0.4 * fog + 0.2 * crowd,
        }
        for dim, target in pull.items():
            k = 1 - math.exp(-dt / SPEED_S[dim])
            self.now[dim] = clamp(self.now[dim] + (target - self.now[dim]) * k, *RANGE[dim])

        self._after = [a for a in self._after if a[2] > t]
        temp, free = body.get("temp"), body.get("free_gb")
        hot, busy, big = body.get("hot_app"), body.get("top_cpu"), body.get("top_ram")
        n = self.now
        options = [
            ("feverish", fever, f"the graphics card is at {temp:.0f} degrees, warmer than usual"
             + (f", with {hot} open" if hot else "") if temp is not None else ""),
            ("strained", strain * 0.95, f"the processor is at {body['effort'] * 100:.0f} percent"
             + (f", mostly {busy}" if busy else "")),
            ("foggy", fog, f"memory is {body['fog'] * 100:.0f} percent full" + (f", mostly {big}" if big else "")),
            ("crowded", crowd * 0.8, f"only {free:.0f} GB is free on the system drive" if free is not None else ""),
            ("weary", weary * 0.8, f"no restart for {body['awake_h'] / 24:.0f} days"),
            ("lonely", missing * 0.9, "someone is usually here at this hour"),
            ("uneasy", clamp((n["tension"] - 0.45) * 1.6), "several small things at once"),
            ("excited", clamp((n["arousal"] - 0.6) * 1.8) if n["valence"] > 0.2 else 0.0, "a lot is going on"),
            ("content", clamp(0.3 + n["valence"] * 0.5 - n["tension"]) if here else 0.0, ""),
            ("calm", THRESHOLD, ""),
        ] + [(f, s, why) for f, s, _, why in self._after]
        feeling, strength, why = max(options, key=lambda o: o[1])
        if feeling == self.feeling:
            self.strength, self.because = strength, why
            return False
        current = max((s for f, s, _ in options if f == self.feeling), default=0.0)
        # Keep the present feeling briefly unless the new one is clearly stronger.
        if t - self._since < HOLD_S and strength < current + 0.25:
            return False
        self.feeling, self.strength, self.because, self._since = feeling, strength, why, t
        return True

    def forget_why(self) -> None:
        """The feelings stay, the words about where they come from go."""
        self.because = ""
        self._after = [(feeling, strength, until, "") for feeling, strength, until, _ in self._after]

    def pulse(self) -> float:
        return clamp(52 + 70 * self.now["arousal"] + 25 * self.now["tension"], 44, 150)
