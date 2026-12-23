"""Copy this repository's code into the installed Mindful/ and MIND/ next to it.

    python tools/sync_live.py          show what would change
    python tools/sync_live.py --go     copy

Personal data is never touched: only files tracked by git are copied, and data/
and .env are not tracked. A live file edited by hand (its content is in no
commit) stops the copy, so nothing is lost.
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LIVE = REPO.parent
PARTS = ("Mindful/app.py", "Mindful/mindful/", "Mindful/frontend/", "Mindful/tests/", "Mindful/requirements.txt",
         "Mindful/install.bat", "Mindful/install.sh", "MIND/mind/", "MIND/docs/", "MIND/build.bat")


def git(*args, data=None) -> bytes:
    return subprocess.run(["git", "-C", str(REPO), *args], input=data, capture_output=True, check=True).stdout


def norm(b: bytes) -> bytes:
    return b.replace(b"\r\n", b"\n")


def known(path: str, content: bytes) -> bool:
    """Was this exact content ever committed at this path?"""
    blob = git("hash-object", "--stdin", data=norm(content)).decode().strip()
    log = git("log", "--all", "--format=", "--raw", "--no-abbrev", "--", path).decode()
    return blob in log


def main() -> int:
    go = "--go" in sys.argv
    changes, blocked = [], []
    for path in git("ls-files", "-z").decode().split("\0"):
        if not path or not path.startswith(PARTS):
            continue
        src, dst = REPO / path, LIVE / path
        new = src.read_bytes()
        if dst.exists():
            old = dst.read_bytes()
            if norm(old) == norm(new):
                continue
            if not known(path, old):
                blocked.append(path)
                continue
        changes.append((path, dst, new))
    for path, _, _ in changes:
        print("copy" if go else "would copy", path)
    for path in blocked:
        print("EDITED BY HAND, not copied:", path)
    if blocked:
        print("Nothing copied. Bring those edits into the repository first.")
        return 1
    if go:
        for _, dst, new in changes:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(new)
    print(f"{len(changes)} file(s) {'copied' if go else 'differ'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
