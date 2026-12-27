from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading
from argparse import Namespace
from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path
from typing import Any, Callable

from ...core.models import PreOutcome, ProjectRow
from ...hooks import runtime as hooks_runtime
from ...hooks.snapshot import snapshot_target
from ...metadata.api import load_base_data
from ...workspace.new.base import NewContext, NewPlan, NewResult
from ...workspace.new.cmd import format_summary, plan_and_apply_one
from ...workspace.new.config_loader import NewConfigError, load_new_sources
from ...workspace.new.registry import builtin_keys
from ...workspace.new.report import collect_reports
from ...workspace.projects import cache_upsert_project_fast, project_row

_ROW_ERRORS = (OSError, ValueError, TypeError, subprocess.SubprocessError, sqlite3.Error)


def _refused_while_creating(app: Any) -> bool:
    if app.new_project_running:
        app._set_runtime_status("another project is still being created", "warn")
    return bool(app.new_project_running)


def action_new_project(app: Any, *, base_dir: Path, new_project_screen: Any) -> None:
    if _refused_while_creating(app):
        return
    app.push_screen(
        new_project_screen(base_dir, allow_stay_in_b=not app.start_new_mode),
        app._on_new_project_submit,
    )


def build_new_worktree_prefill(parent_name: str) -> dict[str, str]:
    return {"source": "worktree", "input": "", "name": "", "from_project": parent_name}


def action_new_worktree(
    app: Any,
    *,
    base_dir: Path,
    new_project_screen: Any,
    parent_name: str,
) -> None:
    if _refused_while_creating(app):
        return
    prefill = build_new_worktree_prefill(parent_name)
    app.push_screen(
        new_project_screen(
            base_dir,
            allow_stay_in_b=not app.start_new_mode,
            prefill=prefill,
        ),
        app._on_new_project_submit,
    )


def _payload_to_namespace(payload: dict[str, object]) -> Namespace:
    """Translate the modal's payload into the same Namespace shape the
    CLI dispatcher produces, so `plan_and_apply_one` can consume it."""
    raw_input = str(payload.get("input", "") or "").strip()
    name = str(payload.get("name", "") or "").strip()
    source = str(payload.get("source", "auto") or "auto").strip()
    template = str(payload.get("template", "") or "")

    inputs: list[str] = []
    if raw_input:
        inputs.append(raw_input)
    if name:
        inputs.append(name)

    mode: str | None = None
    child_key: str | None = None
    if source != "auto":
        if source in set(builtin_keys()):
            mode = source
        else:
            child_key = source

    tags = payload.get("tags") or []
    if isinstance(tags, list):
        tag_list = [str(t) for t in tags if str(t).strip()]
    else:
        tag_list = []

    def _flag(value: object) -> bool | None:
        if value is None:
            return None
        return bool(value)

    return Namespace(
        inputs=inputs,
        mode=mode,
        child_key=child_key,
        tag=tag_list,
        template=template,
        tmp=_flag(payload.get("tmp")),
        timestamp=_flag(payload.get("timestamp")),
        open=_flag(payload.get("cd")),
        cd=_flag(payload.get("cd")),
        confirm=_flag(payload.get("confirm")),
        ts_name=_flag(payload.get("ts_name")),
        alpha_name=_flag(payload.get("alpha_name")),
        ask_name=None,
        ask_source=None,
        post=[],
        yes=True,        # the modal already confirmed
        dry_run=None,
        archive=_flag(payload.get("archive")),
        multi=None,
        from_project=str(payload.get("from_project", "") or ""),
    )


def _cancel_new_project(app: Any, reason: str) -> None:
    app._log(reason, "warn")
    if app.start_new_mode:
        app.exit(("quit", None, []))
    app._refresh_side()


def _pre_hook_change(
    payload: dict[str, object],
    ns: Namespace,
    raw_input: str | None,
    explicit_name: str | None,
    after_create: str,
) -> dict[str, object]:
    raw_tags = payload.get("tags") or []
    tags_iter = raw_tags if isinstance(raw_tags, (list, tuple)) else ()
    raw_post = payload.get("post_commands") or []
    post_iter = raw_post if isinstance(raw_post, (list, tuple)) else ()
    return {
        "source": str(ns.mode or ns.child_key or "auto"),
        "template": (
            str(ns.template).strip() if str(ns.template).strip() else None
        ),
        "initial_tags": [str(tag) for tag in tags_iter if str(tag).strip()],
        "post_commands": [str(cmd) for cmd in post_iter if str(cmd).strip()],
        "after_create": after_create,
        "inputs": {
            "raw_input": raw_input,
            "explicit_name": explicit_name,
            "mode": ns.mode,
            "child_key": ns.child_key,
            "tmp": ns.tmp,
            "timestamp": ns.timestamp,
            "ts_name": ns.ts_name,
            "alpha_name": ns.alpha_name,
            "ask_name": ns.ask_name,
            "ask_source": ns.ask_source,
            "archive": ns.archive,
            "multi": ns.multi,
        },
    }


@dataclass
class _Outcome:
    result: NewResult | None = None
    plan: NewPlan | None = None
    row: ProjectRow | None = None
    messages: str = ""
    error: Exception | None = None


def _create(
    ns: Namespace,
    raw_input: str | None,
    explicit_name: str | None,
    sources_cfg: dict[str, dict],
    ctx: NewContext,
) -> _Outcome:
    out = _Outcome()
    with collect_reports() as messages:
        try:
            rc, result, out.plan = plan_and_apply_one(
                ns, raw_input, explicit_name, sources_cfg, ctx
            )
            if rc == 0:
                out.result = result
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            out.error = exc
    out.messages = "\n".join(messages).strip()
    if out.result is not None:
        try:
            out.row = project_row(out.result.target, archived=False)
        except _ROW_ERRORS:
            out.row = None
    return out


def _start_create(
    app: Any, create: Callable[[], _Outcome], finish: Callable[[_Outcome], None]
) -> None:
    """Run ``create`` (a clone or copy can take minutes) in a thread and
    ``finish`` in the UI thread."""
    app.new_project_running = True
    app._busy_start("creating project")

    def done(outcome: _Outcome | None, crash: BaseException | None) -> None:
        app.new_project_running = False
        app._busy_stop()
        if outcome is not None:
            finish(outcome)
        elif crash is not None:
            app._show_runtime_error("new project", crash)

    def worker() -> None:
        outcome: _Outcome | None = None
        try:
            outcome = create()
        finally:
            if app.is_running:
                app.call_from_thread(done, outcome, sys.exception())

    threading.Thread(target=worker, daemon=True).start()


def _refresh_after_create(app: Any, created: Path, row: ProjectRow | None) -> None:
    if row is None:
        app._refresh_data()
    else:
        app._upsert_row_local(row)
        app._touch_rows_cache([row])
    app.selected_path = created
    app.multi_selected.clear()
    app._refresh_table()


def on_new_project_submit(
    app: Any,
    payload: dict[str, object] | None,
    *,
    base_dir: Path,
) -> None:
    if payload is None:
        _cancel_new_project(app, "new project cancelled")
        return

    try:
        sources_cfg = load_new_sources(base_dir)
    except NewConfigError as exc:
        app._show_runtime_error("new project config", exc)
        if app.start_new_mode:
            app.exit(("quit", None, []))
        app._refresh_side()
        return

    ns = _payload_to_namespace(payload)
    ctx = NewContext(base_dir=base_dir, cwd=Path.cwd().resolve())
    raw_input = ns.inputs[0] if ns.inputs else None
    explicit_name = ns.inputs[1] if len(ns.inputs) > 1 else None

    after_create = (
        str(payload.get("after_create", "open") or "open").strip() or "open"
    )
    hooks_runtime.dispatch_pre(
        app,
        event="new_project",
        targets=[],
        change=_pre_hook_change(payload, ns, raw_input, explicit_name, after_create),
        view=app.view_mode,
        on_done=lambda pre_outcome: _create_after_pre_hook(
            app,
            pre_outcome,
            base_dir=base_dir,
            payload=payload,
            after_create=after_create,
            ns=ns,
            sources_cfg=sources_cfg,
            ctx=ctx,
        ),
    )


def _create_after_pre_hook(
    app: Any,
    pre_outcome: PreOutcome,
    *,
    base_dir: Path,
    payload: dict[str, object],
    after_create: str,
    ns: Namespace,
    sources_cfg: dict[str, dict],
    ctx: NewContext,
) -> None:
    if pre_outcome.cancelled:
        _cancel_new_project(
            app, f"new project cancelled by hook: {pre_outcome.reason}"
        )
        return
    _apply_pre_new_project_mutations(
        payload=payload, ns=ns, change=pre_outcome.change
    )
    raw_input = ns.inputs[0] if ns.inputs else None
    explicit_name = ns.inputs[1] if len(ns.inputs) > 1 else None
    after_create = str(
        pre_outcome.change.get("after_create", after_create) or after_create
    )

    _start_create(
        app,
        lambda: _create(ns, raw_input, explicit_name, sources_cfg, ctx),
        lambda outcome: _finish_create(
            app,
            outcome,
            base_dir=base_dir,
            payload=payload,
            after_create=after_create,
            ns=ns,
            raw_input=raw_input,
            explicit_name=explicit_name,
        ),
    )


def _report_failed_create(app: Any, outcome: _Outcome) -> None:
    if outcome.error is not None:
        app._show_runtime_error("new project", outcome.error)
    text = outcome.messages
    app.last_new_error = text or "new project: unknown failure"
    app._log(f"new project failed: {text or 'see terminal'}", "error")
    if app.start_new_mode:
        app.exit(("quit", None, []))
    app._refresh_side()


def _finish_create(
    app: Any,
    outcome: _Outcome,
    *,
    base_dir: Path,
    payload: dict[str, object],
    after_create: str,
    ns: Namespace,
    raw_input: str | None,
    explicit_name: str | None,
) -> None:
    if outcome.result is None:
        _report_failed_create(app, outcome)
        return

    created = outcome.result.target
    app.last_new_summary = (
        format_summary(outcome.plan) if outcome.plan is not None else f"created: {created}"
    )
    opens = after_create == "open" or app.start_new_mode
    if opens:
        cache_upsert_project_fast(base_dir, created)
    else:
        _refresh_after_create(app, created, outcome.row)
    if outcome.row is not None:
        _dispatch_new_project_hook(
            app,
            created=created,
            payload=payload,
            after_create=after_create,
            ns=ns,
            raw_input=raw_input,
            explicit_name=explicit_name,
            plan_obj=outcome.plan,
            row=outcome.row,
        )
    app._log(f"new project created: {created.name}", "info")
    if opens:
        app.exit(("open", created, []))
    else:
        app._refresh_side()


def _iter_payload_list(value: object) -> tuple[object, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(value)
    return ()


def _to_plain(value: object) -> object:
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value) and not isinstance(value, type):
        return _to_plain(asdict(value))
    if isinstance(value, Namespace):
        return {key: _to_plain(val) for key, val in vars(value).items()}
    if isinstance(value, dict):
        return {str(key): _to_plain(val) for key, val in value.items()}
    if isinstance(value, list):
        return [_to_plain(item) for item in value]
    if isinstance(value, tuple):
        return [_to_plain(item) for item in value]
    return value


def _apply_pre_new_project_mutations(
    *,
    payload: dict[str, object],
    ns: Namespace,
    change: dict[str, object],
) -> None:
    initial_tags = change.get("initial_tags")
    if isinstance(initial_tags, list):
        payload["tags"] = [str(tag) for tag in initial_tags if str(tag).strip()]
        ns.tag = [str(tag) for tag in initial_tags if str(tag).strip()]
    post_commands = change.get("post_commands")
    if isinstance(post_commands, list):
        payload["post_commands"] = [str(cmd) for cmd in post_commands if str(cmd).strip()]
        ns.post = [str(cmd) for cmd in post_commands if str(cmd).strip()]
    template = change.get("template")
    if template is not None:
        text = str(template).strip()
        payload["template"] = text
        ns.template = text
    source = change.get("source")
    if source is not None:
        source_text = str(source).strip()
        if source_text == "auto":
            ns.mode = None
            ns.child_key = None
        elif source_text in set(builtin_keys()):
            ns.mode = source_text
            ns.child_key = None
        elif source_text:
            ns.mode = None
            ns.child_key = source_text


def _dispatch_new_project_hook(
    app: Any,
    *,
    created: Path,
    payload: dict[str, object],
    after_create: str,
    ns: Namespace,
    raw_input: str | None,
    explicit_name: str | None,
    plan_obj: object,
    row: ProjectRow,
) -> None:
    try:
        target = snapshot_target(row, load_base_data(created))
    except _ROW_ERRORS:
        return
    hooks_runtime.dispatch_post(
        app,
        event="new_project",
        targets=[target],
        change={
            "created_path": created,
            "source": str(ns.mode or ns.child_key or "auto"),
            "template": (str(ns.template).strip() if str(ns.template).strip() else None),
            "initial_tags": [
                str(tag) for tag in _iter_payload_list(payload.get("tags")) if str(tag).strip()
            ],
            "post_commands": [
                str(cmd) for cmd in _iter_payload_list(payload.get("post_commands")) if str(cmd).strip()
            ],
            "after_create": after_create,
            "inputs": {
                "raw_input": raw_input,
                "explicit_name": explicit_name,
                "mode": ns.mode,
                "child_key": ns.child_key,
                "tmp": ns.tmp,
                "timestamp": ns.timestamp,
                "ts_name": ns.ts_name,
                "alpha_name": ns.alpha_name,
                "ask_name": ns.ask_name,
                "ask_source": ns.ask_source,
                "archive": ns.archive,
                "multi": ns.multi,
            },
            "plan": _to_plain(plan_obj) if plan_obj is not None else {},
        },
        view=app.view_mode,
    )
