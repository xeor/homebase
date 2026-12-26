from __future__ import annotations

import time
import webbrowser
from typing import Iterable

from markdown_it.token import Token
from textual import work
from textual.app import ComposeResult
from textual.widgets import Markdown, MarkdownViewer
from textual.widgets.markdown import MarkdownBlock

from ..core.constants import MARKDOWN_FIRST_LINES


def split_markdown_tokens(
    tokens: list[Token], max_line: int
) -> tuple[list[Token], list[Token]]:
    """Split before the first top-level block that starts at ``max_line`` or
    later, so a list, table or code block is never cut."""
    for index, token in enumerate(tokens):
        if index and token.level == 0 and token.nesting >= 0 and token.map is not None:
            if token.map[0] >= max_line:
                return tokens[:index], tokens[index:]
    return tokens, []


class PartialMarkdown(Markdown):
    """Shows the start of a long document. The whole text is parsed once (cheap),
    but its widgets are only made when ``show_more`` asks for them."""

    _rest: list[Token]
    _shown_lines = 0

    def __init__(self, open_links: bool = True) -> None:
        super().__init__(open_links=open_links)
        self._rest = []

    def _take(self, tokens: list[Token], max_line: int) -> list[MarkdownBlock]:
        shown, self._rest = split_markdown_tokens(tokens, max_line)
        self._shown_lines = max_line
        return list(super()._parse_markdown(shown))

    def _parse_markdown(self, tokens: Iterable[Token]) -> Iterable[MarkdownBlock]:
        viewer = self.parent
        scrolled = viewer is not None and getattr(viewer, "scroll_y", 0) > 0
        # A text that changed while the user is far down in it stays that long.
        lines = max(MARKDOWN_FIRST_LINES, self._shown_lines if scrolled else 0)
        return self._take(list(tokens), lines)

    @property
    def has_more(self) -> bool:
        return bool(self._rest)

    async def show_more(self) -> None:
        """Mount as much again as is shown. Each mount lays out the whole
        document, so few large steps are cheaper than many small ones."""
        async with self.lock:
            if self._rest:
                await self.mount_all(self._take(self._rest, self._shown_lines * 2))


class ReadmeMarkdownViewer(MarkdownViewer):
    """Markdown without a table of contents."""

    _last_link_href = ""
    _last_link_ts = 0.0

    def __init__(self, markdown: str = "", *, id: str | None = None) -> None:
        super().__init__(markdown, show_table_of_contents=False, open_links=False, id=id)

    def compose(self) -> ComposeResult:
        document = PartialMarkdown(open_links=self._open_links)
        document.can_focus = True
        yield document

    def show(self, text: str) -> None:
        self._markdown = text
        if self.is_mounted:
            self.document.update(text)
        else:
            self.call_later(lambda: self.document.update(self._markdown or ""))

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        self._fill()

    def on_resize(self) -> None:
        self._fill()

    def on_markdown_table_of_contents_updated(
        self, message: Markdown.TableOfContentsUpdated
    ) -> None:
        """Sent when a new text has been mounted. There is no table of contents
        here for Textual's own handler to fill."""
        message.prevent_default()
        message.stop()
        self.call_after_refresh(self._fill)

    def _fill(self) -> None:
        """Keep one screen of text ready below the visible part."""
        if not self.is_mounted or self.size.height == 0:
            return
        document = self.query_one(PartialMarkdown)
        if document.has_more and self.scroll_y + self.size.height >= self.max_scroll_y:
            self._load_more(document)

    @work(group="markdown", exclusive=True)
    async def _load_more(self, document: PartialMarkdown) -> None:
        await document.show_more()
        self.call_after_refresh(self._fill)

    def action_scroll_end(self) -> None:
        self._load_all_and_scroll_end(self.query_one(PartialMarkdown))

    @work(group="markdown", exclusive=True)
    async def _load_all_and_scroll_end(self, document: PartialMarkdown) -> None:
        while document.has_more:
            await document.show_more()
        self.call_after_refresh(self.scroll_end, animate=False)

    async def go(self, location) -> None:
        href = str(location or "").strip()
        if not href:
            return

        now = time.time()
        if href == self._last_link_href and (now - float(self._last_link_ts)) < 0.75:
            return
        self._last_link_href = href
        self._last_link_ts = now

        app = getattr(self, "app", None)
        handler = getattr(app, "_handle_side_markdown_link", None)
        if callable(handler):
            try:
                handler(href)
            except (OSError, ValueError, RuntimeError, webbrowser.Error) as exc:
                show_error = getattr(app, "_show_runtime_error", None)
                if callable(show_error):
                    show_error(f"open markdown link ({href})", exc)
