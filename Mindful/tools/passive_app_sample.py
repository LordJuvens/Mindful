"""Watches the memory and processor use of ONE running Mindful, chosen by its owner, for 24 to 60 seconds.

It only looks. It starts, stops and changes nothing, writes no file, and prints one report at the end.
The report never holds a process number, name, path or command line. See docs/passive_app_sample.md.
"""
import argparse
import json
import math
import ntpath
import statistics
import sys
import time
from dataclasses import dataclass

LOOK_EVERY = 2          # seconds between looks
SHORTEST, LONGEST = 24, 60
LATE = 0.5              # a look may start this late, and take this long
MB, MIB = 1_000_000, 1024 * 1024
CATEGORIES = ("python", "webview", "other")

ENDED, UNREADABLE, NO_PRIVATE, MOVED, UNCLEAR = "ended", "unreadable", "no_private", "moved", "unclear"
LATE_LOOK, CLOCK, TOO_FEW, UNSUPPORTED = "late", "clock", "too_few", "unsupported"
OTHER_START, OTHER_PYTHON, OTHER_APP, NO_APP = "other_start", "other_python", "other_app", "no_app"
NO_WINDOW = "no_window"
REASONS = {
    ENDED: "The chosen process is not running (any more).",
    UNREADABLE: "Windows did not let a needed value be read.",
    NO_PRIVATE: "The private memory of a process was missing.",
    MOVED: "A process of the app started or ended meanwhile.",
    UNCLEAR: "It was not certain which processes belong to the app.",
    LATE_LOOK: "A look started late or took too long.",
    CLOCK: "The time or processor readings contradict each other.",
    TOO_FEW: "There were fewer looks than planned.",
    UNSUPPORTED: "This works only on Windows, with the psutil from the app's own environment.",
    OTHER_START: "The chosen process did not start at the given time.",
    OTHER_PYTHON: "The chosen process is not the Python launcher in this folder's .venv.",
    OTHER_APP: "The chosen process does not run just this folder's app.py.",
    NO_APP: "The launcher has no Python child that is certainly this app, or that child was replaced.",
    NO_WINDOW: "No WebView2 process was found below the app, so its window may be missing from the figures.",
}


class Trouble(Exception):
    """Something that keeps a figure from being trusted. Holds only one of the fixed reasons."""

    def __init__(self, reason):
        super().__init__(REASONS[reason])
        self.reason = reason


@dataclass(frozen=True)
class Link:
    """One process in the tree. Stays inside this program."""
    pid: int
    parent: int
    created: float
    name: str


@dataclass(frozen=True)
class Usage:
    private: object     # bytes, None if unknown
    cpu: object         # processor seconds since it started


# ---------------------------------------------------------------- decisions, on values handed in

def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def same_path(path):
    return ntpath.normcase(ntpath.normpath(path))


def full_path(path):
    drive, rest = ntpath.splitdrive(path)
    return bool(drive) and rest[:1] in ("\\", "/")


def is_python(name):
    return name.lower() in ("python.exe", "pythonw.exe")


def is_model(name):
    return name.lower().startswith("ollama") or name.lower() == "llama-server.exe"


def category(name):
    if is_python(name):
        return "python"
    return "webview" if name.lower() == "msedgewebview2.exe" else "other"


def tree(links, pid, created):
    """(the app's processes, how many model processes were left out). Anything doubtful raises Trouble."""
    by_pid = {link.pid: link for link in links}
    if len(by_pid) != len(links):
        raise Trouble(UNCLEAR)
    if pid not in by_pid or by_pid[pid].created != created:
        raise Trouble(ENDED)
    if not all(number(link.created) and isinstance(link.name, str) and link.name for link in links):
        raise Trouble(UNREADABLE)
    kept, left_out = [], 0
    for link in links:
        at, model, steps = link, False, 0
        while at.pid != pid:
            model = model or is_model(at.name)
            parent, steps = by_pid.get(at.parent), steps + 1
            # A "child" older than its parent has a parent number that was used again
            if parent is None or steps > len(links) or parent.created > at.created:
                raise Trouble(UNCLEAR)
            at = parent
        if model:
            left_out += 1
        else:
            kept.append(link)
    return kept, left_out


def has_window(links, pid, app):
    """Is there a WebView2 process below the app itself, not just below its launcher? For links that tree() kept."""
    by_pid = {link.pid: link for link in links}
    for link in links:
        if category(link.name) == "webview":
            while link.pid not in (pid, app.pid):
                link = by_pid[link.parent]
            if link == app:
                return True
    return False


def runs_app(reader, pid, created, source_root):
    """Does this process run just source_root's app.py? A relative path counts from its own working folder."""
    args = reader.args(pid, created)
    if not args or len(args) != 2:
        return False
    script = args[1]
    if not full_path(script):
        folder = reader.cwd(pid, created)
        if not folder or not full_path(folder):
            return False
        script = ntpath.join(folder, script)
    return same_path(script) == same_path(ntpath.join(source_root, "app.py"))


def verify(reader, pid, created, source_root):
    """The app's own process, below the launcher. Raises Trouble unless both certainly belong to source_root."""
    if reader.created(pid) != created:
        raise Trouble(OTHER_START)
    exe = reader.exe(pid, created)
    launchers = {same_path(ntpath.join(source_root, ".venv", "Scripts", name)) for name in ("python.exe", "pythonw.exe")}
    if not exe or same_path(exe) not in launchers:
        raise Trouble(OTHER_PYTHON)
    if not runs_app(reader, pid, created, source_root):
        raise Trouble(OTHER_APP)
    # On Windows the .venv Python is only a small launcher. The app itself runs in its child.
    before, _ = tree(reader.links(pid, created), pid, created)
    apps = [link for link in before if link.parent == pid and link.pid != pid and is_python(link.name)
            and runs_app(reader, link.pid, link.created, source_root)]
    if len(apps) != 1:
        raise Trouble(NO_APP)
    after, _ = tree(reader.links(pid, created), pid, created)
    if apps[0] not in after:
        raise Trouble(MOVED)
    return apps[0]


def take_look(reader, clock, pid, created, app):
    """({process: (private bytes, processor seconds, when)}, model processes left out)"""
    before, left_out = tree(reader.links(pid, created), pid, created)
    if app not in before:       # e.g. only the launcher is left, or another app took its place
        raise Trouble(NO_APP)
    found = {}
    for link in before:
        try:
            usage = reader.usage(link.pid, link.created)
        except Trouble as trouble:
            raise Trouble(MOVED if trouble.reason == ENDED else trouble.reason) from None
        if not number(usage.private) or not usage.private:
            raise Trouble(NO_PRIVATE)
        if not number(usage.cpu):
            raise Trouble(UNREADABLE)
        found[link] = (usage.private, usage.cpu, clock())
    # The same processes before and after: so every value in between came from them
    after, _ = tree(reader.links(pid, created), pid, created)
    if set(after) != set(before):
        raise Trouble(MOVED)
    return found, left_out


def cpu_between(first, second, processors):
    """Percent of the whole machine, for two looks at the same processes."""
    total = 0.0
    for link, (_, cpu, at) in second.items():
        used, passed = cpu - first[link][1], at - first[link][2]
        if not math.isfinite(passed) or passed <= 0 or used < 0:
            raise Trouble(CLOCK)
        total += used / passed
    percent = 100 * total / processors
    if percent > 105:       # Windows counts processor time in small steps, so allow a little over
        raise Trouble(CLOCK)
    return percent


def middle_and_highest(values, digits=1):
    if not values:
        return None
    return {"median": round(statistics.median(values), digits), "max": round(max(values), digits)}


def memory(values):
    return {"mb": middle_and_highest([value / MB for value in values]),
            "mib": middle_and_highest([value / MIB for value in values])}


def report(looks, cpu, left_out, reasons, planned, seconds, elapsed):
    def per_look(kind, value):
        return [sum(value(values) for link, values in look.items() if kind in (None, category(link.name)))
                for look in looks]
    return {
        "complete": not reasons,
        "reasons": [REASONS[reason] for reason in REASONS if reason in reasons],
        "seconds_asked": seconds,
        "elapsed_seconds": round(elapsed, 1),
        "looks": len(looks),
        "looks_planned": planned,
        "cpu_intervals": len(cpu),
        "private_memory": memory(per_look(None, lambda values: values[0])),
        "private_memory_by_kind": {kind: memory(per_look(kind, lambda values: values[0])) for kind in CATEGORIES},
        "cpu_percent_of_whole_pc": middle_and_highest(cpu, 2),
        "processes": middle_and_highest(per_look(None, lambda values: 1)),
        "processes_by_kind": {kind: middle_and_highest(per_look(kind, lambda values: 1)) for kind in CATEGORIES},
        "model_processes_left_out_max": max(left_out, default=None),
    }


def measure(reader, clock, wait, pid, created, source_root, seconds):
    """The report. Raises Trouble if the target is not certain, before any use is measured."""
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not SHORTEST <= seconds <= LONGEST or seconds % LOOK_EVERY:
        raise ValueError("seconds")
    processors = reader.processors()
    if not number(processors) or processors < 1:
        raise Trouble(UNREADABLE)
    app = verify(reader, pid, created, source_root)
    planned = seconds // LOOK_EVERY + 1
    looks, cpu, left_out, reasons = [], [], [], set()
    before = None
    begin = last = clock()
    if not math.isfinite(begin):
        raise Trouble(CLOCK)
    for index in range(planned):
        due = begin + index * LOOK_EVERY
        if index:
            wait(max(0.0, due - last))
        now = clock()
        if not math.isfinite(now) or now < last or now < due - LATE:
            reasons.add(CLOCK)
            break
        last = now
        if now > due + LATE:
            reasons.add(LATE_LOOK)
        if now > due + LOOK_EVERY:      # e.g. the PC slept. Do not catch up with a burst of looks.
            break
        current = None
        try:
            current, model = take_look(reader, clock, pid, created, app)
        except Trouble as trouble:
            reasons.add(trouble.reason)
        done = clock()
        if not math.isfinite(done) or done < now:
            reasons.add(CLOCK)
            break
        last = done
        if done - now > LATE:
            reasons.add(LATE_LOOK)
        if current is not None:
            looks.append(current)
            left_out.append(model)
            if not has_window(current, pid, app):
                reasons.add(NO_WINDOW)
            if before is not None:
                if set(before) != set(current):
                    reasons.add(MOVED)
                else:
                    try:
                        cpu.append(cpu_between(before, current, processors))
                    except Trouble as trouble:
                        reasons.add(trouble.reason)
        before = current
        if reasons & {ENDED, NO_APP}:
            break
    if len(looks) != planned or len(cpu) != planned - 1:
        reasons.add(TOO_FEW)
    return report(looks, cpu, left_out, reasons, planned, seconds, last - begin)


# ---------------------------------------------------------------- the real PC, only after --live

class PsutilReader:
    """Read-only values from Windows. Every call opens the process anew, because psutil remembers old answers."""

    def __init__(self):
        if sys.platform != "win32":
            raise Trouble(UNSUPPORTED)
        try:
            import psutil
        except ImportError:
            raise Trouble(UNSUPPORTED) from None
        # psutil's own table for children(): only "number: parent's number". Asking it once per look avoids
        # the whole-PC lookup that psutil's ppid() repeats for every single process.
        self._parents = getattr(psutil, "_ppid_map", None)
        if not callable(self._parents):
            raise Trouble(UNSUPPORTED)
        self._psutil = psutil

    def _read(self, action):
        try:
            return action()
        except self._psutil.NoSuchProcess:
            raise Trouble(ENDED) from None
        except Exception:       # its text can hold a name or path, so none of it goes on
            raise Trouble(UNREADABLE) from None

    def processors(self):
        return self._read(lambda: self._psutil.cpu_count(logical=True))

    def created(self, pid):
        return self._read(lambda: self._psutil.Process(pid).create_time())

    def _of(self, pid, created, action):
        """Something about this very process. A number that was used again counts as ended, and the value is dropped.
        Checked before and after, since Windows is asked by number each time. The second check needs a new object,
        because psutil remembers the start time in the old one."""
        def read():
            process = self._psutil.Process(pid)
            if process.create_time() != created:
                return False, None
            value = action(process)
            return self._psutil.Process(pid).create_time() == created, value
        same, value = self._read(read)
        if not same:
            raise Trouble(ENDED)
        return value

    def exe(self, pid, created):
        return self._of(pid, created, lambda process: process.exe())

    def args(self, pid, created):
        return self._of(pid, created, lambda process: process.cmdline())

    def cwd(self, pid, created):
        return self._of(pid, created, lambda process: process.cwd())

    def usage(self, pid, created):
        def read(process):
            times = process.cpu_times()
            return Usage(getattr(process.memory_info(), "private", None), times.user + times.system)
        return self._of(pid, created, read)

    def links(self, pid, root_created):
        """The process and everything below it. No other process is opened.
        The root's start time is checked after the table was read and before anything else, so the table is its own."""
        parents = self._read(self._parents)
        if pid not in parents:
            raise Trouble(ENDED)
        children = {}
        for child, parent in parents.items():
            children.setdefault(parent, []).append(child)
        found, waiting, seen = [], [(pid, None)], {pid}
        while waiting:
            one, parent_created = waiting.pop()
            try:
                created = self.created(one)
                if one == pid and created != root_created:
                    raise Trouble(ENDED)
                if parent_created is not None and created < parent_created:
                    raise Trouble(UNCLEAR)      # not a real child, so do not even read its name
                name = self._of(one, created, lambda process: process.name())
            except Trouble as trouble:
                if trouble.reason == ENDED and one != pid:
                    raise Trouble(MOVED) from None
                raise
            found.append(Link(one, parents[one], created, name))
            for child in children.get(one, ()):
                if child not in seen:
                    seen.add(child)
                    waiting.append((child, created))
        return found


# ---------------------------------------------------------------- command line

def _pid(text):
    value = int(text)
    if value <= 4:
        raise ValueError
    return value


def _created(text):
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise ValueError
    return value


def _folder(text):
    if not full_path(text):
        raise ValueError
    return text


def _seconds(text):
    value = int(text)
    if not SHORTEST <= value <= LONGEST or value % LOOK_EVERY:
        raise ValueError
    return value


def main(argv=None, make_reader=PsutilReader, clock=time.perf_counter, wait=time.sleep, out=print):
    """0: complete. 1: incomplete or stopped. 2: refused, nothing was measured."""
    parser = argparse.ArgumentParser(description="Watch one running Mindful. Every option is needed.", allow_abbrev=False)
    parser.add_argument("--live", action="store_true", required=True, help="yes, look at the real process")
    parser.add_argument("--pid", type=_pid, required=True, help="process number of the .venv launcher")
    parser.add_argument("--created", type=_created, required=True, help="its exact start time, as psutil gives it")
    parser.add_argument("--source-root", type=_folder, required=True, help="full path of the Mindful folder")
    parser.add_argument("--seconds", type=_seconds, required=True, help="an even number from 24 to 60")
    chosen = parser.parse_args(argv)
    try:
        result = measure(make_reader(), clock, wait, chosen.pid, chosen.created, chosen.source_root, chosen.seconds)
    except Trouble as trouble:
        out(json.dumps({"complete": False, "refused": REASONS[trouble.reason]}, indent=2))
        return 2
    except KeyboardInterrupt:
        out(json.dumps({"complete": False, "stopped": True}, indent=2))
        return 1
    out(json.dumps(result, indent=2))
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
