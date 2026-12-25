from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ...core.models import ProjectRow
from ...metadata.api import property_tokens


def match_query_lower(row: ProjectRow, q_lower: str) -> bool:
    if not q_lower:
        return True
    hay = " ".join(
        [
            row.name,
            row.description,
            " ".join(row.tags),
            " ".join(row.properties),
            property_tokens(row.properties),
            row.branch,
            row.path.as_posix(),
        ]
    ).lower()
    return q_lower in hay


def same_path(a: Path | None, b: Path | None) -> bool:
    if a is None or b is None:
        return False
    if a == b:
        return True
    try:
        return a.resolve() == b.resolve()
    except (OSError, RuntimeError, ValueError):
        return str(a) == str(b)


def index_of_path(rows: Sequence[ProjectRow], target: Path | None) -> int:
    """Index of the row showing ``target``, or -1.

    Runs on every cursor move, so symlinks are only resolved for a row with the
    same name as ``target`` and only when no row matches literally."""
    if target is None:
        return -1
    for idx, row in enumerate(rows):
        if row.path == target:
            return idx
    for idx, row in enumerate(rows):
        if row.path.name == target.name and same_path(row.path, target):
            return idx
    return -1


def has_open_pane(path: Path, open_pane_count_by_project: dict[Path, int]) -> bool:
    return open_pane_count_by_project.get(path, 0) > 0
