"""Everything `b health` and `b daemon` check under base, as one list."""
from __future__ import annotations

import shlex
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from ..core.constants import LEVEL_ERROR
from ..metadata.api import base_meta_issues
from .health import (
    ISSUE_ORPHAN_ADMIN,
    ISSUE_UNMANAGED,
    WorktreeIssue,
    audit_workspace,
    project_dirs,
)

CHECK_WORKTREE = "worktree"
CHECK_METADATA = "metadata"
SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
# Worth knowing, but does not make the base unhealthy.
SEVERITY_NOTE = "note"
SEVERITIES = (SEVERITY_ERROR, SEVERITY_WARNING, SEVERITY_NOTE)


@dataclass(frozen=True)
class HealthIssue:
    check: str
    severity: str
    kind: str
    path: str
    parent_path: str
    detail: str
    fix: str
    # `b fix-worktrees --apply` repairs it.
    auto_fix: bool
    # Alternative commands that delete the worktree; empty when not applicable.
    remove: tuple[str, ...] = ()


@dataclass(frozen=True)
class HealthReport:
    base_dir: str
    checked_at: int
    took_s: float
    issues: tuple[HealthIssue, ...]

    def count(self, severity: str) -> int:
        return sum(1 for issue in self.issues if issue.severity == severity)

    @property
    def problems(self) -> int:
        return self.count(SEVERITY_ERROR) + self.count(SEVERITY_WARNING)

    def summary(self) -> str:
        """`2 errors, 1 note`, or `ok`."""
        parts = [
            f"{n} {severity}{'' if n == 1 else 's'}"
            for severity in SEVERITIES
            if (n := self.count(severity))
        ]
        if not self.problems:
            parts.insert(0, "ok")
        return ", ".join(parts)

    def to_dict(self) -> dict[str, object]:
        return {
            "base_dir": self.base_dir,
            "checked_at": self.checked_at,
            "took_s": round(self.took_s, 3),
            "ok": self.problems == 0,
            "counts": {severity: self.count(severity) for severity in SEVERITIES},
            "issues": [asdict(issue) for issue in self.issues],
        }


def _worktree_severity(kind: str) -> str:
    if kind == ISSUE_UNMANAGED:
        return SEVERITY_NOTE
    return SEVERITY_WARNING if kind == ISSUE_ORPHAN_ADMIN else SEVERITY_ERROR


def _remove_commands(issue: WorktreeIssue, severity: str) -> tuple[str, ...]:
    path = shlex.quote(str(issue.path))
    if severity == SEVERITY_ERROR:
        return (f"b rm {path}",)
    if issue.kind == ISSUE_UNMANAGED:
        git = f"git -C {shlex.quote(str(issue.parent_path))} worktree"
        # git refuses when there are changes; by hand deletes them too.
        return (f"{git} remove {path}", f"rm -rf {path} && {git} prune")
    return ()


def _from_worktree(issue: WorktreeIssue) -> HealthIssue:
    severity = _worktree_severity(issue.kind)
    return HealthIssue(
        check=CHECK_WORKTREE,
        severity=severity,
        kind=issue.kind,
        path=str(issue.path),
        parent_path=str(issue.parent_path) if issue.parent_path else "",
        detail=issue.detail,
        fix=issue.fix_summary,
        auto_fix=issue.fixable,
        remove=_remove_commands(issue, severity),
    )


def _metadata_issues(project: Path) -> list[HealthIssue]:
    return [
        HealthIssue(
            check=CHECK_METADATA,
            severity=SEVERITY_ERROR if level == LEVEL_ERROR else SEVERITY_WARNING,
            kind=code,
            path=str(project),
            parent_path="",
            detail=detail,
            fix=(
                f"`b fix --marker {shlex.quote(str(project))}`"
                if code == "missing_meta"
                else f"edit {project / '.base.yaml'}"
            ),
            auto_fix=False,
        )
        for level, code, detail in base_meta_issues(project)
    ]


def collect_health(base_dir: Path) -> HealthReport:
    """Full check of the active projects; reads only, archives are skipped."""
    t0 = time.monotonic()
    issues = [_from_worktree(issue) for issue in audit_workspace(base_dir)]
    for project in project_dirs(base_dir):
        issues.extend(_metadata_issues(project))
    issues.sort(key=lambda issue: (SEVERITIES.index(issue.severity), issue.path, issue.kind))
    return HealthReport(
        base_dir=str(base_dir),
        checked_at=int(time.time()),
        took_s=time.monotonic() - t0,
        issues=tuple(issues),
    )
