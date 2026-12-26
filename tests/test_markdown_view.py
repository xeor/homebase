from __future__ import annotations

from typing import Any, Callable

from markdown_it import MarkdownIt
from textual.app import App, ComposeResult
from textual.widgets import Markdown
from textual.widgets.markdown import MarkdownBlock

from homebase.ui import markdown_view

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
        yield markdown_view.ReadmeMarkdownViewer("", id="partial")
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
        viewer = app.query_one(markdown_view.ReadmeMarkdownViewer)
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
        viewer = app.query_one(markdown_view.ReadmeMarkdownViewer)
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
        viewer = app.query_one(markdown_view.ReadmeMarkdownViewer)
        await viewer.document.update(_LONG)
        await _wait_until(pilot, lambda: viewer.max_scroll_y >= viewer.size.height)


def test_split_markdown_tokens_never_cuts_a_block() -> None:
    tokens = MarkdownIt("gfm-like").parse("- a\n- b\n- c\n- d\n\nend\n")
    head, rest = markdown_view.split_markdown_tokens(tokens, 2)
    assert [t.type for t in rest] == ["paragraph_open", "inline", "paragraph_close"]
    assert head + rest == tokens
    assert markdown_view.split_markdown_tokens(tokens, 99) == (tokens, [])


async def test_the_last_text_wins_also_before_the_viewer_is_mounted() -> None:
    app = _MarkdownApp()
    async with app.run_test(size=(80, 24)) as pilot:
        viewer = markdown_view.ReadmeMarkdownViewer("# One")
        app.mount(viewer)
        viewer.show("# Two")
        await _wait_until(
            pilot, lambda: viewer.is_mounted and len(_blocks(viewer.document)) == 1
        )
        await pilot.pause(0.1)
        assert [content for _name, content, _range in _blocks(viewer.document)] == ["Two"]
        viewer.show("# Three")
        await pilot.pause(0.1)
        assert [content for _name, content, _range in _blocks(viewer.document)] == ["Three"]
