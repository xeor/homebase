from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from textual.css.query import NoMatches
from textual.widgets import DataTable

from ...core import utils as core_utils
from ...core.constants import WIDGET_PROJECTS
from ...core.models import ProjectRow
from ...core.utils import WIDGET_API_ERRORS
from ...workspace.projects import git_info, refresh_row_caches
from ..side.tabs import refresh_side_for_paths

_NO_GIT = frozenset({"-", "?"})
_UNKNOWN_DIRTY = frozenset({"~", "?"})

KnownDirty = dict[Path, tuple[str, int, str]]


def known_dirty(rows: list[ProjectRow]) -> KnownDirty:
    """Branch, commit time and git status of the rows that have a status."""
    return {
        row.path: (row.branch, row.git_ts, row.dirty)
        for row in rows
        if row.branch not in _NO_GIT and row.dirty not in _UNKNOWN_DIRTY
    }


def keep_known_dirty(rows: list[ProjectRow], known: KnownDirty) -> None:
    """A full scan does not read the git status. Rows still on the same branch
    and commit keep the one they had."""
    for row in rows:
        before = known.get(row.path)
        if before is not None and row.dirty == "~" and before[:2] == (row.branch, row.git_ts):
            row.dirty = before[2]


def _needs_refresh(app: Any, row: ProjectRow) -> bool:
    if row.branch in _NO_GIT:
        return False
    return row.dirty in _UNKNOWN_DIRTY or row.path in app.git_recheck_paths


def _rows_on_screen(app: Any, rows: list[ProjectRow], minimum: int) -> list[ProjectRow]:
    try:
        table = app.query_one(WIDGET_PROJECTS, DataTable)
    except NoMatches:
        return rows[:minimum]
    first = min(max(0, int(table.scroll_y)), max(0, len(rows) - minimum))
    return rows[first : first + max(minimum, int(table.size.height))]


def maybe_refresh_visible_git(app: Any) -> None:
    if app.fast_exit_requested:
        return
    if app._critical_job_active():
        return
    if app.git_refresh_running:
        return
    if app.cache_worker_running:
        return
    now = time.time()
    if now < float(app.git_refresh_next_due_at):
        return
    if now - app.git_refresh_last_ts < app._git_refresh_min_interval_s():
        return

    rows = app._current_rows()
    if not rows:
        return

    refresh_batch_size = app._git_refresh_batch_size()
    row_scan_limit = max(refresh_batch_size * 4, refresh_batch_size)
    candidates: list[Path] = []
    selected = app._selected_row()
    if selected is not None and _needs_refresh(app, selected):
        candidates.append(selected.path)

    for row in _rows_on_screen(app, rows, row_scan_limit):
        if not _needs_refresh(app, row):
            continue
        candidates.append(row.path)
        if len(candidates) >= refresh_batch_size:
            break

    if not candidates:
        return
    uniq: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        uniq.append(path)
    app._start_git_refresh(uniq, "visible")


def start_git_refresh(app: Any, paths: list[Path], reason: str) -> None:
    if app.git_refresh_running or not paths:
        return
    specs: list[Path] = []
    for path in paths:
        hit = app._find_row(path)
        if hit is None:
            continue
        rows, idx = hit
        row = rows[idx]
        if row.branch in _NO_GIT:
            continue
        specs.append(row.path)
    if not specs:
        return

    app.git_refresh_running = True
    app.git_refresh_paths = set(specs)
    app.git_refresh_reason = reason
    app.git_refresh_last_ts = time.time()
    app.git_refresh_next_due_at = app.git_refresh_last_ts + app._git_refresh_interval_s()
    try:
        app._refresh_table()
        refresh_side_for_paths(app, specs)
    except (*WIDGET_API_ERRORS, NoMatches):
        pass

    def worker() -> None:
        updated: list[tuple[Path, str, str, int]] = []
        for path in specs:
            try:
                if not path.exists():
                    continue
                branch, dirty, git_ts = git_info(path, include_dirty=True)
                updated.append((path, branch, dirty, git_ts))
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
        app.call_from_thread(app._on_git_refresh_done, updated)

    threading.Thread(target=worker, daemon=True).start()


def on_git_refresh_done(app: Any, updated: list[tuple[Path, str, str, int]]) -> None:
    app.git_refresh_running = False
    app.git_recheck_paths -= app.git_refresh_paths
    app.git_refresh_paths = set()
    app.git_refresh_reason = ""
    app.git_refresh_last_ts = time.time()
    app.git_refresh_next_due_at = app.git_refresh_last_ts + app._git_refresh_interval_s()
    now_ts = int(time.time())
    touched: list[ProjectRow] = []
    for path, branch, dirty, git_ts in updated:
        hit = app._find_row(path)
        if hit is None:
            continue
        rows, idx = hit
        row = rows[idx]
        row.branch = branch
        row.dirty = dirty
        row.git_ts = git_ts
        if git_ts > 0:
            row.last_ts = git_ts
            row.last = core_utils.fmt_ymd(git_ts)
            row.src = "git"
        else:
            row.src = "fs"
        row.last_cached_ts = now_ts
        refresh_row_caches(row)
        touched.append(row)
    # Shown either way; only the cache owner writes background results.
    if touched and app._is_cache_owner():
        app._touch_rows_cache(touched)
    try:
        app._refresh_table()
        refresh_side_for_paths(app, [row.path for row in touched])
    except (*WIDGET_API_ERRORS, NoMatches):
        pass
