from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_package_import() -> None:
    mod = importlib.import_module("homebase")
    assert hasattr(mod, "__version__")


def test_cli_entrypoint_callable() -> None:
    cli = importlib.import_module("homebase.cli")
    assert callable(getattr(cli, "entrypoint", None))


def test_cli_parser_builds() -> None:
    cli_parser = importlib.import_module("homebase.cli.parser")
    parser = cli_parser.build_cli_parser()
    ns = parser.parse_args(["help"])
    assert ns.command == "help"


def test_cli_parser_accepts_tmux_session() -> None:
    cli_parser = importlib.import_module("homebase.cli.parser")
    parser = cli_parser.build_cli_parser()
    ns = parser.parse_args(["--tmux-session", "main", "help"])
    assert ns.tmux_session == "main"


def test_cli_main_callable() -> None:
    entry = importlib.import_module("homebase.cli.entry")
    assert callable(getattr(entry, "main", None))


def test_cli_help_smoke(tmp_path: Path, monkeypatch, capsys) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["help"]))
    capsys.readouterr()
    assert rc == 0


def test_cli_tmux_session_sets_process_override(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    constants = importlib.import_module("homebase.core.constants")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    monkeypatch.delenv(constants.ENV_TMUX_SESSION, raising=False)

    try:
        rc = int(entry.main(["--tmux-session", "main", "help"]))

        capsys.readouterr()
        assert rc == 0
        assert entry.os.environ[constants.ENV_TMUX_SESSION] == "main"
    finally:
        entry.os.environ.pop(constants.ENV_TMUX_SESSION, None)


def test_cli_ls_smoke(tmp_path: Path, monkeypatch, capsys) -> None:
    """``b ls`` returns 0 on an empty workspace (no projects → no
    output beyond an empty list)."""
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    rc = int(entry.main(["ls"]))
    capsys.readouterr()
    assert rc == 0


def test_cli_completion_smoke(tmp_path: Path, monkeypatch, capsys) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["completion", "fish"]))
    out = capsys.readouterr().out
    assert rc == 0
    assert "function _b_complete" in out or "complete" in out


def test_cli_shell_init_smoke(tmp_path: Path, monkeypatch, capsys) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["shell-init"]))
    capsys.readouterr()
    assert rc == 0


def test_cli_shell_init_specific_shell(tmp_path: Path, monkeypatch, capsys) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["shell-init", "bash"]))
    out = capsys.readouterr().out
    assert rc == 0
    assert out  # shell-init prints a script


def test_cli_internal_complete_smoke(tmp_path: Path, monkeypatch, capsys) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["__complete", "fish", "1", "b"]))
    capsys.readouterr()
    assert rc == 0


def test_cli_help_unknown_topic_returns_2(tmp_path: Path, monkeypatch, capsys) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["help", "ghost-topic-1234"]))
    err = capsys.readouterr().err
    assert rc == 2
    assert "unknown help topic" in err


def test_cli_help_topics_list(tmp_path: Path, monkeypatch, capsys) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["help", "topics"]))
    capsys.readouterr()
    assert rc == 0


def test_cli_invalid_args_returns_parser_exit_code(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    rc = int(entry.main(["this-is-not-a-real-command"]))
    capsys.readouterr()
    assert rc != 0


def test_resolve_base_dir_uses_env_when_no_arg(tmp_path: Path, monkeypatch) -> None:
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    assert entry.resolve_base_dir(None) == tmp_path.resolve()


def test_package_version_is_lazy_and_unknown_attrs_raise() -> None:
    import pytest

    import homebase
    from homebase.core.version import get_version

    assert homebase.__version__ == get_version()
    with pytest.raises(AttributeError):
        _ = homebase.no_such_attribute  # type: ignore[attr-defined]


def _modules_after(code: str, base: Path) -> str:
    env = {**os.environ, "BASE_FOLDER": str(base)}
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True
    )
    return proc.stdout


@pytest.mark.parametrize("argv", [["version"], ["ls"], ["__complete", "fish", "1", "--", "b", ""]])
def test_plain_commands_do_not_load_textual(tmp_path: Path, argv: list[str]) -> None:
    out = _modules_after(
        f"import sys; sys.argv = ['b', *{argv!r}]\n"
        "from homebase.cli import entrypoint\n"
        "assert entrypoint() == 0\n"
        "print('textual loaded:', 'textual' in sys.modules)",
        tmp_path,
    )
    assert "textual loaded: False" in out


def test_opening_a_shell_in_a_project_loads_no_scan_or_drawing_code(tmp_path: Path) -> None:
    (tmp_path / "alpha").mkdir()
    unwanted = [
        "homebase.commands.archive",
        "homebase.metadata.api",
        "homebase.workspace.new",
        "homebase.workspace.rows",
        "rich",
        "urllib.request",
    ]
    out = _modules_after(
        "import sys; sys.argv = ['b', 'cd', 'alpha']\n"
        "from homebase.cli import entrypoint\n"
        "assert entrypoint() == 0\n"
        f"print('loaded:', [name for name in {unwanted!r} if name in sys.modules])",
        tmp_path,
    )
    assert "loaded: []" in out


def test_every_command_imported_on_use_exists() -> None:
    entry = importlib.import_module("homebase.cli.entry")
    commands = [
        value
        for value in vars(entry).values()
        if getattr(value, "__qualname__", "") == "_on_use.<locals>.call"
    ]
    assert len(commands) > 30
    for command in commands:
        module = importlib.import_module(command.__module__)
        assert callable(getattr(module, command.__name__))


def test_completion_shortcut_matches_the_full_parser(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    cli = importlib.import_module("homebase.cli")
    entry = importlib.import_module("homebase.cli.entry")
    monkeypatch.setenv("BASE_FOLDER", str(tmp_path))
    (tmp_path / "alpha").mkdir()
    for words in (["b", ""], ["b", "cd", "a"], ["b", "new", "--"]):
        argv = ["__complete", "bash", str(len(words) - 1), "--", *words]
        monkeypatch.setattr(sys, "argv", ["b", *argv])
        assert cli.entrypoint() == 0
        short = capsys.readouterr().out
        assert entry.main(argv) == 0
        assert short == capsys.readouterr().out


def test_completion_shortcut_leaves_other_forms_to_the_parser() -> None:
    completion = importlib.import_module("homebase.cli.completion")
    assert completion.run_complete(["fish"]) is None
    assert completion.run_complete(["tcsh", "1"]) is None
    assert completion.run_complete(["fish", "x"]) is None
