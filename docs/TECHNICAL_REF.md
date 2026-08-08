# SWLer Technical Reference

**Release:** 0.1.0

**Scope:** The code paths, contracts, and operating details behind the shipped
application. For normal installation and use, start with the
[README](../README.md). The [implementation plan](IMPLEMENTATION_PLAN.md)
preserves design history; it is not the user manual.

## Overview

SWLer is a single Python process built on FastAPI, served by Uvicorn. It runs on
the host wired to a receive radio and is reached over HTTP from browsers on a
trusted LAN or Tailscale network. The IC-7300 profile is verified end to end;
the generic profile consumes a conservative subset of an already-working
Hamlib rigctld.

The current build has the scaffold (Card 0), the SQLite catalog (Card 1),
receive-only radio integration with the HTTP API surface (Card 2), near-live
receive-audio streaming through one supervised FFmpeg encoder (Card 3), the
responsive Listen web interface (Card 4), station management (Card 5), the
seed catalog plus manual EiBi refresh (Card 6), and the user-level systemd
services with install/uninstall/check scripts (Card 7).

The v1.1 interface refresh keeps the same runtime and schema. It adds a compact
broadcast-logbook presentation, groups every on-air channel beneath its
station, keeps the now-playing strip pinned across all views, and adds a
transactional operation for merging a user-created duplicate into a
source-backed canonical station.

v1.2 adds typed receive controls, signal/overflow polling, browser-local
themes, layered schedule views, and bundled content version 2. v1.3 adds schema
migration 3 for saved Scan Sets and one server-owned catalog audition loop.
The loop tunes known channels only; native IC-7300/Hamlib band scanning is
never invoked and is not representable through SWLer.

The multi-rig feature adds no schema or runtime dependency. It discovers a
closed receive-only capability subset at each rigctld connection, selects
either the verified `ic7300` profile or conservative `generic` profile, and
hides controls that cannot be safely read back.

## Architecture

At runtime, the browser talks only to SWLer. The app owns catalog and scan
state, delegates receive commands to loopback-only `rigctld`, and starts FFmpeg
only while at least one browser is listening.

```text
 Browser(s)
    │  HTML / JSON / SSE / MP3
    ▼
┌──────────────────────────────────────────────────────────┐
│ SWLer                                                   │
│ FastAPI ─ API guards ─ radio/audio/scan services        │
│    │                       │                    │         │
│    └──── SQLite catalog ───┘                    │         │
└───────────────┬────────────────────────────────┬─────────┘
                │ typed receive commands         │ argv-only process
                ▼                                ▼
      rigctld on 127.0.0.1                 FFmpeg / Pulse
                │                                │
                └──────── radio control/audio ───┘
```

There are three important ownership rules:

1. `RadioService` is the sole owner of radio-command serialization.
2. `AudioService` is the sole owner of the FFmpeg process and listener queues.
3. `ScanService` owns one shared ephemeral run; SQLite owns persistent Scan
   Sets and catalog data.

Current modules (all under `src/swler/`, src layout):

- `config.py` — loads and validates settings from a TOML file into a frozen
  `Settings` dataclass.
- `main.py` — the app factory `create_app(settings=None)` builds a FastAPI app
  whose title comes from `settings.app_name`, and exposes `GET /health` (JSON)
  and the server-rendered application at `GET /`. The module-level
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
- `radio/` — receive-only rigctld integration: `client.py` (the typed wire
  client, capability queries, and the **only** command path; closed
  receive-command allowlist), `profiles.py` (generic and verified IC-7300
  policy), `service.py`
  (`RadioState`, serialized tune coordinator with latest-accepted semantics,
  1 Hz poller, reconnect/backoff), `events.py` (generic named-event
  broadcaster). The lifespan builds one `RadioService` on `app.state.radio`,
  starts the poller, and tears everything down on shutdown.
- `audio/` — receive-audio streaming: `service.py` owns one supervised FFmpeg
  process (spawned argv-only, never a shell), fans MP3 chunks out to bounded
  per-listener queues, starts on the first listener, idle-stops 10 s after the
  last, and restarts with backoff on encoder failure while listeners remain.
  The lifespan builds one `AudioService` on `app.state.audio` sharing the
  radio's event broadcaster.
- `scan/` — `queue.py` resolves immutable Quick Scan or saved-set channel
  snapshots; `service.py` owns the one shared tune/settle/dwell state machine,
  command serialization, listener grace timer, and scan SSE state.
- `api/` — HTTP routers: `guards.py` (same-origin + JSON mutation guard),
  `status.py` (`GET /api/status`), `radio.py` (`GET /api/events`,
  `POST /api/tune`), `audio.py` (`GET /api/audio/stream`), `scan.py` (Scan Set
  CRUD and shared scan control), `stations.py`
  (`GET /api/stations` with server-side filters), `stations_manage.py` (create,
  edit, delete/hide, restore), `ui.py` (`GET /` renders the page).
- `catalog/view.py` — the shared station serialization used by the read and
  management endpoints; `catalog/manage.py` — the `StationManager` service
  (validation, ownership routing, transactional apply, safe custom-to-source
  station merge). `db.py` adds
  `ensure_transaction`, a join-ambient context manager so a multi-statement
  repository method (which opens its own transaction standalone) instead joins
  the management request's single transaction — without the nesting that
  `transaction` rejects.
- `templates/` + `static/` — the Listen interface: one Jinja2 page
  (`listen.html`) and vanilla CSS/JS modules (`state`, `radio`, `audio`,
  `stations`, `scan`, `app`). Both directories resolve from the installed package
  path (never the working directory) and ship inside the wheel.

The app version reported by `/health` is read once from installed package
metadata (`importlib.metadata.version("swler")`), so the version lives only in
`pyproject.toml`.

**Module boundaries**: HTML views and templates live in `src/swler/templates/`,
audio capture in `src/swler/audio/`, and bundled seed-data JSON in
`src/swler/data/`.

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
| `rigctld_host` | string | `127.0.0.1` | must be a string |
| `rigctld_port` | integer | `4532` | 1–65535 |
| `radio_profile` | string | `ic7300` | `ic7300` or `generic` |
| `audio_source` | string | unset | optional; must be non-blank when present; unset disables audio (no source is auto-selected) |
| `seed_catalog` | boolean | `true` | seed the curated starter catalog on first run |

Invalid values raise `ConfigError` at load time rather than starting with
surprising settings.

## Protocols

### rigctld (receive only)

SWLer talks to a separately running `rigctld` over TCP
(`rigctld_host:rigctld_port`, default loopback `127.0.0.1:4532`). The included
unit runs the IC-7300 as Hamlib model **3073** on the stable
`/dev/serial/by-id` device at **19200 baud** with **PTT NONE**. App-only mode
leaves an existing daemon entirely outside SWLer's lifecycle. Both modes must
run **without `--vfo`**, because that option changes command/reply framing.
SWLer uses the Extended Response Protocol (`+` prefix), so ordinary replies
terminate with an `RPRT x` record. Verified against Hamlib 4.6.5 (man page and
a live dummy-backend check):

| Send | Success reply (lines) |
| --- | --- |
| `+F <hz>` | `set_freq: <hz>` · `RPRT 0` |
| `+f` | `get_freq:` · `Frequency: <hz>` · `RPRT 0` |
| `+M <mode> <pb>` | `set_mode: <mode> <pb>` · `RPRT 0` |
| `+m` | `get_mode:` · `Mode: <mode>` · `Passband: <pb>` · `RPRT 0` |
| `+L <level> <value>` | `set_level: <level> <value>` · `RPRT 0` |
| `+l <level>` | `get_level: <level>` · `<value>` · `RPRT 0` |
| `+U <function> <0|1>` | `set_func: <function> <0|1>` · `RPRT 0` |
| `+u <function>` | `get_func: <function>` · `<0|1>` · `RPRT 0` |

At every new connection the client issues only these bounded, read-only
capability queries:

| Send | Purpose |
| --- | --- |
| `\chk_vfo` | reject incompatible VFO-mode framing |
| `+M ?` | modes accepted by `set_mode` |
| `+L ?` / `+l ?` | settable/readable level tokens |
| `+U ?` / `+u ?` | settable/readable function tokens |

Unlike Extended Response Protocol replies, `\chk_vfo` returns one bare
ASCII line: `0` for single-VFO command framing or `1` for explicit VFO
framing. Capability-list replies are otherwise parsed strictly, with one
narrow compatibility exception: Hamlib 4.6.5 may insert an empty separator
record before `RPRT` (observed with `+l ?`). Empty records are ignored only
for the five `?` capability queries; an entirely empty list remains valid.

Advertised tokens are intersected with SWLer's closed allowlist; transmit
tokens never enter the application capability model. Runtime discovery does
not parse `dump_caps`: Hamlib documents that output as human-oriented and not
consistently machine-readable.

Failure replies end with a negative `RPRT` code (mapped to `RigReportError`;
common codes: −1 invalid parameter, −4 not implemented, −5 rig comm timeout,
−6 IO, −8 protocol, −9 rejected, and −11 capability unavailable). The parser is strict: exact echo line
(including set-command arguments, so a corrupted echo is rejected), exact
`Key: value` labels, base-10 integers, strict ASCII decoding, at most 8 lines
per reply, 1024-byte line limit; anything else raises `RigProtocolError`. Bounds: connect timeout 3 s, per-
command reply timeout 2 s.

**Closed receive-only allowlist.** The client's single wire path accepts
command characters `F f M m L l U u`, then checks the exact level/function
token as well. Settable levels are `RF`, `SQL`, `AGC`, `PREAMP`, and `ATT`;
read-only `STRENGTH` is also accepted. Settable functions are `NR`, `NB`, and
`ANF`; read-only `OVF_STATUS` is also accepted. There is no raw command method.
PTT, RF power, AF/mic gain, split, memory, keying, and every unknown token are
unrepresentable.

IC-7300 model-3073 mappings, verified against installed Hamlib 4.6.5
capabilities and real read-back:

- Filter presets: AM 3/6/9 kHz; USB/LSB 1.8/2.4/3.0 kHz; CW
  250/500/1200 Hz.
- AGC: Hamlib 2/5/3 = Fast/Medium/Slow.
- Preamp: 0/1/2 = Off/P1/P2; attenuator 0/20 dB.
- RF gain and squelch are normalized 0..1; the rig may quantize their read-back.

**Connection alignment on error.** Timeout, EOF, oversize/malformed framing,
socket failure, or cancellation closes and discards the connection before the
error propagates. A complete error reply with the exact echo plus one negative
`RPRT` remains aligned and may reuse the socket. In particular, optional
`-4`/`-11` replies downgrade that advertised capability instead of taking core
tuning offline. Core read failures still put the service into backoff
(1 s → 30 s cap).

**Profiles.**

- `ic7300` preserves the verified filter, AGC, preamp, attenuator, and overflow
  mappings above. Discovery can still remove a missing capability.
- `generic` supports the shared AM/USB/LSB/CW modes advertised by the backend
  and sends passband `0`, asking Hamlib to select that rig's default. RF gain,
  squelch, AGC, NR, NB, ANF, and signal strength appear only when advertised.
  Filter presets, preamp, attenuator, and overflow are hidden because their
  numeric meanings are backend/model-specific.

Compatibility is `verified`, `compatible`, `tune_only`, `incompatible`, or
`unknown` before discovery. VFO mode and a zero-mode intersection are
incompatible. An advertised optional getter must work before its setter is
exposed, because every mutation requires honest read-back.

**Tuning and receive controls.** One lock serializes complete tune sequences (validate → set
mode/passband → set frequency → read back both). Latest-accepted semantics: at
most one executing and one pending request; a newer request replaces the
pending one, whose caller gets `superseded`. An executing sequence is never
cancelled mid-flight. Every accepted tune gets a monotonic generation and
publishes started/terminal events. Read-back mismatches are reported
(`verified: false`), not retried. Receiver writes set one field, read every
supported receive field back, and publish the actual values. Core state polls
at 1 Hz, supported signal/OVF at 2 Hz, and supported receive controls every
5 s; unsupported operations are never polled. All share the same lock and skip
while a tune or write is executing.

The signal label uses Hamlib dB approximately: 0 dB = S9, negative values step
six dB per S-unit (clamped S0..S8), and positive values display `S9+N dB`.
This is an operating aid, not calibrated instrumentation.

### Audio

One supervised FFmpeg process captures the configured PipeWire/Pulse source
(for example, the IC-7300 USB Audio CODEC) and encodes 24 kHz mono MP3 at
48 kbps:

```
ffmpeg -hide_banner -nostdin -loglevel error \
  -f pulse -i <audio_source> \
  -ac 1 -ar 24000 -c:a libmp3lame -b:a 48k -f mp3 -
```

Spawned with `asyncio.create_subprocess_exec` from an argv list — never a
shell; the source name is always exactly one argv element.

**Latency budget.** 48 kbps ≈ 6000 bytes/second. Chunks are read in 1024-byte
units (≈ 171 ms of audio) into per-listener queues of 8 chunks — worst-case
server-side lag ≈ 1.4 s. A stalled listener loses its oldest chunks
(drop-oldest); the pump never blocks.

**Lifecycle.** The encoder starts on the first listener and stops 10 s after
the last. Ordinary encoder failure while listeners remain never ends their
streams: the service publishes `error` → `starting` → `running`, respawns with
backoff (1 → 10 s cap), and resumes chunks into the same open responses. Only
client disconnect, idle stop, or app shutdown removes streams — and only app
shutdown sends the stream-ending sentinel. A respawned encoder emits a fresh
MP3 stream header mid-stream; players generally tolerate concatenated MP3, and
the UI can reconnect on `audio` events if one does not. Bounds: first stdout
byte within 5 s of spawn; stderr drained in fixed-size reads into a 4096-byte
ring (feeds error messages); stop escalation `terminate` → 3 s → `kill`.
Nothing is ever recorded, and audio is fully independent of the radio command
path — no transmit interaction exists.

**Supervision guarantees.** The supervisor's exit is atomic retirement: the
demand re-check, the clearing of the supervisor slot, and the final state
publish happen in one locked block, so a listener accepted at any handoff
either revives the retiring supervisor or observes an empty slot and starts a
replacement — no request can be accepted into a dead pipeline. Demand and
shutdown changes set a wake signal that cuts backoff waits short, and demand
is re-checked immediately after every spawn: a child spawned for listeners who
have since left (or during shutdown) is reaped on the spot and can never run
with zero demand. Every registration exit path before the HTTP response takes
ownership — including request cancellation — unregisters the listener.

## HTTP API

Served by the app itself; no auth, no CORS, trusted LAN/Tailscale only.

**`GET /api/status`** — additive status envelope:

```json
{
  "radio":        {"connected", "frequency_hz", "mode", "passband_hz",
                   "rf_gain", "squelch", "agc", "preamp",
                   "attenuator_db", "noise_reduction", "noise_blanker",
                   "auto_notch", "signal", "capabilities",
                   "updated_at", "error"},
  "audio":        {"state", "listeners", "max_listeners", "source",
                   "error", "started_at"},
  "scan":         {"state", "run_id", "source", "queue_length", "index",
                   "dwell_seconds", "loop", "current", "next",
                   "phase_started_at", "phase_ends_at",
                   "pause_reason", "error"},
  "catalog":      {"ready", "stations", "channels"},
  "last_refresh": null | {"source", "season", "status", "started_at",
                           "finished_at", "added", "updated", "skipped",
                           "message"}
}
```

`audio.state` is `unconfigured | stopped | starting | running | error`;
listener-count changes publish `event: audio`; entering `running` clears the
prior `error`; `stopped`/`unconfigured` carry `started_at: null`.

`catalog.stations`/`catalog.channels` count only visible rows (a channel counts
only when it and its parent station are unhidden). `last_refresh` is the most
recent sync run; reading it never triggers a refresh.

`radio.signal` contains nullable `strength_db`/`overflow` and the approximate
human `label`. Unavailable receive controls are null rather than guessed.
`radio.capabilities` contains `profile`, `profile_label`, `compatibility`,
`modes`, per-field `{read, write}` flags, `signal_meter`, `overflow`,
`vfo_mode`, and `discovered`. It is diagnostic state, not permission to send
arbitrary Hamlib operations.

**`GET /api/events`** — server-sent events (`text/event-stream`). Named JSON
events: `status` (radio state; also the initial frame on connect), `tuning`
(`started | completed | superseded | error` with generation and request),
`receiver` (full receive-control read-back), `meter` (signal/OVF), `audio`
(the audio state object, including listener-count changes), `scan` (shared run
transitions), and `catalog` (published after a successful EiBi refresh).
Reconnect snapshots contain both `status` and `scan`. Heartbeat comment every
15 s. Slow subscribers
drop their oldest queued events; disconnecting always unsubscribes.

**`GET /api/audio/stream`** — near-live receive audio, `audio/mpeg`, headers
`Cache-Control: no-store`, `X-Accel-Buffering: no`,
`X-Content-Type-Options: nosniff`. Deterministic precedence: unconfigured →
**503**; listener limit (5) → **429**; otherwise the first chunk is awaited
(10 s) before committing to **200** — a startup failure returns **503** with
the encoder's stderr-derived detail and leaks nothing. The stream pauses
across encoder respawns and ends from the server side only at app shutdown.
Volume is client-local; the server never records.

**`POST /api/tune`** — body `{"frequency_hz": int, "mode": "AM"|"USB"|"LSB"|
"CW", "passband_hz"?: int}`. With the `ic7300` profile, `passband_hz` may be
omitted (approved per-mode default: AM 6000, USB/LSB 2400, CW 500) or be one of
that mode's three presets. The generic profile deliberately ignores a supplied
catalog/browser preset and sends `0`, selecting the backend default. Modes not
advertised by the current daemon fail validation before a set command.
Responses add a monotonic `generation`:

- `200 {"status": "tuned", "requested": …, "readback": …, "verified": bool}`
- `200 {"status": "superseded"}` — replaced by a newer request (normal)
- `415` non-JSON body · `400` missing/malformed `Host` · `403` cross-origin
- `422` validation failure (the radio is never touched)
- `503` radio disconnected or shutting down · `502` rig error/protocol
  violation/timeout during the sequence

**`PATCH /api/receiver`** — a strict JSON object containing exactly one field:
`rf_gain`/`squelch` (numeric 0..1), `passband_hz`, `agc`
(`fast|medium|slow`), `preamp` (`off|p1|p2`), `attenuator_db` (`0|20`),
`noise_reduction`, `noise_blanker`, or `auto_notch`. The response is
`{"changed": <field>, "receiver": <full read-back>}`. Shape/type/range or
current-mode filter errors are 422; an unimplemented/unavailable rig
capability is 409; disconnected is 503; other rig failures are 502. The same
JSON/same-origin guard applies.

**Scan Sets** — `GET /api/scan-sets` lists named sets with ordered
`channel_ids`; `GET /api/scan-sets/{id}` reads one; `POST /api/scan-sets`
creates; `PATCH /api/scan-sets/{id}` atomically replaces metadata and
membership; `DELETE /api/scan-sets/{id}` takes body `{}`. Mutations are strict
same-origin JSON. Names trim to 1–80 characters and are case-insensitively
unique; dwell is 15–60 seconds; membership is an ordered, duplicate-free list
of at most 500 existing channel ids. Empty sets may be saved but cannot start.
A hidden member remains referenced and is skipped only when a run snapshot is
built. A set carries `kind`: `"channels"` (the ordered explicit list) or
`"category"` (a preset recipe: a non-empty, duplicate-free `tags` subset of
the approved vocabulary plus `include_watch`, resolved against the live
catalog each time the set starts). A recipe may not list channels and a
channel set may not carry tags; each is 422. Starting a recipe set resolves
exactly like a category source.

**`POST /api/scan/start`** starts the one shared run. The strict source is
one of three kinds:

```json
{"source":{"kind":"quick","q":"","tag":null,"include_watch":false},
 "dwell_seconds":15,"loop":true,"replace_active":false,
 "passbands":{"AM":6000,"USB":2400,"LSB":2400,"CW":500}}
```

`{"source":{"kind":"category","tags":["Pirates"],"include_watch":true}, ...}`,
or `{"source":{"kind":"set","scan_set_id":3}, ...}` with the same remaining
fields. Quick Scan includes currently `on_air` channels and optionally
unscheduled `watch` channels; it never includes `up_next` or `inactive`.
A category source resolves the same live snapshot over stations carrying any
of the named tags; `tags` is a non-empty, duplicate-free subset of the
approved category vocabulary, and `include_watch` defaults to `true` so
unscheduled categories such as Pirates resolve without extra flags.
Station groups are alphabetic and round-robin while frequencies within a
station are ascending. A saved set keeps explicit order. All three resolve one
immutable snapshot capped at 500 channels and skip modes not advertised by
the connected rig. Empty resolution or an
unconfirmed active replacement is 409; missing set is 404; invalid shape,
dwell, tag, or passband is 422; disconnected radio is 503.

**`POST /api/scan/control`** takes exactly one action:
`{"action":"pause|resume|next|previous|stop"}`. Pause (shown as **Hold** in
the UI) holds the current
channel. Previous/Next tune the adjacent item and remain paused. Resume
re-settles a user-held channel, or safely retunes after manual/external tuning
or a radio error. Stop is idempotent and leaves receive audio and the current
radio frequency unchanged.

The state machine is `starting → tuning → settling (1.5 s) → dwelling
(15..60 s) → next`, ending or wrapping according to `loop`. Phase timestamps
let clients derive progress without one-second server events. A single worker
and command queue never cancel an in-flight tune halfway; run ids prevent stale
work or client responses from replacing a newer run. Manual `/api/tune`,
out-of-band radio polling changes, disconnect/read-back errors, and the last
audio listener remaining absent for 15 seconds pause the run with an explicit
reason. Reconnecting a listener never auto-resumes. Active state is ephemeral:
application shutdown stops it before audio/radio teardown and restart always
begins idle.

**`GET /api/stations`** — read-only projection for the Listen view, evaluated
against one request-consistent UTC instant; `Cache-Control: no-store` because
`on_air` is time-dependent. Visible stations/channels/schedules only:

```json
{"stations": [{"id", "name", "country", "tags": [...],
  "channels": [{"id", "frequency_hz", "mode", "label", "on_air",
                 "schedule_state", "next_on_air_at",
                 "schedules": [{"days_mask", "start_min", "end_min",
                                 "valid_from", "valid_to"}]}]}]}
```

`on_air` is tri-state: `true` (a schedule is active now, from **visible**
schedules only), `false` (schedules exist, none active), `null` (no schedules —
unknown, never implied on-air). The object also carries `source`, `detached`,
`hidden`, `notes`, `user_tags`/`source_tags` (so the UI shows locked source tags
apart from editable user tags), and per-child `hidden`/`user_added`. These are
additive: the Card 4 Listen client reads only the original subset.

`schedule_state` is `on_air`, `up_next`, `watch`, or `inactive`.
`next_on_air_at` is the earliest UTC ISO start within an inclusive seven-day
horizon for `up_next`, otherwise null. Cross-midnight entries remain anchored
to the weekday and validity date on which they start. An expired schedule is
inactive, not silently converted into an unscheduled watch.

Server-side filters (all validated; bad values → 422): `q` (casefold substring
over name, country, notes, tag names, channel labels, formatted MHz, and raw
`frequency_hz`); `tag` (one of the eight approved tags, matched against the
effective set); `hidden` = `exclude` (default, visible-only) / `include` /
`only`; `on_air` = `any` / `yes` / `no` / `unknown`, a station-level aggregate
over visible channels. All evaluated at one request-consistent UTC instant.

**Station management** (`POST /api/stations`, `PATCH`/`DELETE
/api/stations/{id}`, `POST /api/stations/{id}/restore`) — JSON mutations behind
the same-origin guard (DELETE and restore send `{}`), strict Pydantic bodies,
each request wrapped in one transaction. `PATCH` is full desired-state: channels
and schedules are reconciled to the submitted list (entries with an `id` update,
without an `id` are added user-owned, omitted ones are hard-deleted when
user-added or hidden when source-owned). A source-owned schedule may carry only
`{id, hidden}`; its timing is never editable. **Changing** a source-backed
station's name or country, or a source channel's label, frequency, or mode,
**detaches** the whole station — the service compares normalized submitted
values against stored ones, so a full-form resubmission of unchanged fields
never detaches (notes, user tags, hidden flags, and added user-owned children
never detach either). Explicit `null` for `tags`, `channels`, or `hidden` is
rejected with 422 (`country: null` remains a valid clear; omitted fields stay
untouched), and duplicate channel or schedule ids in one payload are rejected
before any mutation. `POST` creates a custom station and requires ≥1 channel; a custom
station may not lose its last channel. `(frequency_hz, mode)` is unique per
station including hidden channels (in-payload duplicate → 422, conflict with a
retained hidden source channel → 409). Empty/whitespace `country`/`label`
normalize to null; `notes` is stored verbatim. Custom stations hard-delete;
source-backed stations hide; `restore` clears only `station.hidden`.

**`POST /api/stations/{canonical_id}/merge`** — permanently folds one
user-created duplicate into one source-backed canonical station. The strict
JSON body is:

```json
{"duplicate_id": 20}
```

Both station ids must exist (**404** otherwise), must differ, the canonical
station must remain source-backed, and the duplicate must be custom
(invalid ownership or identical ids → **409**). The merge is one transaction:

- canonical identity, source ownership, hidden state, and refresh eligibility
  remain unchanged;
- user tags are unioned;
- duplicate notes fill an empty canonical note, or distinct text is appended
  beneath `[From merged station: <name>]`;
- nonconflicting duplicate channels and their schedules move to the canonical
  station;
- an identical frequency/mode keeps the canonical channel, label, and
  visibility while unique user schedules move to it and exact schedule
  duplicates are discarded; and
- only the merged custom station is hard-deleted.

The response contains the serialized canonical station and explicit counters:

```json
{
  "station": {"id": 1, "...": "normal station projection"},
  "counts": {
    "channels_moved": 1,
    "channels_consolidated": 1,
    "schedules_moved": 2,
    "schedules_deduplicated": 1,
    "tags_added": 1,
    "notes_merged": 1
  }
}
```

A validation or persistence failure rolls back every change. The operation
never changes the canonical record's detached state: a still-attached station
remains refreshable, while an already-detached station remains detached.
Either way, merged user-owned data remains outside later source updates.

## Seed catalog & EiBi refresh

**Bundled content.** On first start (unless `seed_catalog = false`)
`catalog/seed.py` loads three JSON resources from `swler/data/` via
`importlib.resources` and inserts 68 stations / 379 analog channels. Each row is keyed
(`stations.source_key` = a canonical project key; channel key `"{hz}:{mode}"`;
schedule key `"{time}|{days}|{valid_from}|{valid_to}"`), so seeding is
idempotent. `app_meta['content_version'] = 5` upgrades existing databases
without a schema migration: missing source-keyed content is added and only
exactly blank notes are backfilled. Nonblank notes, custom records, user tags,
hidden state, edited identity/children, and detached station subtrees remain
untouched. All three resources and the marker update share one transaction.

`seed_eibi.json` (EiBi free-use) and `seed_hfu.json` (HF Underground facts in a
project-curated structure) are required. `seed_priyom.json` (CC BY-NC-SA 4.0)
is optional and the loader tolerates its absence. The catalog includes current
EiBi E06/E11/S06/S11a rows; active/likely Priyom E07/M01/M12/M14/V07/V13/V21/
V32 rows; all 16 HM01 frequencies explicitly marked as an inactive return
watch; North American/European pirate watch groups (expanded from the HF
Underground lists, plus two EiBi-scheduled pirates); the content-version-3
tranche of English-language international broadcasters (Voice of Korea, China
Radio International, BBC World Service, Radio Habana Cuba, and 13 more); and
the content-version-4 oddities: Shiokaze, Furusato no Kaze, the CNR1
Firedrake jammer, KCBS Pyongyang, WWVH, and the Priyom-documented Russian
military markers (The Buzzer S28, The Pip S30, The Squeaky Wheel S32). The
content-version-5 tranche adds music, religious, and domestic broadcasters:
CFRX Toronto, WRNO, WMLK, the Overcomer Ministry, KNLS, TWR Africa, Channel
292, IRRS Shortwave, and Radio Delta International.
EiBi-backed entries are staged from the A26 snapshot through the same parser
the refresh uses so a fresh-seed refresh is a no-op. Every station carries
the approved category tags, including the region vocabulary (Africa,
Americas, Asia, Europe, Middle East, Oceania). Uncertain rows have no
schedule, so they appear only under Watch frequencies. No network is
involved.

**Refresh** (`POST /api/sources/eibi/refresh`, `catalog/eibi.py`). Same-origin
JSON guard, and the body must be **syntactically valid JSON that is exactly
`{}`** — malformed JSON, arrays, `null`, scalars, or any extra key are rejected
with **422** before the single-flight lock is taken and before any network work
begins. Non-blocking single-flight (a concurrent request gets **409**
immediately). The season is derived from the current date around the last-Sunday
DST boundaries (A: late-March..late-October; B otherwise, carrying the year).
The fetcher only ever opens a URL matching the exact allowlist
`http://www.eibispace.de/dx/sked-[ab][0-9]{2}.csv` — any other scheme, host,
port, path, query, or fragment raises before the opener is even built. The file
is fetched (plain HTTP — the host's TLS cert is expired; 20 s timeout, 10 MiB
cap, redirects rejected), decoded Latin-1, and parsed in two tiers:

- **Tier 1 (fatal, zero writes):** NUL or disallowed control characters; header
  whose 11 logical column names (width suffixes stripped) don't match; any data
  line without exactly 11 fields; fewer than 1000 data rows; or, at the selected
  stage, fewer than `ceil(0.6 × selectors)` selectors with a valid candidate or
  fewer than `ceil(0.5 × bundled EiBi channels)` selected channels.
- **Tier 2 (row-level, counted):** a selector-matched candidate row with an
  unparseable time, day token, date, or frequency is skipped and counted; only
  fully valid rows are ever merged.
- **Semantic-invalid gate (fatal, zero writes):** after staging, the refresh is
  rejected when **strictly more than 20%** of candidate rows are semantically
  invalid (`5 × invalid > candidates`, an exact integer comparison; exactly 20%
  is allowed). A *candidate* is a row matching a selector's alias, language, and
  target — rows excluded by those filters are not candidates and count nowhere.
  Deliberate content exclusions are candidates but never invalid: inactive
  (`P=8`) and season-inactive (`P=4` in an A season, `P=5` in a B season) rows,
  digital/teletype `Lng` markers, the marker words
  `alt`/`altFr`/`harm`/`imod`/`irr`/`tent`/`test`/`Test`/`Tests`/`spur`/`Haj`/
  `Ram`, and the **explicit day-token families** we cannot represent — nth
  weekday (`1.Sa`), last week/weekday (`Last7`, `LastSu`), `MF-<day>`
  (`MF-15`), and single calendar dates (`15Sep`) — matched by grammar, not a
  loose contains-a-digit heuristic, so garbage like `9` or `garbage9` counts as
  invalid. *Invalid* means a candidate that passes those checks and still fails
  strict field grammar: times validate raw HHMM components before conversion
  (start `0000..2359`, end `0001..2359` or exactly `2400` — an impossible
  minute like `1260` never normalizes); frequencies must be finite and land in
  100 kHz..30 MHz (the `channels.frequency_hz` CHECK band — an out-of-band row
  never reaches SQLite); persistence is strict digits; explicit dates resolve
  only within the season's own years (a cross-year B-season leap day uses
  whichever year of the pair it exists in; an out-of-season P=1 window date
  takes the nearest season year, never a fabricated one; a date no season year
  can form is invalid). The official season file sits far below the gate;
  rejection writes nothing, including `sync_runs`.

Selection is curated per canonical station by exact alias, language, and target
with a per-station channel cap and deterministic ranking (preferred frequency
first, then target priority, airtime, lowest Hz) — so a matched broadcaster
never imports thousands of rows, and a vanished preferred frequency can be
filled from eligible rows up to the cap. Mode comes from an explicit per-selector
default (never persistence), with Days `USB`/`LSB` and `Lng=-CW` overrides and
rejection of `-HF`/`-TY`/other digital markers. The merge runs in **one
transaction** using the Card 5 guarded repository methods: the refresh never
creates or deletes stations, and custom records, notes, user tags, and hidden
flags are all preserved. A **detached** station's entire subtree is skipped
outright — no additions, updates, or hides ever touch its channels or schedules,
even when the source rows behind it change or vanish (proven by a
subtree-dump-identical regression test). A source channel or schedule absent
from the staged season is **hidden**, never deleted, and only if currently
visible (a user-hidden child is left as-is and not recounted). The same rule
covers a canonical station absent from the season file entirely (tolerated by
the ≥60% selector floor): it stages empty, so its remaining visible source
channels are hidden — reversible from the Stations tab — while the station row,
notes, tags, and user-added children stay untouched. Any
failure at any stage raises `EibiError`, writes nothing (every table, including
`sync_runs`, is byte-identical), and returns **502**; `last_refresh` stays at the
previous success. A success writes exactly one `sync_runs` row (status, season,
and `added`/`updated`/`hidden`/`skipped` — true state transitions only) inside
the same transaction and publishes an `event: catalog` SSE frame.

**`GET /`** — the server-rendered application (Jinja2, autoescaped). One page,
three client-side views (Listen / Stations / Settings; hash-routed) in a
compact broadcast-logbook design. An opaque sticky region contains the
masthead and now-playing strip across all views. Desktop uses compact top
navigation and frequency tables; tablet/mobile use stacked station groups,
with fixed bottom navigation on phones. Breakpoints are mobile ≤767 px,
tablet 768–1023 px, and desktop ≥1024 px. Flat charcoal surfaces, off-white
text, restrained amber, hairline rules, and 0–4 px corners replace gradients,
glow, shadows, pills, and card-heavy spacing. Interactive hit areas remain at
least 44 px.

The client is vanilla ES modules with a small store fed by `/api/status`,
`/api/stations`, and the SSE stream — SSE `status` frames are authoritative
across devices. The Listen view has On air now, Up next, and Watch frequencies.
On air is open; the latter two are disclosures that open for matching search
results. Each groups alphabetically sorted stations and ascending frequencies.
Search covers station, country,
tags, channel label (shown as **Site / service**), formatted frequency, and raw
Hz; category filters apply to the station. Each channel appears in one section.
The actual tuned frequency/mode row is highlighted without a card or glow.
Manual tuning stays compact, open on desktop and collapsed on mobile, with
±1/±5 kHz receive steps.

The sticky receive strip contains the controls enabled by the current
capability report. On the IC-7300 that is a thin signal/OVF indicator, the
current mode's Narrow/Normal/Wide filter, RF gain, and a Receiver disclosure
for squelch, AGC, preamp, attenuator, NR, NB, and ANF that expands in flow
inside the pinned chrome rather than floating over content. Scan setup
(source, categories, dwell, loop, Start) and the preset tiles are fixed
chrome sections below it, always visible; the chrome's measured height is
published as a `--chrome-h` CSS variable so secondary sticky rows (the
Stations header/search/category block, the set builder's queue pane) stack
beneath it. The set builder's station library and queue lists scroll
internally, and library disclosures keep their open state across the
re-renders that update selection counts. Generic rigs show only
advertised, safely readable controls; unavailable controls and modes are
hidden, while read-only controls are disabled. Slider writes debounce for
150 ms and stale responses cannot overwrite newer state. IC-7300 filter names
persist per mode in browser storage; all other displayed values are radio
read-back. Settings exposes the profile, compatibility, modes, and a
clipboard-ready JSON report.
`Tuning…` temporarily overrides the audio text without restarting the stream;
generation ordering prevents an older completion from clearing a newer tune.

Audio playback is owned by the explicit Listen tap (user gesture). The action
immediately changes from Play/Listen to a Stop square and
`Loading stream…`; the browser `playing` event reports `Listening`, and
`waiting`/`stalled` report `Buffering…`. Stop closes and clears the media
stream and returns to `Audio ready`. Across encoder `error → running`
transitions the player reconnects only while the user still wants audio; a
rejected `play()` shows "Tap Listen to resume" instead of retry loops; Stop
and `pagehide` tear the stream down.

The Stations view is master-detail on desktop: a searchable station index at
left and selected-station metadata plus its frequency table at right.
Tablet/mobile use expandable station groups. The denser add/edit dialog labels
each channel separately and collapses schedule fields until needed. Its merge
flow offers a searchable custom-station picker, conflict preview, explicit
irreversible confirmation, completion counts, and a catalog refresh after
success.

Dynamic text is rendered exclusively via `textContent`/`<template>` cloning
(no HTML injection). Station notes recognize only absolute HTTP(S) URLs and
construct external anchors with `noopener noreferrer`; arbitrary HTML and
Markdown remain literal text. Tune feedback covers
pending, verified, read-back mismatch, superseded, and 422/502/503 errors.

Three token-only themes share the same layout: Logbook, Blue Dial, and Archive.
Each supports System/Light/Dark appearance. `swler.theme` and
`swler.appearance`, plus `swler.filter.<MODE>`, are local browser preferences.
Quick Scan also stores `swler.scan.dwell`, `swler.scan.loop`, and
`swler.scan.include_watch` in that browser. Saved-set names, defaults,
membership, and order live in SQLite and are shared across browsers.
An inline head bootstrap applies theme tokens before first paint; a storage
listener synchronizes open tabs. Every palette is contrast-tested at WCAG AA.

**Same-origin guard** (mutations only): `Content-Type` must be
`application/json` (parameters like `charset` accepted). `Host` must be a bare,
well-formed authority. A present `Origin` must be `http`/`https`, match the
request scheme, carry no userinfo/query/fragment and no path beyond `/`, and
its normalized host and effective port (defaults 80/443) must equal the `Host`
authority. Requests without `Origin` (curl) pass.

## Data model

A SQLite catalog at the configured `db_path`. Connections run in autocommit
mode with `foreign_keys=ON`, WAL journaling, and a 5 s busy timeout; the
`transaction()` context manager is the only path that opens an explicit
`BEGIN IMMEDIATE` and it rejects nesting.

Tables (schema version 3):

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
- **app_meta** — application content-version markers, distinct from schema
  versioning.
- **scan_sets** — case-insensitively unique name, dwell seconds (15–60), loop
  default, timestamps; `kind` (`channels`/`category`), JSON `tags`, and
  `include_watch` for preset recipes (migration 4).
- **scan_set_channels** — ordered explicit membership with primary key
  `(scan_set_id, channel_id)`, unique `(scan_set_id, position)`, and cascading
  foreign keys to sets/channels.

**Ownership.** For a source-backed station, a channel or schedule with a
non-null `source_key` is source-owned (a refresh updates or hides it); a NULL
`source_key` is user-added (a refresh never touches it, and it is hard-
deletable). Source-owned records hide instead of hard-deleting. A user edit to a
station's `name`/`country`, or to a source-owned channel's
`frequency_hz`/`mode`/`label`, sets `detached=1` on the whole station and stops
later source overwrites. User-owned state — station `notes`, station/channel/
schedule `hidden`, and `source='user'` tags — always survives a refresh.

Station merge does not add a table or migration. It reuses the same ownership
model: the canonical source row and source-keyed children remain source-owned,
while moved custom children retain null source keys and therefore survive
refresh.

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
`user_version` change. Migration 2 adds `app_meta`; migration 3 adds Scan
Sets; migration 4 adds preset-recipe columns to `scan_sets`.

## Safety

- Receive only. The rigctld client can encode only the typed frequency,
  mode/passband, receive-level, receive-function, signal-strength, and overflow
  operations enumerated above. Command characters and exact level/function
  tokens are enforced in the client's single send path and proven by tests, so
  no transmit-related command (PTT, split, power, keying) can ever reach the
  radio. The included IC-7300 rigctld unit also runs with PTT NONE. An
  independently managed daemon remains the operator's responsibility, but
  SWLer still has no PTT command representation.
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
  `test_schedules_repo.py`, `test_tags.py`, `test_scan_sets.py`);
  source-vs-user preservation
  (`test_preservation.py`); UTC schedule evaluation incl. cross-midnight, Sun→Mon
  wrap, and validity dates (`test_schedule_eval.py`); startup lifespan and
  restart persistence (`test_startup.py`).
- `tests/radio/` — an in-process fake rigctld speaking the exact extended
  protocol with injectable misbehavior (`fake_rig.py`). Client round-trips,
  error mapping, strict-parser rejections, transport/framing discard
  poison-proofing, and aligned negative-`RPRT` reuse
  (`test_client.py`); tune sequencing, latest-accepted concurrency, read-back
  mismatch, cancellation/shutdown lifecycle, poll/reconnect (`test_service.py`);
  broadcaster and SSE stream behavior (`test_events.py`). The fake asserts at
  teardown that only allowlisted commands ever crossed the wire.
- `tests/api/` — same-origin guard matrix (`test_guards.py`); status envelope
  shape/counts/last-refresh (`test_status.py`); tune endpoint status codes,
  SSE endpoint stream + disconnect cleanup, and the `/api/*` route allowlist
  (`test_radio_api.py`); audio endpoint precedence/limit/headers/leak-free
  failure/disconnect cleanup (`test_audio_api.py`); strict Scan Set and shared
  run endpoints (`test_scan_api.py`); Listen page shell,
  forbidden-UI scan, static assets, and no external references
  (`test_ui.py`); the stations projection incl. visibility filtering and
  tri-state `on_air` (`test_stations_api.py`). Browser JavaScript has no Node
  test rig by design; it is kept small and validated by manual browser checks.
- `tests/deploy/` — deterministic service/script tests needing no user
  systemd bus, hardware, or network: unit-template content contracts
  (receive-only flags, loopback, `UMask`, restart policy, token coverage) and
  `bash -n` syntax (`test_units.py`); install/uninstall/check driven inside a
  hermetic sandbox — fake repo, stub `systemctl`/`systemd-analyze`/`id`/tools
  logging every call, PATH restricted to a symlink farm so no host binary can
  leak — proving rendering, XDG handling, config preservation and private
  modes, unsafe-path rejection, absent-device tolerance, the no-sudo/no-apt/
  no-enable/no-start safety contract, bus-less degradation, data preservation,
  and check.sh's read-only fingerprint (`test_install.py`,
  `test_uninstall.py`, `test_check.py`); lock hygiene (`test_lock.py`); and
  `_config_dump.py` under the real interpreter (`test_config_dump.py`).
- `tests/audio/` — fake encoder subprocesses (steady, burst-exit, stderr
  spammer, SIGTERM-ignorer, silent) driving the supervisor: start-on-first-
  listener, newest-data bounds, listener limit, idle stop and its races,
  respawn continuity into held streams, spawn failure, first-byte timeout,
  stderr bounds, kill escalation, shutdown sentinels, event semantics, and the
  no-shell proof (`test_service.py`); a deterministic real-FFmpeg lavfi sine
  integration incl. MP3 sync-byte verification and idle-stop reap
  (`test_integration_ffmpeg.py`).
- `tests/scan/` — catalog/schedule-filtered Quick queues, explicit saved order,
  hidden resolution and round-robin construction; deterministic injected-sleep
  lifecycle tests for settle/dwell/loop, pause/step/resume/stop, in-flight
  tune and replacement races, read-back/radio failures, external tuning, and
  the no-listener grace timer.

**v1.1 acceptance coverage (validated 2026-07-23)** adds audio-state and glyph
transitions, grouped station rendering and ordering, tuned-row highlighting,
merge ownership/conflict/preservation/rollback cases, and a static flat-style
audit. The full suite passes 321 tests; Ruff, strict mypy, all-module
`deno check`, and diff/file-size checks are clean. Chromium visual inspection
passed at 1440 px and 390 px. Manual HI acceptance remains required for real
audio/merge interaction, keyboard and touch feel, the 768 px layout, and
extended sticky-player/no-overflow behavior. The approved illustrative layout
contracts are cataloged in `docs/mockups/README.md`.

**v1.3 automated coverage (validated 2026-07-24)** brings the full suite to
413 tests. Ruff and strict mypy are clean; every browser module passes
`deno check`; static audits reject unsafe HTML insertion, gradients, glow,
pill styling, recording/transmit UI, and unallowlisted API routes. File sizes
remain within the project guardrails. Live IC-7300 behavior and responsive
visual/touch feel remain HI acceptance items.

**Multi-rig automated coverage (validated 2026-07-25)** brings the suite to
434 tests. It covers capability-query framing and transmit-token filtering;
generic/verified profiles; backend-default passband tuning; partial,
tune-only, unsupported, and VFO-incompatible backends; dynamic capability
downgrade without disconnecting core tuning; adaptive status/UI contracts;
and app-only install/check/uninstall ownership. Hardware testing beyond the
existing IC-7300 remains an HI acceptance item.

Run them with `.venv/bin/python -m pytest`. Lint with `.venv/bin/ruff check .`
and type-check with `.venv/bin/mypy src`.

**Hardware acceptance (2026-07-22).** The radio path was accepted against the
real IC-7300: `rigctld -m 3073` on the stable by-id device (resolved to
`/dev/ttyUSB0`), 19200 baud, `-P NONE`, no `--vfo`. `GET /api/status` reported
the live state (9 930 000 Hz, AM, passband 6000); `POST /api/tune` to
9 930 000 Hz AM returned `tuned` with matching read-back and `verified: true`;
a bounded real SSE read carried the same fields; both processes shut down
cleanly. No PTT command was or could be sent.

## Operations

Install into a virtualenv and run the console script:

```
python3.14 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/swler
```

**Setup layering.** `setup.sh` (repo root) is the interactive operator
wizard; `scripts/install.sh` is the unit installer it delegates to. Their
contracts are deliberate inverses: install.sh never runs sudo, apt, pip,
usermod, or loginctl and never enables a service; setup.sh may run exactly
`sudo apt-get install` and `sudo usermod -a -G dialout`, and enable user
services — each only after an individually confirmed prompt, with the manual
command printed on decline and collected into a final deferred-items panel.
setup.sh never renders or verifies units itself, creates
`~/.config/swler/config.toml` only when absent, and edits only
`radio_profile`/`audio_source` — by targeted line replacement validated
through `scripts/_config_dump.py` afterward, with existing values changed
only on explicit confirmation (never under `--yes`). Re-runs are idempotent:
each step detects completed work and skips. The deploy sandbox gains a
setup-specific policy assertion (`assert_setup_policy`): apt-get/usermod
must arrive through sudo, user-scope commands must not, and declined runs
must show no privileged calls at all.

Uvicorn graceful shutdown is capped at five seconds so long-lived SSE
connections cannot block a service restart indefinitely. Connected browsers
reconnect after the replacement process starts. Shutdown stops the active scan
before audio and radio services; no active-run row exists, so a restart never
resurrects receiver motion. `rigctld` remains a typed tune/read-back transport:
SWLer never sends Hamlib's scan command or delegates queue control to the
IC-7300.

Dependency versions are pinned as exact top-level versions in `pyproject.toml`;
`requirements.lock` holds the full resolved runtime closure (fastapi, uvicorn,
pydantic, jinja2 plus transitive dependencies) as installed and tested. It is
generated offline from the venv by walking `importlib.metadata` requirements
from the four roots and contains only strict `name==version` pins — no
editable installs, local file URLs, or machine paths (enforced by
`tests/deploy/test_lock.py`).

Audio streaming requires the system `ffmpeg` binary (8.x verified) built with
`libmp3lame` and `libpulse`, and a running user-session PipeWire/Pulse. The
capture source name is discovered with `pactl list sources short` and set as
`audio_source`.

**Native service.** User-level systemd units are rendered from
`systemd/*.service.in` by `scripts/install.sh` into
`$XDG_CONFIG_HOME/systemd/user/` (default `~/.config/systemd/user/`):

- `swler-rigctld.service` — `rigctld -m 3073 -r <device> -s 19200 -P NONE
  -T 127.0.0.1 -t <rigctld_port>`. Loopback only; no `--vfo` (vfo mode changes
  the reply framing SWLer parses); `Restart=on-failure` + `RestartSec=10`
  keeps retrying while the radio is unplugged and recovers on replug without
  tripping systemd's start rate limit.
- `swler.service` — `<venv>/bin/swler`; `Wants=`/`After=` rigctld (not
  `Requires=`: SWLer keeps running and reports `connected: false` while
  rigctld is down); `Restart=on-failure`, `RestartSec=5`. The unit pins
  `Environment=XDG_CONFIG_HOME=...` and `Environment=XDG_DATA_HOME=...` to
  the values the installer validated, so the systemd runtime always uses
  exactly the config and database that install.sh and check.sh saw — even
  when the user manager's environment differs from the installing shell's.
  Both units carry `UMask=0077` so config, catalog, and runtime files are
  created private.

`scripts/install.sh --external-rigctld` instead renders
`swler-external.service.in` as `swler.service`. It has no `Wants=`/`After=`
relationship with a rigctld unit and installs only the app service. It requires
the configured endpoint to be loopback and never creates, starts, stops,
overwrites, or removes an independently managed daemon. The selected
`radio_profile` remains explicit: normally `generic` for another radio, though
an operator may also use an externally managed IC-7300 daemon.

`install.sh` only prepares files and reloads the user manager: it validates
the config with the app's own loader (via `scripts/_config_dump.py`, which is
also how the scripts honor `XDG_CONFIG_HOME`/`XDG_DATA_HOME` and a custom
`db_path` exactly as the app does), renders the units with strict path
validation (absolute, `A-Za-z0-9._/:@+-` only — the XDG base directories are
held to the same contract because they are baked into the unit; anything
needing shell or systemd quoting fails with a clear message; substitution is
literal bash string replacement, never `sed` on user input), and prints —
never runs — the enable/start, `loginctl enable-linger`, and (for the included
IC-7300 unit) `dialout` group
commands with their expected results. Service restrictions are
enforced up front: `rigctld_host` must be exactly `127.0.0.1` (the native
and app-only paths are intentionally loopback-only), the included rigctld unit
requires `radio_profile = "ic7300"`, and the resolved `db_path` must be absolute
(a relative path is unstable under systemd's undefined working directory; use
an absolute path or `~/...`, which the app expands — the installer never
resolves it against its own cwd). Units are rendered under their exact final
names into a `mktemp -d` staging directory (trap-cleaned), verified there
with `systemd-analyze --user verify` when available (absence is a documented
skip), and only then copied into the unit directory and flipped over by an
atomic same-directory rename before the single `daemon-reload` — a verify
failure leaves any pre-existing units byte-identical and never reloads the
manager. The known stable IC-7300 by-id device path is the default;
`--device` overrides it, and an absent device is a warning, not an error
(systemd retries). It creates `config.toml` from the example only when
absent (directory mode 700, file mode 600). A same-named rigctld unit without
SWLer's signature is never overwritten or removed. `uninstall.sh` removes only
SWLer-owned unit files (bus unavailability is a warning) and keeps config,
data, and foreign rigctld units always; the manual backup/deletion commands it
prints are `printf %q`-quoted
so paths with spaces or quotes cannot break a pasted command, and destructive
commands are printed only for absolute resolved paths (otherwise a prominent
warning replaces them). `check.sh` is a strictly read-only doctor:
venv/Python 3.14, config validity and permissions (WARN when `config.toml`
is group/other-readable; nothing is ever changed), resolved db path
(relative → FAIL), `rigctld_host` agreement with the installed loopback unit
(mismatch → FAIL when installed, WARN otherwise), tools
(rigctld/ffmpeg/sqlite3), device presence, `dialout` membership, unit
install/activity, lingering, listening port, and a local-only `/health`
probe with `curl --noproxy '*'` — `127.0.0.1` for IPv4/any/localhost binds,
`http://[::1]:...` for IPv6 loopback/any binds, and any other configured
host is reported as a manual URL and never probed — plus manual
LAN/Tailscale verification commands.

In detected app-only installations, `check.sh` skips device and `dialout`
checks, checks only the SWLer unit lifecycle, and reports whether the configured
loopback rigctld port is listening without issuing a radio command.

**Backup/restore.** The catalog is one SQLite file (WAL mode). Live-safe
backup with `sqlite3 <db> ".backup '<dest>'"` plus a copy of `config.toml`;
restore with the service stopped, replacing the DB file and removing stale
`-wal`/`-shm` siblings before starting again. `journalctl --user -u
swler.service` (and `-u swler-rigctld.service`) holds the logs; an invalid
config makes `swler` exit code 2 with a single `swler: invalid
configuration: ...` line.

## Licensing

Project code and original project assets are licensed **GPL-3.0-only**
(`LICENSE` holds the canonical GNU GPL v3 text; `pyproject.toml` declares the
SPDX expression `GPL-3.0-only`). Third-party dependency licenses and the terms
of the EiBi and Priyom data sources are documented separately in
`THIRD_PARTY_NOTICES.md`.
