"""Checksums: every copy folder carries a manifest with the SHA-256 of its files."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path

MANIFEST_FILE = "manifest.json"
_CHUNK = 1024 * 1024


def sha256_file(path: str | os.PathLike) -> str:
    """Hex SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(folder: str | os.PathLike, info: dict) -> dict:
    """Write ``manifest.json`` with ``info`` plus size and SHA-256 of every other file."""
    folder = Path(folder)
    files = {
        p.name: {"size": p.stat().st_size, "sha256": sha256_file(p)}
        for p in sorted(folder.iterdir())
        if p.is_file() and p.name != MANIFEST_FILE
    }
    manifest = {**info, "files": files}
    tmp = folder / (MANIFEST_FILE + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, folder / MANIFEST_FILE)
    return manifest


def read_manifest(folder: str | os.PathLike) -> dict:
    """Read a copy's manifest; raises ``ValueError`` if it is missing or unreadable."""
    path = Path(folder) / MANIFEST_FILE
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise ValueError(f"{MANIFEST_FILE} unreadable: {err}") from err
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        raise ValueError(f"{MANIFEST_FILE} has no file list")
    return manifest


def _deep_check(path: Path) -> str | None:
    """Open the file the way a restore would; return a problem or None."""
    try:
        if path.name.endswith(".jsonl.gz"):
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        json.loads(line)
        elif path.name.endswith(".json.gz"):
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                json.load(handle)
        elif path.suffix == ".zip":
            with zipfile.ZipFile(path) as archive:
                bad = archive.testzip()
            if bad:
                return f"{path.name}: damaged entry {bad}"
    except (OSError, ValueError, EOFError, zipfile.BadZipFile) as err:
        return f"{path.name}: cannot be opened ({err})"
    return None


def verify_copy(folder: str | os.PathLike, deep: bool = True) -> list[str]:
    """Check a copy folder against its manifest. Empty list means it is good.

    ``deep`` also opens the compressed files (what a restore would need).
    """
    folder = Path(folder)
    try:
        manifest = read_manifest(folder)
    except ValueError as err:
        return [str(err)]
    problems: list[str] = []
    for name, expected in sorted(manifest["files"].items()):
        path = folder / name
        if not path.is_file():
            problems.append(f"{name}: missing")
            continue
        if path.stat().st_size != expected.get("size"):
            problems.append(f"{name}: size differs")
            continue
        if sha256_file(path) != expected.get("sha256"):
            problems.append(f"{name}: checksum differs")
            continue
        if deep and (problem := _deep_check(path)):
            problems.append(problem)
    return problems


def mirror_copy(src: str | os.PathLike, dest_root: str | os.PathLike) -> Path:
    """Copy a verified copy folder into another destination, safely.

    Copies to a hidden temporary folder, verifies it there and only then gives it
    its final name. A copy already present and intact is left as it is. Raises
    ``OSError`` or ``ValueError`` on failure (nothing half-written is left behind).
    """
    src, dest_root = Path(src), Path(dest_root)
    if not dest_root.is_dir():
        raise OSError(f"destination not available: {dest_root}")
    final = dest_root / src.name
    if final.exists():
        if not verify_copy(final, deep=False):
            return final
        shutil.rmtree(final)
    tmp = dest_root / f".tmp_{src.name}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        shutil.copytree(src, tmp)
        problems = verify_copy(tmp, deep=False)
        if problems:
            raise ValueError("copy damaged while writing: " + "; ".join(problems))
        os.replace(tmp, final)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return final
