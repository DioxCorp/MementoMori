"""The portable copy format.

A copy is a folder with:

- ``statistics.jsonl.gz``: the data (format ``mementomori/1``): a header line,
  then one line per series ``{"metadata": ..., "rows": [...]}``. One series at a
  time is enough to write it or read it back, so memory stays small even with
  millions of rows (a Raspberry Pi matters);
- ``csv.zip``: the same rows as one CSV per series, for a spreadsheet;
- ``SUMMARY.txt``: rows and first/last hour per series, human readable;
- ``manifest.json``: what the copy is, its counts and anchors, plus the SHA-256
  of the other files (see ``integrity``).

Two kinds of copy:

- **full**: every long-term statistics series with all its hourly rows;
- **daily**: a differential, every row from the last hour of its base full
  onwards. A restore needs only the full plus the chosen daily.

Copies made by the earlier standalone scripts (``statistics.json.gz`` in format
``nerv-ha-stats/1``) are read as full copies.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import math
import os
import shutil
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from pathlib import Path

from .integrity import read_manifest, verify_copy, write_manifest

FORMAT = "mementomori/1"
LEGACY_FORMATS = frozenset({"nerv-ha-stats/1"})
FIELDS = ("state", "sum", "mean", "min", "max")
KINDS = ("full", "daily")

DATA_FILE = "statistics.jsonl.gz"
LEGACY_DATA_FILE = "statistics.json.gz"
CSV_FILE = "csv.zip"
SUMMARY_FILE = "SUMMARY.txt"

CSV_LABELS = {"start": "start_local", "unit": "unit"}
HEADER_KEYS = ("format", "kind", "created_at", "ha_version", "time_zone", "base", "since")


@dataclass
class Series:
    """One statistics series: its recorder metadata and hourly rows.

    Each row is ``{"start": <ISO 8601 UTC>, "state": ..., "sum": ..., ...}``
    with only the fields that have a value.
    """

    metadata: dict
    rows: list[dict] = field(default_factory=list)

    @property
    def statistic_id(self) -> str:
        return self.metadata["statistic_id"]


def unit_of(metadata: dict) -> str | None:
    """The statistic unit, whichever key the metadata uses (Python or websocket API)."""
    if "unit_of_measurement" in metadata:
        return metadata["unit_of_measurement"]
    return metadata.get("statistics_unit_of_measurement")


def normalize_start(value: str | datetime | int | float) -> str:
    """Canonical row start: ISO 8601 in UTC.

    Numbers are epoch **seconds** (what the recorder's Python API returns);
    epoch milliseconds (the websocket API) are recognised by their size.
    """
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1e11 else value
        moment = datetime.fromtimestamp(seconds, timezone.utc)
    elif isinstance(value, datetime):
        moment = value
    else:
        moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError(f"row start without time zone: {value!r}")
    return moment.astimezone(timezone.utc).isoformat()


def clean_row(row: dict) -> dict:
    """Keep the start and the statistic fields that have a value."""
    out = {"start": normalize_start(row["start"])}
    for name in FIELDS:
        if row.get(name) is not None:
            out[name] = row[name]
    return out


def _start_key(row: dict) -> datetime:
    return datetime.fromisoformat(row["start"])


def clean_series(series: Series) -> Series:
    return Series(dict(series.metadata), sorted((clean_row(r) for r in series.rows), key=_start_key))


# --- Anchors: detect changes in hours a full already holds ----------------------


def _values(row: dict | None) -> dict | None:
    return None if row is None else {k: v for k, v in row.items() if k != "start"}


def anchor_of(series: Series, cutoff: str | None) -> dict:
    """Fingerprint of a series: its first row start and its values at ``cutoff``."""
    at_cutoff = None
    if cutoff is not None:
        cut = datetime.fromisoformat(cutoff)
        for row in reversed(series.rows):
            start = _start_key(row)
            if start == cut:
                at_cutoff = _values(row)
            if start <= cut:
                break
    return {"first": series.rows[0]["start"] if series.rows else None, "at_cutoff": at_cutoff}


def _same(a, b) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)
    return a == b


def changed_series(before: dict, now: dict, keys: Iterable[str] = ("first", "at_cutoff")) -> list[str]:
    """Series whose anchors differ (only ``keys`` compared), or that appeared or vanished.

    The full's anchors are taken when it is written; before each daily the
    current values are compared. A difference means hours the full holds were
    changed (a statistics fix in HA, an import, a deleted series), which a daily
    would miss: take a full instead.
    """
    keys = tuple(keys)

    def pick(anchor):
        return None if anchor is None else {k: anchor.get(k) for k in keys}

    return sorted(
        sid for sid in before.keys() | now.keys() if not _same(pick(before.get(sid)), pick(now.get(sid)))
    )


# --- Writing a copy folder --------------------------------------------------------


def _number_text(value, decimal_comma: bool) -> str:
    if value is None:
        return ""
    text = repr(float(value)) if isinstance(value, float) else str(value)
    return text.replace(".", ",") if decimal_comma else text


def _csv_bytes(s: Series, tz: tzinfo, decimal_comma: bool, labels: dict) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";" if decimal_comma else ",")
    writer.writerow([labels["start"], *FIELDS, labels["unit"]])
    unit = unit_of(s.metadata) or ""
    for row in s.rows:
        local = _start_key(row).astimezone(tz).strftime("%Y-%m-%d %H:%M")
        writer.writerow([local, *(_number_text(row.get(f), decimal_comma) for f in FIELDS), unit])
    return out.getvalue().encode("utf-8-sig")


class CopyWriter:
    """Write a copy folder one series at a time, safely.

    Everything goes to a hidden temporary folder with private permissions. On
    ``finish()`` the summary and manifest are written, the copy is verified and
    only then renamed to its final name. ``abort()`` (or an exception inside a
    ``with`` block) removes the temporary folder: nothing half-written is left.

    Series must be added with distinct ids; rows are cleaned and sorted.
    """

    def __init__(
        self,
        root: str | os.PathLike,
        name: str,
        *,
        kind: str,
        created_at: datetime,
        ha_version: str | None,
        time_zone: str | None,
        tz: tzinfo,
        base: str | None = None,
        since: str | None = None,
        decimal_comma: bool = False,
        csv_labels: dict | None = None,
    ) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown copy kind {kind!r}")
        if kind == "daily" and not (base and since):
            raise ValueError("a daily copy needs its base full and its start hour")
        self.root = Path(root)
        self.name = name
        self.final = self.root / name
        self.tmp = self.root / f".tmp_{name}"
        self.header = {
            "format": FORMAT,
            "kind": kind,
            "created_at": normalize_start(created_at),
            "ha_version": ha_version,
            "time_zone": time_zone,
            "base": base if kind == "daily" else None,
            "since": normalize_start(since) if kind == "daily" else None,
        }
        self._tz = tz
        self._decimal_comma = decimal_comma
        self._labels = {**CSV_LABELS, **(csv_labels or {})}
        self._summary: list[str] = []
        self._ids: set[str] = set()
        self._edges: dict[str, tuple[dict | None, dict | None]] = {}
        self.row_count = 0
        self._open()

    def _open(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        if self.final.exists():
            raise FileExistsError(f"copy already exists: {self.final}")
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.tmp.mkdir(mode=0o700)
        self._data = gzip.open(self.tmp / DATA_FILE, "wt", encoding="utf-8", compresslevel=9)
        self._data.write(json.dumps(self.header, ensure_ascii=False) + "\n")
        self._csv = zipfile.ZipFile(self.tmp / CSV_FILE, "w", zipfile.ZIP_DEFLATED, compresslevel=9)

    def add(self, series: Series) -> None:
        s = clean_series(series)
        sid = s.statistic_id
        if sid in self._ids:
            raise ValueError(f"series added twice: {sid}")
        self._ids.add(sid)
        self._data.write(
            json.dumps({"metadata": s.metadata, "rows": s.rows}, ensure_ascii=False, separators=(",", ":"))
            + "\n"
        )
        filename = sid.replace(":", "_").replace("/", "_") + ".csv"
        self._csv.writestr(filename, _csv_bytes(s, self._tz, self._decimal_comma, self._labels))
        self.row_count += len(s.rows)
        self._edges[sid] = (s.rows[0] if s.rows else None, s.rows[-1] if s.rows else None)
        self._summary.append(
            "\t".join(
                [
                    sid,
                    str(unit_of(s.metadata)),
                    "sum" if s.metadata.get("has_sum") else "mean",
                    str(len(s.rows)),
                    s.rows[0]["start"][:16] if s.rows else "-",
                    s.rows[-1]["start"][:16] if s.rows else "-",
                ]
            )
        )

    def _until(self) -> str | None:
        lasts = [last["start"] for _, last in self._edges.values() if last]
        return max(lasts, key=datetime.fromisoformat) if lasts else None

    def finish(self) -> Path:
        """Close, write summary and manifest, verify and rename. Returns the folder."""
        try:
            self._data.close()
            self._csv.close()
            until = self._until()
            info = {
                **self.header,
                "name": self.name,
                "until": until,
                "series_count": len(self._ids),
                "row_count": self.row_count,
            }
            if self.header["kind"] == "full":
                # The cutoff is the newest hour of all: a series' row there is its last.
                info["anchors"] = {
                    sid: {
                        "first": first["start"] if first else None,
                        "at_cutoff": _values(last) if last and last["start"] == until else None,
                    }
                    for sid, (first, last) in sorted(self._edges.items())
                }
            (self.tmp / SUMMARY_FILE).write_text(self._summary_text(info), encoding="utf-8")
            for path in self.tmp.iterdir():
                path.chmod(0o600)
            write_manifest(self.tmp, info)
            (self.tmp / "manifest.json").chmod(0o600)
            problems = verify_copy(self.tmp)
            if problems:
                raise ValueError("copy failed its check: " + "; ".join(problems))
            os.replace(self.tmp, self.final)
        finally:
            self.abort()
        return self.final

    def abort(self) -> None:
        for handle in (getattr(self, "_data", None), getattr(self, "_csv", None)):
            try:
                if handle is not None:
                    handle.close()
            except Exception:  # noqa: BLE001 - closing on the way out, nothing to keep
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def __enter__(self) -> CopyWriter:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.abort()

    def _summary_text(self, info: dict) -> str:
        lines = [
            f"MementoMori {info['kind']} copy {self.name}",
            f"Created {info['created_at']} from Home Assistant {info.get('ha_version')} "
            f"({info.get('time_zone')}): {info['series_count']} series, {info['row_count']} hourly rows",
        ]
        if info["kind"] == "daily":
            lines.append(f"Rows from {info['since']} on, on top of the full copy {info['base']}")
        lines.append("statistic_id\tunit\ttype\trows\tfirst_hour_utc\tlast_hour_utc")
        lines.extend(sorted(self._summary))
        return "\n".join(lines) + "\n"


def write_copy(root, name, series: Iterable[Series], **kwargs) -> Path:
    """Write a whole copy from an iterable of series (see ``CopyWriter``)."""
    with CopyWriter(root, name, **kwargs) as writer:
        for s in series:
            writer.add(s)
        return writer.finish()


def rows_from(series: Iterable[Series], since: str) -> Iterator[Series]:
    """Every series cut to the rows starting at ``since`` or later (for a daily)."""
    limit = datetime.fromisoformat(since)
    for s in series:
        yield Series(s.metadata, [r for r in s.rows if _start_key(clean_row(r)) >= limit])


# --- Reading a copy ---------------------------------------------------------------


def read_header(folder: str | os.PathLike) -> dict:
    """What a copy is: its manifest (new format) or the legacy document's header."""
    folder = Path(folder)
    if (folder / DATA_FILE).exists():
        manifest = read_manifest(folder)
        if manifest.get("format") != FORMAT or manifest.get("kind") not in KINDS:
            raise ValueError(f"unknown copy format {manifest.get('format')!r}")
        return manifest
    doc = _read_legacy(folder)
    return {key: value for key, value in doc.items() if key != "series"}


def _read_legacy(folder: Path) -> dict:
    path = folder / LEGACY_DATA_FILE
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        doc = json.load(handle)
    if doc.get("format") not in LEGACY_FORMATS:
        raise ValueError(f"unknown copy format {doc.get('format')!r}")
    series = [clean_series(Series(item["metadata"], item["rows"])) for item in doc["series"]]
    lasts = [s.rows[-1]["start"] for s in series if s.rows]
    until = max(lasts, key=datetime.fromisoformat) if lasts else None
    return {
        "format": FORMAT,
        "legacy_format": doc["format"],
        "kind": "full",
        "created_at": doc.get("exported_at"),
        "ha_version": doc.get("ha_version"),
        "time_zone": doc.get("time_zone"),
        "until": until,
        "series_count": len(series),
        "row_count": sum(len(s.rows) for s in series),
        "anchors": {s.statistic_id: anchor_of(s, until) for s in series},
        "series": series,
    }


def iter_series(folder: str | os.PathLike) -> Iterator[Series]:
    """The series of a copy, one at a time."""
    folder = Path(folder)
    if not (folder / DATA_FILE).exists():
        yield from _read_legacy(folder)["series"]
        return
    with gzip.open(folder / DATA_FILE, "rt", encoding="utf-8") as handle:
        header = json.loads(handle.readline())
        if header.get("format") != FORMAT:
            raise ValueError(f"unknown copy format {header.get('format')!r}")
        for line in handle:
            if line.strip():
                item = json.loads(line)
                yield Series(item["metadata"], item["rows"])


def merged_series(full: str | os.PathLike, daily: str | os.PathLike | None = None) -> Iterator[Series]:
    """The history as of a daily: the full's rows with the daily's rows on top.

    Rows of the same hour come from the daily. Series only in the full are kept;
    series only in the daily are added at the end. Only the (small) daily is
    held in memory.
    """
    full, daily_path = Path(full), Path(daily) if daily is not None else None
    if read_header(full)["kind"] != "full":
        raise ValueError("the first copy must be a full copy")
    if daily_path is None:
        yield from iter_series(full)
        return
    header = read_header(daily_path)
    if header["kind"] != "daily":
        raise ValueError("the second copy must be a daily copy")
    if header.get("base") != full.name:
        raise ValueError(f"daily belongs to {header.get('base')}, not to {full.name}")
    newer = {s.statistic_id: s for s in iter_series(daily_path)}
    for s in iter_series(full):
        top = newer.pop(s.statistic_id, None)
        if top is None:
            yield s
            continue
        rows = {r["start"]: r for r in s.rows}
        rows.update({r["start"]: r for r in top.rows})
        yield Series(dict(top.metadata), sorted(rows.values(), key=_start_key))
    for sid in sorted(newer):
        yield newer[sid]
