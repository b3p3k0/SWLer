"""Loading of packaged JSON seed resources via importlib.resources."""

from __future__ import annotations

import json
from typing import Any


def read_json(filename: str) -> dict[str, Any]:
    from importlib.resources import files

    resource = files("swler.data").joinpath(filename)
    data: dict[str, Any] = json.loads(resource.read_text(encoding="utf-8"))
    return data


def optional_json(filename: str) -> dict[str, Any] | None:
    """Return the resource, or None if it has been removed (e.g. Priyom data)."""
    from importlib.resources import files

    resource = files("swler.data").joinpath(filename)
    if not resource.is_file():
        return None
    return read_json(filename)
