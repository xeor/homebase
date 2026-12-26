"""A full scan builds the same rows with git run up front in parallel."""
from __future__ import annotations

import subprocess
from pathlib import Path

from homebase.workspace import projects, rows


def _repo(path: Path, branch: str) -> None:
    path.mkdir(parents=True)
    (path / ".base.yaml").write_text("tags: [a]\nrepo_dir: .\n", encoding="utf-8")
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=path, check=True)
    subprocess.run(["git", *ident, "add", "."], cwd=path, check=True)
    subprocess.run(["git", *ident, "commit", "-q", "-m", "x"], cwd=path, check=True)


def test_scan_matches_rows_built_one_by_one(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BASE_DIR", str(tmp_path))
    for i in range(5):
        _repo(tmp_path / f"p{i}", f"branch{i}")
    (tmp_path / "plain").mkdir()
    (tmp_path / "p3" / "new.txt").write_text("x", encoding="utf-8")
    (tmp_path / "p4" / ".base.yaml").write_text("tags: [b]\nrepo_dir: .\n", encoding="utf-8")
    _repo(tmp_path / "_archive" / "2026" / "old.tmp", "gone")

    projects._GIT_INFO_CACHE.clear()
    active, archived = rows.collect_workspace_rows(tmp_path)

    assert [row.name for row in active] == ["p0", "p1", "p2", "p3", "p4", "plain"]
    assert [row.branch for row in active] == [f"branch{i}" for i in range(5)] + ["-"]
    assert [row.dirty for row in active[:5]] == ["", "", "", "", "*"]
    projects._GIT_INFO_CACHE.clear()
    assert active == [projects.project_row(row.path) for row in active]

    (old,) = archived
    assert (old.name, old.branch, old.is_tmp, old.archived) == ("old.tmp", "gone", True, True)
    assert "gone" in old.haystack_lower
