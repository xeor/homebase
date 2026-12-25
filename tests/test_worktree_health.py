from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import yaml

from homebase.cli.parser import build_cli_parser
from homebase.commands.fix_worktrees import cmd_fix_worktrees
from homebase.workspace.health import (
    ISSUE_MISSING_GITDIR_FILE,
    ISSUE_MISSING_PARENT,
    ISSUE_ORPHAN_ADMIN,
    ISSUE_RELOCATED_PARENT,
    ISSUE_STALE_GITDIR,
    ISSUE_UNMANAGED,
    audit_workspace,
    repair_issue,
)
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


def test_audit_clean_workspace_has_no_issues(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0

    assert audit_workspace(tmp_path) == []


def test_audit_detects_missing_parent(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    shutil.rmtree(tmp_path / "foo")

    issues = audit_workspace(tmp_path)
    kinds = {i.kind for i in issues}
    assert ISSUE_MISSING_PARENT in kinds


def test_audit_detects_relocated_parent_via_parent_path(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    # Move the parent project out of base. parent_path (absolute, set at
    # creation) still resolves; base/<of>/repo no longer does. That's the
    # "relocated parent" scenario the audit should flag.
    elsewhere = tmp_path / "stash"
    elsewhere.mkdir()
    shutil.move(str(tmp_path / "foo"), str(elsewhere / "foo"))
    block = yaml.safe_load((tmp_path / "foo-featx" / ".base.yaml").read_text())
    block["worktree"]["parent_path"] = str(elsewhere / "foo" / "repo")
    (tmp_path / "foo-featx" / ".base.yaml").write_text(
        yaml.safe_dump(block), encoding="utf-8"
    )

    issues = audit_workspace(tmp_path)
    kinds = {i.kind for i in issues}
    assert ISSUE_RELOCATED_PARENT in kinds


def test_audit_detects_stale_gitdir_after_manual_move(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    wt = tmp_path / "foo-featx"
    new_wt = tmp_path / "foo-renamed"
    # Plain os.rename (no pointer rewrite) deliberately leaves stale state.
    wt.rename(new_wt)

    issues = audit_workspace(tmp_path)
    kinds = {i.kind for i in issues}
    assert ISSUE_STALE_GITDIR in kinds


def test_audit_detects_orphan_admin_entry(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    shutil.rmtree(tmp_path / "foo-featx")

    issues = audit_workspace(tmp_path)
    kinds = {i.kind for i in issues}
    assert ISSUE_ORPHAN_ADMIN in kinds


def test_repair_stale_gitdir_via_git_worktree_repair(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    wt = tmp_path / "foo-featx"
    new_wt = tmp_path / "foo-renamed"
    wt.rename(new_wt)

    issues = audit_workspace(tmp_path)
    stale = [i for i in issues if i.kind == ISSUE_STALE_GITDIR]
    assert stale
    ok, _detail = repair_issue(stale[0])
    assert ok

    follow_up = [i for i in audit_workspace(tmp_path) if i.kind == ISSUE_STALE_GITDIR]
    assert follow_up == []


def test_cmd_fix_worktrees_dry_run_returns_one_with_issues(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    shutil.rmtree(tmp_path / "foo-featx")

    rc = cmd_fix_worktrees(tmp_path, apply=False)
    assert rc == 1


def test_cmd_fix_worktrees_apply_returns_zero_on_success(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    shutil.rmtree(tmp_path / "foo-featx")

    rc = cmd_fix_worktrees(tmp_path, apply=True)
    assert rc == 0
    assert audit_workspace(tmp_path) == []


def test_cmd_fix_worktrees_clean_returns_zero(tmp_path: Path) -> None:
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    assert cmd_fix_worktrees(tmp_path, apply=False) == 0


def test_repair_orphan_admin_target_missing(tmp_path: Path) -> None:
    """`git worktree prune` clears entries whose target is gone (case B)."""
    _init_project_repo(tmp_path, "foo")
    assert _run_new(tmp_path, tmp_path, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    shutil.rmtree(tmp_path / "foo-featx")

    orphans = [i for i in audit_workspace(tmp_path) if i.kind == ISSUE_ORPHAN_ADMIN]
    assert orphans
    ok, _detail = repair_issue(orphans[0])
    assert ok
    follow_up = [i for i in audit_workspace(tmp_path) if i.kind == ISSUE_ORPHAN_ADMIN]
    assert follow_up == []


def _featx(base: Path) -> Path:
    _init_project_repo(base, "foo")
    assert _run_new(base, base, ["featx", "--as", "worktree", "--from", "foo"]) == 0
    return base / "foo-featx"


def _git_works(repo: Path) -> bool:
    return subprocess.run(["git", "status"], cwd=repo, capture_output=True).returncode == 0


def test_live_unmanaged_worktree_is_never_repaired(tmp_path: Path) -> None:
    """Dropping the admin entry would break git in a checkout that is in use."""
    wt = _featx(tmp_path)
    (wt / ".base.yaml").unlink()

    (issue,) = audit_workspace(tmp_path)
    assert (issue.kind, issue.path, issue.fixable) == (ISSUE_UNMANAGED, wt / "repo", False)
    ok, detail = repair_issue(issue)
    assert not ok
    assert "fine to keep" in detail
    assert cmd_fix_worktrees(tmp_path, apply=True) == 0
    assert _git_works(wt / "repo")


def test_worktree_checked_out_in_project_root_is_managed(tmp_path: Path) -> None:
    project = _init_project_repo(tmp_path, "foo")
    wt = tmp_path / "foo-root"
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "root", str(wt)], cwd=project / "repo", check=True
    )
    meta = "worktree:\n  of: foo\n  branch: root\n  gitdir_id: foo-root\n"
    (wt / ".base.yaml").write_text(f"repo_dir: .\n{meta}", encoding="utf-8")
    assert audit_workspace(tmp_path) == []

    # Without repo_dir only that is wrong, not the git entry as well.
    (wt / ".base.yaml").write_text(meta, encoding="utf-8")
    (issue,) = audit_workspace(tmp_path)
    assert (issue.kind, issue.fixable) == (ISSUE_MISSING_GITDIR_FILE, False)
    assert "repo_dir: ." in issue.fix_summary


def test_missing_pointer_is_rebuilt(tmp_path: Path) -> None:
    wt = _featx(tmp_path)
    (wt / "repo" / ".git").unlink()

    (issue,) = audit_workspace(tmp_path)
    assert (issue.kind, issue.fixable) == (ISSUE_MISSING_GITDIR_FILE, True)
    assert repair_issue(issue) == (True, "git worktree repair applied")
    assert _git_works(wt / "repo")
    assert audit_workspace(tmp_path) == []


def test_missing_checkout_and_missing_admin_need_a_manual_fix(tmp_path: Path) -> None:
    wt = _featx(tmp_path)
    shutil.rmtree(tmp_path / "foo" / "repo" / ".git" / "worktrees")
    (issue,) = audit_workspace(tmp_path)
    assert (issue.kind, issue.fixable) == (ISSUE_MISSING_GITDIR_FILE, False)

    shutil.rmtree(wt / "repo")
    (issue,) = audit_workspace(tmp_path)
    assert (issue.kind, issue.fixable) == (ISSUE_MISSING_GITDIR_FILE, False)
    assert "b rm" in issue.fix_summary
    assert "worktree add" in issue.fix_summary
    assert cmd_fix_worktrees(tmp_path, apply=True) == 1


def test_leftover_entry_is_not_matched_to_another_parents_worktree(tmp_path: Path) -> None:
    """Admin ids repeat across parents: every worktree here has the id `repo`."""
    wt = _featx(tmp_path)
    _init_project_repo(tmp_path, "bar")
    assert _run_new(tmp_path, tmp_path, ["y", "--as", "worktree", "--from", "bar"]) == 0
    shutil.rmtree(wt)

    (issue,) = audit_workspace(tmp_path)
    assert issue.kind == ISSUE_ORPHAN_ADMIN
    assert cmd_fix_worktrees(tmp_path, apply=True) == 0
    assert audit_workspace(tmp_path) == []


def test_locked_leftover_entry_is_kept(tmp_path: Path) -> None:
    wt = _featx(tmp_path)
    subprocess.run(
        ["git", "worktree", "lock", str(wt / "repo")], cwd=tmp_path / "foo" / "repo", check=True
    )
    shutil.rmtree(wt)
    (issue,) = audit_workspace(tmp_path)
    ok, detail = repair_issue(issue)
    assert not ok
    assert "locked" in detail
    assert issue.admin_entry is not None and issue.admin_entry.exists()


def test_deleted_checkout_is_reported_once_as_manual(tmp_path: Path) -> None:
    wt = _featx(tmp_path)
    shutil.rmtree(wt / "repo")
    (issue,) = audit_workspace(tmp_path)
    assert (issue.kind, issue.fixable) == (ISSUE_MISSING_GITDIR_FILE, False)
    command = issue.fix_summary.split("`")[3]
    subprocess.run(command, shell=True, check=True, capture_output=True)
    assert audit_workspace(tmp_path) == []
