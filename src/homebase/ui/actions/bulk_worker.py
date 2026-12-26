"""Runs a bulk action that touches many files (delete, archive) in a thread."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

from ...core.models import ProjectRow


def begin_action_worker(app: Any, action: str, total: int) -> None:
    app.action_worker_running = True
    app.action_worker_action = action
    app.action_worker_total = total
    app.action_worker_done = 0
    app.action_worker_current = ""
    app.action_worker_stage = "queued"
    app.action_worker_command = ""
    app.action_worker_started_ts = int(time.time())
    app._busy_start(f"running {action} on target")
    app._worker_debug(f"action worker start: action={action} items={total}")


def end_action_worker(app: Any) -> None:
    app.action_worker_done = app.action_worker_total
    app.action_worker_current = ""
    app.action_worker_running = False
    app.action_worker_action = ""
    app.action_worker_total = 0
    app.action_worker_started_ts = 0
    app.action_worker_stage = ""
    app.action_worker_command = ""
    app._busy_stop()


class ThreadApp:
    """What the bulk action handlers use of the app, safe outside the UI thread.

    Rows are looked up in a snapshot, and messages go to the UI thread."""

    def __init__(self, app: Any, rows: dict[Path, ProjectRow]) -> None:
        self._app = app
        self._rows = rows
        self.base_dir: Path = app.base_dir
        self.notes_config = app.notes_config
        # Handlers drop the paths that are done.
        self.multi_selected = set(rows)

    def _log(self, message: str, level: str = "info") -> None:
        self._app.call_from_thread(self._app._log, message, level)

    def notify(self, message: str, *, severity: str = "information") -> None:
        self._app.call_from_thread(self._app.notify, message, severity=severity)

    def _find_row(self, path: Path) -> tuple[list[ProjectRow], int] | None:
        row = self._rows.get(path)
        return None if row is None else ([row], 0)

    def _resolve_notes_path_for_row(self, row: ProjectRow) -> Path:
        return self._app._resolve_notes_path_for_row(row)

    def _notes_template_context(self, row: ProjectRow) -> dict[str, str]:
        return self._app._notes_template_context(row)

    def _build_archived_row_from_entry(
        self, path: Path, *, keep_size_of: ProjectRow | None = None
    ) -> ProjectRow:
        return self._app._build_archived_row_from_entry(path, keep_size_of=keep_size_of)


def start_bulk_worker(
    app: Any,
    action: str,
    paths: list[Path],
    *,
    run_one: Callable[[Any, Path], None],
    finish: Callable[[], None],
) -> None:
    """Call ``run_one`` for each path in a thread, then ``finish`` in the UI
    thread. The rows leave the table at once, so nothing else can be started on
    a project that is being removed; the ones that failed come back."""
    rows: dict[Path, ProjectRow] = {}
    for path in paths:
        hit = app._find_row(path)
        if hit is not None:
            rows[path] = hit[0][hit[1]]
    was_selected = app.multi_selected & set(paths)
    thread_app = ThreadApp(app, rows)

    begin_action_worker(app, action, len(paths))
    app.action_worker_leaving = frozenset(paths)
    app._remove_paths_local(paths)
    app._refresh_table()
    app._refresh_side()

    def done() -> None:
        end_action_worker(app)
        app.action_worker_leaving = frozenset()
        for path, row in rows.items():
            if path.exists():
                app._upsert_row_local(row)
        app.multi_selected |= was_selected & thread_app.multi_selected
        finish()

    def worker() -> None:
        try:
            for index, path in enumerate(paths):
                app.call_from_thread(
                    app._on_archive_action_worker_progress, index, path.name, action, ""
                )
                run_one(thread_app, path)
        finally:
            app.call_from_thread(done)

    threading.Thread(target=worker, daemon=True).start()
