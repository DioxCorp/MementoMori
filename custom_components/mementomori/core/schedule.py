"""When to take which copy, and which copies to keep.

Agreed scheme (docs/DECISIONES.md):

- a **full** copy every 10 days, and a **daily** differential the other days;
- the first full of each calendar month doubles as that month's **monthly**;
- keep dailies for 20 days, the 6 newest fulls and the monthlies of the 4 newest
  months; a copy in several groups is stored once.

Safety rules on top of that:

- only folders whose name MementoMori gave are ever considered or deleted;
- the most complete full (most rows) is never deleted, so a fresh, nearly empty
  Home Assistant cannot rotate the good copies away;
- a daily is kept only while its base full is kept.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .integrity import read_manifest

PREFIX = "mementomori_"
_NAME = re.compile(r"^mementomori_(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})_(full|daily)$")


@dataclass(frozen=True)
class Policy:
    full_every_days: int = 10
    keep_daily_days: int = 20
    keep_fulls: int = 6
    keep_monthly_months: int = 4


@dataclass(frozen=True)
class CopyRef:
    """A copy folder in a destination. ``taken`` is local wall-clock time."""

    name: str
    kind: str
    taken: datetime
    row_count: int | None = None
    base: str | None = None


def copy_name(taken: datetime, kind: str) -> str:
    return f"{PREFIX}{taken:%Y-%m-%d_%H%M}_{kind}"


def parse_name(name: str) -> CopyRef | None:
    """A ``CopyRef`` for a MementoMori folder name, None for anything else."""
    match = _NAME.match(name)
    if not match:
        return None
    day, hour, minute, kind = match.groups()
    taken = datetime.fromisoformat(f"{day}T{hour}:{minute}")
    return CopyRef(name=name, kind=kind, taken=taken)


def list_copies(root: str | os.PathLike) -> list[CopyRef]:
    """MementoMori copies in a folder, oldest first. Other folders are ignored.

    Row count and base come from each manifest when it can be read.
    """
    root = Path(root)
    if not root.is_dir():
        return []
    copies = []
    for path in root.iterdir():
        ref = parse_name(path.name) if path.is_dir() else None
        if ref is None:
            continue
        try:
            manifest = read_manifest(path)
        except ValueError:
            manifest = {}
        rows = manifest.get("row_count")
        copies.append(
            CopyRef(
                name=ref.name,
                kind=ref.kind,
                taken=ref.taken,
                row_count=rows if isinstance(rows, int) else None,
                base=manifest.get("base"),
            )
        )
    return sorted(copies, key=lambda c: (c.taken, c.name))


def latest_full(copies: list[CopyRef]) -> CopyRef | None:
    fulls = [c for c in copies if c.kind == "full"]
    return max(fulls, key=lambda c: c.taken) if fulls else None


def next_kind(
    copies: list[CopyRef], today: date, policy: Policy = Policy(), history_changed: bool = False
) -> str:
    """``"full"`` or ``"daily"`` for today's copy.

    ``copies`` must hold only usable copies (verified). A full is due when there
    is none, when the newest is ``full_every_days`` old or more, or when hours the
    full already holds have changed since (``history_changed``).
    """
    last = latest_full(copies)
    if last is None or history_changed:
        return "full"
    if (today - last.taken.date()).days >= policy.full_every_days:
        return "full"
    return "daily"


def base_of(daily: CopyRef, copies: list[CopyRef]) -> str | None:
    """The full a daily builds on: from its manifest, else the newest earlier full."""
    if daily.base:
        return daily.base
    earlier = [c for c in copies if c.kind == "full" and c.taken <= daily.taken]
    return max(earlier, key=lambda c: c.taken).name if earlier else None


def monthly_names(copies: list[CopyRef]) -> list[str]:
    """The first full of each calendar month, oldest month first."""
    firsts: dict[tuple[int, int], CopyRef] = {}
    for copy in sorted(copies, key=lambda c: c.taken):
        if copy.kind == "full":
            firsts.setdefault((copy.taken.year, copy.taken.month), copy)
    return [firsts[month].name for month in sorted(firsts)]


def plan_retention(
    copies: list[CopyRef], today: date, policy: Policy = Policy()
) -> tuple[list[str], list[str]]:
    """Split copy names into (keep, delete) following the policy and safety rules."""
    fulls = sorted((c for c in copies if c.kind == "full"), key=lambda c: c.taken)
    keep: set[str] = {c.name for c in fulls[-policy.keep_fulls :]} if policy.keep_fulls else set()
    monthlies = monthly_names(copies)
    if policy.keep_monthly_months:
        keep.update(monthlies[-policy.keep_monthly_months :])
    counted = [c for c in fulls if c.row_count is not None]
    if counted:
        keep.add(max(counted, key=lambda c: (c.row_count, c.taken)).name)
    for copy in copies:
        if copy.kind != "daily":
            continue
        fresh = (today - copy.taken.date()).days < policy.keep_daily_days
        if fresh and base_of(copy, copies) in keep:
            keep.add(copy.name)
    names = [c.name for c in copies]
    return [n for n in names if n in keep], [n for n in names if n not in keep]


def history_shrank(previous_rows: int | None, new_rows: int, tolerance: float = 0.01) -> bool:
    """True when a new full holds clearly fewer rows than the previous one.

    Long-term statistics only grow, so this means history was lost (a fresh
    install, a damaged database) and the user should be warned.
    """
    if not previous_rows:
        return False
    return new_rows < previous_rows * (1 - tolerance)
