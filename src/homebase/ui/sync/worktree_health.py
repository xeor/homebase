from __future__ import annotations

from typing import Any

from ...core.utils import WIDGET_API_ERRORS
from ...workspace.health import (
    WorktreeIssue,
    audit_workspace,
    repair_issue,
)


def _fixable_issues(app: Any) -> list[WorktreeIssue]:
    return [issue for issue in audit_workspace(app.base_dir) if issue.fixable]


def action_fix_worktrees(app: Any) -> None:
    """Entry from the action picker. Shows a confirm modal with the
    list of issues, then runs the fix and shows a result modal."""
    issues = _fixable_issues(app)
    if not issues:
        app._log("worktree health: nothing to auto-fix, see `b health`", "info")
        _show_clean_result(app)
        return

    title = f"Confirm worktree fix: {len(issues)} issue(s)"
    details = _format_issue_list(issues)
    app.push_screen(
        app._confirm_screen_cls(title, details),
        lambda ok: _on_confirm_fix(app, ok, issues),
    )


def _on_confirm_fix(app: Any, ok: bool | None, issues: list) -> None:
    if not ok:
        app._log("worktree fix cancelled", "warn")
        return
    applied = 0
    failed = 0
    per_issue: list[tuple[str, bool, str]] = []
    for issue in issues:
        ok_fix, detail = repair_issue(issue)
        per_issue.append((f"{issue.kind} {issue.path}", ok_fix, detail))
        if ok_fix:
            applied += 1
        else:
            failed += 1
            app._log(f"fix-worktrees {issue.kind} for {issue.path}: {detail}", "error")
    if failed:
        app._log(
            f"worktree fix applied {applied}, failed {failed}; re-running audit",
            "warn",
        )
    else:
        app._log(f"worktree fix applied {applied}", "info")

    _show_fix_result(
        app,
        applied=applied,
        failed=failed,
        per_issue=per_issue,
        remaining=len(_fixable_issues(app)),
    )


def _format_issue_list(issues: list) -> str:
    lines: list[str] = [
        f"[bold]About to repair {len(issues)} worktree health issue(s).[/]",
        "",
    ]
    for issue in issues:
        kind = getattr(issue, "kind", "unknown")
        path = str(getattr(issue, "path", ""))
        detail = str(getattr(issue, "detail", "") or "").strip()
        fix_summary = str(getattr(issue, "fix_summary", "") or "").strip()
        lines.append(f"[yellow]\\[{kind}][/] {path}")
        if detail:
            lines.append(f"    [dim]issue:[/] {detail}")
        if fix_summary:
            lines.append(f"    [dim]fix:[/]   {fix_summary}")
    lines.append("")
    lines.append("[dim]Some repairs may take a moment.[/]")
    return "\n".join(lines)


def _show_fix_result(
    app: Any,
    *,
    applied: int,
    failed: int,
    per_issue: list[tuple[str, bool, str]],
    remaining: int,
) -> None:
    level = "info"
    if failed and not applied:
        level = "error"
    elif failed:
        level = "warn"
    title = f"Worktree fix: {applied} applied, {failed} failed"
    parts: list[str] = [
        f"applied: {applied}",
        f"failed:  {failed}",
        f"remaining issues after fix: {remaining}",
    ]
    summary = " · ".join(parts)
    detail_lines: list[str] = []
    for label, ok, detail in per_issue:
        marker = "[green]ok[/]" if ok else "[red]fail[/]"
        line = f"{marker} {label}"
        if detail:
            line += f" — {detail}"
        detail_lines.append(line)
    details = "\n".join(detail_lines)
    _push_result_screen(app, title, summary, details, level)
    notifier = getattr(app, "notify", None)
    if callable(notifier):
        severity = "information" if level == "info" else "warning" if level == "warn" else "error"
        notifier(title, severity=severity)


def _show_clean_result(app: Any) -> None:
    title = "Worktree fix: nothing to do"
    summary = "nothing homebase can repair by itself; `b health` lists the rest"
    _push_result_screen(app, title, summary, "", "info")
    notifier = getattr(app, "notify", None)
    if callable(notifier):
        notifier("worktree health: nothing to auto-fix", severity="information")


def _push_result_screen(
    app: Any, title: str, summary: str, details: str, level: str
) -> None:
    screen_cls = getattr(app, "_result_screen_cls", None)
    if screen_cls is None:
        return
    try:
        app.push_screen(screen_cls(title, summary, details, level=level))
    except WIDGET_API_ERRORS:
        return


__all__ = ["action_fix_worktrees"]
