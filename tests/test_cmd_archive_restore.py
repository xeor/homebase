from __future__ import annotations

from pathlib import Path

import pytest

from homebase.commands import archive


@pytest.fixture(autouse=True)
def _confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "confirm", lambda: None)


def test_restore_moves_the_entry_back(tmp_path: Path) -> None:
    entry = tmp_path / "_archive" / "2025" / "2025-01-01_foo"
    entry.mkdir(parents=True)
    assert archive.cmd_archive_restore_entry(tmp_path, str(entry)) == 0
    assert (tmp_path / "foo").is_dir()
    assert not entry.exists()


@pytest.mark.parametrize("path", ["foo", "missing", "_archive/2025/2025-01-01_missing"])
def test_restore_of_something_not_archived_is_refused(
    tmp_path: Path, path: str, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "foo").mkdir()
    assert archive.cmd_archive_restore_entry(tmp_path, str(tmp_path / path)) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"not archived entry: {(tmp_path / path).resolve()}\n"
    assert (tmp_path / "foo").is_dir()


@pytest.mark.parametrize("path", ["_archive", "_archive/2025"])
def test_restore_never_moves_the_archive_itself(tmp_path: Path, path: str) -> None:
    entry = tmp_path / "_archive" / "2025" / "2025-01-01_foo"
    entry.mkdir(parents=True)
    assert archive.cmd_archive_restore_entry(tmp_path, str(tmp_path / path)) == 1
    assert entry.is_dir()
