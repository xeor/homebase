from __future__ import annotations

from pathlib import Path

import pytest
from textual.app import App
from textual.widgets import Input, Static

from homebase.config.prefs import load_saved_filter_queries, save_filter_query
from homebase.ui.screens.filter_manage import FilterManageScreen, set_filter_manage_base_dir


@pytest.mark.parametrize(
    ("key", "typed", "message"),
    [("ctrl+s", "two", "saved @two"), ("ctrl+e", "#b", "updated @one"), ("ctrl+x", None, "deleted @one")],
)
async def test_the_result_of_a_change_stays_visible(
    tmp_path: Path, key: str, typed: str | None, message: str
) -> None:
    set_filter_manage_base_dir(tmp_path)
    save_filter_query(tmp_path, "#a", name="one")
    app: App[None] = App()
    async with app.run_test(size=(140, 45)) as pilot:
        screen = FilterManageScreen("", "#x", [])
        await app.push_screen(screen)
        await pilot.press("enter", key)  # enter: from the input to the list
        await pilot.pause()
        assert app.screen is not screen
        if typed is None:
            await pilot.press("y")
        else:
            app.screen.query_one(Input).value = typed
            await pilot.press("enter")
        await pilot.pause()
        assert app.screen is screen
        assert message in str(screen.query_one("#filter_mgmt_hint", Static).render())
    named, _saved = load_saved_filter_queries(tmp_path)
    assert named == {"ctrl+s": {"one": "#a", "two": "#x"}, "ctrl+e": {"one": "#b"}, "ctrl+x": {}}[key]
