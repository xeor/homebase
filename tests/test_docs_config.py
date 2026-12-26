from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from homebase.commands.example import _showcase_config_yaml
from homebase.config.hooks import load_hook_refresh_config, load_hook_specs
from homebase.config.prefs import (
    load_actions,
    load_favorites,
    load_file_view_exclude_patterns,
    load_reconcile_config,
)
from homebase.config.property_defs import load_property_defs
from homebase.core.config_presets import ConfigEnv, build_presets
from homebase.core.constants import (
    BUILTIN_ACTIONS,
    GLOBAL_CONFIG_FILE_NAME,
    HOMEBASE_DIR_NAME,
)
from homebase.workspace.filter_compile import compile_filter_expr
from homebase.workspace.new.config_loader import load_new_sources

_ROOT = Path(__file__).resolve().parent.parent
_YAML_BLOCK = re.compile(r"^```yaml\n(.*?)^```", re.M | re.S)
_KEYS_READ_INDIRECTLY = {"tag_rules", "hooks_pre", "hooks_post"}


def _documented_configs() -> list[object]:
    out: list[object] = [
        pytest.param(_showcase_config_yaml(), id="example-generate"),
        *(
            pytest.param(yaml.safe_dump(preset.fragment), id=f"preset-{preset.id}")
            for preset in build_presets(ConfigEnv(platform="darwin"))
            if preset.fragment
        ),
    ]
    for path in [_ROOT / "README.md", *sorted((_ROOT / "docs").glob("*.md"))]:
        for idx, block in enumerate(_YAML_BLOCK.findall(path.read_text())):
            out.append(pytest.param(block, id=f"{path.name}-{idx}"))
    return out


def _keys_read_by_the_code() -> set[str]:
    keys = set(_KEYS_READ_INDIRECTLY)
    for path in (_ROOT / "src").rglob("*.py"):
        keys.update(re.findall(r'\.get\(\s*"(\w+)"', path.read_text()))
    return keys


def _style_filters(favorites: list[dict[str, object]]) -> list[str]:
    return [
        str(rule["when"])
        for fav in favorites
        for rule in fav.get("style") or []  # type: ignore[attr-defined]
        if rule.get("when")
    ]


@pytest.mark.parametrize("text", _documented_configs())
def test_documented_config_is_read_by_the_code(tmp_path: Path, text: str) -> None:
    config = tmp_path / HOMEBASE_DIR_NAME / GLOBAL_CONFIG_FILE_NAME
    config.parent.mkdir()
    config.write_text(text)
    data = yaml.safe_load(text)

    assert set(data) <= _keys_read_by_the_code()

    actions = load_actions(tmp_path, builtins=BUILTIN_ACTIONS)
    documented_actions = data.get("actions") or {}
    assert set(documented_actions) <= set(actions)
    referenced = {str(f["target"]) for f in data.get("favorites") or []}
    if documented_actions:
        favorites = load_favorites(tmp_path, actions=actions)
        assert len(favorites) == len(data.get("favorites") or [])
        assert referenced <= {str(f["target"]) for f in favorites}

    properties = data.get("properties") or {}
    assert {p.key for p in load_property_defs(tmp_path)} >= {k.lower() for k in properties}
    assert not any("key" in item for item in properties.values())

    views = data.get("reconcile") or {}
    loaded_views = load_reconcile_config(tmp_path)
    for view, settings in views.items():
        for key, value in settings.items():
            assert loaded_views[view][key] == value
    if "files_view" in data:
        assert (
            load_file_view_exclude_patterns(tmp_path)
            == data["files_view"]["exclude_patterns"]
        )
    assert set((data.get("new") or {}).get("sources") or {}) <= set(
        load_new_sources(tmp_path)
    )
    load_hook_specs(tmp_path)
    load_hook_refresh_config(tmp_path)

    filters = data.get("filters") or {}
    expressions = [
        *(filters.get("saved") or []),
        *(filters.get("named") or {}).values(),
        *_style_filters(data.get("favorites") or []),
    ]
    assert {e: hint for e in expressions if (hint := compile_filter_expr(e)[1])} == {}
