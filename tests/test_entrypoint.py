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
