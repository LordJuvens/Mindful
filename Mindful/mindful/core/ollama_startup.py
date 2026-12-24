"""Start an installed local Ollama server on demand, not its models."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests


def local_default(url: str) -> bool:
    """Only start the standard loopback service; never a configured remote host."""
    try:
        u = urlsplit(url)
        return (u.scheme == "http" and u.hostname in {"localhost", "127.0.0.1"}
                and u.port == 11434 and u.username is None and u.password is None
                and u.path in ("", "/") and not u.query and not u.fragment)
    except ValueError:
        return False


def installed_ollama() -> str | None:
    path = shutil.which("ollama")
    candidates = [Path(path)] if path else []
    if sys.platform.startswith("win") and os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Ollama" / "ollama.exe")
    for candidate in candidates:
        if candidate.is_absolute() and candidate.is_file():
            if not sys.platform.startswith("win") or candidate.suffix.lower() == ".exe":
                return str(candidate)
    return None


def probe(url: str, timeout: float = 2.0) -> list[str]:
    with requests.Session() as session:
        if local_default(url):
            session.trust_env = False  # loopback must never use a configured proxy
        reply = session.get(f"{url.rstrip('/')}/api/tags", timeout=timeout, allow_redirects=False)
        if reply.status_code != 200:
            raise requests.HTTPError(f"Ollama returned HTTP {reply.status_code}")
        models = reply.json()["models"]
        if not isinstance(models, list):
            raise ValueError("Invalid Ollama model list")
        return [model["name"] for model in models]


def start_service(executable: str):
    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11434")
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform.startswith("win") else {"start_new_session": True}
    return subprocess.Popen([executable, "serve"], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)


def ensure(url: str, *, wait: float = 6.0) -> list[str] | None:
    """Probe first; launch at most once only after a connection failure.

    No model request, installation, download, Windows startup entry, or service
    termination. A missing executable, bad response or timeout is nonfatal.
    An existing server or another process starting it is left alone.
    """
    try:
        return probe(url)
    except requests.ConnectionError:
        if not local_default(url) or os.environ.get("MINDFUL_AUTO_START_OLLAMA", "1") == "0":
            return None
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError):
        return None
    executable = installed_ollama()
    if not executable:
        return None
    # An existing tray app may have started the service during discovery.
    try:
        return probe(url, timeout=1.0)
    except requests.ConnectionError:
        pass
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError):
        return None
    try:
        start_service(executable)
    except OSError:
        return None
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            return probe(url, timeout=min(0.75, remaining))
        except (requests.ConnectionError, requests.Timeout):
            time.sleep(min(0.25, max(0, deadline - time.monotonic())))
        except (requests.RequestException, OSError, ValueError, KeyError, TypeError):
            return None
    return None