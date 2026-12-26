from __future__ import annotations

from pathlib import Path
from typing import Any

from ..metadata.api import append_base_events, base_event


class EventBuffer:
    """Events of one hook run. ``flush`` writes them on the calling thread, with
    one write per project."""

    def __init__(self, app: Any) -> None:
        self._app = app
        self._entries: dict[Path, list[dict[str, object]]] = {}

    def add(self, path: Path, kind: str, payload: dict[str, object]) -> None:
        self._entries.setdefault(path, []).append(base_event(kind, payload))

    def flush(self) -> None:
        entries, self._entries = self._entries, {}
        for path, items in entries.items():
            try:
                append_base_events(path, items)
            except OSError as exc:
                self._app.call_from_thread(
                    self._app._log, f"hook events not saved for {path.name}: {exc}", "warn"
                )
