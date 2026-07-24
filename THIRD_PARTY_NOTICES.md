# Third-Party Notices

SWLer's own code and original assets are licensed GPL-3.0-only (see `LICENSE`).
The items below are separate: third-party software dependencies and external
data sources with their own terms. Nothing here changes the license of SWLer's
own code.

## Software dependencies

Licenses read from the installed package metadata in this environment
(Python 3.14). Exact versions of the **direct** dependencies are pinned in
`pyproject.toml`; the **full resolved runtime closure** (direct plus
transitive) is pinned in `requirements.lock`.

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
resolutions. Most are permissive (MIT / BSD / PSF), apart from the
weak-copyleft exceptions noted below.

**`certifi` and `pathspec` are MPL-2.0**, a weak (file-level) copyleft license —
not a permissive license. Both are used unmodified as installed dependencies;
MPL-2.0's source obligations attach per-file to modifications of those packages
themselves, which SWLer does not make. Flagged here so they are not mistaken
for permissively licensed.

Runtime (the full resolved runtime closure is pinned in `requirements.lock`;
`tests/deploy/test_lock.py` proves the lock equals the installed closure and
that every runtime package is listed here):

| Package | Version | License |
| --- | --- | --- |
| starlette | 1.3.1 | BSD-3-Clause |
| pydantic-core | 2.46.4 | MIT |
| markupsafe | 3.0.3 | BSD-3-Clause |
| idna | 3.18 | BSD-3-Clause |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.2 | MIT |
| annotated-types | 0.7.0 | MIT |
| annotated-doc | 0.0.4 | MIT |
| h11 | 0.16.0 | MIT |
| click | 8.4.2 | BSD-3-Clause |

Development only (test/lint/type-check tooling; not part of the running
service):

| Package | Version | License |
| --- | --- | --- |
| certifi | 2026.7.22 | MPL-2.0 |
| httpcore | 1.0.9 | BSD-3-Clause |
| iniconfig | 2.3.0 | MIT |
| pluggy | 1.6.0 | MIT |
| pygments | 2.20.0 | BSD-2-Clause |
| ast-serialize | 0.6.0 | MIT |
| librt | 0.13.0 | MIT |
| mypy-extensions | 1.1.0 | MIT |
| packaging | 26.2 | Apache-2.0 OR BSD-2-Clause |
| pathspec | 1.1.1 | MPL-2.0 |

## External runtime tools

SWLer invokes system-installed binaries at runtime; they are not distributed
with, linked into, or modified by SWLer, so their licenses apply to those
system packages, not to this codebase:

- **FFmpeg** (audio capture/encoding; 8.x verified) — invoked as a subprocess
  for `GET /api/audio/stream`.
- **Hamlib `rigctld`** (radio control) — an independent local service SWLer
  connects to over TCP.

## Bundled seed data (separately licensed)

Card 6 ships curated seed data as JSON resources under `src/swler/data/`, each
independently licensed and physically separate. These are data files, not code;
the project's GPL-3.0-only license covers the loader, not the data.

### EiBi shortwave schedules — `seed_eibi.json`

- Source: <http://www.eibispace.de/> (season file
  <http://www.eibispace.de/dx/sked-a26.csv>), verified 2026-07-23.
- Terms: the lists are free of cost, and anyone may download, use, copy, or
  distribute them, including within third-party software (EiBi README §A).
  Provided with no warranty as to accuracy. This permits bundling and the
  manual seasonal refresh.
- The plain-HTTP fetch used by the refresh is a documented limitation: the EiBi
  host's TLS certificate is expired, so the fetch is capped (20 s, 10 MiB),
  rejects redirects, and parses strictly.

### HF Underground frequency references — `seed_hfu.json`

- Sources: [pirate-frequency list](https://www.hfunderground.com/wiki/index.php/List_of_Pirate_Radio_Frequencies)
  and [activity guide](https://www.hfunderground.com/wiki/index.php/Where_Can_I_Find_Pirate_Activity),
  verified 2026-07-23.
- Frequency facts are attributed to HF Underground. SWLer's selection,
  band-level grouping, labels, and JSON structure are original project work
  under GPL-3.0-only.
- These are unscheduled watch targets, not claims that a station is active,
  legal, or receivable. Each frequency has separate AM and USB rows so the
  listener can try either common analog mode.

### Priyom.org numbers-station data — `seed_priyom.json` (optional)

- Sources: Priyom station/reference pages for
  [E07](https://priyom.org/number-stations/english/e07),
  [M01](https://priyom.org/number-stations/morse/m01),
  [M12](https://priyom.org/number-stations/morse/m12),
  [M12 fixed-frequency network](https://priyom.org/number-stations/morse/m12/fixed-frequency-network),
  [M14](https://priyom.org/number-stations/morse/m14),
  [V07](https://priyom.org/number-stations/other/v07),
  [V13](https://priyom.org/number-stations/other/v13),
  [V21](https://priyom.org/number-stations/other/v21),
  [V32](https://priyom.org/number-stations/other/v32), and
  [HM01](https://priyom.org/number-stations/digital/hm01), verified
  2026-07-23.
- Supported analog station identity/frequency data is bundled. Current
  fixed/monthly schedules are included only where the source supports a
  concrete claim; uncertain families remain unscheduled watch rows. HM01 is
  explicitly marked inactive since August 2024 and carries no obsolete
  schedule or digital payload.
- License: **CC BY-NC-SA 4.0** — this is *not* the project's GPL-3.0-only
  license. The file is independently licensed data distributed *alongside* the
  GPL program as an aggregate (no code linkage), so the program's license is
  unaffected. CC BY-NC-SA is not GPL-compatible; the two licenses are kept
  clearly separate rather than claimed compatible.
- Constraints: **Attribution** to Priyom.org is required; **ShareAlike** —
  adaptations of this data must carry the same license; **NonCommercial** —
  commercial redistribution of this data file is not permitted. Private,
  personal use (this project's use) is in scope. A commercial redistributor may
  delete `src/swler/data/seed_priyom.json`; the loader tolerates its absence and
  seeds the full GPL/EiBi/project catalog without it.
- The manual refresh never touches Priyom data; it only updates EiBi-sourced
  records.

### Excluded / deviations

CHU Ottawa is intentionally not seeded: the service permanently ceased shortwave
transmission on 2026-06-22, a deviation from the project's original WWV/CHU
assumption.
