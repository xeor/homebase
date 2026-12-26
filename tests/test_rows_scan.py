"""A full scan builds the same rows with git run up front in parallel."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from homebase.cache.api import cache_load_git_info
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


def test_next_run_uses_saved_git_info(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BASE_DIR", str(tmp_path))
    for name in ("a", "b", "gone"):
        _repo(tmp_path / name, "main")

    def new_process_scan() -> tuple[list, list[Path]]:
        projects._GIT_INFO_CACHE.clear()
        projects._GIT_INFO_NEW.clear()
        rows._GIT_INFO_SEEDED.clear()
        asked: list[Path] = []
        real = projects._read_last_commit_ts

        def read_last_commit_ts(repo: Path) -> int:
            asked.append(repo)
            return real(repo)

        with monkeypatch.context() as patch:
            patch.setattr(projects, "_read_last_commit_ts", read_last_commit_ts)
            return rows.collect_workspace_rows(tmp_path, include_git_dirty=False)[0], asked

    first, asked = new_process_scan()
    assert len(asked) == 3
    second, asked = new_process_scan()
    assert asked == []
    assert [(r.name, r.branch, r.git_ts) for r in second] == [
        (r.name, r.branch, r.git_ts) for r in first
    ]

    shutil.rmtree(tmp_path / "gone")
    subprocess.run(["git", "checkout", "-q", "-b", "side"], cwd=tmp_path / "a", check=True)
    third, asked = new_process_scan()
    assert [path.name for path in asked] == ["a"]
    assert [(r.name, r.branch) for r in third] == [("a", "side"), ("b", "main")]
    assert {Path(path).name for path, _entry in cache_load_git_info(tmp_path)} == {"a", "b"}
