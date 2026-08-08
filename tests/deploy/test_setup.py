"""The guided setup wizard: consent boundaries, idempotency, and delegation
to install.sh — all in the hermetic sandbox."""

import hashlib

from tests.deploy.conftest import assert_setup_policy


def _serial_dir(sandbox, *names):
    d = sandbox.root / "serial"
    d.mkdir(exist_ok=True)
    for name in names:
        (d / name).write_text("")
    return {"_SWLER_SERIAL_DIR": str(d)}


def test_yes_native_happy_path_orders_and_delegates(sandbox):
    result = sandbox.run(
        "setup.sh", "--yes",
        env={**_serial_dir(sandbox), "SWLER_STUB_MISSING_PKGS": "ffmpeg"},
    )
    log = sandbox.calls()
    assert "sudo apt-get install -y ffmpeg" in log
    # Delegation: units were installed by install.sh (analyze ran), then
    # enabled — in that order.
    assert log.index("apt-get") < log.index("systemd-analyze")
    assert "systemctl --user enable --now swler-rigctld.service swler.service" in log
    assert log.index("systemd-analyze") < log.index("enable --now")
    assert "loginctl enable-linger user" in log
    assert "usermod" not in log  # user already in dialout by default
    # Config created privately with the example content untouched otherwise.
    config = sandbox.config_dir / "config.toml"
    assert config.exists()
    assert (config.stat().st_mode & 0o777) == 0o600
    assert 'radio_profile = "ic7300"' in config.read_text()
    # Audio is never guessed non-interactively.
    assert "audio_source" in result.stdout
    assert "Things you chose to do later" in result.stdout
    # The wizard ends with the real health check.
    assert "RESULT:" in result.stdout
    assert_setup_policy(sandbox)


def test_yes_external_sets_generic_profile_and_skips_radio_steps(sandbox):
    result = sandbox.run(
        "setup.sh", "--yes", "--external-rigctld", env=_serial_dir(sandbox)
    )
    log = sandbox.calls()
    assert "--external-rigctld" in (sandbox.repo / "setup.sh").read_text()
    assert 'radio_profile = "generic"' in (
        sandbox.config_dir / "config.toml"
    ).read_text()
    assert "systemctl --user enable --now swler.service" in log
    assert "swler-rigctld" not in log.replace("swler-rigctld.service left", "")
    assert "usermod" not in log
    assert "RESULT:" in result.stdout
    assert_setup_policy(sandbox)


def test_interactive_decline_everything_stays_unprivileged(sandbox):
    answers = "\n".join(
        ["", "n", "1", "n", "3", "", "n", "n", "n"]
    ) + "\n"
    result = sandbox.run(
        "setup.sh",
        env={
            **_serial_dir(sandbox),
            "SWLER_STUB_MISSING_PKGS": "ffmpeg sqlite3",
            "SWLER_STUB_NO_DIALOUT": "1",
        },
        input_text=answers,
    )
    log = sandbox.calls()
    for word in ("sudo", "apt-get", "usermod", "enable-linger"):
        assert word not in log, f"privileged call despite decline: {word}\n{log}"
    assert "enable --now" not in log
    # Every declined action lands in the deferred panel as a real command.
    assert "sudo apt install ffmpeg sqlite3" in result.stdout
    assert "systemctl --user enable --now" in result.stdout
    assert "loginctl enable-linger user" in result.stdout
    assert "sudo usermod -a -G dialout user" in result.stdout
    assert_setup_policy(sandbox)


def test_existing_config_values_survive_yes_mode(sandbox):
    sandbox.config_dir.mkdir(parents=True)
    config = sandbox.config_dir / "config.toml"
    config.write_text('radio_profile = "generic"\naudio_source = "mine"\n')
    before = hashlib.sha256(config.read_bytes()).hexdigest()
    result = sandbox.run(
        "setup.sh", "--yes",
        env={**_serial_dir(sandbox), "SWLER_STUB_RADIO_PROFILE": "generic"},
    )
    assert hashlib.sha256(config.read_bytes()).hexdigest() == before
    assert "leaving it alone" in result.stdout


def test_second_run_skips_completed_steps(sandbox):
    env = _serial_dir(sandbox)
    first = sandbox.run("setup.sh", "--yes", env=env)
    assert "Created" in first.stdout
    pip_calls = sandbox.calls().count("pip install")
    second = sandbox.run("setup.sh", "--yes", env=env)
    assert "it will not be overwritten" in second.stdout
    assert "already set up — skipping" in second.stdout
    assert "All system packages are already installed" in second.stdout
    assert sandbox.calls().count("pip install") == pip_calls


def test_fresh_venv_is_created_from_the_lockfile(sandbox):
    import shutil

    shutil.rmtree(sandbox.repo / ".venv")
    result = sandbox.run("setup.sh", "--yes", env=_serial_dir(sandbox))
    log = sandbox.calls()
    assert "python3.14 -m venv" in log
    assert "pip install -r" in log and "requirements.lock" in log
    assert "pip install -e" in log and "--no-deps" in log
    assert "Python environment ready" in result.stdout
    assert_setup_policy(sandbox)


def test_audio_picker_writes_selected_source(sandbox):
    answers = "\n".join(["", "2", "1", "", "n", "n"]) + "\n"
    result = sandbox.run(
        "setup.sh", env=_serial_dir(sandbox), input_text=answers
    )
    assert result.stdout.count("alsa_input") >= 1
    assert ".monitor" not in result.stdout
    config = (sandbox.config_dir / "config.toml").read_text()
    assert (
        'audio_source = "alsa_input.usb-Burr-Brown_USB_Audio_CODEC-00'
        '.analog-stereo"'
    ) in config


def test_audio_picker_skips_gracefully_without_sources(sandbox):
    answers = "\n".join(["", "2", "", "n", "n"]) + "\n"
    result = sandbox.run(
        "setup.sh",
        env={**_serial_dir(sandbox), "SWLER_STUB_NO_SOURCES": "1"},
        input_text=answers,
    )
    assert "No audio inputs found" in result.stdout
    assert "pactl list sources short" in result.stdout


def test_apt_failure_warns_and_continues(sandbox):
    result = sandbox.run(
        "setup.sh", "--yes",
        env={
            **_serial_dir(sandbox),
            "SWLER_STUB_MISSING_PKGS": "ffmpeg",
            "SWLER_STUB_APT_FAIL": "1",
        },
    )
    assert "Package installation failed" in result.stdout
    assert "sudo apt install ffmpeg" in result.stdout
    # The wizard still reached the health check.
    assert "RESULT:" in result.stdout


def test_install_failure_stops_before_enabling(sandbox):
    result = sandbox.run(
        "setup.sh", "--yes",
        env={**_serial_dir(sandbox), "SWLER_STUB_VERIFY_FAIL": "1"},
    )
    assert result.returncode != 0
    assert "unit installation did not complete" in result.stdout + result.stderr
    assert "enable --now" not in sandbox.calls()


def test_refuses_to_run_as_root(sandbox):
    result = sandbox.run(
        "setup.sh", "--yes",
        env={**_serial_dir(sandbox), "SWLER_STUB_ROOT": "1"},
    )
    assert result.returncode != 0
    assert "not root" in result.stderr
    assert sandbox.calls().count("apt-get") == 0


def test_preview_mode_installs_nothing_and_prints_foreground_run(sandbox):
    answers = "\n".join(["", "3", "1"]) + "\n"
    result = sandbox.run(
        "setup.sh", env=_serial_dir(sandbox), input_text=answers
    )
    assert result.returncode == 0
    log = sandbox.calls()
    assert "systemd-analyze" not in log  # install.sh never ran
    assert "enable --now" not in log
    assert ".venv/bin/swler" in result.stdout
    assert "run  ./setup.sh  again" in result.stdout
    assert not sandbox.unit_dir.exists()


def test_device_menu_uses_discovered_ic7300_path(sandbox):
    serial = _serial_dir(
        sandbox, "usb-Silicon_Labs_IC-7300_777-if00-port0"
    )
    answers = "\n".join(["", "1", "y", "1", "", "n", "n"]) + "\n"
    sandbox.run("setup.sh", env=serial, input_text=answers)
    unit = sandbox.unit_dir / "swler-rigctld.service"
    assert unit.exists()
    assert "usb-Silicon_Labs_IC-7300_777-if00-port0" in unit.read_text()


def test_conflicting_flags_and_usage(sandbox):
    conflict = sandbox.run(
        "setup.sh", "--device", "/dev/x", "--external-rigctld"
    )
    assert conflict.returncode != 0
    helptext = sandbox.run("setup.sh", "--help")
    assert helptext.returncode == 0
    assert "Guided, interactive SWLer setup" in helptext.stdout
