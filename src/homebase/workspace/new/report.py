"""Messages for the user from the ``b new`` pipeline."""
from __future__ import annotations

import sys
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_COLLECTED: ContextVar[list[str] | None] = ContextVar("new_reports", default=None)


def report(message: str) -> None:
    """To stderr, or to ``collect_reports`` when the caller is inside one."""
    collected = _COLLECTED.get()
    if collected is None:
        print(message, file=sys.stderr)
    else:
        collected.append(message)


@contextmanager
def collect_reports() -> Iterator[list[str]]:
    """Collect messages of this thread only, unlike ``redirect_stderr``."""
    collected: list[str] = []
    token = _COLLECTED.set(collected)
    try:
        yield collected
    finally:
        _COLLECTED.reset(token)
