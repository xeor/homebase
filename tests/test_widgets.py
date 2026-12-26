from __future__ import annotations

import asyncio

import pytest
import textual.widgets._data_table as data_table_module
from rich.text import Text
from textual.app import App, ComposeResult
from textual.strip import Strip

from homebase.ui import widgets


def test_token_bounds_blank_value() -> None:
    assert widgets.token_bounds("") == (0, 0, "")


def test_token_bounds_all_whitespace() -> None:
    assert widgets.token_bounds("   ") == (3, 3, "")


def test_token_bounds_trims_trailing_whitespace() -> None:
    start, end, token = widgets.token_bounds("hello world  ")
    assert token == "world"
    assert "hello world  "[start:end] == "world"


def test_token_bounds_single_token() -> None:
    start, end, token = widgets.token_bounds("alpha")
    assert token == "alpha"
    assert (start, end) == (0, 5)


def test_token_bounds_returns_last_token_only() -> None:
    start, end, token = widgets.token_bounds("foo bar baz")
    assert token == "baz"
    assert "foo bar baz"[start:end] == "baz"


def test_token_filter_suggester_returns_first_candidate() -> None:
    suggester = widgets.TokenFilterSuggester(get_candidates=lambda _t: ["alpha"])
    out = asyncio.new_event_loop().run_until_complete(
        suggester.get_suggestion("foo al")
    )
    assert out == "foo alpha"


def test_token_filter_suggester_handles_no_candidates() -> None:
    suggester = widgets.TokenFilterSuggester(get_candidates=lambda _t: [])
    out = asyncio.new_event_loop().run_until_complete(suggester.get_suggestion("xyz"))
    assert out is None


def test_token_filter_suggester_ignores_trailing_whitespace() -> None:
    suggester = widgets.TokenFilterSuggester(get_candidates=lambda _t: ["alpha"])
    out = asyncio.new_event_loop().run_until_complete(suggester.get_suggestion("foo "))
    assert out is None


def test_token_filter_suggester_handles_none_input() -> None:
    suggester = widgets.TokenFilterSuggester(get_candidates=lambda _t: ["x"])
    out = asyncio.new_event_loop().run_until_complete(suggester.get_suggestion(None))
    assert out is None


def test_safe_data_table_validate_fixed_rows_clamps() -> None:
    class FakeTable:
        row_count = 3

        validate_fixed_rows = widgets.SafeDataTable.validate_fixed_rows

    t = FakeTable()
    assert t.validate_fixed_rows(10) == 3
    assert t.validate_fixed_rows(-5) == 0
    assert t.validate_fixed_rows("bad") == 0
    assert t.validate_fixed_rows(None) == 0


def test_safe_data_table_get_row_height_returns_zero_for_none() -> None:
    class FakeTable:
        get_row_height = widgets.SafeDataTable.get_row_height

        def _super_get_row_height(self, key):  # pragma: no cover - helper
            raise KeyError(key)

    t = FakeTable()
    # None short circuits before the super() call
    assert t.get_row_height(None) == 0


# ---- Table ready ---------------------------------------------------


class _TableApp(App[None]):
    def __init__(self) -> None:
        super().__init__()
        self.ready_widths: list[int] = []

    def compose(self) -> ComposeResult:
        yield widgets.SafeDataTable(id="projects")

    def on_safe_data_table_ready(self, event: widgets.SafeDataTable.Ready) -> None:
        self.ready_widths.append(event.table.size.width)


async def test_safe_data_table_tells_once_when_it_has_a_width() -> None:
    app = _TableApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert app.ready_widths == [80]
        await pilot.resize_terminal(100, 30)
        await pilot.pause()
        assert app.ready_widths == [80]


@pytest.mark.parametrize("auto_width", [False, True])
async def test_only_columns_sized_by_content_are_measured(
    monkeypatch: pytest.MonkeyPatch, auto_width: bool
) -> None:
    measured: list[object] = []
    real_measure = data_table_module.measure

    def measure(console, renderable, default):
        measured.append(renderable)
        return real_measure(console, renderable, default)

    monkeypatch.setattr(data_table_module, "measure", measure)
    app = _TableApp()
    async with app.run_test(size=(80, 24)) as pilot:
        table = app.query_one(widgets.SafeDataTable)
        table.add_column("A", width=5)
        table.add_column("B", width=None if auto_width else 7)
        measured.clear()
        for i in range(30):
            table.add_row("a", "b" * 20, key=str(i))
        await pilot.pause()
        assert bool(measured) is auto_width
        assert table.virtual_size.height == 31
        assert table.ordered_columns[1].get_render_width(table) == (22 if auto_width else 9)


@pytest.mark.parametrize("fixed_rows", [0, 2])
async def test_replaced_cells_look_like_a_fully_rebuilt_table(fixed_rows: int) -> None:
    app = _TableApp()
    async with app.run_test(size=(40, 12)) as pilot:
        table = app.query_one(widgets.SafeDataTable)
        table.zebra_stripes = True
        table.cursor_type = "row"
        table.add_column("A", width=8)
        table.add_column("B", width=8)
        for i in range(40):
            table.add_row(f"a{i}", Text(f"b{i}"), key=str(i))
        table.fixed_rows = fixed_rows
        table.move_cursor(row=20)
        await pilot.pause()
        height = table.size.height

        def shown() -> list[Strip]:
            return [table.render_line(y) for y in range(height)]

        before = shown()
        cursor_line = next(y for y, strip in enumerate(before) if "a20" in strip.text)
        table.replace_cells(
            [(20, 1, Text("cursor", style="red")), (19, 0, "above"), (0, 0, "first"), (39, 0, "z")]
        )
        patched = shown()
        assert "cursor" in patched[cursor_line].text
        assert "above" in patched[cursor_line - 1].text
        assert ("first" in patched[1].text) is bool(fixed_rows)
        await pilot.pause()

        table._clear_caches()
        assert patched == shown()
