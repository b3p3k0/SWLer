# Third-Party Notices

SWLer's own code and original assets are licensed GPL-3.0-only (see `LICENSE`).
The items below are separate: third-party software dependencies and external
data sources with their own terms. Nothing here changes the license of SWLer's
own code.

## Software dependencies

Licenses read from the installed package metadata in this environment
(Python 3.14, exact versions pinned in `pyproject.toml`).

### Direct runtime dependencies

| Package | Version | License |
| --- | --- | --- |
| fastapi | 0.139.2 | MIT |
| uvicorn | 0.51.0 | BSD-3-Clause |
| pydantic | 2.13.4 | MIT |
| jinja2 | 3.1.6 | BSD-3-Clause |

### Direct development dependencies

| Package | Version | License |
| --- | --- | --- |
| pytest | 9.1.1 | MIT |
| httpx | 0.28.1 | BSD-3-Clause |
| ruff | 0.15.22 | MIT |
| mypy | 2.3.0 | MIT |
| anyio | 4.14.2 | MIT |

### Transitive dependencies

Pulled in by the packages above, as resolved in this environment. This list
reflects the current resolution and is not guaranteed exhaustive across future
resolutions. Most are permissive (MIT / BSD / PSF), with one exception noted
below.

**`certifi` is MPL-2.0**, a weak (file-level) copyleft license — not a permissive
license. It is used unmodified as an installed dependency; MPL-2.0's source
obligations attach per-file to modifications of certifi itself, which SWLer does
not make. Flagged here so it is not mistaken for a permissive license.

| Package | Version | License |
| --- | --- | --- |
| starlette | 1.3.1 | BSD-3-Clause |
| pydantic-core | 2.46.4 | MIT |
| markupsafe | 3.0.3 | BSD-3-Clause |
| idna | 3.18 | BSD-3-Clause |
| certifi | 2026.7.22 | MPL-2.0 |
| typing-extensions | 4.16.0 | PSF-2.0 |
| annotated-types | 0.7.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| click | 8.4.2 | BSD-3-Clause |
| iniconfig | 2.3.0 | MIT |
| pluggy | 1.6.0 | MIT |
| pygments | 2.20.0 | BSD-2-Clause |

## External runtime tools

SWLer invokes system-installed binaries at runtime; they are not distributed
with, linked into, or modified by SWLer, so their licenses apply to those
system packages, not to this codebase:

- **FFmpeg** (audio capture/encoding; 8.x verified) — invoked as a subprocess
  for `GET /api/audio/stream`.
- **Hamlib `rigctld`** (radio control) — an independent local service SWLer
  connects to over TCP.

## Planned data sources

These are **not bundled in Card 0**. No external data ships with the repository
yet. They are recorded here because later cards (see Card 6 in
`docs/IMPLEMENTATION_PLAN.md`) plan to use them, and their terms differ from the
project license. Terms were checked in July 2026 and should be re-verified before
any data is bundled or redistributed.

### EiBi shortwave schedules

- Source: <http://www.eibispace.de/> (frequency lists under
  <http://www.eibispace.de/dx/>).
- Terms: the lists are free of cost, and anyone may download, use, copy, or
  distribute them, including within third-party software. Provided with no
  warranty as to accuracy.

### Priyom.org

- Source: <https://priyom.org/>.
- Terms: content is under the Creative Commons
  Attribution-NonCommercial-ShareAlike 4.0 International License (CC BY-NC-SA
  4.0). The NonCommercial and ShareAlike conditions constrain redistribution and
  may not be compatible with bundling into a GPL-licensed distribution; this must
  be resolved before any Priyom data is shipped.
