from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Callable

import yaml

from ..core import utils as core_utils
from ..core.constants import (
    DATE_PREFIX_RE,
    GIT_LAST_COMMIT_TIMEOUT_S,
    GIT_SCAN_WORKERS,
    PACKED_ARCHIVE_SUFFIX,
    SIZE_REFRESH_EVERY_N,
    SUFFIXES,
)
from ..core.models import ProjectRow
from ..metadata.api import (
    detect_properties,
    load_base_meta,
    load_base_repo_dir,
    load_base_worktree,
    normalize_property_keys,
    property_tokens,
)


def build_row_haystack_lower(
    *,
    name: str,
    description: str,
    tags: list[str],
    properties: list[str],
    branch: str,
    path: Path,
) -> str:
    return " ".join(
        [
            name,
            description,
            " ".join(tags),
            " ".join(properties),
            property_tokens(properties),
            branch,
            path.as_posix(),
        ]
    ).lower()


def row_haystack_lower(row: ProjectRow) -> str:
    return row.haystack_lower or build_row_haystack_lower(
        name=row.name,
        description=row.description,
        tags=row.tags,
        properties=row.properties,
        branch=row.branch,
        path=row.path,
    )


def refresh_row_caches(row: ProjectRow) -> None:
    row.tags_lower = frozenset(str(tag).lower() for tag in row.tags)
    row.haystack_lower = build_row_haystack_lower(
        name=row.name,
        description=row.description,
        tags=row.tags,
        properties=row.properties,
        branch=row.branch,
        path=row.path,
    )


def discover_copier_templates(base_dir: Path) -> list[str]:
    root = base_dir / ".copier"
    if not root.is_dir():
        return []
    out: list[str] = []
    for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_dir() or p.name.startswith("."):
            continue
        out.append(p.name)
    return out


def resolve_new_project_name(
    base_name: str, add_date_prefix: bool, add_tmp_suffix: bool
) -> str:
    trimmed = base_name.strip()
    if not trimmed:
        raise ValueError("folder name is empty")
    if trimmed in {".", ".."}:
        raise ValueError("folder name is invalid")
    if "/" in trimmed or "\\" in trimmed:
        raise ValueError("folder name must not contain path separators")

    core = DATE_PREFIX_RE.sub("", trimmed)
    if core.endswith(".tmp"):
        core = core[:-4]

    final_name = core
    if add_tmp_suffix:
        final_name = f"{final_name}.tmp"
    if add_date_prefix:
        final_name = f"{datetime.now().strftime('%Y-%m-%d_')}{final_name}"
    return final_name


def scaffold_template_directory(template_dir: Path, target_dir: Path) -> None:
    entries = list(template_dir.iterdir())
    if not entries:
        return
    for entry in entries:
        dest = target_dir / entry.name
        if entry.is_dir():
            shutil.copytree(entry, dest)
        else:
            shutil.copy2(entry, dest)


def run_post_commands(target_dir: Path, commands: list[str]) -> None:
    if not commands:
        return
    print(f"running post commands in {target_dir}:")
    for cmd in commands:
        print(f"$ {cmd}")
        try:
            result = subprocess.run(
                cmd,
                cwd=target_dir,
                shell=True,  # nosec B602  # cmd is a user-configured post-create command; shell expansion is the intended UX
                check=False,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except subprocess.CalledProcessError as exc:
            details = exc.stderr.strip() or exc.stdout.strip() or str(exc)
            raise ValueError(f"post command failed ({cmd}): {details}") from exc
        if result.returncode != 0:
            raise ValueError(
                f"post command failed ({cmd}) with exit code {result.returncode}"
            )


def cmd_new(
    base_dir: Path,
    *,
    run_textual_ui: Callable[..., tuple[str, Path | None, list[str]]],
) -> int:
    from ..tmux.flow import open_shell_in_dir

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("b new requires an interactive terminal", file=sys.stderr)
        return 1
    try:
        action, path, post_commands = run_textual_ui(
            base_dir, Path.cwd().resolve(), start_new=True
        )
    except KeyboardInterrupt:
        print()
        return 130
    if action == "open" and path:
        cache_upsert_project_fast(base_dir, path)
        try:
            run_post_commands(path, post_commands)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return open_shell_in_dir(path)
    if action == "new" and path:
        cache_upsert_project_fast(base_dir, path)
        try:
            run_post_commands(path, post_commands)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"created: {path}")
        return 0
    return 1


def _alpha_name_at(index: int) -> str:
    n = index
    out = ""
    while True:
        n, rem = divmod(n, 26)
        out = chr(ord("a") + rem) + out
        if n == 0:
            return out
        n -= 1


def _next_available_alpha_name(
    base_dir: Path,
    *,
    add_date_prefix: bool,
    add_tmp_suffix: bool,
) -> str:
    for i in range(8192):
        candidate = _alpha_name_at(i)
        final_name = resolve_new_project_name(candidate, add_date_prefix, add_tmp_suffix)
        if not (base_dir / final_name).exists():
            return candidate
    raise ValueError("unable to find free alpha project name")


# path -> index mtime, HEAD, branch, last commit time, staged changes ("*", "" or
# None when nobody asked yet)
GitInfoEntry = tuple[int, str, str, int, str | None]
_GIT_INFO_CACHE: dict[Path, GitInfoEntry] = {}
_GIT_INFO_CACHE_MAX = 8192
# Entries of _GIT_INFO_CACHE that are not on disk yet.
_GIT_INFO_NEW: dict[Path, GitInfoEntry] = {}
_HEAD_BRANCH_PREFIX = "ref: refs/heads/"
_COMMIT_ID_RE = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")


def _resolve_git_dirs(path: Path) -> tuple[Path, Path] | None:
    git_entry = path / ".git"
    if git_entry.is_dir():
        return git_entry, git_entry
    if not git_entry.is_file():
        return None
    try:
        text = git_entry.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    gitdir_raw = text.split(":", 1)[1].strip()
    if not gitdir_raw:
        return None
    gitdir = Path(gitdir_raw)
    if not gitdir.is_absolute():
        gitdir = (path / gitdir).resolve()
    if not gitdir.is_dir():
        return None
    common = gitdir
    commondir_file = gitdir / "commondir"
    try:
        common_text = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        common_text = ""
    if common_text:
        common_path = Path(common_text)
        if not common_path.is_absolute():
            common_path = (gitdir / common_path).resolve()
        if common_path.is_dir():
            common = common_path
    return gitdir, common


def _resolve_head_ref_text(common_dir: Path, head_text: str) -> str:
    if not head_text.startswith("ref: "):
        return head_text
    ref_rel = head_text[5:].strip()
    if not ref_rel:
        return head_text
    ref_file = common_dir / ref_rel
    try:
        ref_sha = ref_file.read_text(encoding="utf-8", errors="replace").strip()
        if ref_sha:
            return f"{head_text}@{ref_sha}"
    except OSError:
        pass
    packed_refs = common_dir / "packed-refs"
    try:
        for line in packed_refs.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line or line[0] in {"#", "^"}:
                continue
            parts = line.strip().split(maxsplit=1)
            if len(parts) == 2 and parts[1] == ref_rel:
                return f"{head_text}@{parts[0]}"
    except OSError:
        pass
    return head_text


def _git_state_signature(worktree_dir: Path, common_dir: Path) -> tuple[int, str] | None:
    head_file = worktree_dir / "HEAD"
    index_file = worktree_dir / "index"
    try:
        head_text = head_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    try:
        index_mtime_ns = int(index_file.stat().st_mtime_ns)
    except OSError:
        index_mtime_ns = 0
    return index_mtime_ns, _resolve_head_ref_text(common_dir, head_text)


def _git_diff_quiet(path: Path, cached: bool) -> str:
    args = ["git", "-C", str(path), "diff"]
    if cached:
        args.append("--cached")
    args += ["--quiet", "--ignore-submodules", "--"]
    p = subprocess.run(
        args,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if p.returncode == 0:
        return ""
    if p.returncode == 1:
        return "*"
    return "?"


def _combine_dirty(working: str, cached_side: str) -> str:
    if working == "?" or cached_side == "?":
        return "?"
    if working == "*" or cached_side == "*":
        return "*"
    return ""


def _porcelain_dirty(path: Path) -> str:
    try:
        return (
            "*"
            if core_utils.run_out("git", "-C", str(path), "status", "--porcelain")
            else ""
        )
    except (subprocess.SubprocessError, OSError, ValueError):
        return "?"


def _resolve_repo_path(path: Path, repo_dir: str) -> Path:
    if Path(repo_dir).is_absolute():
        return Path(repo_dir)
    return (path / repo_dir).resolve()


def _git_info_from_cache(
    path: Path,
    cached: GitInfoEntry,
    repo_path: Path,
    include_dirty: bool,
) -> tuple[str, str, int]:
    _index_mtime, _head, cached_branch, cached_git_ts, cached_side_dirty = cached
    if not include_dirty:
        return cached_branch, "~", cached_git_ts
    try:
        working_dirty = _git_diff_quiet(repo_path, cached=False)
        if cached_side_dirty is None:
            cached_side_dirty = _git_diff_quiet(repo_path, cached=True)
            _maybe_cache_git_info(
                path, cached[:2], cached_branch, cached_git_ts, cached_side_dirty
            )
    except (subprocess.SubprocessError, OSError, ValueError):
        return cached_branch, "?", cached_git_ts
    if "?" in (working_dirty, cached_side_dirty):
        return cached_branch, _porcelain_dirty(repo_path), cached_git_ts
    return (
        cached_branch,
        _combine_dirty(working_dirty, cached_side_dirty),
        cached_git_ts,
    )


def _branch_from_head(worktree_dir: Path) -> str | None:
    """Branch name from the HEAD file, or None when only git can tell."""
    try:
        head = (worktree_dir / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if head.startswith(_HEAD_BRANCH_PREFIX):
        name = head[len(_HEAD_BRANCH_PREFIX):]
        # The reftable format keeps the real branch elsewhere.
        return name if name and name != ".invalid" else None
    return "(detached)" if _COMMIT_ID_RE.fullmatch(head) else None


def _read_branch_name(repo_path: Path, dirs: tuple[Path, Path] | None) -> str:
    branch = _branch_from_head(dirs[0]) if dirs is not None else None
    if branch is not None:
        return branch
    try:
        return (
            core_utils.run_out(
                "git", "-C", str(repo_path), "branch", "--show-current"
            )
            or "(detached)"
        )
    except (subprocess.SubprocessError, OSError, ValueError):
        return "?"


def _compute_dirty(repo_path: Path, include_dirty: bool) -> tuple[str, str | None]:
    """Return (dirty_str, cached_side_dirty)."""
    if not include_dirty:
        return "~", None
    try:
        working_dirty = _git_diff_quiet(repo_path, cached=False)
        cached_side_dirty = _git_diff_quiet(repo_path, cached=True)
        if working_dirty == "?" or cached_side_dirty == "?":
            return _porcelain_dirty(repo_path), cached_side_dirty
        return _combine_dirty(working_dirty, cached_side_dirty), cached_side_dirty
    except (subprocess.SubprocessError, OSError, ValueError):
        return "?", ""


def _read_last_commit_ts(repo_path: Path) -> int:
    try:
        git_ts_s = core_utils.run_out(
            "git", "-C", str(repo_path), "log", "-1", "--format=%ct"
        )
        return int(git_ts_s) if git_ts_s else 0
    except (subprocess.SubprocessError, OSError, ValueError):
        return 0


def _maybe_cache_git_info(
    path: Path,
    sig: tuple[int, str] | None,
    branch: str,
    git_ts: int,
    cached_side_dirty: str | None,
) -> None:
    if sig is None or branch == "?" or cached_side_dirty not in {None, "", "*"}:
        return
    if len(_GIT_INFO_CACHE) >= _GIT_INFO_CACHE_MAX:
        _GIT_INFO_CACHE.clear()
        _GIT_INFO_NEW.clear()
    entry = (sig[0], sig[1], branch, git_ts, cached_side_dirty)
    _GIT_INFO_CACHE[path] = entry
    _GIT_INFO_NEW[path] = entry


def git_info_seed(entries: list[tuple[str, GitInfoEntry]]) -> None:
    """Entries saved by an earlier run. Each is used only while HEAD and the index
    of the repository are still the same."""
    for path, entry in entries[:_GIT_INFO_CACHE_MAX]:
        _GIT_INFO_CACHE.setdefault(Path(path), entry)


def git_info_take_new() -> list[tuple[str, GitInfoEntry]]:
    """Entries made since the last call, for saving."""
    out: list[tuple[str, GitInfoEntry]] = []
    while _GIT_INFO_NEW:
        path, entry = _GIT_INFO_NEW.popitem()
        out.append((str(path), entry))
    return out


def git_info(
    path: Path,
    include_dirty: bool = True,
    *,
    repo_dir: str | None = None,
) -> tuple[str, str, int]:
    if repo_dir is None:
        repo_dir = load_base_repo_dir(path)
    if not repo_dir:
        return "-", "-", 0
    repo_path = _resolve_repo_path(path, repo_dir)
    if not (repo_path / ".git").exists():
        return "-", "-", 0
    dirs = _resolve_git_dirs(repo_path)
    sig = _git_state_signature(*dirs) if dirs is not None else None
    cached = _GIT_INFO_CACHE.get(path) if sig is not None else None
    if (
        cached is not None
        and sig is not None
        and cached[0] == sig[0]
        and cached[1] == sig[1]
    ):
        return _git_info_from_cache(path, cached, repo_path, include_dirty)
    branch = _read_branch_name(repo_path, dirs)
    dirty, cached_side_dirty = _compute_dirty(repo_path, include_dirty)
    git_ts = _read_last_commit_ts(repo_path)
    _maybe_cache_git_info(path, sig, branch, git_ts, cached_side_dirty)
    return branch, dirty, git_ts


def git_info_many(
    repos: list[tuple[Path, str]], *, include_dirty: bool
) -> dict[Path, tuple[str, str, int]]:
    """``git_info`` for many ``(project path, repo_dir)`` at the same time."""
    if not repos:
        return {}
    with ThreadPoolExecutor(max_workers=GIT_SCAN_WORKERS) as pool:
        infos = pool.map(
            lambda repo: git_info(repo[0], include_dirty, repo_dir=repo[1]), repos
        )
        return {path: info for (path, _repo_dir), info in zip(repos, infos, strict=True)}


def last_commit_signature(path: Path, repo_dir: str) -> str | None:
    """Cheap id of the commit HEAD points at, read without starting git. None
    when it cannot be read from the plain ref files."""
    dirs = _resolve_git_dirs(_resolve_repo_path(path, repo_dir))
    sig = _git_state_signature(*dirs) if dirs is not None else None
    if sig is None:
        return None
    head = sig[1]
    resolved = "@" in head if head.startswith("ref: ") else bool(_COMMIT_ID_RE.fullmatch(head))
    return head if resolved else None


def read_last_commit(path: Path, repo_dir: str) -> str:
    """One line about the last commit. Starts git: keep off the UI thread."""
    try:
        return core_utils.run_out(
            "git",
            "-C",
            str(_resolve_repo_path(path, repo_dir)),
            "log",
            "-1",
            "--pretty=%h %ad %s",
            "--date=iso-strict",
            timeout=GIT_LAST_COMMIT_TIMEOUT_S,
        )
    except (subprocess.SubprocessError, OSError, ValueError):
        return "-"


def classify_name(name: str) -> tuple[bool, bool, str | None]:
    matched: str | None = None
    for suffix in SUFFIXES:
        if name.endswith(f".{suffix}"):
            matched = suffix
            break
    return matched == "fork", matched == "tmp", matched


def _path_size_bytes(path: Path) -> int:
    """Total file size below ``path``. A linked file counts with the size of its
    target, a linked folder is not entered, and what cannot be read is skipped."""
    try:
        if path.is_file():
            return max(0, int(path.stat().st_size))
    except OSError:
        return 0

    total = 0
    pending = [os.fspath(path)]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif not entry.is_dir():
                            total += entry.stat().st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _size_refresh_due(path: Path, refresh_count: int) -> bool:
    """Every project is measured again once per ``SIZE_REFRESH_EVERY_N`` scans.
    The path decides in which one, so a scan measures only a share of them."""
    offset = zlib.crc32(os.fsencode(path))
    return (refresh_count + offset) % SIZE_REFRESH_EVERY_N == 0


def _resolve_row_size(
    path: Path,
    prev_size_bytes: int | None,
    prev_refresh_count: int,
    force_refresh: bool = False,
    keep_size_of: ProjectRow | None = None,
) -> tuple[int, int]:
    # A refresh count of 0 means the size was never measured.
    if keep_size_of is not None and keep_size_of.size_refresh_count > 0:
        return keep_size_of.size_bytes, keep_size_of.size_refresh_count
    prev_size = int(prev_size_bytes) if prev_size_bytes is not None else -1
    prev_count = max(0, int(prev_refresh_count))
    next_count = prev_count + 1
    should_refresh = bool(force_refresh)
    if prev_size < 0:
        should_refresh = True
    if _size_refresh_due(path, next_count):
        should_refresh = True
    if should_refresh:
        return _path_size_bytes(path), next_count
    return max(0, prev_size), next_count


def project_row(
    path: Path,
    archived: bool = False,
    restore_target: Path | None = None,
    archived_ts: int = 0,
    include_git_dirty: bool = True,
    prev_size_bytes: int | None = None,
    prev_size_refresh_count: int = 0,
    force_size_refresh: bool = False,
    opened_ts_override: int | None = None,
    keep_size_of: ProjectRow | None = None,
    git: tuple[str, str, int] | None = None,
) -> ProjectRow:
    """``keep_size_of`` takes the size from an earlier row of the same files
    (after a rename or move) instead of walking them. ``git`` is a result of
    ``git_info`` that the caller already has."""
    st = path.stat()
    mtime_ts = int(st.st_mtime)
    created_ts = int(getattr(st, "st_birthtime", st.st_ctime))
    packed = core_utils.is_packed_archive_path(path, PACKED_ARCHIVE_SUFFIX)
    pack_format = "tgz" if packed else None
    repo_dir = "" if packed else load_base_repo_dir(path)
    if packed:
        branch, dirty, git_ts = "-", "", 0
    else:
        branch, dirty, git_ts = git or git_info(
            path,
            include_dirty=include_git_dirty,
            repo_dir=repo_dir,
        )
    tags, description, wip = load_base_meta(path)
    wt_block = load_base_worktree(path) if not packed else None
    worktree_of = wt_block.get("of", "") if wt_block else ""
    opened_ts = max(0, int(opened_ts_override or 0))
    properties = detect_properties(path, archived=archived)
    properties = normalize_property_keys(properties)
    last_ts = git_ts if git_ts > 0 else mtime_ts
    src = "git" if git_ts > 0 else "fs"
    is_fork, is_tmp, suffix = classify_name(path.name)
    size_bytes, size_refresh_count = _resolve_row_size(
        path,
        prev_size_bytes,
        prev_size_refresh_count,
        force_refresh=force_size_refresh,
        keep_size_of=keep_size_of,
    )
    name = path.name
    haystack_lower = build_row_haystack_lower(
        name=name,
        description=description,
        tags=tags,
        properties=properties,
        branch=branch,
        path=path,
    )
    return ProjectRow(
        path=path,
        name=name,
        branch=branch,
        dirty=dirty,
        last=core_utils.fmt_ymd(last_ts),
        src=src,
        created=core_utils.fmt_ymd(created_ts),
        tags=tags,
        properties=properties,
        description=description,
        created_ts=created_ts,
        last_ts=last_ts,
        git_ts=git_ts,
        opened_ts=opened_ts,
        is_fork=is_fork,
        is_tmp=is_tmp,
        archived=archived,
        restore_target=restore_target,
        archived_ts=archived_ts,
        wip=wip,
        suffix=suffix,
        packed=packed,
        pack_format=pack_format,
        size_bytes=size_bytes,
        size_refresh_count=size_refresh_count,
        haystack_lower=haystack_lower,
        worktree_of=worktree_of,
        repo_dir=repo_dir,
    )


def cache_upsert_project_fast(base_dir: Path, path: Path) -> None:
    from ..cache.api import cache_upsert_rows

    try:
        row = project_row(path, include_git_dirty=False)
        _ = cache_upsert_rows(base_dir, [row], touch_refresh_ts=True)
    except (OSError, ValueError, TypeError, sqlite3.Error, yaml.YAMLError):
        return
