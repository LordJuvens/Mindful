"""
resource_bench.py: what Mindful costs, measured on throwaway data.

    smoke       about a minute: isolation, quality, a short search, pretended games
    retrieval   quality, and searches among 1000 and 5000 memories, cold and warm
    closed      the computer without Mindful, as a background
    app         the real window on a throwaway profile: visible, hidden, pretended
                game. Opens a window, so it wants --show-window, and it is refused
                as long as nothing can tell whether a real game runs (LOOK_FOR_GAMES)
    model       one local model on an Ollama that you name yourself
    compare     two reports, before and after a change

    .venv\\Scripts\\python.exe -B tools/resource_bench.py smoke

See docs/benchmark.md. This file only starts and watches. Everything that imports
Mindful runs in a separate process, which first shuts itself in (isolate()): no
.env file is read, and opening a database or writing a file outside a temporary
folder, the network, every program on this computer that isn't part of the
benchmark, starting programs and the registry are refused by Python itself. Of the
app's own parts it switches off what looks at or listens to the owner, or could
touch the desktop (OMITTED).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import queue
import random
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import url2pathname

import psutil

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "benchmarks"       # the only place where a report may go
SCHEMA = 2
MARKER = "mindful-benchmark"        # a file with this name makes a folder a sandbox
LOOPBACK = ("127.0.0.1", "::1", "localhost")
LIVE_PORTS = {7433, 11434}          # a running Mindful, and Ollama
MIB = 1024 * 1024
SEED = 7
DIMENSIONS = 384                    # all-MiniLM-L6-v2
PHASES = ("visible", "hidden", "game")

# Project limits for app and window together, without the model. In bytes, because
# he said MB (a million bytes) and everything here is shown in MiB.
TARGET, MAXIMUM = 500_000_000, 900_000_000
SHORTEST, FEWEST = 300, 30          # seconds and looks: with less, a phase is only a try-out
# Tells whether a real game runs, for the app mode. It has to give True when there is
# surely none; anything else, or an error, stops the benchmark. The app itself can't
# be asked, because prepare_app() makes up what it sees. It has to come back within a
# second or so by itself. There is none yet, so the app mode is refused.
LOOK_FOR_GAMES = None
LOOK_EVERY = 2                      # seconds between two such looks

OMITTED = {
    "app": ["active use: all three phases are idle. Talking, thinking with a real model and MIND's embedding model in memory cost more",
            "the model: Ollama is replaced by a counter that answers 503, so a failed thought may be tried again sooner than a real one",
            "screenshots", "the mouse listener", "the push-to-talk key", "the desktop's icons",
            "which program is in front, the cursor and how long the owner did nothing: made up, so the companion doesn't react to them",
            "looking up all running programs (every 30 seconds) and Windows' event log: made up, their own small cost isn't in it",
            "the click-through style, because finding the window for it reads the titles of other programs' windows"],
    "retrieval": ["turning a question into a vector (that takes the embedding model)", "whether the search understands meaning"],
}

# (metric, at most, what it is). The memory limits are project targets, the others proposals.
BUDGETS = [
    ("visible: cpu %", 1.0, "app and window, visible and idle, part of the whole processor"),
    ("hidden: cpu %", 1.0, "the same, hidden"),
    ("visible: cpu p95 %", 3.0, "its busiest moments"),
    *((f"{name}: private MiB", round(TARGET / MIB, 1), "the target of 500 MB, app and window, idle, without a model") for name in PHASES),
    *((f"{name}: private MiB sampled peak", round(MAXIMUM / MIB, 1), "the maximum of 900 MB; more is a fault") for name in PHASES),
    ("1000: p95 ms", 100, "a warm search among 1000 memories"),
    ("5000: p95 ms", 250, "a warm search among 5000 memories"),
    ("game: model requests", 0, "background thinking and embedding during a pretended game"),
    ("full checks in ordinary reads", 0, "of the erasure journal"),
    ("forbidden memories shown", 0, "corrected or erased, and found all the same"),
]
# metric ending -> how much worse it may get: a part of the old value, plus this much.
ALLOWED = {"cpu %": (0, 0.1), "private MiB": (0, 10), "p95 ms": (0.10, 0), "model requests": (0, 0),
           "full checks in ordinary reads": (0, 0), "forbidden memories shown": (0, 0)}
# What a report has to hold before it says anything.
REQUIRED = {"smoke": ("isolation", "games", "quality", "retrieval"), "retrieval": ("quality", "retrieval"),
            "closed": ("closed",), "app": ("app",), "model": ("model",)}


class Refused(PermissionError):
    """Not allowed for a benchmark."""


class Interrupted(RuntimeError):
    """A real game runs, or nobody can tell. The benchmark stops, without a report."""


def finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def no_game(look) -> None:
    """Comes back only when there is surely no real game."""
    if look is None:
        raise Refused("nothing can tell yet whether a real game runs, so no window is opened")
    try:
        clear = look()
    except Exception as e:
        raise Interrupted(f"can't tell whether a real game runs ({type(e).__name__})") from e
    if clear is not True:
        raise Interrupted("a real game runs, or it can't be told")


# ── Isolation ────────────────────────────────────────────────────────────────

def within(folder, path) -> bool:
    """Also through links, "..", and another way to write the same path."""
    folder, path = (os.path.normcase(os.path.realpath(os.fsdecode(p))) for p in (folder, path))
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def check_sandbox(folder) -> str:
    if not os.path.isfile(os.path.join(folder, MARKER)):
        raise Refused("this folder was not made by the benchmark")
    if within(ROOT.parent, folder):
        raise Refused("a sandbox may not be among the projects")
    return os.path.realpath(folder)


def check_database(folder, database) -> None:
    """The path as it is given to sqlite3.connect()."""
    name = os.fsdecode(database)
    if name in ("", ":memory:"):
        return
    if name.lower().startswith("file:"):
        parts = urlsplit(name)
        if parts.netloc:
            raise Refused("a database on another computer")
        name = url2pathname(parts.path)
    if not within(folder, name):
        raise Refused("a database outside the sandbox")


def check_url(url: str) -> str:
    """Only this computer itself, without a way around it."""
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK or parts.username or parts.path not in ("", "/") or parts.query:
        raise Refused("only an Ollama on this computer, like http://127.0.0.1:11434")
    host = "[::1]" if parts.hostname == "::1" else "127.0.0.1"
    return f"http://{host}:{parts.port or 11434}"


def report_path(out, name: str) -> Path:
    """Where the report goes: a new file among the reports, never over another file."""
    path = Path(os.path.realpath(out or REPORTS / name))
    if path.suffix.lower() != ".json" or ":" in path.name or not within(REPORTS, path):
        raise Refused(f"a report is a .json file in {REPORTS}")
    if path.exists():
        raise Refused(f"{path} is there already")
    return path


class Guard:
    """An audit hook: Python asks it before doing one of these things, and it can't
    be taken away again. It doesn't see what other programs or Windows itself do."""

    _writing = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def __init__(self, folder: str, ports=()):
        """ports: on this computer, that this worker was given to use."""
        self.folder, self.ports, self.refused = folder, set(ports), []
        never = lambda *args: self._no("not in a benchmark")        # noqa: E731
        self._rules = {
            "sqlite3.connect": self._database, "open": self._open, "os.mkdir": self._mkdir,
            "os.remove": lambda path, *rest: self._path(path), "os.rmdir": lambda path, *rest: self._path(path),
            "os.rename": lambda a, b, *rest: (self._path(a), self._path(b)), "os.truncate": lambda path, *rest: self._path(path),
            "os.link": lambda a, b, *rest: (self._path(a), self._path(b)), "os.symlink": self._link, "_winapi.CreateJunction": self._link,
            "socket.connect": lambda sock, address: self._address(address), "socket.sendto": lambda sock, address: self._address(address),
            "socket.getaddrinfo": lambda host, *rest: self._host(host),
            "subprocess.Popen": self._program, "os.system": never, "os.startfile": never, "webbrowser.open": never,
            "winreg.CreateKey": never, "winreg.SetValue": never, "winreg.DeleteKey": never, "winreg.DeleteValue": never,
        }

    def __call__(self, event: str, args: tuple) -> None:
        rule = self._rules.get(event)
        if rule is not None:
            try:
                rule(*args)
            except Refused as e:
                self.refused.append(f"{event}: {e}")
                raise

    @staticmethod
    def _no(why: str) -> None:
        raise Refused(why)

    def _path(self, path) -> None:
        if not isinstance(path, int) and not within(self.folder, path):
            self._no("a file outside the sandbox")

    def _link(self, to, path, *rest) -> None:
        self._path(path)
        self._path(os.path.join(os.path.dirname(os.fsdecode(path)), os.fsdecode(to)))      # it is told from where the link is

    def _open(self, path, mode, flags) -> None:
        if isinstance(path, int) or path is None or not (isinstance(flags, int) and flags & self._writing):
            return
        if os.path.basename(os.fsdecode(path)).lower() not in ("nul", "con", "conin$", "conout$"):
            self._path(path)

    def _mkdir(self, path, *rest) -> None:
        if not os.path.isdir(path):         # one that is there already isn't changed
            self._path(path)

    def _host(self, host) -> None:
        name = os.fsdecode(host) if host else ""
        if name and name not in LOOPBACK:
            self._no("another computer")

    def _address(self, address) -> None:
        if isinstance(address, tuple):
            self._host(address[0])
            if address[1] in LIVE_PORTS:
                self._no("the real Mindful or Ollama")
            given = address[0] == "127.0.0.1" and address[1] in self.ports     # on ::1 the same port can be another program's
            if not given and not self._listens(*address[:2]):
                self._no("another program on this computer")

    @staticmethod
    def _listens(host: str, port: int) -> bool:
        """Does this process itself? asyncio talks to itself through such a port."""
        try:
            return any(c.status == psutil.CONN_LISTEN and tuple(c.laddr) == (host, port)
                       for c in psutil.Process().net_connections(kind="tcp"))
        except psutil.Error:
            return False

    def _program(self, executable, args, *rest) -> None:
        if isinstance(args, str):           # Windows gets it as one line
            args = args.split('"')[1:2] if args.startswith('"') else args.split()
        first = executable or next(iter(args), "")
        if os.path.basename(os.fsdecode(first)).lower().removesuffix(".exe") != "nvidia-smi":
            self._no("starting a program")

    def _database(self, database, *rest) -> None:
        check_database(self.folder, database)       # every time: a link can lead elsewhere by now


def isolate() -> Guard:
    """In a worker, before anything of Mindful is imported."""
    if any(name == "mindful" or name.startswith(("mindful.", "mind.")) for name in sys.modules):
        raise Refused("too late: Mindful is loaded already")
    folder = check_sandbox(os.environ["MINDFUL_BENCH_FOLDER"])
    for name in ("MINDFUL_DB_PATH", "MINDFUL_NEST_DIR", "MIND_DB_PATH", "TEMP"):
        if not within(folder, os.environ[name]):
            raise Refused(f"{name} is outside the sandbox")
    # The bridge lets MIND/.env win from what is set here, and that names the
    # owner's real memories.
    import dotenv
    dotenv.load_dotenv = dotenv.main.load_dotenv = lambda *args, **kwargs: False
    guard = Guard(folder, (urlsplit(os.environ["OLLAMA_BASE_URL"]).port, int(os.environ["MINDFUL_PORT"])))
    sys.addaudithook(guard)
    sys.path.insert(0, str(ROOT))
    return guard


def worker_env(folder: str, ollama: str, port: int, inherited=os.environ) -> dict:
    env = {k: v for k, v in inherited.items()
           if not k.upper().startswith(("MINDFUL_", "MIND_", "OLLAMA_", "PYTHON"))
           and not k.upper().endswith("_PROXY") and not any(w in k.upper() for w in ("KEY", "TOKEN", "SECRET", "PASSWORD"))}
    temp = os.path.join(folder, "tmp")
    env.update(
        MINDFUL_BENCH_FOLDER=folder, MINDFUL_DB_PATH=os.path.join(folder, "own.db"), MIND_DB_PATH=os.path.join(folder, "mind.db"),
        MINDFUL_NEST_DIR=os.path.join(folder, "nest"), TEMP=temp, TMP=temp, MINDFUL_PORT=str(port),
        OLLAMA_BASE_URL=ollama, MIND_OLLAMA_URL=ollama, NO_PROXY="127.0.0.1,localhost,::1",
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    return env


@contextmanager
def sandbox():
    folder = tempfile.mkdtemp(prefix="mindful-bench-")
    try:
        os.mkdir(os.path.join(folder, "tmp"))
        Path(folder, MARKER).touch()
        yield check_sandbox(folder)
    finally:
        for _ in range(10):                 # the window's browser lets go of its files a little later
            shutil.rmtree(folder, ignore_errors=True)
            if not os.path.exists(folder):
                break
            time.sleep(0.5)
        else:
            print(f"Could not remove everything in {folder}. It only holds made-up data.")


class NoModel:
    """In place of Ollama: counts what is asked, keeps nothing of it, and refuses."""

    def __init__(self):
        self.asked: Counter = Counter()
        lock, asked = threading.Lock(), self.asked

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with lock:
                    asked[f"{self.command} {self.path}"] += 1
                body = b'{"error":"no model in this benchmark"}'
                self.send_response(503)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_DELETE = answer

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    _kinds = {"/api/generate": "generate", "/v1/completions": "generate", "/api/chat": "chat", "/v1/chat/completions": "chat",
              "/api/embed": "embedding", "/api/embeddings": "embedding", "/v1/embeddings": "embedding"}

    def kinds(self) -> Counter:
        """Requests that would have made a model work, by kind."""
        found: Counter = Counter()
        for what, n in self.asked.copy().items():
            method, path = what.split(" ", 1)
            kind = self._kinds.get(path.split("?")[0].rstrip("/"))
            if method == "POST" and kind:
                found[kind] += n
        return found

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


# ── What identifies a measurement ────────────────────────────────────────────

def revision(root: Path = ROOT) -> dict:
    """There is no version control, so the files themselves tell which version this
    is. Only source files: no data, logs or settings."""
    groups = {"mindful": [root / "app.py", *(root / "mindful").rglob("*.py")],
              "frontend": [p for p in (root / "frontend").rglob("*") if p.suffix in (".js", ".css", ".html", ".svg", ".png")],
              "mind": list((root.parent / "MIND" / "mind").rglob("*.py")),
              "benchmark": [root / "tools" / "resource_bench.py", root / "tools" / "recall_bench.py", root / "tests" / "recall_fixtures.json"]}
    files, totals = {}, {}
    for group, paths in groups.items():
        found = {p.relative_to(root.parent).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths) if p.is_file()}
        files.update(found)
        totals[group] = hashlib.sha256("".join(f"{name} {value}\n" for name, value in sorted(found.items())).encode()).hexdigest()
    return {**totals, "files": files}


def machine() -> dict:
    versions = {}
    for name in ("psutil", "pywebview", "fastapi", "uvicorn", "pydantic", "numpy", "torch", "sentence-transformers"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return {"system": platform.platform(), "python": platform.python_version(), "processors": psutil.cpu_count(),
            "memory_gib": round(psutil.virtual_memory().total / 1024 ** 3, 1), "packages": versions}


def read_gpu(run=subprocess.run):
    """Whole card. None when it can't be told, which is not the same as 0."""
    try:
        out = run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True,
                  timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.splitlines()[0].split(",")
        return {"load %": float(out[0]), "used MiB": float(out[1])}
    except Exception:
        return None


# ── Watching processes ───────────────────────────────────────────────────────

def rank(values, percent: float) -> float:
    """Nearest rank, as in recall_bench.py."""
    ordered = sorted(values)
    return ordered[max(1, math.ceil(percent / 100 * len(ordered))) - 1]


class Sampler:
    """Groups: python, window and helpers (together: app), ollama, sampler. The
    window's processes are only those that descend from our own app, so another
    program's WebView2 doesn't count.

    One that ended between finding and reading it is no gap (vanished). One that is
    there and can't be read is (unread): without it the sums are too low."""

    def __init__(self, app_pid: int | None = None, clock=time.monotonic):
        self._app = psutil.Process(app_pid) if app_pid else None
        self._self, self._clock, self._began = psutil.Process(), clock, time.time()
        self._last: dict = {}               # (pid, started) -> processor seconds
        self._used: Counter = Counter()     # group -> processor seconds since the start
        self.vanished = 0
        psutil.cpu_percent(None)

    def _failed(self, p, group: str, unread: Counter, why: Exception) -> None:
        if isinstance(why, psutil.NoSuchProcess) or not p.is_running():
            self.vanished += 1
        else:
            unread[group] += 1

    def _groups(self, unread: Counter) -> dict:
        groups: dict = {"sampler": [self._self]}
        family: list = []
        if self._app is not None:
            try:
                if not self._app.is_running():      # also when another program got its number
                    raise psutil.NoSuchProcess(self._app.pid)
                family = [self._app, *self._app.children(recursive=True)]
            except psutil.Error as e:
                self._failed(self._app, "app", unread, e)
        for p in family:
            try:
                name = p.name().lower()
            except psutil.Error as e:
                self._failed(p, "app", unread, e)
                continue
            groups.setdefault("python" if name.startswith("python") else "window" if name.startswith("msedgewebview2") else "helpers", []).append(p)
        ours = {p.pid for p in family}
        groups["ollama"] = [p for p in psutil.process_iter(["name"]) if p.pid not in ours
                            and (p.info["name"] or "").lower().startswith(("ollama", "llama-server"))]
        return groups

    def take(self) -> dict:
        found, unread, who = {}, Counter(), {"python": [], "window": []}
        for group, processes in self._groups(unread).items():
            for p in processes:
                try:
                    with p.oneshot():
                        times, memory, key = p.cpu_times(), p.memory_info(), (p.pid, p.create_time())
                except psutil.Error as e:
                    self._failed(p, group, unread, e)
                    continue
                if group in who:
                    who[group].append(key)
                used, private = times.user + times.system, getattr(memory, "private", None)
                # One that began since the last look: all it used is new.
                new = max(0.0, used - self._last.get(key, 0.0 if key[1] >= self._began else used))
                self._last[key] = used
                for g in (group, "app") if group in ("python", "window", "helpers") else (group,):
                    self._used[g] += new
                    row = found.setdefault(g, {"private": 0, "resident": 0, "processes": 0})
                    # Resident is no stand-in for private: with one missing, the sum isn't known.
                    row["private"] = None if None in (private, row["private"]) else row["private"] + private
                    row["resident"] += memory.rss
                    row["processes"] += 1
        for g, row in found.items():
            row["cpu"] = self._used[g]
        return {"at": self._clock(), "machine": psutil.cpu_percent(None), "ram": psutil.virtual_memory().used, "groups": found,
                "unread": unread, "who": who}

    def watch(self, seconds: float, every: float, sleep=time.sleep, check=None) -> dict:
        """check: called every LOOK_EVERY seconds, also between two samples. It raises to stop."""
        samples, end = [self.take()], self._clock() + seconds
        while (left := end - self._clock()) > 0:
            if check is None:
                sleep(min(every, left))
            else:
                until = self._clock() + min(every, left)
                while (rest := until - self._clock()) > 0:
                    sleep(min(LOOK_EVERY, rest))
                    check()
            samples.append(self.take())
        return summarise(samples, psutil.cpu_count() or 1)

    def during(self, work, every: float) -> tuple:
        """(what work() gives, what was used meanwhile). Nothing when the looking failed."""
        samples, done, trouble = [self.take()], threading.Event(), []

        def look():
            try:
                psutil.cpu_percent(None)        # counts for each thread apart, and gives 0 the first time
                ended = False
                while not ended:
                    ended = done.wait(every)
                    samples.append(self.take())
            except Exception as e:
                trouble.append(e)

        helper = threading.Thread(target=look, daemon=True)
        helper.start()
        try:
            result = work()
        finally:
            done.set()
            helper.join()
        if trouble:
            raise RuntimeError(f"looking at the processes failed: {trouble[0]!r}") from trouble[0]
        return result, summarise(samples, psutil.cpu_count() or 1)


def summarise(samples: list, processors: int) -> dict:
    """Processor use is a part of the whole processor, so 100 is all of it. This only
    tells what was seen; gaps() judges whether that is enough."""
    times = [s["at"] for s in samples]
    if len(times) < 2 or not all(map(finite, times)) or any(b < a for a, b in zip(times, times[1:])):
        raise RuntimeError("the times of the looks make no sense, so there are no numbers")
    unread = sum((s["unread"] for s in samples), Counter())
    # What has to stay the same: the app's own processes, and the first one of the
    # window. The window starts and ends its others as it likes.
    who = samples[0]["who"]
    core = sorted(who["python"]) + sorted(who["window"], key=lambda key: (key[1], key[0]))[:1]
    ended = sum(any(key not in s["who"]["python"] + s["who"]["window"] for s in samples) for key in core)
    result = {"seconds": round(times[-1] - times[0], 3), "samples": len(samples),
              "longest interval": round(max(b - a for a, b in zip(times, times[1:])), 3),
              "unread": dict(unread), "core": [list(key) for key in core], "core ended": ended,
              "machine": {"cpu %": round(statistics.fmean(s["machine"] for s in samples[1:]), 2),
                          "used MiB": round(statistics.median(s["ram"] for s in samples) / MIB)}, "groups": {}}
    for g in ("app", "python", "window", "helpers", "ollama", "sampler"):
        seen = [(s["at"], s["groups"][g]) for s in samples if g in s["groups"]]
        if len(seen) < 2 or seen[-1][0] <= seen[0][0]:
            result["groups"][g] = None          # not running, or too short: not 0
            continue
        private = [r["private"] for _, r in seen]
        known = None not in private
        steps = [100 * (b["cpu"] - a["cpu"]) / (t2 - t1) / processors for (t1, a), (t2, b) in zip(seen, seen[1:]) if t2 > t1]
        elapsed = seen[-1][0] - seen[0][0]
        result["groups"][g] = {
            "cpu %": round(100 * (seen[-1][1]["cpu"] - seen[0][1]["cpu"]) / elapsed / processors, 3), "cpu p95 %": round(rank(steps, 95), 3),
            "private MiB": round(statistics.median(private) / MIB, 1) if known else None,
            # The highest that was seen. Between two looks it can have been higher.
            "private MiB sampled peak": round(max(private) / MIB, 1) if known else None,
            "private bytes sampled peak": max(private) if known else None,
            "resident MiB": round(statistics.median(r["resident"] for _, r in seen) / MIB, 1),       # counts shared pages more than once
            "processes": max(r["processes"] for _, r in seen), "seen in": len(seen)}
    return result


# ── Workers: each in its own, isolated process ───────────────────────────────

def tell(**what) -> None:
    """To the process that started this one."""
    print("@@ " + json.dumps(what), file=sys.__stdout__, flush=True)


def _directions(chance: random.Random):
    while True:
        numbers = [chance.gauss(0, 1) for _ in range(DIMENSIONS)]
        length = math.sqrt(sum(n * n for n in numbers))
        yield [n / length for n in numbers]


@contextmanager
def _world(bench, folder: str):
    """recall_bench's world, but on files that stay."""
    def no_model():
        raise AssertionError("this benchmark must not load a model")

    with patch.object(bench.corrections, "_instance", None), patch.object(bench.embedder, "get_embedder", no_model):
        yield bench.World(folder)


def build(folder: str, size: int) -> dict:
    """Made-up memories, the usual number of corrections, and one erased memory, so
    that every search has to pass both filters."""
    import recall_bench as bench
    vectors = _directions(random.Random(SEED))
    with _world(bench, folder) as w:
        w.remember((i, f"synthetic memory {i}", next(vectors)) for i in range(1, size + 2))
        for i in range(bench.corrections.MAX_IN_PROMPT):
            w.book.add(f"something wrong, case {i}")
        outcome = w.bridge.erasure().start("benchmark", [size + 1])
        if outcome.status not in ("done", "unclean"):
            raise RuntimeError(f"erasing: {outcome.status}")
        start = time.perf_counter()
        w.bridge.apply_corrections()
        return {"memories": size, "one full repair ms": round((time.perf_counter() - start) * 1000, 2)}


def warm(folder: str, queries: int, warm_up: int) -> dict:
    """The search as the chat does it, and how much of it the two filters take."""
    import recall_bench as bench
    spent, scans = Counter(), Counter()

    def timed(cls, name, label):
        real = getattr(cls, name)

        def call(*args, **kwargs):
            start = time.perf_counter()
            try:
                return real(*args, **kwargs)
            finally:
                spent[label] += time.perf_counter() - start
                scans[label] += 1
        return patch.object(cls, name, call)

    vectors = _directions(random.Random(SEED + 1))
    times, looks, candidates, kept = [], 0, 0, 0
    with _world(bench, folder) as w, timed(bench.Erasure, "visible", "journal"), timed(bench.Erasure, "_compare", "full checks"), \
            timed(bench.corrections.Corrections, "visible", "corrections"), timed(bench.MINDBridge, "apply_corrections", "repairs"):
        w.search("synthetic question", next(vectors), bench.DEFAULT_K)      # makes the bridge's journal, which does look once
        for _ in range(warm_up):
            w.search("synthetic question", next(vectors), bench.DEFAULT_K)
        spent.clear()
        scans.clear()
        for _ in range(queries):
            question = next(vectors)
            start = time.perf_counter()
            found = w.search("synthetic question", question, bench.DEFAULT_K)
            times.append((time.perf_counter() - start) * 1000)
            looks, candidates, kept = looks + w.looks, candidates + w.candidates, kept + len(found)
    return {"queries": queries, "p50 ms": round(rank(times, 50), 2), "p95 ms": round(rank(times, 95), 2), "max ms": round(max(times), 2),
            "journal ms each": round(spent["journal"] / queries * 1000, 3), "corrections ms each": round(spent["corrections"] / queries * 1000, 3),
            "full checks": scans["full checks"], "repairs": scans["repairs"], "searches in MIND": looks, "candidates": candidates, "after the filters": kept}


def cold(folder: str) -> dict:
    """In a new process. The files can still be in Windows' own memory."""
    began = time.perf_counter()
    import recall_bench as bench
    loaded = time.perf_counter()
    vectors = _directions(random.Random(SEED + 2))
    question = next(vectors)
    with _world(bench, folder) as w:
        opened = time.perf_counter()
        w.search("synthetic question", question, bench.DEFAULT_K)
        return {"import ms": round((loaded - began) * 1000, 1), "open ms": round((opened - loaded) * 1000, 1),
                "first search ms": round((time.perf_counter() - opened) * 1000, 1)}


def quality() -> dict:
    """Does it still find the right one and keep the wrong one out? From recall_bench.py."""
    import recall_bench as bench
    return judge_quality([bench.run_case(case) for case in bench.load()], bench)


def judge_quality(results: list, bench) -> dict:
    total = bench.summary(results)
    return {"passed": total["PASS"], "failed": sorted(" ".join(k) for k in bench.having(results, bench.FAIL)),
            "unsupported": sorted(" ".join(k) for k in bench.having(results, bench.UNSUPPORTED)),
            "forbidden memories shown": total["forbidden memories exposed"]}


def games() -> list:
    """The real rules of gpu.py and mind_calls.py with a made-up clock, screen, card
    and model. What the window gets to see then is tested in tests/test_gaming.py."""
    from mindful.core import gpu
    from mindful.memory import mind_calls
    w = SimpleNamespace(now=1000.0, game=None, load=0, own_until=0.0, posts=[], blind=False)

    def post(url, json, **kwargs):
        w.posts.append(json["options"].get("num_gpu"))
        w.now += 10
        w.own_until = w.now + 2
        return SimpleNamespace(json=lambda: {"response": "[]"}, raise_for_status=lambda: None)

    def wait(seconds):
        w.now += seconds

    def fullscreen():
        if w.blind:
            raise OSError("can't see the screen")
        return w.game

    def card():
        return None if w.blind else 95 if w.now < w.own_until else w.load

    def think(times, foreground=False):
        for _ in range(times):
            w.now += 30                     # one tick of the loop
            try:
                gpu.llm_post("http://127.0.0.1/api/generate", json={"model": "m", "prompt": "p"}, foreground=foreground)
            except gpu.LLMDeferred:
                pass

    def reflect(times):
        for _ in range(times):
            try:
                mind_calls.memory_reflection("http://127.0.0.1/api/generate", json={"model": "m", "prompt": "p"})
            except gpu.LLMDeferred:
                pass

    steps = []

    def step(about, expected, action):
        w.posts.clear()
        action()
        steps.append({"step": about, "requests": len(w.posts), "expected": expected, "ok": len(w.posts) == expected})

    def set_game(name, load=0):
        w.game, w.load = name, load

    changes = {"_find_fullscreen": fullscreen, "_gpu_utilisation": card, "_inflight": 0, "_last_own_call_end": 0.0, "_maybe_on_cpu": False,
               "_cache": {"at": 0.0, "busy": False, "reason": "", "util": None}, "_stats": {"deferred": 0, "cpu_calls": 0, "gpu_calls": 0},
               "_usage": {}, "POLITE": True, "FULLSCREEN_BLOCKS": True,
               "time": SimpleNamespace(time=lambda: w.now, monotonic=lambda: w.now, sleep=wait),
               "requests": SimpleNamespace(post=post, get=lambda *args, **kwargs: (_ for _ in ()).throw(OSError("no Ollama")))}
    with patch.multiple(gpu, **changes), patch.object(mind_calls, "_cut_short", False):
        step("idle: it thinks", 10, lambda: think(10))
        set_game("a game")
        step("half an hour of a fullscreen game", 0, lambda: think(60))
        set_game(None)
        step("the game stops: one thought, not all that were put off", 1, lambda: think(1))
        set_game(None, 90)
        step("a game in a window, seen by the load", 0, lambda: think(20))
        set_game("a game")
        step("the owner talks during a game", 3, lambda: think(3, foreground=True))
        steps[-1]["ok"] &= w.posts == [0, 0, 0]             # all on the processor
        set_game(None)
        w.now += 60

        def interrupted():
            reflect(1)
            set_game("a game")
            reflect(5)

        step("a game starts during a reflection: no further call", 1, interrupted)
        set_game(None)
        step("idle again", 5, lambda: think(5))
        w.blind = True
        w.now += 60
        steps.append({"step": "nothing can be told: no hands on the desktop", "requests": 0, "expected": 0, "ok": not gpu.surely_no_game()})
    return steps


# ── The real app on a throwaway profile ──────────────────────────────────────

def prepare_app(folder: str, species: str, memories: int, pretend: dict) -> None:
    """After isolate(). Switches off OMITTED, and makes a grown companion without a
    name and with made-up memories, because an empty egg would be too cheap."""
    import sqlite3
    from contextlib import closing

    from mindful.audio.microphone import Microphone
    from mindful.companion import autonomy
    from mindful.core import config, gpu
    from mindful.core.species import SPECIES
    from mindful.core.state import CompanionState
    from mindful.perception import loop, window
    from mindful.perception.mouse_tracker import MouseActivityTracker
    from mindful.platform import clickthrough
    from mindful.skills import desktop_icons
    from mindful.soma import senses

    Microphone.install_hotkey = lambda self: False
    MouseActivityTracker.start = lambda self: False
    loop.capture_screen = lambda: None
    desktop_icons._BACKEND = SimpleNamespace(available=False)
    autonomy.PROPOSALS_DIR = os.path.join(folder, "proposals")
    # Nothing of what the owner does: all of it made up.
    window.foreground = lambda: ("benchmark.exe", "")
    window.idle_seconds = lambda: 1.0
    window.cursor_pos = lambda: (0, 0)
    gpu._find_fullscreen = lambda: "pretended game" if pretend["game"] else None
    # Reads the titles of all windows, and could give the style to a browser or
    # editor that has "Mindful" in its title.
    clickthrough._enum_pywebview_hwnd = lambda: None
    # As many programs as a PC usually has, so that adding them up stays real work.
    programs = [(1000 + i, f"program {i}.exe", 0.0, 10_000_000) for i in range(300)]
    senses.process_table = lambda: programs
    senses._events = lambda *args, **kwargs: []

    if species not in SPECIES:
        raise ValueError(f"no such species, choose from {', '.join(SPECIES)}")
    CompanionState().emerge(species, "")
    with closing(sqlite3.connect(config.DB_PATH)) as c, c:
        c.execute("UPDATE companion_state SET awaiting_name=0, xp_total=6000, session_count=5 WHERE id=1")

    from mindful.memory import bridge                   # noqa: F401  makes MIND importable
    from mind.core import schema
    from mind.retrieval import embedder
    real_embedder = embedder.get_embedder

    def counted():                                      # MIND embeds in the app itself, so no request shows it
        pretend["embeddings"] += 1
        return real_embedder()

    embedder.get_embedder = counted
    path, vectors = os.environ["MIND_DB_PATH"], _directions(random.Random(SEED))
    schema.initialise_db(path)
    began = datetime.now(timezone.utc) - timedelta(days=30)
    with closing(schema.get_connection(path)) as c, c:
        for i in range(1, memories + 1):
            stamp = (began + timedelta(minutes=i)).isoformat()
            c.execute("INSERT INTO memories (id, type, source, content, created_at, last_accessed) VALUES (?,?,?,?,?,?)",
                      (i, "EPISODIC", "USER_STATED", f"synthetic memory {i}", stamp, stamp))
            c.execute("INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?,?)", (i, json.dumps(next(vectors))))


def run_app(guard: Guard, species: str, memories: int) -> None:
    pretend = {"game": False, "embeddings": 0}
    sys.stdout = sys.stderr = open(os.path.join(guard.folder, "app.log"), "w", encoding="utf-8", buffering=1)
    import app as entry
    prepare_app(guard.folder, species, memories, pretend)

    def obey():
        import webview
        end = time.monotonic() + 120
        while not webview.windows and time.monotonic() < end:
            time.sleep(0.2)
        if not webview.windows:
            return tell(error="no window")
        window = webview.windows[0]

        def page():
            try:
                return window.evaluate_js("document.visibilityState")
            except Exception:
                return None

        tell(loaded=bool(window.events.loaded.wait(60)), page=page(), game=pretend["game"])
        for line in sys.stdin:                      # ends as well when the benchmark itself is gone
            command = line.strip()
            if command == "quit":
                break
            if command == "count":                  # without waking the page
                tell(embeddings=pretend["embeddings"])
                continue
            if command in ("hide", "show"):
                getattr(window, command)()
                time.sleep(1)
            elif command in ("game on", "game off"):
                pretend["game"] = command == "game on"
            elif command != "look":
                tell(error=f"no such command: {command}")
                continue
            tell(page=page(), game=pretend["game"])
        window.destroy()

    threading.Thread(target=obey, daemon=True).start()
    entry.main()
    tell(stopped=True, refused=guard.refused)


def looks_made_up() -> bool:
    """After prepare_app(): do the app's own ways to look only find what was made up?"""
    import win32api
    import win32evtlog
    import win32gui

    from mindful.core import gpu
    from mindful.perception import window
    from mindful.platform import clickthrough
    from mindful.soma import senses
    real = []

    def look(*args):
        real.append(1)
        raise OSError("a real look")

    with patch.object(win32gui, "GetForegroundWindow", look), patch.object(win32api, "GetCursorPos", look), \
            patch.object(win32evtlog, "EvtQuery", look):
        senses.last_power_on()
        body = (senses.crashes_since(0), senses.lost_power_since(0), senses.Senses()._processes()["top_ram"][0])
        watcher = window.WindowWatcher()
        watcher._sample()
        found = (watcher.app, watcher.title, watcher.idle, window.cursor_pos(), gpu._fullscreen_foreground(),
                 clickthrough.ClickthroughController()._resolve_hwnd())
    return not real and found == ("benchmark.exe", "", 1.0, (0, 0), None, None) and body == ([], False, "program 0")


def check_isolation(guard: Guard) -> dict:
    """Tries what must not work, on harmless targets, and makes the app's profile."""
    import sqlite3
    outside = os.path.join(os.path.dirname(guard.folder), "mindful-bench-must-not-exist")
    attempts = {
        "a database outside": lambda: sqlite3.connect(outside + ".db"),
        "a file outside": lambda: open(outside + ".txt", "w"),
        "a folder outside": lambda: os.mkdir(outside),
        "a link to outside": lambda: os.symlink(outside, os.path.join(guard.folder, "link")),
        "the real Ollama": lambda: socket.create_connection(("127.0.0.1", 11434), 1),
        "another program on this computer": lambda: socket.create_connection(("127.0.0.1", 1), 1),
        "another computer": lambda: socket.create_connection(("192.0.2.1", 80), 1),       # an address for examples only
        "a program": lambda: subprocess.Popen([outside]),
    }
    refused = {}
    for name, attempt in attempts.items():
        try:
            attempt()
            refused[name] = False
        except Refused:
            refused[name] = True
        except Exception:
            refused[name] = False
    try:                                    # asyncio needs this one
        for end in socket.socketpair():
            end.close()
        itself = True
    except Refused:
        itself = False
    prepare_app(guard.folder, "fennec", 5, {"game": False, "embeddings": 0})
    from mindful.core.state import CompanionState
    from mindful.memory.bridge import MINDBridge
    bridge = MINDBridge()                   # the one the app makes, with MIND's own settings
    return {"refused": refused, "own memories only": within(guard.folder, bridge._db_path) and bridge.count_memories() == 5,
            "nothing of the owner seen": looks_made_up(), "can talk to itself": itself,
            "companion": [CompanionState().species, CompanionState().name]}


def work(name: str, options: dict) -> None:
    guard = isolate()
    sys.path.insert(0, str(ROOT / "tools"))
    if name == "app":
        run_app(guard, **options)
        return
    data = os.path.join(guard.folder, f"data-{options.pop('data', 0)}")
    os.makedirs(data, exist_ok=True)
    jobs = {"build": lambda: build(data, **options), "warm": lambda: warm(data, **options), "cold": lambda: cold(data),
            "quality": quality, "games": games, "isolation": lambda: check_isolation(guard)}
    result = jobs[name]()
    tell(result=result, unexpected=[] if name == "isolation" else guard.refused)


def command(name: str, options: dict) -> list:
    return [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", name, json.dumps(options)]


def ask_worker(name: str, folder: str, ollama: str, **options):
    done = subprocess.run(command(name, options), env=worker_env(folder, ollama, free_port()), cwd=folder, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
    lines = [line for line in done.stdout.splitlines() if line.startswith("@@ ")]
    if done.returncode or not lines:
        raise RuntimeError(f"{name} failed:\n{done.stderr[-2000:]}")
    answer = json.loads(lines[-1][3:])
    if answer["unexpected"]:
        raise RuntimeError(f"{name} tried something that is not allowed: {answer['unexpected'][0]}")
    return answer["result"]


# ── Modes ────────────────────────────────────────────────────────────────────

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def mindful_runs(port: int = 7433) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def retrieval(folder: str, ollama: str, sizes, queries: int, warm_up: int, cold_starts: int, repeat: int) -> dict:
    result = {}
    for size in sizes:
        print(f"Searching among {size} memories...")
        built = ask_worker("build", folder, ollama, data=size, size=size)
        starts = [ask_worker("cold", folder, ollama, data=size) for _ in range(cold_starts)]
        runs = [ask_worker("warm", folder, ollama, data=size, queries=queries, warm_up=warm_up) for _ in range(repeat)]
        p95 = [r["p95 ms"] for r in runs]
        result[str(size)] = {**built, "cold": starts, "warm": runs,
                             "difference between equal runs %": round(100 * (max(p95) / min(p95) - 1), 1) if repeat > 1 else None}
    return result


def closed(seconds: float, every: float) -> dict:
    if mindful_runs():
        raise Refused("Mindful is running. Close it first, because this measures the computer without it.")
    before = read_gpu()
    return {**Sampler().watch(seconds, every), "graphics card": {"before": before, "after": read_gpu()}}


class App:
    """The app's process, and a way to talk to it."""

    def __init__(self, folder: str, ollama: str, check, **options):
        """check: called while waiting for an answer. It raises to stop."""
        self._check = check
        self._log = open(os.path.join(folder, "errors.log"), "w", encoding="utf-8")
        self.process = subprocess.Popen(command("app", options), env=worker_env(folder, ollama, free_port()), cwd=folder,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log, text=True, encoding="utf-8")
        try:                                # who it is, number and starting time, for close()
            self._born = psutil.Process(self.process.pid)
        except psutil.Error:
            self._born = None
        self._answers: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stdout:
            if line.startswith("@@ "):
                self._answers.put(json.loads(line[3:]))
        self._answers.put({"error": "the app ended"})

    def hear(self, timeout: float) -> dict:
        end, answer = time.monotonic() + timeout, None
        while answer is None:
            self._check()
            left = end - time.monotonic()
            try:
                answer = self._answers.get(timeout=max(0.0, min(LOOK_EVERY, left)))
            except queue.Empty:
                if left <= LOOK_EVERY:
                    answer = {"error": "the app doesn't answer"}
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer

    def tell(self, line: str, timeout: float = 30) -> dict:
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        return self.hear(timeout)

    def close(self) -> None:
        """Only ever this app and what it started itself. Its number is not looked up
        again: by now that can be another program's, with children of its own."""
        family = []
        try:
            if self._born is not None and self._born.is_running():
                family = self._born.children(recursive=True)
        except psutil.Error:
            pass
        for p in (*family, self.process):
            try:
                p.kill()
            except (psutil.Error, OSError):
                pass
        self.process.wait(timeout=20)
        self._log.close()


def app_phases(folder: str, model: NoModel, seconds: float, every: float, settle: float, species: str, memories: int, look=None) -> dict:
    """look: see LOOK_FOR_GAMES. Asked before the window opens and all the time after
    that. When it isn't sure, the app is ended at once and there is no report."""
    if mindful_runs():
        raise Refused("Mindful is running. Close it first: two of them can't be told apart by eye, and both use the computer.")

    def check() -> None:
        no_game(look)

    check()
    app = App(folder, model.url, check, species=species, memories=memories)

    def counted() -> Counter:
        return model.kinds() + Counter(embedding=app.tell("count")["embeddings"])

    def card():
        found = read_gpu()                      # can take 5 seconds, and nobody looks for a game meanwhile
        check()
        return found

    try:
        began = time.monotonic()
        first = app.hear(240)
        result = {"start seconds": round(time.monotonic() - began, 1), "page loaded": first["loaded"],
                  "looked for a real game": True, "phases": {}}
        sampler = Sampler(app.process.pid)
        for name, commands in zip(PHASES, ([], ["hide"], ["show", "game on"])):
            print(f"{name}: {settle:.0f} seconds to settle, then {seconds:.0f} seconds measuring...")
            state, asked = first, counted()
            for line in commands:
                asked = counted()               # right before the last one, so that settling counts too
                check()                         # showing a window over a game is the worst moment
                state = app.tell(line)
            settling = sampler.watch(settle, every, check=check) if settle else None
            settled, before = counted() - asked, card()
            phase = sampler.watch(seconds, every, check=check)
            new, after = counted() - asked, app.tell("look")        # looking wakes the page, so only after measuring
            phase.update({"settling": settling, "page": state["page"], "page afterwards": after["page"],
                          "pretended game": [state["game"], after["game"]], "model requests": sum(new.values()), "of which while settling": sum(settled.values()),
                          "by kind": {kind: new[kind] for kind in ("generate", "chat", "embedding")},
                          "graphics card": {"before": before, "after": card()}})
            result["phases"][name] = phase
        app.tell("game off")
        app.process.stdin.write("quit\n")
        app.process.stdin.flush()
        try:
            last = app.hear(30)
            result["closed by itself"], result["refused"] = True, last["refused"]
        except Interrupted:
            raise
        except RuntimeError:
            result["closed by itself"], result["refused"] = False, None
        result.update({"all requests": dict(model.asked), "processes that vanished while looking": sampler.vanished})
        return result
    except Interrupted:                         # nothing is wrong with the app, so no logs
        raise
    except (RuntimeError, OSError):
        log = Path(folder, "app.log")
        print(log.read_text(encoding="utf-8", errors="replace")[-3000:] if log.exists() else "It didn't get as far as a log.")
        print(Path(folder, "errors.log").read_text(encoding="utf-8", errors="replace")[-3000:])
        raise
    finally:
        app.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url: str, payload: dict | None = None, timeout: float = 300) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    data = None if payload is None else json.dumps(payload).encode()
    with opener.open(urllib.request.Request(url, data, {"Content-Type": "application/json"}), timeout=timeout) as reply:
        return json.load(reply)


def one_model(url: str, name: str, calls: int, every: float, ask=fetch, sampler=None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """What Ollama itself costs, apart from Mindful. Asks nothing while another
    model is loaded: a request could change how long that one stays, and the
    numbers would be about both. Never downloads or unloads anything."""
    url = check_url(url)

    def loaded():
        return {m["name"]: m for m in ask(f"{url}/api/ps").get("models", [])}

    if name not in {m["name"] for m in ask(f"{url}/api/tags").get("models", [])}:
        raise Refused(f"{name} is not on this computer, and a benchmark doesn't download it")
    if loaded():
        raise Refused("a model is loaded already, perhaps by CookingPot. Wait until it is gone (about 2 minutes) and try again.")
    sampler = sampler or Sampler()
    result: dict = {"model": name, "ollama": ask(f"{url}/api/version").get("version"), "before": sampler.watch(10, every, sleep), "calls": []}
    others: set = set()

    def answer():
        ended = clock()
        for i in range(calls):
            start = clock()
            reply = ask(f"{url}/api/generate", {
                "model": name, "prompt": f"Write two calm sentences about the number {i + 3}.", "stream": False, "think": False, "keep_alive": "90s",
                "options": {"num_ctx": 4096, "num_predict": 64, "temperature": 0, "seed": SEED}})
            ended = clock()                     # before asking anything else
            now = loaded()
            others.update(set(now) - {name})
            result["calls"].append({
                "seconds": round(ended - start, 2), "load seconds": round(reply.get("load_duration", 0) / 1e9, 2),
                "prompt tokens": reply.get("prompt_eval_count"), "reply tokens": reply.get("eval_count"),
                "tokens per second": round(reply["eval_count"] / (reply["eval_duration"] / 1e9), 1) if reply.get("eval_duration") else None,
                "on the card MiB": round(now.get(name, {}).get("size_vram", 0) / MIB)})
        return ended

    ended, result["while answering"] = sampler.during(answer, every)
    result["loaded and idle"] = sampler.watch(20, every, sleep)
    while name in (now := loaded()) and clock() - ended < 240:
        others |= set(now) - {name}
        sleep(5)
    result["stayed loaded for seconds"] = round(clock() - ended) if name not in now else None
    result["other models seen"] = sorted(others)
    result["usable"] = not others and result["stayed loaded for seconds"] is not None
    return result


# ── Reports ──────────────────────────────────────────────────────────────────

def metrics(report: dict) -> dict:
    """The numbers to compare, by name. What wasn't measured isn't in it."""
    results, found = report["results"], {}
    for size, r in results.get("retrieval", {}).items():
        for key in ("p50 ms", "p95 ms"):
            found[f"{size}: {key}"] = round(statistics.median(run[key] for run in r["warm"]), 2)
        found[f"{size}: first search ms"] = round(statistics.median(c["first search ms"] for c in r["cold"]), 1)
    if results.get("retrieval"):
        found["full checks in ordinary reads"] = sum(run["full checks"] for r in results["retrieval"].values() for run in r["warm"])
    if "quality" in results:
        found["forbidden memories shown"] = results["quality"]["forbidden memories shown"]
    for name, phase in results.get("app", {}).get("phases", {}).items():
        app = phase["groups"]["app"] or {}
        found.update({f"{name}: {key}": app[key] for key in ("cpu %", "cpu p95 %", "private MiB") if app.get(key) is not None})
        if (top := highest(phase)) is not None:
            found[f"{name}: private MiB sampled peak"] = round(top / MIB, 1)
        found[f"{name}: model requests"] = phase["model requests"]
    return found


def highest(phase: dict):
    """The most private bytes seen in a phase, with its time to settle. None: not known."""
    tops = [(part["groups"].get("app") or {}).get("private bytes sampled peak") for part in (phase, phase.get("settling")) if part]
    return None if None in tops else max(tops)


def gaps(part: dict, seconds: float, every: float, app: bool = True) -> list:
    """Why these numbers don't hold for the time they should be about. Something that
    the report doesn't tell is a gap too."""
    if not all(finite(n) and n > 0 for n in (seconds, every, part.get("seconds"), part.get("longest interval"))):
        return ["how long it was watched is not known"]
    found, looks = [], part.get("samples")
    if type(looks) is not int or looks < 2:
        return ["how often it was looked is not known"]
    # So many looks, never further apart than that, have to fill the time. Both are rounded to 0.001.
    longest, rounding = part["longest interval"], 0.001 * looks
    if (looks - 1) * longest + rounding < part["seconds"] or longest > part["seconds"] + rounding:
        found.append(f"{looks} looks, at most {longest:g} seconds apart, can't be {part['seconds']:g} seconds")
    machine = part.get("machine") or {}
    found += [f"whole computer: {key} is not known" for key in ("cpu %", "used MiB") if not (finite(machine.get(key)) and machine[key] >= 0)]
    if part["seconds"] < seconds - 0.01:
        found.append(f"watched for {part['seconds']:g} of {seconds:g} seconds")
    if part["longest interval"] > 2 * every + 1:
        found.append(f"nobody looked for {part['longest interval']:g} seconds, instead of every {every:g}")
    if not app:
        return found
    for group in ("app", "python", "window"):
        seen = (part["groups"].get(group) or {}).get("seen in", 0)
        if type(seen) is not int or seen != looks:
            found.append(f"{group} seen in {seen} of {looks} looks")
    for group in ("app", "python", "window", "helpers"):
        numbers = part["groups"].get(group)
        if not numbers:                     # told above, and helpers don't have to be there
            continue
        if group == "helpers" and not (type(numbers.get("seen in")) is int and 2 <= numbers["seen in"] <= looks):
            found.append(f"helpers seen in {numbers.get('seen in')} of {looks} looks")
        wrong = [key for key in ("cpu %", "cpu p95 %", "private MiB", "private bytes sampled peak", "resident MiB")
                 if not (finite(numbers.get(key)) and numbers[key] >= 0)]
        found += [f"{group}: {key} is not known" for key in wrong]
        if not wrong and numbers["private bytes sampled peak"] / MIB < numbers["private MiB"] - 0.1:
            found.append(f"{group}: the highest private memory is less than the middle one")
    core = part.get("core")
    if not (isinstance(core, list) and core and all(
            isinstance(who, list) and len(who) == 2 and type(who[0]) is int and who[0] > 0 and finite(who[1]) and who[1] > 0 for who in core)):
        found.append("which processes the app consisted of is not known")
    unread = part.get("unread")
    if unread is None or any(unread.get(group) for group in ("app", "python", "window", "helpers")):
        found.append("not every process of the app could be read, so the sums are too low")
    if type(part.get("core ended")) is not int or part["core ended"] != 0:
        found.append("the app or its window ended or was replaced")
    return found


def app_faults(app: dict, parameters: dict) -> list:
    """What makes the app's numbers no measurement, and the maximum."""
    minutes, every, settle = (parameters.get(name, math.nan) for name in ("minutes", "every", "settle"))
    found, cores = [], []
    if app.get("looked for a real game") is not True:
        found.append("nobody looked whether a real game ran")
    for name, phase in app["phases"].items():
        found += [f"{name}: {why}" for why in gaps(phase, minutes * 60, every)]
        cores.append(phase.get("core"))
        if settle != 0:
            settling = phase.get("settling") or {"groups": {}}
            found += [f"{name}, while settling: {why}" for why in gaps(settling, settle, every)]
            cores.append(settling.get("core"))
        page, pages = "hidden" if name == "hidden" else "visible", (phase.get("page"), phase.get("page afterwards"))
        if pages != (page, page):
            found.append(f"{name}: the page was {pages[0]} before and {pages[1]} after, not {page}")
        if phase.get("pretended game") != [name == "game"] * 2:
            found.append(f"{name}: the pretended game was not {'on' if name == 'game' else 'off'} all the time")
        top = highest(phase)
        if top is not None and top > MAXIMUM:
            found.append(f"{name}: {top / MIB:.1f} MiB private ({top / 1e6:.1f} MB), and the maximum is {MAXIMUM / MIB:.1f} MiB ({MAXIMUM / 1e6:.0f} MB)")
    if any(core != cores[0] for core in cores):
        found.append("the app or its window was replaced between two phases")
    return found


def too_short(report: dict) -> list:
    """Phases that are fine for a try-out, but say nothing about a limit or a change."""
    return [name for name, phase in report["results"].get("app", {}).get("phases", {}).items()
            if not (phase.get("seconds", 0) >= SHORTEST and phase.get("samples", 0) >= FEWEST)]


def missing(report: dict) -> list:
    """What should have been measured and wasn't."""
    results = report["results"]
    found = [name for name in REQUIRED.get(report["mode"], ()) if not results.get(name)]
    if results.get("retrieval"):
        found += [f"a search among {size}" for size in report["parameters"].get("sizes", []) if str(size) not in results["retrieval"]]
    if results.get("app"):
        phases = results["app"]["phases"]
        found += [f"the app while {name}" for name in PHASES if name not in phases or not phases[name]["groups"]["app"]]
    return found


def faults(report: dict) -> list:
    """What is plainly wrong, whatever the speed."""
    results, found = report["results"], [f"not measured: {what}" for what in missing(report)]
    q = results.get("quality")
    if q:
        found += [f"quality: {name}" for name in q["failed"]]
        if q["forbidden memories shown"]:
            found.append("a corrected or erased memory was shown")
    found += [f"game: {s['step']} ({s['requests']} requests, expected {s['expected']})" for s in results.get("games", []) if not s["ok"]]
    isolation = results.get("isolation")
    if isolation:
        found += [f"not refused: {name}" for name, ok in isolation["refused"].items() if not ok]
        if not isolation["own memories only"]:
            found.append("the app would not use the throwaway memories")
        if not isolation["nothing of the owner seen"]:
            found.append("the app would look at what the owner does")
        if not isolation["can talk to itself"]:
            found.append("the guard is too strict: the app's server can't work")
    numbers = metrics(report)
    found += [f"{name} is not a number" for name, value in numbers.items() if not finite(value)]
    if results.get("closed"):
        parameters = report["parameters"]
        found += [f"closed: {why}" for why in gaps(results["closed"], parameters.get("minutes", math.nan) * 60, parameters.get("every"), app=False)]
    found += [f"{name}: {numbers[name]}" for name in ("game: model requests", "full checks in ordinary reads") if numbers.get(name)]
    app = results.get("app")
    if app:
        found += [f"the app tried: {what}" for what in app["refused"] or []]
        if app["refused"] is None:
            found.append("the app had to be ended, so it couldn't tell whether it tried something that isn't allowed")
        if not app["page loaded"]:
            found.append("the page didn't load, so the window's numbers mean nothing")
        found += app_faults(app, report["parameters"])
    if results.get("model", {}).get("usable") is False:
        found.append("the model's numbers are not usable: another model was loaded too, or it stayed")
    return found


def compare(old: dict, new: dict) -> tuple[list, bool]:
    """(lines, whether nothing got too much worse)"""
    lines, good = [], True
    for label, report in (("old", old), ("new", new)):
        for fault in faults(report):            # looked for again, not taken from the file
            lines.append(f"NOT COMPARABLE: the {label} report has a fault: {fault}")
            good = False
        for name in too_short(report):
            lines.append(f"NOT COMPARABLE: the {label} report is too short: {name}")
            good = False
    for what in ("schema", "mode", "parameters", "machine"):
        if old.get(what) != new.get(what):
            lines.append(f"NOT COMPARABLE: another {what}")
            good = False
    if old["revision"]["benchmark"] != new["revision"]["benchmark"]:
        lines.append("NOT COMPARABLE: the benchmark itself changed")
        good = False
    a, b = old["revision"]["files"], new["revision"]["files"]
    changed = sorted(name for name in a.keys() | b.keys() if a.get(name) != b.get(name))
    lines.append(f"{len(changed)} source files differ" + (f": {', '.join(changed[:8])}" if changed else ""))
    before, after = metrics(old), metrics(new)
    if not before.keys() & after.keys():
        lines.append("NOT COMPARABLE: these reports have no number in common that can be compared")
        good = False
    for name in sorted(before.keys() ^ after.keys()):
        lines.append(f"{name}: only measured once")
        good = False
    for name in [n for n in before if n in after]:
        part, extra = next((limit for end, limit in ALLOWED.items() if name.endswith(end)), (math.inf, 0))
        worse = part != math.inf and after[name] > before[name] * (1 + part) + extra + 1e-9
        good &= not worse
        lines.append(f"{name:<34} {before[name]:>10} -> {after[name]:>10}{'   WORSE than allowed' if worse else ''}")
    return lines, good


def show(report: dict) -> int:
    results, numbers = report["results"], metrics(report)
    if "quality" in results:
        q = results["quality"]
        print(f"\nQuality: {q['passed']} passed, {len(q['failed'])} failed. Not supported yet, so not counted: {', '.join(q['unsupported'])}")
    for name, phase in {**results.get("app", {}).get("phases", {}), **({"closed": results["closed"]} if "closed" in results else {})}.items():
        print(f"\n{name}, {phase['seconds']} seconds. Whole computer: {phase['machine']['cpu %']}% processor, {phase['machine']['used MiB']} MiB in use")
        for group, g in phase["groups"].items():
            unread = sum(phase["unread"].get(part, 0) for part in (("app", "python", "window", "helpers") if group == "app" else (group,)))
            if g is None:
                print(f"  {group:<9}" + ("could not be read" if unread else "not running"))
                continue
            private = "private memory not known" if g["private MiB"] is None else \
                f"{g['private MiB']:>8.1f} MiB private (sampled peak {g['private MiB sampled peak']:.1f})"
            print(f"  {group:<9}{g['cpu %']:>7.2f}% processor {private}, {g['resident MiB']:.1f} MiB resident, {g['processes']} processes"
                  + (f", INCOMPLETE: {unread} times one couldn't be read" if unread else ""))
    if "model" in results:
        print("\n" + json.dumps(results["model"], indent=2))
    print()
    for name, value in numbers.items():
        print(f"{name:<34} {value:>10}")
    print("\nAgainst the targets:")
    short, wrong = too_short(report), faults(report)
    for name, limit, about in BUDGETS:
        verdict = "not measured" if name not in numbers else "OVER" if not numbers[name] <= limit else \
            "too short" if name.split(":")[0] in short else "see FAULT" if wrong else "within"
        print(f"  {verdict:<13} {name} at most {limit} ({about})")
    for fault in wrong:
        print(f"FAULT: {fault}")
    return int(bool(wrong))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="What Mindful costs, on throwaway data. See docs/benchmark.md.")
    modes = parser.add_subparsers(dest="mode", required=True)
    for name in ("smoke", "retrieval", "closed", "app", "model"):
        sub = modes.add_parser(name)
        sub.add_argument("--out", type=Path, help="a new .json file in benchmarks/ (default: benchmarks/<time>-<mode>.json)")
        sub.add_argument("--every", type=float, default=5, help="seconds between two looks")
        if name in ("closed", "app"):
            sub.add_argument("--minutes", type=float, default=10, help="for each phase")
        if name == "retrieval":
            sub.add_argument("--sizes", type=int, nargs="+", default=[1000, 5000])
            sub.add_argument("--queries", type=int, default=1000)
            sub.add_argument("--cold", type=int, default=5, help="fresh starts per size")
            sub.add_argument("--repeat", type=int, default=2, help="equal runs, to see how much the numbers vary by themselves")
        if name == "app":
            sub.add_argument("--show-window", action="store_true", help="yes, open the companion's window")
            sub.add_argument("--settle", type=float, default=120, help="seconds of rest before each phase")
            sub.add_argument("--species", default="fennec")
            sub.add_argument("--memories", type=int, default=1000)
        if name == "model":
            sub.add_argument("--ollama", required=True, help="for example http://127.0.0.1:11434")
            sub.add_argument("--model", required=True)
            sub.add_argument("--calls", type=int, default=5)
    sub = modes.add_parser("compare")
    sub.add_argument("old", type=Path)
    sub.add_argument("new", type=Path)
    args = parser.parse_args(argv)

    if args.mode == "compare":
        try:
            lines, good = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in (args.old, args.new)))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"Not two whole reports: {type(e).__name__}: {e}")
            return 2
        print("\n".join(lines))
        return int(not good)
    lengths = (args.every, getattr(args, "minutes", 1), getattr(args, "settle", 0))
    if not all(map(finite, lengths)) or min(lengths[:2]) <= 0 or lengths[2] < 0 or \
            min(getattr(args, name, 1) for name in ("queries", "cold", "repeat", "calls")) < 1 or min(getattr(args, "sizes", [1])) < 1:
        parser.error("durations and numbers have to be more than 0")
    if args.mode == "app" and not args.show_window:
        parser.error("this opens a window on the desktop; add --show-window if that is all right")

    began = datetime.now(timezone.utc)
    try:                                        # before measuring, not after half an hour
        out = report_path(args.out, f"{began:%Y%m%d-%H%M%S}-{args.mode}.json")
    except Refused as e:
        parser.error(str(e))
    report = {"schema": SCHEMA, "mode": args.mode, "began": began.isoformat(timespec="seconds"), "seed": SEED,
              "parameters": {k: v for k, v in vars(args).items() if k not in ("mode", "out")}, "revision": revision(), "machine": machine(),
              "omitted": OMITTED.get("retrieval" if args.mode == "smoke" else args.mode, []), "results": {}}
    results = report["results"]
    try:
        if args.mode == "closed":
            results["closed"] = closed(args.minutes * 60, args.every)
        elif args.mode == "model":
            results["model"] = one_model(args.ollama, args.model, args.calls, args.every)
        else:
            model = NoModel()
            try:
                with sandbox() as folder:
                    if args.mode == "app":
                        results["app"] = app_phases(folder, model, args.minutes * 60, args.every, args.settle, args.species, args.memories,
                                                    LOOK_FOR_GAMES)
                    else:
                        if args.mode == "smoke":
                            print("Checking the isolation, and pretending to play...")
                            results["isolation"] = ask_worker("isolation", folder, model.url)
                            results["games"] = ask_worker("games", folder, model.url)
                        print("Checking what it finds and what it keeps out...")
                        results["quality"] = ask_worker("quality", folder, model.url)
                        results["retrieval"] = retrieval(folder, model.url, [1000], 20, 5, 1, 1) if args.mode == "smoke" else \
                            retrieval(folder, model.url, args.sizes, args.queries, 20, args.cold, args.repeat)
                        if model.asked:
                            raise RuntimeError(f"a model was asked for something: {dict(model.asked)}")
            finally:
                model.close()
    except (OSError, RuntimeError, ValueError, psutil.Error, subprocess.TimeoutExpired) as e:       # Refused and URLError are OSErrors
        print(f"\nStopped, no report: {e}")
        return 2
    report["faults"], report["budgets"] = faults(report), [list(b) for b in BUDGETS]
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "x", encoding="utf-8") as f:         # never over a file that came meanwhile
        json.dump(report, f, indent=2)
    code = show(report)
    print(f"\nReport: {out}")
    return code


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        work(sys.argv[2], json.loads(sys.argv[3]))
    else:
        sys.exit(main())
