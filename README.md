# SWLer

A receive-only shortwave-listening web app for the Icom IC-7300. You run it on
the machine connected to the radio, then open it from a browser on your LAN or
Tailscale network.

The current build is the v1 foundation: it serves a health page and `/health`
endpoint, and it creates and manages the station-catalog database (stations,
channels, schedules, tags) on first run. **Not supported yet:** radio control,
audio streaming, and any interface for browsing or editing the catalog — those
arrive in later cards, and until then the catalog is storage only.

## License

GPL-3.0-only. The full text is in [LICENSE](LICENSE). Third-party dependency
licenses and planned data-source terms are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Requirements

- Python 3.14
- A POSIX system (developed and tested on Ubuntu 26.04)

## Install

```
python3.14 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Run

```
.venv/bin/swler
```

That loads settings and starts the server. With the default config it listens on
`0.0.0.0:8073`, so open `http://<this-machine>:8073/` from any device on the
network. `http://<this-machine>:8073/health` returns `{"status": "ok",
"version": "..."}`.

`python -m swler` does the same thing.

The server binds all interfaces by default and has no authentication. Keep it on
a trusted LAN or a Tailscale network.

## Configuration

Settings load from `~/.config/swler/config.toml`. If that file is missing, the
built-in defaults are used. Copy the example to start:

```
mkdir -p ~/.config/swler
cp config.example.toml ~/.config/swler/config.toml
```

Keys and defaults:

| Key | Default | Notes |
| --- | --- | --- |
| `app_name` | `SWLer` | Title shown in the page and browser tab |
| `host` | `0.0.0.0` | Interface to bind |
| `port` | `8073` | TCP port |
| `log_level` | `info` | One of: critical, error, warning, info, debug, trace |
| `db_path` | `~/.local/share/swler/swler.db` | Catalog database file (optional) |

The catalog database is created automatically on first run, at `db_path`
(default `~/.local/share/swler/swler.db`, honoring `XDG_DATA_HOME`). It is empty
until later cards add stations.

## Development

Quality commands (all must pass):

```
.venv/bin/python -m pytest
.venv/bin/ruff check .
.venv/bin/mypy src
```

Architecture, configuration, safety, and the card roadmap are covered in
[docs/TECHNICAL_REF.md](docs/TECHNICAL_REF.md) and
[docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md). UI direction mockups
are in [docs/mockups/](docs/mockups/).
