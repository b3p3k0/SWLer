"""Settings loaded from ``~/.config/swler/config.toml``.

All keys are optional; anything omitted falls back to the approved defaults.
Covers the server, catalog database, rigctld connection, audio capture source,
and first-run catalog seeding.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "SWLer"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8073
DEFAULT_LOG_LEVEL = "info"
DEFAULT_DB_FILENAME = "swler.db"
DEFAULT_RIGCTLD_HOST = "127.0.0.1"
DEFAULT_RIGCTLD_PORT = 4532
DEFAULT_RADIO_PROFILE = "ic7300"

# Log levels accepted by uvicorn.run(log_level=...).
_VALID_LOG_LEVELS = frozenset(
    {"critical", "error", "warning", "info", "debug", "trace"}
)


class ConfigError(ValueError):
    """Raised when config.toml contains an invalid value."""


@dataclass(frozen=True, slots=True)
class Settings:
    app_name: str = APP_NAME
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    log_level: str = DEFAULT_LOG_LEVEL
    db_path: str | None = None
    rigctld_host: str = DEFAULT_RIGCTLD_HOST
    rigctld_port: int = DEFAULT_RIGCTLD_PORT
    radio_profile: str = DEFAULT_RADIO_PROFILE
    audio_source: str | None = None
    seed_catalog: bool = True


def default_config_path() -> Path:
    """Resolve ``~/.config/swler/config.toml``, honoring ``XDG_CONFIG_HOME``."""
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "swler" / "config.toml"


def default_db_path() -> Path:
    """Resolve ``~/.local/share/swler/swler.db``, honoring ``XDG_DATA_HOME``."""
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "swler" / DEFAULT_DB_FILENAME


def resolve_db_path(settings: Settings) -> Path:
    """Return the configured database path, or the default location."""
    if settings.db_path:
        return Path(settings.db_path).expanduser()
    return default_db_path()


def load_settings(path: Path | None = None) -> Settings:
    """Load settings from ``path`` (or the default location).

    Returns the built-in defaults when the file does not exist.
    """
    config_path = path if path is not None else default_config_path()
    if not config_path.is_file():
        return Settings()
    with config_path.open("rb") as handle:
        data = tomllib.load(handle)
    return _build_settings(data)


def _build_settings(data: dict[str, object]) -> Settings:
    return Settings(
        app_name=_as_str(data, "app_name", APP_NAME),
        host=_as_str(data, "host", DEFAULT_HOST),
        port=_as_port(data, "port", DEFAULT_PORT),
        log_level=_as_log_level(data),
        db_path=_as_optional_str(data, "db_path"),
        rigctld_host=_as_str(data, "rigctld_host", DEFAULT_RIGCTLD_HOST),
        rigctld_port=_as_port(data, "rigctld_port", DEFAULT_RIGCTLD_PORT),
        radio_profile=_as_radio_profile(data),
        audio_source=_as_optional_nonblank_str(data, "audio_source"),
        seed_catalog=_as_bool(data, "seed_catalog", default=True),
    )


def _as_bool(data: dict[str, object], key: str, *, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be a boolean, got {type(value).__name__}")
    return value


def _as_str(data: dict[str, object], key: str, default: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be a string, got {type(value).__name__}")
    return value


def _as_optional_str(data: dict[str, object], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be a string, got {type(value).__name__}")
    return value


def _as_optional_nonblank_str(data: dict[str, object], key: str) -> str | None:
    value = _as_optional_str(data, key)
    if value is not None and not value.strip():
        raise ConfigError(f"{key} must not be blank")
    return value


def _as_port(data: dict[str, object], key: str, default: int) -> int:
    value = data.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{key} must be an integer, got {type(value).__name__}")
    if not 1 <= value <= 65535:
        raise ConfigError(f"{key} must be between 1 and 65535, got {value}")
    return value


def _as_log_level(data: dict[str, object]) -> str:
    value = data.get("log_level", DEFAULT_LOG_LEVEL)
    if not isinstance(value, str) or value not in _VALID_LOG_LEVELS:
        allowed = ", ".join(sorted(_VALID_LOG_LEVELS))
        raise ConfigError(f"log_level must be one of: {allowed}")
    return value


def _as_radio_profile(data: dict[str, object]) -> str:
    from swler.radio.profiles import PROFILE_NAMES

    value = data.get("radio_profile", DEFAULT_RADIO_PROFILE)
    if not isinstance(value, str) or value not in PROFILE_NAMES:
        allowed = ", ".join(sorted(PROFILE_NAMES))
        raise ConfigError(f"radio_profile must be one of: {allowed}")
    return value
