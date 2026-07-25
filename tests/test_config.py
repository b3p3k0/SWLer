import textwrap
from pathlib import Path

import pytest

from swler.config import (
    ConfigError,
    Settings,
    default_db_path,
    load_settings,
    resolve_db_path,
)


def test_defaults_when_missing(tmp_path):
    settings = load_settings(tmp_path / "missing.toml")
    assert settings == Settings()
    assert settings.app_name == "SWLer"
    assert settings.host == "0.0.0.0"
    assert settings.port == 8073
    assert settings.log_level == "info"


def test_toml_override(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        textwrap.dedent(
            """
            app_name = "Test Rig"
            host = "127.0.0.1"
            port = 9000
            log_level = "debug"
            radio_profile = "generic"
            """
        )
    )
    settings = load_settings(config)
    assert settings.app_name == "Test Rig"
    assert settings.host == "127.0.0.1"
    assert settings.port == 9000
    assert settings.log_level == "debug"
    assert settings.radio_profile == "generic"


def test_invalid_port_rejected(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("port = 70000\n")
    with pytest.raises(ConfigError):
        load_settings(config)


def test_invalid_log_level_rejected(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('log_level = "verbose"\n')
    with pytest.raises(ConfigError):
        load_settings(config)


def test_invalid_radio_profile_rejected(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('radio_profile = "auto-magic"\n')
    with pytest.raises(ConfigError, match="radio_profile"):
        load_settings(config)


def test_db_path_default_uses_xdg_data_home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    expected = tmp_path / "swler" / "swler.db"
    assert default_db_path() == expected
    assert resolve_db_path(Settings()) == expected


def test_db_path_override_expands_user(monkeypatch):
    monkeypatch.setenv("HOME", "/home/tester")
    assert resolve_db_path(Settings(db_path="~/custom.db")) == Path("/home/tester/custom.db")


def test_db_path_from_toml(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('db_path = "/tmp/x/swler.db"\n')
    assert load_settings(config).db_path == "/tmp/x/swler.db"


def test_invalid_db_path_rejected(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("db_path = 123\n")
    with pytest.raises(ConfigError):
        load_settings(config)


def test_seed_catalog_defaults_true_and_parses(tmp_path):
    assert load_settings(tmp_path / "missing.toml").seed_catalog is True
    config = tmp_path / "config.toml"
    config.write_text("seed_catalog = false\n")
    assert load_settings(config).seed_catalog is False


def test_invalid_seed_catalog_rejected(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('seed_catalog = "yes"\n')
    with pytest.raises(ConfigError, match="boolean"):
        load_settings(config)


def test_audio_source_loads_and_defaults_to_none(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('audio_source = "alsa_input.usb-thing.analog-stereo"\n')
    assert load_settings(config).audio_source == "alsa_input.usb-thing.analog-stereo"
    assert load_settings(tmp_path / "missing.toml").audio_source is None


def test_blank_audio_source_rejected(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('audio_source = "   "\n')
    with pytest.raises(ConfigError, match="must not be blank"):
        load_settings(config)
