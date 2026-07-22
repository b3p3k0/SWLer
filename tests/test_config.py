import textwrap

import pytest

from swler.config import ConfigError, Settings, load_settings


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
            """
        )
    )
    settings = load_settings(config)
    assert settings.app_name == "Test Rig"
    assert settings.host == "127.0.0.1"
    assert settings.port == 9000
    assert settings.log_level == "debug"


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
