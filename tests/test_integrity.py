"""Checksum manifest, verification and mirroring."""

import gzip
import json

import pytest
from core.integrity import MANIFEST_FILE, mirror_copy, read_manifest, verify_copy, write_manifest


def make_copy(folder):
    folder.mkdir()
    with gzip.open(folder / "statistics.json.gz", "wt") as handle:
        json.dump({"ok": True}, handle)
    (folder / "SUMMARY.txt").write_text("hello\n")
    write_manifest(folder, {"kind": "full"})
    return folder


def test_good_copy_has_no_problems(tmp_path):
    folder = make_copy(tmp_path / "c")
    manifest = read_manifest(folder)
    assert manifest["kind"] == "full"
    assert set(manifest["files"]) == {"statistics.json.gz", "SUMMARY.txt"}
    assert verify_copy(folder) == []


def test_changed_byte_is_detected(tmp_path):
    folder = make_copy(tmp_path / "c")
    (folder / "SUMMARY.txt").write_text("hellO\n")
    assert verify_copy(folder) == ["SUMMARY.txt: checksum differs"]


def test_missing_and_truncated_files_are_detected(tmp_path):
    folder = make_copy(tmp_path / "c")
    (folder / "SUMMARY.txt").unlink()
    (folder / "statistics.json.gz").write_bytes(b"x")
    assert verify_copy(folder) == ["SUMMARY.txt: missing", "statistics.json.gz: size differs"]


def test_broken_manifest_is_a_problem(tmp_path):
    folder = make_copy(tmp_path / "c")
    (folder / MANIFEST_FILE).write_text("{not json")
    [problem] = verify_copy(folder)
    assert "manifest.json unreadable" in problem


def test_deep_check_opens_the_data(tmp_path):
    folder = tmp_path / "c"
    folder.mkdir()
    (folder / "statistics.json.gz").write_bytes(b"not gzip at all")
    write_manifest(folder, {})
    assert verify_copy(folder, deep=False) == []
    [problem] = verify_copy(folder)
    assert problem.startswith("statistics.json.gz: cannot be opened")


def test_mirror_copies_and_verifies(tmp_path):
    src = make_copy(tmp_path / "mementomori_2026-12-14_0330_full")
    dest = tmp_path / "usb"
    dest.mkdir()
    out = mirror_copy(src, dest)
    assert out == dest / src.name
    assert verify_copy(out) == []
    assert [p.name for p in dest.iterdir()] == [src.name]


def test_mirror_keeps_intact_copy_and_replaces_damaged_one(tmp_path):
    (tmp_path / "src").mkdir()
    src = make_copy(tmp_path / "src" / "c")
    dest = tmp_path / "nas"
    dest.mkdir()
    out = mirror_copy(src, dest)
    stamp = out.stat().st_mtime_ns
    assert mirror_copy(src, dest).stat().st_mtime_ns == stamp
    (out / "SUMMARY.txt").write_text("damaged")
    mirror_copy(src, dest)
    assert verify_copy(out) == []


def test_mirror_to_missing_destination_fails_cleanly(tmp_path):
    src = make_copy(tmp_path / "c")
    with pytest.raises(OSError):
        mirror_copy(src, tmp_path / "not-mounted")
    assert not (tmp_path / "not-mounted").exists()
