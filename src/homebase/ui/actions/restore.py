"""Restores the queued archive entries one at a time. The files are moved or
unpacked in a thread; checks, dialogs and row updates stay in the UI thread."""
from __future__ import annotations

import sqlite3
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ...commands.archive import archive_restore_internal
from ...core.models import ProjectRow, RestoreTargetExistsError
from ...workspace.projects import project_row
from ...workspace.rows import archived_restore_target
from ..screens.choices import SingleChoiceScreen
from ..screens.restore import RestorePathScreen

_BUSY_LABEL = "restoring target items"
_ROW_ERRORS = (OSError, ValueError, TypeError, subprocess.SubprocessError, sqlite3.Error, yaml.YAMLError)


@dataclass
class RestoreOutcome:
    path: Path
    restored: Path | None = None
    row: ProjectRow | None = None
    conflict: RestoreTargetExistsError | None = None
    error: str = ""


def start_restore_queue(app: Any, paths: list[Path]) -> None:
    app.pending_restore_queue = list(paths)
    app.pending_restore_ok = 0
    app.pending_restore_failed = 0
    app._busy_start(_BUSY_LABEL)
    process_next_restore(app)


def _finish_queue(app: Any) -> None:
    app._busy_stop()
    app._request_tag_sync("restore batch")
    app._refresh_data()
    app.selected_path = None
    app._refresh_table()
    app._log(
        f"restore finished: ok={app.pending_restore_ok}, failed={app.pending_restore_failed}",
        "info",
    )
    app._refresh_side()


def _next_after(app: Any, path: Path, *, ok: bool) -> None:
    if ok:
        app.pending_restore_ok += 1
    else:
        app.pending_restore_failed += 1
    app.multi_selected.discard(path)
    app.pending_restore_queue.pop(0)
    process_next_restore(app)


def process_next_restore(app: Any) -> None:
    """Start the first item of the queue. The app is marked busy meanwhile."""
    if not app.pending_restore_queue:
        _finish_queue(app)
        return
    path = app.pending_restore_queue[0]
    _start_restore(app, path, archived_restore_target(app.base_dir, path), override=False)


def _start_restore(app: Any, path: Path, target: Path, *, override: bool) -> None:
    ok, reason, old_note, new_note, note_command = app._restore_note_sync_precheck(path, target)
    if not ok:
        app._log(f"restore skipped for {path.name}: {reason}", "warn")
        app.notify(f"Restore skipped: {reason}", severity="warning")
        _next_after(app, path, ok=False)
        return
    hit = app._find_row(path)
    archived_row = hit[0][hit[1]] if hit is not None else None
    # The size of a packed entry is that of the .tgz, not of the project.
    keep_size_of = archived_row if archived_row is not None and not archived_row.packed else None

    def work() -> RestoreOutcome:
        try:
            restored = archive_restore_internal(
                app.base_dir,
                path,
                target_override=target if override else None,
                sync_tags=False,
            )
            note_ok, note_err = app._sync_note_after_restore(old_note, new_note, note_command)
        except RestoreTargetExistsError as exc:
            if override:
                return RestoreOutcome(path, error=str(exc))
            return RestoreOutcome(path, conflict=exc)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return RestoreOutcome(path, error=str(exc))
        if not note_ok:
            return RestoreOutcome(path, error=f"note sync failed ({note_err})")
        try:
            row = project_row(restored, archived=False, keep_size_of=keep_size_of)
        except _ROW_ERRORS:
            row = None  # the refresh at the end of the queue reads it again
        return RestoreOutcome(path, restored=restored, row=row)

    def worker() -> None:
        outcome = RestoreOutcome(path, error="unexpected error, see the terminal output")
        try:
            outcome = work()
        finally:
            app.call_from_thread(on_restore_done, app, outcome)

    threading.Thread(target=worker, daemon=True).start()


def on_restore_done(app: Any, outcome: RestoreOutcome) -> None:
    path = outcome.path
    if outcome.conflict is not None:
        conflict = outcome.conflict
        app._busy_stop()
        app.push_screen(
            SingleChoiceScreen(
                f"Restore conflict for {path.name}",
                [("skip", "skip this item"), ("other", "restore to another location")],
            ),
            lambda choice: _on_conflict_choice(app, choice, path, conflict),
        )
        return
    if outcome.restored is None:
        app._log(f"restore failed for {path.name}: {outcome.error}", "error")
        _next_after(app, path, ok=False)
        return
    app._log(f"restored: {path.name} -> {outcome.restored}", "info")
    app._remove_paths_local([path])
    if outcome.row is not None:
        app._upsert_row_local(outcome.row)
        app._touch_rows_cache([outcome.row], removed=[path])
    _next_after(app, path, ok=True)


def _on_conflict_choice(
    app: Any, choice: str | None, path: Path, conflict: RestoreTargetExistsError
) -> None:
    if choice == "other":
        app.push_screen(
            RestorePathScreen(conflict.target, app.base_dir),
            lambda target: _on_other_target(app, target, path),
        )
        return
    app._log(f"restore skipped for {path.name}: target exists", "warn")
    app._busy_start(_BUSY_LABEL)
    _next_after(app, path, ok=False)


def _on_other_target(app: Any, target: Path | None, path: Path) -> None:
    app._busy_start(_BUSY_LABEL)
    if target is None:
        app._log(f"restore skipped for {path.name}: no alternate target", "warn")
        _next_after(app, path, ok=False)
        return
    _start_restore(app, path, target, override=True)
