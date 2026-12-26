from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from ..core.constants import CACHE_DB_FILE_NAME, HOMEBASE_DIR_NAME
from . import concurrency as cache_concurrency

PROJECT_CACHE_INSERT_SQL = (
    "INSERT OR REPLACE INTO project_cache("
    "path, archived, packed, pack_format, name, branch, dirty, last, src, created, tags_json, properties_json, "
    "description, created_ts, last_ts, git_ts, opened_ts, is_fork, is_tmp, restore_target, archived_ts, wip, suffix, size_bytes, size_refresh_count, cached_at, reconciled_at, "
    "worktree_of, repo_dir"
    ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def _path_candidates(path: Path) -> tuple[str, ...]:
    raw = str(path)
    try:
        resolved = str(path.resolve())
    except (OSError, RuntimeError, ValueError):
        resolved = raw
    if resolved == raw:
        return (raw,)
    return (raw, resolved)


def cache_db_path(base_dir: Path) -> Path:
    return base_dir / HOMEBASE_DIR_NAME / CACHE_DB_FILE_NAME


def cache_connect(base_dir: Path) -> sqlite3.Connection:
    db = cache_db_path(base_dir)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=2500")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-65536")
    conn.execute("PRAGMA mmap_size=268435456")
    conn.execute("PRAGMA wal_autocheckpoint=1000")
    return conn


def cache_init(conn: sqlite3.Connection, *, cache_schema_version: int) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cache_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    ver_row = conn.execute(
        "SELECT value FROM cache_meta WHERE key='schema_version'"
    ).fetchone()
    cur_ver = int(str(ver_row[0])) if ver_row and str(ver_row[0]).isdigit() else 0
    cache_concurrency.record_observation(
        observed_version=cur_ver,
        expected_version=cache_schema_version,
    )

    _create_ancillary_tables(conn)

    if cur_ver > cache_schema_version:
        # A newer process owns the schema. Leaving project_cache alone
        # is the priority — destructive migrations here would race the
        # newer instance and lose its rows. Subsequent reads/writes from
        # this older process may still fail if SELECT/INSERT column
        # lists diverge from the on-disk shape, but data is preserved.
        conn.commit()
        return

    if cur_ver == cache_schema_version:
        # No write here: every reader opens the cache through this function and
        # must not wait for (or take) the write lock.
        _create_project_cache_current(conn)
    else:
        _migrate_project_cache(
            conn,
            from_version=cur_ver,
            to_version=cache_schema_version,
        )
        conn.execute(
            "INSERT OR REPLACE INTO cache_meta(key, value) VALUES('schema_version', ?)",
            (str(cache_schema_version),),
        )
    conn.commit()
    cache_concurrency.record_set(cache_schema_version)


def _create_project_cache_current(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS project_cache (
            path TEXT PRIMARY KEY,
            archived INTEGER NOT NULL,
            packed INTEGER NOT NULL,
            pack_format TEXT,
            name TEXT NOT NULL,
            branch TEXT NOT NULL,
            dirty TEXT NOT NULL,
            last TEXT NOT NULL,
            src TEXT NOT NULL,
            created TEXT NOT NULL,
            tags_json TEXT NOT NULL,
            properties_json TEXT NOT NULL,
            description TEXT NOT NULL,
            created_ts INTEGER NOT NULL,
            last_ts INTEGER NOT NULL,
            git_ts INTEGER NOT NULL,
            opened_ts INTEGER NOT NULL,
            is_fork INTEGER NOT NULL,
            is_tmp INTEGER NOT NULL,
            restore_target TEXT,
            archived_ts INTEGER NOT NULL,
            wip INTEGER NOT NULL,
            suffix TEXT,
            size_bytes INTEGER NOT NULL,
            size_refresh_count INTEGER NOT NULL,
            cached_at INTEGER NOT NULL,
            reconciled_at INTEGER NOT NULL,
            worktree_of TEXT NOT NULL DEFAULT '',
            repo_dir TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_cache_archived ON project_cache(archived)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_cache_last_ts ON project_cache(last_ts)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_cache_wip ON project_cache(wip)"
    )


def _migrate_project_cache(
    conn: sqlite3.Connection,
    *,
    from_version: int,
    to_version: int,
) -> None:
    have_table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='project_cache'"
    ).fetchone()
    if have_table is None:
        _create_project_cache_current(conn)
        return
    v = max(0, int(from_version))
    target = int(to_version)
    while v < target:
        step = _MIGRATIONS.get(v)
        if step is None:
            raise sqlite3.Error(
                f"cache_init: no known migration from schema v{v} to v{v + 1}"
            )
        step(conn)
        v += 1


def _migrate_v5_to_v6(conn: sqlite3.Connection) -> None:
    cols = {
        row[1]
        for row in conn.execute("PRAGMA table_info(project_cache)").fetchall()
    }
    if "worktree_of" not in cols:
        conn.execute(
            "ALTER TABLE project_cache "
            "ADD COLUMN worktree_of TEXT NOT NULL DEFAULT ''"
        )
    if "repo_dir" not in cols:
        conn.execute(
            "ALTER TABLE project_cache "
            "ADD COLUMN repo_dir TEXT NOT NULL DEFAULT ''"
        )


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    5: _migrate_v5_to_v6,
}


def _create_ancillary_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS project_opened (
            path TEXT PRIMARY KEY,
            opened_ts INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS worktree_health (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            scan_at INTEGER NOT NULL,
            issues_json TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS packed_meta (
            path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            member TEXT,
            raw TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS git_info (
            path TEXT PRIMARY KEY,
            index_mtime_ns INTEGER NOT NULL,
            head TEXT NOT NULL,
            branch TEXT NOT NULL,
            git_ts INTEGER NOT NULL,
            staged TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS worktree_health_rows (
            path TEXT PRIMARY KEY,
            inputs_sig TEXT NOT NULL,
            scan_at INTEGER NOT NULL,
            issues_json TEXT NOT NULL
        )
        """
    )


def cache_load_worktree_health(
    base_dir: Path,
    *,
    cache_schema_version: int,
) -> tuple[int, list[dict[str, object]]] | None:
    db = cache_db_path(base_dir)
    if not db.is_file():
        return None
    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        row = conn.execute(
            "SELECT scan_at, issues_json FROM worktree_health WHERE id = 1"
        ).fetchone()
        conn.close()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    try:
        issues = json.loads(str(row["issues_json"]))
    except (TypeError, ValueError):
        return None
    if not isinstance(issues, list):
        return None
    return int(row["scan_at"]), [dict(entry) for entry in issues if isinstance(entry, dict)]


def cache_save_worktree_health(
    base_dir: Path,
    scan_at: int,
    issues: list[dict[str, object]],
    *,
    cache_schema_version: int,
) -> None:
    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        conn.execute(
            "INSERT OR REPLACE INTO worktree_health(id, scan_at, issues_json) VALUES(1, ?, ?)",
            (int(scan_at), json.dumps(issues)),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        return


def cache_load_worktree_health_rows(
    base_dir: Path,
    *,
    cache_schema_version: int,
) -> dict[str, tuple[str, int, list[dict[str, object]]]]:
    db = cache_db_path(base_dir)
    if not db.is_file():
        return {}
    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        rows = conn.execute(
            "SELECT path, inputs_sig, scan_at, issues_json FROM worktree_health_rows"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return {}
    out: dict[str, tuple[str, int, list[dict[str, object]]]] = {}
    for row in rows:
        try:
            issues = json.loads(str(row["issues_json"]))
        except (TypeError, ValueError):
            continue
        if not isinstance(issues, list):
            continue
        out[str(row["path"])] = (
            str(row["inputs_sig"]),
            int(row["scan_at"]),
            [entry for entry in issues if isinstance(entry, dict)],
        )
    return out


def cache_upsert_worktree_health_row(
    base_dir: Path,
    path: str,
    inputs_sig: str,
    scan_at: int,
    issues: list[dict[str, object]],
    *,
    cache_schema_version: int,
) -> None:
    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        conn.execute(
            "INSERT OR REPLACE INTO worktree_health_rows("
            "path, inputs_sig, scan_at, issues_json) VALUES(?, ?, ?, ?)",
            (path, inputs_sig, int(scan_at), json.dumps(issues)),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        return


def cache_prune_worktree_health_rows(
    base_dir: Path,
    keep_paths: set[str],
    *,
    cache_schema_version: int,
) -> None:
    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        existing = {
            str(row["path"])
            for row in conn.execute("SELECT path FROM worktree_health_rows").fetchall()
        }
        stale = existing - keep_paths
        for path in stale:
            conn.execute("DELETE FROM worktree_health_rows WHERE path = ?", (path,))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        return


def cache_load_opened_map(
    base_dir: Path,
    *,
    cache_schema_version: int,
) -> dict[Path, int]:
    db = cache_db_path(base_dir)
    if not db.is_file():
        return {}
    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        rows = conn.execute("SELECT path, opened_ts FROM project_opened").fetchall()
        conn.close()
    except sqlite3.Error:
        return {}
    out: dict[Path, int] = {}
    for rec in rows:
        try:
            ts = max(0, int(rec["opened_ts"]))
            out[Path(str(rec["path"]))] = ts
        except (TypeError, ValueError, KeyError):
            continue
    return out


def cache_set_opened_ts(
    base_dir: Path,
    *,
    cache_schema_version: int,
    path: Path,
    opened_ts: int,
) -> None:
    conn = cache_connect(base_dir)
    cache_init(conn, cache_schema_version=cache_schema_version)
    key = _path_candidates(path)[-1]
    conn.execute(
        "INSERT OR REPLACE INTO project_opened(path, opened_ts) VALUES(?, ?)",
        (key, max(0, int(opened_ts))),
    )
    conn.commit()
    conn.close()


def cache_move_opened_ts(
    base_dir: Path,
    *,
    cache_schema_version: int,
    src: Path,
    dst: Path,
) -> None:
    conn = cache_connect(base_dir)
    cache_init(conn, cache_schema_version=cache_schema_version)
    row = None
    for src_key in _path_candidates(src):
        row = conn.execute(
            "SELECT opened_ts FROM project_opened WHERE path = ?",
            (src_key,),
        ).fetchone()
        if row is not None:
            break
    if row is not None:
        dst_key = _path_candidates(dst)[-1]
        conn.execute(
            "INSERT OR REPLACE INTO project_opened(path, opened_ts) VALUES(?, ?)",
            (dst_key, max(0, int(row["opened_ts"]))),
        )
        for src_key in _path_candidates(src):
            conn.execute("DELETE FROM project_opened WHERE path = ?", (src_key,))
    conn.commit()
    conn.close()


def cache_delete_opened_ts(
    base_dir: Path,
    *,
    cache_schema_version: int,
    path: Path,
) -> None:
    conn = cache_connect(base_dir)
    cache_init(conn, cache_schema_version=cache_schema_version)
    for key in _path_candidates(path):
        conn.execute("DELETE FROM project_opened WHERE path = ?", (key,))
    conn.commit()
    conn.close()


def cache_load_rows(
    base_dir: Path,
    *,
    cache_schema_version: int,
    max_age_s: int,
    deserialize_row: Callable[[sqlite3.Row, int, bool], object | None],
) -> tuple[list[object], list[object], int]:
    db = cache_db_path(base_dir)
    if not db.is_file():
        return [], [], 0

    try:
        conn = cache_connect(base_dir)
    except (OSError, sqlite3.Error):
        return [], [], 0

    try:
        cache_init(conn, cache_schema_version=cache_schema_version)
        rows = conn.execute(
            """
            SELECT path, archived, name, branch, dirty, last, src, created,
                   packed, pack_format,
                   tags_json, properties_json, description, created_ts, last_ts, git_ts, opened_ts,
                   is_fork, is_tmp, restore_target, archived_ts, wip, suffix, size_bytes, size_refresh_count, cached_at, reconciled_at,
                   worktree_of, repo_dir
            FROM project_cache
            """
        ).fetchall()
        last_refresh_val = conn.execute(
            "SELECT value FROM cache_meta WHERE key='last_refresh_ts'"
        ).fetchone()
    except sqlite3.Error:
        conn.close()
        return [], [], 0
    conn.close()

    now_ts = int(time.time())
    active: list[object] = []
    archived: list[object] = []
    last_refresh_ts = int(str(last_refresh_val[0])) if last_refresh_val and str(last_refresh_val[0]).isdigit() else 0
    for rec in rows:
        try:
            cached_at = int(rec["cached_at"])
        except (TypeError, ValueError, KeyError):
            continue
        age = max(0, now_ts - cached_at)
        stale = age > max_age_s
        row = deserialize_row(rec, age, stale)
        if row is None:
            continue
        if bool(rec["archived"]):
            archived.append(row)
        else:
            active.append(row)
    return active, archived, last_refresh_ts


def cache_store_rows(
    base_dir: Path,
    *,
    cache_schema_version: int,
    payload_rows: list[tuple[object, ...]],
) -> int:
    now_ts = int(time.time())
    conn = cache_connect(base_dir)
    cache_init(conn, cache_schema_version=cache_schema_version)
    _replace_project_rows(conn, payload_rows, now_ts)
    conn.commit()
    conn.close()
    return now_ts


def cache_store_rows_merged(
    base_dir: Path,
    *,
    cache_schema_version: int,
    payload_rows: list[tuple[object, ...]],
    scan_started_ts: int,
) -> int:
    """Replace rows from a full scan that started at ``scan_started_ts``,
    keeping rows another process wrote after that (cached_at >= start):
    those are newer than the scan."""
    now_ts = int(time.time())
    conn = cache_connect(base_dir)
    try:
        cache_init(conn, cache_schema_version=cache_schema_version)
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM project_cache WHERE cached_at < ?", (scan_started_ts,))
        if payload_rows:
            conn.executemany(
                PROJECT_CACHE_INSERT_SQL.replace("INSERT OR REPLACE", "INSERT OR IGNORE", 1),
                payload_rows,
            )
        conn.executemany(
            "INSERT OR REPLACE INTO cache_meta(key, value) VALUES(?, ?)",
            [("last_refresh_ts", str(now_ts)), ("full_scan_ts", str(now_ts))],
        )
        conn.execute("COMMIT")
        return now_ts
    finally:
        conn.close()


def _replace_project_rows(
    conn: sqlite3.Connection, payload_rows: list[tuple[object, ...]], now_ts: int
) -> None:
    conn.execute("DELETE FROM project_cache")
    if payload_rows:
        conn.executemany(PROJECT_CACHE_INSERT_SQL, payload_rows)
    conn.execute(
        "INSERT OR REPLACE INTO cache_meta(key, value) VALUES('last_refresh_ts', ?)",
        (str(now_ts),),
    )


def _read_meta_int(conn: sqlite3.Connection, key: str) -> int:
    row = conn.execute("SELECT value FROM cache_meta WHERE key = ?", (key,)).fetchone()
    return int(str(row[0])) if row and str(row[0]).isdigit() else 0


def cache_read_meta_int(base_dir: Path, key: str) -> int:
    """Cheap read of one numeric cache_meta value; 0 when unset or no cache."""
    if not cache_db_path(base_dir).is_file():
        return 0
    try:
        conn = cache_connect(base_dir)
    except (OSError, sqlite3.Error):
        return 0
    try:
        return _read_meta_int(conn, key)
    except sqlite3.OperationalError:
        return 0
    finally:
        conn.close()


# Path, and index mtime, HEAD, branch, last commit time, staged changes.
GitInfoRow = tuple[str, tuple[int, str, str, int, str | None]]


def cache_load_git_info(base_dir: Path, *, cache_schema_version: int) -> list[GitInfoRow]:
    if not cache_db_path(base_dir).is_file():
        return []
    conn = cache_connect(base_dir)
    try:
        cache_init(conn, cache_schema_version=cache_schema_version)
        rows = conn.execute(
            "SELECT path, index_mtime_ns, head, branch, git_ts, staged FROM git_info"
        ).fetchall()
    finally:
        conn.close()
    return [
        (str(r[0]), (int(r[1]), str(r[2]), str(r[3]), int(r[4]), r[5])) for r in rows
    ]


def cache_save_git_info(
    base_dir: Path,
    *,
    cache_schema_version: int,
    entries: list[GitInfoRow],
    gone: list[str],
) -> None:
    conn = cache_connect(base_dir)
    try:
        cache_init(conn, cache_schema_version=cache_schema_version)
        conn.executemany("DELETE FROM git_info WHERE path = ?", [(path,) for path in gone])
        conn.executemany(
            "INSERT OR REPLACE INTO git_info"
            "(path, index_mtime_ns, head, branch, git_ts, staged) VALUES(?, ?, ?, ?, ?, ?)",
            [(path, *entry) for path, entry in entries],
        )
        conn.commit()
    finally:
        conn.close()


PackedMetaEntry = tuple[str, int, int, str | None, str | None]


def cache_load_packed_meta(
    base_dir: Path, *, cache_schema_version: int
) -> list[PackedMetaEntry]:
    """(path, mtime_ns, size, member, raw yaml) per packed archive, so a new
    process does not have to unpack every archive to find its metadata."""
    if not cache_db_path(base_dir).is_file():
        return []
    conn = cache_connect(base_dir)
    try:
        cache_init(conn, cache_schema_version=cache_schema_version)
        rows = conn.execute(
            "SELECT path, mtime_ns, size, member, raw FROM packed_meta"
        ).fetchall()
    finally:
        conn.close()
    return [
        (str(r[0]), int(r[1]), int(r[2]), r[3], r[4])
        for r in rows
    ]


def cache_save_packed_meta(
    base_dir: Path,
    *,
    cache_schema_version: int,
    entries: list[PackedMetaEntry],
) -> None:
    if not entries:
        return
    conn = cache_connect(base_dir)
    try:
        cache_init(conn, cache_schema_version=cache_schema_version)
        conn.executemany(
            "INSERT OR REPLACE INTO packed_meta(path, mtime_ns, size, member, raw) "
            "VALUES(?, ?, ?, ?, ?)",
            entries,
        )
        conn.commit()
    finally:
        conn.close()


def cache_upsert_rows(
    base_dir: Path,
    *,
    cache_schema_version: int,
    payload_rows: list[tuple[object, ...]],
    touch_refresh_ts: bool,
) -> int:
    now_ts = int(time.time())
    if not payload_rows:
        return now_ts
    conn = cache_connect(base_dir)
    cache_init(conn, cache_schema_version=cache_schema_version)
    conn.executemany(PROJECT_CACHE_INSERT_SQL, payload_rows)
    if touch_refresh_ts:
        conn.execute(
            "INSERT OR REPLACE INTO cache_meta(key, value) VALUES('last_refresh_ts', ?)",
            (str(now_ts),),
        )
    conn.commit()
    conn.close()
    return now_ts


def cache_delete_paths(
    base_dir: Path,
    *,
    cache_schema_version: int,
    paths: list[Path],
    touch_refresh_ts: bool,
) -> int:
    now_ts = int(time.time())
    if not paths:
        return now_ts
    conn = cache_connect(base_dir)
    cache_init(conn, cache_schema_version=cache_schema_version)
    conn.executemany("DELETE FROM project_cache WHERE path = ?", [(str(path),) for path in paths])
    if touch_refresh_ts:
        conn.execute(
            "INSERT OR REPLACE INTO cache_meta(key, value) VALUES('last_refresh_ts', ?)",
            (str(now_ts),),
        )
    conn.commit()
    conn.close()
    return now_ts


def cache_load_reconcile_usage(
    base_dir: Path,
    *,
    cache_schema_version: int,
) -> tuple[dict[Path, float], dict[Path, int], dict[Path, int]]:
    db = cache_db_path(base_dir)
    if not db.is_file():
        return {}, {}, {}
    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        row = conn.execute("SELECT value FROM cache_meta WHERE key='reconcile_usage_json'").fetchone()
        conn.close()
    except sqlite3.Error:
        return {}, {}, {}
    if not row:
        return {}, {}, {}

    raw = str(row[0])
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}, {}, {}
    if not isinstance(data, dict):
        return {}, {}, {}

    score: dict[Path, float] = {}
    hits: dict[Path, int] = {}
    last_used: dict[Path, int] = {}
    for path_raw, payload in data.items():
        try:
            path = Path(str(path_raw))
        except (TypeError, ValueError):
            continue

        if isinstance(payload, dict):
            s_raw = payload.get("score", 0.0)
            h_raw = payload.get("hits", 0)
            t_raw = payload.get("last_used_ts", 0)
        else:
            s_raw = payload
            h_raw = 0
            t_raw = 0

        try:
            score_value = float(s_raw)
        except (TypeError, ValueError):
            score_value = 0.0
        if score_value <= 0:
            continue

        try:
            hits_value = max(0, int(h_raw))
        except (TypeError, ValueError):
            hits_value = 0
        try:
            ts_value = max(0, int(t_raw))
        except (TypeError, ValueError):
            ts_value = 0

        score[path] = min(1000.0, score_value)
        hits[path] = hits_value
        last_used[path] = ts_value
    return score, hits, last_used


def cache_save_reconcile_usage(
    base_dir: Path,
    *,
    cache_schema_version: int,
    score: dict[Path, float],
    hits: dict[Path, int],
    last_used: dict[Path, int],
    limit: int,
) -> None:
    if not score:
        return

    ranked = sorted(score.items(), key=lambda kv: (-float(kv[1]), str(kv[0])))
    payload: dict[str, dict[str, object]] = {}
    for path, score_value in ranked[:limit]:
        if score_value <= 0:
            continue
        payload[str(path)] = {
            "score": round(float(score_value), 3),
            "hits": int(max(0, hits.get(path, 0))),
            "last_used_ts": int(max(0, last_used.get(path, 0))),
        }

    try:
        conn = cache_connect(base_dir)
        cache_init(conn, cache_schema_version=cache_schema_version)
        conn.execute(
            "INSERT OR REPLACE INTO cache_meta(key, value) VALUES('reconcile_usage_json', ?)",
            (json.dumps(payload, sort_keys=True),),
        )
        conn.commit()
        conn.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return
