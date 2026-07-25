# SWLer — Implementation & Supervisory Plan

The authoritative, HI-approved plan for SWLer v1 and the v1.1 UI/catalog
touch-up, plus the supervisory workflow around them. This document is the
source of truth and does not depend on chat history.

## 1. Product & runtime

A private, receive-only web app for one Icom IC-7300: a curated shortwave
directory with one-click tune, near-live audio, manual tuning, notes,
categories, and manual schedule refresh. Project code and original assets are
GPL-3.0-only; EiBi and Priyom data are attributed separately
(`THIRD_PARTY_NOTICES.md`).

Stack: Python 3.14, FastAPI, Uvicorn, Jinja2, SQLite, FFmpeg, Hamlib `rigctld`,
and semantic HTML/CSS/vanilla JS. No Docker, Node, SPA framework, user accounts,
CORS, or built-in HTTPS. Default bind `0.0.0.0:8073` on a trusted LAN or
Tailscale.

Paths and services:

- Config: `~/.config/swler/config.toml`.
- Database: `~/.local/share/swler/swler.db`.
- Logs: the systemd user journal.
- Runs as user-level services with lingering enabled.

## 2. Roles & supervisory workflow

- **HI** (the human) holds final judgment and owns real-world consequences.
- **PA** turns direction into decision-complete plans with acceptance criteria.
- **RA** (Codex) reviews plans and finished work, prepares task cards and
  downstream prompts, and owns commits.
- **DA** (Claude) implements one approved card at a time and does not expand
  scope on its own.

Normal cadence is one card at a time: confirm → implement surgically → validate →
report PASS/FAIL with exact commands. The RA reviews against this plan and the
code-review standard.

**Autonomy waiver (current).** HI has waived the between-card HI review and
commit gates for Cards 0–7: the RA may approve the per-card plan gates, proceed
card to card, and commit accepted work without pausing for HI between cards. The
DA still **never stages, commits, or pushes**, and **no push to any remote
occurs**. HI retains final authority and may intervene at any time.

## 3. Radio integration (rigctld)

`rigctld` runs as a separate loopback service, bound `127.0.0.1:4532`: Hamlib
model **3073**, the stable `by-id` device already recorded, **19200** baud, **PTT
NONE**. SWLer's allowlist permits only get/set of receive **frequency** and
**mode/passband**, plus the explicitly enumerated receive controls and
read-only signal/overflow fields in the v1.2 section. Explicitly excluded:
generic/raw CI-V, PTT, split, power, keying/Morse, memory operations, and
transmit audio.

Manual tuning: range **0.100–30.000 MHz**; modes **AM / USB / LSB / CW**;
passbands AM **6000**, sideband **2400**, CW **500**. Requests are serialized to
the latest accepted request; the flow is validate → set mode/passband → set
frequency → read back both. Status is polled once per second and pushed over SSE.

## 4. Audio pipeline

A configured PipeWire/Pulse source feeds **one supervised FFmpeg** process
encoding **24 kHz mono MP3 at 48 kbps**, fanned out to bounded per-listener
queues served at `GET /api/audio/stream`. FFmpeg starts on the first listener and
stops **10 seconds after the last**; **max 5** concurrent listeners; old chunks
are dropped on overflow; volume is client-local; every path cleans up; the tap is
an explicit Listen action.

## 5. HTTP API surface

- `GET /api/status`
- `GET /api/events` (SSE)
- `POST /api/tune`
- `PATCH /api/receiver`
- `GET /api/audio/stream`
- `GET/POST /api/scan-sets`
- `GET/PATCH/DELETE /api/scan-sets/{id}`
- `POST /api/scan/start`
- `POST /api/scan/control`
- `GET/POST /api/stations`
- `PATCH/DELETE /api/stations/{id}`
- `POST /api/stations/{id}/restore`
- `POST /api/sources/eibi/refresh`

Mutations are JSON and require same-origin `Origin`/`Host`; no CORS.

## 6. Data model

Tables: `stations`, `channels`, `schedules`, `tags`, their joins, `sync_runs`,
`app_meta`, `scan_sets`, and ordered `scan_set_channels`, plus a schema
version. Migrations and backups are transactional.
Schedules validate as UTC daily / weekdays / cross-midnight / season validity.
Source notes and user tags survive a refresh; editing a source station's identity,
frequency, or mode **detaches** it from its source; hidden stations survive;
custom stations are untouched by refresh.

## 7. Manual schedule refresh & seed catalog

Refresh is **manual only**. The adapter derives the EiBi season, fetches the
fixed-host official semicolon CSV with a **20 s** timeout and **10 MiB** cap, no
off-host redirects, strict staging, **zero DB changes on failure**, and a
transactional merge. It skips inactive / alternative / harmonic / intermod / test
/ tentative / unsupported-irregular / digital-only entries and reports what was
skipped. Priyom provides curated numbers-station seeds only — no scraper or API
dependency.

Initial seed is **40–60 channels** optimized for FM05nc: English international,
music, religious, WWV/CHU, HF aviation, audible utilities, active voice/CW numbers,
a pirate watch, and 9.930 MHz AM; excluding amateur / DRM / digital / unsupported.
The exact manifest is approved during Card 6 planning.

## 8. Cross-card standards

- **Quality gates** (all must pass before a card is done):
  `.venv/bin/python -m pytest`, `.venv/bin/ruff check .`, `.venv/bin/mypy src`.
- **File size:** ≤1200 excellent; 1201–1500 good; 1501–1700 acceptable; above
  1700 stop and propose modularization; above 2000 unacceptable without explicit
  documented approval. Planned module boundaries are in `TECHNICAL_REF.md`.
- **Licensing:** project code/assets GPL-3.0-only (`LICENSE`); dependency and
  data-source terms in `THIRD_PARTY_NOTICES.md`, kept separate.
- **Dependencies:** exact top-level pins in `pyproject.toml`; the full resolved
  runtime closure is pinned in `requirements.lock` (supplied by Card 7 and
  test-proven equal to the installed closure).
- **Every card report** includes: issue/design need, fix, files, before/after
  line counts, exact commands/results, untested areas, HI test needed, and docs
  impact.

## 9. Task cards & acceptance

Legend: **COMPLETE** = built and validated; **PLANNED** = approved scope and
acceptance, implemented when the card is worked.

### Card 0 — Repository foundation and licensing — COMPLETE

Scope: minimal Python 3.14 / FastAPI scaffold (src layout, mirrored tests,
`pyproject.toml`, `.gitignore`, TOML config example), a config-driven `swler`
console entrypoint, a health endpoint/page, GPL-3.0-only licensing with the
canonical GPL v3 text, operator and technical docs, and UI direction mockups. No
radio/audio/catalog/UI-framework/service code.

Acceptance (met): `swler`/`python -m swler` loads `~/.config/swler/config.toml`
(defaults `SWLer` / `0.0.0.0` / `8073` / `info`), builds the app from those
settings (`app_name` drives the FastAPI title and health page), and serves
`GET /health` (JSON with the package-metadata version) and `GET /` (HTML).
`pyproject.toml` declares `license = "GPL-3.0-only"`; `LICENSE` is the unmodified
canonical GPL v3. README and TECHNICAL_REF identify GPL-3.0-only.
THIRD_PARTY_NOTICES listed installed-dependency licenses and — accurate at the
time of Card 0 — recorded EiBi/Priyom as planned, not-yet-bundled sources
(Card 6 later bundled them as separately licensed data files and the notices
were updated accordingly). `docs/mockups/` holds both approved PNGs
marked illustrative. Quality gates pass; the entrypoint serves 200s on
`0.0.0.0:8073`.

Validation run (2026-07-22): 8 tests pass; `ruff` clean; `mypy` clean; `swler`
bound `0.0.0.0:8073`, `/health` → `200 {"status":"ok","version":"0.1.0"}`,
`/` → `200` HTML. Branch `main`, no commits, nothing staged.

### Card 1 — Catalog database and domain layer — COMPLETE

Scope: transactional SQLite init/migrations; station/channel/schedule/tag
repositories; UTC schedule evaluation; hidden/detached/source metadata. No radio,
audio, or full UI.

Accept (met): empty create; persistence; cross-midnight and day-boundary
evaluation; backup before migration; rollback on error; preservation (source
notes/user tags survive, detach-on-edit, hidden survives) tests. Ownership is
keyed on `source_key`: source-keyed children refresh/hide, user-added children
(NULL `source_key`) are preserved and hard-deletable.

Validation run (2026-07-22, post-review fixes): 68 tests pass; `ruff` clean;
`mypy` clean; a throwaway DB initializes at schema version 1 with all seven
tables and six indexes (incl. the partial unique `(channel_id, source_key)` on
schedules), FK and `frequency_hz` CHECK enforced, and `schema_migrations`
seeded. Source-update methods are single guarded statements (source-keyed row,
non-user parent, not detached); channel edit+detach is transactional; the UTC
evaluator rejects naive datetimes. No new dependencies (stdlib `sqlite3`).

### Card 2 — Receive-only radio integration — COMPLETE

Scope: a typed `rigctld` client, request serializer, validation, status poll,
reconnect/backoff, and the status/events/tune endpoints.

Accept: fake-rig tests; malformed/error replies handled; concurrent
serialization; read-back mismatch handling; no generic/raw endpoint; safe
hardware read/tune; **never PTT**.

Validation run (2026-07-22, post-review fixes): 131 tests pass (fake-rig
client/service/events with exact-grammar allowlist proof, poll-backoff and
worker-exception regressions, strengthened latest-accepted concurrency,
non-ASCII and corrupted-echo poison-proofing, same-origin guard matrix with
hardened Host parsing, strict tune body, status envelope, SSE stream +
no-cache/no-buffering headers + disconnect cleanup, route allowlist); `ruff`
and `mypy` clean. Strict exact-echo framing verified against the installed
Hamlib 4.6.5 dummy backend (`rigctld -m 1`, no hardware). No-rigctld smoke
over real HTTP: healthy app, `connected:false` envelope, SSE headers + initial
frame via bounded `curl`, tune → 503, strict body → 422, degenerate Host →
400, cross-origin → 403.

Hardware acceptance (RA-performed, 2026-07-22): port 4532 confirmed free and
the stable by-id device resolved to `/dev/ttyUSB0` with no owner; `rigctld -m
3073` started on the by-id device at 19200 with `-P NONE` and no `--vfo`;
SWLer started against scratch XDG data/config. Initial `GET /api/status`
reported `connected: true`, 9 930 000 Hz, AM, passband 6000, `error: null`;
`POST /api/tune` (9 930 000 Hz AM) returned 200 `tuned` with requested and
readback both 9 930 000/AM/6000 and `verified: true`; the following status
matched; a bounded real SSE read returned `event: status` with the same
fields. SWLer and rigctld shut down cleanly, scratch data was deleted, and no
PTT command was or could be sent.

### Card 3 — Receive-audio streaming — COMPLETE (RA code review + pipe-only real-source check; HI listening pending)

Scope: supervised capture, MP3 streaming, bounded fan-out, listener limits,
status/errors, and cleanup on every path.

Accept: deterministic FFmpeg sine-wave integration; cancellation; failure/restart;
queue overflow; real USB playback.

Validation run (2026-07-22, post lifecycle-review fixes): 165 tests pass —
lifecycle corrections add atomic supervisor retirement (demand re-check, slot
clearing, and final state in one locked block), a wake signal with
predicate-safe stale-wake clearing in the demand gate (first-failure backoff
honored; demand/stop wakeups still interrupt), post-spawn demand/closing
rechecks that reap unneeded children, and cancellation-safe listener cleanup,
each with deterministic regressions run 10/10 under hard timeouts (supervisor
fakes covering
start-on-first-listener, newest-data bounds ≈ 1.4 s budget, listener limit,
idle stop + races, respawn continuity into held streams without sentinels,
spawn failure, first-byte timeout, fixed-size stderr drain bounds, kill
escalation, shutdown sentinels, event semantics, no-shell proof; real-FFmpeg
lavfi sine integration with MP3 sync verification and idle-stop reap; endpoint
precedence 503/429, headers, leak-free first-chunk failure, disconnect
cleanup; envelope audio object; config non-blank validation); `ruff` and
`mypy` clean. No-audio HTTP smoke: unconfigured envelope object, stream → 503,
health/status unaffected, clean shutdown. The DA never captured the real
source.

RA pipe-only real-source check (2026-07-22): loopback rigctld plus a scratch
SWLer tuned and read back 9 930 000 Hz AM passband 6000 with
`verified: true`; the real configured IC-7300 Pulse source streamed
34 604 bytes over a bounded pipe and ffmpeg decoded 5.76 s of 24 kHz mono
48 kbps MP3; active status showed `running`/`listeners: 1`/`error: null`, and
11 s after disconnect `stopped`/`listeners: 0`/`error: null`; nothing was
written to disk; both services stopped cleanly and the scratch data was
removed. Audible HI/browser playback remains pending final HI acceptance.

### Card 4 — Responsive Listen interface — COMPLETE (software; responsive/manual checks pending)

Scope: the approved desktop/mobile visuals, SSE wiring, explicit Listen tap,
search/filter shell, on-air cards, manual tune, errors, and accessibility.

Accept: layouts at 390 / 768 / 1440; 44 px touch targets; keyboard/focus support;
no overflow; **no knobs/meters/waterfall/amateur/transmit** UI.

Validation run (2026-07-22, post-review polish): 172 tests pass (Listen page
shell incl. the polite tune live region and the valid `<details>`/`<summary>`
manual-tuning disclosure; forbidden-UI scan; static assets + no external
references; static-source assertions for token-guarded `aria-busy`, Continuous
schedules, and overflow hardening; stations projection with visibility
filtering and tri-state on-air; existing suites); `ruff`/`mypy` clean. `jinja2==3.1.6` added as an exact direct pin (BSD-3-Clause; MarkupSafe
3.0.3 transitive, from installed metadata). Wheel built and installed into a
scratch venv: `GET /`, static assets, and `/api/stations` all served from a
foreign working directory (templates/static resolve from the package and ship
in the wheel). Dummy-rig + no-audio HTTP smoke: live status through
`rigctld -m 1`, tune 9 930 000 Hz AM `verified: true`, audio honestly
`unconfigured`, empty catalog with `Cache-Control: no-store`. **Tooling
limitation:** snap-confined headless Chromium hung repeatedly on this SSE page
(screenshots also land in its private tmp), so automated visual/DOM renders at
390/768/1440, overflow inspection, and tap-target measurement are recorded as
untested here — they fall to RA alternative tooling or the manual HI browser
pass, which also covers audible playback.

### Card 5 — Station management — COMPLETE (software; responsive/manual checks pending)

Scope: APIs and UI for add / edit / delete / hide / restore / notes / tags /
multiple channels / optional UTC schedules / search / filters / hidden. Approved
tags: International, Music, Religious, Time signals, Numbers, Utilities, Pirates,
Aviation.

Accept: validation; duplicates; persistence; detach; custom hard-delete; source
hide/restore; on-air computation.

Validation run (2026-07-22, post-review corrections): 208 tests pass —
user-schedule timing fields are validated for presence AND non-null (explicit
nulls → 422 with rollback proof; asserts remain only as type-narrowing after
validation, safe under ``python -O``) —
review fixes add detach-only-on-real-normalized-change (full-form resubmission
regression), explicit-null 422s for tags/channels/hidden, duplicate
channel/schedule-id rejection before mutation with unchanged-state proof, a
single replaceable confirm action (no accumulating destructive handlers), a
Stations action live region with surfaced failures, and double-submit guards
on Save/Hide/Restore/Delete — (management API matrix — create/
patch/delete/restore, validation and strict-type rejections, per-station
frequency+mode duplicate 422/409, desired-state channel and schedule
reconciliation, source detach on name/country/label/frequency/mode with
unchanged-is-no-op, atomic rollback on a late failure, tag ownership
preservation; GET server-side `q`/`tag`/`hidden`/`on_air` filters and Card 4
compatibility; `ensure_transaction` unit tests; repo tests for
`set_country`/`set_label`/`update_user_fields`; UI shell + no-innerHTML static
assertions); `ruff`/`mypy` clean. Wheel rebuilt: the new management JS ships in
the package. End-to-end HTTP smoke: create → patch (add channel) → search →
hide → default-excludes-hidden → restore → hard-delete, all correct; the page
renders the real Stations screen. **Tooling limitation carried from Card 4:**
headless Chromium is not retried, so responsive renders at 390/768/1440,
overflow, and tap-target checks fall to RA tooling or the manual HI browser
pass.

### Card 6 — Seed catalog and manual refresh — COMPLETE (software; browser/HI checks pending)

Scope: first return the exact 40–60 channel manifest for RA approval, then the
first-run seed and the transactional EiBi adapter (per §7).

Accept: attribution/licensing; verification dates; skip summary; zero-change on
malformed input; preservation; hidden survives; **no automatic network** access.

Validation run (2026-07-22, post-RA correction pass 2): 263 tests pass. Seeding
installs the approved 47-channel / 19-station starter set (idempotent; optional
Priyom resource may be absent; survives a pre-existing custom station). The EiBi
engine derives the season around last-Sunday boundaries, parses the real A26
file in two tiers (structural fatal / row-level counted; the live file's
malformed `28021` stop is an isolated counted skip, not fatal), curates by
per-selector alias/lang/target with caps and deterministic ranking, and merges
in one transaction preserving custom records/notes/user tags/hidden. RA-found
defects corrected and regression-proven: a **detached** station's entire subtree
is skipped by the merge — changed/removed source rows leave a logical dump of
that subtree identical; a **>20% semantic-invalid candidate** file is fatal and
writes nothing (exactly 20% allowed, boundary-tested; unmatched rows are not
candidates; deliberate inactive/season/day-marker/digital exclusions are
candidates but never invalid; the official A26 passes untouched); the refresh
body must be syntactically valid, exactly-empty `{}` (malformed/array/null/
scalar/extra-key bodies get 422 before the lock and before any fetch); and
`default_fetch` allows only the exact
`http://www.eibispace.de/dx/sked-[ab][0-9]{2}.csv` URL shape, rejecting
everything else before any network I/O (tested without network). A canonical
station absent from the season file stages empty: its visible source channels
are hidden (reversible), user-hidden children and the station row untouched —
documented and tested. A second RA pass hardened the parser grammar: raw HHMM
components validate before conversion (impossible minutes never normalize);
frequencies must be finite and inside the 100 kHz..30 MHz CHECK band (an
out-of-band row classifies invalid instead of raising a raw sqlite error);
explicit dates resolve only within the season's own years (cross-year B-season
leap days work; out-of-season P=1 window dates take the nearest season year —
the strict in-season-only alternative would have invalidated ~40% of official
A26 candidates); and deliberate day tokens are recognized by explicit families
(`1.Sa`, `Last7`, `MF-15`, `15Sep`, `Test`/`Tests`/`spur`), so malformed
numeric/mixed tokens count toward the >20% gate. Every failure class (fetch, parse, plausibility,
invalid-rate) is proven zero-write by a full `iterdump` fingerprint, including
`sync_runs`. `POST /api/sources/eibi/refresh` returns 200/409/422/502 under the
same-origin guard and publishes `event: catalog`; `last_refresh` gained an
explicit `hidden` count. Migration v2 adds `app_meta` and `sync_runs.hidden`.
The wheel ships the three JSON data resources; a live-server smoke confirmed
first-run seeding, the HI signal WTWW 9.930 MHz AM, and a guard-rejected refresh
leaving the database byte-identical. CHU is documented as excluded (service
ceased 2026-06-22). No test or code path touches the network; the fetcher is
injected in tests. Browser responsive/keyboard checks remain the manual HI pass
(headless Chromium still tooling-blocked, not retried).

### Card 7 — Native service, documentation, and final QA — COMPLETE (software; reboot/LAN/HI checks pending)

Scope: user-level `swler-rigctld.service` and `swler.service`; safe native
install/uninstall/check scripts; config validation; boot guidance; docs. Scripts
**never** silently install packages, enable linger, overwrite config, delete
data, or expose/publicly configure the service.

Accept: restart/reboot survival; missing radio/audio handled; LAN/Tailscale
reachability; backup/restore; regression; dead-code sweep; docs/notices/license
review; file-size audit.

Validation run (2026-07-22, post-RA review): 315 tests pass. Unit templates
render rigctld loopback-only with the exact approved parameters (model 3073,
19200, PTT NONE, no `--vfo`, the stable by-id device as deterministic default,
`--device` override, absent device tolerated with a warning) and `UMask=0077`
on both units; SWLer `Wants=` rigctld, never `Requires=`, and pins
`Environment=XDG_CONFIG_HOME/XDG_DATA_HOME` to the installer-validated values
so the systemd runtime uses exactly the config and database install/check saw.
`install.sh` prepares files and reloads the user manager only — enable/start,
linger, and dialout are printed manual steps with expected results; config.toml
is created 700/600 only when absent and never overwritten; paths (including
the XDG base directories) are strictly validated and rendered by literal
substitution; units are staged in `mktemp -d` under final names, verified with
`systemd-analyze --user verify` when available (absence is a documented skip),
then atomically replaced before the single daemon-reload — a verify failure
leaves pre-existing units byte-identical and never reloads; native setup is
refused unless `rigctld_host` is exactly 127.0.0.1 and the resolved `db_path`
is absolute. `uninstall.sh` removes only its two unit files (bus-less
operation degrades to warnings) and always keeps config/data; its printed
backup/cleanup commands are `printf %q`-quoted and destructive commands appear
only for absolute resolved paths. `check.sh` is read-only, reads configured
host/ports/db_path through the app's own loader, FAILs on rigctld_host
mismatch (with the unit installed) and on a relative db_path, WARNs on
group/other-readable config permissions, probes `/health` local-only with
`curl --noproxy '*'` (127.0.0.1 for IPv4/any binds, `[::1]` for IPv6 binds,
manual URL otherwise), and reports device presence separately. All proven by
hermetic sandbox tests (stubbed systemctl/tools, restricted symlink-farm PATH,
call-log safety assertions, fingerprint no-write proof) with no user bus,
hardware, or network. `requirements.lock` pins the resolved runtime closure
and is test-proven exactly equal to the installed recursive closure, with
THIRD_PARTY_NOTICES coverage of every closure package also test-enforced.
`__main__` exits 2 with one readable line on invalid config. LICENSE proven
byte-identical (sha256) to the canonical GPL-3 text in
`/usr/share/common-licenses/GPL-3`. Reboot survival, real LAN/Tailscale
reachability, audio audibility, and browser checks remain the manual HI pass.

## 10. Downstream Claude (DA) planning prompt convention

Each card is handed to the DA as a scoped, copy-paste prompt with the same shape,
used for Card 0 and every card after:

- **Inspect the existing repository first.**
- **Return a plan only; do not edit files until the RA approves the plan.**
- The plan lists that card's scope, exclusions, tests, docs, risks, and rollback.
- **Do not commit or push.**

Under the current autonomy waiver, the RA may approve these per-card plan gates
and proceed without pausing for HI or committing between every card; the DA still
never commits or pushes.

## 11. Final HI acceptance

End-to-end checks HI runs to accept v1:

1. Direct IC-7300 to 9.930 MHz AM.
2. Open the host and a phone.
3. Tune the saved 9.930 station.
4. Read back 9.930 AM.
5. Listen and compare to the radio.
6. Tune another station; audio follows.
7. A custom station persists across restart.
8. A source station hidden by the user survives an EiBi refresh.
9. Search, categories, notes, on-air, and manual modes work.
10. Radio and audio disconnect and recover.
11. Reachable over LAN and Tailscale.
12. Clean desktop and mobile UI with no transmit controls.

## 12. Assumptions

- FM05nc is a stored location, not a primary mobile use case.
- One shared receiver; the latest valid tune wins.
- Trusted LAN or Tailscale; HTTP by default with HTTPS handled externally.
- MP3 streaming chosen over WebRTC.
- Out of scope: logging/recording, waterfall, propagation, transmit, DRM, and
  amateur operation.
- A private repository does not change GPL obligations.

## 13. Current status

Cards 0–6 committed (`7da92e9`, `ab8faf3`, `b1b7a41`, `c650320`, `933764e`,
`995191a`, `eed55ac`). Cards 0–7 are complete in software and accepted after
RA review. HI reported on 2026-07-23 that v1 is working well; any individual
items from the formal checklist not separately recorded remain unclaimed.
Working on branch `main`; no push to any remote.

## 14. v1.1 — Broadcast-logbook UI and station consolidation

The approved v1.1 direction is a compact, flat, information-dense
**broadcast logbook**. It removes gradients, glow, shadows, oversized padding,
large radii, pill overload, and card-heavy station presentation while
preserving 44 px interaction targets and every receive-only safety invariant.
There is no Node/frontend framework, new runtime dependency, database
migration, radio-protocol change, or audio-server change.

Approved illustrative layout contracts:

- [Desktop Listen](mockups/v1.1-desktop-listen.png)
- [Desktop Stations](mockups/v1.1-desktop-stations.png)
- [Mobile Listen](mockups/v1.1-mobile-listen.png)
- [Mobile Stations](mockups/v1.1-mobile-stations.png)

For v1.1 Codex and its bounded subagents perform the implementation; the root
Codex agent reviews and owns local commits. Claude is not used.

### v1.1 Card 1 — Flat visual foundation and global player — COMPLETE (software)

- One opaque sticky application-chrome region holds the masthead and
  now-playing strip across Listen, Stations, and Settings.
- Stopped uses Play/Listen; requested or playing uses a Stop square. State text
  progresses through `Loading stream…`, `Listening`, `Buffering…`, and
  `Audio ready` from the corresponding browser media events.
- Breakpoints: mobile ≤767 px, tablet 768–1023 px, desktop ≥1024 px.

Accept: player remains visible and usable while navigating/scrolling; Stop
actually closes the stream; accessible labels track the glyph and visible
state; flat-style and 44 px target contracts hold.

### v1.1 Card 2 — Grouped Listen directory — COMPLETE (software)

- Render one alphabetically sorted station group with every on-air channel
  sorted by frequency; show the existing channel label as **Site / service**.
- Search covers station, country, tags, channel label, and frequency; category
  filters apply at station level.
- Highlight the actual tuned frequency/mode row. Desktop uses a compact table;
  mobile uses stacked rows without horizontal page overflow.
- Manual tuning stays compact, open on desktop and collapsed on mobile.

Accept: WRMI, Radio Romania, and other multi-frequency organizations appear
once with all active channels; search/filter/tune behavior and honest
loading/empty/error states remain correct.

### v1.1 Card 3 — Station workspace and safe duplicate merge — COMPLETE (software)

- Desktop Stations becomes a searchable master-detail workspace; smaller
  layouts use expandable station groups. Channel forms are denser and schedule
  fields stay collapsed until needed.
- Add `POST /api/stations/{canonical_id}/merge` with the strict body
  `{"duplicate_id": <integer>}`. Only a source-backed canonical station and a
  distinct custom duplicate may be merged.
- One transaction preserves canonical source identity and refresh eligibility,
  unions user tags and distinct notes, reparents nonconflicting custom
  channels/schedules, consolidates frequency/mode conflicts into the canonical
  channel with unique user schedules, then deletes only the custom duplicate.
- The UI supplies a searchable custom-station picker, conflict preview,
  irreversible confirmation, completion summary, and catalog reload.

Accept: 404/409 ownership cases, note/tag/channel/schedule preservation,
conflict deduplication, complete rollback on failure, restart persistence, and
later EiBi-refresh survival are proven.

### v1.1 Card 4 — Documentation, regression, and HI handoff — COMPLETE (software)

- Keep the README short; record architecture and transactional merge rules in
  the technical reference; preserve the approved mockups as illustrative
  references.
- Run pytest, Ruff, mypy, file-size audit, package/static checks, and the
  receive-only/forbidden-UI scans.
- RA reviews and commits accepted work locally; no push.

Software validation run 2026-07-23: 321 pytest tests passed (one known upstream
Starlette TestClient deprecation warning); Ruff and strict mypy are clean; all
browser modules pass `deno check`; `git diff --check`, package/static-asset
checks, receive-only/forbidden-UI scans, mockup byte-integrity checks, and the
file-size audit pass. Chromium visual inspection passed at 1440 px and 390 px.
The live user service restarted in five seconds with three SSE clients
connected, returned healthy, and accepted their automatic reconnections.
Real audio timing, merge interaction, keyboard/touch feel, 768 px inspection,
and the complete HI checklist below remain unclaimed until HI runs them.

## 15. v1.1 HI acceptance

1. At 390, 768, and 1440 px, confirm the pinned player never obstructs content
   and the page has no horizontal overflow.
2. Listen immediately reports `Loading stream…`, then `Listening`; a stall
   reports `Buffering…`; the active control is a Stop square and closes audio.
3. Confirm WRMI and Radio Romania render once with all on-air frequencies.
4. Verify search, categories, row highlighting, Tune, manual modes, keyboard
   focus, and touch targets.
5. Create a throwaway custom duplicate, preview and merge it into a
   source-backed station, then verify notes, tags, channels, schedules, restart
   persistence, and EiBi-refresh survival.
6. Confirm flat styling has no gradients, glow, excessive cards/pills, or
   transmit controls.

## 16. v1.2 — Receiver controls, themes, and expanded directory

The v1.2 addendum supersedes the older receive-command/catalog limits above.
It keeps the same native runtime, database schema, trusted-network model, and
receive-only boundary. Codex and bounded Codex subagents implemented and
reviewed the cards; Claude was not used.

### Card 1 — Typed receiver controls and tuning state — COMPLETE (software)

- Expand the rigctld wire allowlist only for receive-side filter, RF gain,
  squelch, AGC, preamp, attenuator, NR, NB, ANF, signal strength, and OVF.
- Add strict one-field `PATCH /api/receiver`, actual read-back, separate
  core/meter/receiver polling, and additive SSE events.
- Give tunes monotonic generations and started/completed/superseded/error
  events so stale work cannot clear a newer `Tuning…` state.

Accept: exact model-3073 mappings; malformed/unknown/transmit commands rejected;
serialized writes; strict API/guard/error behavior; fake-rig coverage.

### Card 2 — Sticky receiver UI and three themes — COMPLETE (software)

- Keep signal/OVF, filter, and RF gain visible; place squelch, AGC, preamp,
  attenuator, NR, NB, and ANF in a compact Receiver disclosure.
- Keep audio connected during tune; restore its real Loading/Listening/
  Buffering/Audio-ready state after terminal tune feedback.
- Add Logbook, Blue Dial, and Archive themes with System/Light/Dark appearance,
  early pre-paint application, cross-tab updates, and per-mode filter
  preferences.
- Preserve the flat broadcast-logbook layout, 44 px targets, and no-gradient/
  no-shadow/no-knob contract.

Accept: generation-safe tuning/receiver request races, WCAG AA palettes,
browser-local persistence, keyboard labels, responsive structure.

### Card 3 — On air, Up next, and Watch — COMPLETE (software)

- Calculate the earliest visible UTC schedule occurrence inside an inclusive
  seven-day horizon, preserving start-day weekday/date semantics across
  midnight.
- Add `schedule_state` and `next_on_air_at` without removing the existing
  tri-state `on_air`.
- Render each channel once under On air now, Up next, Watch frequencies, or
  nowhere when its schedule is inactive/expired. Search opens matching
  disclosures.

Accept: weekday/horizon boundaries, cross-midnight, validity, hidden schedules,
deterministic order, focus-safe background refresh.

### Card 4 — Content version 2 and linked notes — COMPLETE (software)

- Transactionally upgrade existing catalogs with missing source-keyed content
  and exactly-blank note backfills; leave custom/user/hidden/detached state
  untouched.
- Bundle 31 stations / 201 supported analog rows across EiBi, Priyom, and HF
  Underground resources. Include current/likely active numbers families, all
  16 HM01 inactive return-watch rows, and three pirate-watch groups.
- Link seeded broadcaster/reference URLs by recognizing only absolute HTTP(S)
  text and constructing safe external anchors.

Accept: idempotence, zero-write rollback, attribution/licensing separation,
no automatic network, minimum 100 rows, truthful active/watch classification.

### Card 5 — Documentation and validation — COMPLETE (software)

Software validation on 2026-07-23:

- `377 passed` with one known upstream Starlette TestClient warning.
- Ruff, strict mypy, Deno module checks, and `git diff --check` pass.
- Independent frontend review found no blocker/required issue after receiver
  state, tuning generation, stale-response, focus, and reconnect corrections.
- Real model-3073 smoke read every new receive control and signal/OVF, wrote
  each current value back safely, and verified a same-frequency/mode tune.
  No PTT or other radio-output command was sent.
- Fresh runtime: 31 stations / 201 channels; 20 on air, 68 up next, and 113
  watch rows at the smoke-test instant.

The snap-confined Chromium screenshot attempt again timed out on the live SSE
page and produced no artifact. Browser feel/overflow, actual audio, themes, and
real tune transitions remain the HI pass below.

## 17. v1.2 HI acceptance

1. At 390, 768, and 1440 px, inspect all three themes in light and dark.
2. Confirm sticky chrome and the Receiver disclosure do not obstruct content
   or create horizontal page overflow.
3. Start audio, tune several rows, and confirm `Tuning…` returns to the correct
   audio state without restarting the stream.
4. Exercise the three filter widths per mode, RF gain, squelch, AGC, preamp,
   attenuator, NR, NB, and ANF; confirm UI/radio read-back agree.
5. Confirm signal movement and OVF behavior are useful but visually restrained.
6. Search/filter all three directory sections; verify scheduled rows and
   unscheduled watch rows are clearly different.
7. Confirm HM01 says inactive return watch and seeded notes open safe,
   relevant external links.
8. Restart SWLer: catalog data persists; theme/filter preferences remain
   browser-local.
9. Confirm no radio-output path, waterfall, gradient, glow, pill overload, or
   excessive card styling appeared.

## 18. v1.3 — Catalog audition scanning (APPROVED PLAN)

SWLer v1.3 adds an application-managed loop over known catalog channels. It
does **not** sweep frequency ranges, use IC-7300 scan memories, or expose
Hamlib's generic scan command. Each step uses the existing typed receive-only
tune/read-back path, keeps the browser audio stream connected, and remains
visible to every browser through shared server state.

Approved layout references:

- `docs/mockups/v1.3-scan-set-builder.png`
- `docs/mockups/v1.3-scan-paused-responsive.png`

The mockups are hierarchy and behavior contracts, not literal station data or
pixel specifications.

### Decisions

- Hybrid entry points: Quick Scan snapshots the current Listen filters; named
  Scan Sets store explicit channels in SQLite and are shared by all browsers.
- Quick Scan includes On air now by default, can explicitly include Watch
  frequencies, and never includes Up next. Search/category filters are
  preserved in the queue snapshot.
- Multiple channels are ordered round-robin by station so one broadcaster
  cannot monopolize the beginning of a run. A saved set may subsequently be
  reordered explicitly.
- Dwell is an integer from 15 through 60 seconds. The UI offers 15/30/45/60;
  default is 15. A fixed 1.5-second post-read-back settling interval is outside
  the advertised dwell.
- Loop is enabled by default and may be disabled per run or saved-set default.
- Pause holds the current frequency indefinitely. Previous/Next while paused
  tune one queue entry and remain paused; Resume restarts timed progression.
  Stop leaves receive audio and the radio on the current channel.
- One scan run exists for the one shared receiver. All browsers see and may
  control it. Starting a replacement requires explicit confirmation.
- A manual/API tune or a physical frequency/mode change pauses the run before
  the scanner can fight the user.
- When the final audio listener disappears, a 15-second grace timer begins. If
  no listener returns, the run pauses with reason `no_listeners`; reconnecting
  never resumes it automatically.
- Saved sets persist. Active runs are intentionally ephemeral and never resume
  after application restart.
- S-meter data remains informational. v1.3 does not auto-hold on strength,
  squelch, voice detection, or DCD.

### Card 1 — Scan-set schema and repositories — COMPLETE

Add schema migration 3, with the existing backup-before-upgrade and
one-migration-per-transaction guarantees:

```text
scan_sets
  id, name (unique case-insensitively), dwell_seconds, loop,
  created_at, updated_at

scan_set_channels
  scan_set_id, channel_id, position
  PK (scan_set_id, channel_id)
  UNIQUE (scan_set_id, position)
  FKs cascade when a set or channel is deleted
```

Repository operations create, list, read, replace, rename, and delete sets.
Names are trimmed, 1–80 characters, and case-insensitively unique. Dwell is
15–60 seconds. Membership is an ordered, duplicate-free list of existing
channel IDs; empty sets may be saved but cannot start. Hidden channels remain
referenced but are skipped when a run snapshot is built. Source refreshes keep
the reference because they update/hide rather than replace source-owned
channels; hard deletion removes membership through the foreign key.

Acceptance: empty-DB migration, populated-DB backup, rollback on injected
failure, restart persistence, case-insensitive duplicate rejection, order
replacement, channel-delete cascade, hidden/reference behavior, and no changes
to station/source preservation rules.

Validation: 385 tests pass; Ruff and strict mypy are clean. Migration 3,
repository validation, atomic replacement, cascade behavior, and direct
database constraints have dedicated coverage.

### Card 2 — Shared scan service and queue construction — COMPLETE

Add one `ScanService` owned by application lifespan. Its public immutable state
is additive to `/api/status` and publishes `event: scan` only on transitions:

```text
state:
  idle | starting | tuning | settling | dwelling | paused | error
run_id, source, queue_length, index, dwell_seconds, loop
current, next
phase_started_at, phase_ends_at
pause_reason, error
```

Clients derive countdown display from UTC `phase_ends_at`; the server does not
publish one event per second.

The run state machine is:

```text
start
  → build immutable queue snapshot
  → tune/read back
  → settle 1.5 s
  → dwell 15..60 s
  → next
  → stop at end or loop to first
```

Quick queues are constructed server-side from the same catalog projection and
UTC schedule classification used by Listen. Inputs are strict `q`, `tag`, and
`include_watch`; Up next/inactive entries are excluded. Saved queues resolve
their explicit channel IDs against current visible station/channel rows.
Candidate count is capped at 500.

Round-robin ordering takes the next channel from each alphabetically ordered
station in turn, while each station's channels remain ascending by
frequency/mode. Explicit saved order is retained unless the user invokes the
round-robin reorder operation in the builder.

Each step uses `RadioService.tune()` and existing passband validation. The
start request supplies the initiating browser's approved per-mode filter
preferences; fallback is the channel passband and then the existing mode
default. RF gain, squelch, AGC, preamp, attenuator, NR, NB, and ANF are not
modified.

The scan service never holds its state lock while awaiting a radio operation.
Every asynchronous result is checked against `run_id` before it can update
state, preventing stale tune/timer completion after replacement, pause, Next,
or Stop. A pause requested during an in-flight tune takes effect immediately
after that safe tune completes; the tune itself is never cancelled halfway.

Audio listener transitions feed a replaceable 15-second no-listener timer.
Radio status changes outside the expected scan tune pause the run as
`external_tune`. Shutdown stops the scan service before audio and radio
services; no active-run row is written.

Acceptance: deterministic injected-clock tests for settle/dwell/loop/once;
empty/one/many queues; round-robin order; Previous/Next in running and paused
states; pause/stop/replacement races; stale timer/tune suppression; tune
failure; manual/external tune; radio disconnect; zero-listener grace and
reconnect; multiple listeners; shutdown; and proof that only existing typed
receive tune commands reach the fake rig.

Validation: 402 tests pass; Ruff and strict mypy are clean. Queue filtering,
round-robin and explicit ordering, lifecycle transitions, in-flight tune
serialization, stop/replacement races, failure pausing, external tuning, and
the no-listener grace period have dedicated deterministic coverage.

### Card 3 — Strict APIs and shared-state integration — COMPLETE

Add same-origin JSON APIs:

```text
GET    /api/scan-sets
GET    /api/scan-sets/{id}
POST   /api/scan-sets
PATCH  /api/scan-sets/{id}
DELETE /api/scan-sets/{id}

POST   /api/scan/start
POST   /api/scan/control
```

Set create/replace payload:

```json
{
  "name": "Night broadcasters",
  "dwell_seconds": 15,
  "loop": true,
  "channel_ids": [41, 72, 9]
}
```

Start uses a strict discriminated source:

```json
{
  "source": {
    "kind": "quick",
    "q": "",
    "tag": "International",
    "include_watch": false
  },
  "dwell_seconds": 15,
  "loop": true,
  "replace_active": false,
  "passbands": {"AM": 6000, "USB": 2400, "LSB": 2400, "CW": 500}
}
```

or:

```json
{
  "source": {"kind": "set", "scan_set_id": 3},
  "dwell_seconds": 15,
  "loop": true,
  "replace_active": false,
  "passbands": {"AM": 6000, "USB": 2400, "LSB": 2400, "CW": 500}
}
```

Control contains exactly one action:

```json
{"action": "pause | resume | next | previous | stop"}
```

Start returns the full shared scan state. An active run with
`replace_active=false`, invalid state transition, empty resolved queue, or
unsupported action returns 409. Missing records return 404; validation is 422;
radio unavailable is 503; rig/protocol failure follows the existing 409/502
mapping. Pause and Stop are idempotent where doing so cannot hide an error.

`POST /api/tune` first requests a scan pause with reason `manual_tune`.
`/api/status` gains a top-level `scan` object; `/api/events` gains named
`scan` events. No CORS, authentication, generic command, Hamlib `g` scan
command, or transmit path is added.

Acceptance: JSON/origin guards, CRUD and ordering, every state/control error,
active replacement confirmation, manual-tune serialization, additive status,
SSE reconnect snapshot, and route-allowlist regression.

Validation: strict scan-set CRUD and scan-control API coverage includes
same-origin/JSON guards, ordering, hidden/empty resolution, active replacement,
manual tune pausing, offline and state errors, additive status and SSE
snapshots. Audio listener counts and radio polling feed the shared scan service
without adding a raw or transmit-capable command path.

### Card 4 — Hybrid Listen UI and Scan Set workspace — COMPLETE

Add a compact Scan disclosure to Listen:

- source: Quick Scan or saved set;
- Quick Scan summary reflects current search/category and optional Watch;
- channel count preview;
- dwell select 15/30/45/60;
- Loop checkbox, checked by default;
- Start scan and Manage sets actions.

Starting from a stopped audio state requests browser playback from the same
user gesture and starts the shared run. Existing playback is never restarted.
If playback cannot attach, the server's no-listener grace eventually pauses
the run honestly.

During a run, opaque sticky chrome shows state, position, frozen/active linear
dwell progress, current and next channel, and Previous/Pause-or-Resume/Next/
Stop. `Tuning…` and `Settling…` are temporary scan phases; the ordinary audio
state remains independent. Stop scan does not stop audio. The directory marks
the active/held row with one amber rule and text, not a card or glow.

Manage sets opens a full Listen subview rather than adding a fourth application
tab. Desktop follows the approved two-pane builder; tablet/mobile stack set
selection, station library, and queue disclosures. Station expansion exposes
explicit frequency/mode checkboxes. The queue supports keyboard buttons as
well as drag ordering; “Round-robin stations” is a deliberate action.

Quick Scan dwell/loop preferences may remain browser-local. Saved-set defaults
and membership are server-side. A running scan remains authoritative through
SSE across tabs/devices. A stale client response cannot replace a newer
`run_id`.

Acceptance at 390, 768, and 1440 px: 44 px targets, keyboard/focus usability,
no horizontal overflow, sticky chrome remains usable, no-listener/manual/error
reasons are clear, all three themes and appearances work, and no gradient,
glow, pill overload, waterfall, recording, band-scan, or transmit UI appears.

Validation: the framework-free UI passes all-module `deno check`, static
semantic/anti-pattern assertions, and the 413-test regression suite. Quick
Scan previews current Listen filters, saved sets retain explicit order with
keyboard and drag controls, shared SSE state drives sticky scan chrome, and
manual/hidden/no-listener states remain explicit. Responsive HI inspection at
the three target widths remains part of the final handoff.

### Card 5 — Documentation, regression, and HI handoff — COMPLETE (software; HI pending)

Update the short README for Quick Scan, Scan Sets, dwell/settle behavior,
manual pause, loop/stop semantics, shared control, and no-listener pausing.
Update the technical reference with migration 3, API contracts, queue
classification/order, state machine, timing, concurrency, SSE, browser keys,
and the explicit statement that native IC-7300/Hamlib band scanning remains
unused and unrepresentable.

Automated final gate:

```bash
.venv/bin/python -m pytest
.venv/bin/ruff check .
.venv/bin/mypy src
```

Also run all-module `deno check`, `git diff --check`, route/receive-only/static
UI scans, mockup integrity, and the file-size audit. Commit locally only after
HI acceptance and the explicit word `commit`; never push.

Validation: 413 tests pass; Ruff and strict mypy are clean; every JavaScript
module passes `deno check`; deployment shell scripts pass `bash -n`; diff,
route, receive-only, unsafe-DOM, flat-style, mockup-hash, and file-size audits
are clean. An isolated wheel build contains the new scan module, template, and
bundled data. README, technical reference, lessons, and approved mockup index
match the implementation. Live radio/audio and responsive HI acceptance remain
intentionally unclaimed.

## 19. v1.3 HI acceptance

1. Build a shared set with selected frequencies from several multi-frequency
   stations; reload on another browser and confirm membership/order/defaults.
2. Start Quick Scan from filtered On air now results with 15-second dwell;
   confirm it scans only the snapshot and round-robins stations.
3. Add Watch frequencies explicitly and confirm Up next is never included.
4. Confirm tune/read-back and settling occur before the visible dwell, while
   receive audio remains one continuous stream.
5. Pause on an interesting station; Previous/Next step but stay paused; Resume
   continues; Stop leaves that station playing.
6. Complete one non-loop run, then enable Loop and observe wraparound.
7. Start a replacement scan and confirm the required warning and clean
   generation transition.
8. Tune manually from another browser and with the physical radio; confirm the
   scan pauses instead of fighting the user.
9. Disconnect one of two listeners (scan continues), then the final listener;
   reconnect inside 15 seconds, then repeat past 15 seconds and confirm the
   explicit no-listener pause with no automatic resume.
10. Disconnect the radio, force a tune failure, and restart SWLer; confirm
    honest paused/error states, saved-set persistence, and no active-run
    resurrection.
11. Inspect all themes at 390/768/1440 px for sticky obstruction, overflow,
    focus/touch behavior, and visual restraint.
12. Confirm there is still no band sweep, Hamlib scan command, recording,
    waterfall, raw command path, or transmit control.

## 20. Broader rigctld support

Status: **implemented on `feature/multi-rig-support`; HI pending**.

The verified `ic7300` profile remains the default. A conservative `generic`
profile supports users who already have a local Hamlib rigctld working in
normal (non-VFO) protocol mode. SWLer does not configure an unfamiliar radio
or infer its audio source.

Implementation cards:

1. Add bounded capability discovery (`\chk_vfo`, mode/level/function `?`
   queries), strict error framing, and receive-only token intersection.
2. Add verified IC-7300 and generic profiles. Generic tuning sends passband
   zero for the backend default and never guesses model-specific preamp,
   attenuator, filter, or overflow mappings.
3. Publish capability diagnostics, hide unsupported UI, reject unsupported
   modes before radio writes, and skip those modes when resolving a scan run.
4. Add `install.sh --external-rigctld`, an app-only service template with no
   daemon dependency, ownership-safe uninstall, and an adaptive read-only
   check.
5. Update the quick user guide and technical contracts; run the full quality,
   JavaScript, shell, route, receive-only, and file-size gates.

HI acceptance:

1. Confirm the current IC-7300 setup behaves exactly as before, including all
   filters/controls, signal/OVF, tuning, scan, and uninterrupted audio.
2. Set `radio_profile = "generic"` against the same daemon and confirm tuning
   uses the radio-selected default filter while model-specific controls hide.
3. If another working Hamlib radio is available, run its existing local
   rigctld, use app-only install, copy the Settings compatibility report, and
   test every displayed control.
4. Confirm an unsupported mode is disabled and excluded from scan snapshots.
5. Confirm `--external-rigctld` neither creates nor manages a daemon unit and
   uninstall leaves a foreign same-named rigctld unit byte-identical.
6. Confirm no raw, VFO-mode, PTT, transmit, power, split, keying, or memory
   command path exists.
