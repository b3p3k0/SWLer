import pytest
from fastapi import FastAPI

import swler.__main__ as entry


def test_main_passes_settings_to_uvicorn(monkeypatch, tmp_path):
    config_dir = tmp_path / "swler"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(
        'app_name = "Bench"\nhost = "127.0.0.1"\nport = 9100\nlog_level = "warning"\n'
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    captured: dict[str, object] = {}

    def fake_run(app, **kwargs):
        captured["app"] = app
        captured.update(kwargs)

    monkeypatch.setattr(entry.uvicorn, "run", fake_run)
    entry.main()

    app = captured["app"]
    assert isinstance(app, FastAPI)
    assert app.title == "Bench"
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 9100
    assert captured["log_level"] == "warning"
    assert captured["timeout_graceful_shutdown"] == 5


def test_main_exits_2_with_message_on_invalid_config(monkeypatch, tmp_path, capsys):
    config_dir = tmp_path / "swler"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text("port = 99999\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    with pytest.raises(SystemExit) as excinfo:
        entry.main()
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert err.startswith("swler: invalid configuration:")  # no traceback
    assert "port" in err
