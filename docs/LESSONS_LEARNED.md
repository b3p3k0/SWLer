# Lessons Learned

Concise notes from finished work so later cards don't re-solve the same things.

## Card 0

- **Python 3.14 needs Pydantic v2.** Pydantic v1 is unsupported on 3.14. Card 0
  uses no Pydantic directly, but FastAPI pulls Pydantic v2 (2.13.4 here), which
  is the correct and only option on this interpreter.
- **License metadata is PEP 639.** Declare the license as the SPDX string
  `license = "GPL-3.0-only"` plus `license-files = ["LICENSE"]`. The old
  `[project.license]` table form is deprecated and errors on current build
  backends.
- **Single version source.** The package version lives only in `pyproject.toml`.
  Read it at runtime with `importlib.metadata.version("swler")` instead of
  keeping a second `__version__` literal that would drift.
- **Config must be load-bearing, not decorative.** The `swler` console script
  loads the TOML settings and passes host/port/log level into `uvicorn.run`.
  A test mocks `uvicorn.run` and asserts those values arrive, so config can't
  silently be bypassed.
- **Pin after a clean install, then reinstall.** Resolve dependencies once,
  write exact top-level pins into `pyproject.toml`, then reinstall so the tested
  environment actually uses the pins. These are direct top-level pins, not a
  full transitive lock — that decision is deferred to Card 7.
- **Known warning:** FastAPI's `TestClient` emits a Starlette deprecation
  warning that `httpx` with the test client is deprecated in favor of `httpx2`.
  Tests pass; revisit if a future Starlette drops `httpx` support.
