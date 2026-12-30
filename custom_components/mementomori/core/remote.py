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
import zipfile
from pathlib import Path

from .integrity import mirror_copy, sha256_file, verify_copy
from .schedule import PREFIX, CopyRef, parse_name

MARK = "mementomori"  # extra_metadata key present on every MementoMori upload
FORMAT = "mementomori/1"
MAX_UNPACKED = 2 * 1024**3  # far above any real copy; stops a "zip bomb"


def pack_copy(folder: str | os.PathLike, tar_path: str | os.PathLike) -> str:
    """Pack a copy folder into ``tar_path`` (``<name>/<file>`` entries). Returns its SHA-256."""
    folder, tar_path = Path(folder), Path(tar_path)
    with tarfile.open(tar_path, "w", format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(folder.iterdir()):
            if path.is_file():
                archive.add(path, arcname=f"{folder.name}/{path.name}", recursive=False)
    return sha256_file(tar_path)


def unpack_copy(tar_path: str | os.PathLike, dest_root: str | os.PathLike, name: str) -> Path:
    """Unpack a downloaded copy into ``dest_root/<name>``, safely (see ``unpack_archive``)."""
    names = unpack_archive(tar_path, dest_root, expected={name})
    return Path(dest_root) / names[0]


def unpack_archive(path: str | os.PathLike, dest_root: str | os.PathLike,
                   expected: set[str] | None = None) -> list[str]:
    """Unpack the MementoMori copies inside a ``.tar`` or ``.zip`` into ``dest_root``.

    Accepts what MementoMori itself produces: a backup location's tar (one copy)
    and the download zip (a full and maybe its daily). Only plain files directly
    under a MementoMori copy folder (``mementomori_<date>_<HHMM>_<kind>/``) are
    accepted; anything else refuses the whole file. Each copy is unpacked in a
    hidden folder, verified against its checksums and only then moved in place
    (an intact copy already there is kept). Returns the copy names, oldest first.
    Raises ``ValueError`` when the file or a copy inside is damaged or foreign.
    """
    path, dest_root = Path(path), Path(dest_root)
    work = dest_root / f".tmp_{PREFIX}upload_{os.getpid()}_{id(path)}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    total = 0
    try:
        for folder, filename, source in _entries(path):
            if parse_name(folder) is None or (expected is not None and folder not in expected):
                raise ValueError(f"unexpected entry in archive: {folder}/{filename}")
            (work / folder).mkdir(exist_ok=True)
            with source, open(work / folder / filename, "xb") as target:
                while chunk := source.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_UNPACKED:
                        raise ValueError("archive too large to be a MementoMori copy")
                    target.write(chunk)
        names = sorted(p.name for p in work.iterdir())
        if not names:
            raise ValueError("no MementoMori copy in the file")
        for name in names:
            problems = verify_copy(work / name)
            if problems:
                raise ValueError(f"{name}: " + "; ".join(problems))
        for name in names:
            mirror_copy(work / name, dest_root)
        return names
    except FileExistsError as err:
        raise ValueError(f"file repeated in archive: {err.filename}") from err
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _split(member_name: str) -> tuple[str, str]:
    parts = member_name.split("/")
    if len(parts) != 2 or parts[1] in ("", ".", "..") or "\\" in member_name:
        raise ValueError(f"unexpected entry in archive: {member_name!r}")
    return parts[0], parts[1]


def _entries(path: Path):
    """(folder, file name, open binary stream) for each file in a tar or zip."""
    try:
        with open(path, "rb") as handle:
            is_zip = handle.read(4) in (b"PK\x03\x04", b"PK\x05\x06")
        # Not zipfile.is_zipfile(): a tar holding our csv.zip would look like a zip to it.
        if is_zip:
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        if info.filename.rstrip("/").count("/") == 0:
                            continue  # a copy folder's own entry
                        raise ValueError(f"unexpected entry in archive: {info.filename!r}")
                    if (info.external_attr >> 16) & 0o170000 not in (0, 0o100000):
                        raise ValueError(f"unexpected entry in archive: {info.filename!r}")
                    folder, filename = _split(info.filename)
                    yield folder, filename, archive.open(info)
            return
        with tarfile.open(path, "r:") as archive:
            for member in archive:
                if member.isdir() and member.name.strip("/").count("/") == 0:
                    continue
                if not member.isfile():
                    raise ValueError(f"unexpected entry in archive: {member.name!r}")
                folder, filename = _split(member.name)
                yield folder, filename, archive.extractfile(member)
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError) as err:
        raise ValueError(f"archive cannot be read: {err}") from err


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
