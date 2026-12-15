"""Beta performance report: only whitelisted, anonymous information."""

import json
from urllib.parse import parse_qs, urlparse

from core.report import (
    FORM_REPORT_FIELD,
    board_from_device_tree,
    build_report,
    cpu_from_cpuinfo,
    disk_kind,
    form_link,
    memory_gb,
    report_text,
)


def sample(**extra):
    run = {
        "kind": "full", "ok": True, "series": 30, "rows": 50000, "size_mb": 1.23456,
        "durations": {"read": 3.21, "write": 4.0, "total": 9.87, "secret_path": 1},
        "name": "mementomori_2026-12-14_0330_full", "error": "/config/x: boom",
        "statistic_ids": ["sensor.house_power"],
    }
    return build_report(
        integration="mementomori", version="0.1.0b1", ha_version="2026.12.2",
        installation_type="Home Assistant OS",
        hardware={"board": "Raspberry Pi 4 Model B", "cores": 4, "memory_gb": 3.7,
                  "data_disk": "sd_or_emmc", "hostname": "casa-de-pepe"},
        runs=[run] * 15,
        destinations=[{"kind": "usb", "total_gb": 28.91, "free_gb": 20.04, "copies": 7,
                       "used_mb": 12.3, "path": "/media/PEPE"}],
        **extra,
    )


def test_report_keeps_only_whitelisted_information():
    report = sample(verification={"copies": 12, "problems": 0, "duration": 2.5, "names": ["x"]})
    text = report_text(report)
    for private in ("casa-de-pepe", "/media/PEPE", "sensor.house_power", "/config", "mementomori_2026",
                    "secret_path"):
        assert private not in text
    assert len(report["runs"]) == 10
    assert report["runs"][0] == {"kind": "full", "ok": True, "series": 30, "rows": 50000, "size_mb": 1.23,
                                 "durations": {"read": 3.2, "write": 4.0, "total": 9.9}}
    assert report["hardware"] == {"board": "Raspberry Pi 4 Model B", "cores": 4, "memory_gb": 3.7,
                                  "data_disk": "sd_or_emmc"}
    assert report["destinations"] == [{"kind": "usb", "total_gb": 28.9, "free_gb": 20.0, "copies": 7,
                                       "used_mb": 12.3}]
    assert report["verification"] == {"copies": 12, "problems": 0, "duration": 2.5}


def test_form_link_carries_the_report():
    report = sample()
    link = form_link(report)
    assert link.startswith("https://docs.google.com/forms/")
    query = parse_qs(urlparse(link).query)
    assert json.loads(query[FORM_REPORT_FIELD][0]) == report
    assert len(link) < 8000


def test_hardware_parsing():
    assert board_from_device_tree("Raspberry Pi 4 Model B Rev 1.4\x00") == "Raspberry Pi 4 Model B"
    assert board_from_device_tree(None) is None
    pi = "processor\t: 0\nprocessor\t: 1\nprocessor\t: 2\nprocessor\t: 3\nHardware\t: BCM2835\nModel\t: Raspberry Pi 4\n"
    assert cpu_from_cpuinfo(pi) == ("BCM2835", 4)
    pc = "processor\t: 0\nmodel name\t: Intel(R) Celeron(R) N5105 @ 2.00GHz\n"
    assert cpu_from_cpuinfo(pc) == ("Intel(R) Celeron(R) N5105 @ 2.00GHz", 1)
    assert memory_gb("MemTotal:        3884724 kB\n") == 3.7
    assert [disk_kind(d) for d in ("/dev/mmcblk0", "/dev/sda", "/dev/nvme0n1", "/dev/vda", None)] == [
        "sd_or_emmc", "usb_or_sata", "nvme", "virtual", None]
