"""Performance report of beta versions: timings and sizes, never the user's data.

The report is plain JSON the user can read before sending it. It may hold only
versions, simplified hardware, counts, sizes, timings and error types. Never
energy values, entity ids, names, paths, addresses or location: ``build_report``
copies only an explicit whitelist of keys.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urlencode

FORM_URL = "https://docs.google.com/forms/d/e/1FAIpQLSfWMJexLiN761ji3tfbNEXGCeeFTQ8QGo4F3HxyiMSG3ZuQXA/viewform"
FORM_REPORT_FIELD = "entry.1978371948"
REPORT_VERSION = 1
MAX_RUNS = 10

RUN_KEYS = ("kind", "ok", "series", "rows", "size_mb", "durations", "reason", "error_type")
DEST_KEYS = ("kind", "total_gb", "free_gb", "copies", "used_mb", "ok")
DURATION_KEYS = ("read", "write", "finish", "mirror", "retention", "verify", "total")


def _pick(source: dict, keys) -> dict:
    return {k: source[k] for k in keys if k in source and source[k] is not None}


def _round(value, digits=1):
    return round(value, digits) if isinstance(value, float) else value


def build_report(
    *,
    integration: str,
    version: str,
    ha_version: str | None,
    installation_type: str | None,
    hardware: dict,
    runs: list[dict],
    destinations: list[dict],
    verification: dict | None = None,
) -> dict:
    """The report as a dict (see module doc for what may go in)."""
    clean_runs = []
    for run in runs[-MAX_RUNS:]:
        item = _pick(run, RUN_KEYS)
        if "durations" in item:
            item["durations"] = {k: _round(float(v)) for k, v in item["durations"].items()
                                 if k in DURATION_KEYS and isinstance(v, (int, float))}
        if "size_mb" in item:
            item["size_mb"] = _round(float(item["size_mb"]), 2)
        clean_runs.append(item)
    report = {
        "report": REPORT_VERSION,
        "integration": integration,
        "version": version,
        "ha_version": ha_version,
        "installation": installation_type,
        "hardware": _pick(hardware, ("board", "cpu", "arch", "cores", "memory_gb", "data_disk")),
        "runs": clean_runs,
        "destinations": [
            {k: _round(v) for k, v in _pick(d, DEST_KEYS).items()} for d in destinations
        ],
    }
    if verification:
        report["verification"] = _pick(verification, ("copies", "problems", "duration"))
    return report


def report_text(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, separators=(",", ":"))


def form_link(report: dict) -> str:
    """Google Form link with the report already filled in."""
    return FORM_URL + "?" + urlencode({"usp": "pp_url", FORM_REPORT_FIELD: report_text(report)})


# --- Simplified hardware, from text the caller reads (/proc, Supervisor) --------


def board_from_device_tree(model: str | None) -> str | None:
    """'Raspberry Pi 4 Model B Rev 1.4' -> 'Raspberry Pi 4 Model B'."""
    if not model:
        return None
    model = model.replace("\x00", "").strip()
    return re.sub(r"\s+Rev\s+\S+$", "", model) or None


def cpu_from_cpuinfo(text: str | None) -> tuple[str | None, int | None]:
    """CPU model name and core count from /proc/cpuinfo."""
    if not text:
        return None, None
    name = None
    for key in ("model name", "Hardware", "Model"):
        match = re.search(rf"^{key}\s*:\s*(.+)$", text, re.M)
        if match:
            name = match.group(1).strip()
            break
    cores = len(re.findall(r"^processor\s*:", text, re.M)) or None
    return name, cores


def memory_gb(meminfo: str | None) -> float | None:
    match = re.search(r"^MemTotal:\s*(\d+)\s*kB", meminfo or "", re.M)
    return round(int(match.group(1)) / 1024 / 1024, 1) if match else None


def disk_kind(device: str | None) -> str | None:
    """Kind of disk from a device path: never the path itself."""
    if not device:
        return None
    name = device.rsplit("/", 1)[-1]
    if name.startswith("mmcblk"):
        return "sd_or_emmc"
    if name.startswith("nvme"):
        return "nvme"
    if name.startswith(("sd", "hd")):
        return "usb_or_sata"
    if name.startswith(("vd", "xvd")):
        return "virtual"
    return "other"
