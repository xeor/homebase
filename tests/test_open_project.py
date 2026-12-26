from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from homebase.core.models import PaneRef
from homebase.herdr.client import HerdrError
from homebase.ui.actions import open_project
from homebase.ui.actions.open_project import OpenOutcome


class FakeApp:
    def __init__(self) -> None:
        self.opening_project = ""
        self.opening_done = threading.Event()
        self.opening_done.set()
        self.fast_exit_requested = False
        self.logs: list[tuple[str, str]] = []
        self.statuses: list[tuple[str, str]] = []
        self.offered: list[PaneRef] = []
        self.delivered = threading.Event()

    def call_from_thread(self, fn: Any, *args: Any) -> None:
        fn(*args)
        self.delivered.set()

    def _log(self, text: str, level: str = "info") -> None:
        self.logs.append((text, level))

    def _set_runtime_status(self, text: str, level: str = "info", ttl_s: float = 0) -> None:
        self.statuses.append((text, level))

    def _refresh_side(self) -> None:
        pass

    def _offer_panes(self, _row: Any, panes: list[PaneRef]) -> None:
        self.offered = panes


ROW: Any = SimpleNamespace(name="proj")


def _pane(tmp_path: Path) -> PaneRef:
    return PaneRef(
        pane_id="%2", target="s:1.2", window_name="w", command="fish", cwd=tmp_path, active=True
    )


def test_opening_runs_beside_the_ui_and_one_at_a_time() -> None:
    app = FakeApp()
    go = threading.Event()

    def work() -> OpenOutcome:
        go.wait(5)
        return OpenOutcome("opened")

    open_project.start_open(app, ROW, "tmux", work)
    assert app.opening_project == "proj"
    assert app.statuses == [("opening proj ...", "info")]

    open_project.start_open(app, ROW, "tmux", lambda: pytest.fail("opened twice"))
    assert app.logs == [("still opening proj", "warn")]

    go.set()
    assert app.delivered.wait(5)
    assert app.opening_project == ""
    assert app.logs[-1] == ("opened", "info")


@pytest.mark.parametrize(
    "error", [HerdrError("no socket"), subprocess.CalledProcessError(1, ["tmux"])]
)
def test_a_failed_open_is_shown_and_a_new_one_can_start(error: Exception) -> None:
    app = FakeApp()

    def work() -> OpenOutcome:
        raise error

    open_project.start_open(app, ROW, "herdr", work)
    assert app.delivered.wait(5)
    assert app.logs == [(f"herdr open failed: {error}", "error")]
    assert app.statuses[-1] == ("herdr open failed", "error")
    assert app.opening_project == ""


def test_quitting_waits_for_a_running_load() -> None:
    app = FakeApp()
    finished: list[bool] = []
    started = threading.Event()

    def work() -> OpenOutcome:
        started.wait(5)
        finished.append(True)
        return OpenOutcome("opened")

    open_project.start_open(app, ROW, "tmux", work)
    app.fast_exit_requested = True
    started.set()
    open_project.finish_opening(app)
    assert finished == [True]
    assert not app.delivered.is_set()


def test_open_in_tmux_goes_to_a_loaded_pane_or_opens_a_tab(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pane = _pane(tmp_path)
    found = [pane]
    monkeypatch.setattr(open_project, "tmux_find_panes_for_cwd", lambda _path: found)
    monkeypatch.setattr(
        open_project, "tmux_open_new_tab_with_load_status", lambda _path: (0, "Loaded workspace: x")
    )
    monkeypatch.setattr(open_project, "tmux_open_new_tab", lambda _path: 1)
    spec: dict[str, object] = {"goto_loaded": True, "run_load": True}

    assert open_project.open_in_tmux(tmp_path, spec).panes == [pane]
    found = []
    assert open_project.open_in_tmux(tmp_path, spec) == OpenOutcome(
        "opened in tmux: new tab + load", status="Loaded workspace: x"
    )
    assert open_project.open_in_tmux(tmp_path, {}) == OpenOutcome("tmux open failed", "error")


def test_open_in_herdr_warns_when_the_layout_was_not_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(open_project.herdr_panes, "goto_candidates", lambda _path: [])
    monkeypatch.setattr(
        open_project.herdr_panes, "open_new", lambda _path, kind: opened.append(kind)
    )
    monkeypatch.setattr(
        open_project, "open_workspace_with_layout", lambda _path, _base: "layout not loaded: x"
    )
    spec: dict[str, object] = {"goto_loaded": True, "herdr_new": "workspace"}

    assert open_project.open_in_herdr(tmp_path, tmp_path, spec).log == "opened in herdr: new workspace"
    assert opened == ["workspace"]
    assert open_project.open_in_herdr(tmp_path, tmp_path, {"run_load": True}).level == "warn"
