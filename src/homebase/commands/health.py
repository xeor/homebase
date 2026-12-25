from __future__ import annotations

import json
from pathlib import Path

from ..workspace.health_report import SEVERITY_ERROR, HealthReport, collect_health


def render_health(report: HealthReport) -> str:
    lines = [f"health {report.base_dir}: {report.summary()} ({report.took_s:.1f}s)"]
    for issue in report.issues:
        lines += [
            "",
            f"{issue.severity}  {issue.check}/{issue.kind}  {issue.path}",
            f"  {issue.detail}",
            f"  fix ({'auto' if issue.auto_fix else 'manual'}): {issue.fix}",
        ]
        if issue.remove:
            lines.append(f"  not needed any more: `{issue.remove[0]}`")
        lines += [
            f"  or by hand (deletes uncommitted changes too): `{command}`"
            for command in issue.remove[1:]
        ]
    if any(issue.remove and issue.severity == SEVERITY_ERROR for issue in report.issues):
        lines += ["", "after `b rm`, `b fix-worktrees --apply` clears what git still remembers"]
    auto = sum(1 for issue in report.issues if issue.auto_fix)
    if auto:
        lines += ["", f"`b fix-worktrees --apply` repairs the {auto} marked auto"]
    return "\n".join(lines)


def cmd_health(base_dir: Path, *, json_output: bool = False) -> int:
    """0 = healthy (notes allowed), 1 = errors or warnings."""
    report = collect_health(base_dir)
    print(json.dumps(report.to_dict(), indent=2) if json_output else render_health(report))
    return 1 if report.problems else 0
