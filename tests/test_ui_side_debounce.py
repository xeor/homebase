from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from homebase.ui.app_events import AppEventsMixin
from homebase.ui.query import selection_events
from homebase.ui.side import panel


def _highlight(tab: str, *, main_tab: str = "selected", moved_s_ago: float = 60.0) -> list[str]:
    calls: list[str] = []
    path = Path("/base/b")
    app = SimpleNamespace(
        side_main_tab=main_tab,
        side_selected_tab=tab,
        _cursor_moved_at=time.monotonic() - moved_s_ago,
        view_mode="active",
        selected_path=Path("/base/a"),
        _readme_nav_allow_until=float("inf"),
        _suspend_project_row_highlight=False,
        _view_selected_path={},
        _restore_target_path={},
        _restore_pending={},
        _restore_apply_scroll={},
        _current_rows=lambda: [SimpleNamespace(path=path)],
        _bump_row_usage=lambda _path, _weight: None,
        _mark_state_dirty=lambda: None,
        _refresh_side=lambda: calls.append("now"),
        _refresh_side_soon=lambda: calls.append("soon"),
    )
    event = SimpleNamespace(
        data_table=SimpleNamespace(id="projects"), row_key=SimpleNamespace(value=str(path))
    )
    selection_events.on_data_table_row_highlighted(app, event)
    assert app.selected_path == path
    return calls


@pytest.mark.parametrize("tab", ["readme", "notes", "git", "files", "events"])
def test_cursor_move_defers_slow_side_tabs(tab: str) -> None:
    assert _highlight(tab) == ["soon"]


def test_cursor_move_updates_the_overview_at_once() -> None:
    assert _highlight("overview") == ["now"]


@pytest.mark.parametrize("main_tab", ["selected", "info", "settings"])
def test_side_panel_waits_while_the_cursor_keeps_moving(main_tab: str) -> None:
    assert _highlight("overview", main_tab=main_tab, moved_s_ago=0.0) == ["soon"]


def test_details_done_keeps_a_newer_selection() -> None:
    row = SimpleNamespace(path=Path("/base/a"), name="a")
    app = SimpleNamespace(
        fast_exit_requested=False,
        detail_worker_token=1,
        detail_worker_running=True,
        detail_worker_path=row.path,
        selected_path=Path("/base/b"),
        _upsert_row_local=lambda _row: None,
        _touch_rows_cache=lambda _rows: None,
        _refresh_table=lambda: None,
        _refresh_side=lambda: None,
    )
    panel.on_selected_details_done(
        app, token=1, path=row.path, refreshed=row, git_text="g", files_text="f",
        err_exc=None, err_tail="", log_success=False,
    )
    assert app.selected_path == Path("/base/b")
    assert app.side_detail_row == row.path


def _details_app(**extra: object) -> SimpleNamespace:
    refreshes: list[str] = []
    return SimpleNamespace(
        fast_exit_requested=False,
        detail_worker_token=1,
        detail_worker_running=False,
        detail_worker_path=None,
        side_main_tab="selected",
        side_selected_tab="git",
        side_detail_row=Path("/base/a"),
        side_git_text="git of a",
        side_files_text="files of a",
        refreshes=refreshes,
        _refresh_side=lambda: refreshes.append("side"),
        _selected_details_worker=lambda *_args: None,
        **extra,
    )


def test_details_of_another_project_are_not_shown_while_loading() -> None:
    row = SimpleNamespace(
        path=Path("/base/b"), archived=False, restore_target=None, archived_ts=0,
        size_bytes=0, size_refresh_count=0,
    )
    app = _details_app(_selected_row=lambda: row)
    panel.refresh_selected_details(app)
    assert (app.side_detail_row, app.side_git_text, app.side_files_text) == (row.path, "", "")

    app.detail_worker_running = False
    app.side_git_text = "git of b"
    panel.refresh_selected_details(app)
    assert app.side_git_text == "git of b"


def test_git_details_are_shown_before_the_file_list_is_ready() -> None:
    app = _details_app()
    panel.on_selected_git_text_ready(app, token=0, git_text="of an earlier project")
    assert (app.side_git_text, app.refreshes) == ("git of a", [])

    panel.on_selected_git_text_ready(app, token=1, git_text="new")
    assert (app.side_git_text, app.refreshes) == ("new", ["side"])

    app.side_selected_tab = "files"
    panel.on_selected_git_text_ready(app, token=1, git_text="newer")
    assert (app.side_git_text, app.refreshes) == ("newer", ["side"])


def test_highlight_after_the_table_is_gone_is_ignored(monkeypatch) -> None:
    handled: list[object] = []
    monkeypatch.setattr(
        selection_events, "on_data_table_row_highlighted", lambda _app, event: handled.append(event)
    )
    closing = SimpleNamespace(data_table=SimpleNamespace(is_attached=False))
    live = SimpleNamespace(data_table=SimpleNamespace(is_attached=True))
    AppEventsMixin().on_data_table_row_highlighted(closing)  # type: ignore[arg-type]  # test stub
    AppEventsMixin().on_data_table_row_highlighted(live)  # type: ignore[arg-type]  # test stub
    assert handled == [live]
