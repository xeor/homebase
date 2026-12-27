from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from homebase.core.models import PreOutcome
from homebase.ui.actions import project_create
from homebase.ui.actions.project_create import (
    _payload_to_namespace,
    action_new_worktree,
    build_new_worktree_prefill,
)
from homebase.workspace.new.report import collect_reports, report


class _App:
    def __init__(self) -> None:
        self.start_new_mode = False
        self.view_mode = "active"
        self._busy_depth = 0
        self.logs: list[tuple[str, str]] = []
        self.refreshed = 0
        self.notes_config = {}
        self.new_project_running = False
        self.is_running = True
        self.runtime_errors: list[BaseException] = []
        self.exits: list[object] = []
        self.upserted: list[object] = []
        self.multi_selected: set[Path] = set()
        self.selected_path: Path | None = None

    def call_from_thread(self, fn, *args):
        return fn(*args)

    def _upsert_row_local(self, row) -> None:
        self.upserted.append(row)

    def _touch_rows_cache(self, _rows) -> None:
        return None

    def _refresh_table(self) -> None:
        return None

    def _log(self, msg: str, level: str = "info") -> None:
        self.logs.append((level, msg))

    def _refresh_side(self) -> None:
        self.refreshed += 1

    def _busy_start(self, _label: str) -> None:
        self._busy_depth += 1

    def _busy_stop(self) -> None:
        self._busy_depth = max(0, self._busy_depth - 1)

    def exit(self, result) -> None:
        self.exits.append(result)

    def _show_runtime_error(self, _context, exc) -> None:
        self.runtime_errors.append(exc)


class _InlineThread:
    def __init__(self, *, target, daemon: bool) -> None:
        self._target = target

    def start(self) -> None:
        self._target()


@pytest.fixture
def inline_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_create.threading, "Thread", _InlineThread)


def test_on_new_project_submit_aborts_on_pre_cancel(tmp_path: Path, monkeypatch) -> None:
    app = _App()
    called = {"plan": 0}

    monkeypatch.setattr(project_create, "load_new_sources", lambda _bd: {})
    monkeypatch.setattr(
        project_create.hooks_runtime,
        "dispatch_pre",
        lambda *_args, on_done, **_kwargs: on_done(PreOutcome(cancelled=True, reason="nope", change={})),
    )

    def _never_plan(*_args, **_kwargs):
        called["plan"] += 1
        return 1, None, None

    monkeypatch.setattr(project_create, "plan_and_apply_one", _never_plan)

    payload = {"input": "x", "source": "auto", "tags": [], "template": "", "after_create": "stay"}
    project_create.on_new_project_submit(app, payload, base_dir=tmp_path)
    assert called["plan"] == 0
    assert any("cancelled by hook" in msg for _lvl, msg in app.logs)


def test_build_new_worktree_prefill_shape() -> None:
    assert build_new_worktree_prefill("foo") == {
        "source": "worktree",
        "input": "",
        "name": "",
        "from_project": "foo",
    }


def test_payload_to_namespace_passes_from_project() -> None:
    ns = _payload_to_namespace(
        {
            "input": "featx",
            "source": "worktree",
            "from_project": "foo",
        }
    )
    assert ns.mode == "worktree"
    assert ns.from_project == "foo"
    assert ns.inputs == ["featx"]


def test_payload_to_namespace_worktree_name_only_routes_to_raw_input() -> None:
    # Worktree dialog forces input="" and the user types the branch
    # name in the name field; the dispatcher should see the branch
    # arrive as the single positional (raw_input) and from_project
    # carrying the parent name.
    ns = _payload_to_namespace(
        {
            "input": "",
            "name": "featx",
            "source": "worktree",
            "from_project": "foo",
        }
    )
    assert ns.mode == "worktree"
    assert ns.from_project == "foo"
    assert ns.inputs == ["featx"]


def test_action_new_worktree_pushes_screen_with_prefill(tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    class _FakeScreen:
        def __init__(self, base_dir: Path, allow_stay_in_b: bool = True, *, prefill=None):
            captured["base_dir"] = base_dir
            captured["allow_stay"] = allow_stay_in_b
            captured["prefill"] = prefill

    app = SimpleNamespace(
        start_new_mode=False,
        new_project_running=False,
        _on_new_project_submit=lambda _payload: None,
    )

    def _push(screen, _callback):
        captured["screen"] = screen

    app.push_screen = _push  # type: ignore[attr-defined]

    action_new_worktree(
        app,
        base_dir=tmp_path,
        new_project_screen=_FakeScreen,
        parent_name="foo",
    )
    assert captured["prefill"] == {
        "source": "worktree",
        "input": "",
        "name": "",
        "from_project": "foo",
    }


def test_apply_pre_new_project_mutations_updates_namespace() -> None:
    ns = SimpleNamespace(mode=None, child_key=None, tag=[], template="")
    payload: dict[str, object] = {"tags": [], "template": ""}
    project_create._apply_pre_new_project_mutations(
        payload=payload,
        ns=ns,
        change={
            "initial_tags": ["a", "b"],
            "template": "tpl",
            "source": "git",
        },
    )
    assert payload["tags"] == ["a", "b"]
    assert ns.tag == ["a", "b"]
    assert payload["template"] == "tpl"
    assert ns.template == "tpl"
    assert ns.mode == "git"


def test_apply_pre_new_project_mutations_auto_source_clears_overrides() -> None:
    ns = SimpleNamespace(mode="git", child_key="custom", tag=[], template="")
    payload: dict[str, object] = {"tags": [], "template": ""}
    project_create._apply_pre_new_project_mutations(
        payload=payload,
        ns=ns,
        change={"source": "auto"},
    )
    assert ns.mode is None
    assert ns.child_key is None


def test_on_new_project_submit_applies_pre_mutation_before_plan(
    tmp_path: Path, monkeypatch, inline_thread: None
) -> None:
    app = _App()
    captured: dict[str, object] = {}

    monkeypatch.setattr(project_create, "load_new_sources", lambda _bd: {})
    monkeypatch.setattr(
        project_create.hooks_runtime,
        "dispatch_pre",
        lambda *_args, on_done, **_kwargs: on_done(PreOutcome(
            cancelled=False,
            reason="",
            change={
                "source": "git",
                "template": "mut-template",
                "initial_tags": ["mut-tag"],
                "post_commands": ["echo hello"],
                "after_create": "stay",
            },
        )),
    )

    def _capture_plan(ns, raw_input, explicit_name, _sources_cfg, _ctx):
        captured["mode"] = ns.mode
        captured["child_key"] = ns.child_key
        captured["template"] = ns.template
        captured["tag"] = list(ns.tag)
        captured["post"] = list(ns.post)
        captured["raw_input"] = raw_input
        captured["explicit_name"] = explicit_name
        return 1, None, None

    monkeypatch.setattr(project_create, "plan_and_apply_one", _capture_plan)

    payload = {
        "input": "x",
        "name": "",
        "source": "auto",
        "tags": [],
        "template": "",
        "post_commands": [],
        "after_create": "open",
    }
    project_create.on_new_project_submit(app, payload, base_dir=tmp_path)
    assert captured["mode"] == "git"
    assert captured["child_key"] is None
    assert captured["template"] == "mut-template"
    assert captured["tag"] == ["mut-tag"]
    assert captured["post"] == ["echo hello"]


_PAYLOAD: dict[str, object] = {
    "input": "x", "source": "empty", "tags": [], "template": "", "after_create": "stay",
}


def test_create_runs_outside_the_ui_thread(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BASE_DIR", str(tmp_path))
    app = _App()
    release = threading.Event()
    finished = threading.Event()
    created_in: list[int] = []

    def slow(*_args):
        created_in.append(threading.get_ident())
        assert release.wait(5)
        report("b new: no such repo")
        return 1, None, None

    def call_from_thread(fn, *args) -> None:
        fn(*args)
        finished.set()

    app.call_from_thread = call_from_thread
    app._set_runtime_status = lambda text, _level: app._log(text, "warn")
    monkeypatch.setattr(project_create, "plan_and_apply_one", slow)
    stderr = sys.stderr
    project_create.on_new_project_submit(app, dict(_PAYLOAD), base_dir=tmp_path)
    assert app.new_project_running is True
    assert app._busy_depth == 1
    assert sys.stderr is stderr
    project_create.action_new_project(app, base_dir=tmp_path, new_project_screen=None)
    assert app.logs[-1] == ("warn", "another project is still being created")
    release.set()
    assert finished.wait(5)
    assert created_in != [threading.get_ident()]
    assert (app.new_project_running, app._busy_depth) == (False, 0)
    assert app.last_new_error == "b new: no such repo"


def test_create_shows_the_new_row(tmp_path: Path, monkeypatch, inline_thread: None) -> None:
    monkeypatch.setenv("BASE_DIR", str(tmp_path))
    app = _App()
    project_create.on_new_project_submit(app, dict(_PAYLOAD), base_dir=tmp_path)
    assert [row.path for row in app.upserted] == [tmp_path / "x"]
    assert app.selected_path == tmp_path / "x"
    assert app.exits == []


def test_create_reports_an_error_and_can_run_again(
    tmp_path: Path, monkeypatch, inline_thread: None
) -> None:
    def broken(*_args):
        raise OSError("disk full")

    app = _App()
    monkeypatch.setattr(project_create, "plan_and_apply_one", broken)
    project_create.on_new_project_submit(app, dict(_PAYLOAD), base_dir=tmp_path)
    assert [str(exc) for exc in app.runtime_errors] == ["disk full"]
    assert app.new_project_running is False


def test_reports_go_to_stderr_unless_collected(capsys) -> None:
    report("one")
    with collect_reports() as messages:
        report("two")
        other = threading.Thread(target=report, args=("three",))
        other.start()
        other.join()
    report("four")
    assert messages == ["two"]
    assert capsys.readouterr().err == "one\nthree\nfour\n"


def test_an_unexpected_crash_is_shown_and_unlocks_creation(
    tmp_path: Path, monkeypatch, inline_thread: None
) -> None:
    def crash(*_args):
        raise KeyError("bug")

    app = _App()
    monkeypatch.setattr(project_create, "plan_and_apply_one", crash)
    with pytest.raises(KeyError):
        project_create.on_new_project_submit(app, dict(_PAYLOAD), base_dir=tmp_path)
    assert [type(exc) for exc in app.runtime_errors] == [KeyError]
    assert app.new_project_running is False
