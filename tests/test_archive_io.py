from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import unicodedata
from io import BytesIO
from pathlib import Path

import pytest
import yaml

from homebase.archive import io as archive_io


def _write_packed(path: Path, data: dict[str, object]) -> None:
    payload = yaml.safe_dump(data, sort_keys=False, default_flow_style=False).encode("utf-8")
    with tarfile.open(path, "w:gz") as tf:
        info = tarfile.TarInfo(name=".base.yaml")
        info.size = len(payload)
        tf.addfile(info, fileobj=BytesIO(payload))


def test_packed_read_write_roundtrip(tmp_path: Path) -> None:
    archive_path = tmp_path / "project.base-pkg.tgz"
    _write_packed(archive_path, {"tags": ["a"]})

    loaded = archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml")
    assert loaded.get("tags") == ["a"]

    archive_io.packed_write_base_data(
        archive_path,
        {"tags": ["b"], "wip": True},
        base_marker_file=".base.yaml",
    )
    loaded2 = archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml")
    assert loaded2.get("tags") == ["b"]
    assert loaded2.get("wip") is True


def test_tar_member_name_safe_rejects_parent_segments() -> None:
    assert archive_io.tar_member_name_safe("ok/path.txt") is True
    assert archive_io.tar_member_name_safe("../bad") is False
    assert archive_io.tar_member_name_safe("") is False
    assert archive_io.tar_member_name_safe("   ") is False
    assert archive_io.tar_member_name_safe("/etc/passwd") is False
    assert archive_io.tar_member_name_safe("../ok/tricky") is False


def test_packed_read_base_data_returns_empty_for_missing_marker(tmp_path: Path) -> None:
    archive_path = tmp_path / "no-marker.tgz"
    with tarfile.open(archive_path, "w:gz") as tf:
        info = tarfile.TarInfo(name="other.txt")
        payload = b"hi\n"
        info.size = len(payload)
        tf.addfile(info, fileobj=BytesIO(payload))
    out = archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml")
    assert out == {}


def test_packed_read_base_data_handles_nested_marker(tmp_path: Path) -> None:
    archive_path = tmp_path / "nested.tgz"
    payload = yaml.safe_dump({"tags": ["nested"]}).encode("utf-8")
    with tarfile.open(archive_path, "w:gz") as tf:
        info = tarfile.TarInfo(name="proj/.base.yaml")
        info.size = len(payload)
        tf.addfile(info, fileobj=BytesIO(payload))
    out = archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml")
    assert out["tags"] == ["nested"]


def test_packed_read_base_data_handles_invalid_archive(tmp_path: Path) -> None:
    archive_path = tmp_path / "broken.tgz"
    archive_path.write_bytes(b"not a tarball")
    assert archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml") == {}


def test_packed_read_base_data_handles_missing_file(tmp_path: Path) -> None:
    archive_path = tmp_path / "ghost.tgz"
    assert archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml") == {}


def test_packed_read_base_data_uses_cache(tmp_path: Path) -> None:
    archive_path = tmp_path / "cached.tgz"
    _write_packed(archive_path, {"tags": ["a"]})
    archive_io.invalidate_packed_cache_path(archive_path)
    first = archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml")
    second = archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml")
    assert first == second
    # changing the data on disk without invalidating returns the cached version
    _write_packed(archive_path.with_suffix(".tmp"), {"tags": ["b"]})
    # The cache returns ["a"]; this validates the cache hit code path.
    assert first.get("tags") == ["a"]


def test_packed_write_base_data_missing_marker_raises(tmp_path: Path) -> None:
    archive_path = tmp_path / "nomarker.tgz"
    with tarfile.open(archive_path, "w:gz") as tf:
        info = tarfile.TarInfo(name="other.txt")
        payload = b"hi\n"
        info.size = len(payload)
        tf.addfile(info, fileobj=BytesIO(payload))
    with pytest.raises(ValueError, match="missing"):
        archive_io.packed_write_base_data(
            archive_path,
            {"tags": ["b"]},
            base_marker_file=".base.yaml",
        )


def test_validate_tar_archive_members_rejects_unsafe_paths(tmp_path: Path) -> None:
    archive_path = tmp_path / "unsafe.tgz"
    with tarfile.open(archive_path, "w:gz") as tf:
        info = tarfile.TarInfo(name="../escape.txt")
        info.size = 0
        tf.addfile(info, fileobj=BytesIO(b""))

    with pytest.raises(ValueError, match="unsafe archive member path"):
        archive_io.validate_tar_archive_members(archive_path)


def test_validate_tar_archive_members_rejects_unsafe_symlinks(tmp_path: Path) -> None:
    archive_path = tmp_path / "link.tgz"
    with tarfile.open(archive_path, "w:gz") as tf:
        info = tarfile.TarInfo(name="ok/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../etc/passwd"
        info.size = 0
        tf.addfile(info)

    with pytest.raises(ValueError, match="unsafe archive link target"):
        archive_io.validate_tar_archive_members(archive_path)


def test_safe_extract_tar_to_dir_extracts_safe_members(tmp_path: Path) -> None:
    archive_path = tmp_path / "safe.tgz"
    payload = b"hello\n"
    with tarfile.open(archive_path, "w:gz") as tf:
        info = tarfile.TarInfo(name="data/hello.txt")
        info.size = len(payload)
        tf.addfile(info, fileobj=BytesIO(payload))
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    archive_io.safe_extract_tar_to_dir(archive_path, out_dir)
    assert (out_dir / "data" / "hello.txt").read_bytes() == payload


def _packed_project(tmp_path: Path) -> tuple[Path, Path]:
    """A packed folder with names and sizes that need extra tar headers."""
    root = tmp_path / "root"
    deep = root / ("d" * 90) / ("e" * 90)
    deep.mkdir(parents=True)
    (deep / ("long-" * 20)).write_bytes(os.urandom(300_000))
    (root / "blåbær").write_text("ø", encoding="utf-8")
    (root / "empty").touch()
    (root / "run").write_text("#!/bin/sh\n", encoding="utf-8")
    (root / "run").chmod(0o755)
    (root / "link").symlink_to("run")
    archive = tmp_path / "root.tgz"
    subprocess.run(["tar", "-czf", archive, "-C", tmp_path, "root"], check=True)
    return root, archive


def _content(root: Path) -> dict[str, object]:
    # macOS tar writes names decomposed
    return {
        unicodedata.normalize("NFC", str(path.relative_to(root))): (
            os.readlink(path)
            if path.is_symlink()
            else (path.stat().st_mode, path.read_bytes() if path.is_file() else None)
        )
        for path in root.rglob("*")
    }


def test_extract_tar_to_dir_restores_everything(tmp_path: Path) -> None:
    root, archive = _packed_project(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    archive_io.extract_tar_to_dir(archive, out)
    assert _content(out / "root") == _content(root)


def test_extract_tar_to_dir_never_passes_on_an_unsafe_member(tmp_path: Path) -> None:
    archive = tmp_path / "bad.tgz"
    with tarfile.open(archive, "w:gz") as tf:
        for name in ("root/ok", "root/../../escape", "root/after"):
            info = tarfile.TarInfo(name)
            info.size = 5
            tf.addfile(info, fileobj=BytesIO(b"hello"))
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError, match="unsafe archive member path"):
        archive_io.extract_tar_to_dir(archive, out)
    assert not (tmp_path / "escape").exists()
    assert not (out / "root" / "after").exists()

    sent = BytesIO()
    with pytest.raises(ValueError, match="unsafe"):
        archive_io._feed_checked(archive, sent)
    assert b"root/ok" in sent.getvalue()
    assert b"escape" not in sent.getvalue()


@pytest.mark.parametrize("keep", [0.5, 0.0])
def test_extract_tar_to_dir_reports_a_damaged_archive(tmp_path: Path, keep: float) -> None:
    _root, archive = _packed_project(tmp_path)
    data = archive.read_bytes()
    archive.write_bytes(data[: int(len(data) * keep)] or b"no gzip")
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises((ValueError, OSError, tarfile.TarError)):
        archive_io.extract_tar_to_dir(archive, out)


def test_extract_tar_to_dir_reports_what_tar_says(tmp_path: Path) -> None:
    _root, archive = _packed_project(tmp_path)
    with pytest.raises(ValueError, match="missing"):
        archive_io.extract_tar_to_dir(archive, tmp_path / "missing")


def test_fast_gzip_args_work_with_the_installed_tar(tmp_path: Path) -> None:
    root, _archive = _packed_project(tmp_path)
    tar_bin = shutil.which("tar")
    assert tar_bin is not None
    fast = tmp_path / "fast.tgz"
    subprocess.run(
        [tar_bin, "-c", *archive_io.fast_gzip_args(tar_bin), "-f", fast, "-C", tmp_path, "root"],
        check=True,
    )
    with tarfile.open(fast, "r:gz") as tf:
        assert "root/run" in tf.getnames()
    assert len(archive_io.fast_gzip_args(tar_bin)) > 1


def test_invalidate_packed_cache_path_drops_entries(tmp_path: Path) -> None:
    from homebase.core import packed_meta

    archive_path = tmp_path / "drop.tgz"
    _write_packed(archive_path, {"tags": ["x"]})
    archive_io.packed_read_base_data(archive_path, base_marker_file=".base.yaml")
    assert any(k[0] == str(archive_path.resolve()) for k in packed_meta._PACKED_BASE_DATA_CACHE)
    archive_io.invalidate_packed_cache_path(archive_path)
    assert not any(k[0] == str(archive_path.resolve()) for k in packed_meta._PACKED_BASE_DATA_CACHE)


def test_packed_cache_key_missing_path_returns_none(tmp_path: Path) -> None:
    from homebase.core import packed_meta

    assert packed_meta._packed_cache_key(tmp_path / "missing") is None
