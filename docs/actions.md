# Actions and Favorites (Reference)

Technical reference for `<base>/.homebase/config.yaml` action dispatch.

## Model

- `actions`: map `action_id -> action_def`.
- `favorites`: ordered hotbar entries and hotkeys; the active hotbar entry controls Enter on row.

Built-ins come from code (`BUILTIN_ACTIONS`) plus tab auto-registration
(`tab.<top>` / `tab.<top>.<child>`).

## Action Definition

Allowed on all actions:

| Field | Type | Meaning |
|---|---|---|
| `label` | str | Display label |
| `raycast` | bool/map | Opt into Raycast Cmd-K actions. `true` or `{ enabled: true, title: "..." }` |

Custom-only fields:

| Field | Type | Meaning |
|---|---|---|
| `kind` | `shell`/`filepicker`/`note` | Required for custom action |
| `scope` | `target`/`workspace` | Default `target` |
| `multi` | `joined`/`per_row` | `shell` dispatch mode |
| `view_scope` | list[str] | `active`/`archive` filter |

Kind-specific requirements:

| kind | Required | Scope |
|---|---|---|
| `shell` | `command` | `target` or `workspace` |
| `filepicker` | `list`, `command` | `target` only |
| `note` | `op: add_log` | `target` only |

## Dispatch Semantics

- `multi: joined` runs once and resolves list-form variables.
- `multi: per_row` runs once per selected row in current selection order.
- `filepicker` always does per-row list collection + one final command dispatch.
- `note` currently supports `add_log` only.

## Template Variables

Use `_q` variants in shell commands (`shlex.quote` style).

Example context used below:

- `base_dir=/Users/alex/base`
- selected row: `~/base/homebase` (`name=homebase`, `branch=main`)
- active view with 12 rows, 3 wip

Always available:

| Variable | Description | Example |
|---|---|---|
| `base_dir` | Absolute base workspace path. | `/Users/alex/base` |
| `base_dir_q` | Quoted `base_dir` for shell command use. | `'/Users/alex/base'` |
| `base_name` | Basename of `base_dir`. | `base` |
| `archive_dir` | Absolute archive path. | `/Users/alex/base/_archive` |
| `archive_dir_q` | Quoted `archive_dir`. | `'/Users/alex/base/_archive'` |
| `active_count` | Number of active (non-archived) rows. | `12` |
| `archive_count` | Number of archived rows. | `42` |
| `wip_count` | Number of rows with the wip flag. | `3` |
| `count` | Number of currently selected rows. | `2` |
| `view` | Current table view. | `active` |
| `filter` | Current filter expression text. | `#cli !git` |
| `filter_q` | Quoted filter expression. | `'#cli !git'` |
| `now` | Local datetime string. | `2026-05-10T14:21:33` |
| `now_iso` | ISO datetime string. | `2026-05-10T14:21:33+02:00` |
| `now_ts` | Unix timestamp integer string. | `1778415693` |
| `today` | Local date string. | `2026-05-10` |
| `user` | Current OS user. | `alex` |
| `home` | User home directory. | `/Users/alex` |
| `home_q` | Quoted home directory. | `'/Users/alex'` |

Per-row family (`multi: per_row`, filepicker `list`):

| Variable | Description | Example |
|---|---|---|
| `path` | Absolute project path for current row. | `/Users/alex/base/homebase` |
| `path_q` | Quoted `path`. | `'/Users/alex/base/homebase'` |
| `rel_path` | Project path relative to base dir. | `homebase` |
| `rel_path_q` | Quoted `rel_path`. | `'homebase'` |
| `name` | Row name (project directory name). | `homebase` |
| `name_q` | Quoted `name`. | `'homebase'` |
| `parent_path` | Parent directory absolute path. | `/Users/alex/base` |
| `parent_path_q` | Quoted `parent_path`. | `'/Users/alex/base'` |
| `branch` | Git branch, `-` if no repo. | `main` |
| `branch_q` | Quoted `branch`. | `'main'` |
| `dirty` | `*` when dirty, else empty. | `*` |
| `description` | `.base.yaml` description value. | `Terminal workspace manager` |
| `description_q` | Quoted `description`. | `'Terminal workspace manager'` |
| `tags` | Comma-separated tags list. | `cli,python` |
| `tags_space` | Space-separated tags list. | `cli python` |
| `tags_space_q` | Quoted space-separated tags. | `'cli python'` |
| `properties` | Comma-separated active property tokens. | `git,edt` |
| `suffix` | Row suffix (if present). | `tmp` |
| `wip` | WIP flag (`1`/`0`). | `1` |
| `archived` | Archived flag (`1`/`0`). | `0` |
| `packed` | Packed archive flag (`1`/`0`). | `0` |
| `created` | Local created date string. | `2026-05-01` |
| `created_iso` | ISO created datetime string. | `2026-05-01T10:11:12+02:00` |
| `created_ts` | Unix timestamp for created datetime. | `1777623072` |
| `modified` | Local last-modified date string. | `2026-05-10` |
| `modified_iso` | ISO last-modified datetime string. | `2026-05-10T13:00:00+02:00` |
| `modified_ts` | Unix timestamp for last-modified datetime. | `1778410800` |
| `active` | Local last-opened date string. | `2026-05-10` |
| `active_iso` | ISO last-opened datetime string. | `2026-05-10T09:12:01+02:00` |
| `active_ts` | Unix timestamp for last-opened datetime. | `1778397121` |
| `archived_at` | Local archived-at date string (or empty). | `` |
| `archived_at_iso` | ISO archived-at datetime string (or empty). | `` |
| `archived_at_ts` | Unix timestamp for archived-at datetime (`0` if not archived). | `0` |
| `size_bytes` | Total directory size in bytes. | `528482` |
| `size_human` | Human-readable directory size. | `516.1KB` |
| `note_path` | Resolved note path for row. | `/Users/alex/base/homebase/NOTES.md` |
| `note_path_q` | Quoted `note_path`. | `'/Users/alex/base/homebase/NOTES.md'` |

List-form family (`multi: joined`):

| Variable | Description | Example |
|---|---|---|
| `paths` | Space-joined absolute paths for all selected rows. | `/Users/alex/base/homebase /Users/alex/base/dotfiles` |
| `paths_q` | Safely quoted selected paths. | `'/Users/alex/base/homebase' '/Users/alex/base/dotfiles'` |
| `rel_paths` | Space-joined selected relative paths. | `homebase dotfiles` |
| `rel_paths_q` | Quoted selected relative paths. | `'homebase' 'dotfiles'` |
| `names` | Space-joined selected row names. | `homebase dotfiles` |
| `names_q` | Quoted selected row names. | `'homebase' 'dotfiles'` |

Filepicker family:

| Variable | Description | Example |
|---|---|---|
| `selection` | Raw selected item from picker output. | `/Users/alex/base/homebase/README.md` |
| `selection_q` | Quoted `selection` for command execution. | `'/Users/alex/base/homebase/README.md'` |

Validation rules:

- Unknown/unavailable variables fail config load.
- Variables are validated against action scope + dispatch mode.

## Raycast Integration

Raycast only exposes actions that opt in with `raycast`.

Project ordering:

```yaml
raycast:
  # name (default) or opened
  sort: opened
  secondary_info:
    - "{{ opened_ago }}"
    - "{{ tags_space }}"
```

`secondary_info` entries are rendered from cached row data and indexed as
Raycast search keywords. Useful variables:

| Variable | Notes |
| --- | --- |
| `opened_ago` / `active_ago` | Human last-opened text, e.g. `2 hours ago` |
| `tags_space` | Tags separated by spaces |
| `tags` | Tags separated by commas |
| `branch`, `dirty`, `description`, `properties_space`, `suffix` | Cached row fields |
| `created_ago`, `modified_ago`, `size_human` | Cached derived fields |

```yaml
actions:
  notes_create:
    raycast: true
  notes_open:
    raycast: true

  open_item_in_codium:
    kind: shell
    scope: target
    multi: joined
    command: 'codium {{ paths_q }}'
    raycast:
      enabled: true
      title: Open in Codium
```

Supported Raycast actions:

- Built-ins: `open_selected`, `notes_create`, `notes_open`
- Custom shell actions with `scope: target` or `scope: workspace`

Notes are contextual. Missing note file exposes `notes_create` if enabled;
existing note file exposes `notes_open` if enabled.

## Favorites (hotbar and hotkeys)

```yaml
favorites:
  - target: add_log_to_note
    favorite: true
    label: Log
    style:
      - bg_color: "#ffaaaa"
        when: "!rm"
  - target: refresh_cache
    hotkey: ctrl+alt+r
```

- `target`: action id. Required.
- `favorite: true`: show it. Only target-scope favorites show on the hotbar;
  others show in the Favorites list.
- `hotkey`: bind a key. Keys are unique. Built-in and reserved keys are
  rejected (`b help hotkeys`).
- `label`: optional. Without it `open_selected` follows the open mode, e.g.
  `Open (herdr)`.
- `style`: optional rules:
  - `when` uses the same query/filter language as the main query input.
  - Rules are evaluated against the currently selected row.
  - `bg_color` must be `#RRGGBB`.
  - `fg_color` must be `#RRGGBB`.
  - `bold`, `underline`, `italic` are supported.
  - If multiple rules match, the last matching rule wins.

Use-cases:

```yaml
favorites:
  - target: add_log_to_note
    favorite: true
    label: Log
    style:
      - bg_color: "#ffaaaa"
        fg_color: "#2d0a0a"
        bold: true
        when: "!rm"

  - target: open_selected
    favorite: true
    style:
      - bg_color: "#c8f7db"
        fg_color: "#10331f"
        when: "!tmx"

  - target: review_meta
    favorite: true
    label: review meta
    style:
      - bg_color: "#ffe2e2"
        fg_color: "#6b1111"
        bold: true
        underline: true
        when: "!e"

  - target: archive
    favorite: true
    style:
      - bg_color: "#fff2cf"
        fg_color: "#5e4300"
        when: "#wip"
      - bg_color: "#ece7ff"
        fg_color: "#322a6d"
        italic: true
        when: ".tmp"
```

`when` reminders:

- `!rm` means property `rm` is present (not negation).
- `#tag` matches tag.
- `.tmp` matches suffix.
- full expressions are valid (`#wip OR !e`, `(!rm #docs)`).

## Tab Actions

Auto-registered:

- `tab.selected`, `tab.info`, `tab.settings`
- `tab.selected.overview`, `tab.info.events`, ...

`tab.*` actions dispatch side-panel navigation and show in the Favorites list, not on the hotbar.

## Discoverability

- CLI: `b help actions [--source builtin|config|overridden] [--bound bound|unbound] [--view active|archive]`
- TUI: `Info > Stats and context` shows live context variable resolution.
