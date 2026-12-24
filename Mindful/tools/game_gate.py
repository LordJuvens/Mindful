"""
game_gate.py: may a benchmark go on right now? A prototype, not connected to anything.

judge() gets everything as data and looks at nothing itself: no windows, processes,
graphics card, clock or files. It answers "clear", "unsafe" or "unknown", with
reasons. Only "clear" may go on, and only until `Verdict.until`.

It can't see a game that isn't on the list, hardly loads the card and isn't in
front. Only the owner's agreement covers that. See docs/game_gate.md.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields

CLEAR, UNSAFE, UNKNOWN = "clear", "unsafe", "unknown"

# Seconds, all on one clock that never goes back, such as time.monotonic(). Also the
# starting times of processes: whoever collects them has to convert them.
MAX_AGE = 2.0
MAX_GRANT = 3600.0

# The same cutoffs as in model_quality_live.py.
CPU_LIMIT = 65.0                    # % of the whole processor
RAM_FREE_MIB = 4096.0
OTHER_GPU_LIMIT = 25.0              # %, all other programs together, with what no program accounts for
GPU_MISMATCH = 15.0                 # %, between the whole card and all programs together, either way

SAFE_FOREGROUND = frozenset(("explorer.exe", "windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "openconsole.exe"))
MODEL_SERVERS = frozenset(("ollama.exe", "ollama_llama_server.exe", "ollama_runner.exe", "llama-server.exe"))
# Windows' own notification state. Only the first is fine; any other word is unknown.
NOTIFICATIONS_FINE = "accepts_notifications"
NOTIFICATIONS_VETO = frozenset(("busy", "d3d_fullscreen", "presentation"))


@dataclass(frozen=True)
class Agreement:
    """The owner says: nothing else runs, and I leave the PC alone until then."""
    exclusive_idle: bool
    granted: float
    expires: float
    revoked: bool


@dataclass(frozen=True)
class Reading:
    at: float                       # when looking began, not when it was done
    value: object


@dataclass(frozen=True)
class Process:
    """Number and starting time together say which one it is. A number is used again."""
    pid: int
    started: float
    name: str


@dataclass(frozen=True)
class Foreground:
    process: Process
    fullscreen: bool
    desktop: bool = False           # Windows' own desktop or taskbar, which covers the screen too


@dataclass(frozen=True)
class Load:
    pid: int
    started: float
    percent: float


@dataclass(frozen=True)
class Sample:
    """Each is a Reading. What couldn't be read is None, never a guess."""
    cpu: Reading | None             # %
    ram_free_mib: Reading | None
    gpu: Reading | None             # %, the whole card
    gpu_by_process: Reading | None  # tuple of Load, one for each program
    inventory: Reading | None       # tuple of Process: all of them
    foreground: Reading | None      # Foreground
    notification: Reading | None    # a word
    model_users: Reading | None     # tuple of (pid, started): who is asking any model server something


@dataclass(frozen=True)
class Verdict:
    state: str
    reasons: tuple = ()             # never names of programs
    until: float | None = None      # only when clear

    def allows(self, now) -> bool:
        """Doesn't know of an agreement that was taken back since. Judge anew before
        each step that could disturb the owner."""
        return self.state == CLEAR and _number(now) and _number(self.until) and now < self.until

    def __bool__(self):
        raise TypeError("a verdict is not a yes or no; use allows(now)")


def _number(value, low=-math.inf, high=math.inf) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def _identity(value) -> bool:
    return type(value) is tuple and len(value) == 2 and type(value[0]) is int and value[0] >= 0 and _number(value[1])


def _name(value) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable() and not set(value) & set('/\\:"')


def _process(value) -> bool:
    return isinstance(value, Process) and _identity((value.pid, value.started)) and _name(value.name)


def judge(sample, agreement, watched, own, now, servers=()) -> Verdict:
    """watched: names of games, like "game.exe". own: (pid, started) of what the
    benchmark itself started. servers: the same, of the model server that the benchmark
    asks, with its helpers. That they belong together is taken on trust. Unsafe goes before unknown, and all reasons are given."""
    try:
        unsafe, unknown, until = _judge(sample, agreement, watched, own, now, servers)
    except Exception:
        return Verdict(UNKNOWN, ("the data can't be judged",))
    if unsafe or unknown:
        return Verdict(UNSAFE if unsafe else UNKNOWN, (*unsafe, *unknown))
    return Verdict(CLEAR, (), until)


def _judge(sample, agreement, watched, own, now, servers) -> tuple:
    unsafe, unknown = [], []
    if not _number(now):
        return [], ["the time now is no number"], None

    # The owner
    if agreement is None:
        unsafe.append("the owner gave no agreement")
    elif not (isinstance(agreement, Agreement) and _number(agreement.granted) and _number(agreement.expires)
              and agreement.granted < agreement.expires and type(agreement.revoked) is bool and type(agreement.exclusive_idle) is bool):
        unknown.append("the agreement makes no sense")
    else:
        if agreement.revoked:
            unsafe.append("the agreement was taken back")
        if not agreement.exclusive_idle:
            unsafe.append("the agreement doesn't say that the PC is idle")
        if now >= agreement.expires:
            unsafe.append("the agreement has expired")
        if now < agreement.granted:
            unknown.append("the agreement is from the future")
        if agreement.expires - agreement.granted > MAX_GRANT:
            unsafe.append("the agreement is for too long")

    # What was given to judge with
    if not (isinstance(watched, (set, frozenset, tuple, list)) and watched
            and all(_name(n) and n.lower().endswith(".exe") and len(n) > 4 for n in watched)):
        unknown.append("the list of games is empty or malformed")
        watched = ()
    games = {n.casefold() for n in watched}
    if not (isinstance(own, (set, frozenset, tuple, list)) and all(map(_identity, own))):
        unknown.append("the benchmark's own processes are malformed")
        own = ()
    if not (isinstance(servers, (set, frozenset, tuple, list)) and all(map(_identity, servers))):
        unknown.append("the benchmark's model server is malformed")
        servers = ()
    own, servers = set(own), set(servers)
    if not isinstance(sample, Sample):
        return unsafe, [*unknown, "there is no sample"], None
    values, times = {}, []
    for field in fields(Sample):
        reading = getattr(sample, field.name)
        if not isinstance(reading, Reading) or not _number(reading.at) or reading.at > now:
            unknown.append(f"{field.name}: missing, or its time makes no sense")
        elif now - reading.at >= MAX_AGE:
            unknown.append(f"{field.name}: too old")
        else:
            values[field.name] = reading.value
            times.append(reading.at)

    # Programs. A listed game counts wherever it is, and whatever it uses.
    known, listed = {}, False
    if "inventory" in values:
        inventory = values["inventory"]
        if type(inventory) is not tuple or not inventory:
            unknown.append("inventory: empty or malformed")
            inventory = ()
        for p in inventory:
            if isinstance(p, Process) and _name(p.name):
                listed |= p.name.casefold() in games        # also when the rest of it can't be read
        readable = [p for p in inventory if _process(p)]
        if len(readable) != len(inventory):
            unknown.append("inventory: not every program can be read")
        known = {(p.pid, p.started): p.name.casefold() for p in readable}
        if len({p.pid for p in readable}) != len(readable):
            unknown.append("inventory: a number is there twice")
        if any(p.started > sample.inventory.at for p in readable):
            unknown.append("inventory: a program started after it was looked at")
        if any(known.get(server) not in MODEL_SERVERS for server in servers):
            unknown.append("the benchmark's model server ended, or is something else")
        if own - known.keys():
            unknown.append("one of the benchmark's own processes ended, or its number was used again")
        own &= known.keys()

    if "foreground" in values:
        front = values["foreground"]
        if front is None:
            unknown.append("foreground: no window is in front")
        elif not (isinstance(front, Foreground) and _process(front.process) and type(front.fullscreen) is bool and type(front.desktop) is bool):
            unknown.append("foreground: can't be read")
        else:
            who, name = (front.process.pid, front.process.started), front.process.name.casefold()
            listed |= name in games
            if known.get(who) != name:
                unknown.append("foreground: doesn't agree with the inventory")
            if front.process.started > sample.foreground.at:
                unknown.append("foreground: a program started after it was looked at")
            if front.desktop and name != "explorer.exe":
                unknown.append("foreground: a desktop that isn't Windows' own")
            if front.fullscreen and not front.desktop:
                unsafe.append("foreground: a program covers the whole screen")
            if who not in own and name not in SAFE_FOREGROUND:
                unknown.append("foreground: not known to be harmless")
    if listed:
        unsafe.append("a listed game runs")

    # Only ever a reason to stop. "Fine" proves nothing about a game in a window.
    if "notification" in values and values["notification"] != NOTIFICATIONS_FINE:
        if isinstance(values["notification"], str) and values["notification"] in NOTIFICATIONS_VETO:
            unsafe.append("notification: Windows says that the owner is busy")
        else:
            unknown.append("notification: not a state that is known to be fine")

    # Who uses the model
    only_we = False
    if "model_users" in values:
        users = values["model_users"]
        if type(users) is not tuple or not all(map(_identity, users)):
            unknown.append("model_users: malformed")
        else:
            if set(users) - known.keys():
                unknown.append("model_users: doesn't agree with the inventory")
            if any(user in known and user not in own for user in users):
                unsafe.append("another program uses the model")
            if any(started > sample.model_users.at for _, started in users):
                unknown.append("model_users: a program started after it was looked at")
            # A server that asks something itself does so for somebody we don't see.
            middleman = any(known.get(user) in MODEL_SERVERS for user in users)
            if middleman:
                unknown.append("model_users: a model server asks something itself")
            only_we = bool(users) and set(users) <= own and not middleman

    # Load
    for name, high in (("cpu", 100), ("ram_free_mib", 1e8), ("gpu", 100)):
        if name in values and not _number(values[name], 0, high):
            unknown.append(f"{name}: not a possible number")
            del values[name]
    if values.get("cpu", 0) >= CPU_LIMIT:
        unsafe.append("cpu: too busy")
    if values.get("ram_free_mib", RAM_FREE_MIB) < RAM_FREE_MIB:
        unsafe.append("ram_free_mib: too little left")
    if "gpu_by_process" in values:
        loads = values["gpu_by_process"]
        if type(loads) is not tuple or not all(
                isinstance(x, Load) and _identity((x.pid, x.started)) and _number(x.percent, 0, 100) for x in loads):
            unknown.append("gpu_by_process: malformed")
        elif len({x.pid for x in loads}) != len(loads):
            unknown.append("gpu_by_process: a program is there twice")
        else:
            ours = others = unclear = 0.0
            for x in loads:
                who = (x.pid, x.started)
                if x.percent and who not in known:
                    unknown.append("gpu_by_process: doesn't agree with the inventory")
                # A model server works for whoever asks, also when we started it. Its load is
                # only ours when it is the one we ask, and nobody else asks anything.
                if known.get(who) in MODEL_SERVERS:
                    if who in servers and only_we:
                        ours += x.percent
                    else:
                        unclear += x.percent
                elif who in own:
                    ours += x.percent
                else:
                    others += x.percent
            if any(x.started > sample.gpu_by_process.at for x in loads):
                unknown.append("gpu_by_process: a program started after it was looked at")
            if unclear:
                unknown.append("gpu_by_process: a model server works, and not surely for us")
            if others >= OTHER_GPU_LIMIT:
                unsafe.append("gpu_by_process: another program uses the graphics card")
            if "gpu" in values:
                rest = values["gpu"] - ours - others - unclear
                if abs(rest) > GPU_MISMATCH:
                    unknown.append("gpu: doesn't agree with all programs together")
                elif others < OTHER_GPU_LIMIT <= others + rest:     # the rest can be anybody's
                    unknown.append("gpu: other programs may use too much of it")

    if unsafe or unknown:
        return unsafe, unknown, None
    return [], [], min(min(times) + MAX_AGE, agreement.expires)
