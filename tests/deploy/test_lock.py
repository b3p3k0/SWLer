"""requirements.lock: strict pins only, no editable/local/machine-specific
entries, and top-level versions in lockstep with pyproject.toml."""

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LOCK = (REPO / "requirements.lock").read_text()


def _pins():
    return {
        line.split("==")[0].lower().replace("_", "-"): line.split("==")[1]
        for line in LOCK.splitlines()
        if line and not line.startswith("#")
    }


def test_lock_contains_only_strict_pins():
    for line in LOCK.splitlines():
        if not line or line.startswith("#"):
            continue
        assert re.fullmatch(r"[A-Za-z0-9._-]+==[A-Za-z0-9.]+", line), line
        assert "file:" not in line and "/" not in line and "-e " not in line


def test_lock_matches_pyproject_top_level_pins():
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text())
    pins = _pins()
    for dep in pyproject["project"]["dependencies"]:
        name, version = dep.split("==")
        assert pins.get(name.lower()) == version, dep
    assert "swler" not in pins  # never the editable project itself


def _installed_runtime_closure():
    """Recursive runtime closure of the four roots from installed metadata —
    the same offline walk that generates requirements.lock."""
    from importlib.metadata import distribution, requires

    from packaging.requirements import Requirement

    closure: dict[str, str] = {}
    stack = ["fastapi", "uvicorn", "pydantic", "jinja2"]
    while stack:
        name = stack.pop()
        dist = distribution(name)
        key = dist.metadata["Name"].lower().replace("_", "-")
        if key in closure:
            continue
        closure[key] = dist.version
        for spec in requires(name) or []:
            req = Requirement(spec)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            try:
                distribution(req.name)
            except Exception:
                continue
            stack.append(req.name)
    return closure


def test_lock_equals_installed_runtime_closure():
    """The lock is exactly the installed recursive runtime closure — every
    package with its installed version, nothing extra, nothing missing."""
    assert _pins() == _installed_runtime_closure()


def test_notices_cover_every_runtime_closure_package():
    notices = (REPO / "THIRD_PARTY_NOTICES.md").read_text().lower()
    for name in _installed_runtime_closure():
        assert name in notices or name.replace("-", "_") in notices, (
            f"{name} missing from THIRD_PARTY_NOTICES.md"
        )
