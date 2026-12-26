from __future__ import annotations

import contextlib
import functools
import gzip
import shutil
import subprocess
import tarfile
import tempfile
import zlib
from pathlib import Path, PurePosixPath
from typing import IO

from ..core.constants import PACK_GZIP_LEVEL
from ..core.packed_meta import (
    invalidate_packed_cache_path,
    packed_read_base_data,
    packed_write_base_data,
)

__all__ = [
    "extract_tar_to_dir",
    "fast_gzip_args",
    "invalidate_packed_cache_path",
    "packed_read_base_data",
    "packed_write_base_data",
    "safe_extract_tar_to_dir",
    "tar_member_name_safe",
    "validate_tar_archive_members",
]


def tar_member_name_safe(name: str) -> bool:
    raw = str(name or "").strip()
    if not raw:
        return False
    posix_path = PurePosixPath(raw)
    if posix_path.is_absolute():
        return False
    parts = posix_path.parts
    if not parts:
        return False
    if any(part in {"", ".", ".."} for part in parts):
        return False
    return True


def _check_member(member: tarfile.TarInfo) -> None:
    if not tar_member_name_safe(member.name):
        raise ValueError(f"unsafe archive member path: {member.name}")
    if member.isdev():
        raise ValueError(f"unsupported archive device entry: {member.name}")
    if (member.issym() or member.islnk()) and not tar_member_name_safe(member.linkname):
        raise ValueError(f"unsafe archive link target: {member.name} -> {member.linkname}")


def validate_tar_archive_members(path: Path) -> list[tarfile.TarInfo]:
    with tarfile.open(path, "r:gz") as tf:
        members = tf.getmembers()
    for member in members:
        _check_member(member)
    return members


def safe_extract_tar_to_dir(path: Path, target_dir: Path) -> None:
    members = validate_tar_archive_members(path)
    with tarfile.open(path, "r:gz") as tf:
        tf.extractall(
            target_dir,
            members=members,
            filter="data",
        )


@functools.lru_cache(maxsize=4)
def fast_gzip_args(tar_bin: str) -> tuple[str, ...]:
    """Arguments that make ``tar -c`` write quicker, slightly larger gzip."""
    proc = subprocess.run(
        [tar_bin, "--version"], capture_output=True, text=True, check=False
    )
    if "bsdtar" in proc.stdout:
        return ("-z", "--options", f"gzip:compression-level={PACK_GZIP_LEVEL}")
    if "GNU tar" in proc.stdout:
        return ("-I", f"gzip -{PACK_GZIP_LEVEL}")
    return ("-z",)


class _CheckedPipe:
    """File object for ``tarfile`` that passes what it reads on to ``out``, but
    only up to ``allowed``: the end of the last member that was checked."""

    def __init__(self, source: gzip.GzipFile, out: IO[bytes]) -> None:
        self._source = source
        self._out = out
        self._held = bytearray()
        self._sent = 0
        self._allowed = 0

    def read(self, size: int) -> bytes:
        data = self._source.read(size)
        self._held += data
        self._send()
        return data

    def allow(self, end: int) -> None:
        self._allowed = end
        self._send()

    def finish(self) -> None:
        self._out.write(self._held)
        self._held.clear()
        shutil.copyfileobj(self._source, self._out)

    def _send(self) -> None:
        count = min(len(self._held), self._allowed - self._sent)
        if count > 0:
            self._out.write(self._held[:count])
            del self._held[:count]
            self._sent += count


def _feed_checked(path: Path, out: IO[bytes]) -> None:
    with gzip.open(path, "rb") as source:
        pipe = _CheckedPipe(source, out)
        with tarfile.open(fileobj=pipe, mode="r|") as tf:  # type: ignore[call-overload]  # only read() is used in stream mode
            for member in tf:
                _check_member(member)
                pipe.allow(tf.offset)
        pipe.finish()


def extract_tar_to_dir(path: Path, target_dir: Path) -> None:
    """Unpack with the system ``tar``. The archive is decompressed once, and tar
    gets each member only after it was checked."""
    tar_bin = shutil.which("tar")
    if tar_bin is None:
        safe_extract_tar_to_dir(path, target_dir)
        return
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(
            [tar_bin, "-xf", "-", "-C", str(target_dir)],
            stdin=subprocess.PIPE,
            stdout=errors,
            stderr=errors,
        )
        assert proc.stdin is not None  # nosec B101  # stdin=PIPE
        checked = False
        try:
            _feed_checked(path, proc.stdin)
            checked = True
        except BrokenPipeError:
            checked = True  # tar stopped by itself: its own message says why
        except (EOFError, zlib.error) as exc:
            raise ValueError(f"damaged archive {path.name}: {exc}") from exc
        finally:
            if not checked:
                proc.kill()
            with contextlib.suppress(BrokenPipeError):
                proc.stdin.close()
            code = proc.wait()
        if code != 0:
            errors.seek(0)
            message = errors.read().decode("utf-8", errors="replace").strip()
            raise ValueError(message or "tar failed")
