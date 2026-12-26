from __future__ import annotations

from pathlib import Path

from homebase.cache.api import cache_load_rows, cache_set_opened_ts, cache_store_rows
from homebase.workspace.projects import project_row


def test_opened_time_is_found_through_links(tmp_path: Path) -> None:
    real_base = tmp_path / "real"
    for name in ("plain", "target", "never"):
        (real_base / name).mkdir(parents=True)
    base = tmp_path / "base"
    base.symlink_to(real_base)
    (real_base / "linked").symlink_to(real_base / "target")
    names = ("plain", "linked", "never")
    cache_store_rows(base, [project_row(base / name) for name in names], [])
    cache_set_opened_ts(base, (real_base / "plain").resolve(), 11)
    cache_set_opened_ts(base, (real_base / "target").resolve(), 22)

    active, _archived, _ts = cache_load_rows(base)

    assert {row.name: row.opened_ts for row in active} == {"plain": 11, "linked": 22, "never": 0}
