from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from homebase.core.models import ProjectRow
from homebase.ui.table import row_helpers


def _row(*, properties: list[str] | None = None) -> ProjectRow:
    return ProjectRow(
        path=Path("/tmp/demo"),
        name="demo",
        branch="main",
        dirty="",
        last="2026-01-01",
        src="git",
        created="2026-01-01",
        tags=["cli"],
        properties=properties or [],
        description="demo project",
        created_ts=1,
        last_ts=1,
        git_ts=1,
        opened_ts=1,
        is_fork=False,
        is_tmp=False,
        archived=False,
        restore_target=None,
        archived_ts=0,
        wip=False,
        suffix=None,
    )


def test_match_query_lower_matches_property_token() -> None:
    assert row_helpers.match_query_lower(_row(properties=["act"]), "act")


def test_match_query_lower_returns_false_when_not_present() -> None:
    assert not row_helpers.match_query_lower(_row(properties=["act"]), "does-not-exist")


def test_match_query_lower_blank_query_matches() -> None:
    assert row_helpers.match_query_lower(_row(), "") is True


def test_same_path_handles_none_inputs() -> None:
    assert row_helpers.same_path(None, Path("/x")) is False
    assert row_helpers.same_path(Path("/x"), None) is False
    assert row_helpers.same_path(None, None) is False


def test_same_path_direct_equality() -> None:
    p = Path("/tmp/demo")
    assert row_helpers.same_path(p, p) is True


def test_same_path_resolves_relative(tmp_path: Path) -> None:
    a = tmp_path / "p"
    a.mkdir()
    b = tmp_path / "p" / "."
    assert row_helpers.same_path(a, b) is True


def test_has_open_pane_threshold() -> None:
    counts = {Path("/a"): 0, Path("/b"): 2}
    assert row_helpers.has_open_pane(Path("/a"), counts) is False
    assert row_helpers.has_open_pane(Path("/b"), counts) is True
    assert row_helpers.has_open_pane(Path("/c"), counts) is False


def test_index_of_path_matches_literal_and_symlinked_base(tmp_path: Path) -> None:
    real = tmp_path / "real"
    (real / "a").mkdir(parents=True)
    (real / "b").mkdir()
    (tmp_path / "link").symlink_to(real)
    rows = [SimpleNamespace(path=real / "a"), SimpleNamespace(path=real / "b")]
    assert row_helpers.index_of_path(rows, real / "b") == 1
    assert row_helpers.index_of_path(rows, tmp_path / "link" / "b") == 1
    assert row_helpers.index_of_path(rows, real / "missing") == -1
    assert row_helpers.index_of_path(rows, None) == -1


def test_index_of_path_does_not_resolve_unrelated_rows(monkeypatch) -> None:
    def fail(_a, _b):
        raise AssertionError("resolved an unrelated row")

    monkeypatch.setattr(row_helpers, "same_path", fail)
    rows = [SimpleNamespace(path=Path(f"/base/p{i}")) for i in range(50)]
    assert row_helpers.index_of_path(rows, Path("/base/p49")) == 49
    assert row_helpers.index_of_path(rows, Path("/base/filtered-out")) == -1


def test_match_query_lower_uses_the_stored_search_text() -> None:
    row = _row()
    row.haystack_lower = "stored text"
    assert row_helpers.match_query_lower(row, "stored")
    assert not row_helpers.match_query_lower(row, "demo")
