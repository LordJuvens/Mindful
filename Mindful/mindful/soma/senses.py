"""Raw readings of the machine. Read-only, and each one may be missing (None)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime, timezone

try:
    import psutil
except ImportError:          # the being then simply has no body sense
    psutil = None

GPU_EVERY_S = 15
PROCS_EVERY_S = 30
SLOW_EVERY_S = 60
_IGNORED = {"system idle process", "system", "memory compression", "registry", ""}


def _number(text: str):
    try:
        return float(text)
    except ValueError:
        return None


def read_gpu() -> dict:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.splitlines()[0].split(",")
        return {"gpu": _number(out[0]), "gpu_temp": _number(out[1])}
    except Exception:
        return {"gpu": None, "gpu_temp": None}


def _events(log: str, query: str, limit: int = 20) -> list[tuple[float, list[str]]]:
    """Newest Windows event log entries for an XPath query: (time, data strings)."""
    if sys.platform != "win32":
        return []
    try:
        import xml.etree.ElementTree as ET

        import win32evtlog
        ns = "{http://schemas.microsoft.com/win/2004/08/events/event}"
        handle = win32evtlog.EvtQuery(
            log, win32evtlog.EvtQueryChannelPath | win32evtlog.EvtQueryReverseDirection, query)
        found = []
        for item in win32evtlog.EvtNext(handle, limit):
            root = ET.fromstring(win32evtlog.EvtRender(item, win32evtlog.EvtRenderEventXml))
            stamp = root.find(f"{ns}System/{ns}TimeCreated").get("SystemTime")[:19]
            when = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).timestamp()
            found.append((when, [d.text or "" for d in root.iter(f"{ns}Data")]))
        return found
    except Exception:
        return []


def crashes_since(since: float) -> list[tuple[float, str]]:
    """Programs that crashed: (time, program). Names only."""
    q = "*[System[Provider[@Name='Application Error'] and EventID=1000]]"
    return [(t, os.path.basename(d[0])) for t, d in _events("Application", q) if t > since and d and d[0]]


def last_power_on() -> float:
    """When the machine last came up. A Windows shutdown with Fast Startup keeps the
    uptime clock running, so the boot event is asked first."""
    boots = _events("System", "*[System[Provider[@Name='Microsoft-Windows-Kernel-Boot'] and EventID=27]]", 1)
    booted = psutil.boot_time() if psutil else 0.0
    return max([booted] + [t for t, _ in boots])


def lost_power_since(since: float) -> bool:
    """Did it go down without a proper shutdown?"""
    q = "*[System[Provider[@Name='Microsoft-Windows-Kernel-Power'] and EventID=41]]"
    return any(t > since for t, _ in _events("System", q, 3))


def process_table() -> list[tuple[int, str, float, int]]:
    """All programs: (pid, name, processor seconds used, bytes of memory)."""
    if sys.platform != "win32":
        rows = []
        for p in psutil.process_iter(["name", "cpu_times", "memory_info"]):
            t, m = p.info["cpu_times"], p.info["memory_info"]
            if t and m:
                rows.append((p.pid, p.info["name"] or "", t.user + t.system, m.rss))
        return rows
    # One system call for everything takes milliseconds; asking process by process
    # takes over a second. Offsets are those of SYSTEM_PROCESS_INFORMATION (64 bit).
    import ctypes
    import struct
    size, need = 1 << 20, ctypes.c_ulong()
    while True:
        buf = ctypes.create_string_buffer(size)
        status = ctypes.windll.ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(need)) & 0xFFFFFFFF
        if status == 0:
            break
        if status != 0xC0000004 or size > 1 << 26:      # anything but "buffer too small"
            return []
        size *= 2
    rows, at = [], 0
    while True:
        step, = struct.unpack_from("<I", buf, at)
        user, kernel = struct.unpack_from("<qq", buf, at + 40)
        length, = struct.unpack_from("<H", buf, at + 56)
        text, = struct.unpack_from("<Q", buf, at + 64)
        pid, = struct.unpack_from("<Q", buf, at + 80)
        mem, = struct.unpack_from("<Q", buf, at + 144)
        rows.append((pid, ctypes.wstring_at(text, length // 2) if text else "", (user + kernel) / 1e7, mem))
        if not step:
            return rows
        at += step


class Senses:
    """Keeps slow readings cached so that a sample every few seconds stays cheap."""

    def __init__(self):
        self._at: dict[str, float] = {}
        self._cache: dict[str, dict] = {}
        self._io = None
        self._cpus = (psutil.cpu_count() or 1) if psutil else 1
        self._procs: dict[int, float] = {}
        self._procs_at = 0.0
        self._crash_seen = time.time()
        if psutil:
            psutil.cpu_percent(None)

    def _every(self, key: str, seconds: float, read) -> dict:
        now = time.time()
        if now - self._at.get(key, 0) >= seconds:
            self._at[key] = now
            try:
                self._cache[key] = read()
            except Exception as e:
                print(f"[soma] {key} sense failed (non-fatal): {e}")
                self._cache.setdefault(key, {})
        return self._cache[key]

    def _flow(self) -> dict:
        net, disk, now = psutil.net_io_counters(), psutil.disk_io_counters(), time.time()
        cur = (now, net.bytes_recv + net.bytes_sent, (disk.read_bytes + disk.write_bytes) if disk else 0)
        old, self._io = self._io, cur
        if not old or now <= old[0]:
            return {"net_mbs": 0.0, "disk_mbs": 0.0}
        dt = now - old[0]
        return {"net_mbs": max(0, cur[1] - old[1]) / dt / 1e6, "disk_mbs": max(0, cur[2] - old[2]) / dt / 1e6}

    def _processes(self) -> dict:
        """Which program works hardest and which holds the most memory."""
        now, rows = time.time(), process_table()
        old, self._procs = self._procs, {pid: used for pid, _, used, _ in rows}
        dt, self._procs_at = now - self._procs_at, now
        cpu: dict[str, float] = {}
        ram: dict[str, float] = {}
        for pid, name, used, mem in rows:
            name = name.removesuffix(".exe")
            if name.lower() in _IGNORED:
                continue
            ram[name] = ram.get(name, 0) + mem / 1e9
            if pid in old:
                cpu[name] = cpu.get(name, 0) + max(0.0, used - old[pid]) / dt / self._cpus * 100
        top = lambda d: max(d.items(), key=lambda kv: kv[1]) if d else (None, 0.0)
        return {"top_cpu": top(cpu), "top_ram": top(ram)}

    def _slow(self) -> dict:
        drives = {}
        for part in psutil.disk_partitions(all=False):
            if not part.fstype or "cdrom" in part.opts:
                continue
            try:
                use = psutil.disk_usage(part.mountpoint)
                drives[part.device.rstrip("\\")] = (use.free / 1e9, use.total / 1e9)
            except OSError:
                continue
        since, self._crash_seen = self._crash_seen, time.time()
        # The log can lag a little, so look back a few seconds further.
        crashed = [name for t, name in crashes_since(since - 5)]
        home = os.environ.get("SystemDrive", "/")
        battery = psutil.sensors_battery()
        return {
            "drives": drives, "home_drive": home if home in drives else next(iter(drives), None),
            "crashes": crashed, "battery": None if battery is None else battery.percent,
            "plugged": None if battery is None else bool(battery.power_plugged),
            "online": any(s.isup and n.lower() not in ("lo", "loopback pseudo-interface 1")
                          for n, s in psutil.net_if_stats().items()),
        }

    def sample(self) -> dict | None:
        if psutil is None:
            return None
        s = {"t": time.time(), "cpu": psutil.cpu_percent(None), "ram": psutil.virtual_memory().percent,
             "awake_h": (time.time() - psutil.boot_time()) / 3600}
        s.update(self._flow())
        s.update(self._every("gpu", GPU_EVERY_S, read_gpu))
        s.update(self._every("programs", PROCS_EVERY_S, self._processes))
        slow = self._every("slow", SLOW_EVERY_S, self._slow)
        s.update(slow)
        slow["crashes"] = []      # each crash is felt once
        return s
