"""Console entrypoint: load settings, then run the server via uvicorn."""

from __future__ import annotations

import sys

import uvicorn

from swler.config import ConfigError, load_settings
from swler.main import create_app


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as exc:
        # One readable line for `journalctl --user -u swler` instead of a
        # traceback; exit 2 marks a configuration problem, not a crash.
        print(f"swler: invalid configuration: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    app = create_app(settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    main()
