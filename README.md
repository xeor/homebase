# homebase

Personal project workspace TUI + CLI. The `b` (or `homebase`) command
opens a textual UI over a directory of projects, with archive,
filtering, tagging, and tmux / herdr integration.

[Screenshots](docs/screenshots.md)

## What this solves and "the why"

I got many projects, you got many projects. They are scattered around your computer.
You use tmux with multiple tabs, maybe a notes-application to open additional notes about the project.
It is a "home" project, and a "programming". But you can't have it in two folders...

Feel the pain?

Over the years I have tried a lot of solutions to just manage your mess, your projects, your failings, your WIP's, your life.
* Scattered around where your system wants it doesnt work. What even is a `Document` anyway...
* Put everything in `~/data` in a hierarky is better. But you won't find stuff easiely after a while.
* Do as a friend and put everything flat in `random_crap`.. Kinda works with the first 5 things, but then what..?

So... In the day of AI, I wanted to create my dream-tool to solve this problem.
Yes it is vibe-coded, but the ideas and architecture are human.
I've been deep-thinking about this project for a while. Fixing every bug I can find. Making it the tool I really want.

The AI-discipline:

- **Tests as the safety net** — well over 1000 tests in the suite. Every change
  runs `uv run pytest` and `uv run ruff check` before it lands.
- **Explicit conventions** — `AGENTS.md` pins layering, error
  handling, and file placement rules; the AI reads it each session.
- **No autonomous git or destructive actions** — commits, pushes,
  force-pushes, `rm -rf` need an explicit ask.
- **Iteration, not generation** — directed prompts, manual diff
  review, smoke test against the real workspace, then next change.
- **TODO-md's on big changes** - When doing big changes or a new major function
  a TODO-*.md is made and iterated over till it looks good. A todo.md usually
  ends up around 800 lines of details before the AI starts working on it.

`uv sync && uv run pytest` reproduces the green state from any
checkout.

## Quickstart

```sh
uv tool install git+https://github.com/xeor/homebase.git
b setup
b
```

Update to latest from GitHub:

```sh
uv tool upgrade homebase
# if needed, force reinstall from git source:
uv tool install --reinstall git+https://github.com/xeor/homebase.git
b setup
```

Base folder defaults to `~/base`. Override with `--base-folder` or
`BASE_FOLDER=/path uv run b ...`.

`b setup` validates environment wiring and can install/fix shell completion
for the active shell (`bash`, `zsh`, `fish`).

`homebase` and `b` are interchangeable; both resolve to
`homebase.cli:entrypoint`.

## Optional integrations

`integrations/` contains standalone companion projects. They live in
this repository so they can share Homebase context during development,
but they are optional and are not part of the main `homebase` package,
runtime dependencies, build, or QA pipeline.

- `integrations/raycast/`: Raycast extension for project search/opening
  (herdr spaces or `b open`) and enabled action dispatch. It reads the
  project list `b daemon` keeps in `.homebase/runtime/raycast.json` and
  shells out to `b integration raycast ...` for the rest. It has its own `package.json` and
  Raycast build/lint commands.
- `integrations/browser-tab-sync/`: browser tab-group desired-state
  tool. It has a standalone Python CLI/native host under `cli/`, a
  standalone WXT browser extension under `extension/`, and its own
  schemas/docs/tooling.

Do not treat integrations as Homebase internals. Main `src/homebase/`
code must not import from `integrations/`, and integration dependencies
must stay in their own manifests.

See [`docs/integrations.md`](docs/integrations.md) for the single
top-level integration overview and per-project commands.

## Mise tasks

Root tasks cover Homebase only:

```sh
mise run setup
mise run tui
mise run test
mise run lint
mise run typecheck
mise run imports
mise run build
mise run qa
mise run deploy
```

Integration task manifests are project-local. Mise also shows inherited
root tasks while the integration lives inside this monorepo.

```sh
cd integrations/raycast && mise tasks ls
cd integrations/browser-tab-sync && mise tasks ls
```

## Common Commands

```sh
uv run b                   # interactive TUI
uv run b version           # print version
uv run b ls                # fast cache-backed project list (names only)
uv run b ls -l             # long format (modified / size / tags)
uv run b ls '#work'        # filter (same syntax as the TUI's QUERY input)
uv run b ls --git          # re-probe git + show BRANCH column (slower)
uv run b ls --archived     # list archived projects
uv run b help              # full subcommand list
uv run b daemon            # keep the cache fresh for every b (status screen)
uv run b --open-mode shell_cd  # this run opens in the current shell, whatever open_mode says
uv run b --clear-query         # start with an empty search instead of the last one
uv run b new               # new-project wizard
uv run b archive mv .      # archive current dir
uv run b benchmark run # synthetic perf bench
uv run b example generate --path /tmp/demo  # throwaway demo base
uv run b new --as tmp            # quick-create from a configured source
uv run b new --as tmp --dry-run  # preview the plan, no changes
uv run b completion bash > ~/.local/share/bash-completion/completions/b
uv run b completion zsh > ~/.zfunc/_b
uv run b completion fish > ~/.config/fish/completions/b.fish
```

Shell completion:

- `b completion bash|zsh|fish` prints a completion script for that shell.
- Dynamic completion offers source keys (`b new --as <tab>`),
  templates (`b new --template <tab>`), and project names
  (`b cd <tab>`, `b rm <tab>`).

## Demo / example workspace

```sh
b example generate --path /tmp/demo
BASE_FOLDER=/tmp/demo b
```

Generates a throwaway base folder full of random projects, git
repos, worktrees, and an archive — plus a showcase `.homebase/config.yaml`.
For screenshots, trying things out, demos. See [`docs/example.md`](docs/example.md).

## Worktrees

`b` treats every `git worktree` as a first-class project sibling under
`<base>/<parent>-<sanitised-branch>/`. The `worktree:` block in
`.base.yaml` keeps the pointers self-describing, and `git worktree
repair` is called on rename/archive so the parent's admin entry stays
in sync. Filters `:repo=<name>` (umbrella) and `:worktree-of=<name>`
(strict) narrow to a family. If pointers drift (manual moves, packed
archives, relocated base), run `b fix-worktrees [--apply]`; `b health` shows what is wrong.

```sh
uv run b new featx --as worktree --from foo
uv run b new featx                # inside <base>/foo/repo, auto-detects
uv run b deworktree foo-featx     # detach into a standalone clone
uv run b fix-worktrees --apply    # audit + repair pointers
```

The worktree shortcut for `b new <input>` only fires when `<input>` is
a **bare token** (no `/`, no `\`). A trailing slash or any path-shaped
input is the user's explicit "this is a folder" hint and never makes a
worktree: an existing folder is moved in, a relative path that does not
exist gives an empty project - see [`b new` input shapes](#b-new-input-shapes).

## Health

```sh
b health          # worktrees + .base.yaml of every active project, with a fix per issue
b health --json   # {ok, counts: {error, warning, note}, issues: [{kind, path, detail, fix, auto_fix, ...}]}
```

Read-only. Exit 0 = healthy, 1 = errors or warnings; notes (a live git worktree
homebase does not manage) never fail. `b fix-worktrees --apply` repairs the issues
marked `auto`. To drop an old broken worktree instead of repairing it:

```sh
b rm <base>/foo-old        # asks first; deletes uncommitted and untracked files too
b fix-worktrees --apply    # clears git's leftover entry
git -C <base>/foo/repo branch -d old   # optional: the branch and its commits are kept
```

A live worktree outside homebase (a note, typically left by an agent):

```sh
git -C <base>/foo/repo worktree remove <path>              # refuses if it has changes
rm -rf <path> && git -C <base>/foo/repo worktree prune     # by hand; deletes changes too
```

`b daemon` runs the same check every `DAEMON_HEALTH_S`; the TUI does not
show it.

## Shell integration (parent-shell cd handoff)

Commands like `b cd <name>`, `b new --cd`, and the post-action cleanup
of `b rm` / `b archive` need to land you in a directory once they're
done. A bare binary can't change the parent shell's cwd, so by default
`b` execs a fresh sub-shell at the target — which means when you
eventually `exit` that sub-shell you're back in the (possibly deleted)
original cwd.

Install the small wrapper function once and the binary will instead
hand the cwd off to your existing shell via a temp file (env var
`HOMEBASE_CD_FILE`). Same pattern as `zoxide`, `direnv`, `pyenv`.

Easiest path — let `b setup` detect what's missing and offer to
install both completion and the wrapper interactively:

```sh
b setup
```

Manual install (if you'd rather):

```sh
# bash
b shell-init bash > ~/.local/share/homebase/shell-init.bash
echo '[ -f "$HOME/.local/share/homebase/shell-init.bash" ] && . "$HOME/.local/share/homebase/shell-init.bash"  # homebase shell integration' >> ~/.bashrc

# zsh
b shell-init zsh > ~/.local/share/homebase/shell-init.zsh
echo '[ -f "$HOME/.local/share/homebase/shell-init.zsh" ] && . "$HOME/.local/share/homebase/shell-init.zsh"  # homebase shell integration' >> ~/.zshrc

# fish (conf.d/ is auto-sourced — no rc edit needed)
b shell-init fish > ~/.config/fish/conf.d/b.fish
```

Open a **new** shell after install. After that, `b cd foo`,
`b new myproj`, the post-action cleanup of `b rm` / `b archive`, etc.
all `cd` your existing shell — no sub-shell, no
`getcwd: cannot access parent directories` errors on the next prompt.

If you don't install the wrapper, the previous sub-shell behavior is
still the fallback, plus a stderr hint pointing at
`b shell-init`. Set `HOMEBASE_QUIET_FALLBACK=1` to silence that hint
when you've made an informed decision to keep the sub-shell.

> If you installed `b` via `uv tool install ...`, remember to
> `uv tool install --reinstall --editable .` (or
> `uv tool upgrade homebase`) after pulling new code — the installed
> binary is a snapshot. A stale binary won't know about
> `HOMEBASE_CD_FILE` and will keep opening sub-shells even with the
> wrapper installed.

## Validation

```sh
uv run pytest                # full suite
uv run pytest -x --tb=short  # stop at first failure
uv run pytest tests/test_archive_io.py  # one file
```

### Lint

```sh
uv run ruff check src/homebase/ tests/
uv run ruff check --fix src/homebase/ tests/  # auto-fix imports/order
```

### Local Dev

```sh
uv sync                       # install with dev extras
uv run python -m homebase ls
```

## Debugging a slow start

`b --startup-trace` appends timestamped marks for each start-up step to
`~/.local/state/homebase/startup-trace.log` (pass a path to write somewhere else, or
export `HOMEBASE_STARTUP_TRACE`):

```sh
b --startup-trace            # default log path
b --startup-trace /tmp/b.log # or a path of your own
```

```
--- pid=5670 start=2026-11-11T13:11:20.415 args=(none)
    +  0.130s  (+0.130s)  python interpreter    <- exec + interpreter boot
    +  1.191s  (+1.061s)  imports: ui (textual) <- textual, rich, widget tree
    +  1.230s  (+0.011s)  args parsed
    +  1.243s  (+0.007s)  config loaded
    +  1.304s  (+0.025s)  cache rows read       <- sqlite, waits for the owner's lock
    +  1.400s  (+0.007s)  tmux/herdr context registered
    +  1.411s  (+0.011s)  side built
    +  1.503s  (+0.080s)  ui first paint        <- TUI on screen
    +  1.557s  (+0.011s)  after paint: pane probe
    +  1.603s  (+0.046s)  ui settled
```

The marks cover every step that leaves the process or touches the disk, so a slow start
points at one line: module loading, the cache read, the tmux/herdr round-trips, the first
render, or the steps queued for after the first paint.

Whoever starts `b` can export `HOMEBASE_STARTUP_EPOCH` (unix seconds, e.g.
`perl -MTime::HiRes=time -e 'printf "%.3f", time'`) and the marks are measured from that
moment instead of from the start of the Python process, so the time spent in the terminal
and shell before `b` ran shows up in the first mark. Everything the run starts itself (the
daemon, a nested `b`) inherits the trace, and other tools can append their own
`    +  1.234s  label` lines to the same log to get one timeline for the whole chain.

`b --debug-timers` is the other half: it records timings of instrumented operations
(opening a project in tmux from outside tmux, terminal focus) to `<base>/.homebase/debug-timers.jsonl`.

## Cache owner and daemon

One process per base owns background cache work (full rescans, reconcile and
git status sweeps): `b daemon` while it runs, else the first TUI that takes
`runtime/cache-owner.lock`. Every other `b` only reads the cache, writes rows for the
user's own actions (create, rename, tag, ...), asks the owner for a rescan through
`runtime/cache-refresh.request`, and reloads rows after each owner rescan. A TUI owner
hands over to a daemon as soon as it sees the daemon's heartbeat.

`b daemon` rescans when the last full scan is older than `CACHE_MAX_AGE_S`, when a
top-level dir appears/disappears, or on request, and runs the `b health` check. One per base.
In a terminal it shows a status screen with one panel per subject: Daemon (role, what it
does now, uptime, version), Process (CPU, memory, threads), Project cache (rows, database
size, last and next scan with how long the last one took, health), Start-up speed
(how many files the daemon keeps warm, how large they are, when the last warm-up ran and
how long it took, how many warm-ups found the files cold) and Open b windows, plus the log
(`r` rescan now, `w` health check now, `q` quit). A second
`b daemon` shows the running one read-only. `--plain` (or no terminal) logs to stdout
instead; `b daemon --once` does one rescan and exits.

The daemon also keeps the start-up warm. A TUI start imports ~750 module files, and on a
machine with real-time anti-virus scanning those are all rescanned once they have fallen
out of the file cache, which is why the first `b` after an idle period can take seconds
on imports while the next one is fast (measured: 3.35 s cold against 0.54 s warm). Every
`DAEMON_STARTUP_WARM_S` the daemon re-reads the same files in a background thread, so it
pays that cost instead of the user. Each TUI start records its own module files in
`~/.local/state/homebase/startup-files.txt` for the daemon to read, since the daemon
never imports the TUI itself. Warm passes are silent; a pass that takes a second or more
is logged, which shows how often the cache really went cold.

## Runtime Files

Homebase runtime state/config files live in `<base>/.homebase/`.

- `config.yaml`: global runtime config (`properties`, `new.sources`, `filters`, `favorites`, `open_mode`, etc.)
- `ui-state.json`: view, sort, query, open tabs and cursor position of the TUI
- `cache.sqlite3`: primary sqlite cache for rows/opened timestamps/reconcile state, plus each packed archive's metadata so new processes skip unpacking
- `runtime/daemon.json`: `b daemon` heartbeat; `runtime/daemon.lock` keeps it single-instance
- `runtime/cache-owner.lock`: held by the process that owns background cache work (pid and role inside)
- `runtime/raycast.json`: project list for the Raycast extension, kept fresh by `b daemon`
- `runtime/clients/<pid>.json`: one per running `b` TUI, listed by `b daemon`
- `benchmark.yaml`: benchmark run history written by `b benchmark run`
- `test.yaml`: synthetic test-suite history written by `b test`
- `regression-test.yaml`: regression run reports written by `b test regression`
- `nested-discovery.yaml`: optional nested-marker discovery report written by `b utils opt-in-nested-discovery`

Setup creates the directory:

```sh
b setup
```

## Architecture (Brief)

Source layout (one subpackage per domain):

```
src/homebase/
├── cli/         # argparse parser, dispatcher, main()
├── core/        # constants, models, primitives (no internal deps)
├── config/      # global config, prefs, property defs, open_mode
├── archive/     # tar pack/unpack, move, restore
├── cache/       # sqlite cache, reconcile usage, queue
├── metadata/    # .base.yaml read/write, property detection
├── tmux/        # tmux core / commands / flow
├── herdr/       # herdr socket client / panes / open modes
├── filter/      # filter engine + tag index
├── notes/       # markdown note-edit primitives
├── hooks/       # hook config, runtime, loader, bundled hooks
├── workspace/   # discovery, project rows, benchmark, regression
├── commands/    # CLI command handlers
└── ui/          # textual TUI (app, runtime, widgets, context, …)
    ├── screens/   modal screens
    ├── table/     project table + nav + view state
    ├── side/      side panel content + tabs + settings
    ├── sync/      cache refresh, reconcile, git refresh, pane probe
    ├── actions/   action items, bulk ops, tag/wip/project actions
    └── query/     filter input edit + key input + selection events
```

Layering rule (imports go inward only): `core/` ⇽ nothing; `config/`
⇽ `core/`; `notes/` ⇽ `core/`; `cache/`, `metadata/`, `archive/`, `tmux/`,
`herdr/`, `filter/` ⇽ `core/`, `config/`; `hooks/` ⇽ those two and `metadata/`;
`workspace/`, `commands/` ⇽ those; `ui/` ⇽
everything; `cli/` ⇽ everything.

See `AGENTS.md` for the full architecture rules and conventions.

## Configuration

Global config file: `<base>/.homebase/config.yaml`

References:

- `docs/actions.md`
- `docs/hooks.md`
- `docs/kitchen-sink-config.md`
- `docs/example.md`

Most used top-level sections:

- `archive`
- `filters`
- `properties`
- `tag_rules`
- `cache_profile`
- `new`
- `open_mode`
- `tmux_focus`
- `notes`
- `reconcile`
- `table`
- `files_view`
- `suffixes`
- `wip`
- `actions`
- `favorites`
- `raycast`
- `hooks`
- `state`

### Open Mode

What Enter in the TUI and `b open` do, in `<base>/.homebase/config.yaml`
(one run only: `b --open-mode <profile>`):

```yaml
open_mode:
  profile: herdr_workspace_load
```

| Behavior | tmux | herdr |
|---|---|---|
| Always open new | `tmux_tab` | `herdr_tab` |
| Goto existing pane, else new tab | `tmux_tab_load` | `herdr_tab_goto` |
| Goto existing pane, else new workspace | - | `herdr_workspace` |
| Goto existing pane, else new + saved layout | `tmux_tab_load_or_goto` | `herdr_workspace_load` |

`shell_cd` (default) uses neither: exit `b` and cd to the project.

| | tmux | herdr |
|---|---|---|
| Layout file | `.tmuxp.yaml` | `.base-state/herdr-layout.json` |
| Save / load | `b tmux save` / `b tmux load` | `b herdr save` / `b herdr load` |
| Commands in a loaded layout | run by tmuxp | typed, not run |
| Target from outside | `open_mode.tmux_session`, `--tmux-session` | `$HERDR_SOCKET_PATH`, else the default socket |
| Brings the terminal app to front (macOS) | yes, `tmux_focus.method` | no |
| Pane query types | `tmux_open_panes`, `tmux_editor_commands` | `herdr_open_panes`, `herdr_editor_commands` |

`open_panes` and `editor_commands` match both. Layout files are not
converted between the two.

#### tmux

Tmux profiles can be used from a terminal that is not itself inside
tmux. If exactly one discoverable tmux session is running, Homebase
uses it. If multiple sessions or tmux sockets are active, set
`open_mode.tmux_session` or pass:

```sh
b --tmux-session main
b --tmux-session main open my-project
```

#### herdr

The `herdr_*` profiles open projects in [herdr](https://herdr.dev)
over its socket API (`$HERDR_SOCKET_PATH`, else
`~/.config/herdr/herdr.sock`):

- New tabs open in the current workspace; new workspaces are named after
  the project.
- `herdr_workspace_load` without a usable layout file opens a plain
  workspace and says why.

They work from inside herdr and from a plain terminal while herdr runs.
Without a herdr server they fall back to `shell_cd`. herdr panes also
feed the pane count and the pane query types below.

```sh
b --open-mode herdr_workspace
```

Project layout: all tabs of a project's herdr space (splits, ratios,
cwd relative to the project, the command in each pane) in
`<project>/.base-state/herdr-layout.json`. Loading adds the saved tabs
and types each command without running it; in a fresh space (1 tab,
1 pane) the start tab is closed afterwards.

```sh
b herdr save                # current space (--workspace <id>, --all)
b herdr load [dir]          # into the current space
b herdr load --ask [dir]    # shell hook: fresh, never asked space only, after a yes
```

`save` skips a space whose layout file exists until it was asked
(`load --ask`, state in `~/.local/state/homebase/herdr-layout/`), while
a load runs, and when the layout is trivial (one pane, nothing running).
The replaced file is kept as `herdr-layout.prev.json`.

#### macOS: faster window activation (optional)

When `b open` or Enter in the TUI uses a tmux profile from outside tmux on
macOS, after switching to the right tmux window it also has to bring the terminal app itself to the
front. By default this goes through `osascript` (AppleScript), which
works everywhere but pays a real, measurable cost (process spawn +
AppleScript compile) every time.

Installing the optional `pyobjc-framework-Cocoa` dependency lets it use
a direct Cocoa call instead — no subprocess, no AppleScript — which is
noticeably faster. It's entirely optional: without it, homebase
automatically falls back to the `osascript` path, just slower. Not
applicable on Linux (this whole step is macOS-only either way).

Check current status and install it interactively:

```sh
b setup
```

`b setup` reports whether it's installed and, if not, will install it
when selected (it's opt-in - not selected by default). It reinstalls `b`
the way it was installed with the package added, so it survives upgrades;
`b setup` shows the exact command. Only for an unknown install method it
runs:

```sh
uv pip install --python <the exact interpreter b runs on> pyobjc-framework-Cocoa
```

This installs straight into the same venv `b` itself runs from — never
system-wide, no `--system` flag. If you're working from a checkout of
this repo with `uv run b`, the equivalent manual command is simply:

```sh
cd /path/to/homebase  # wherever this repo lives
uv pip install pyobjc-framework-Cocoa
```

`uv pip install` without `--python` auto-targets `./.venv` from the
current directory. Don't pass a `.resolve()`d interpreter path by
hand — a venv's `bin/python3` is a symlink chain that resolves out to
the base interpreter (e.g. Homebrew's python), which has no venv of
its own, and `uv pip install --python` on that path fails with "no
virtual environment found".

### Property Config

`properties` is a token-keyed map in `.homebase/config.yaml`.

Each property entry must define exactly one detector:

- `file-exists`
- `dir-exists`
- `path-exists`
- `queries`

Example:

```yaml
properties:
  GIT:
    label: Git
    dir-exists: [.git]

  ACT:
    label: open pane
    cache_ttl_s: 3
    queries:
      - type: open_panes

  EDT:
    label: editor active for project
    cache_ttl_s: 8
    queries:
      - type: editor_commands
        commands: [code, code-insiders, codium, cursor, zed, nvim, vim]
      - type: sqlite_recent_paths
        db_path: "~/Library/Application Support/VSCodium/User/globalStorage/state.vscdb"
        table: ItemTable
        value_column: value
        where_like: "%file://%"
```

Query types currently supported:

- `open_panes`: a tmux or herdr pane is in the project
- `editor_commands`: a tmux or herdr pane in the project runs one of `commands`
  (for herdr panes the command is the detected agent, else the foreground process)
- `tmux_open_panes`, `tmux_editor_commands`: tmux panes only
- `herdr_open_panes`, `herdr_editor_commands`: herdr panes only
- `sqlite_recent_paths`

### Full Config Example

`<base>/.homebase/config.yaml` example with the most used top-level areas:

For a maintained kitchen-sink version you can copy from:

- `docs/kitchen-sink-config.md`

```yaml
# Archive behavior
archive:
  timezone: Europe/Oslo

# Saved/named filters used by query bar
filters:
  saved:
    - "#wip"
    - ":tags=0"
  named:
    hot: "#cli OR #api"
    fresh: ":modified=@-7d"

# Dynamic property detectors
properties:
  GIT:
    label: Git repo
    color: "#87afff"
    dir-exists: [.git]

  ACT:
    label: active pane
    color: "#ffb86c"
    cache_ttl_s: 3
    queries:
      - type: tmux_open_panes

  EDT:
    label: editor active
    color: "#7fd1ae"
    queries:
      - type: tmux_editor_commands
        commands: [code, codium, cursor, zed, nvim, vim]

  RECENT:
    label: recent in sqlite
    color: "#c7a8ff"
    queries:
      - type: sqlite_recent_paths
        db_path: "~/Library/Application Support/VSCodium/User/globalStorage/state.vscdb"
        table: ItemTable
        value_column: value
        where_like: "%file://%"

# Per-view cache profile presets + property binding
cache_profile:
  all:
    pri-2:
      update_interval_s: 10
      update_batch_size: 16
      update_priority: 40
      cache_mode: ttl
      cache_ttl_s: 30
  archive:
    pri-2:
      cache_ttl_s: 120

# `b new` defaults + custom child sources. See
# docs/kitchen-sink-config.md for the full option reference.
new:
  sources:
    tmp:
      parent: empty
      timestamp: true       # YYYY-MM-DD_ prefix
      tmp: true             # .tmp suffix
      ts-name: true         # auto-name as YYYYMMDD-HHMMSS
      tags: [scratch]
    py:
      parent: empty
      template: python
      open: true
      tags: [python]

# Open behavior profile.
open_mode:
  profile: shell_cd
  # Optional when using a tmux profile outside tmux. If multiple tmux
  # sessions or sockets are active, set this or pass
  # `b --tmux-session <name-or-id>`.
  # tmux_session: main

# Notes integration
notes:
  path_template: "{{ PROJECT_PATH }}/NOTES.md"
  open_command: "${EDITOR:-vi} {{ NOTE_PATH_Q }}"
  create_command: "mkdir -p \"$(dirname {{ NOTE_PATH_Q }})\" && touch {{ NOTE_PATH_Q }} && ${EDITOR:-vi} {{ NOTE_PATH_Q }}"

# Reconcile tuning
reconcile:
  active:
    batch_size: 12
  archive:
    batch_size: 8

# UI table behavior/settings
table:
  behavior:
    pin_wip_top: false
    side_width_pct: 33
  columns:
    active:
      - { id: name, width: 28, enabled: true }
      - { id: git, width: 14, enabled: true }
    archive:
      - { id: name, width: 28, enabled: true }
      - { id: archived_at, width: 14, enabled: true }

# WIP symbols: what the terminal sends for the hotkey of each WIP slot
wip:
  hotkeys:
    1: "©"
    2: "™"

# Additional suffixes and file-view excludes
suffixes: [tmp, fork]
files_view:
  exclude_patterns:
    - "*.min.js"
    - "node_modules/**"

# Actions + bindings
actions:
  open_item_in_codium:
    kind: shell
    scope: target
    multi: joined
    command: 'codium {{ paths_q }}'

  add_log_to_note:
    kind: note
    scope: target
    op: add_log

# Hotbar slots and hotkeys
favorites:
  - { target: open_selected, favorite: true }
  - { target: add_log_to_note, favorite: true }
  - { target: open_item_in_codium, hotkey: alt+v }

# UI state on the first start (optional); after that see ui-state.json
state:
  view: active
  sort: last
  side_main: selected
  side_selected: overview
  side_info: events
  side_settings: table
```

## Advanced: `b new` and custom sources

Single entry point for creating projects. CLI:

```sh
b new                                # interactive TUI
b new <input>                        # bare-name / path / URL — auto-detected
b new <input> <name>                 # explicit folder name override
b new --as <child-key>               # use a configured child source
b new --empty | --local | --git | --download | --downloaded | --worktree
                                     # force a built-in source
```

Built-in sources (auto-detected from `<input>`):

| Source       | Detected from                       | Action                                              |
|--------------|-------------------------------------|-----------------------------------------------------|
| `empty`      | bare token (`myproj`)               | mkdir + marker                                      |
| `local`      | existing path (`./x`, `/abs`, `~/x`, `x/`) | move existing dir into base                         |
| `worktree`   | bare token while cwd is anywhere inside `<base>/<proj>/` and the project has a git repo | `git worktree add` of that repo |
| `git`        | URL with `.git` / SSH / forge adapter says clone | `git clone` into `<name>/repo/`           |
| `download`   | file URL on a known forge (github blob, gitlab/gitea raw, ...) or any other non-git URL | fetch file into `<name>/`        |
| `downloaded` | only via `--downloaded` flag        | interactively pick a recent file from `~/Downloads` |

### `b new` input shapes

The trailing slash matters. From inside `<base>/foo/repo/`:

```sh
b new featx       # bare token  -> worktree of foo on branch `featx`
                  #                creates <base>/foo-featx/repo/
b new featx/      # trailing /   -> local move of ./featx into a new
                  #                sibling project <base>/featx/
b new ./featx     # path-shaped  -> same as featx/
b new /abs/dir    # absolute path -> local move of /abs/dir into <base>/dir/
b new https://… # URL         -> git clone or download (see table)
```

Same rules apply when cwd is anywhere else — minus the worktree row,
which only fires when the enclosing base project has a `.git` repo.
The path-shaped routes are unchanged; only the bare-token shape gets
the worktree shortcut.

Override the auto-detect with `--as <source>` or one of the explicit
flags (`--empty`, `--local`, `--git`, `--download`, `--downloaded`,
`--worktree --from <parent>`).

Full option reference (all of these can be set per-source under
`new.sources.<key>` in the config **and** overridden on the CLI as
`--<key>`; `--no-<key>` exists for `tmp`, `timestamp`, `open` and
`confirm`): see
[`docs/kitchen-sink-config.md`](docs/kitchen-sink-config.md) — the
`new:` block there documents every option inline with examples for
ts-name, alpha-name, archive, post-commands, child inheritance, etc.

Short option list (one line each):

- `tmp` / `--tmp` — append `.tmp` to folder name.
- `timestamp` / `--timestamp` — prepend `YYYY-MM-DD_` to folder name.
- `ts-name` / `--ts-name` — when no name is given, use `YYYYMMDD-HHMMSS`.
- `alpha-name` / `--alpha-name` — when no name is given, pick the next
  free `a`, `b`, …, `aa`, `ab`, …
- `open` / `--open` (CLI alias: `--cd`) - spawn a shell in the new
  project on success. Default: true. Pass `--no-open` to stay where
  you were.
- `confirm` / `--confirm` — print plan + ask before applying.
- `archive` / `--archive` — land under `_archive/<year>/<date>_<name>/`.
- `tags` / `--tag <t>` (repeatable) — initial tags written to `.base.yaml`.
- `template` / `--template <key>` — copier template under
  `<base>/.copier/<key>/` (`empty` source only).
- `post` / `--post <cmd>` (repeatable) - shell commands shown in the plan
  (`--dry-run`, `--confirm`); not run yet.

Examples:

```sh
b new myproj                                  # empty project
b new myproj --tmp --timestamp                # 2026-05-14_myproj.tmp
b new --as tmp                                # ts-name based scratch
b new --as alpha                              # next free a/b/c/…
b new https://github.com/x/repo               # git clone
b new https://github.com/x/repo/blob/main/README.md
                                              # downloads the raw file
b new ./existing                              # move into base
b new existing/                               # same; trailing / = folder
b new featx     # inside <base>/foo/repo     # worktree of foo @ featx
b new --downloaded                            # picker over ~/Downloads
b new myproj --archive                        # lands under _archive/…
```

## Advanced: Actions and Bindings

Actions are configured in `<base>/.homebase/config.yaml` with two sections:

- `actions`: definitions (built-in overrides and custom actions)
- `favorites`: ordered list of `target` (action id or `tab.*`), each with
  `favorite: true` (hotbar slot, cycle with `ctrl+@`, run with Enter),
  `hotkey`, or both

Minimal example:

```yaml
actions:
  archive: { label: Archive now }

  open_item_in_codium:
    kind: shell
    scope: target
    multi: joined
    command: 'codium {{ paths_q }}'
    raycast:
      enabled: true
      title: Open in Codium

  notes_create:
    raycast: true

  notes_open:
    raycast: true

  open_in_daisydisk:
    kind: shell
    scope: target
    multi: per_row
    command: 'open -n -a DaisyDisk {{ path_q }}'

  open_base_in_editor:
    kind: shell
    scope: workspace
    command: '$EDITOR {{ base_dir_q }}'

  pick_markdown:
    kind: filepicker
    scope: target
    list: 'find {{ path_q }} -type f -name "*.md"'
    command: 'codium {{ selection_q }}'

  add_log_to_note:
    kind: note
    scope: target
    op: add_log

favorites:
  - { target: open_selected, favorite: true }
  - { target: notes_create, favorite: true }
  - { target: open_item_in_codium, favorite: true, label: codium, hotkey: f5 }
  - { target: refresh_cache, hotkey: ctrl+alt+r }
  - { target: tab.info.events, hotkey: ctrl+alt+l }
```

Behavior notes:

- `scope`: `target` | `workspace` (`tab` is only for the built-in `tab.*` actions)
- `multi`: `joined` (one run with list vars like `paths_q`) or `per_row` (one run per selected row with `path_q`)
- `_q` variables are shell-quoted and should be used in `command`/`list`
- `kind: filepicker` collects candidates per selected row, merges, then executes once on selected candidate
- only `scope: target` favorites show on the hotbar; the others show in the Favorites list
- without a `label`, `open_selected` shows where the open mode opens: `Open (herdr)`,
  `Open (tmux)` or `Open (shell)`
- `per_row` execution order is current selection order (top to bottom)

Technical reference (full schema, variable matrix, dispatch rules):

- `docs/actions.md`
- `docs/kitchen-sink-config.md`

## Packaging

Build sdist + wheel:

```sh
uv build                       # writes dist/homebase-*.tar.gz + .whl
ls dist/
```

Install from a built wheel:

```sh
uv pip install dist/homebase-*-py3-none-any.whl
b help
```

Install from GitHub:

```sh
uv pip install git+https://github.com/xeor/homebase.git
```

## Versioning

Semver (`MAJOR.MINOR.PATCH`). `[project].version` in `pyproject.toml`
is the single source of truth — everything else reads it at runtime,
nothing else is hand-edited.

```sh
b version              # "homebase <version>"
```

The version also shows up in the TUI under `info > global`.

Releasing:

```sh
mise run deploy
```

Opens `lazygit` to review/stage/commit working changes, then on exit
asks for a bump (`major`/`minor`/`patch`/`none`), updates
`pyproject.toml`, shells out to `claude` to draft a `CHANGELOG.md`
entry from the commits since the previous version tag, shows it for
review/edit, then commits the bump and tags `vX.Y.Z` on confirmation.
`CHANGELOG.md` headings are `## <version> - <date>` and the file is
kept free of em/en-dashes. Never pushes — `git push && git push
--tags` is on you.

## Repository Layout

```
pyproject.toml      # build config (hatchling), deps, scripts, ruff, pytest
mise.toml           # Homebase-only task runner config
src/homebase/       # package
tests/              # pytest scaffold
scripts/            # standalone maintenance scripts (e.g. release flow)
docs/               # technical reference docs
integrations/       # optional standalone companion projects
CHANGELOG.md        # per-release notes, newest first
README.md           # this file
AGENTS.md           # AI agent rules + project conventions
```
