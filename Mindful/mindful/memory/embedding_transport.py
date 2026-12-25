"""
embedding_transport.py: starts, talks to and ends one embedding worker on Windows.

The Worker that embedding_supervisor.py asks for. Used by embedding_service.py,
which is off unless the owner switches it on. It never makes anything up: there is a
vector from the exact checkpoint, or there is an error.

Who owns the process:

    1  A job is made that ends everything in it when its last handle is closed.
       Only Mindful has that handle, and no other process can inherit it. So when
       Mindful crashes, Windows ends the worker.
    2  The worker is made suspended, put in the job, and looked at whether it is in
       there. Only then may it run its first instruction. The job doesn't allow
       leaving it, also not for a program the worker would start.
    3  terminate() returns only when Windows says that the process has ended and
       that the job is empty. Until then nobody can start another one.

Nothing here waits for the worker, except terminate(), and that at most STOP_WAIT
seconds. Writing never blocks and goes on at the next poll(); reading takes only
what is there already. There is no thread, and nothing is logged.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from mindful.memory import embedding_worker as wire
from mindful.memory.embedding_supervisor import Request, Response

STOP_WAIT = 3.0
PIPE_BYTES = 128 * 1024
CHUNK = 4096
MANIFEST = Path(__file__).with_name("embedding_checkpoint.json")    # made by tools/embedding_checkpoint.py
_WORKER = Path(__file__).with_name("embedding_worker.py")


class TransportError(RuntimeError):
    """Never contains a text, a path or a message of the worker."""


# ── The exact checkpoint ─────────────────────────────────────────────────────

def read_manifest(path=MANIFEST) -> dict:
    """OSError when there is none, ValueError when it can't be used."""
    with open(path, "rb") as file:
        data = file.read(64 * 1024 + 1)
    if len(data) > 64 * 1024:
        raise wire.BadManifest("the manifest is too large")
    return wire.check_manifest(json.loads(data))


def model_folder(env=None) -> Path:
    """Where Hugging Face keeps this model, by its own rules."""
    env = os.environ if env is None else env
    if env.get("HF_HUB_CACHE"):
        hub = Path(env["HF_HUB_CACHE"])
    elif env.get("HF_HOME"):
        hub = Path(env["HF_HOME"]) / "hub"
    else:
        hub = Path(env.get("USERPROFILE") or env.get("HOME") or Path.home()) / ".cache" / "huggingface" / "hub"
    return hub / f"models--sentence-transformers--{wire.MODEL}"


def current_revision(folder: Path) -> str:
    """The one MIND would load: it asks for the model by name, and that is this one."""
    with open(folder / "refs" / "main", "rb") as file:
        found = file.read(100).decode("ascii").strip()
    if not wire._HEX40.fullmatch(found):
        raise ValueError("the cached model has no usable revision")
    return found


def snapshot(manifest: dict, folder=None) -> Path:
    """The folder of exactly this revision. Refuses when MIND would use another one
    by now: their vectors may not be mixed. What is in it, the worker checks."""
    folder = model_folder() if folder is None else Path(folder)
    if current_revision(folder) != manifest["revision"]:
        raise ValueError("the cached model is another revision")
    place = (folder / "snapshots" / manifest["revision"]).absolute()
    if not place.is_dir():
        raise ValueError("the cached model is incomplete")
    return place


def check_here(manifest: dict, folder=None) -> None:
    """Raises unless MIND, in this process, would load exactly the model and libraries
    of the manifest. Reads all of the model, so not while a lock is held."""
    if not wire.same_files(snapshot(manifest, folder), manifest):
        raise ValueError("the cached model has other files")
    if not wire.same_libraries(manifest):
        raise ValueError("the libraries are other versions")


# ── Whether its vectors were ever compared with MIND's ───────────────────────

PARITY = Path(__file__).with_name("embedding_parity.json")          # made by tools/embedding_bench.py
CLOSE_ENOUGH = 1e-5         # the largest difference in one number that can't change which memories are found, except for near ties


def parity_record(manifest: dict, largest, texts) -> dict:
    """Of one comparison. Holds only for this manifest, this program of the worker, and
    this version of MIND's embed(). Says nothing about vectors stored before."""
    from mindful.memory import recall
    return {"format": 1, "manifest": wire.fingerprint(manifest).hex(), "worker": wire.file_print(_WORKER)["sha256"],
            "mind": recall._KNOWN["mind.retrieval.embedder"], "texts": texts, "largest difference": largest}


def check_parity(manifest: dict, path=None) -> None:
    """OSError when nothing was ever compared, ValueError when it was something else
    or the difference was too large."""
    with open(PARITY if path is None else path, "rb") as file:
        data = file.read(4097)
    found = json.loads(data) if len(data) <= 4096 else None
    if type(found) is dict:
        largest, texts = found.get("largest difference"), found.get("texts")
        if (type(largest) is float and 0 <= largest <= CLOSE_ENOUGH and type(texts) is int and texts > 0
                and found == parity_record(manifest, largest, texts)):
            return
    raise ValueError("this worker was not compared with MIND")


# ── Windows ──────────────────────────────────────────────────────────────────

class WindowsApi:
    """The few calls that are needed, one method each, so that tests can replace
    them. Each raises OSError when Windows says no."""

    KILL_ON_CLOSE, ACTIVE, MEMORY, NO_DIALOG = 0x2000, 0x8, 0x200, 0x400
    MAY_LEAVE = 0x800 | 0x1000              # both ways of breaking away. Never set, and looked at afterwards
    PROCESSES = 4                           # the venv's python.exe starts the real one; a console host may count too
    BYTES = 4 * 1024 ** 3                   # against something running wild. Not a target, and not measured
    SUSPENDED, BELOW_NORMAL, NO_WINDOW = 0x4, 0x4000, 0x08000000

    def __init__(self):
        if sys.platform != "win32":
            raise OSError("only on Windows")
        import _winapi
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                        ("smallest", ctypes.c_size_t), ("largest", ctypes.c_size_t), ("active", wintypes.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                        ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

        class Accounting(ctypes.Structure):
            _fields_ = [("times", ctypes.c_int64 * 4), ("faults", wintypes.DWORD), ("total", wintypes.DWORD),
                        ("active", wintypes.DWORD), ("ended", wintypes.DWORD)]

        self._winapi, self._ctypes, self._Extended, self._Accounting = _winapi, ctypes, Extended, Accounting
        # An own copy of the library: ctypes.windll is shared with others, who may set other types.
        dll = self._dll = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, dword, flag, pointer = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
        for name, result, arguments in (
            ("CreateJobObjectW", handle, [pointer, wintypes.LPCWSTR]),
            ("SetInformationJobObject", flag, [handle, ctypes.c_int, pointer, dword]),
            ("QueryInformationJobObject", flag, [handle, ctypes.c_int, pointer, dword, pointer]),
            ("AssignProcessToJobObject", flag, [handle, handle]),
            ("IsProcessInJob", flag, [handle, handle, ctypes.POINTER(wintypes.BOOL)]),
            ("TerminateJobObject", flag, [handle, wintypes.UINT]),
            ("ResumeThread", dword, [handle]),
            ("SetNamedPipeHandleState", flag, [handle, ctypes.POINTER(dword), pointer, pointer]),
            ("WriteFile", flag, [handle, ctypes.c_char_p, dword, ctypes.POINTER(dword), pointer]),
        ):
            function = getattr(dll, name)
            function.restype, function.argtypes = result, arguments

    def _need(self, worked):
        if not worked:
            raise OSError(f"Windows error {self._ctypes.get_last_error()}")
        return worked

    def new_job(self) -> int:
        c = self._ctypes
        job = self._need(self._dll.CreateJobObjectW(None, None))       # no name, so nobody else can open it
        try:
            wanted = self._Extended()
            wanted.basic.flags = self.KILL_ON_CLOSE | self.ACTIVE | self.MEMORY | self.NO_DIALOG
            wanted.basic.active, wanted.job_memory = self.PROCESSES, self.BYTES
            self._need(self._dll.SetInformationJobObject(job, 9, c.byref(wanted), c.sizeof(wanted)))
            found = self._Extended()
            self._need(self._dll.QueryInformationJobObject(job, 9, c.byref(found), c.sizeof(found), None))
            if not found.basic.flags & self.KILL_ON_CLOSE or found.basic.flags & self.MAY_LEAVE:
                raise OSError("the job doesn't hold")
        except BaseException:
            self.close(job)
            raise
        return job

    def pipe(self, size: int) -> tuple:
        return self._winapi.CreatePipe(None, size)                      # not inheritable

    def for_child(self, handle: int) -> int:
        w = self._winapi
        me = w.GetCurrentProcess()
        return w.DuplicateHandle(me, handle, me, 0, True, w.DUPLICATE_SAME_ACCESS)

    def null(self) -> int:
        import msvcrt
        number = os.open(os.devnull, os.O_RDWR)
        try:
            return self.for_child(msvcrt.get_osfhandle(number))
        finally:
            os.close(number)

    def create_suspended(self, argv: list, env: dict, cwd: str, stdin: int, stdout: int, stderr: int) -> tuple:
        """(process, its first thread). It gets those three handles and no others."""
        start = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES, hStdInput=stdin, hStdOutput=stdout, hStdError=stderr,
                                       lpAttributeList={"handle_list": [stdin, stdout, stderr]})
        process, thread, _, _ = self._winapi.CreateProcess(
            argv[0], subprocess.list2cmdline(argv), None, None, True,
            self.SUSPENDED | self.BELOW_NORMAL | self.NO_WINDOW, env, cwd, start)
        return process, thread

    def assign(self, job: int, process: int) -> None:
        self._need(self._dll.AssignProcessToJobObject(job, process))

    def in_job(self, job: int, process: int) -> bool:
        answer = self._ctypes.c_int(0)
        self._need(self._dll.IsProcessInJob(process, job, self._ctypes.byref(answer)))
        return bool(answer.value)

    def resume(self, thread: int) -> None:
        if self._dll.ResumeThread(thread) != 1:                         # how often it was suspended: once, by us
            raise OSError("the worker can't be started")

    def nonblocking(self, handle: int) -> None:
        mode = self._ctypes.c_ulong(1)                                  # PIPE_NOWAIT, read as bytes
        self._need(self._dll.SetNamedPipeHandleState(handle, self._ctypes.byref(mode), None, None))

    def write(self, handle: int, data: bytes) -> int:
        """How much went in; 0 when there is no room now."""
        done = self._ctypes.c_ulong(0)
        self._need(self._dll.WriteFile(handle, data, len(data), self._ctypes.byref(done), None))
        return done.value

    def available(self, handle: int) -> int:
        return self._winapi.PeekNamedPipe(handle, 0)[0]                 # OSError once the worker is gone and all was read

    def read(self, handle: int, size: int) -> bytes:
        return self._winapi.ReadFile(handle, size)[0]

    def kill_job(self, job: int) -> None:
        self._need(self._dll.TerminateJobObject(job, 1))

    def kill_process(self, process: int) -> None:
        self._winapi.TerminateProcess(process, 1)

    def gone(self, process: int, milliseconds: int) -> bool:
        return self._winapi.WaitForSingleObject(process, milliseconds) == self._winapi.WAIT_OBJECT_0

    def active(self, job: int) -> int:
        c, found = self._ctypes, self._Accounting()
        self._need(self._dll.QueryInformationJobObject(job, 1, c.byref(found), c.sizeof(found), None))
        return found.active

    def peak(self, job: int) -> int:
        """The most memory it had reserved at any moment, in bytes. For measuring only."""
        c, found = self._ctypes, self._Extended()
        self._need(self._dll.QueryInformationJobObject(job, 9, c.byref(found), c.sizeof(found), None))
        return found.peak_job

    def close(self, handle: int) -> None:
        self._winapi.CloseHandle(handle)


# ── One worker ───────────────────────────────────────────────────────────────

class WorkerProcess:
    """Made by Launcher. Not for more than one thread at a time."""

    def __init__(self, api, fingerprint: bytes, clock=time.monotonic, sleep=time.sleep):
        self._api, self._fingerprint, self._clock, self._sleep = api, fingerprint, clock, sleep
        self._job = self._process = self._to = self._from = None
        self._out, self._in = bytearray(), bytearray()
        self._waiting = None            # (request, generation) that an answer has to have
        self._greeted = False
        self._ended = False             # nothing is sent or taken any more
        self._confirmed = False         # and it is certain that it is gone

    def start(self, argv: list, env: dict, cwd: str, setup: bytes) -> None:
        """When this raises, terminate() still has to be called."""
        api, borrowed = self._api, []       # borrowed: only for the child, so closed here in every case
        try:
            self._job = api.new_job()
            read, self._to = api.pipe(PIPE_BYTES)
            borrowed.append(read)
            self._from, write = api.pipe(PIPE_BYTES)
            borrowed.append(write)
            api.nonblocking(self._to)
            for handle in (read, write):
                borrowed.append(api.for_child(handle))
            borrowed.append(api.null())
            self._process, thread = api.create_suspended(argv, env, cwd, *borrowed[2:5])
            borrowed.append(thread)
            api.assign(self._job, self._process)
            if api.in_job(self._job, self._process) is not True:
                raise TransportError("the worker is not held")
            api.resume(thread)
        finally:
            for handle in borrowed:
                self._shut(handle)
        self._out += wire.pack(wire.SETUP, 0, 0, setup)
        self._push()

    def _shut(self, handle) -> None:
        try:
            self._api.close(handle)
        except OSError:
            pass

    def _push(self) -> None:
        while self._out:
            part = bytes(self._out[:CHUNK])
            done = self._api.write(self._to, part)
            if not 0 <= done <= len(part):
                raise TransportError("the worker can't be reached")
            del self._out[:done]
            if done < len(part):
                return

    def send(self, request: Request) -> None:
        if self._ended or self._waiting is not None:
            raise TransportError("the worker takes no request now")
        frame = wire.pack(wire.REQUEST, request.request_id, request.generation, request.text.encode("utf-8"))
        self._waiting = (request.request_id, request.generation)
        self._out += frame
        self._push()

    def poll(self):
        """The Response, or None while there is none. Anything unexpected raises, and
        then the supervisor ends this worker."""
        if self._ended:
            raise TransportError("the worker has ended")
        try:
            self._push()
            room = 2 * wire.LARGEST_ANSWER - len(self._in)
            ready = min(self._api.available(self._from), room)
            if ready > 0:
                self._in += self._api.read(self._from, ready)
        except OSError:
            raise TransportError("the worker is gone") from None
        while (frame := self._frame()) is not None:
            kind, request, generation, payload = frame
            if kind == wire.HELLO and not self._greeted:
                if (request, generation) != (0, 0) or payload != wire.GREETING.pack(self._fingerprint, wire.DIMENSIONS):
                    raise TransportError("the worker has another checkpoint")
                self._greeted = True
                continue
            if (kind != wire.VECTOR or not self._greeted or self._out or self._in
                    or self._waiting is None or (request, generation) != self._waiting):
                raise TransportError("the worker gave no usable answer")
            vector = wire.unpack_vector(payload)
            self._waiting = None
            return Response(request, generation, vector)
        return None

    def _frame(self):
        size = wire.HEADER.size
        if len(self._in) < size:
            return None
        kind, request, generation, length = wire.unpack_header(bytes(self._in[:size]))
        if size + length > wire.LARGEST_ANSWER:
            raise TransportError("the worker gave no usable answer")
        if len(self._in) < size + length:
            return None
        payload = bytes(self._in[size:size + length])
        del self._in[:size + length]
        return kind, request, generation, payload

    def terminate(self) -> None:
        """Returns only when it is certain that nothing is left. Otherwise it raises,
        keeps its handles, and can be called again."""
        self._ended, self._waiting = True, None
        self._out.clear()
        self._in.clear()
        if self._confirmed:
            return
        api, until = self._api, self._clock() + STOP_WAIT
        if self._process is not None:
            # Both, and errors don't matter: it may be gone already, or not be in the
            # job yet. What counts is what Windows says below.
            for kill, handle in ((api.kill_job, self._job), (api.kill_process, self._process)):
                try:
                    kill(handle)
                except OSError:
                    pass
            if api.gone(self._process, int(STOP_WAIT * 1000)) is not True:
                raise TransportError("the worker did not end")
        if self._job is not None:
            while api.active(self._job) != 0:
                if self._clock() >= until:
                    raise TransportError("the worker did not end")
                self._sleep(0.01)
        self._confirmed = True
        for handle in (self._to, self._from, self._process, self._job):
            if handle is not None:
                self._shut(handle)
        self._to = self._from = self._process = self._job = None


def worker_env(source=None) -> dict:
    """Only what Python and Windows need, so no key or token of the owner gets in.
    Offline and on the processor; the worker itself says so as well."""
    source = os.environ if source is None else source
    names = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "USERPROFILE", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}
    env = {name: value for name, value in source.items() if name.upper() in names}
    root = next((value for name, value in env.items() if name.upper() == "SYSTEMROOT"), "")
    if root:
        env["PATH"] = os.path.join(root, "System32")
    threads = str(wire.THREADS)
    env.update(USERNAME="mindful-embedding", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
               CUDA_VISIBLE_DEVICES="-1", TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS=threads, MKL_NUM_THREADS=threads)
    return env


class Launcher:
    """The factory for EmbeddingSupervisor. Returns a worker that is wholly owned, or
    raises after cleaning up. A worker that could not be cleaned up is kept, and
    until it is gone there is no other one."""

    def __init__(self, manifest: dict, root, *, api=None, python=None, script=_WORKER):
        manifest = wire.check_manifest(manifest)
        self._setup = json.dumps({"root": str(root), "manifest": manifest}).encode("utf-8")
        self._fingerprint = wire.fingerprint(manifest)
        self._api = WindowsApi() if api is None else api
        self._python = python or sys.executable
        if not self._python or getattr(sys, "frozen", False):
            raise ValueError("there is no Python to start a worker with")
        self._script = str(script)
        self._left = None

    def __call__(self) -> WorkerProcess:
        self.clean_up()
        worker = WorkerProcess(self._api, self._fingerprint)
        try:
            # -I: no PYTHON* settings, no current folder, no user packages. -B: writes no files.
            worker.start([self._python, "-I", "-B", self._script], worker_env(), os.path.dirname(self._python) or None, self._setup)
        except BaseException as e:
            self._left = worker
            self.clean_up()
            if not isinstance(e, Exception):
                raise
            raise TransportError("the worker could not be started") from None
        return worker

    def clean_up(self) -> None:
        """Once more for one that was half made. Raises while that isn't certain."""
        if self._left is not None:
            self._left.terminate()
            self._left = None
