"""Copies kept by Home Assistant backup locations (Google Drive, SFTP, OneDrive...).

A backup location stores files, not folders, so each copy folder travels as one
uncompressed tar (its files are already compressed). The tar's SHA-256 and what
a daily needs (kind, base) travel in the location's own metadata, under keys
that start with ``mementomori``. Nothing here imports Home Assistant.
"""

from __future__ import annotations

import os
import shutil
import tarfile
from pathlib import Path

from .integrity import mirror_copy, sha256_file, verify_copy
from .schedule import CopyRef, parse_name

MARK = "mementomori"  # extra_metadata key present on every MementoMori upload
FORMAT = "mementomori/1"


def pack_copy(folder: str | os.PathLike, tar_path: str | os.PathLike) -> str:
    """Pack a copy folder into ``tar_path`` (``<name>/<file>`` entries). Returns its SHA-256."""
    folder, tar_path = Path(folder), Path(tar_path)
    with tarfile.open(tar_path, "w", format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(folder.iterdir()):
            if path.is_file():
                archive.add(path, arcname=f"{folder.name}/{path.name}", recursive=False)
    return sha256_file(tar_path)


def unpack_copy(tar_path: str | os.PathLike, dest_root: str | os.PathLike, name: str) -> Path:
    """Unpack a downloaded copy into ``dest_root/<name>``, safely.

    Only plain files directly under ``<name>/`` are accepted. The copy is
    unpacked in a hidden folder, verified, and then moved in place the same way
    copies to other folders are (an intact copy already there is kept). Raises
    ``ValueError`` when the archive or the copy inside is damaged.
    """
    tar_path, dest_root = Path(tar_path), Path(dest_root)
    work = dest_root / f".tmp_{name}_download"
    shutil.rmtree(work, ignore_errors=True)
    (work / name).mkdir(parents=True)
    try:
        try:
            with tarfile.open(tar_path, "r:") as archive:
                for member in archive:
                    parts = member.name.split("/")
                    if (not member.isfile() or len(parts) != 2 or parts[0] != name
                            or parts[1] in ("", ".", "..") or "\\" in parts[1]):
                        raise ValueError(f"unexpected entry in archive: {member.name!r}")
                    source = archive.extractfile(member)
                    with source, open(work / name / parts[1], "wb") as target:
                        shutil.copyfileobj(source, target, 1024 * 1024)
        except (tarfile.TarError, EOFError, OSError) as err:
            raise ValueError(f"archive cannot be read: {err}") from err
        problems = verify_copy(work / name)
        if problems:
            raise ValueError("; ".join(problems))
        return mirror_copy(work / name, dest_root)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def remote_name(name: str, kind: str, language_es: bool) -> str:
    """Name shown in Home Assistant's backup list: clear that it is not a full backup."""
    ref = parse_name(name)
    when = f"{ref.taken:%Y-%m-%d %H.%M}" if ref else name  # no ":" (OneDrive, Windows shares)
    if language_es:
        label = "completa" if kind == "full" else "diaria"
        return f"MementoMori {when} {label} (solo histórico de energía)"
    return f"MementoMori {when} {kind} (energy history only)"


def extra_metadata(manifest: dict, sha256: str) -> dict[str, str]:
    """Metadata stored next to an upload (values must be text for every location)."""
    return {
        MARK: FORMAT,
        f"{MARK}_kind": str(manifest.get("kind") or ""),
        f"{MARK}_base": str(manifest.get("base") or ""),
        f"{MARK}_rows": str(manifest.get("row_count") or ""),
        f"{MARK}_sha256": sha256,
    }


def is_ours(backup_id: str, extra: dict | None) -> bool:
    return bool(extra) and extra.get(MARK) == FORMAT and parse_name(backup_id) is not None


def copy_ref(backup_id: str, extra: dict) -> CopyRef | None:
    """A ``CopyRef`` for an upload, so remote copies follow the same keeping rules."""
    ref = parse_name(backup_id)
    if ref is None:
        return None
    rows = str(extra.get(f"{MARK}_rows") or "")
    return CopyRef(
        name=ref.name,
        kind=ref.kind,
        taken=ref.taken,
        row_count=int(rows) if rows.isdigit() else None,
        base=extra.get(f"{MARK}_base") or None,
    )
