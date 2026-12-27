from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from homebase.core.models import PreOutcome, ProjectRow, RestoreTargetExistsError
from homebase.ui.actions import bulk_dispatch, restore


def make_row(path: Path, *, archived: bool = False, packed: bool = False) -> ProjectRow:
    return ProjectRow(
        path=path, name=path.name, branch="-", dirty="", last="-", src="fs",
        created="-", tags=[], properties=[], description="", created_ts=0, last_ts=0,
        git_ts=0, opened_ts=0, is_fork=False, is_tmp=False, archived=archived,
        restore_target=None, archived_ts=0, wip=False, suffix=None, packed=packed,
        size_bytes=123, size_refresh_count=9,
    )


class App:
    """Runs what a worker hands over when the test calls ``pump``."""

    def __init__(self, base: Path, rows: list[ProjectRow]) -> None:
        self.base_dir = base
        self.rows = rows
        self.notes_config: dict[str, object] = {"archive": {"enabled": False}}
        self.multi_selected = {row.path for row in rows}
        self.selected_path: Path | None = None
        self.view_mode = "active"
        self.action_worker_running = False
        self.new_project_running = False
        self.pending_restore_queue: list[Path] = []
        self.pending_restore_ok = self.pending_restore_failed = 0
        self.logs: list[str] = []
        self.screens: list[tuple[Any, Any]] = []
        self.busy = 0
        self._handed: list[tuple[Any, tuple, dict, threading.Event]] = []
        self._new = threading.Condition()
        self.ui_thread = threading.current_thread()

    def call_from_thread(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        assert threading.current_thread() is not self.ui_thread
        ran = threading.Event()
        with self._new:
            self._handed.append((fn, args, kwargs, ran))
            self._new.notify()
        assert ran.wait(10)

    def pump(self, until: Any) -> None:
        while not until():
            with self._new:
                assert self._new.wait_for(lambda: self._handed, 10)
                fn, args, kwargs, ran = self._handed.pop(0)
            try:
                fn(*args, **kwargs)
            finally:
                ran.set()

    def _find_row(self, path: Path):
        return next(((self.rows, i) for i, r in enumerate(self.rows) if r.path == path), None)

    def _remove_paths_local(self, paths: list[Path]) -> None:
        assert threading.current_thread() is self.ui_thread
        self.rows = [r for r in self.rows if r.path not in paths]
        self.multi_selected -= set(paths)

    def _upsert_row_local(self, row: ProjectRow) -> None:
        assert threading.current_thread() is self.ui_thread
        self.rows = [r for r in self.rows if r.path != row.path] + [row]

    def _build_archived_row_from_entry(self, path: Path, *, keep_size_of=None) -> ProjectRow:
        row = make_row(path, archived=True)
        row.size_bytes = keep_size_of.size_bytes
        return row

    def _log(self, message: str, _level: str = "info") -> None:
        self.logs.append(message)

    def _busy_start(self, _label: str) -> None:
        self.busy += 1

    def _busy_stop(self) -> None:
        self.busy -= 1

    def _preflight_bulk_action(self, _action: str, paths: list[Path]):
        return paths, []

    def _restore_note_sync_precheck(self, _path: Path, _target: Path):
        return True, "", None, None, ""

    def _sync_note_after_restore(self, *_args: Any) -> tuple[bool, str]:
        return True, ""

    def push_screen(self, screen: Any, callback: Any) -> None:
        self.screens.append((screen, callback))

    def _nothing(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    _refresh_table = _refresh_side = _refresh_data = _request_tag_sync = _nothing
    _touch_rows_cache = _start_cache_refresh = _worker_debug = _nothing
    _on_archive_action_worker_progress = notify = _nothing


def confirm(app: App, action: str, paths: list[Path], **internal: Any) -> None:
    def unused(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("not expected")

    names = (
        "archive_move_internal", "archive_restore_internal", "archive_pack_internal",
        "archive_unpack_internal", "delete_internal", "is_packed_archive_path",
        "open_meta_for_review", "rename_legacy_base_yaml", "project_row",
        "deworktree_internal",
    )
    callbacks = {name: internal.get(name, unused) for name in names}
    bulk_dispatch.on_confirm_bulk(
        app, True, action, paths, row_build_errors=(OSError,), **callbacks
    )


@pytest.fixture(autouse=True)
def _no_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        bulk_dispatch.hooks_runtime,
        "dispatch_pre",
        lambda *_a, on_done, **_k: on_done(PreOutcome(cancelled=False, reason="", change={})),
    )
    monkeypatch.setattr(bulk_dispatch.hooks_runtime, "dispatch_post", lambda *_a, **_k: None)


def test_delete_runs_in_a_thread_and_a_failed_row_comes_back(tmp_path: Path) -> None:
    good, bad = tmp_path / "good", tmp_path / "bad"
    good.mkdir()
    bad.mkdir()
    app = App(tmp_path, [make_row(good), make_row(bad)])
    threads: list[threading.Thread] = []

    def delete(_base: Path, path: Path, *, sync_tags: bool) -> None:
        threads.append(threading.current_thread())
        if path == bad:
            raise PermissionError("no access")
        path.rmdir()

    confirm(app, "delete", [good, bad], delete_internal=delete)
    assert app.action_worker_running
    assert app.rows == []  # hidden while the files go away

    confirm(app, "delete", [good])
    assert "delete not started: delete is still running" in app.logs

    app.pump(lambda: not app.action_worker_running)
    assert app.ui_thread not in threads
    assert [row.path for row in app.rows] == [bad]
    assert app.multi_selected == {bad}
    assert "delete failed for bad: no access" in app.logs
    assert "delete finished: ok=1, failed=1" in app.logs
    assert app.busy == 0


def test_archive_keeps_the_known_size(tmp_path: Path) -> None:
    src, dest = tmp_path / "p", tmp_path / "_archive" / "p"
    src.mkdir()
    app = App(tmp_path, [make_row(src)])
    confirm(app, "archive", [src], archive_move_internal=lambda *_a, **_k: dest)
    app.pump(lambda: not app.action_worker_running)
    assert [(row.path, row.size_bytes) for row in app.rows] == [(dest, 123)]


def test_restore_queue_handles_conflict_failure_and_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, c = (tmp_path / "_archive" / name for name in "abc")
    app = App(tmp_path, [make_row(p, archived=True) for p in (a, b, c)])
    kept: list[ProjectRow | None] = []

    def fake_restore(_base: Path, path: Path, *, target_override, sync_tags: bool) -> Path:
        assert threading.current_thread() is not app.ui_thread
        if path == a:
            raise RestoreTargetExistsError(path, tmp_path / "a")
        if path == b:
            raise OSError("disk full")
        return tmp_path / path.name

    def fake_row(path: Path, *, archived: bool, keep_size_of) -> ProjectRow:
        kept.append(keep_size_of)
        return make_row(path)

    monkeypatch.setattr(restore, "archive_restore_internal", fake_restore)
    monkeypatch.setattr(restore, "project_row", fake_row)

    confirm(app, "restore", [a, b, c])
    app.pump(lambda: bool(app.screens))
    assert app.busy == 0  # not busy while it waits for an answer
    app.screens[0][1]("skip")
    app.pump(lambda: not app.pending_restore_queue)

    assert (app.pending_restore_ok, app.pending_restore_failed) == (1, 2)
    assert "restore failed for b: disk full" in app.logs
    assert {row.path for row in app.rows} == {a, b, tmp_path / "c"}
    assert kept[0] is not None and kept[0].path == c
    assert app.busy == 0


def test_restore_of_a_packed_entry_measures_the_size_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packed = tmp_path / "_archive" / "p.tgz"
    app = App(tmp_path, [make_row(packed, archived=True, packed=True)])
    kept: list[ProjectRow | None] = []
    monkeypatch.setattr(restore, "archive_restore_internal", lambda *_a, **_k: tmp_path / "p")
    monkeypatch.setattr(
        restore,
        "project_row",
        lambda path, *, archived, keep_size_of: kept.append(keep_size_of) or make_row(path),
    )
    confirm(app, "restore", [packed])
    app.pump(lambda: not app.pending_restore_queue)
    assert kept == [None]
