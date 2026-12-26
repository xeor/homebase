"""Read/write the ``.base.yaml`` member of a packed (``.tgz``) archive.

Sits in ``core`` so both ``archive`` and ``metadata`` can use it
without violating the layering rules. Stdlib + PyYAML only.

An archive that has been edited here is *split*: ``<name>/.base.yaml`` is the
first tar entry and has a gzip member of its own, the other files follow in
the next member. Concatenated gzip members are one normal ``.tgz`` to every
reader, but reading or replacing the metadata only touches the small first
member. The gzip header of that member carries the marker file name."""
from __future__ import annotations

import gzip
import io
import os
import shutil
import tarfile
import tempfile
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import yaml

from .yaml_io import yaml_safe_dump, yaml_safe_load

_PACKED_META_MEMBER_CACHE: dict[tuple[str, int, int], str | None] = {}
_PACKED_META_MEMBER_CACHE_ORDER: list[tuple[str, int, int]] = []
_PACKED_BASE_DATA_CACHE: dict[tuple[str, int, int], dict[str, object]] = {}
_PACKED_BASE_DATA_CACHE_ORDER: list[tuple[str, int, int]] = []
_PACKED_CACHE_LIMIT = 1024
# A cut-off or damaged archive raises more than TarError.
_ARCHIVE_READ_ERRORS = (OSError, EOFError, zlib.error, tarfile.TarError)

# Persistent memo (stored by the cache layer, seeded per process): finding
# the metadata member means reading most of the archive, which for a few
# hundred archives costs many seconds per new process.
PackedMetaEntry = tuple[str, int, int, str | None, str | None]
_PACKED_SEED: dict[tuple[str, int, int], tuple[str | None, str | None]] = {}
_PACKED_NEW: dict[tuple[str, int, int], tuple[str | None, str | None]] = {}
_PACKED_MEMO_LOCK = threading.Lock()


def packed_meta_seed(entries: list[PackedMetaEntry]) -> None:
    """Load (path, mtime_ns, size, member, raw yaml) entries read earlier."""
    with _PACKED_MEMO_LOCK:
        for path, mtime_ns, size, member, raw in entries:
            _PACKED_SEED[(str(path), int(mtime_ns), int(size))] = (member, raw)


def packed_meta_take_new() -> list[PackedMetaEntry]:
    """Entries read from archives since the last call, for persisting."""
    with _PACKED_MEMO_LOCK:
        out = [(k[0], k[1], k[2], m, r) for k, (m, r) in _PACKED_NEW.items()]
        _PACKED_NEW.clear()
    return out


def _packed_memo_record(
    key: tuple[str, int, int] | None, member: str | None, raw: str | None
) -> None:
    if key is None:
        return
    with _PACKED_MEMO_LOCK:
        _PACKED_NEW[key] = (member, raw)


def _parse_packed_raw(raw: str | None) -> dict[str, object]:
    if raw is None:
        return {}
    try:
        data = yaml_safe_load(raw)
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def _packed_cache_key(path: Path) -> tuple[str, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (str(path.resolve()), int(st.st_mtime_ns), int(st.st_size))


def invalidate_packed_cache_path(path: Path) -> None:
    target = str(path.resolve())
    with _PACKED_MEMO_LOCK:
        for key in [k for k in _PACKED_SEED if k[0] == target]:
            _PACKED_SEED.pop(key, None)
    for key in list(_PACKED_META_MEMBER_CACHE.keys()):
        if key[0] == target:
            _PACKED_META_MEMBER_CACHE.pop(key, None)
    for key in list(_PACKED_BASE_DATA_CACHE.keys()):
        if key[0] == target:
            _PACKED_BASE_DATA_CACHE.pop(key, None)


def _packed_cache_put_member(key: tuple[str, int, int], member: str | None) -> None:
    _PACKED_META_MEMBER_CACHE[key] = member
    _PACKED_META_MEMBER_CACHE_ORDER.append(key)
    if len(_PACKED_META_MEMBER_CACHE_ORDER) > _PACKED_CACHE_LIMIT:
        old = _PACKED_META_MEMBER_CACHE_ORDER.pop(0)
        _PACKED_META_MEMBER_CACHE.pop(old, None)


def _packed_cache_put_data(key: tuple[str, int, int], data: dict[str, object]) -> None:
    _PACKED_BASE_DATA_CACHE[key] = dict(data)
    _PACKED_BASE_DATA_CACHE_ORDER.append(key)
    if len(_PACKED_BASE_DATA_CACHE_ORDER) > _PACKED_CACHE_LIMIT:
        old = _PACKED_BASE_DATA_CACHE_ORDER.pop(0)
        _PACKED_BASE_DATA_CACHE.pop(old, None)


_READ_CHUNK = 64 * 1024
_REWRITE_COMPRESS_LEVEL = 6


@dataclass(frozen=True)
class _MetaMember:
    name: str
    mode: int
    raw: str
    end: int  # file offset of the gzip member with the other files


def _first_gzip_member(path: Path, *, base_marker_file: str) -> tuple[bytes, int] | None:
    """Content and end offset of the first gzip member of a split archive."""
    head = b"\x1f\x8b\x08\x08"  # gzip, deflate, only a file name in the header
    name = base_marker_file.encode("latin-1") + b"\0"
    with path.open("rb") as handle:
        chunk = handle.read(_READ_CHUNK)
        if not chunk.startswith(head) or chunk[10 : 10 + len(name)] != name:
            return None
        decoder = zlib.decompressobj(wbits=31)
        content = bytearray()
        while chunk and not decoder.eof:
            content += decoder.decompress(chunk)
            chunk = decoder.unused_data or handle.read(_READ_CHUNK)
        end = handle.tell() - len(chunk)
        # The other files must follow in a gzip member of their own.
        return (bytes(content), end) if decoder.eof and chunk.startswith(head[:2]) else None


def _read_meta_member(path: Path, *, base_marker_file: str) -> _MetaMember | None:
    """The metadata of a split archive, or None when the archive is not split."""
    try:
        first = _first_gzip_member(path, base_marker_file=base_marker_file)
        if first is None:
            return None
        with tarfile.open(fileobj=io.BytesIO(first[0]), mode="r:") as tf:
            info = tf.getmembers()[0]
            file_obj = tf.extractfile(info)
            raw = file_obj.read().decode("utf-8", errors="replace") if file_obj else ""
    except (*_ARCHIVE_READ_ERRORS, IndexError):
        return None
    return _MetaMember(info.name, info.mode, raw, first[1])


def _write_meta_member(
    dst: BinaryIO, name: str, mode: int, payload: bytes, *, base_marker_file: str
) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(payload)
    info.mtime = int(time.time())
    info.mode = mode
    padding = -len(payload) % tarfile.BLOCKSIZE
    with gzip.GzipFile(filename=base_marker_file, mode="wb", fileobj=dst) as gz:
        gz.write(info.tobuf() + payload + b"\0" * padding)


def _write_split(
    path: Path, dst: BinaryIO, member: str, payload: bytes, *, base_marker_file: str
) -> None:
    """Write all of ``path`` to ``dst`` as a split archive with new metadata."""
    with tarfile.open(path, "r:gz") as src:
        members = src.getmembers()
        mode = next(info.mode for info in members if info.name == member)
        _write_meta_member(dst, member, mode, payload, base_marker_file=base_marker_file)
        with tarfile.open(
            fileobj=dst, mode="w:gz", compresslevel=_REWRITE_COMPRESS_LEVEL
        ) as out:
            for info in members:
                if info.name != member:
                    out.addfile(info, src.extractfile(info) if info.isfile() else None)


def _packed_member_for_meta(path: Path, *, base_marker_file: str) -> str | None:
    key = _packed_cache_key(path)
    if key is not None and key in _PACKED_META_MEMBER_CACHE:
        return _PACKED_META_MEMBER_CACHE.get(key)

    found: str | None = None
    try:
        with tarfile.open(path, "r:gz") as tf:
            fallback: str | None = None
            for member in tf:
                if not member.isfile():
                    continue
                name = member.name
                if name == base_marker_file:
                    found = name
                    break
                if name.endswith(f"/{base_marker_file}") and (
                    fallback is None or name.count("/") < fallback.count("/")
                ):
                    fallback = name
            if found is None:
                found = fallback
    except _ARCHIVE_READ_ERRORS:
        found = None

    if key is not None:
        _packed_cache_put_member(key, found)
    return found


def _remember_empty(key: tuple[str, int, int] | None) -> None:
    if key is not None:
        _packed_cache_put_data(key, {})
        _packed_memo_record(key, None, None)


def _seeded_base_data(key: tuple[str, int, int] | None) -> dict[str, object] | None:
    seeded = _PACKED_SEED.get(key) if key is not None else None
    if key is None or seeded is None:
        return None
    _packed_cache_put_member(key, seeded[0])
    data = _parse_packed_raw(seeded[1])
    _packed_cache_put_data(key, data)
    return dict(data)


def packed_read_base_data(path: Path, *, base_marker_file: str) -> dict[str, object]:
    key = _packed_cache_key(path)
    if key is not None and key in _PACKED_BASE_DATA_CACHE:
        return dict(_PACKED_BASE_DATA_CACHE[key])
    seeded_data = _seeded_base_data(key)
    if seeded_data is not None:
        return seeded_data

    split = _read_meta_member(path, base_marker_file=base_marker_file)
    if split is not None:
        data = _parse_packed_raw(split.raw)
        if key is not None:
            _packed_cache_put_member(key, split.name)
            _packed_cache_put_data(key, data)
            _packed_memo_record(key, split.name, split.raw)
        return dict(data)

    member = _packed_member_for_meta(path, base_marker_file=base_marker_file)
    if not member:
        _remember_empty(key)
        return {}
    try:
        with tarfile.open(path, "r:gz") as tf:
            file_obj = tf.extractfile(member)
            if file_obj is None:
                if key is not None:
                    _packed_cache_put_data(key, {})
                return {}
            raw = file_obj.read().decode("utf-8", errors="replace")
            data = yaml_safe_load(raw)
            out = data if isinstance(data, dict) else {}
            if key is not None:
                _packed_cache_put_data(key, out)
                _packed_memo_record(key, member, raw)
            return dict(out)
    except (*_ARCHIVE_READ_ERRORS, UnicodeDecodeError, yaml.YAMLError):
        if key is not None:
            _packed_cache_put_data(key, {})
        return {}


def packed_write_base_data(
    path: Path,
    data: dict[str, object],
    *,
    base_marker_file: str,
) -> None:
    split = _read_meta_member(path, base_marker_file=base_marker_file)
    member = (
        split.name
        if split is not None
        else _packed_member_for_meta(path, base_marker_file=base_marker_file)
    )
    if not member:
        raise ValueError(f"missing {base_marker_file} in packed archive")
    raw = yaml_safe_dump(data)
    payload = raw.encode("utf-8")
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".pkg-meta-", suffix=".tgz", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as dst:
            if split is None:
                _write_split(path, dst, member, payload, base_marker_file=base_marker_file)
            else:
                _write_meta_member(
                    dst, member, split.mode, payload, base_marker_file=base_marker_file
                )
                with path.open("rb") as src:
                    src.seek(split.end)
                    shutil.copyfileobj(src, dst, _READ_CHUNK * 16)
        tmp_path.replace(path)
        invalidate_packed_cache_path(path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    key = _packed_cache_key(path)
    if key is not None:
        _packed_cache_put_member(key, member)
        _packed_cache_put_data(key, _parse_packed_raw(raw))
        _packed_memo_record(key, member, raw)
