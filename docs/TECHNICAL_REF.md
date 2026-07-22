# SWLer Technical Reference

This document covers architecture, configuration, protocols, data-model
direction, safety, testing, operations, and licensing. Sections describing
later-card work are marked **Planned** — that code does not exist yet, and this
reference will grow as cards land.

## Overview

SWLer is a single Python process built on FastAPI, served by Uvicorn. It runs on
the host wired to an IC-7300 and is reached over HTTP from browsers on a trusted
LAN or Tailscale network.

Card 0 is the foundation: package scaffold, licensing, config loading, and a
health endpoint/page. No radio, audio, catalog, or full UI yet.

## Architecture

Current modules (all under `src/swler/`, src layout):

- `config.py` — loads and validates settings from a TOML file into a frozen
  `Settings` dataclass.
- `main.py` — the app factory `create_app(settings=None)` builds a FastAPI app
  whose title and health-page heading come from `settings.app_name`, and exposes
  `GET /health` (JSON) and `GET /` (an inline HTML health page). The module-level
  `app = create_app()` uses default settings and is the ASGI callable for
  importers of `swler.main:app`.
- `__main__.py` — the console entrypoint (`main()`): it loads settings, builds
  the app with those settings via `create_app(settings)`, and passes the built
  app object to `uvicorn.run(app, ...)` with the configured host, port, and log
  level. Exposed as the `swler` console script and via `python -m swler`.
- `catalog/` — the SQLite catalog (no ORM): `db.py` (connection pragmas,
  transaction context manager, backup, `initialize_database`), `migrations.py`
  (schema + version table), `models.py` (frozen dataclasses), `schedule.py`
  (UTC evaluation), and `repositories/` (one small repository per aggregate).
  The app lifespan calls `initialize_database(settings)` on startup and stores
  the `Database` handle on `app.state.db`.

The app version reported by `/health` is read once from installed package
metadata (`importlib.metadata.version("swler")`), so the version lives only in
`pyproject.toml`.

**Planned module boundaries** (so files stay small as cards land): HTTP routers
move to `src/swler/api/`, HTML views and templates to `src/swler/templates/`,
radio control to `src/swler/radio/`, audio to `src/swler/audio/`, and catalog
persistence to `src/swler/catalog/`. Nothing there exists yet.

## Configuration

Settings load from `~/.config/swler/config.toml` (honoring `XDG_CONFIG_HOME`).
A missing file yields the built-in defaults. `config.example.toml` in the repo
root mirrors the keys.

| Key | Type | Default | Validation |
| --- | --- | --- | --- |
| `app_name` | string | `SWLer` | must be a string |
| `host` | string | `0.0.0.0` | must be a string |
| `port` | integer | `8073` | 1–65535 |
| `log_level` | string | `info` | critical / error / warning / info / debug / trace |
| `db_path` | string | `~/.local/share/swler/swler.db` | optional; `~` expanded, `XDG_DATA_HOME`-aware |

Invalid values raise `ConfigError` at load time rather than starting with
surprising settings. There are no radio or audio keys yet; they are added with
the cards that need them.

## Protocols

**Planned.** Later cards talk to the radio through `rigctld` (Hamlib model 3073,
19200 baud, PTT NONE — receive only) and capture receive audio from the IC-7300
USB Audio CODEC via FFmpeg. None of that is implemented in Card 0, and no
command path to the radio exists yet.

## Data model

A SQLite catalog at the configured `db_path`. Connections run in autocommit
mode with `foreign_keys=ON`, WAL journaling, and a 5 s busy timeout; the
`transaction()` context manager is the only path that opens an explicit
`BEGIN IMMEDIATE` and it rejects nesting.

Tables (schema version 1):

- **schema_migrations** (`version`, `applied_at`) — the authoritative version
  record. `PRAGMA user_version` mirrors it for quick inspection but is not the
  source of truth.
- **stations** — `name`, `country`, `source` (`user`/`eibi`/`priyom`),
  `source_key`, `source_url`, `detached`, `hidden`, `notes`, timestamps. Partial
  unique `(source, source_key)`.
- **channels** — `station_id`, `label`, `frequency_hz` (integer Hz, 100000–
  30000000), `mode` (`AM`/`USB`/`LSB`/`CW`), `passband_hz` (NULL → default by
  mode: AM 6000, sideband 2400, CW 500), `hidden`, `source_key`, timestamps.
- **schedules** — `channel_id`, `days_mask` (bit 0 = Monday), `start_min`
  (0–1439), `end_min` (1–1440, `<> start_min`; cross-midnight when
  `end_min <= start_min`; all-day is `0→1440`), inclusive ISO `valid_from`/
  `valid_to`, `season_code`, `hidden`, `source_key`, timestamps.
- **tags** (`name` unique) and **station_tags** (`station_id`, `tag_id`,
  `source`) with primary key `(station_id, tag_id, source)` so a tag can be both
  user- and source-owned; removing a source's associations leaves user ones.
- **sync_runs** — refresh provenance, populated by the Card 6 refresh.

**Ownership.** For a source-backed station, a channel or schedule with a
non-null `source_key` is source-owned (a refresh updates or hides it); a NULL
`source_key` is user-added (a refresh never touches it, and it is hard-
deletable). Source-owned records hide instead of hard-deleting. A user edit to a
station's `name`, or to a source-owned channel's `frequency_hz`/`mode`, sets
`detached=1` on the whole station and stops later source overwrites. User-owned
state — station `notes`, station and channel `hidden`, and `source='user'` tags
— always survives a refresh.

These rules are enforced in the repositories, not left to callers: every
`update_source_fields` method is a single guarded UPDATE that applies only to a
source-keyed row whose parent station has `source != 'user'` and `detached = 0`,
and returns False otherwise. `edit_frequency_mode` wraps the channel update and
the parent detach in one transaction (it must not be called inside an open
transaction — nesting is rejected).

**Schedule evaluation** (`catalog/schedule.py`, pure, UTC): a schedule is active
when the query date is within the inclusive validity window, the query weekday is
in `days_mask`, and the minute-of-day is in `[start_min, end_min)`. For a cross-
midnight airing the tail after 00:00 is attributed to the previous day, so it is
checked against the previous day's weekday and validity.

**Migrations** run one per transaction (a later failure never undoes an earlier
committed step). An existing populated database is snapshotted to a timestamped
`.bak-*` file before an upgrade, never overwriting an existing backup. A failed
migration rolls back with no schema, data, `schema_migrations`, or
`user_version` change.

## Safety

- Receive only. The design is read-only against the radio; there is no transmit
  path. `rigctld` will run with PTT NONE and a command allowlist when radio
  integration lands.
- No authentication, no CORS, no built-in HTTPS. The server binds `0.0.0.0` by
  default and trusts the network. Run it on a LAN you control or over Tailscale.
- Config values are validated before use.

## Testing

Tests mirror the package under `tests/`:

- `test_health.py` — `/health` returns 200 JSON with a version; `/` returns 200
  HTML; a configured `app_name` appears in FastAPI metadata (`app.title`,
  OpenAPI `info.title`) and in the rendered HTML title and heading.
- `test_config.py` — defaults when the file is absent, TOML overrides, and
  rejection of an out-of-range port and an unknown log level.
- `test_entrypoint.py` — mocks `uvicorn.run` and asserts the entrypoint builds
  the app with the TOML `app_name` and that host, port, and log level reach
  uvicorn, proving config is not decorative.
- `tests/catalog/` — connection/transaction behavior and empty-DB creation
  (`test_db.py`); version table, backup-before-migration, backup collision, and
  rollback-on-error (`test_migrations.py`); repository CRUD, hidden/detached, and
  ownership routing (`test_stations.py`, `test_channels.py`,
  `test_schedules_repo.py`, `test_tags.py`); source-vs-user preservation
  (`test_preservation.py`); UTC schedule evaluation incl. cross-midnight, Sun→Mon
  wrap, and validity dates (`test_schedule_eval.py`); startup lifespan and
  restart persistence (`test_startup.py`).

Run them with `.venv/bin/python -m pytest`. Lint with `.venv/bin/ruff check .`
and type-check with `.venv/bin/mypy src`.

## Operations

Install into a virtualenv and run the console script:

```
python3.14 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/swler
```

Dependency versions are pinned as exact top-level versions in `pyproject.toml`.
These are tested direct pins, not a full transitive lock. A deliberate
production lock (and a native service unit) is deferred to Card 7.

## Licensing

Project code and original project assets are licensed **GPL-3.0-only**
(`LICENSE` holds the canonical GNU GPL v3 text; `pyproject.toml` declares the
SPDX expression `GPL-3.0-only`). Third-party dependency licenses and the terms
of the planned EiBi and Priyom data sources are documented separately in
`THIRD_PARTY_NOTICES.md`.
