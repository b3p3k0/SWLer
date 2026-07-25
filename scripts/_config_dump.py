"""Print resolved SWLer settings as key=value lines for the shell scripts.

Uses the application's own config loader, so XDG_CONFIG_HOME/XDG_DATA_HOME
handling, defaults, validation, and a custom db_path behave exactly as the
running app. On an invalid config the ConfigError message goes to stderr and
the exit status is 2.
"""

from __future__ import annotations

import sys

from swler.config import ConfigError, load_settings, resolve_db_path


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    print(f"host={settings.host}")
    print(f"port={settings.port}")
    print(f"rigctld_host={settings.rigctld_host}")
    print(f"rigctld_port={settings.rigctld_port}")
    print(f"radio_profile={settings.radio_profile}")
    print(f"db_path={resolve_db_path(settings)}")
    print(f"audio_source={settings.audio_source or ''}")
    print(f"seed_catalog={'true' if settings.seed_catalog else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
