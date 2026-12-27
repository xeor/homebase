"""Tests that run the whole TUI on a small workspace."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from textual.widgets import Button

from homebase.ui.app import BApp


async def _until(condition: Callable[[], bool]) -> None:
    for _ in range(1000):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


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
