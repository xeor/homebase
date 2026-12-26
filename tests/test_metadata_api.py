from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from homebase.metadata import api as metadata_api
from homebase.metadata.api import (
    clear_base_worktree,
    load_base_worktree,
    property_tokens,
    save_base_worktree,
)
from homebase.workspace.tag_sync import sync_tag_symlinks


def test_sync_tag_symlinks_does_not_raise_import_error(tmp_path) -> None:
    err = sync_tag_symlinks(tmp_path)
    assert err is None


def test_property_tokens_memoizes_repeated_calls(monkeypatch) -> None:
    metadata_api._PROPERTY_TOKENS_CACHE.clear()
    calls = {"count": 0}
    real_tokens = metadata_api.property_utils.property_tokens

    def counting_tokens(*args, **kwargs):
        calls["count"] += 1
        return real_tokens(*args, **kwargs)

    monkeypatch.setattr(metadata_api.property_utils, "property_tokens", counting_tokens)

    property_tokens(["act"])
    property_tokens(["act"])
    assert calls["count"] == 1

    property_tokens(["doc"])
    assert calls["count"] == 2

    property_tokens(["act"])
    assert calls["count"] == 2


def test_save_and_load_base_worktree_roundtrip(tmp_path: Path) -> None:
    save_base_worktree(
        tmp_path,
        of="foo",
        branch="feature/auth",
        parent_path="/abs/foo/repo",
        gitdir_id="feature-auth",
    )

    block = load_base_worktree(tmp_path)
    assert block == {
        "of": "foo",
        "branch": "feature/auth",
        "parent_path": "/abs/foo/repo",
        "gitdir_id": "feature-auth",
    }


def test_save_base_worktree_minimal_block(tmp_path: Path) -> None:
    save_base_worktree(tmp_path, of="foo", branch="x")
    assert load_base_worktree(tmp_path) == {"of": "foo", "branch": "x"}


def test_save_base_worktree_rejects_empty_required(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        save_base_worktree(tmp_path, of="", branch="x")
    with pytest.raises(ValueError):
        save_base_worktree(tmp_path, of="foo", branch=" ")


def test_save_base_worktree_rejects_relative_parent_path(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        save_base_worktree(tmp_path, of="foo", branch="x", parent_path="rel/path")


def test_load_base_worktree_returns_none_when_absent(tmp_path: Path) -> None:
    (tmp_path / ".base.yaml").write_text("tags: [a]\n", encoding="utf-8")
    assert load_base_worktree(tmp_path) is None


def test_clear_base_worktree_removes_block(tmp_path: Path) -> None:
    save_base_worktree(tmp_path, of="foo", branch="x")
    clear_base_worktree(tmp_path)
    assert load_base_worktree(tmp_path) is None


def test_base_meta_signature_tracks_marker_files(tmp_path: Path) -> None:
    project = tmp_path / "p"
    project.mkdir()
    empty = metadata_api.base_meta_signature(project)
    (project / ".base.yaml").write_text("tags: []\n")
    with_meta = metadata_api.base_meta_signature(project)
    assert with_meta != empty
    assert metadata_api.base_meta_signature(project) == with_meta
    (project / ".base.yaml").write_text("tags: [x]\n")
    assert metadata_api.base_meta_signature(project) != with_meta


def test_base_meta_signature_for_packed_archive(tmp_path: Path) -> None:
    packed = tmp_path / "2026-01-01_p.tgz"
    packed.write_bytes(b"x")
    sig = metadata_api.base_meta_signature(packed)
    assert sig[0] == "packed"
    packed.write_bytes(b"xy")
    assert metadata_api.base_meta_signature(packed) != sig


def test_changing_a_loaded_value_does_not_change_the_next_read(tmp_path: Path) -> None:
    (tmp_path / ".base.yaml").write_text(
        "tags: [a]\nworktree:\n  of: foo\n  branch: x\n", encoding="utf-8"
    )
    metadata_api.load_base_meta(tmp_path)[0].append("b")
    block = metadata_api.load_base_worktree(tmp_path)
    assert block is not None
    block["of"] = "changed"

    assert metadata_api.load_base_meta(tmp_path)[0] == ["a"]
    assert metadata_api.load_base_worktree(tmp_path) == {"of": "foo", "branch": "x"}


def test_pinned_property_defs_check_the_config_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / ".homebase" / "config.yaml"
    config.parent.mkdir()
    config.write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("BASE_DIR", str(tmp_path))

    with metadata_api.property_defs_pinned():
        before = metadata_api.property_defs_signature()
        os.utime(config, ns=(1, 1))
        assert metadata_api.property_defs_signature() == before
    assert metadata_api.property_defs_signature() == 1 != before


def test_edits_from_several_threads_are_all_kept(tmp_path: Path) -> None:
    errors: list[str] = []
    ready = threading.Barrier(3)

    def add_events(name: str) -> None:
        ready.wait()
        for idx in range(20):
            metadata_api.append_base_log(tmp_path, f"{name}{idx}")

    def read() -> None:
        ready.wait()
        for _ in range(200):
            if metadata_api.load_base_data(tmp_path).get("wip") is not True:
                errors.append("read a half written file")

    metadata_api.save_base_wip(tmp_path, True)
    threads = [
        threading.Thread(target=add_events, args=("a",)),
        threading.Thread(target=add_events, args=("b",)),
        threading.Thread(target=read),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    log = metadata_api.load_base_data(tmp_path)["log"]
    assert isinstance(log, dict)
    assert sorted(item["_event"] for item in log["events"]) == sorted(
        f"{name}{idx}" for name in "ab" for idx in range(20)
    )
    assert errors == []
