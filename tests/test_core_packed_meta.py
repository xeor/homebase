from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from homebase.core import packed_meta


@pytest.fixture(autouse=True)
def _clean_memo() -> None:
    for store in (
        packed_meta._PACKED_META_MEMBER_CACHE,
        packed_meta._PACKED_BASE_DATA_CACHE,
        packed_meta._PACKED_SEED,
        packed_meta._PACKED_NEW,
    ):
        store.clear()


def _tgz(path: Path, members: dict[str, str]) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for name, text in members.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return path


def _forget_process_cache() -> None:
    packed_meta._PACKED_META_MEMBER_CACHE.clear()
    packed_meta._PACKED_BASE_DATA_CACHE.clear()


def test_read_records_new_entry_and_seed_avoids_unpacking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _tgz(tmp_path / "p.tgz", {"p/readme": "x", "p/.base.yaml": "tags: [a]\n"})
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {"tags": ["a"]}
    entries = packed_meta.packed_meta_take_new()
    assert len(entries) == 1
    path, _mtime, size, member, raw = entries[0]
    assert (path, size, member, raw) == (str(archive.resolve()), archive.stat().st_size, "p/.base.yaml", "tags: [a]\n")
    assert packed_meta.packed_meta_take_new() == []

    # A new process: seeded from the persisted entry, no archive read.
    _forget_process_cache()
    packed_meta.packed_meta_seed(entries)

    def no_open(*_a: object, **_k: object) -> None:
        raise AssertionError("archive opened despite seed")

    monkeypatch.setattr(packed_meta.tarfile, "open", no_open)
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {"tags": ["a"]}
    assert packed_meta.packed_meta_take_new() == []


def test_archive_without_marker_is_remembered_as_empty(tmp_path: Path) -> None:
    archive = _tgz(tmp_path / "q.tgz", {"q/readme": "x"})
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {}
    entries = packed_meta.packed_meta_take_new()
    assert [(e[3], e[4]) for e in entries] == [(None, None)]
    _forget_process_cache()
    packed_meta.packed_meta_seed(entries)
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {}


def test_seed_with_stale_stat_key_is_ignored(tmp_path: Path) -> None:
    archive = _tgz(tmp_path / "r.tgz", {"r/.base.yaml": "tags: [new]\n"})
    packed_meta.packed_meta_seed([(str(archive.resolve()), 1, 1, "r/.base.yaml", "tags: [old]\n")])
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {"tags": ["new"]}


def test_invalid_seeded_yaml_reads_as_empty(tmp_path: Path) -> None:
    archive = _tgz(tmp_path / "s.tgz", {"s/.base.yaml": "tags: [a]\n"})
    st = archive.stat()
    packed_meta.packed_meta_seed([(str(archive.resolve()), st.st_mtime_ns, st.st_size, "s/.base.yaml", "a: [")])
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {}


def test_write_invalidates_seed(tmp_path: Path) -> None:
    archive = _tgz(tmp_path / "t.tgz", {"t/.base.yaml": "tags: [a]\n"})
    st = archive.stat()
    packed_meta.packed_meta_seed([(str(archive.resolve()), st.st_mtime_ns, st.st_size, "t/.base.yaml", "tags: [a]\n")])
    packed_meta.packed_write_base_data(archive, {"tags": ["b"]}, base_marker_file=".base.yaml")
    assert packed_meta._PACKED_SEED == {}
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {"tags": ["b"]}


def _contents(archive: Path) -> dict[str, tuple[int, int, bytes]]:
    out: dict[str, tuple[int, int, bytes]] = {}
    with tarfile.open(archive, "r:gz") as tf:
        for info in tf:
            file_obj = tf.extractfile(info) if info.isfile() else None
            out[info.name] = (info.mode, int(info.type), file_obj.read() if file_obj else b"")
    return out


def _project_archive(tmp_path: Path) -> Path:
    project = tmp_path / "src" / "prosjekt-æ"
    (project / "sub").mkdir(parents=True)
    (project / "readme").write_text("hello")
    (project / "blob").write_bytes(os.urandom(300_000))
    (project / "run.sh").write_text("#!/bin/sh\n")
    (project / "run.sh").chmod(0o755)
    (project / "link").symlink_to("readme")
    (project / "sub" / ".base.yaml").write_text("tags: [nested]\n")
    (project / ".base.yaml").write_text("tags: [a]\n")
    archive = tmp_path / "p.tgz"
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(project, arcname=project.name)
    return archive


def test_edits_keep_every_other_file_and_the_second_one_copies_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _project_archive(tmp_path)
    marker = "prosjekt-æ/.base.yaml"
    before = _contents(archive)
    packed_meta.packed_write_base_data(archive, {"tags": ["b"]}, base_marker_file=".base.yaml")

    def no_rewrite(*_a: object, **_k: object) -> None:
        raise AssertionError("all files compressed again")

    monkeypatch.setattr(packed_meta, "_write_split", no_rewrite)
    for tags in (["c"], ["d"] * 5000, []):
        packed_meta.packed_write_base_data(archive, {"tags": tags}, base_marker_file=".base.yaml")
        _forget_process_cache()
        data = packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml")
        assert data == {"tags": tags}
    after = _contents(archive)
    assert next(iter(after)) == marker
    assert after.pop(marker) == (before.pop(marker)[0], 0, b"tags: []\n")
    assert after == before
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".pkg-meta-")] == []


def test_edited_archive_is_unpacked_by_the_system_tar(tmp_path: Path) -> None:
    tar_bin = shutil.which("tar")
    if tar_bin is None:
        pytest.skip("no tar")
    archive = _project_archive(tmp_path)
    for tag in ("b", "c"):
        packed_meta.packed_write_base_data(archive, {"tags": [tag]}, base_marker_file=".base.yaml")
    out = tmp_path / "out"
    out.mkdir()
    subprocess.run([tar_bin, "-xzf", str(archive), "-C", str(out)], check=True)
    root = out / "prosjekt-æ"
    assert (root / ".base.yaml").read_text() == "tags:\n- c\n"
    assert (root / "sub" / ".base.yaml").read_text() == "tags: [nested]\n"
    assert (root / "blob").read_bytes() == (tmp_path / "src" / "prosjekt-æ" / "blob").read_bytes()
    assert (root / "link").is_symlink()


def test_edit_is_remembered_without_reading_the_archive_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _project_archive(tmp_path)
    packed_meta.packed_write_base_data(archive, {"tags": ["b"]}, base_marker_file=".base.yaml")
    monkeypatch.setattr(
        packed_meta, "_read_meta_member", lambda *_a, **_k: pytest.fail("archive read")
    )
    data = packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml")
    assert data == {"tags": ["b"]}
    entry = packed_meta.packed_meta_take_new()[-1]
    assert (entry[2], entry[3], entry[4]) == (
        archive.stat().st_size, "prosjekt-æ/.base.yaml", "tags:\n- b\n",
    )


def test_a_damaged_edited_archive_is_left_alone(tmp_path: Path) -> None:
    archive = _project_archive(tmp_path)
    packed_meta.packed_write_base_data(archive, {"tags": ["b"]}, base_marker_file=".base.yaml")
    cut = archive.read_bytes()[:60]
    archive.write_bytes(cut)
    with pytest.raises(ValueError, match="missing"):
        packed_meta.packed_write_base_data(archive, {}, base_marker_file=".base.yaml")
    assert archive.read_bytes() == cut


def test_metadata_of_the_project_wins_over_a_nested_one(tmp_path: Path) -> None:
    archive = _tgz(
        tmp_path / "n.tgz",
        {"n/a/.base.yaml": "tags: [nested]\n", "n/.base.yaml": "tags: [own]\n"},
    )
    data = packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml")
    assert data == {"tags": ["own"]}


def test_a_cut_off_archive_reads_as_empty(tmp_path: Path) -> None:
    archive = _tgz(tmp_path / "c.tgz", {"c/readme": "x" * 5000, "c/.base.yaml": "tags: [a]\n"})
    archive.write_bytes(archive.read_bytes()[:40])
    assert packed_meta.packed_read_base_data(archive, base_marker_file=".base.yaml") == {}
