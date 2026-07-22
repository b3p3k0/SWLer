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

## Card 1

- **Coherent transactions on 3.14 sqlite3.** Use `conn.autocommit = True` and let
  a single context manager own `BEGIN IMMEDIATE`/`COMMIT`/`ROLLBACK`. Mixing
  `autocommit=False` with an explicit `BEGIN` can leave a PEP 249 transaction
  already open. The context manager rejects nesting (`conn.in_transaction`)
  rather than emulating it with savepoints.
- **Version table, not just `user_version`.** `schema_migrations` is the
  authoritative record; `PRAGMA user_version` only mirrors it. SQLite header
  changes are transactional, so a failed migration rolls back both together.
- **One transaction per migration.** A later failure never undoes an earlier
  committed migration. DDL is applied statement-by-statement (not
  `executescript`, which force-commits and would break atomicity). Snapshot an
  existing populated DB before upgrading; never overwrite a backup file.
- **Ownership by `source_key`.** For source-backed stations, a child (channel or
  schedule) with a non-null `source_key` is source-owned; NULL is user-added.
  Refresh only touches source-keyed children; user-added children are hard-
  deletable while source-keyed ones hide. `station_tags` puts `source` in the
  primary key so user- and source-owned tags coexist and the user's survives
  source removal.
- **Schedule evaluation is start-anchored.** Weekday and validity dates apply to
  the airing's start day; a cross-midnight tail after 00:00 UTC is attributed to
  the previous day. Time is start-inclusive, end-exclusive; all-day is `0→1440`;
  validity dates are inclusive ISO `YYYY-MM-DD` (lexical compare == chronological).
- **Lifespan side effects.** DB init runs in the FastAPI lifespan, so tests that
  don't context-manage `TestClient` don't create a database. Startup tests use
  `with TestClient(...)` and a temp `db_path`.
