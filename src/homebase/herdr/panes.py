from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from ..core.models import PaneRef
from ..core.utils import is_under
from . import client as herdr_client
from .client import HerdrCall, HerdrError

HERDR_SOURCE = "herdr"


def _label_by_workspace(call: HerdrCall) -> dict[str, str]:
    out: dict[str, str] = {}
    for ws in call("workspace.list", {}).get("workspaces", []):
        if isinstance(ws, dict):
            wid = str(ws.get("workspace_id", ""))
            out[wid] = str(ws.get("label", "") or wid)
    return out


def _suffix_number(ident: str, marker: str) -> str:
    """``w4:t2`` with marker ``t`` -> ``2`` (the id itself when unexpected)."""
    _head, sep, tail = ident.rpartition(":" + marker)
    return tail if sep and tail.isdigit() else ident


def pane_target(pane: dict[str, Any]) -> str:
    """tmux-style ``workspace:tab.pane`` so the pane picker groups by tab."""
    workspace_id = str(pane.get("workspace_id", ""))
    tab = _suffix_number(str(pane.get("tab_id", "")), "t")
    num = _suffix_number(str(pane.get("pane_id", "")), "p")
    return f"{workspace_id}:{tab}.{num}"


def pane_command(pane: dict[str, Any], info: dict[str, Any]) -> str:
    """What runs in the pane: the recognized agent, else the foreground
    process group leader (like tmux's ``pane_current_command``)."""
    agent = str(pane.get("agent", "") or "").strip()
    if agent:
        return agent
    procs = [p for p in info.get("foreground_processes", []) if isinstance(p, dict)]
    leader = info.get("foreground_process_group_id")
    chosen = next((p for p in procs if p.get("pid") == leader), procs[0] if procs else None)
    if chosen is None:
        return ""
    name = str(chosen.get("argv0") or chosen.get("name") or "")
    return Path(name.lstrip("-")).name


def _process_info(call: HerdrCall, pane_id: str) -> dict[str, Any]:
    try:
        info = call("pane.process_info", {"pane_id": pane_id}).get("process_info", {})
    except HerdrError:
        return {}
    return info if isinstance(info, dict) else {}


def _panes_without_command(call: HerdrCall) -> list[tuple[PaneRef, dict[str, Any]]]:
    """All panes with herdr's own data, focused pane first. What runs in a pane
    is left out: herdr has to be asked for each pane."""
    labels = _label_by_workspace(call)
    out: list[tuple[PaneRef, dict[str, Any]]] = []
    for pane in call("pane.list", {}).get("panes", []):
        if not isinstance(pane, dict):
            continue
        pane_id = str(pane.get("pane_id", "")).strip()
        cwd_text = str(pane.get("foreground_cwd") or pane.get("cwd") or "").strip()
        if not pane_id or not cwd_text:
            continue
        workspace_id = str(pane.get("workspace_id", ""))
        ref = PaneRef(
            pane_id=pane_id,
            target=pane_target(pane),
            window_name=labels.get(workspace_id, workspace_id),
            command="",
            cwd=Path(cwd_text),
            active=bool(pane.get("focused", False)),
            source=HERDR_SOURCE,
        )
        out.append((ref, pane))
    out.sort(key=lambda item: (0 if item[0].active else 1, item[0].pane_id))
    return out


def _with_command(call: HerdrCall, ref: PaneRef, pane: dict[str, Any]) -> PaneRef:
    return replace(ref, command=pane_command(pane, _process_info(call, ref.pane_id)))


def list_panes(
    *, with_commands: bool = True, call: HerdrCall = herdr_client.call
) -> list[PaneRef]:
    """All panes of the herdr server, focused pane first. The running commands
    cost one extra request per pane."""
    if not with_commands:
        return [ref for ref, _pane in _panes_without_command(call)]
    return [_with_command(call, ref, pane) for ref, pane in _panes_without_command(call)]


def find_panes_for_cwd(target: Path, panes: list[PaneRef]) -> list[PaneRef]:
    """Panes inside ``target``; else panes whose workspace is named after it."""
    try:
        root = target.resolve()
    except OSError:
        return []
    by_cwd: list[PaneRef] = []
    by_name: list[PaneRef] = []
    for pane in panes:
        try:
            cwd = pane.cwd.resolve()
        except OSError:
            continue
        if cwd == root or is_under(cwd, root):
            by_cwd.append(pane)
        elif pane.window_name == root.name:
            by_name.append(pane)
    return by_cwd or by_name


def focus_pane(pane_id: str, *, call: HerdrCall = herdr_client.call) -> None:
    """Focus a pane, switching workspace and tab as needed."""
    call("pane.focus", {"pane_id": pane_id})


def open_new(
    path: Path, kind: str, *, call: HerdrCall = herdr_client.call
) -> dict[str, Any]:
    """Open ``path`` in a new herdr tab (current workspace) or workspace.
    Returns the new root pane (pane_id, tab_id, workspace_id)."""
    params: dict[str, Any] = {"cwd": str(path), "label": path.name, "focus": True}
    if kind == "workspace":
        result = call("workspace.create", params)
    else:
        workspace_id = herdr_client.current_workspace_id()
        if workspace_id:
            params["workspace_id"] = workspace_id
        result = call("tab.create", params)
    root = result.get("root_pane", {})
    return root if isinstance(root, dict) else {}


def goto_candidates(path: Path, *, call: HerdrCall = herdr_client.call) -> list[PaneRef]:
    """Panes to jump to for ``path``, never the pane b itself runs in. The
    command is only read when there are several to choose from."""
    own = herdr_client.current_pane_id()
    known = _panes_without_command(call)
    found = [p for p in find_panes_for_cwd(path, [ref for ref, _ in known]) if p.pane_id != own]
    if len(found) < 2:
        return found
    raw = {ref.pane_id: pane for ref, pane in known}
    return [_with_command(call, ref, raw[ref.pane_id]) for ref in found]


def open_with_mode(
    path: Path,
    spec: dict[str, object],
    *,
    open_shell_in_dir: Callable[[Path], int],
    open_with_load: Callable[[Path], str],
    call: HerdrCall = herdr_client.call,
    available: Callable[[], bool] = lambda: herdr_client.socket_path() is not None,
) -> int:
    """`b open` for a herdr open profile. ``open_with_load`` opens a workspace
    with the project's saved layout and returns a status line."""
    if not available():
        if bool(spec.get("fallback_cd", True)):
            return open_shell_in_dir(path)
        print("open mode requires a running herdr", file=sys.stderr)
        return 1
    try:
        if bool(spec.get("goto_loaded", False)):
            panes = goto_candidates(path, call=call)
            if panes:
                focus_pane(panes[0].pane_id, call=call)
                return 0
        if bool(spec.get("run_load", False)):
            print(open_with_load(path))
        else:
            open_new(path, str(spec.get("herdr_new", "tab")), call=call)
    except (HerdrError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
