# Changelog

## Unreleased

- Add Category scan: build a live queue from one or more station categories
- Add one-tap scan presets: save a category recipe or channel list and load
  it from tiles under the Scan bar
- Pin scan setup and presets in the fixed chrome, expand receiver options in
  flow, keep the Stations header and set-builder queue visible while
  scrolling, and stop the station library collapsing while picking channels
- Add ./setup.sh, a guided interactive installer that asks before every
  privileged step, never overwrites existing configuration, and ends with
  the standard health check; manual steps remain in the README
- Expand the catalog to 379 channels: 17 international broadcasters, Russian
  military markers, Korea-focused oddities, WWVH, scheduled pirates, wider
  pirate watch lists, and music/religious/domestic stations
- Add region category tags (Africa, Americas, Asia, Europe, Middle East,
  Oceania) alongside the original vocabulary
- Add a favicon and accept real Hamlib 4.6.5 wire replies
- Add a conservative generic Hamlib profile for an existing local rigctld
- Discover receive modes and optional controls instead of assuming support
- Adapt tuning, scanning, receiver controls, and diagnostics to the connected rig
- Add app-only systemd installation that never manages the user's rigctld
- Preserve the verified IC-7300 profile and strict receive-only command boundary

## 0.1.0 — 2026-07-25

First public release.

- Receive-only IC-7300 tuning and receiver controls through loopback `rigctld`
- Near-live browser audio from one supervised FFmpeg encoder
- Responsive Listen, Stations, and Settings views with three themes
- Curated 201-channel catalog with manual EiBi schedule refresh
- Custom stations, notes, tags, schedules, hide/restore, and duplicate merging
- On-air, up-next, and watch-frequency directory sections
- Quick Scan and persistent Scan Sets for auditioning known catalog channels
- Native user-level systemd services and read-only installation checks

The application intentionally has no transmit controls, accounts, recording,
waterfall, automatic network refresh, or public-internet security layer.
