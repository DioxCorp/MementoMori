"""Plan a restore of one series into a Home Assistant that may already have data.

Same method that was rehearsed and used on a real installation:

- the series has no statistics in HA: import every row of the copy as it is;
- HA already recorded the series itself (a new install that started
  recording): import only the copy's rows **older** than HA's first hour, then
  shift HA's own sums from that hour on so the counter continues without a jump.
  Older sums are never shifted (that would draw negative bars).

Rows HA recorded itself are never overwritten.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .backup import Series, clean_series, unit_of

IMPORT_CHUNK = 5000


@dataclass
class SeriesPlan:
    statistic_id: str
    action: str  # "import_all", "prepend", "complete" (nothing older to add), "empty"
    metadata: dict
    rows: list[dict] = field(default_factory=list)
    adjust: float = 0.0
    adjust_from: str | None = None  # HA's first hour, where the shift starts

    @property
    def writes(self) -> bool:
        return self.action in ("import_all", "prepend") and bool(self.rows)

    def describe(self) -> dict:
        """Short, JSON-friendly description for the user."""
        info = {"statistic_id": self.statistic_id, "action": self.action, "rows": len(self.rows)}
        if self.rows:
            info["from"] = self.rows[0]["start"]
            info["to"] = self.rows[-1]["start"]
        if self.action == "prepend" and self.metadata["has_sum"]:
            info["shift"] = round(self.adjust, 6)
            info["shift_from"] = self.adjust_from
        return info


def import_metadata(metadata: dict) -> dict:
    """Metadata in the shape the recorder's import API expects."""
    has_sum = bool(metadata.get("has_sum"))
    mean_type = metadata.get("mean_type")
    if mean_type is None:
        mean_type = 1 if metadata.get("has_mean", not has_sum) else 0
    statistic_id = metadata["statistic_id"]
    source = metadata.get("source") or (
        statistic_id.split(":", 1)[0] if ":" in statistic_id else "recorder"
    )
    return {
        "statistic_id": statistic_id,
        "source": source,
        "name": metadata.get("name"),
        "has_sum": has_sum,
        "mean_type": mean_type,
        "unit_of_measurement": unit_of(metadata),
        "unit_class": metadata.get("unit_class"),
    }


def _importable(rows: list[dict], has_sum: bool, has_mean: bool) -> list[dict]:
    out = []
    for row in rows:
        if has_sum and row.get("sum") is None:
            continue
        if has_mean and not has_sum and row.get("mean") is None:
            continue
        out.append(row)
    return out


def plan_series(series: Series, ha_first: dict | None) -> SeriesPlan:
    """What to do with one series of the copy.

    ``ha_first`` is HA's own first row of that series (``start`` ISO UTC, and
    ``sum``/``state`` for counters), or None if HA has no statistics for it.
    """
    s = clean_series(series)
    meta = import_metadata(s.metadata)
    has_sum, has_mean = meta["has_sum"], meta["mean_type"] != 0
    rows = _importable(s.rows, has_sum, has_mean)
    if ha_first is None:
        return SeriesPlan(s.statistic_id, "import_all" if rows else "empty", meta, rows)
    first = datetime.fromisoformat(ha_first["start"])
    older = [r for r in rows if datetime.fromisoformat(r["start"]) < first]
    if not older:
        return SeriesPlan(s.statistic_id, "complete", meta)
    plan = SeriesPlan(s.statistic_id, "prepend", meta, older, adjust_from=ha_first["start"])
    if has_sum:
        last = older[-1]
        growth = max(0.0, (ha_first.get("state") or 0) - (last.get("state") or 0))
        plan.adjust = (last.get("sum") or 0) + growth - (ha_first.get("sum") or 0)
    return plan


def chunks(rows: list[dict], size: int = IMPORT_CHUNK):
    for index in range(0, len(rows), size):
        yield rows[index : index + size]
