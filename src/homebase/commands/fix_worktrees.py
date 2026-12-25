from __future__ import annotations

import sys
from pathlib import Path

from ..workspace.health import ISSUE_UNMANAGED, audit_workspace, repair_issue


def cmd_fix_worktrees(base_dir: Path, *, apply: bool) -> int:
    # A live worktree homebase does not manage is not broken (see `b health`).
    issues = [i for i in audit_workspace(base_dir) if i.kind != ISSUE_UNMANAGED]
    if not issues:
        print("worktree health: clean")
        return 0
    print(f"worktree health: {len(issues)} issue(s) detected")
    for issue in issues:
        print(f"  - [{issue.kind}] {issue.path}")
        print(f"      detail: {issue.detail}")
        print(f"      fix ({'auto' if issue.fixable else 'manual'}): {issue.fix_summary}")
    if not apply:
        return 1
    rc = 0
    for issue in issues:
        if not issue.fixable:
            print(f"  skip {issue.kind} for {issue.path}: needs a manual fix", file=sys.stderr)
            rc = rc or 1
            continue
        ok, detail = repair_issue(issue)
        status = "ok" if ok else "fail"
        print(f"  fix {issue.kind} for {issue.path}: {status} ({detail})", file=sys.stderr)
        if not ok:
            rc = 2
    return rc
