"""The `last commit` line of the Overview tab, read by git off the UI thread.

The Overview is drawn on every cursor move, so the line comes from a cache that
is keyed on the commit HEAD points at. A miss starts one worker; rows the cursor
passes while it runs are skipped, only the latest one is read next."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...core.models import ProjectRow
from ...workspace.projects import last_commit_signature, read_last_commit

_CACHE_MAX = 2048
# For repos whose HEAD cannot be resolved without git (reftable, no commits).
_UNSIGNED_TTL_S = 10.0


@dataclass
class _Entry:
    signature: str | None
    text: str
    read_at: float


@dataclass
class LastCommitState:
    entries: dict[Path, _Entry] = field(default_factory=dict)
    running: bool = False
    # The newest row that asked, as (project path, repo_dir).
    wanted: tuple[Path, str] | None = None


def last_commit_text(app: Any, row: ProjectRow) -> str | None:
    """The cached line, "" when the project has no repo, or None while the
    first read is running."""
    if not row.repo_dir or not (row.path / row.repo_dir / ".git").exists():
        return ""
    state: LastCommitState = app.last_commit
    signature = last_commit_signature(row.path, row.repo_dir)
    entry = state.entries.get(row.path)
    if entry is not None and entry.signature == signature:
        if signature is not None or time.monotonic() - entry.read_at < _UNSIGNED_TTL_S:
            return entry.text
    state.wanted = (row.path, row.repo_dir)
    _start_worker(app)
    return entry.text if entry is not None else None


def _start_worker(app: Any) -> None:
    state: LastCommitState = app.last_commit
    if state.running or state.wanted is None or app.fast_exit_requested:
        return
    path, repo_dir = state.wanted
    state.wanted = None
    state.running = True

    def worker() -> None:
        signature = last_commit_signature(path, repo_dir)
        text = read_last_commit(path, repo_dir)
        app.call_from_thread(on_last_commit_read, app, path, signature, text)

    threading.Thread(target=worker, daemon=True).start()


def on_last_commit_read(app: Any, path: Path, signature: str | None, text: str) -> None:
    state: LastCommitState = app.last_commit
    state.running = False
    if len(state.entries) >= _CACHE_MAX:
        state.entries.clear()
    state.entries[path] = _Entry(signature, text, time.monotonic())
    if app.fast_exit_requested:
        return
    if app.selected_path == path:
        app._refresh_side()
    _start_worker(app)
