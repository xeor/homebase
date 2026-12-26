from __future__ import annotations

import asyncio
from typing import Any, Callable

import pytest
import textual.widgets._data_table as data_table_module
from markdown_it import MarkdownIt
from rich.text import Text
from textual.app import App, ComposeResult
from textual.strip import Strip
from textual.widgets import Markdown
from textual.widgets.markdown import MarkdownBlock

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


# ---- Long Markdown documents ---------------------------------------

_SECTION = (
    "# Head {i}\n\nSee [ref] and `code`\n\n- a\n- b\n  - c\n\n"
    "```\nprint({i})\n\n# not a heading\n```\n\n| a | b |\n|---|---|\n| 1 | {i} |\n\n> quote\n\n"
)
_LONG = "".join(_SECTION.format(i=i) for i in range(30)) + "[ref]: http://localhost/x\n"


def _blocks(document: Markdown) -> list[tuple[str, str, tuple[int, int]]]:
    return [
        (type(block).__name__, str(getattr(block, "_content", "")), block.source_range)
        for block in document.children
        if isinstance(block, MarkdownBlock)
    ]


class _MarkdownApp(App[None]):
    def compose(self) -> ComposeResult:
        yield widgets.ReadmeMarkdownViewer("", show_table_of_contents=False, id="partial")
        yield Markdown("", id="whole")


async def _wait_until(pilot: Any, condition: Callable[[], bool]) -> None:
    for _ in range(200):
        await pilot.pause(0.01)
        if condition():
            return
    raise AssertionError("condition not met")


async def test_long_markdown_is_shown_in_parts_and_ends_up_complete() -> None:
    app = _MarkdownApp()
    async with app.run_test(size=(80, 24)) as pilot:
        whole = app.query_one("#whole", Markdown)
        await whole.update(_LONG)
        viewer = app.query_one(widgets.ReadmeMarkdownViewer)
        await viewer.document.update(_LONG)
        await pilot.pause()
        first = _blocks(viewer.document)
        assert first == _blocks(whole)[: len(first)]
        assert len(first) < len(_blocks(whole)) / 2
        assert viewer.document.source == _LONG

        viewer.scroll_end(animate=False)
        await _wait_until(pilot, lambda: len(_blocks(viewer.document)) > len(first))
        viewer.action_scroll_end()
        await _wait_until(
            pilot, lambda: len(_blocks(viewer.document)) == len(_blocks(whole))
        )
        assert _blocks(viewer.document) == _blocks(whole)
        await _wait_until(pilot, lambda: viewer.scroll_y == viewer.max_scroll_y > 0)


async def test_new_text_replaces_a_document_that_is_still_being_loaded() -> None:
    app = _MarkdownApp()
    async with app.run_test(size=(80, 24)) as pilot:
        viewer = app.query_one(widgets.ReadmeMarkdownViewer)
        await viewer.document.update(_LONG)
        viewer.action_scroll_end()
        viewer.document.update("# Only this")
        await _wait_until(pilot, lambda: len(_blocks(viewer.document)) == 1)
        await pilot.pause(0.1)
        assert [content for _name, content, _range in _blocks(viewer.document)] == ["Only this"]


async def test_first_part_fills_a_screen_taller_than_it() -> None:
    app = _MarkdownApp()
    async with app.run_test(size=(80, 200)) as pilot:
        app.query_one("#whole").display = False
        viewer = app.query_one(widgets.ReadmeMarkdownViewer)
        await viewer.document.update(_LONG)
        await _wait_until(pilot, lambda: viewer.max_scroll_y >= viewer.size.height)


def test_split_markdown_tokens_never_cuts_a_block() -> None:
    tokens = MarkdownIt("gfm-like").parse("- a\n- b\n- c\n- d\n\nend\n")
    head, rest = widgets.split_markdown_tokens(tokens, 2)
    assert [t.type for t in rest] == ["paragraph_open", "inline", "paragraph_close"]
    assert head + rest == tokens
    assert widgets.split_markdown_tokens(tokens, 99) == (tokens, [])
