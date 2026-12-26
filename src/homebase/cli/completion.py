from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

GLOBAL_FLAGS = (
    "--base-folder", "--tmux-session", "--filter", "--clear-query", "--open-mode",
    "-v", "--verbose", "--debug-timers", "--startup-trace", "--help",
)
_NEW_FLAGS = (
    "--empty", "--local", "--git", "--download", "--downloaded", "--worktree",
    "--as", "--from", "--tag", "--template", "--tmp", "--no-tmp", "--timestamp",
    "--no-timestamp", "--open", "--no-open", "--cd", "--no-cd", "--confirm",
    "--no-confirm", "--ts-name", "--alpha-name", "--ask-name", "--ask-source",
    "--post", "--yes", "--dry-run", "--archive", "--multi",
)
# Command path -> its flags. tests/test_cli_completion.py compares it with the parser.
COMMAND_FLAGS: dict[str, tuple[str, ...]] = {
    "version": (),
    "help": ("--source", "--bound", "--view"),
    "ls": (
        "-l", "--long", "--git", "--archived", "--created", "--active", "--wip",
        "--worktree-of", "--src", "--path", "--description", "--props",
    ),
    "json": ("--archived", "--archived-only"),
    "new": _NEW_FLAGS,
    "n": _NEW_FLAGS,
    "completion": (),
    "shell-init": (),
    "recent": (),
    "setup": ("--dry-run", "--json"),
    "daemon": ("--once", "--plain"),
    "cache": (),
    "cache warm": (),
    "tags": (),
    "tags sync-_tags": ("--debug",),
    "tags ls": (),
    "hooks": (),
    "hooks refresh": (
        "--all", "--project", "--tag", "--filter", "--hook", "--event",
        "--archived", "--dry-run",
    ),
    "utils": (),
    "utils opt-in-nested-discovery": (),
    "a": ("--yes", "-y"),
    "cd": (),
    "open": (),
    "integration": (),
    "integration raycast": (),
    "integration raycast actions": (),
    "integration raycast projects": (),
    "integration raycast run": (),
    "integration raycast opened": (),
    "integration raycast snapshot": (),
    "deworktree": (),
    "fix-worktrees": ("--apply",),
    "health": ("--json",),
    "rm": ("--force-outside-base", "--force", "-f"),
    "fix": (
        "--all", "--yes", "-y", "--marker", "--no-marker", "--archive-entry",
        "--no-archive-entry", "--repo-dir", "--no-repo-dir",
    ),
    "archive": ("--yes", "-y"),
    "archive mv": ("--yes", "-y"),
    "archive ls": (),
    "archive undo": (),
    "archive restore": (),
    "tmux": (),
    "tmux load": (),
    "tmux save": (
        "--output", "--stdout", "--debug", "--pane-id", "--session-id", "--pause",
    ),
    "herdr": (),
    "herdr save": ("--workspace", "--all"),
    "herdr load": ("--ask",),
    "benchmark": (),
    "benchmark run": ("--comment", "--keep-basefolder"),
    "benchmark results": ("--ignore-featureset",),
    "example": (),
    "example generate": ("--path", "--count", "--seed"),
    "test": ("--comment", "--keep-basefolder"),
    "test regression": ("--list", "--case"),
}
FLAG_CHOICES: dict[str, tuple[str, ...]] = {
    "--source": ("builtin", "config", "overridden"),
    "--bound": ("bound", "unbound"),
    "--view": ("active", "archive"),
}
# Flags that take a value there is nothing to offer for.
FREE_VALUE_FLAGS = frozenset(
    {
        "--tmux-session", "--comment", "--pane-id", "--session-id", "--workspace",
        "--ignore-featureset", "--tag", "--from", "--post", "--count", "--seed",
        "--hook", "--event",
    }
)
_DIR_VALUE_FLAGS = frozenset({"--base-folder", "--output", "--project"})
_DIR_ARGUMENT_COMMANDS = frozenset(
    {
        "a", "rm", "fix", "deworktree", "archive mv", "tmux load", "tmux save",
        "herdr load",
    }
)
_SHELLS = ("bash", "zsh", "fish")


def _active_project_names(base_dir: Path) -> list[str]:
    """Names of top-level directories under base that aren't archived,
    hidden, or reserved (``_archive``, ``_tags``, ``.homebase`` …).
    Used by ``b cd <tab>`` to offer only real projects."""
    try:
        entries = list(base_dir.iterdir())
    except OSError:
        return []
    names: list[str] = []
    for entry in entries:
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name.startswith("_"):
            continue
        names.append(entry.name)
    names.sort()
    return names


def _cd_candidates(
    words: list[str], cword: int, *, base_dir: Path,
) -> list[str]:
    """Project names offered by ``b cd <tab>``. Tokens that appear
    between ``cd`` and the token currently being completed are joined
    and treated as a filter expression (same syntax as ``b ls`` and
    the TUI QUERY input). Examples:

        b cd <tab>               → all active projects
        b cd '#infra' <tab>      → only projects tagged ``infra``
        b cd '#infra' my<tab>    → projects tagged ``infra`` whose name
                                    starts with ``my``

    When no prior tokens exist, we use a cheap filesystem listing (no
    cache I/O). With filter tokens, we read the SQLite cache so that
    tags/properties/etc. are available; a cold or unreadable cache
    falls back to the unfiltered filesystem listing rather than
    showing nothing."""
    prior = [str(t) for t in words[1 : max(1, cword - 1)] if str(t).strip()]
    filter_expr = " ".join(prior).strip()
    if not filter_expr:
        return _active_project_names(base_dir)

    try:
        from ..cache.api import cache_load_rows
        from ..config.prefs import load_saved_filter_queries
        from ..workspace.filter_compile import compile_filter_expr
    except ImportError:
        return _active_project_names(base_dir)

    try:
        active, _archived, _ts = cache_load_rows(base_dir)
    except (OSError, ValueError):
        return _active_project_names(base_dir)
    if not active:
        return _active_project_names(base_dir)

    # ``@name`` tokens resolve through the user's saved-filter prefs.
    # The completion subprocess starts with an empty NAMED_FILTERS
    # dict, so populate it before compiling — otherwise every named
    # token silently turns into "match nothing".
    try:
        load_saved_filter_queries(base_dir)
    except (OSError, ValueError):
        pass

    pred, _hint = compile_filter_expr(filter_expr)
    return sorted({str(row.name) for row in active if pred(row)})


def _new_child_source_keys(base_dir: Path) -> list[str]:
    from ..workspace.new.config_loader import NewConfigError, load_new_sources
    from ..workspace.new.registry import builtin_keys

    try:
        cfg = load_new_sources(base_dir)
    except NewConfigError:
        return []
    builtins = set(builtin_keys())
    return sorted({key for key in cfg.keys() if key not in builtins})


def _new_template_keys(base_dir: Path) -> list[str]:
    from ..workspace.projects import discover_copier_templates

    return discover_copier_templates(base_dir)


def _regression_case_names() -> list[str]:
    from ..workspace.regression import _regression_cases

    return sorted({str(name).strip() for name, _fn in _regression_cases() if str(name).strip()})


def _named_filter_keys(base_dir: Path) -> list[str]:
    from ..config.prefs import load_saved_filter_queries

    named, _saved = load_saved_filter_queries(base_dir)
    return sorted({str(key).strip() for key in named if str(key).strip()})


def _normalize_completion_input(words: list[str], cword: int) -> tuple[list[str], int]:
    tokens = [str(w) for w in words]
    idx = int(cword)
    if tokens and tokens[0] in {"b", "homebase"}:
        tokens = tokens[1:]
        idx -= 1
    if idx < 1:
        idx = 1
    if idx > len(tokens):
        tokens = [*tokens, ""]
    return tokens, idx


def _dir_candidates(token: str, cwd: Path) -> list[str]:
    """Directory completions for a path token, returned with their
    full path prefix and a trailing slash so bash/zsh/fish render
    them as continued completions."""
    raw = Path(token) if token else Path("")
    if token.endswith("/"):
        parent_rel = raw
        prefix = ""
        head = token
    elif "/" in token:
        parent_rel = raw.parent
        prefix = raw.name
        head = token.rsplit("/", 1)[0] + "/"
    else:
        parent_rel = Path("")
        prefix = token
        head = ""
    parent = (cwd / parent_rel) if str(parent_rel) else cwd
    try:
        entries = list(parent.iterdir())
    except OSError:
        return []
    out: list[str] = []
    for entry in entries:
        if not entry.is_dir():
            continue
        if not entry.name.startswith(prefix):
            continue
        out.append(f"{head}{entry.name}/")
    return out


def completion_candidates(
    words: list[str],
    cword: int,
    *,
    base_dir: Path,
    cwd: Path | None = None,
) -> list[str]:
    tokens, idx = _normalize_completion_input(words, cword)
    token = ""
    if 0 <= idx - 1 < len(tokens):
        token = str(tokens[idx - 1])
    prev = ""
    if 0 <= idx - 2 < len(tokens):
        prev = str(tokens[idx - 2])

    if idx <= 1:
        candidates = [*(c for c in COMMAND_FLAGS if " " not in c), *GLOBAL_FLAGS]
    else:
        command = _command_path(tokens[: idx - 1])
        cwd = cwd if cwd is not None else Path.cwd()
        values = _flag_value_candidates(
            prev, command, token, base_dir=base_dir, cwd=cwd
        )
        candidates = (
            values
            if values is not None
            else [
                *_subcommands(command),
                *COMMAND_FLAGS.get(command, ()),
                *_argument_candidates(
                    command, tokens, idx, token, base_dir=base_dir, cwd=cwd
                ),
            ]
        )
    out = [c for c in candidates if c.startswith(token)]
    return sorted(set(out))


def _command_path(words: list[str]) -> str:
    path = words[0] if words else ""
    for word in words[1:]:
        if f"{path} {word}" in COMMAND_FLAGS:
            path = f"{path} {word}"
    return path


def _subcommands(command: str) -> list[str]:
    prefix = f"{command} "
    rest = [c.removeprefix(prefix) for c in COMMAND_FLAGS if c.startswith(prefix)]
    return [name for name in rest if " " not in name]


def _flag_value_candidates(
    prev: str, command: str, token: str, *, base_dir: Path, cwd: Path
) -> list[str] | None:
    """Values for the flag in ``prev``. None when it takes no value."""
    if prev in _DIR_VALUE_FLAGS or (prev, command) == ("--path", "example generate"):
        return _dir_candidates(token, cwd)
    if prev in FREE_VALUE_FLAGS:
        return []
    if prev in FLAG_CHOICES:
        return list(FLAG_CHOICES[prev])
    if prev == "--open-mode":
        from ..core.constants import OPEN_MODE_PROFILES

        return [str(profile["id"]) for profile in OPEN_MODE_PROFILES]
    by_flag: dict[str, Callable[[], list[str]]] = {
        "--filter": lambda: _named_filter_keys(base_dir),
        "--as": lambda: _new_child_source_keys(base_dir),
        "--template": lambda: _new_template_keys(base_dir),
        "--case": _regression_case_names,
    }
    return by_flag[prev]() if prev in by_flag else None


def _argument_candidates(
    command: str, words: list[str], cword: int, token: str, *, base_dir: Path, cwd: Path
) -> list[str]:
    if command in {"cd", "open"}:
        return _cd_candidates(words, cword, base_dir=base_dir)
    if command in _DIR_ARGUMENT_COMMANDS:
        return _dir_candidates(token, cwd)
    if command in {"completion", "shell-init"}:
        return list(_SHELLS)
    if command == "help":
        from ..commands.help import TOPICS

        return ["topics", *TOPICS]
    return []


def run_complete(args: list[str]) -> int | None:
    """Answer ``b __complete <shell> <cword> -- <words>`` as the shell wrappers
    send it. None means the arguments have another form, for the full parser."""
    if len(args) < 2 or args[0] not in {"fish", "zsh", "bash"} or not args[1].isdigit():
        return None
    from ..core.constants import ENV_BASE_DIR
    from ..core.utils import resolve_base_dir

    words = args[2:]
    if words and words[0] == "--":
        words = words[1:]
    base_dir = resolve_base_dir(None, os.environ.get("BASE_FOLDER"))
    os.environ[ENV_BASE_DIR] = str(base_dir)
    for value in completion_candidates(words, int(args[1]), base_dir=base_dir):
        print(value)
    return 0


def completion_script(shell: str) -> str:
    value = str(shell).strip().lower()
    if value == "bash":
        return _bash_completion_script()
    if value == "zsh":
        return _zsh_completion_script()
    if value == "fish":
        return _fish_completion_script()
    raise ValueError(f"unsupported shell: {shell}")


def _bash_completion_script() -> str:
    # The trailing `--` separates `__complete`'s own positionals from
    # user-typed words. Without it, words that look like options
    # (e.g. `--as`, `--no-tmp`) are parsed at the parent level and
    # crash with "unrecognized arguments".
    return """# homebase completion for bash
_b_completion() {
  local cword="${COMP_CWORD}"
  local words=("${COMP_WORDS[@]:1}")
  COMPREPLY=( $(b __complete bash "$cword" -- "${words[@]}") )
}
complete -F _b_completion b
"""


def _zsh_completion_script() -> str:
    # See _bash_completion_script() for why `--` is required.
    return """#compdef b
_b_completion() {
  local -a words
  words=("${words[@]:2}")
  local cword=$((CURRENT-1))
  local -a out
  out=("${(@f)$(b __complete zsh "$cword" -- "${words[@]}")}")
  compadd -a out
}
compdef _b_completion b
"""


def _fish_completion_script() -> str:
    # `--` separates __complete's own positionals from the user's
    # words. Otherwise option-shaped words (`--as`, `--no-tmp`, ...)
    # get parsed at the parent level and `b` exits with
    # "unrecognized arguments".
    return """# homebase completion for fish
function __b_complete
    set -l tokens (commandline -opc)
    set -l args
    set -l i 2
    while test $i -le (count $tokens)
        set args $args $tokens[$i]
        set i (math $i + 1)
    end
    set -l cword (math (count $args) + 1)
    b __complete fish $cword -- $args
end

complete -c b -f -a '(__b_complete)'
"""
