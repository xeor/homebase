from __future__ import annotations

import subprocess
from pathlib import Path

from homebase.cache.api import (
    cache_load_worktree_health,
    cache_save_worktree_health,
)
from homebase.cli.parser import build_cli_parser
from homebase.workspace.new import cmd_new


def _run_new(base: Path, cwd: Path, args: list[str]) -> int:
    ns = build_cli_parser().parse_args(["new", *args, "--no-open"])
    return cmd_new(ns, base, cwd)


def _init_project_repo(base: Path, name: str) -> Path:
    project = base / name
    repo = project / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo, check=True)
    (repo / "f.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    (project / ".base.yaml").write_text("tags: []\nrepo_dir: repo\n", encoding="utf-8")
    return project


def test_cache_round_trip_persists_issues(tmp_path: Path) -> None:
    assert cache_load_worktree_health(tmp_path) is None
    payload = [
        {
            "kind": "stale_gitdir",
            "path": str(tmp_path / "foo-featx"),
            "detail": "pointer drifted",
            "fix_summary": "git worktree repair",
            "parent_path": str(tmp_path / "foo" / "repo"),
        }
    ]
    cache_save_worktree_health(tmp_path, 1234, payload)

    cached = cache_load_worktree_health(tmp_path)
    assert cached is not None
    scan_at, issues = cached
    assert scan_at == 1234
    assert issues == payload


def test_audit_then_save_then_reload_matches(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    cache_save_worktree_health(tmp_path, 7, [])
    cached = cache_load_worktree_health(tmp_path)
    assert cached == (7, [])
