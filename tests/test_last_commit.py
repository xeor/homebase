from __future__ import annotations

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from homebase.ui.sync import last_commit


def _git(repo: Path, *args: str) -> None:
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(repo), *ident, *args], check=True, capture_output=True)


def _commit(repo: Path, message: str) -> None:
    _git(repo, "commit", "--allow-empty", "-m", message)


class App:
    def __init__(self) -> None:
        self.last_commit = last_commit.LastCommitState()
        self.fast_exit_requested = False
        self.selected_path: Path | None = None
        self.side_refreshes = 0

    def _refresh_side(self) -> None:
        self.side_refreshes += 1

    def call_from_thread(self, fn, *args) -> None:
        fn(*args)

    def wait(self) -> None:
        deadline = time.monotonic() + 10
        while self.last_commit.running or self.last_commit.wanted:
            assert time.monotonic() < deadline
            time.sleep(0.005)


def _row(path: Path, repo_dir: str = ".") -> SimpleNamespace:
    return SimpleNamespace(path=path, repo_dir=repo_dir)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "p"
    path.mkdir()
    _git(path, "init", "-b", "main")
    _commit(path, "first")
    return path


def test_first_read_is_in_the_background_then_cached(repo: Path, monkeypatch) -> None:
    app = App()
    app.selected_path = repo
    assert last_commit.last_commit_text(app, _row(repo)) is None
    app.wait()
    assert app.side_refreshes == 1

    monkeypatch.setattr(last_commit, "read_last_commit", lambda *_a: pytest.fail("ran git"))
    assert "first" in str(last_commit.last_commit_text(app, _row(repo)))


def test_new_commit_is_noticed(repo: Path) -> None:
    app = App()
    last_commit.last_commit_text(app, _row(repo))
    app.wait()
    _commit(repo, "second")
    assert "first" in str(last_commit.last_commit_text(app, _row(repo)))  # old one until read
    app.wait()
    assert "second" in str(last_commit.last_commit_text(app, _row(repo)))


def test_repo_without_commits_does_not_restart_the_worker(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    app = App()
    last_commit.last_commit_text(app, _row(tmp_path))
    app.wait()
    assert last_commit.last_commit_text(app, _row(tmp_path)) == "-"
    assert not app.last_commit.running and app.last_commit.wanted is None


def test_only_the_latest_row_is_read_while_a_worker_runs(repo: Path) -> None:
    app = App()
    app.last_commit.running = True
    for name in ("x", "y"):
        other = repo.parent / name
        other.mkdir()
        _git(other, "init", "-b", "main")
        assert last_commit.last_commit_text(app, _row(other)) is None
    assert app.last_commit.wanted == (repo.parent / "y", ".")


def test_project_without_repo_starts_nothing(tmp_path: Path) -> None:
    app = App()
    assert last_commit.last_commit_text(app, _row(tmp_path, "")) == ""
    assert last_commit.last_commit_text(app, _row(tmp_path, ".")) == ""
    assert not app.last_commit.running
