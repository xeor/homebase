from __future__ import annotations

import re
import sqlite3
import subprocess
import time
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Callable

import yaml

# Defensive catch for textual widget property writes that can fail
# transiently during teardown / re-mount.
WIDGET_API_ERRORS = (AttributeError, RuntimeError, ValueError, TypeError)
HOOK_RUN_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    RuntimeError,
    KeyError,
    AttributeError,
)
# Full workspace scan + cache write (TUI cache refresh, `b daemon`).
CACHE_REFRESH_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    sqlite3.Error,
    yaml.YAMLError,
    subprocess.SubprocessError,
)


def find_marker_root_upward(path: Path, marker_file: str) -> Path | None:
    cur = path.resolve()
    while True:
        if (cur / marker_file).is_file():
            return cur
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def normalize_filter_expression(expr: str, *, token_re: re.Pattern[str]) -> str:
    tokens = token_re.findall(expr.strip())
    if not tokens:
        return ""

    norm = ["OR" if (token == "|" or token.upper() == "OR") else token for token in tokens]
    changed = True
    while changed:
        changed = False
        while norm and norm[0] in {"OR", ")"}:
            norm.pop(0)
            changed = True
        while norm and norm[-1] in {"OR", "("}:
            norm.pop()
            changed = True

        i = 0
        out: list[str] = []
        while i < len(norm):
            cur = norm[i]
            nxt = norm[i + 1] if i + 1 < len(norm) else ""
            if cur == "OR" and nxt == "OR":
                out.append("OR")
                i += 2
                changed = True
                continue
            if cur == "(" and nxt == ")":
                i += 2
                changed = True
                continue
            if cur == "(" and nxt == "OR":
                out.append("(")
                i += 2
                changed = True
                continue
            if cur == "OR" and nxt == ")":
                out.append(")")
                i += 2
                changed = True
                continue
            out.append(cur)
            i += 1
        norm = out
    return " ".join(norm)


def run_out(*cmd: str, check: bool = True, timeout: float | None = None) -> str:
    p = subprocess.run(
        cmd,
        check=check,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
    )
    return p.stdout.strip()


def resolve_base_dir(base_folder_arg: str | None, env_base_folder: str | None) -> Path:
    if base_folder_arg and str(base_folder_arg).strip():
        return Path(str(base_folder_arg).strip()).expanduser().resolve()
    env_base = (env_base_folder or "").strip()
    if env_base:
        return Path(env_base).expanduser().resolve()
    return (Path.home() / "base").resolve()


_DIR_NAMES_CACHE: dict[Path, tuple[float, frozenset[str]]] = {}
_DIR_NAMES_TTL_S = 5.0


def _cached_dir_names(parent: Path) -> frozenset[str] | None:
    now = time.time()
    cached = _DIR_NAMES_CACHE.get(parent)
    if cached is not None and now < cached[0]:
        return cached[1]
    try:
        names = frozenset(entry.name for entry in parent.iterdir())
    except OSError:
        return None
    _DIR_NAMES_CACHE[parent] = (now + _DIR_NAMES_TTL_S, names)
    return names


def existing_path_case_mismatch(path: Path) -> str | None:
    parent = path.parent
    names = _cached_dir_names(parent)
    if names is None:
        return None
    if path.name in names:
        return None
    target_lower = path.name.lower()
    for name in names:
        if name.lower() == target_lower:
            return name
    return None


def is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def restore_symlink_boundary(base_dir: Path, target_abs: Path) -> Path | None:
    base_res = base_dir.resolve()
    try:
        rel = target_abs.relative_to(base_res)
    except ValueError:
        return None
    cur = base_res
    for part in rel.parts:
        cur = cur / part
        if cur.exists() and cur.is_symlink():
            return cur
    return None


def normalize_restore_target(
    base_dir: Path,
    target: Path,
    *,
    allow_outside_base: bool = False,
) -> Path:
    base_res = base_dir.resolve()
    target_abs = target if target.is_absolute() else (base_res / target)
    target_res = target_abs.resolve()
    if target_res == base_res:
        raise ValueError(f"restore target cannot be base directory: {target_res}")
    if not allow_outside_base and not is_under(target_res, base_res):
        raise ValueError(f"restore target outside base is not allowed: {target_res}")
    if not allow_outside_base:
        boundary = restore_symlink_boundary(base_res, target_abs)
        if boundary is not None:
            raise ValueError(f"restore target crosses symlink boundary: {boundary}")
    return target_res


def fmt_ymd(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def fmt_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def fmt_age_short(ts: int, now_ts: int | None = None) -> str:
    if ts <= 0:
        return "-0m"
    now = int(now_ts if now_ts is not None else time.time())
    delta = max(0, now - ts)
    total_minutes = delta // 60
    total_days = total_minutes // (24 * 60)
    years = total_days // 365
    days = total_days % 365
    rem = total_minutes % (24 * 60)
    hours = rem // 60
    minutes = rem % 60
    parts: list[str] = []
    if years > 0:
        parts.append(f"{years}y")
    if days > 0:
        parts.append(f"{days}d")
    if years > 0 or days > 0 or hours > 0:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return "-" + "".join(parts)


def fmt_duration(seconds: float) -> str:
    """Compact duration: 42s, 3m05s, 2h04m, 3d02h."""
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d{hours:02d}h"
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def fmt_size_human(n: int) -> str:
    value = float(max(0, int(n)))
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while value >= 1024.0 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(value)} {units[idx]}"
    return f"{value:.1f} {units[idx]}"


def fmt_age_short_from_iso(iso_text: str, now_ts: int | None = None) -> str:
    try:
        dt = datetime.fromisoformat(iso_text)
        return fmt_age_short(int(dt.timestamp()), now_ts)
    except ValueError:
        return "-0m"


def archive_now_iso(archive_tz: tzinfo) -> str:
    return datetime.now(archive_tz).isoformat(timespec="seconds")


def archive_iso_from_ts(ts: int, archive_tz: tzinfo) -> str:
    return datetime.fromtimestamp(ts, archive_tz).isoformat(timespec="seconds")


def parse_archive_timestamp(value: str, archive_tz: tzinfo) -> int:
    s = value.strip()
    if not s:
        return 0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=archive_tz)
        return int(dt.timestamp())
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d_%H:%M:%S",
        "%Y%m%dT%H%M%S",
    ):
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=archive_tz)
            return int(dt.timestamp())
        except ValueError:
            continue
    return 0


# Match a leading YYYY-MM-DD followed by one or more separators
# (``_``, whitespace, ``-``, ``.``). The rest is optional so a bare
# date with no stem still matches. Mirrors ``date_detect._DATE_PREFIX_RE``
# so name-prefix detection and stem stripping stay in sync.
_DATE_PREFIX_PATTERN = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[_\s\-.]+(.*))?$", re.DOTALL,
)


def split_archive_name(name: str, parse_timestamp: Callable[[str], int]) -> tuple[str, int]:
    m = _DATE_PREFIX_PATTERN.match(name)
    if not m:
        return name, 0
    year, month, day, rest = m.groups()
    stem = rest or ""
    try:
        dt = datetime.strptime(f"{year}-{month}-{day}", "%Y-%m-%d")
        return stem, int(dt.timestamp())
    except ValueError:
        return stem, 0


def is_packed_archive_path(path: Path, packed_archive_suffix: str) -> bool:
    return path.is_file() and path.name.endswith(packed_archive_suffix)


def packed_archive_dir_name(path: Path, packed_archive_suffix: str) -> str:
    name = path.name
    if name.endswith(packed_archive_suffix):
        return name[: -len(packed_archive_suffix)]
    return name


def split_archive_entry_name(
    path: Path,
    *,
    packed_archive_suffix: str,
    parse_timestamp: Callable[[str], int],
) -> tuple[str, int]:
    raw = (
        packed_archive_dir_name(path, packed_archive_suffix)
        if path.name.endswith(packed_archive_suffix)
        else path.name
    )
    return split_archive_name(raw, parse_timestamp=parse_timestamp)
