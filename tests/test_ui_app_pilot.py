"""Tests that run the whole TUI on a small workspace."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from textual.screen import Screen
from textual.widgets import Button

from homebase.ui.app import BApp
from homebase.ui.screens.basic import ConfirmScreen
from homebase.ui.screens.choices import SingleChoiceScreen


async def _until(condition: Callable[[], bool]) -> None:
    for _ in range(1000):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


async def _shown(app: BApp, kind: type[Screen]) -> Screen:
    """The dialog on top, once it is drawn and can be answered."""
    await _until(
        lambda: isinstance(app.screen, kind)
        and any(widget.size.height for widget in app.screen.query("*"))
    )
    assert isinstance(app.screen, kind)
    return app.screen


@asynccontextmanager
async def _running(base: Path, *projects: str) -> AsyncIterator[BApp]:
    for name in projects:
        (base / name).mkdir()
    app = BApp(base)
    async with app.run_test(size=(140, 45)):
        await _until(lambda: len(app.active_rows) == len(projects) and app.selected_path is not None)
        yield app


@pytest.fixture(autouse=True)
def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    monkeypatch.setenv("BASE_DIR", str(tmp_path))


async def test_edit_readme_button_is_on_the_readme_tab(tmp_path: Path) -> None:
    async with _running(tmp_path, "foo") as app:
        (tmp_path / "foo" / "README.md").write_text("# foo\n", encoding="utf-8")
        button = app.query_one("#side_readme_edit", Button)
        app._jump_to_side_tab("selected", child_key="readme")
        await _until(lambda: button.is_on_screen and button.size.height > 0)
        app._jump_to_side_tab("selected", child_key="notes")
        await _until(lambda: not button.is_on_screen)


async def test_open_from_the_picker_opens_whatever_the_hotbar_has_selected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _running(tmp_path, "foo") as app:
        opened: list[Path] = []
        monkeypatch.setattr(
            app, "_open_selected_in_tmux_mode", lambda row: opened.append(row.path) or True
        )
        app.custom_hotkeys = [
            {"id": "a", "target": "delete", "favorite": True},
            {"id": "b", "target": "open_selected", "favorite": True},
        ]
        app.query_one("#projects").focus()
        await _until(app._table_is_active_focus)
        assert app._selected_hotbar_slot_target() == "delete"
        app._on_pick_actions("open_selected")
        assert opened == [tmp_path / "foo"]
        assert len(app.screen_stack) == 1


def _worktree(base: Path, name: str, of: str) -> None:
    (base / name).mkdir()
    (base / name / ".base.yaml").write_text(
        f"worktree:\n  of: {of}\n  branch: {name}\n", encoding="utf-8"
    )


async def test_archive_together_takes_every_selected_project(tmp_path: Path) -> None:
    async with _running(tmp_path, "a", "b", "plain") as app:
        _worktree(tmp_path, "a-x", of="a")
        _worktree(tmp_path, "b-y", of="b")
        app.multi_selected = {tmp_path / "a", tmp_path / "b", tmp_path / "plain"}
        app._on_pick_actions("archive")
        picker = await _shown(app, SingleChoiceScreen)
        assert "a, b: 2 active worktree(s) — a-x, b-y" in picker.title
        picker.dismiss("archive_together")
        confirm = await _shown(app, ConfirmScreen)
        left = sorted(p.name for p in tmp_path.iterdir() if p.name[0] not in "._")
        assert left == ["plain"]
        confirm.dismiss(True)
        await _until(lambda: not (tmp_path / "plain").exists())
        await _until(lambda: not app.action_worker_running)


async def test_deworktree_first_covers_every_selected_project(tmp_path: Path, monkeypatch) -> None:
    async with _running(tmp_path, "a", "b") as app:
        _worktree(tmp_path, "a-x", of="a")
        _worktree(tmp_path, "b-y", of="b")
        app.multi_selected = {tmp_path / "a", tmp_path / "b"}
        calls: list[tuple[str, list[str]]] = []
        monkeypatch.setattr(
            app,
            "_run_family_deworktree_then",
            lambda verb, worktrees, _paths: calls.append((verb, [p.name for p in worktrees])),
        )
        for verb in ("archive", "delete"):
            app._on_pick_actions(verb)
            (await _shown(app, SingleChoiceScreen)).dismiss("deworktree_first")
            await _until(lambda: calls and calls[-1] == (verb, ["a-x", "b-y"]))
