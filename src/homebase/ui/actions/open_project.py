from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...commands.herdr_layout import open_workspace_with_layout
from ...core.constants import UI_OPEN_WAIT_ON_EXIT_S
from ...core.models import PaneRef, ProjectRow
from ...herdr import panes as herdr_panes
from ...herdr.client import HerdrError
from ...tmux.flow import (
    tmux_find_panes_for_cwd,
    tmux_open_new_tab,
    tmux_open_new_tab_with_load_status,
)


@dataclass(frozen=True)
class OpenOutcome:
    """What opening led to. With ``panes`` nothing was opened: go to one of them."""

    log: str = ""
    level: str = "info"
    status: str = ""
    panes: list[PaneRef] = field(default_factory=list)


def open_in_tmux(path: Path, spec: dict[str, object]) -> OpenOutcome:
    if bool(spec.get("goto_loaded", False)):
        panes = tmux_find_panes_for_cwd(path)
        if panes:
            return OpenOutcome(panes=panes)
    load_status: str | None = None
    text = "opened in tmux: new tab"
    if bool(spec.get("run_load", False)):
        rc, load_status = tmux_open_new_tab_with_load_status(path)
        text += " + load"
    else:
        rc = tmux_open_new_tab(path)
    if rc != 0:
        return OpenOutcome("tmux open failed", "error")
    return OpenOutcome(text, status=load_status or "")


def open_in_herdr(path: Path, base_dir: Path, spec: dict[str, object]) -> OpenOutcome:
    if bool(spec.get("goto_loaded", False)):
        panes = herdr_panes.goto_candidates(path)
        if panes:
            return OpenOutcome(panes=panes)
    if bool(spec.get("run_load", False)):
        status = open_workspace_with_layout(path, base_dir)
    else:
        kind = str(spec.get("herdr_new", "tab"))
        herdr_panes.open_new(path, kind)
        status = f"opened in herdr: new {kind}"
    return OpenOutcome(status, "warn" if "not loaded" in status else "info")


def start_open(app: Any, row: ProjectRow, where: str, work: Callable[[], OpenOutcome]) -> None:
    """Run ``work`` on its own thread: loading a layout takes a while. One at a
    time, the result is shown by ``on_opened``."""
    if app.opening_project:
        app._log(f"still opening {app.opening_project}", "warn")
        app._set_runtime_status(f"still opening {app.opening_project}", "warn")
        return
    app.opening_project = row.name
    app.opening_done.clear()
    app._set_runtime_status(f"opening {row.name} ...", "info", ttl_s=30.0)

    def run() -> None:
        try:
            outcome = work()
        except (HerdrError, OSError, ValueError, subprocess.SubprocessError) as exc:
            outcome = OpenOutcome(f"{where} open failed: {exc}", "error", f"{where} open failed")
        finally:
            app.opening_done.set()
        if not app.fast_exit_requested:
            app.call_from_thread(on_opened, app, row, outcome)

    threading.Thread(target=run, daemon=True).start()


def on_opened(app: Any, row: ProjectRow, outcome: OpenOutcome) -> None:
    app.opening_project = ""
    if outcome.panes:
        app._set_runtime_status(f"{row.name} is already open", "info", ttl_s=10.0)
        app._offer_panes(row, outcome.panes)
        return
    app._log(outcome.log, outcome.level)
    app._set_runtime_status(
        outcome.status or outcome.log,
        outcome.level,
        ttl_s=14.0 if outcome.level == "error" or outcome.status else 10.0,
    )
    app._refresh_side()


def finish_opening(app: Any) -> None:
    """Let a load that is running end before the program does."""
    app.opening_done.wait(UI_OPEN_WAIT_ON_EXIT_S)
