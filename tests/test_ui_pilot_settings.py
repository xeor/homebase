"""Pilot tests for the settings side-tab (config-editor buttons + modal)."""

from __future__ import annotations

from zoneinfo import ZoneInfo

from textual.containers import Vertical
from textual.widgets import Button, DataTable, Static

from homebase.cache.api import cache_store_rows
from homebase.core.config_editor import ConfigEditorScreen
from homebase.ui.app import BApp
from homebase.ui.context import UIContext
from homebase.workspace.projects import project_row


def _ctx(tmp_path) -> UIContext:
    return UIContext(
        base_dir=tmp_path,
        archive_tz=ZoneInfo("UTC"),
        archive_tz_name="UTC",
        property_defs=[],
        wip_open_symbol_map={},
        named_filters={},
        saved_filter_queries=[],
        suffixes=[],
        file_view_exclude_patterns=[],
        custom_actions=[],
        favorites=[],
        actions={},
        open_mode_config={"profile": "terminal"},
        notes_config={},
        reconcile_config={
            "active": {"enabled": False, "interval_s": 11.0},
            "archive": {"enabled": False, "interval_s": 22.0},
        },
    )


async def test_settings_general_tab_shows_info_and_buttons(tmp_path) -> None:
    app = BApp(tmp_path, ctx=_ctx(tmp_path))
    async with app.run_test() as pilot:
        app.side_main_tab = "settings"
        app.side_settings_tab = "general"
        app._apply_side_tab_state_to_widgets()
        app._sync_side_tab_visibility()
        app._refresh_side()
        await pilot.pause()

        general = app.query_one("#side_settings_general", Vertical)
        table = app.query_one("#side_settings_table", DataTable)
        assert general.display is True
        assert table.display is False
        # both config buttons are inside the general panel
        app.query_one("#side_config_editor_open", Button)
        app.query_one("#side_config_file_open", Button)
        info = app.query_one("#side_settings_general_info", Static)
        assert "Global config" in str(info.render())


async def test_settings_table_tab_shows_table_hides_general(tmp_path) -> None:
    app = BApp(tmp_path, ctx=_ctx(tmp_path))
    async with app.run_test() as pilot:
        app.side_main_tab = "settings"
        app.side_settings_tab = "table"
        app._apply_side_tab_state_to_widgets()
        app._sync_side_tab_visibility()
        await pilot.pause()

        general = app.query_one("#side_settings_general", Vertical)
        table = app.query_one("#side_settings_table", DataTable)
        assert general.display is False
        assert table.display is True


async def test_settings_editor_button_pushes_config_editor_screen(tmp_path) -> None:
    app = BApp(tmp_path, ctx=_ctx(tmp_path))
    async with app.run_test() as pilot:
        app.side_main_tab = "settings"
        app.side_settings_tab = "general"
        app._sync_side_tab_visibility()
        await pilot.pause()

        app._open_config_editor_modal()
        await pilot.pause()

        assert isinstance(app.screen, ConfigEditorScreen)
        app.screen.dismiss(None)
        await pilot.pause()


async def test_unchanged_side_panel_is_not_laid_out_again(tmp_path, monkeypatch) -> None:
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / ".base.yaml").write_text("tags: []\n", encoding="utf-8")
    cache_store_rows(tmp_path, [project_row(tmp_path / "proj")], [])
    app = BApp(tmp_path, ctx=_ctx(tmp_path))
    async with app.run_test() as pilot:
        await pilot.pause()
        updates: list[str] = []
        real_update = Static.update

        def update(self, *args, **kwargs) -> None:
            updates.append(str(self.id))
            real_update(self, *args, **kwargs)

        monkeypatch.setattr(Static, "update", update)
        app.side_main_tab = "selected"
        for tab in ("overview", "events", "readme", "notes"):
            app.side_selected_tab = tab
            app._refresh_side()
            updates.clear()
            app._refresh_side()
            assert (tab, updates) == (tab, [])

        app.side_selected_tab = "readme"
        app._refresh_side()
        (tmp_path / "proj" / "README.md").write_text("# Hi\n", encoding="utf-8")
        app._refresh_side()
        assert app.query_one("#side_readme_edit", Button).display
        assert not app.query_one("#side_readme_create", Button).display
        assert app.side_tab_labels_shown["readme"] == ("README.md", True)


async def test_markdown_viewers_are_made_when_their_tab_is_opened(tmp_path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".base.yaml").write_text("tags: []\n", encoding="utf-8")
    (project / "README.md").write_text("# Hello\n", encoding="utf-8")
    cache_store_rows(tmp_path, [project_row(project)], [])
    app = BApp(tmp_path, ctx=_ctx(tmp_path))
    async with app.run_test() as pilot:
        app.side_main_tab = "selected"
        app.side_selected_tab = "overview"
        app._refresh_side()
        await pilot.pause()
        panel = app.query_one("#side_readme_panel", Vertical)
        assert not panel.query("#side_readme")

        app.side_selected_tab = "readme"
        app._sync_side_tab_visibility()
        app._refresh_side()
        app._refresh_side()
        await pilot.pause(0.2)
        viewer = panel.query_one("#side_readme")
        assert panel.children[0] is viewer
        assert viewer.document.source == "# Hello\n"
        assert not app.query_one("#side_notes_panel", Vertical).query("#side_notes")
