# UI Mockups

These PNGs are visual references and layout contracts, not pixel-perfect
specifications. Implementation follows their hierarchy and density while using
semantic HTML, accessible controls, and live catalog data.

## v1.3 catalog scanning

- `v1.3-scan-set-builder.png` — server-shared Scan Set workspace with explicit
  channel membership, station expansion, queue ordering, 15–60 second dwell,
  and loop-by-default behavior.
- `v1.3-scan-paused-responsive.png` — desktop/mobile reference for holding on
  an interesting channel, resuming the same queue position, stopping without
  stopping audio, and the no-listener automatic-pause message.

Both were generated with the built-in image-generation tool as `ui-mockup`
references, followed by targeted edits to remove an invented navigation tab,
enforce the 15-second minimum dwell, and keep the audio Stop control distinct
from scan Pause/Resume. Prompt direction: extend the flat Logbook interface
with a catalog-channel audition queue; preserve dense typography, hairline
rules, small corners, three-item navigation, and the receive-only boundary;
exclude band sweeping, gradients, glow, cards, knobs, waterfall, recording,
and transmit controls. Station/frequency content remains illustrative.

## v1.2 themes and receiver strip

- `v1.2-theme-reference.png` — six-panel palette/layout reference covering
  Logbook, Blue Dial, and Archive in dark and light appearances.

The board was generated with the built-in image-generation tool as a
`ui-mockup`. Prompt direction: render the same flat, information-dense SWLer
interface fragment in six labeled panels, including pinned playback, a thin
signal indicator, frequency rows, and compact receiver controls; use no
gradients, glow, shadows, pills, knobs, waterfall, or radio-output controls.
The implemented colors are deterministic CSS tokens and independently checked
for WCAG AA contrast; colors and station data in the PNG are illustrative.

## v1.1 broadcast-logbook direction

- `v1.1-desktop-listen.png` — flat desktop Listen view with pinned application
  chrome and grouped station/frequency rows.
- `v1.1-desktop-stations.png` — desktop station index and detail workspace.
- `v1.1-mobile-listen.png` — stacked mobile station groups beneath the pinned
  player.
- `v1.1-mobile-stations.png` — compact mobile station workspace.

The approved direction is compact and information-dense: flat charcoal
surfaces, off-white text, restrained amber, hairline separators, and minimal
corner rounding. It intentionally avoids gradients, glow, shadows, oversized
spacing, pill overload, and card-heavy presentation.

## Original v1 direction

- `swler-desktop.png` — original desktop layout reference.
- `swler-mobile.png` — original mobile layout reference.

**All station data in these images is illustrative.** Names, frequencies,
modes, and schedules were chosen to demonstrate layouts and are not an
authoritative listening schedule or catalog.
