"""YAML reading and writing through libyaml when PyYAML has it (about 8x faster than
the pure-Python code on the global config and project metadata)."""
from __future__ import annotations

from typing import Any

import yaml

_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_SAFE_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


def yaml_safe_load(stream: str | bytes) -> Any:
    return yaml.load(stream, Loader=_SAFE_LOADER)  # nosec B506 - safe loader (C or Python)


def yaml_safe_dump(data: Any) -> str:
    """Block style, keys in the order they have in ``data``."""
    return yaml.dump(data, Dumper=_SAFE_DUMPER, sort_keys=False, default_flow_style=False)


__all__ = ["yaml_safe_dump", "yaml_safe_load"]
