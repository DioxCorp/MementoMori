"""Copies packed for Home Assistant backup locations."""

import gzip
import io
import json
import tarfile

import pytest
from core.integrity import write_manifest
from core.remote import (
    FORMAT,
    MARK,
    copy_ref,
    extra_metadata,
    is_ours,
    pack_copy,
    remote_name,
    unpack_copy,
)

NAME = "mementomori_2026-12-30_0330_daily"


def make_copy(root, name=NAME):
    folder = root / name
    folder.mkdir(parents=True)
    with gzip.open(folder / "statistics.jsonl.gz", "wt") as handle:
        handle.write(json.dumps({"header": True}) + "\n")
    (folder / "SUMMARY.txt").write_text("hello\n")
    write_manifest(folder, {"kind": "daily", "base": "mementomori_2026-12-28_0330_full", "row_count": 42,
                            "created_at": "2026-12-30T02:30:00+00:00"})
    return folder


def test_pack_and_unpack_give_the_same_copy(tmp_path):
    folder = make_copy(tmp_path / "src")
    sha = pack_copy(folder, tmp_path / "c.tar")
    assert len(sha) == 64
    with tarfile.open(tmp_path / "c.tar") as archive:
        assert sorted(archive.getnames()) == sorted(f"{NAME}/{p.name}" for p in folder.iterdir())
    (tmp_path / "dest").mkdir()
    out = unpack_copy(tmp_path / "c.tar", tmp_path / "dest", NAME)
    assert out == tmp_path / "dest" / NAME
    for path in folder.iterdir():
        assert (out / path.name).read_bytes() == path.read_bytes()
    assert [p.name for p in (tmp_path / "dest").iterdir()] == [NAME]  # no temporary folder left


def test_damaged_download_is_refused_and_leaves_nothing(tmp_path):
    folder = make_copy(tmp_path / "src")
    pack_copy(folder, tmp_path / "c.tar")
    data = bytearray((tmp_path / "c.tar").read_bytes())
    index = data.index(b"hello")
    data[index] = ord("j")
    (tmp_path / "c.tar").write_bytes(bytes(data))
    (tmp_path / "dest").mkdir()
    with pytest.raises(ValueError, match="checksum differs"):
        unpack_copy(tmp_path / "c.tar", tmp_path / "dest", NAME)
    assert list((tmp_path / "dest").iterdir()) == []


def test_truncated_download_is_refused(tmp_path):
    folder = make_copy(tmp_path / "src")
    pack_copy(folder, tmp_path / "c.tar")
    (tmp_path / "c.tar").write_bytes((tmp_path / "c.tar").read_bytes()[:700])
    (tmp_path / "dest").mkdir()
    with pytest.raises(ValueError):
        unpack_copy(tmp_path / "c.tar", tmp_path / "dest", NAME)
    assert list((tmp_path / "dest").iterdir()) == []


@pytest.mark.parametrize("member", [f"{NAME}/../evil.txt", "../evil.txt", f"other/{NAME}.txt",
                                    f"{NAME}/sub/file.txt", "/etc/evil"])
def test_archive_entries_outside_the_copy_are_refused(tmp_path, member):
    with tarfile.open(tmp_path / "c.tar", "w") as archive:
        info = tarfile.TarInfo(member)
        info.size = 4
        archive.addfile(info, io.BytesIO(b"evil"))
    (tmp_path / "dest").mkdir()
    with pytest.raises(ValueError, match="unexpected entry"):
        unpack_copy(tmp_path / "c.tar", tmp_path / "dest", NAME)
    assert not (tmp_path / "evil.txt").exists()
    assert list((tmp_path / "dest").iterdir()) == []


def test_links_in_the_archive_are_refused(tmp_path):
    with tarfile.open(tmp_path / "c.tar", "w") as archive:
        info = tarfile.TarInfo(f"{NAME}/manifest.json")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        archive.addfile(info)
    (tmp_path / "dest").mkdir()
    with pytest.raises(ValueError, match="unexpected entry"):
        unpack_copy(tmp_path / "c.tar", tmp_path / "dest", NAME)


def test_metadata_round_trip_into_a_copy_ref(tmp_path):
    folder = make_copy(tmp_path / "src")
    manifest = json.loads((folder / "manifest.json").read_text())
    extra = extra_metadata(manifest, "ab" * 32)
    assert extra[MARK] == FORMAT
    assert all(isinstance(v, str) for v in extra.values())
    assert is_ours(NAME, extra)
    assert not is_ours("a home assistant backup", extra)
    assert not is_ours(NAME, {"with_automatic_settings": True})
    ref = copy_ref(NAME, extra)
    assert (ref.kind, ref.row_count, ref.base) == ("daily", 42, "mementomori_2026-12-28_0330_full")
    assert ref.taken.isoformat() == "2026-12-30T03:30:00"


def test_remote_name_says_it_is_not_a_home_assistant_backup():
    assert remote_name(NAME, "daily", True) == "MementoMori 2026-12-30 03.30 diaria (solo histórico de energía)"
    assert remote_name(NAME, "full", False) == "MementoMori 2026-12-30 03.30 full (energy history only)"
