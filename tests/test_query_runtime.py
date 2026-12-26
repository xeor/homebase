from __future__ import annotations

from typing import Any

from homebase.core.constants import UI_QUERY_DEBOUNCE_S
from homebase.ui.query import runtime


class _Timer:
    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


class _App:
    def __init__(self) -> None:
        self.query_apply_pending = False
        self._query_apply_timer: Any = None
        self.timers: list[tuple[_Timer, float]] = []
        self.calls: list[str] = []

    def set_timer(self, delay: float, _callback: Any) -> _Timer:
        timer = _Timer()
        self.timers.append((timer, delay))
        return timer

    def _apply_queued_query(self) -> None:
        runtime.apply_queued_query(self)

    def _refresh_search_display(self) -> None:
        self.calls.append("search")

    def _refresh_table(self) -> None:
        self.calls.append("table")

    def _refresh_side(self) -> None:
        self.calls.append("side")


def test_typing_restarts_the_timer_and_applies_once() -> None:
    app = _App()
    runtime.queue_query_apply(app)
    runtime.queue_query_apply(app)
    assert [timer.stopped for timer, _delay in app.timers] == [True, False]
    assert app.timers[-1][1] == UI_QUERY_DEBOUNCE_S
    assert app.calls == ["search", "search"]  # the rows wait for the timer

    app._apply_queued_query()
    app._apply_queued_query()
    assert app.calls == ["search", "search", "table", "side"]
    assert app.query_apply_pending is False
