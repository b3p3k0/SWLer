# Contributing

SWLer is a small personal project, but useful fixes and focused improvements are
welcome.

## Ground rules

- Preserve the receive-only boundary. Do not add PTT, transmit audio, raw
  command forwarding, power, split, memory/keying, or generic CI-V controls.
- Keep the frontend server-rendered and framework-free: Jinja2, CSS, and vanilla
  JavaScript.
- Do not add automatic schedule downloads. EiBi refresh remains a deliberate
  user action.
- Keep `rigctld` on loopback and treat the web app as trusted-LAN/Tailscale
  software, not a public service.
- Preserve existing databases through transactional migrations and content
  upgrades.

## Set up a development checkout

```bash
git clone https://github.com/b3p3k0/SWLer.git
cd SWLer
python3.14 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Before opening a pull request:

```bash
.venv/bin/python -m pytest
.venv/bin/ruff check .
.venv/bin/mypy src
```

Add tests for behavior changes. Fake-rig and deterministic FFmpeg fixtures cover
most radio/audio work without touching real hardware. Never exercise PTT during
manual testing.

Architecture, API contracts, schema rules, and validation notes live in
[docs/TECHNICAL_REF.md](docs/TECHNICAL_REF.md). Keep user instructions in the
README short; put implementation detail there instead.

By contributing, you agree that your contribution is licensed under
GPL-3.0-only.
