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
  full transitive lock — Card 7 later fulfilled that with `requirements.lock`,
  the resolved runtime closure, test-proven equal to the installed environment.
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

## Card 2

- **Use rigctld's Extended Response Protocol.** The `+` prefix makes every
  reply terminate with `RPRT x`, so framing is deterministic and strictly
  parseable. Verified against the installed Hamlib 4.6.5 man page and a live
  `rigctld -m 1` dummy backend. Never run the daemon with `--vfo` — it changes
  the framing.
- **Discard the connection on any failed request.** After a timeout, EOF,
  malformed reply, RPRT error, or cancellation, the stream may hold a partial
  or late reply; reusing it poisons the next exchange. Close synchronously in
  the error path (an async close can itself be interrupted by the pending
  cancellation) and let the poller reconnect with backoff.
- **A worker task is the cleanest shield.** Running tune sequences in a
  dedicated task means a caller cancelling its HTTP request can never cancel an
  in-flight rig sequence; note that cancelling a task that awaits a Future
  cancels the Future, so the worker must check ``future.done()`` before
  resolving it.
- **Python 3.12+ `Server.wait_closed()` waits for connection handlers.** A test
  fake that closes its listener before its live connections deadlocks the
  suite: handlers block in `readline()` and `wait_closed()` waits for them.
  Close live connections first (`tests/radio/test_fake_rig.py` guards this).
- **Infinite SSE streams need direct-iterator tests.** The sync `TestClient`
  cannot cancel an endless stream and httpx's `ASGITransport` buffers the whole
  ASGI body before returning — both hang. Drive the `StreamingResponse` body
  iterator directly (closing it is exactly Starlette's disconnect path) and
  smoke-test real HTTP with a bounded `curl -N`.
- **Declare dependencies when imports become direct.** Card 2 imports pydantic
  directly and the tests rely on the AnyIO pytest plugin, so both moved from
  transitive to exact direct pins.

## Card 3

- **Do the latency math before picking buffer sizes.** 48 kbps is only
  6000 bytes/second: an innocent-looking 16 × 4096 B queue is ~11 s of lag.
  1024-byte chunks × 8 queue slots ≈ 1.4 s keeps "near-live" honest.
- **Let streams survive encoder restarts.** Keeping listener queues registered
  across respawns (sentinels only at app shutdown) means a browser keeps
  playing through an encoder crash; the cost is a concatenated MP3 header,
  which players tolerate.
- **Never hold the state lock across process awaits.** The lock covers
  decisions and registry mutations only; termination and supervisor completion
  are awaited outside it, with generation checks absorbing idle-stop races —
  a listener arriving mid-stop simply triggers an immediate respawn.
- **Drain subprocess stderr with fixed-size reads.** `readline()` on a
  megabyte without newlines hits StreamReader limits; `read(1024)` into a
  trimmed bytearray ring cannot.
- **A supervisor must clean up its idle timer on exit.** `unregister()` can
  legitimately schedule an idle timer while the supervisor is already failing
  toward exit; the timer would outlive it (caught by the endpoint leak test).
- **Fake encoders via `sys.executable -c` scripts** exercise every supervision
  path (crash, silence, stderr floods, SIGTERM-ignorers) deterministically;
  one real-FFmpeg lavfi sine test proves the actual encode pipeline without
  touching audio hardware.
- **A worker's exit decision must be atomic with its deregistration.** Reading
  "no demand" in one locked block and finishing the task later leaves a window
  where a new client sees a live-looking worker that has already decided to
  die (RA reproduced it deterministically by queueing on the lock). Retire —
  decision, slot clearing, final state — in a single locked block, and
  re-check demand at the loop top and immediately after every spawn.
- **Every pre-response exit path must release resources.** Handling only
  `TimeoutError` around the first-chunk await leaked the listener on request
  cancellation; cleanup for cancellation runs as its own task
  (`unregister_soon`) so it survives the dying request, with `CancelledError`
  re-raised.
- **Deterministic race tests beat sleep-loops.** Holding the service lock to
  order waiters, and gating `create_subprocess_exec` behind events, reproduces
  retirement/spawn-window races exactly; the six lifecycle regressions passed
  10/10 repeat runs.

## Card 4

- **Resolve template/static paths from the package, and prove the wheel.**
  `Path(__file__)`-relative directories plus a build-and-install-into-a-
  scratch-venv check (serving `GET /` from a foreign cwd) catches packaging
  gaps that editable installs hide. Hatchling includes package data files by
  default — verified, not assumed.
- **Tri-state on-air must stay tri-state end to end.** `null` (no schedules)
  is "unknown", and the UI shows only `true` under "On air now"; collapsing
  null into either boolean silently lies about an empty catalog.
- **Keep browser JS injection-free by construction.** `<template>` cloning +
  `textContent` everywhere means there is nothing to audit; a grep for
  `innerHTML`/`insertAdjacentHTML`/`eval` doubles as a test.
- **Audio autoplay policies make "retry" a trap.** A rejected `play()` outside
  a fresh gesture must surface "Tap Listen to resume" and clear the intent
  flag; reconnect loops fight the browser and lose.
- **Snap-confined headless Chromium is unreliable for SSE pages here.** It
  wrote screenshots into its private tmp namespace and then hung repeatedly
  even with isolated profiles; headless visual/DOM automation is recorded as
  tooling-blocked and responsive checks are done by a human with devtools.

## Card 5

- **Join, don't nest, transactions.** A repository method that must be atomic
  standalone *and* joinable inside a bigger request needs a join-ambient
  helper (`ensure_transaction`): pass-through when a transaction is already
  open, `BEGIN IMMEDIATE` otherwise. `transaction` still rejects true nesting,
  so Card 1's contract and tests are untouched.
- **Detach only on real change.** Full desired-state PATCH resubmits unchanged
  source channels, so the service compares against stored values and calls the
  detaching repo method (`edit_frequency_mode`/`set_label`) only when the
  frequency, mode, or label actually differs — otherwise a plain re-save would
  wrongly detach the station.
- **Tri-state on-air must come from visible schedules.** Hiding a schedule has
  to drop it from the on-air computation, or a hidden airing keeps a station
  falsely "on air".
- **Split validation cleanly.** Pydantic (`extra="forbid"`, `strict=True`,
  `Literal` modes) rejects types/shape; the service owns bounds, dates,
  ownership, duplicates, and last-channel rules — each raising a `ManageError`
  with an HTTP status, mapped once at the endpoint. Everything runs inside the
  request transaction, so a late failure rolls the whole edit back.
- **Expose ownership so the UI can't overreach.** Returning `user_tags` and
  `source_tags` (not just the effective union) lets the form bind checkboxes to
  user tags and render source tags as locked chips, so a source association is
  never even presented as removable.

## Card 6

- **Verify against the live source, not memory.** Reading the actual A26 CSV
  caught real facts that would otherwise have been invented: CHU ceased
  shortwave, Radio Havana absent, REE 9690 winter-only, the exact E06/E11 July
  rows, and a genuinely malformed stop value (`28021`) that shaped the
  two-tier validation rule.
- **Seed keys must match parser output exactly.** A day token the seed wrote as
  `SaSu` but the parser couldn't split, and a P1-with-start row where seed and
  parser disagreed on `valid_to`, both caused a post-seed refresh to hide
  seeded schedules. The fix (concatenated-day parsing; P1 start-only leaves
  `valid_to` unbounded) makes a fresh-seed refresh a true no-op.
- **Resolve injected dependencies at call time.** Binding `default_fetch` as a
  default parameter value meant a test's monkeypatch didn't take and the
  "success" path silently hit the network. Reading the module global inside the
  function fixed it and guarantees no test touches the network.
- **Prove zero-writes by fingerprint, not inspection.** Hashing
  `conn.iterdump()` before and after each failure class (fetch, parse,
  plausibility) is a strict, total check that every table — including
  `sync_runs` — is byte-identical.
- **Keep non-GPL data physically separate and optional.** The Priyom CC
  BY-NC-SA data is a standalone JSON resource the GPL loader reads via
  `importlib.resources` and tolerates missing, so a commercial redistributor
  removes one file rather than relicensing anything. Don't claim CC BY-NC-SA is
  GPL-compatible; keep them as an aggregate.
- **Hatchling ships `.py` but not data by default.** `[tool.hatch.build…]
  artifacts` is needed to include `data/*.json` in the wheel — verified by
  inspecting the built wheel, not assumed.
- **Validate raw components, then convert — never the reverse.** Converting
  `HHMM` to minutes before range-checking let impossible times (`1260`)
  normalize into real ones (`1300`); the same class of bug let an out-of-band
  frequency reach the SQLite CHECK constraint as a raw `IntegrityError`.
  Validate each raw field against its own grammar (hour, minute, band, calendar
  date per season year) and only then compute.
- **A "contains a digit" heuristic is not a grammar.** Treating any day token
  with a digit as a legitimate unsupported qualifier let plain garbage (`9`,
  `garbage9`) dilute the invalid-rate denominator. Enumerating the actual
  token families observed in the official file (`1.Sa`, `Last7`, `MF-15`,
  `15Sep`, plus the `Test`/`Tests`/`spur` markers) keeps the >20% gate honest.
- **Check parser strictness against the full official file before shipping.**
  Rejecting every date that fits no season year looked correct but would have
  invalidated ~40% of A26 candidates: everlasting (P=1) rows legitimately
  carry out-of-season windows (November..February rotations in an A file).
  Season-year-bounded nearest resolution keeps those rows while still fixing
  the cross-year leap-day rejection.

## v1.1

- **Browser playback state comes from media events, not encoder state.** The
  server can report a running FFmpeg process before the browser has playable
  bytes. `playing`, `waiting`, and `stalled` distinguish Loading, Listening,
  and Buffering honestly while the server state continues to report
  availability and failures.
- **Do not rebuild an interactive workspace on a one-second status tick.**
  Re-rendering Stations for every radio SSE frame collapsed mobile
  disclosures and could steal keyboard focus. Annotated frequency rows plus a
  narrow tuned/disabled-state update preserve the DOM and user context.
- **Merge equivalence uses user-visible data.** EiBi `season_code` is importer
  provenance, not part of a schedule a user can edit. Excluding it from the
  semantic dedupe key prevents an otherwise identical custom schedule from
  surviving a merge as a redundant row.
- **Infinite SSE streams need a bounded graceful-shutdown timeout.** Otherwise
  connected browsers can prevent a native service restart from completing.

## v1.2

- **Model capabilities beat generic Hamlib assumptions.** IC-7300 AGC maps
  Fast/Medium/Slow to Hamlib 2/5/3, not a neat sequence. Probe/read the actual
  model capabilities, then freeze the mapping in tests and the wire allowlist.
- **JSON numbers do not preserve JavaScript's integer/float intent.** A range
  endpoint serializes `0` and `1`, not `0.0` and `1.0`. The API accepts numeric
  0/1 and coerces them to float while still rejecting booleans, strings, and
  out-of-range values.
- **Latest tune is a global generation, not an HTTP-request property.** A new
  pending tune can publish `started` before the executing older tune publishes
  `completed`. Clients must ignore terminal events from lower generations or
  the pinned status lies.
- **Full read-back snapshots can still race.** Concurrent writes to different
  receiver fields can return full snapshots out of order. Apply only the
  response's named changed field locally; ordered SSE/polling supplies the
  complete authoritative state.
- **A content version is not a schema version.** Bundled data can evolve
  transactionally through `app_meta['content_version']` without a migration.
  Blank-note backfills are safe; detached station subtrees, user data, hidden
  state, and nonblank notes are hands-off.
- **“Unknown” and “inactive” are different directory states.** No visible
  schedule is a watch frequency. A real schedule with no occurrence inside the
  seven-day horizon is inactive and should not be promoted to Watch.
- **Theme preference has to run before CSS.** A tiny guarded head bootstrap
  prevents a light/dark flash; the larger module can then handle settings,
  system changes, and cross-tab storage events.

## v1.3

- **A scan is a server state machine, not a chain of browser timers.** One
  shared receiver needs one authoritative queue, run id, and command worker;
  otherwise tabs race, background timer throttling changes dwell, and closing
  the initiating browser strands motion nobody can observe.
- **Never cancel a tune halfway to make control feel immediate.** Pause, Stop,
  and replacement queue behind the complete mode/frequency/read-back sequence.
  A deterministic test caught the nastiest variant: Stop arriving while that
  tune fails must still terminate the worker rather than leave it stranded.
- **A control response can be older than its own SSE event.** The server
  publishes synchronously before the HTTP response reaches JavaScript. Trust
  ordered SSE for the current run and apply an HTTP snapshot only while
  disconnected or when its `run_id` is newer.
- **Resume semantics depend on why the run paused.** A user hold can continue
  with only settling; manual/physical tuning, disconnect, protocol failure, or
  read-back mismatch must retune and verify the queued channel first.
- **Persist intent, resolve availability at run time.** Saved sets retain
  hidden channel ids so source refresh/hide state cannot silently rewrite a
  user's queue. The immutable run snapshot skips currently hidden rows; the
  builder displays unavailable members explicitly instead of dropping them.
- **Listener count is demand, not permission to auto-resume.** Zero listeners
  starts a replaceable grace timer. A returning listener cancels the timer but
  a run already paused stays paused, keeping remote shared state predictable.

## Public 0.1.0 release

- **The README is not a second technical reference.** Public release prep is a
  useful forcing function: keep everyday setup and operation in the README,
  and keep protocols, state machines, schemas, and API contracts in
  `docs/TECHNICAL_REF.md`.
- **Public metadata must be executable truth.** Package URLs, clone commands,
  security-reporting links, CI branches, and release tags must all resolve
  before the handoff claims they do.
- **CI must consume the runtime lock, not merely test that it exists.** A fresh
  unconstrained extras install can select a newer compatible transitive package
  than `requirements.lock`; install the lock first and constrain the dev
  install against it.

## Multi-rig support

- **A shared protocol is not a shared control surface.** Hamlib makes
  frequency/mode tuning portable, but passband, preamp, attenuator, AGC, and
  overflow semantics still vary. A conservative generic profile plus explicit
  verified profiles is more honest than pretending every advertised number
  has the IC-7300 meaning.
- **Discover capability tokens; do not parse a human report.** The bounded
  `?` token queries and `\chk_vfo` check have documented, bounded replies.
  Test their raw wire bytes: `\chk_vfo` returns a bare `0`/`1`, while some
  Hamlib versions add an empty separator to capability lists. `dump_caps` is
  useful for a person diagnosing a backend, not as a runtime schema.
- **Unsupported optional work is not a transport outage.** A complete
  negative `RPRT` reply keeps stream framing aligned. Downgrading only the
  rejected optional capability prevents one missing meter/control from taking
  frequency tuning offline.
- **External ownership must remain external through uninstall.** App-only
  install is incomplete if the generated app unit still wants rigctld, or if
  uninstall later stops a same-named foreign unit. Separate templates and an
  ownership signature keep the lifecycle boundary enforceable.

## Preconfigured scan lists

- **Scope shared-widget selectors before adding a second instance.** The
  Listen filter chips were wired with a global `.chip` query; adding
  category-scan chips would have cross-toggled both rows. Reusing a CSS
  class for looks is fine, but behavior must bind to a scoped container id
  (`#listen-filters`, `#scan-category-tags`).
- **Default include-watch per source kind, not globally.** A Pirates
  category is all unscheduled watch frequencies; a category scan that
  defaults watch off resolves empty and looks broken. The API and UI default
  watch on for category sources while Quick Scan keeps its opt-in default,
  with separate persisted preferences.
- **Generate seed entries through the refresh's own stager.** Hand-writing
  channel/schedule rows invites key drift; staging the curated selectors
  against the committed season snapshot and serializing the staged output
  guarantees the fresh-seed-refresh-is-a-no-op invariant by construction.
- **Watch for mediumwave rows in EiBi selections.** The file mixes MW relays
  (BBC 1413 kHz Oman, Voice of Vietnam 1071 kHz) into broadcaster listings;
  an unconstrained selector happily stages them. Pin shortwave frequencies
  with `preferred_khz` and set `max_channels` to the preferred count.
- **Season files are revised mid-season.** Radio Habana Cuba was absent from
  the A26 file at first seeding and present in the 2026-07-23 revision —
  re-verify "absent" findings against the current file before repeating
  them. Per-station `verified` dates plus a file-level marker (asserted
  `station <= meta`) record when each claim was last checked.
- **Some real stations cannot be represented and that is fine.** FRS Holland
  broadcasts on single calendar dates and Radio YHWH is marked `irr` — both
  day-token families the parser deliberately excludes, so their selectors
  would stage empty and drag down the refresh plausibility floor. Skip them
  rather than bending the grammar; note why here so nobody re-tries.
- **Represent day/night frequency splits as watch rows.** The Pip and
  Squeaky Wheel switch frequencies seasonally at varying times; a fabricated
  schedule would claim on-air knowledge the source does not give. Continuous
  markers (The Buzzer) get a real 24/7 schedule; seasonal splits stay
  unscheduled.
- **A saved "recipe" is a kind of scan set, not a parallel concept.** Preset
  recipes reuse the scan_sets table (`kind`/`tags`/`include_watch` columns),
  repository, API, and start path; `build_saved_queue` branches to the
  category builder for recipe sets. One manager, one preset row, no second
  CRUD surface.
- **Test-time queue resolution needs injected time.** The recipe branch of
  `build_saved_queue` initially resolved at wall-clock time and a
  fixed-schedule test failed only outside 11:00–13:00 UTC; thread `now`
  through every live-resolution path so tests are time-independent.
- **Any rebuild-on-change list must carry its disclosure state.** The set
  builder re-rendered the station library on every checkbox change to update
  counts, collapsing every open station (v1.1's SSE-rerender lesson in a new
  spot). Persist open ids in a module-level set and restore them on rebuild.
- **Stack secondary sticky rows below a variable-height chrome with a
  measured CSS variable.** The pinned chrome's height changes with the
  receiver panel, category chips, and presets; a ResizeObserver publishing
  `--chrome-h` lets `position: sticky; top: var(--chrome-h)` work without
  hard-coding heights.
- **Layer a consenting wizard above a never-elevating installer.** setup.sh
  runs sudo only per-confirmation and delegates all unit work to
  install.sh, whose no-sudo contract stays untouched — two scripts, two
  explicit inverse contracts, no duplicated logic. Declines print the
  manual command and collect into a final deferred panel so nothing is
  silently dropped.
- **Test sudo flows with an exec-through stub.** A sandbox `sudo` stub that
  logs and then `exec "$@"` makes `sudo apt-get …` flow into the apt-get
  stub, so one calls.log shows both the elevation and the elevated command
  — enabling the policy assertion "apt-get/usermod only ever via sudo,
  user-scope commands never".
