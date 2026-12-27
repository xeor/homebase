from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import Input

from homebase.config.hooks import load_hook_specs
from homebase.ui import new_project_app
from homebase.ui.context import build_ui_context
from homebase.ui.new_project_app import NewProjectApp
from homebase.ui.screens.basic import ConfirmScreen
from homebase.ui.screens.new_project import NewProjectScreen


async def _until_exit(pilot: Any) -> None:
    for _ in range(500):
        if pilot.app.return_value is not None:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the app did not exit")


@pytest.mark.asyncio
async def test_starts_on_the_popup_and_cancel_quits(tmp_path: Path) -> None:
    app = NewProjectApp(tmp_path)
    async with app.run_test() as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, NewProjectScreen)
        assert screen.allow_stay_in_b is False
        screen.dismiss(None)
        await pilot.pause()
    assert app.return_value == ("quit", None, [])
    assert app.messages == [("warn", "new project cancelled")]


@pytest.mark.asyncio
async def test_submit_creates_and_returns_open(tmp_path: Path) -> None:
    app = NewProjectApp(tmp_path)
    async with app.run_test() as pilot:
        await pilot.pause()
        app.screen.dismiss(
            {
                "input": "fresh",
                "source": "empty",
                "tags": [],
                "template": "",
                "after_create": "open",
            }
        )
        await _until_exit(pilot)
    action, path, _post = app.return_value or ("", None, [])
    assert action == "open"
    assert path is not None and path.name == "fresh" and path.is_dir()
    assert app.last_new_summary


@pytest.mark.asyncio
async def test_typing_and_enter_creates_without_navigation(tmp_path: Path) -> None:
    """The URL/path field is focused on open, so the popup is usable by
    typing a name and pressing enter."""
    app = NewProjectApp(tmp_path)
    async with app.run_test() as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, NewProjectScreen)
        assert screen.focused is screen.query_one("#new_input", Input)
        await pilot.press(*"a b", "enter")
        await _until_exit(pilot)
    action, path, _post = app.return_value or ("", None, [])
    assert action == "open"
    # space reaches the Input instead of toggling an option.
    assert path is not None and path.name == "a b" and path.is_dir()


def test_runtime_error_is_kept_for_printing(tmp_path: Path) -> None:
    app = NewProjectApp(tmp_path)
    app._show_runtime_error("new project", ValueError("bad source"))
    assert app.runtime_errors == ["new project: ValueError: bad source"]
    app._busy_start("creating project")
    assert app._busy_depth == 1
    app._busy_stop()
    app._busy_stop()
    assert app._busy_depth == 0


def test_run_prints_errors_after_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_run(self: NewProjectApp) -> None:
        self.runtime_errors.append("new project config: boom")
        self.last_new_error = "plan failed"

    monkeypatch.setattr(NewProjectApp, "run", fake_run)
    result = new_project_app.run_new_project_ui(tmp_path, tmp_path)
    assert result == ("quit", None, [])
    err = capsys.readouterr().err
    assert "new project config: boom" in err
    assert "b new failed:\nplan failed" in err


@pytest.mark.parametrize(("key", "created"), [("y", True), ("n", False)])
async def test_pre_hook_can_ask_before_the_project_is_created(
    tmp_path: Path, key: str, created: bool
) -> None:
    hook = tmp_path / ".homebase" / "hooks" / "pre" / "new_project" / "ask_first.py"
    hook.parent.mkdir(parents=True)
    hook.write_text(
        "from homebase.core.models import PreResult\n"
        "def run(ctx):\n"
        "    if ctx.ask(prompt='sure?', kind='yes_no') != 'yes':\n"
        "        return PreResult(decision='cancel', reason='no')\n",
        encoding="utf-8",
    )
    (tmp_path / ".homebase" / "config.yaml").write_text(
        "hooks_pre:\n  new_project:\n    - name: ask_first\n", encoding="utf-8"
    )
    ctx = replace(build_ui_context(tmp_path), hook_specs=load_hook_specs(tmp_path))
    app = NewProjectApp(tmp_path, ctx=ctx)
    async with app.run_test() as pilot:
        await pilot.pause()
        app.screen.dismiss(
            {"input": "fresh", "source": "empty", "tags": [], "template": "", "after_create": "open"}
        )
        for _ in range(500):
            if isinstance(app.screen, ConfirmScreen):
                break
            await asyncio.sleep(0.01)
        assert isinstance(app.screen, ConfirmScreen)
        assert not (tmp_path / "fresh").exists()
        await pilot.press(key)
        await _until_exit(pilot)
    assert (tmp_path / "fresh").is_dir() is created
    assert app.runtime_errors == []
