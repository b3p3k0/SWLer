"""install.sh behavior in the hermetic sandbox: rendering, safety contract,
config preservation, XDG handling, and failure paths. No user bus, no
hardware, no network."""

from tests.deploy.conftest import assert_no_forbidden_calls

DEFAULT_DEVICE = (
    "/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_"
    "Controller_IC-7300_02028554-if00-port0"
)


def test_install_happy_path_renders_units_and_stops_short_of_enabling(sandbox):
    result = sandbox.run("install.sh")
    assert result.returncode == 0, result.stderr
    rigctld_unit = (sandbox.unit_dir / "swler-rigctld.service").read_text()
    swler_unit = (sandbox.unit_dir / "swler.service").read_text()
    # Device defaults to the approved stable by-id path even while absent.
    assert f"-r {DEFAULT_DEVICE} " in rigctld_unit
    assert "-t 4532" in rigctld_unit  # rigctld_port read from config, not hardcoded
    assert "-P NONE" in rigctld_unit and "-T 127.0.0.1" in rigctld_unit
    from tests.deploy.test_units import directives

    assert "--vfo" not in directives(rigctld_unit)
    assert f"ExecStart={sandbox.repo}/.venv/bin/swler" in swler_unit
    import re

    assert not re.search(r"@[A-Z_]+@", rigctld_unit + swler_unit)  # fully rendered
    # Manual steps are printed, never executed.
    assert "systemctl --user enable --now" in result.stdout
    assert "loginctl enable-linger" in result.stdout
    assert "systemd-analyze verify passed" in result.stdout
    calls = sandbox.calls()
    assert "systemctl --user daemon-reload" in calls
    assert "systemd-analyze --user verify" in calls
    assert_no_forbidden_calls(sandbox)


def test_external_rigctld_mode_installs_only_app_and_never_manages_daemon(sandbox):
    result = sandbox.run(
        "install.sh",
        "--external-rigctld",
        env={"SWLER_STUB_RADIO_PROFILE": "generic"},
    )
    assert result.returncode == 0, result.stderr
    assert (sandbox.unit_dir / "swler.service").is_file()
    assert not (sandbox.unit_dir / "swler-rigctld.service").exists()
    app_unit = (sandbox.unit_dir / "swler.service").read_text()
    assert "Wants=swler-rigctld.service" not in app_unit
    assert "After=swler-rigctld.service" not in app_unit
    assert "external rigctld left untouched" in result.stdout
    assert "systemctl --user enable --now swler.service" in result.stdout
    assert "enable --now swler-rigctld.service" not in result.stdout
    calls = sandbox.calls()
    assert "systemd-analyze --user verify" in calls
    verify_call = next(
        line for line in calls.splitlines() if line.startswith("systemd-analyze")
    )
    assert "swler-rigctld.service" not in verify_call
    assert_no_forbidden_calls(sandbox)


def test_external_mode_preserves_preexisting_rigctld_unit(sandbox):
    sandbox.unit_dir.mkdir(parents=True)
    existing = sandbox.unit_dir / "swler-rigctld.service"
    existing.write_text("user-owned daemon unit\n")
    result = sandbox.run("install.sh", "--external-rigctld")
    assert result.returncode == 0, result.stderr
    assert existing.read_text() == "user-owned daemon unit\n"
    assert "left untouched" in result.stderr


def test_install_rejects_conflicting_external_and_device_options(sandbox):
    result = sandbox.run(
        "install.sh",
        "--device",
        "/dev/ttyUSB0",
        "--external-rigctld",
    )
    assert result.returncode == 1
    assert "cannot be combined" in result.stderr


def test_native_ic7300_unit_rejects_generic_profile(sandbox):
    result = sandbox.run(
        "install.sh", env={"SWLER_STUB_RADIO_PROFILE": "generic"}
    )
    assert result.returncode == 1
    assert "specifically for the IC-7300" in result.stderr


def test_native_install_refuses_foreign_same_named_rigctld_unit(sandbox):
    sandbox.unit_dir.mkdir(parents=True)
    existing = sandbox.unit_dir / "swler-rigctld.service"
    existing.write_text("foreign unit\n")
    result = sandbox.run("install.sh")
    assert result.returncode == 1
    assert existing.read_text() == "foreign unit\n"
    assert "was not created by" in result.stderr


def test_install_honors_xdg_config_home(sandbox):
    xdg = sandbox.home / "custom-xdg"
    result = sandbox.run("install.sh", env={"XDG_CONFIG_HOME": str(xdg)})
    assert result.returncode == 0, result.stderr
    assert (xdg / "systemd" / "user" / "swler.service").is_file()
    assert (xdg / "swler" / "config.toml").is_file()
    assert not sandbox.unit_dir.exists()  # nothing under the default location


def test_swler_unit_pins_default_xdg_environment(sandbox):
    """R1: the runtime must see the same config/data the installer validated,
    so the unit carries explicit XDG Environment= directives."""
    assert sandbox.run("install.sh").returncode == 0
    unit = (sandbox.unit_dir / "swler.service").read_text()
    assert f"Environment=XDG_CONFIG_HOME={sandbox.home}/.config" in unit
    assert f"Environment=XDG_DATA_HOME={sandbox.home}/.local/share" in unit


def test_swler_unit_pins_custom_xdg_environment(sandbox):
    xdg_c = sandbox.home / "custom-xdg"
    xdg_d = sandbox.home / "custom-data"
    result = sandbox.run(
        "install.sh",
        env={"XDG_CONFIG_HOME": str(xdg_c), "XDG_DATA_HOME": str(xdg_d)},
    )
    assert result.returncode == 0, result.stderr
    unit = (xdg_c / "systemd" / "user" / "swler.service").read_text()
    assert f"Environment=XDG_CONFIG_HOME={xdg_c}" in unit
    assert f"Environment=XDG_DATA_HOME={xdg_d}" in unit


def test_install_rejects_unsafe_xdg_dirs(sandbox):
    result = sandbox.run(
        "install.sh", env={"XDG_DATA_HOME": str(sandbox.home / "da ta")}
    )
    assert result.returncode == 1
    assert "XDG data home" in result.stderr
    assert "no spaces" in result.stderr


def test_install_refuses_non_loopback_rigctld_host(sandbox):
    """R2: the native unit listens on 127.0.0.1 only; any other configured
    rigctld_host must refuse native service setup."""
    result = sandbox.run("install.sh", env={"SWLER_STUB_REMOTE_RIGCTLD": "1"})
    assert result.returncode == 1
    assert "rigctld_host = '192.168.1.50'" in result.stderr
    assert "127.0.0.1" in result.stderr
    assert not (sandbox.unit_dir / "swler.service").exists()


def test_install_refuses_relative_db_path(sandbox):
    """R3: a relative db_path is unstable under systemd — refuse, explain."""
    result = sandbox.run("install.sh", env={"SWLER_STUB_REL_DB": "1"})
    assert result.returncode == 1
    assert "relative path 'relative/swler.db'" in result.stderr
    assert "absolute path or ~/" in result.stderr
    assert not (sandbox.unit_dir / "swler.service").exists()


def test_verify_failure_leaves_existing_units_untouched_and_skips_reload(sandbox):
    """R4: units are rendered and verified in staging; a verify failure must
    leave pre-existing installed units byte-identical and never daemon-reload."""
    assert sandbox.run("install.sh", "--device", "/dev/ttyUSB98").returncode == 0
    before = {
        name: (sandbox.unit_dir / name).read_bytes()
        for name in ("swler-rigctld.service", "swler.service")
    }
    log_before = sandbox.calls()
    result = sandbox.run(
        "install.sh", "--device", "/dev/ttyUSB97",
        env={"SWLER_STUB_VERIFY_FAIL": "1"},
    )
    assert result.returncode == 1
    assert "left untouched" in result.stderr
    for name, content in before.items():
        assert (sandbox.unit_dir / name).read_bytes() == content
    new_calls = sandbox.calls()[len(log_before):]
    assert "systemd-analyze --user verify" in new_calls  # verify did run
    assert "daemon-reload" not in new_calls  # manager never reloaded


def test_install_creates_private_config_only_when_absent(sandbox):
    result = sandbox.run("install.sh")
    assert result.returncode == 0
    config = sandbox.config_dir / "config.toml"
    assert config.read_text() == (sandbox.repo / "config.example.toml").read_text()
    assert (config.stat().st_mode & 0o777) == 0o600
    assert (sandbox.config_dir.stat().st_mode & 0o777) == 0o700
    # Second run with a user-edited config: byte-identical afterwards.
    config.write_text("port = 9000\n")
    config.chmod(0o644)  # user's own choice of mode is also preserved
    result = sandbox.run("install.sh")
    assert result.returncode == 0
    assert "left untouched" in result.stdout
    assert config.read_text() == "port = 9000\n"
    assert (config.stat().st_mode & 0o777) == 0o644


def test_install_device_override_and_unsafe_paths(sandbox):
    result = sandbox.run("install.sh", "--device", "/dev/ttyUSB99")
    assert result.returncode == 0
    unit = (sandbox.unit_dir / "swler-rigctld.service").read_text()
    assert "-r /dev/ttyUSB99 " in unit
    for bad in ("relative/path", "/dev/tty USB0", "/dev/tty\nUSB0", "/dev/tty;rm"):
        result = sandbox.run("install.sh", "--device", bad)
        assert result.returncode == 1, bad
        assert "absolute path using only" in result.stderr


def test_install_warns_but_proceeds_when_device_absent(sandbox):
    """R2: installation must be possible while the radio is unplugged."""
    result = sandbox.run("install.sh", "--device", "/dev/swler-surely-absent0")
    assert result.returncode == 0, result.stderr
    assert "not present right now" in result.stderr  # warning, not failure
    unit = (sandbox.unit_dir / "swler-rigctld.service").read_text()
    assert "-r /dev/swler-surely-absent0 " in unit  # rendered anyway


def test_install_no_warning_when_device_present(sandbox):
    present = sandbox.root / "dev-ttyFAKE0"
    present.write_text("")
    result = sandbox.run("install.sh", "--device", str(present))
    assert result.returncode == 0, result.stderr
    assert "not present" not in result.stderr


def test_install_fails_clearly_on_invalid_config(sandbox):
    result = sandbox.run("install.sh", env={"SWLER_STUB_CONFIG_FAIL": "1"})
    assert result.returncode == 1
    assert "config validation failed" in result.stderr
    assert not (sandbox.unit_dir / "swler.service").exists()  # no units written


def test_install_fails_clearly_on_venv_path_with_space(sandbox, tmp_path):
    import shutil
    import subprocess

    spaced = tmp_path / "with space"
    shutil.copytree(sandbox.repo, spaced / "repo")
    result = subprocess.run(
        ["bash", str(spaced / "repo" / "scripts" / "install.sh")],
        capture_output=True, text=True, timeout=30,
        env={"HOME": str(sandbox.home), "PATH": f"{sandbox.stubbin}:/usr/bin:/bin",
             "USER": "user"},
    )
    assert result.returncode == 1
    assert "no spaces" in result.stderr


def test_install_fails_when_systemd_analyze_verify_fails(sandbox):
    result = sandbox.run("install.sh", env={"SWLER_STUB_VERIFY_FAIL": "1"})
    assert result.returncode == 1
    assert "systemd-analyze verify reported problems" in result.stderr


def test_install_skips_verify_when_systemd_analyze_absent(sandbox):
    (sandbox.stubbin / "systemd-analyze").unlink()
    result = sandbox.run("install.sh")
    assert result.returncode == 0, result.stderr
    assert "verify skipped" in result.stdout


def test_install_reports_missing_dialout_as_manual_step(sandbox):
    result = sandbox.run("install.sh", env={"SWLER_STUB_NO_DIALOUT": "1"})
    assert result.returncode == 0
    assert "sudo usermod -a -G dialout" in result.stdout  # printed, not run
    assert_no_forbidden_calls(sandbox)
