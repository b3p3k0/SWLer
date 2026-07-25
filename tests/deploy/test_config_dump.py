"""scripts/_config_dump.py run with the real interpreter: XDG handling,
custom db_path resolution, and ConfigError exit — exactly the app's rules."""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DUMP = REPO / "scripts" / "_config_dump.py"


def _run(tmp_path, config_text=None):
    config_home = tmp_path / "xdg-config"
    data_home = tmp_path / "xdg-data"
    if config_text is not None:
        (config_home / "swler").mkdir(parents=True)
        (config_home / "swler" / "config.toml").write_text(config_text)
    return subprocess.run(
        [sys.executable, str(DUMP)],
        capture_output=True, text=True, timeout=30,
        env={
            "HOME": str(tmp_path / "home"),
            "XDG_CONFIG_HOME": str(config_home),
            "XDG_DATA_HOME": str(data_home),
        },
    )


def test_defaults_without_config(tmp_path):
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    lines = dict(line.split("=", 1) for line in result.stdout.splitlines())
    assert lines["host"] == "0.0.0.0"
    assert lines["port"] == "8073"
    assert lines["rigctld_host"] == "127.0.0.1"
    assert lines["rigctld_port"] == "4532"
    assert lines["radio_profile"] == "ic7300"
    # XDG_DATA_HOME is honored exactly as the app honors it.
    assert lines["db_path"] == str(tmp_path / "xdg-data" / "swler" / "swler.db")
    assert lines["audio_source"] == ""
    assert lines["seed_catalog"] == "true"


def test_custom_db_path_and_ports_are_resolved(tmp_path):
    result = _run(
        tmp_path,
        'db_path = "~/catalog/my.db"\nport = 9100\nrigctld_port = 4600\n',
    )
    assert result.returncode == 0, result.stderr
    lines = dict(line.split("=", 1) for line in result.stdout.splitlines())
    assert lines["port"] == "9100"
    assert lines["rigctld_port"] == "4600"
    # ~ expands against the sandbox HOME, exactly like resolve_db_path.
    assert lines["db_path"] == str(tmp_path / "home" / "catalog" / "my.db")


def test_custom_rigctld_host_is_dumped_verbatim(tmp_path):
    result = _run(tmp_path, 'rigctld_host = "192.168.1.50"\n')
    assert result.returncode == 0, result.stderr
    lines = dict(line.split("=", 1) for line in result.stdout.splitlines())
    assert lines["rigctld_host"] == "192.168.1.50"  # install/check reject it


def test_relative_db_path_is_dumped_unresolved(tmp_path):
    """The helper never silently resolves a relative db_path against its own
    cwd — it emits it verbatim so install/check can reject it."""
    result = _run(tmp_path, 'db_path = "relative/my.db"\n')
    assert result.returncode == 0, result.stderr
    lines = dict(line.split("=", 1) for line in result.stdout.splitlines())
    assert lines["db_path"] == "relative/my.db"


def test_invalid_config_exits_2_with_message(tmp_path):
    result = _run(tmp_path, "port = 99999\n")
    assert result.returncode == 2
    assert result.stderr.startswith("config error:")
    assert result.stdout == ""
