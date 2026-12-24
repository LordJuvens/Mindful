"""
tidy_nest.py — Learning to keep one small corner of the world tidy.

The "nest" is a single folder the being is allowed to look after (config.NEST_DIR,
defaulting to a folder inside Mindful so nothing of the user's is touched unless
they point the nest at a real directory). When it has the skill and permission,
the being can tidy the nest by filing loose files into type-based subfolders —
images into images/, documents into documents/, and so on.

Safety, again, is the design:

  • It works ONLY inside the nest folder. Paths are resolved and checked to be
    within the nest before anything moves; anything that would escape is
    refused. It cannot wander up into the user's wider filesystem.

  • It only ever MOVES files into subfolders of the nest. It never deletes,
    never overwrites (if a destination already exists, it leaves the file
    alone), never renames beyond foldering.

  • Every move is reversible — the (source, destination) pair is returned as an
    undo token and logged, so a tidy can be fully undone.

  • Without permission, "practice" is a read-only survey of the nest. The being
    learns what's there without moving anything.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from mindful.core.config import NEST_DIR
from mindful.skills.base import PracticeContext, PracticeResult, Skill


# Map file extensions to the subfolder they belong in.
_CATEGORIES = {
    "images": {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".heic"},
    "documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt"},
    "spreadsheets": {".xls", ".xlsx", ".csv", ".tsv", ".ods"},
    "code": {".py", ".js", ".ts", ".html", ".css", ".json", ".sh", ".c", ".cpp", ".rs"},
    "archives": {".zip", ".tar", ".gz", ".7z", ".rar"},
    "audio": {".mp3", ".wav", ".flac", ".ogg", ".m4a"},
    "video": {".mp4", ".mov", ".avi", ".mkv", ".webm"},
}
# Subfolders the being itself creates — never treated as loose files to file.
_OWN_FOLDERS = set(_CATEGORIES.keys()) | {"misc"}


def _category_for(suffix: str) -> str:
    s = suffix.lower()
    for folder, exts in _CATEGORIES.items():
        if s in exts:
            return folder
    return "misc"


def _within(child: Path, parent: Path) -> bool:
    """True if `child` is inside `parent` (after resolution)."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except Exception:
        return False


class TidyNestSkill(Skill):
    """File one loose item in the nest into its category subfolder."""

    key = "tidy_nest"
    label = "Tidy its nest"
    description = (
        "Keep one small folder tidy by filing loose items into neat subfolders "
        "— only inside its own nest, and always reversibly."
    )
    needs_permission = True
    interactive = False

    def _nest(self) -> Path:
        nest = Path(NEST_DIR)
        nest.mkdir(parents=True, exist_ok=True)
        return nest

    def _loose_files(self, nest: Path) -> list:
        """Loose files directly in the nest (not already in a category folder)."""
        out = []
        try:
            for p in nest.iterdir():
                if p.is_file() and not p.name.startswith("."):
                    out.append(p)
        except Exception:
            pass
        return out

    def practice(self, ctx: PracticeContext) -> PracticeResult:
        nest = self._nest()
        loose = self._loose_files(nest)

        # ── Without permission → survey only (read-only) ─────────────────────
        if not ctx.permission_granted:
            return PracticeResult(
                ok=True,
                detail=(f"surveyed the nest — {len(loose)} loose item(s) "
                        "(no permission to tidy)"),
                real=False,
            )

        if not loose:
            return PracticeResult(
                ok=True, detail="checked the nest; already tidy", real=False
            )

        # File exactly one item per practice — small, observable steps.
        src = loose[0]
        category = _category_for(src.suffix)
        dest_dir = nest / category
        dest = dest_dir / src.name

        # Safety: both src and dest must live inside the nest, and we never
        # overwrite an existing destination.
        if not _within(src, nest) or not _within(dest_dir, nest):
            return PracticeResult(ok=False, detail="refused: path escaped the nest", real=False)
        if dest.exists():
            return PracticeResult(
                ok=True,
                detail=f"left {src.name} alone (a file already sits in {category}/)",
                real=False,
            )

        if not ctx.still_allowed():
            return PracticeResult(ok=False, detail="left the nest alone (a game, can't tell if there is one, or no permission any more)", real=False)

        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        except Exception as e:
            return PracticeResult(ok=False, detail=f"couldn't file {src.name}: {e}", real=False)

        token = {"from": str(dest), "to": str(src)}  # to undo: move back
        ctx.announce({
            "type": "SKILL_PRACTICE",
            "skill": self.key,
            "content": "",
            "detail": f"filed {src.name} into {category}/",
        })
        return PracticeResult(
            ok=True,
            detail=f"filed {src.name} into {category}/",
            real=True,
            undo_token=token,
        )

    def undo(self, token: dict, ctx: PracticeContext) -> bool:
        """Move a filed item back to where it was."""
        nest = self._nest()
        try:
            src = Path(token["from"])  # where it is now (in category folder)
            dst = Path(token["to"])    # where it was (loose in nest)
            if not _within(src, nest) or not _within(dst, nest):
                return False
            if not src.exists() or dst.exists():
                return False
            shutil.move(str(src), str(dst))
            return True
        except Exception:
            return False
