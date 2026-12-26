from __future__ import annotations

import os
import subprocess
from pathlib import Path

from ..metadata.api import (
    load_base_repo_dir,
    load_base_worktree,
    resolve_project_repo,
    save_base_worktree,
)


def _project_repo(project_dir: Path) -> Path:
    repo = resolve_project_repo(project_dir)
    return repo if repo is not None else project_dir


def move_project(base_dir: Path, old: Path, new: Path) -> None:
    """Move/rename a project directory, keeping worktree pointers correct.

    Worktree row: relies on ``git worktree repair`` after the rename
    to rewrite the parent's ``.git/worktrees/<id>/gitdir`` back at
    the new path. Parent row: also reaches into every child
    ``.base.yaml`` and rewrites ``worktree.of`` / ``worktree.parent_path``.
    """
    if old == new:
        return
    block = load_base_worktree(old)
    children: list[Path] = [] if block is not None else find_worktree_children(base_dir, old.name)
    old_repo_dir = load_base_repo_dir(old) or "repo"

    old.rename(new)

    if block is not None:
        _repair_worktree_pointers(new / old_repo_dir)
        _rewrite_worktree_meta(new)
        return
    if children:
        _repair_worktree_pointers(new / old_repo_dir)
        new_parent_repo = new / old_repo_dir
        for child in children:
            _rewrite_child_meta(
                child,
                new_parent_name=new.name,
                new_parent_path=str(new_parent_repo),
            )


def repair_after_move(
    base_dir: Path, new_path: Path, *, children: list[Path] | None = None
) -> None:
    """Re-anchor worktree pointers after a project at ``new_path``
    has just been moved/renamed. Safe to call on plain projects (no-op).
    ``children`` are the worktrees of that name when already looked up."""
    block = load_base_worktree(new_path)
    repo_dir = load_base_repo_dir(new_path) or "repo"
    if block is not None:
        _repair_worktree_pointers(new_path / repo_dir)
        _rewrite_worktree_meta(new_path)
        return
    if children is None:
        children = find_worktree_children(base_dir, new_path.name)
    if children:
        _repair_worktree_pointers(new_path / repo_dir)
        new_parent_repo = new_path / repo_dir
        for child in children:
            _rewrite_child_meta(
                child,
                new_parent_name=new_path.name,
                new_parent_path=str(new_parent_repo),
            )


def worktree_children(base_dir: Path) -> dict[str, list[Path]]:
    """Worktree projects by the name of the project they belong to."""
    if not base_dir.is_dir():
        return {}
    with os.scandir(base_dir) as entries:
        names = sorted(
            entry.name
            for entry in entries
            if not entry.name.startswith(".")
            and entry.name not in {"_archive", "_tags"}
            and entry.is_dir()
        )
    out: dict[str, list[Path]] = {}
    for name in names:
        block = load_base_worktree(base_dir / name)
        if block is not None:
            out.setdefault(block["of"], []).append(base_dir / name)
    return out


def find_worktree_children(base_dir: Path, parent_name: str) -> list[Path]:
    return worktree_children(base_dir).get(parent_name, []) if parent_name else []


def _repair_worktree_pointers(repo: Path) -> None:
    if not repo.exists():
        return
    try:
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "repair"],
            capture_output=True,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return


def _rewrite_worktree_meta(worktree_dir: Path) -> None:
    block = load_base_worktree(worktree_dir)
    if block is None:
        return
    parent_path = block.get("parent_path", "")
    save_base_worktree(
        worktree_dir,
        of=block["of"],
        branch=block["branch"],
        parent_path=parent_path or None,
        gitdir_id=block.get("gitdir_id"),
    )


def _rewrite_child_meta(child: Path, *, new_parent_name: str, new_parent_path: str) -> None:
    block = load_base_worktree(child)
    if block is None:
        return
    save_base_worktree(
        child,
        of=new_parent_name,
        branch=block["branch"],
        parent_path=new_parent_path,
        gitdir_id=block.get("gitdir_id"),
    )


__all__ = [
    "find_worktree_children",
    "move_project",
    "repair_after_move",
    "worktree_children",
]
