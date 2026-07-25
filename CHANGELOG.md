# Changelog

## Unreleased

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
