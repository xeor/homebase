from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

import yaml

from ..core.yaml_io import yaml_safe_dump, yaml_safe_load

_BASE_DATA_CACHE: dict[Path, tuple[int, dict[str, object]]] = {}
_BASE_DATA_CACHE_MAX = 8192
_EDIT_LOCKS: dict[Path, threading.RLock] = {}
# Held while a file is written, so that a reader never sees half of it.
_FILE_LOCK = threading.Lock()


def edit_lock(path: Path) -> threading.RLock:
    """Hold this from reading a project's metadata until the changed data is
    saved. Hooks write from their own threads."""
    return _EDIT_LOCKS.setdefault(path, threading.RLock())


def _copy_data(value: Any) -> Any:
    """Copy of plain YAML data. A tuple becomes a list, as it does in a file."""
    if isinstance(value, dict):
        return {key: _copy_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_copy_data(item) for item in value]
    if isinstance(value, set):
        return set(value)
    return value


def _remember(meta_file: Path, mtime_ns: int, data: dict[str, object]) -> None:
    if len(_BASE_DATA_CACHE) >= _BASE_DATA_CACHE_MAX:
        _BASE_DATA_CACHE.clear()
    _BASE_DATA_CACHE[meta_file] = (mtime_ns, data)


def load_base_data(
    path: Path,
    *,
    is_packed_archive_path: Callable[[Path], bool],
    packed_read_base_data: Callable[[Path], dict[str, object]],
    base_marker_file: str,
) -> dict[str, object]:
    """The project's metadata, free for the caller to change."""
    return _copy_data(
        read_base_data(
            path,
            is_packed_archive_path=is_packed_archive_path,
            packed_read_base_data=packed_read_base_data,
            base_marker_file=base_marker_file,
        )
    )


def read_base_data(
    path: Path,
    *,
    is_packed_archive_path: Callable[[Path], bool],
    packed_read_base_data: Callable[[Path], dict[str, object]],
    base_marker_file: str,
) -> dict[str, object]:
    """The remembered metadata itself, not a copy: never change the result."""
    if is_packed_archive_path(path):
        return packed_read_base_data(path)
    meta_file = path / base_marker_file
    try:
        st_mtime_ns = meta_file.stat().st_mtime_ns
    except OSError:
        _BASE_DATA_CACHE.pop(meta_file, None)
        return {}
    cached = _BASE_DATA_CACHE.get(meta_file)
    if cached is not None and cached[0] == st_mtime_ns:
        return cached[1]
    try:
        with _FILE_LOCK:
            st_mtime_ns = meta_file.stat().st_mtime_ns
            text = meta_file.read_text()
        raw = yaml_safe_load(text)
    except (OSError, yaml.YAMLError):
        _BASE_DATA_CACHE.pop(meta_file, None)
        return {}
    data: dict[str, object] = raw if isinstance(raw, dict) else {}
    _remember(meta_file, st_mtime_ns, data)
    return data


def save_base_data(
    path: Path,
    data: dict[str, object],
    *,
    is_packed_archive_path: Callable[[Path], bool],
    packed_write_base_data: Callable[[Path, dict[str, object]], None],
    base_marker_file: str,
) -> None:
    if is_packed_archive_path(path):
        packed_write_base_data(path, data)
        return
    meta_file = path / base_marker_file
    text = yaml_safe_dump(data) if data else "\n"
    with _FILE_LOCK, meta_file.open("w") as handle:
        handle.write(text)
        handle.flush()
        mtime_ns = os.fstat(handle.fileno()).st_mtime_ns
    _remember(meta_file, mtime_ns, _copy_data(data))


def ensure_base_marker(
    path: Path,
    *,
    is_packed_archive_path: Callable[[Path], bool],
    base_marker_file: str,
) -> None:
    if is_packed_archive_path(path):
        return
    marker = path / base_marker_file
    if marker.exists():
        return
    marker.write_text("\n")


def base_event(
    event: str, payload: dict[str, object] | None, *, now_iso: Callable[[], str]
) -> dict[str, object]:
    entry: dict[str, object] = {"_event": event, "_ts": now_iso()}
    for key, value in (payload or {}).items():
        if key not in {"_event", "_ts"}:
            entry[key] = value
    return entry


def append_base_events(
    path: Path,
    entries: list[dict[str, object]],
    *,
    ensure_base_marker_fn: Callable[[Path], None],
    load_base_data_fn: Callable[[Path], dict[str, object]],
    save_base_data_fn: Callable[[Path, dict[str, object]], None],
) -> None:
    with edit_lock(path):
        ensure_base_marker_fn(path)
        data = load_base_data_fn(path)
        log_val = data.get("log", {})
        if not isinstance(log_val, dict):
            log_val = {}
        events = log_val.get("events", [])
        if not isinstance(events, list):
            events = []
        log_val["events"] = [*events, *entries][-500:]
        data["log"] = log_val
        save_base_data_fn(path, data)


def repair_base_metadata(
    path: Path,
    *,
    base_marker_file: str,
    normalize_base_data_fn: Callable[[dict[str, object]], tuple[dict[str, object], list[str]]],
    save_base_data_fn: Callable[[Path, dict[str, object]], None],
    append_base_log_fn: Callable[[Path, str, dict[str, object] | None], None],
) -> tuple[bool, str]:
    meta_file = path / base_marker_file
    raw: dict[str, object] = {}
    if meta_file.is_file():
        try:
            loaded = yaml_safe_load(meta_file.read_text())
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, yaml.YAMLError):
            raw = {}

    normalized, notes = normalize_base_data_fn(raw)
    save_base_data_fn(path, normalized)
    append_base_log_fn(path, "meta_repaired", {"notes": ", ".join(notes) if notes else "ok"})
    return True, "metadata repaired"


def normalize_base_metadata(
    path: Path,
    *,
    base_marker_file: str,
    normalize_base_data_fn: Callable[[dict[str, object]], tuple[dict[str, object], list[str]]],
    save_base_data_fn: Callable[[Path, dict[str, object]], None],
    append_base_log_fn: Callable[[Path, str, dict[str, object] | None], None],
) -> tuple[bool, str]:
    meta_file = path / base_marker_file
    if not meta_file.is_file():
        return False, f"missing {base_marker_file}"
    try:
        raw = yaml_safe_load(meta_file.read_text())
    except (OSError, yaml.YAMLError) as exc:
        return False, f"invalid yaml: {exc}"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return False, "root must be a mapping"
    normalized, notes = normalize_base_data_fn(raw)
    save_base_data_fn(path, normalized)
    append_base_log_fn(path, "meta_normalized", {"notes": ", ".join(notes) if notes else "ok"})
    return True, "metadata normalized"


def rename_legacy_base_yaml(
    path: Path,
    *,
    legacy_base_marker_file: str,
    base_marker_file: str,
    append_base_log_fn: Callable[[Path, str, dict[str, object] | None], None],
) -> tuple[bool, str]:
    src = path / legacy_base_marker_file
    dst = path / base_marker_file
    if not src.is_file():
        return False, f"missing {legacy_base_marker_file}"
    if dst.exists():
        return False, f"{base_marker_file} already exists"
    src.rename(dst)
    append_base_log_fn(
        path,
        "meta_renamed_ext",
        {"from": legacy_base_marker_file, "to": base_marker_file},
    )
    return True, f"renamed {legacy_base_marker_file} -> {base_marker_file}"


def open_meta_for_review(
    path: Path,
    *,
    base_marker_file: str,
    legacy_base_marker_file: str,
) -> tuple[bool, str]:
    target = path / base_marker_file
    if not target.exists():
        legacy = path / legacy_base_marker_file
        if legacy.exists():
            target = legacy
    if not target.exists():
        return False, "metadata file not found"
    try:
        if shutil.which("open") is not None:
            subprocess.Popen(["open", str(target)])
            return True, f"opened: {target.name}"
    except (OSError, subprocess.SubprocessError):
        pass
    return False, f"open manually: {target}"
