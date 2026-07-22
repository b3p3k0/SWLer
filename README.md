# SWLer

A receive-only shortwave-listening web app for the Icom IC-7300. You run it on
the machine connected to the radio, then open it from a browser on your LAN or
Tailscale network.

The current build serves the responsive Listen and Stations web interface,
creates and manages the station-catalog database (stations, channels, schedules,
tags) on first run, controls the radio **receive-only** through an external
`rigctld` (live status, server-sent events, tuning), and streams the radio's
**receive audio** as near-live MP3 over HTTP. The catalog starts empty; the
seed catalog and source refresh arrive in a later card. The only radio
operations that exist are get/set receive frequency and mode/passband; there is
no transmit path of any kind, and nothing is ever recorded.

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
| `rigctld_host` | `127.0.0.1` | Where the external rigctld listens |
| `rigctld_port` | `4532` | rigctld TCP port |
| `audio_source` | unset | PipeWire/Pulse capture source; unset disables audio |

The catalog database is created automatically on first run, at `db_path`
(default `~/.local/share/swler/swler.db`, honoring `XDG_DATA_HOME`). It is empty
until later cards add stations.

## Radio control

SWLer does not open the serial port itself — run `rigctld` as its own service
and point SWLer at it. For the IC-7300 (receive only, PTT disabled, no `--vfo`):

```
rigctld -m 3073 \
  -r /dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_IC-7300_02028554-if00-port0 \
  -s 19200 -P NONE -T 127.0.0.1 -t 4532
```

The API (same host/port as the web app):

- `GET /api/status` — radio state plus catalog counts and the last refresh.
- `GET /api/events` — server-sent events (`status`, `tuning`, `audio`) with
  heartbeats.
- `POST /api/tune` — JSON `{"frequency_hz": 9930000, "mode": "AM"}`; modes
  AM/USB/LSB/CW within 0.100–30.000 MHz; the response reports the read-back
  from the rig and whether it matched. If rigctld is down the app keeps running
  and reports `connected: false`, reconnecting automatically.
- `GET /api/audio/stream` — the radio's receive audio as 24 kHz mono MP3
  (48 kbps), playable in a browser or `mpv`. Requires the system `ffmpeg`
  (with `libmp3lame`/`libpulse`) and `audio_source` set to the IC-7300 capture
  source — find it with `pactl list sources short`. Encoding starts with the
  first listener and stops ~10 s after the last (max 5). Volume is your
  player's control; the server never records.
- `GET /api/stations` — station list with a per-channel on-air flag and
  server-side `q`/`tag`/`hidden`/`on_air` filters, used by the web interface.
- `POST /api/stations`, `PATCH`/`DELETE /api/stations/{id}`,
  `POST /api/stations/{id}/restore` — station management (create, edit,
  delete-or-hide, restore); JSON, same-origin only.

## The web interface

Open `http://<host>:8073/` in a browser. The Listen tab shows what the radio is
tuned to, an explicit **Listen** button for audio (volume is local to your
device), cards for cataloged stations currently on the air with one-tap Tune,
search and category filters, and manual AM/USB/LSB/CW tuning. Desktop uses top
navigation; phones get a bottom Listen/Stations/Settings bar. Everything
updates live; tuning from any device is reflected on all of them.

The Stations tab manages the catalog: add a station with one or more channels
and optional UTC schedules, edit it, add category tags and notes, hide or
restore records, and permanently delete your own custom stations (with
confirmation). Records that came from a catalog source can be hidden but not
deleted, and editing their identity, frequency, or mode detaches them so a
future source refresh won't overwrite your changes. The catalog starts empty —
add stations here or use manual tuning until the seed catalog lands.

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
