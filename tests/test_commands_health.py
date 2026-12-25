from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from homebase.commands.health import cmd_health
from homebase.workspace.health_report import collect_health


def _project(base: Path, name: str, meta: str = "repo_dir: repo\n") -> Path:
    repo = base / name / "repo"
    repo.mkdir(parents=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=repo, check=True)
    (base / name / ".base.yaml").write_text(meta, encoding="utf-8")
    return base / name


def _add_worktree(project: Path, target: Path) -> None:
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", target.name, str(target)],
        cwd=project / "repo", check=True,
    )


def test_clean_base(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path, "foo")
    (tmp_path / "_archive").mkdir()
    (tmp_path / ".homebase").mkdir()
    assert cmd_health(tmp_path) == 0
    assert f"health {tmp_path}: ok (" in capsys.readouterr().out


def test_notes_do_not_fail(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _add_worktree(_project(tmp_path, "foo"), tmp_path / ".wt" / "agent")
    assert cmd_health(tmp_path) == 0
    out = capsys.readouterr().out
    assert ": ok, 1 note (" in out
    assert "note  worktree/unmanaged_worktree" in out


def test_problems_sorted_with_fix(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    foo = _project(tmp_path, "foo")
    _add_worktree(foo, tmp_path / ".wt" / "gone")
    subprocess.run(["rm", "-rf", str(tmp_path / ".wt")], check=True)
    (tmp_path / "a plain").mkdir()
    _project(tmp_path, "wt", "repo_dir: repo\nworktree:\n  of: nope\n  branch: b\n")

    assert cmd_health(tmp_path) == 1
    out = capsys.readouterr().out
    assert ": 1 error, 2 warnings (" in out
    assert f"`b fix --marker '{tmp_path / 'a plain'}'`" in out
    assert "`b fix-worktrees --apply` repairs the 1 marked auto" in out
    kinds = [issue.kind for issue in collect_health(tmp_path).issues]
    assert kinds[0] == "missing_parent"
    assert sorted(kinds[1:]) == ["missing_meta", "orphan_admin"]


def test_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "plain").mkdir()
    assert cmd_health(tmp_path, json_output=True) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False
    assert data["base_dir"] == str(tmp_path)
    assert data["counts"] == {"error": 0, "warning": 1, "note": 0}
    (issue,) = data["issues"]
    assert issue["check"] == "metadata"
    assert issue["kind"] == "missing_meta"
    assert issue["path"] == str(tmp_path / "plain")
    assert issue["auto_fix"] is False


def test_broken_worktree_shows_how_to_remove_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "plain").mkdir()
    old = _project(tmp_path, "old", "repo_dir: repo\nworktree:\n  of: gone\n  branch: b\n")
    assert cmd_health(tmp_path) == 1
    out = capsys.readouterr().out
    assert out.count("not needed any more:") == 1
    assert f"not needed any more: `b rm {old}`" in out
    assert "after `b rm`, `b fix-worktrees --apply`" in out


@pytest.mark.parametrize("choice", [0, 1])
def test_unmanaged_worktree_remove_commands_work(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], choice: int
) -> None:
    foo = _project(tmp_path, "foo")
    checkout = tmp_path / ".wt" / "my agent"
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "agent", str(checkout)], cwd=foo / "repo", check=True
    )
    assert cmd_health(tmp_path) == 0
    out = capsys.readouterr().out
    (issue,) = collect_health(tmp_path).issues
    assert len(issue.remove) == 2
    assert all(f"`{command}`" in out for command in issue.remove)
    assert "after `b rm`" not in out

    subprocess.run(issue.remove[choice], shell=True, check=True)
    assert not checkout.exists()
    assert collect_health(tmp_path).issues == ()


def test_git_remove_refuses_uncommitted_changes(tmp_path: Path) -> None:
    checkout = tmp_path / ".wt" / "agent"
    _add_worktree(_project(tmp_path, "foo"), checkout)
    (checkout / "new.txt").write_text("x", encoding="utf-8")
    (issue,) = collect_health(tmp_path).issues
    refused = subprocess.run(issue.remove[0], shell=True, capture_output=True)
    assert refused.returncode != 0
    assert (checkout / "new.txt").exists()
