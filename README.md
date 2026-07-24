# SWLer

A receive-only shortwave-listening web app for the Icom IC-7300. You run it on
the machine connected to the radio, then open it from a browser on your LAN or
Tailscale network.

The current build serves a compact responsive Listen and Stations interface,
groups each station's frequencies together, creates the station-catalog
database (stations, channels, schedules, tags) on first run and seeds it with a
curated 201-channel set, and refreshes EiBi-sourced records on demand
from Settings (never automatically). It controls the radio **receive-only**
through an external `rigctld` (live status, server-sent events, tuning) and
streams the radio's **receive audio** as near-live MP3 over HTTP. Radio control
is limited to tuning, receive filters, RF gain, squelch, AGC, preamp,
attenuator, and receive-side noise processing. There is no transmit path of
any kind, and nothing is ever recorded. Quick Scan and saved Scan Sets audition
known catalog frequencies in sequence; they do not sweep a band or invoke the
radio's native scan.

## License

GPL-3.0-only. The full text is in [LICENSE](LICENSE). Third-party dependency
licenses and data-source terms are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Requirements

- Python 3.14
- A POSIX system (developed and tested on Ubuntu 26.04)

## Install

To run the service with the exact tested dependency versions:

```
python3.14 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install -e . --no-deps
```

For development (adds test/lint/type-check tooling, resolves dependencies
freshly):

```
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

## Run as a service (systemd)

```
scripts/install.sh            # or: scripts/install.sh --device /dev/serial/by-id/...
```

The installer renders two user-level units (`swler-rigctld.service`,
`swler.service`) into `~/.config/systemd/user/`, creates
`~/.config/swler/config.toml` from the example **only if absent** (never
overwritten), and reloads the user manager. It deliberately stops there:
enabling/starting, serial-group membership, and boot lingering are manual steps
it prints with the exact commands and expected results —

```
systemctl --user enable --now swler-rigctld.service swler.service
loginctl enable-linger $USER      # services survive logout / start at boot
sudo usermod -a -G dialout $USER  # only if not already in the group
```

The scripts never run sudo, install packages, enable linger, overwrite config,
or delete data. rigctld is loopback-only (`-T 127.0.0.1`), PTT-disabled, and
retried every 10 s while the radio is unplugged — install works without the
radio connected. The native service requires `rigctld_host = "127.0.0.1"` and
an absolute (or `~/...`) `db_path` in the config; the installer refuses
otherwise and explains why. `scripts/check.sh` is a read-only health check (config, tools,
device, permissions, units, local reachability) that prints the manual LAN and
Tailscale verification commands and never probes beyond this machine.

## Backup and restore

The catalog lives in one SQLite file (default
`~/.local/share/swler/swler.db`; `scripts/check.sh` prints the actual resolved
path). Backup is safe while the service runs:

```
sqlite3 ~/.local/share/swler/swler.db ".backup '/path/to/swler-backup.db'"
cp ~/.config/swler/config.toml /path/to/config-backup.toml
```

Restore with the service stopped:

```
systemctl --user stop swler.service
cp /path/to/swler-backup.db ~/.local/share/swler/swler.db
rm -f ~/.local/share/swler/swler.db-wal ~/.local/share/swler/swler.db-shm
systemctl --user start swler.service
```

## Uninstall

`scripts/uninstall.sh` stops and disables the services and removes only the two
unit files. Configuration and the catalog are always kept; the script prints
the exact (clearly labeled, manual-only) commands if you also want them gone.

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
| `seed_catalog` | `true` | Seed the curated starter catalog on first run |

The catalog database is created automatically on first run, at `db_path`
(default `~/.local/share/swler/swler.db`, honoring `XDG_DATA_HOME`), and seeded
once with the curated starter set unless `seed_catalog = false`.

## Radio control

SWLer does not open the serial port itself — run `rigctld` as its own service
and point SWLer at it. For the IC-7300 (receive only, PTT disabled, no `--vfo`):

```
rigctld -m 3073 \
  -r /dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_IC-7300_02028554-if00-port0 \
  -s 19200 -P NONE -T 127.0.0.1 -t 4532
```

The API (same host/port as the web app):

- `GET /api/status` — radio/receiver, audio, shared scan state, catalog counts,
  and the last refresh.
- `GET /api/events` — server-sent events (`status`, `tuning`, `receiver`,
  `meter`, `audio`, `scan`, `catalog`) with heartbeats.
- `POST /api/tune` — JSON `{"frequency_hz": 9930000, "mode": "AM"}`; modes
  AM/USB/LSB/CW within 0.100–30.000 MHz; the response reports the read-back
  from the rig and whether it matched. If rigctld is down the app keeps running
  and reports `connected: false`, reconnecting automatically.
- `PATCH /api/receiver` — change exactly one receive-only control. The web
  interface uses this for filter width, RF gain, squelch, AGC, preamp,
  attenuator, NR, NB, and automatic notch.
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
- `POST /api/stations/{canonical_id}/merge` — permanently merge one custom
  duplicate into a source-backed canonical station while preserving its
  nonconflicting channels, schedules, tags, and notes; JSON, same-origin only.
- `POST /api/sources/eibi/refresh` — manual EiBi refresh (body exactly `{}`;
  same-origin only). Never runs automatically; any failure writes nothing.
- `GET`/`POST /api/scan-sets`, `GET`/`PATCH`/`DELETE
  /api/scan-sets/{id}` — server-persistent named channel queues.
- `POST /api/scan/start` and `POST /api/scan/control` — start the shared
  catalog audition loop or pause/resume/step/stop it.

## The web interface

Open `http://<host>:8073/` in a browser. The opaque masthead and now-playing
strip stay pinned at the top across Listen, Stations, and Settings. Tap
**Listen** to start audio (volume remains local to your device):
`Loading stream…` appears immediately, then changes to `Listening` when audio
plays or `Buffering…` if playback stalls. While audio is requested the control
uses a Stop square; Stop closes the stream and returns to `Audio ready`.

The Listen tab separates **On air now**, **Up next** (seven-day UTC lookahead),
and unscheduled **Watch frequencies**. Each section groups frequencies under
one station heading, with the channel label shown as **Site / service**,
one-tap Tune, search and category filters, manual AM/USB/LSB/CW tuning, and
±1/±5 kHz steps. Desktop uses compact tables and top navigation; phones use
stacked groups and a bottom Listen/Stations/Settings bar. Everything updates
live; tuning from any device briefly reports `Tuning…` on every connected
browser and then returns to the actual audio state.

The sticky receiver strip shows an approximate S-meter and OVF warning, filter
width, and RF gain. Open **Receiver** for squelch, AGC, preamp, attenuator, NR,
NB, and automatic notch. Filter preference is saved per mode in this browser;
the other controls always show the radio's shared, actual state.

Open **Scan** on Listen to audition the current **On air now** results. Search
and category filters carry into Quick Scan; **Include Watch** also adds
unscheduled watch frequencies. Choose a 15/30/45/60-second dwell and whether
the queue loops. Tune/read-back and a short settling interval happen before
each audible dwell. **Pause** holds the current station; Previous/Next step and
remain held; Resume continues; Stop ends only the scan and leaves the current
frequency and audio playing.

**Manage sets** creates named server-shared queues from explicit station
frequencies. Reorder with the arrow controls or drag, or apply
**Round-robin stations** to spread a multi-frequency broadcaster through the
queue. Manual or physical tuning pauses an active scan instead of fighting it.
If the final browser listener disconnects, the scan pauses after 15 seconds and
does not auto-resume. Active runs are shared across browsers but intentionally
do not survive a SWLer restart; saved sets do.

The Stations tab is a station workspace: choose one station, then manage its
metadata and complete frequency table. Add a station with one or more channels
and optional UTC schedules, edit it, add category tags and notes, hide or
restore records, and permanently delete your own custom stations (with
confirmation). A custom duplicate can be merged into a source-backed canonical
station after preview and explicit confirmation. Records that came from a
catalog source can be hidden but not deleted, and editing their identity,
frequency, or mode detaches them so a future source refresh won't overwrite
your changes.

Notes display absolute HTTP(S) links as safe external links. Seeded broadcaster
records link to official sites; utilities, numbers, and pirate watches link to
their reference sources. Existing user notes are never replaced by a catalog
content upgrade.

On first run the catalog is seeded with 31 stations and 201 analog channels:
shortwave broadcasters, time signals, HF aviation and utilities, active/likely
numbers stations, HM01 return-watch frequencies, and North American/European
pirate watches. A saved watch frequency is not an activity or reception claim.
The Settings tab has a **Refresh EiBi schedules** button that
fetches the current EiBi season file on demand and updates the source-backed
records — it never runs automatically and never overwrites your custom
stations, notes, tags, hidden flags, or detached records. Set `seed_catalog =
false` in the config to disable first-run seeding.

Settings also offers Logbook, Blue Dial, and Archive themes, each with System,
Light, and Dark appearance. Those preferences are stored only in the browser.

## Troubleshooting

Run `scripts/check.sh` first — every line is PASS/WARN/FAIL with the fix
spelled out. Service logs: `journalctl --user -u swler.service` and
`journalctl --user -u swler-rigctld.service`. An invalid `config.toml` makes
`swler` exit with a one-line `swler: invalid configuration: ...` message
(exit code 2).

## Known limitations

- No authentication or HTTPS — trusted LAN or Tailscale only, by design.
- The EiBi refresh uses plain HTTP (the host's TLS certificate is expired);
  it is manual-only and any failure changes nothing.
- One shared receiver: the latest tune wins across all devices.
- One shared scan run: control actions from any browser affect everyone.
- Scan dwell is 15–60 seconds plus a fixed 1.5-second post-tune settling
  interval. Signal strength does not auto-hold or skip channels.
- The S-meter label is an approximate Hamlib conversion, not calibrated test
  equipment.
- rigctld restarts every 10 s while the radio is unplugged or powered off —
  intended retry behavior, not a fault.
- Services start at boot only after `loginctl enable-linger` (printed by the
  installer).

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
