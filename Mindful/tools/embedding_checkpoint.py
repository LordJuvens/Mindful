"""
embedding_checkpoint.py: write down exactly which embedding model is on this PC.

    .venv\\Scripts\\python.exe -B tools\\embedding_checkpoint.py            only look
    .venv\\Scripts\\python.exe -B tools\\embedding_checkpoint.py --write    save the manifest
    .venv\\Scripts\\python.exe -B tools\\embedding_checkpoint.py --write --replace

It reads the files of the model that MIND uses already, and adds the versions of the
libraries. It loads no model, downloads nothing, starts nothing, and opens no
database. Without a manifest the separate embedding worker can't be used at all.

Replacing it is a decision, not a repair: another model or another library can give
other vectors, and those may not be mixed with the ones that are stored.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mindful.memory import embedding_transport as transport
from mindful.memory import embedding_worker as wire


def build(folder: Path, library=version) -> dict:
    """The manifest of the revision that is in use there. Raises OSError or ValueError."""
    revision = transport.current_revision(folder)
    place = folder / "snapshots" / revision
    names = wire.files_below(place)
    if not names:
        raise ValueError("the cached model is incomplete")
    return wire.check_manifest({
        "format": 1, "model": wire.MODEL, "revision": revision, "dimensions": wire.DIMENSIONS, "normalized": True,
        "libraries": {name: library(name) for name in wire.LIBRARIES},
        "files": {name: wire.file_print(place / name) for name in names},
    })


def other_revisions(folder: Path, manifest: dict) -> dict:
    """{revision: whether it is the same model}. Vectors stored earlier may come from
    one of these. Only the README may differ."""
    def model(files: dict) -> dict:
        return {name: about for name, about in files.items() if name != "README.md"}

    found = {}
    for place in sorted((folder / "snapshots").iterdir()):
        if place.is_dir() and place.name != manifest["revision"]:
            found[place.name] = model({n: wire.file_print(place / n) for n in wire.files_below(place)}) == model(manifest["files"])
    return found


def save(manifest: dict, path: Path, replace: bool = False) -> str:
    """'saved', 'the same' or 'another one is there'."""
    if path.exists():
        try:
            if transport.read_manifest(path) == manifest:
                return "the same"
        except ValueError:
            pass
        if not replace:
            return "another one is there"
    new = path.with_suffix(".new")
    new.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(new, path)
    return "saved"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Write down exactly which embedding model is on this PC.")
    parser.add_argument("--write", action="store_true", help="save the manifest")
    parser.add_argument("--replace", action="store_true", help="also when there is another one")
    options = parser.parse_args(argv)
    try:
        manifest = build(transport.model_folder())
        others = other_revisions(transport.model_folder(), manifest)
    except (OSError, ValueError, PackageNotFoundError) as e:
        print(f"No manifest: {type(e).__name__}. The model isn't in the cache, or not as expected.")
        return 2
    print(f"model     {manifest['model']}\nrevision  {manifest['revision']}\nfiles     {len(manifest['files'])}, "
          f"{sum(f['size'] for f in manifest['files'].values()) / 1e6:.1f} MB")
    for name, found in manifest["libraries"].items():
        print(f"library   {name} {found}")
    print(f"identity  {wire.fingerprint(manifest).hex()}")
    for revision, same in others.items():
        print(f"also here {revision}: {'the same model' if same else 'ANOTHER MODEL; do not mix its vectors with these'}")
    if options.write:
        outcome = save(manifest, transport.MANIFEST, options.replace)
        print(f"manifest  {outcome}")
        return 0 if outcome != "another one is there" else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
