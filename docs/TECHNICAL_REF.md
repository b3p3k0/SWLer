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

Invalid values raise `ConfigError` at load time rather than starting with
surprising settings. There are no radio or audio keys yet; they are added with
the cards that need them.

## Protocols

**Planned.** Later cards talk to the radio through `rigctld` (Hamlib model 3073,
19200 baud, PTT NONE — receive only) and capture receive audio from the IC-7300
USB Audio CODEC via FFmpeg. None of that is implemented in Card 0, and no
command path to the radio exists yet.

## Data model

**Planned.** A SQLite station catalog (broadcast and utility stations,
frequencies, schedules) arrives in Card 1. Card 0 has no database and no schema.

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
