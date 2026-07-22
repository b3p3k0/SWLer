# Agent Notes

Operating notes for agents working on SWLer.

## Roles

- **PA** produces decision-complete plans from HI direction.
- **RA** reviews plans and finished work, prepares task cards, and owns commits.
- **DA** implements one approved card at a time and does not expand scope on its
  own.
- **HI** holds final judgment and real-world consequences.

## Cadence

One card at a time: confirm scope, implement surgically, validate, report, wait.
Do not start the next card before the current one is committed.

## Commit gate

The DA does not stage, commit, or push. The RA commits accepted work after
review. Never force-push; never skip hooks.

## Quality commands

All must pass before a card is considered done:

```
.venv/bin/python -m pytest
.venv/bin/ruff check .
.venv/bin/mypy src
```

## Entrypoint and config

- Run the app with `.venv/bin/swler` (or `python -m swler`). The ASGI app is
  `swler.main:app`.
- Settings load from `~/.config/swler/config.toml`; `config.example.toml` shows
  the keys and defaults.

## File size

Keep touched files well under 1200 lines. Rubric:

- ≤1200 — excellent
- 1201–1500 — good
- 1501–1700 — acceptable
- above 1700 — stop and propose modularization
- above 2000 — unacceptable without explicit, documented approval

Planned module boundaries for growth are listed in `docs/TECHNICAL_REF.md`.
