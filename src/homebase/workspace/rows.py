from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..archive import ops as archive_ops
from ..cache import queue as queue_utils
from ..cache.api import (
    cache_load_git_info,
    cache_load_opened_map,
    cache_load_packed_meta,
    cache_save_git_info,
    cache_save_packed_meta,
)
from ..core import utils as core_utils
from ..core.constants import (
    ARCHIVE_DIR_NAME,
    ARCHIVE_TZ,
    ARCHIVE_YEAR_DIR_RE,
    BASE_MARKER_FILE,
    PACKED_ARCHIVE_SUFFIX,
    SORT_MODE_SPECS,
)
from ..core.models import ProjectRow
from ..core.packed_meta import packed_meta_seed, packed_meta_take_new
from ..metadata.api import load_base_meta, load_base_repo_dir
from . import discovery as discovery_utils
from . import discovery_helpers, filter_compile
from .projects import (
    classify_name,
    git_info_many,
    git_info_seed,
    git_info_take_new,
    project_row,
    refresh_row_caches,
)

_FILTER_TOKEN_RE = filter_compile._FILTER_TOKEN_RE


def _resolve_include_nested(base_dir: Path, include_nested: bool | None) -> bool:
    return discovery_helpers.resolve_include_nested(base_dir, include_nested)


def _discovery_marker_allowed(
    base_dir: Path,
    marker_dir: Path,
    include_nested: bool | None,
) -> bool:
    return discovery_helpers.discovery_marker_allowed(base_dir, marker_dir, include_nested)


def _discovery_has_marker_ancestor(base_dir: Path, marker_dir: Path) -> bool:
    return discovery_helpers.discovery_has_marker_ancestor(base_dir, marker_dir)


def reconcile_queue_push(
    queue: list[tuple[int, str, str, list[Path]]],
    mode: str,
    reason: str,
    paths: list[Path],
    priority: int,
    limit: int = 40,
) -> list[tuple[int, str, str, list[Path]]]:
    return queue_utils.reconcile_queue_push(
        queue,
        mode,
        reason,
        paths,
        priority,
        limit=limit,
    )


def reconcile_queue_pop_next(
    queue: list[tuple[int, str, str, list[Path]]],
    worker_running: bool,
) -> tuple[
    list[tuple[int, str, str, list[Path]]], tuple[int, str, str, list[Path]] | None
]:
    return queue_utils.reconcile_queue_pop_next(
        queue,
        worker_running=worker_running,
    )


def _discovery_prune_walk_dirnames(dirnames: list[str]) -> None:
    discovery_helpers.discovery_prune_walk_dirnames(dirnames)


def _discovery_should_skip_active_walk_path(
    base_dir: Path,
    archive_root: Path,
    cur: Path,
) -> bool:
    return discovery_helpers.discovery_should_skip_active_walk_path(base_dir, archive_root, cur)


_PACKED_MEMO_SEEDED: set[Path] = set()


def _seed_packed_meta(base_dir: Path) -> None:
    if base_dir in _PACKED_MEMO_SEEDED:
        return
    _PACKED_MEMO_SEEDED.add(base_dir)
    try:
        packed_meta_seed(cache_load_packed_meta(base_dir))
    except (OSError, sqlite3.Error):
        return


def _persist_packed_meta(base_dir: Path) -> None:
    entries = packed_meta_take_new()
    if not entries:
        return
    try:
        cache_save_packed_meta(base_dir, entries)
    except (OSError, sqlite3.Error):
        return


_GIT_INFO_SEEDED: set[Path] = set()


def _seed_git_info(base_dir: Path) -> list[str]:
    """Returns the paths that were read from disk, none after the first time."""
    if base_dir in _GIT_INFO_SEEDED:
        return []
    _GIT_INFO_SEEDED.add(base_dir)
    try:
        entries = cache_load_git_info(base_dir)
    except (OSError, sqlite3.Error):
        return []
    git_info_seed(entries)
    return [path for path, _entry in entries]


def _persist_git_info(base_dir: Path, seeded: list[str], rows: list[ProjectRow]) -> None:
    entries = git_info_take_new()
    gone = sorted(set(seeded) - {str(row.path) for row in rows})
    if not entries and not gone:
        return
    try:
        cache_save_git_info(base_dir, entries, gone)
    except (OSError, sqlite3.Error):
        return


def collect_workspace_rows(
    base_dir: Path,
    include_git_dirty: bool = True,
    include_nested: bool | None = None,
    size_cache: dict[Path, tuple[int, int]] | None = None,
) -> tuple[list[ProjectRow], list[ProjectRow]]:
    _seed_packed_meta(base_dir)
    git_paths = _seed_git_info(base_dir)
    opened_ts_map = cache_load_opened_map(base_dir)
    nested = _resolve_include_nested(base_dir, include_nested)
    active = collect_projects(
        base_dir,
        include_git_dirty=include_git_dirty,
        include_nested=nested,
        size_cache=size_cache,
        opened_ts_map=opened_ts_map,
    )
    archived = collect_archived(
        base_dir,
        include_git_dirty=include_git_dirty,
        include_nested=nested,
        size_cache=size_cache,
        opened_ts_map=opened_ts_map,
    )
    _persist_packed_meta(base_dir)
    _persist_git_info(base_dir, git_paths, [*active, *archived])
    return active, archived


@dataclass
class _FoundProject:
    """A project the discovery found, with the arguments for its row."""

    path: Path
    row_args: dict[str, Any]
    # Set by the archive discovery, which names rows after the archive entry.
    name: str = ""
    is_fork: bool = False
    is_tmp: bool = False
    suffix: str | None = None


def _found_project(path: Path, **row_args: Any) -> _FoundProject:
    return _FoundProject(path=path, row_args=row_args)


def _opened_ts(opened_map: dict[Path, int], path: Path) -> int:
    opened_ts = int(opened_map.get(path, 0))
    if opened_ts <= 0:
        try:
            opened_ts = int(opened_map.get(path.resolve(), 0))
        except (OSError, RuntimeError, ValueError):
            opened_ts = 0
    return max(0, opened_ts)


def _build_rows(
    found: list[_FoundProject],
    *,
    include_git_dirty: bool,
    opened_map: dict[Path, int],
) -> list[ProjectRow]:
    """Build the rows in discovery order, with git for all of them run up front
    in parallel: the git processes are most of the time of a scan."""
    repos: list[tuple[Path, str]] = []
    for item in found:
        if core_utils.is_packed_archive_path(item.path, PACKED_ARCHIVE_SUFFIX):
            continue
        try:
            repo_dir = load_base_repo_dir(item.path)
        except discovery_utils.ROW_SCAN_ERRORS:
            continue  # project_row fails the same way below and reports it
        if repo_dir:
            repos.append((item.path, repo_dir))
    git_infos = git_info_many(repos, include_dirty=include_git_dirty)

    rows: list[ProjectRow] = []
    for item in found:
        row = discovery_utils.safe_project_row(
            project_row,
            item.path,
            opened_ts_override=_opened_ts(opened_map, item.path),
            git=git_infos.get(item.path),
            **item.row_args,
        )
        if row is None:
            continue
        if item.name:
            row.name = item.name
            row.is_fork, row.is_tmp, row.suffix = item.is_fork, item.is_tmp, item.suffix
            refresh_row_caches(row)
        rows.append(row)
    return rows


@dataclass
class _TaggedProject:
    path: Path
    tags: list[str] = field(default_factory=list)


def collect_project_tags(base_dir: Path) -> list[_TaggedProject]:
    """Active projects with only their tags: no git, no size, no properties."""

    def _tagged(path: Path, **_kwargs: Any) -> _TaggedProject:
        tags, _description, _wip = load_base_meta(path)
        return _TaggedProject(path=path, tags=tags)

    return discovery_utils.collect_projects(
        base_dir,
        include_git_dirty=False,
        include_nested=None,
        size_cache=None,
        archive_dir_name=ARCHIVE_DIR_NAME,
        base_marker_file=BASE_MARKER_FILE,
        resolve_include_nested_fn=_resolve_include_nested,
        skip_active_walk_path=_discovery_should_skip_active_walk_path,
        prune_walk_dirnames=_discovery_prune_walk_dirnames,
        project_row=_tagged,
    )


def collect_projects(
    base_dir: Path,
    include_git_dirty: bool = True,
    include_nested: bool | None = None,
    size_cache: dict[Path, tuple[int, int]] | None = None,
    opened_ts_map: dict[Path, int] | None = None,
) -> list[ProjectRow]:
    opened_map = opened_ts_map if opened_ts_map is not None else cache_load_opened_map(base_dir)

    found = discovery_utils.collect_projects(
        base_dir,
        include_git_dirty=include_git_dirty,
        include_nested=include_nested,
        size_cache=size_cache,
        archive_dir_name=ARCHIVE_DIR_NAME,
        base_marker_file=BASE_MARKER_FILE,
        resolve_include_nested_fn=_resolve_include_nested,
        skip_active_walk_path=_discovery_should_skip_active_walk_path,
        prune_walk_dirnames=_discovery_prune_walk_dirnames,
        project_row=_found_project,
    )
    return _build_rows(found, include_git_dirty=include_git_dirty, opened_map=opened_map)


def archived_restore_target(base_dir: Path, archived_path: Path) -> Path:
    rel = archived_path.relative_to(base_dir / ARCHIVE_DIR_NAME)
    if rel.parts and ARCHIVE_YEAR_DIR_RE.match(rel.parts[0]):
        rel = Path(*rel.parts[1:]) if len(rel.parts) > 1 else Path()
    name = (
        core_utils.packed_archive_dir_name(rel, PACKED_ARCHIVE_SUFFIX)
        if str(rel).endswith(PACKED_ARCHIVE_SUFFIX)
        else rel.name
    )
    stem, _ts = core_utils.split_archive_name(
        name,
        parse_timestamp=lambda value: core_utils.parse_archive_timestamp(value, ARCHIVE_TZ),
    )
    if stem != name:
        rel = rel.with_name(stem)
    elif str(rel).endswith(PACKED_ARCHIVE_SUFFIX):
        rel = rel.with_name(name)
    return base_dir / rel


def collect_archived(
    base_dir: Path,
    include_git_dirty: bool = True,
    include_nested: bool | None = None,
    size_cache: dict[Path, tuple[int, int]] | None = None,
    opened_ts_map: dict[Path, int] | None = None,
) -> list[ProjectRow]:
    opened_map = opened_ts_map if opened_ts_map is not None else cache_load_opened_map(base_dir)

    found = discovery_utils.collect_archived(
        base_dir,
        include_git_dirty=include_git_dirty,
        include_nested=include_nested,
        size_cache=size_cache,
        archive_dir_name=ARCHIVE_DIR_NAME,
        base_marker_file=BASE_MARKER_FILE,
        packed_archive_suffix=PACKED_ARCHIVE_SUFFIX,
        resolve_include_nested_fn=_resolve_include_nested,
        marker_allowed=_discovery_marker_allowed,
        has_marker_ancestor=_discovery_has_marker_ancestor,
        split_archive_entry_name=lambda path: core_utils.split_archive_entry_name(
            path,
            packed_archive_suffix=PACKED_ARCHIVE_SUFFIX,
            parse_timestamp=lambda value: core_utils.parse_archive_timestamp(
                value,
                ARCHIVE_TZ,
            ),
        ),
        archived_restore_target=archived_restore_target,
        project_row=_found_project,
        classify_name=classify_name,
        # _build_rows does it once the real row exists.
        refresh_row_caches=lambda _found: None,
    )
    return _build_rows(found, include_git_dirty=include_git_dirty, opened_map=opened_map)


def sort_rows(rows: list[ProjectRow], mode: str) -> list[ProjectRow]:
    if mode == "archived":
        return sorted(rows, key=lambda r: (r.archived_ts, r.last_ts), reverse=True)
    if mode == "created":
        return sorted(rows, key=lambda r: (r.created_ts, r.last_ts), reverse=True)
    if mode == "opened":
        return sorted(rows, key=lambda r: (r.opened_ts, r.last_ts), reverse=True)
    if mode == "original_name":
        return sorted(
            rows,
            key=lambda r: ((str(r.restore_target or "").lower()), r.name.lower()),
        )
    if mode == "tags":
        return sorted(
            rows,
            key=lambda r: (
                ",".join(sorted(str(t).lower() for t in r.tags)),
                r.name.lower(),
            ),
        )
    if mode == "properties":
        return sorted(
            rows,
            key=lambda r: (
                ",".join(sorted(str(p).lower() for p in r.properties)),
                r.name.lower(),
            ),
        )
    if mode == "description":
        return sorted(rows, key=lambda r: (str(r.description).lower(), r.name.lower()))
    if mode == "size":
        return sorted(rows, key=lambda r: (int(r.size_bytes), r.name.lower()), reverse=True)
    if mode == "name":
        return sorted(rows, key=lambda r: r.name.lower())
    if mode == "git":
        return sorted(rows, key=lambda r: (r.git_ts, r.last_ts), reverse=True)
    return sorted(rows, key=lambda r: r.last_ts, reverse=True)


def _sort_modes_for_view(view_mode: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    vm = str(view_mode).strip()
    for spec in SORT_MODE_SPECS:
        sid = str(spec.get("id", "")).strip()
        label = str(spec.get("label", sid)).strip() or sid
        raw_views = spec.get("views", [])
        views_iter = raw_views if isinstance(raw_views, (list, tuple)) else ()
        views = [str(v) for v in views_iter]
        if sid and vm in views:
            out.append((sid, label))
    return out


def _normalize_sort_mode_for_view(view_mode: str, sort_mode: str) -> str:
    vm = str(view_mode).strip()
    sm = str(sort_mode).strip()
    allowed = {sid for sid, _label in _sort_modes_for_view(vm)}
    if sm in allowed:
        return sm
    return "last"


def match_query(row: ProjectRow, query: str) -> bool:
    return filter_compile.match_query(row, query)


def compile_filter_expr(expr: str):
    return filter_compile.compile_filter_expr(expr)


def query_uses_filter_syntax(text: str) -> bool:
    return filter_compile.query_uses_filter_syntax(text)


def normalize_filter_expression(expr: str) -> str:
    return filter_compile.normalize_filter_expression(expr)


def pretty_filter_expression(expr: str) -> str:
    return filter_compile.pretty_filter_expression(expr)


def archive_destination(src: Path, base_dir: Path) -> Path:
    return archive_ops.archive_destination(
        src,
        base_dir,
        archive_dir_name=ARCHIVE_DIR_NAME,
        split_archive_name=lambda name: core_utils.split_archive_name(
            name,
            parse_timestamp=lambda value: core_utils.parse_archive_timestamp(
                value,
                ARCHIVE_TZ,
            ),
        ),
        archive_iso_from_ts=lambda ts: core_utils.archive_iso_from_ts(ts, ARCHIVE_TZ),
        archive_now_iso=lambda: core_utils.archive_now_iso(ARCHIVE_TZ),
    )
