from __future__ import annotations

import time
import webbrowser
from typing import Callable, Iterable

from markdown_it.token import Token
from textual import work
from textual.app import ComposeResult
from textual.coordinate import Coordinate
from textual.message import Message
from textual.suggester import Suggester
from textual.widgets import DataTable, Markdown, MarkdownViewer, Static
from textual.widgets.data_table import RowKey
from textual.widgets.markdown import MarkdownBlock, MarkdownTableOfContents

from ..core.constants import MARKDOWN_FIRST_LINES


class SafeDataTable(DataTable):
    """DataTable that tolerates a stale ``fixed_rows`` count.

    Textual's ``DataTable.render_line`` builds ``fixed_row_keys`` as
    ``[self._row_locations.get_key(i) for i in range(self.fixed_rows)]``
    and then calls ``self.get_row_height(row_key)`` on each. When
    ``fixed_rows`` exceeds the current row count, ``get_key`` returns
    ``None`` for the out-of-range indices, and ``get_row_height(None)``
    crashes with ``KeyError(None)``. Every terminal resize triggers
    ``render_line``, so the crash surfaces as an apparent
    "resize-crashes-the-app" bug.

    Belt and suspenders: validate ``fixed_rows`` on assignment so it
    can never exceed ``row_count``, AND short-circuit
    ``get_row_height`` for missing keys so a single transiently stale
    render is survivable.

    ``Ready`` is sent once, when the first layout has given the table a width:
    column widths cannot be computed before that.
    """

    class Ready(Message):
        def __init__(self, table: SafeDataTable) -> None:
            super().__init__()
            self.table = table

        @property
        def control(self) -> SafeDataTable:
            return self.table

    is_laid_out = False

    def on_resize(self) -> None:
        if not self.is_laid_out and self.size.width > 0:
            self.is_laid_out = True
            self.post_message(self.Ready(self))

    def validate_fixed_rows(self, value: int) -> int:  # noqa: D401 — Textual hook
        try:
            count = int(value or 0)
        except (TypeError, ValueError):
            count = 0
        return max(0, min(count, self.row_count))

    def get_row_height(self, row_key):
        if row_key is None:
            return 0
        try:
            return super().get_row_height(row_key)
        except KeyError:
            return 0

    def _forget_rendered(self, rows: dict[RowKey, int]) -> None:
        for index in rows.values():
            self._row_renderable_cache.discard((self._update_count, index))
        for cell_key in [key for key in self._cell_render_cache.keys() if key[0] in rows]:
            self._cell_render_cache.discard(cell_key)
        for line_key in [key for key in self._row_render_cache.keys() if key[0] in rows]:
            self._row_render_cache.discard(line_key)
        self._line_cache.clear()

    def replace_cells(self, cells: list[tuple[int, int, object]]) -> None:
        """Show new values as ``(row, column, value)``. Unlike ``update_cell_at``
        this keeps what is already rendered of every other row."""
        changed: dict[RowKey, int] = {}
        for row_index, column_index, value in cells:
            row_key, column_key = self.coordinate_to_cell_key(
                Coordinate(row_index, column_index)
            )
            self._data[row_key][column_key] = value
            changed[row_key] = row_index
        if not changed:
            return
        self._forget_rendered(changed)
        if min(changed.values()) < self.fixed_rows:
            # Pinned rows do not scroll, which ``refresh_row`` does not know.
            self.refresh()
            return
        for index in changed.values():
            self.refresh_row(index)

    def _update_dimensions(self, new_rows: Iterable[RowKey]) -> None:
        # Measuring every new cell only matters when something is sized from it.
        added = [self.rows[key] for key in new_rows if key in self.rows]
        if any(column.auto_width for column in self.columns.values()) or any(
            row.auto_height or row.label is not None for row in added
        ):
            super()._update_dimensions(row.key for row in added)
        else:
            super()._update_dimensions(())


def show_text(widget: Static, text: str) -> None:
    """``widget.update(text)`` without the new layout when it already shows it."""
    if widget.content != text:
        widget.update(text)


def token_bounds(value: str) -> tuple[int, int, str]:
    if not value:
        return 0, 0, ""
    end = len(value)
    i = end - 1
    while i >= 0 and value[i].isspace():
        i -= 1
    if i < 0:
        return end, end, ""
    end = i + 1
    start = i
    while start >= 0 and not value[start].isspace():
        start -= 1
    start += 1
    return start, end, value[start:end]


class TokenFilterSuggester(Suggester):
    def __init__(self, get_candidates: Callable[[str], list[str]]) -> None:
        super().__init__(use_cache=False, case_sensitive=False)
        self.get_candidates = get_candidates

    async def get_suggestion(self, value: str) -> str | None:
        if not value:
            return None
        start, end, token = token_bounds(value)
        if end != len(value):
            return None
        candidates = self.get_candidates(token)
        if not candidates:
            return None
        cand = candidates[0]
        return value[:start] + cand + value[end:]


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
    _last_link_href = ""
    _last_link_ts = 0.0

    def compose(self) -> ComposeResult:
        document = PartialMarkdown(open_links=self._open_links)
        document.can_focus = True
        yield document
        yield MarkdownTableOfContents(document)

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        self._fill()

    def on_resize(self) -> None:
        self._fill()

    def on_markdown_table_of_contents_updated(self) -> None:
        """Sent when a new text has been mounted."""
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
