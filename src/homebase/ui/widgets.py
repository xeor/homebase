from __future__ import annotations

from typing import Callable, Iterable

from textual.coordinate import Coordinate
from textual.message import Message
from textual.suggester import Suggester
from textual.widgets import DataTable, Static
from textual.widgets.data_table import RowKey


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
