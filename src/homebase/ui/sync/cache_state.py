from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...cache.api import cache_delete_paths, cache_load_rows, cache_upsert_rows
from ...core.models import ProjectRow
from ...core.utils import CACHE_REFRESH_ERRORS
from ...metadata.api import normalize_property_keys, property_defs_pinned
from ...workspace.projects import build_row_haystack_lower


def touch_rows_cache(
    app: Any,
    *,
    base_dir: Path,
    rows: list[ProjectRow],
    removed: list[Path] | None = None,
) -> None:
    app.cache_refresh_epoch += 1
    if app.cache_worker_running:
        app.cache_refresh_pending = True
        app.cache_refresh_pending_force = True
        app.cache_refresh_pending_reason = "local mutation"
    try:
        if rows:
            now_ts = int(time.time())
            for row in rows:
                row.last_cached_ts = now_ts
                if row.last_reconciled_ts <= 0:
                    row.last_reconciled_ts = now_ts
            ts = cache_upsert_rows(base_dir, rows, touch_refresh_ts=True)
            app.cache_last_refresh_ts = max(app.cache_last_refresh_ts, ts)
        if removed:
            ts = cache_delete_paths(base_dir, removed, touch_refresh_ts=True)
            app.cache_last_refresh_ts = max(app.cache_last_refresh_ts, ts)
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        app._log_error_counted(
            "cache_partial_update",
            f"cache partial update failed ({exc.__class__.__name__}): {exc}",
        )


LoadedRows = tuple[list[ProjectRow], list[ProjectRow], int]


def load_rows(base_dir: Path, cache_max_age_s: int) -> LoadedRows:
    with property_defs_pinned():
        return cache_load_rows(
            base_dir,
            cache_max_age_s,
            normalize_property_keys=normalize_property_keys,
            build_row_haystack_lower=build_row_haystack_lower,
        )


def _apply_rows(app: Any, loaded: LoadedRows) -> bool:
    active, archived, refreshed = loaded
    if not active and not archived:
        return False
    # A delete or archive in progress already took its rows out of the table.
    leaving = app.action_worker_leaving
    if leaving:
        active = [row for row in active if row.path not in leaving]
        archived = [row for row in archived if row.path not in leaving]
    app.active_rows = active
    app.archived_rows = archived
    app._invalidate_current_rows_cache()
    app._apply_dynamic_properties_all_rows()
    app._log_row_health_issues(app.active_rows + app.archived_rows)
    app.cache_last_refresh_ts = refreshed
    return True


def reload_rows_from_cache(app: Any, *, base_dir: Path, cache_max_age_s: int) -> bool:
    return _apply_rows(app, load_rows(base_dir, cache_max_age_s))


def start_reload_rows(
    app: Any,
    *,
    base_dir: Path,
    cache_max_age_s: int,
    on_applied: Callable[[], None],
) -> None:
    """Reload all rows without blocking the UI: read in a worker, swap them in
    on the UI thread, then call ``on_applied``. The latest call wins."""
    app.rows_reload_running = True
    app.rows_reload_token += 1
    token = app.rows_reload_token
    epoch = app.cache_refresh_epoch

    def done(loaded: LoadedRows | None, error: str) -> None:
        if app.fast_exit_requested or token != app.rows_reload_token:
            return
        if epoch != app.cache_refresh_epoch:
            # The user changed a row meanwhile; it is in the cache but maybe
            # not in what the worker read.
            start_reload_rows(
                app,
                base_dir=base_dir,
                cache_max_age_s=cache_max_age_s,
                on_applied=on_applied,
            )
            return
        app.rows_reload_running = False
        if loaded is None:
            app._log_error_counted("cache_reload", f"cache reload failed: {error}")
            return
        if _apply_rows(app, loaded):
            on_applied()

    def worker() -> None:
        loaded: LoadedRows | None = None
        error = ""
        try:
            loaded = load_rows(base_dir, cache_max_age_s)
            app._warm_row_health(loaded[0] + loaded[1])
        except CACHE_REFRESH_ERRORS as exc:
            loaded = None
            error = f"{exc.__class__.__name__}: {exc}"
        app.call_from_thread(done, loaded, error)

    threading.Thread(target=worker, daemon=True).start()
