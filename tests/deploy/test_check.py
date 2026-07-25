"""check.sh: read-only doctor — PASS/WARN/FAIL behavior, configured (not
hardcoded) ports, bus-less degradation, and a meaningful no-write proof."""


def test_check_healthy_sandbox_passes_and_is_read_only(sandbox):
    device = sandbox.root / "dev-ttyFAKE0"
    device.write_text("")
    assert sandbox.run("install.sh", "--device", str(device)).returncode == 0
    before = sandbox.fingerprint()  # stub call log lives outside this tree
    result = sandbox.run("check.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert sandbox.fingerprint() == before  # nothing written anywhere
    out = result.stdout
    assert "PASS  venv: Python 3.14.0" in out
    assert "PASS  config:" in out
    assert "PASS  rigctld:" in out
    assert f"radio device present: {device}" in out  # read from installed unit
    assert "unit installed:" in out
    assert "RESULT: all checks passed" in out


def test_check_reports_absent_device_as_warning_not_failure(sandbox):
    """R2: device presence is reported separately; absence never fails."""
    assert sandbox.run(
        "install.sh", "--device", "/dev/swler-surely-absent0"
    ).returncode == 0
    result = sandbox.run("check.sh")
    assert result.returncode == 0, result.stdout
    assert "radio device absent: /dev/swler-surely-absent0" in result.stdout


def test_check_reads_configured_port_not_hardcoded_default(sandbox):
    result = sandbox.run("check.sh", env={"SWLER_STUB_ALT_PORT": "1"})
    assert result.returncode == 0
    assert ":9999/" in result.stdout  # manual URLs use the configured port
    assert ":8073/" not in result.stdout


def test_check_fails_on_invalid_config(sandbox):
    result = sandbox.run("check.sh", env={"SWLER_STUB_CONFIG_FAIL": "1"})
    assert result.returncode == 1
    assert "FAIL  config:" in result.stdout
    assert "RESULT: 1 check(s) FAILED" in result.stdout


def test_check_fails_on_missing_dialout_membership(sandbox):
    result = sandbox.run("check.sh", env={"SWLER_STUB_NO_DIALOUT": "1"})
    assert result.returncode == 1
    assert "NOT in 'dialout'" in result.stdout
    assert "sudo usermod -a -G dialout" in result.stdout  # printed, never run


def test_check_degrades_without_user_bus(sandbox):
    result = sandbox.run("check.sh", env={"SWLER_STUB_NO_BUS": "1"})
    assert result.returncode == 0, result.stdout
    assert "user manager unreachable" in result.stdout


def test_check_never_probes_remote_hosts(sandbox):
    result = sandbox.run("check.sh")
    assert result.returncode == 0
    # Reachability is manual-only: commands printed, no probe in the call log.
    assert "verified manually" in result.stdout
    assert "curl" not in sandbox.calls()  # no probe ran (nothing listening)


def test_check_fails_on_rigctld_host_mismatch_with_installed_unit(sandbox):
    """R2: the native unit listens on 127.0.0.1; a different configured
    rigctld_host is a FAIL once the unit is installed, a WARN before."""
    result = sandbox.run("check.sh", env={"SWLER_STUB_REMOTE_RIGCTLD": "1"})
    assert result.returncode == 0  # unit not installed yet -> WARN only
    assert "WARN  rigctld_host is '192.168.1.50'" in result.stdout
    assert sandbox.run("install.sh").returncode == 0  # installs with 127.0.0.1
    result = sandbox.run("check.sh", env={"SWLER_STUB_REMOTE_RIGCTLD": "1"})
    assert result.returncode == 1
    assert "FAIL  rigctld_host is '192.168.1.50'" in result.stdout


def test_check_fails_on_relative_db_path(sandbox):
    result = sandbox.run("check.sh", env={"SWLER_STUB_REL_DB": "1"})
    assert result.returncode == 1
    assert "relative path 'relative/swler.db'" in result.stdout
    assert "Use an absolute path" in result.stdout
    assert "~/..." in result.stdout


def test_check_probes_ipv4_loopback_with_exact_url_and_noproxy(sandbox):
    result = sandbox.run("check.sh", env={"SWLER_STUB_LISTENING": "1"})
    assert result.returncode == 0, result.stdout
    assert "PASS  health:" in result.stdout
    curl_lines = [line for line in sandbox.calls().splitlines() if line.startswith("curl")]
    assert len(curl_lines) == 1
    assert "http://127.0.0.1:8073/health" in curl_lines[0]
    assert "--noproxy *" in curl_lines[0]  # environment proxies bypassed


def test_check_probes_ipv6_loopback_via_bracketed_url(sandbox):
    """R6: an IPv6 bind (:: / ::1) must be probed at [::1], never 127.0.0.1."""
    result = sandbox.run(
        "check.sh", env={"SWLER_STUB_LISTENING": "1", "SWLER_STUB_HOST_V6": "1"}
    )
    assert result.returncode == 0, result.stdout
    curl_lines = [line for line in sandbox.calls().splitlines() if line.startswith("curl")]
    assert len(curl_lines) == 1
    assert "http://[::1]:8073/health" in curl_lines[0]
    assert "127.0.0.1" not in curl_lines[0]


def test_check_warns_on_group_readable_config(sandbox):
    """R9: WARN when an existing config.toml is group/other readable; the
    installer never alters an existing config's contents or mode."""
    assert sandbox.run("install.sh").returncode == 0  # creates mode 600
    result = sandbox.run("check.sh")
    assert "config permissions" not in result.stdout  # 600 -> quiet
    (sandbox.config_dir / "config.toml").chmod(0o644)
    result = sandbox.run("check.sh")
    assert result.returncode == 0  # a WARN, not a FAIL
    assert "config permissions: config.toml is mode 644" in result.stdout


def test_check_app_only_mode_skips_serial_ownership_checks(sandbox):
    assert sandbox.run("install.sh", "--external-rigctld").returncode == 0
    result = sandbox.run("check.sh", env={"SWLER_STUB_NO_DIALOUT": "1"})
    assert result.returncode == 0, result.stdout
    assert "app-only mode" in result.stdout
    assert "serial device and dialout checks" in result.stdout
    assert "NOT in 'dialout'" not in result.stdout
    assert "external rigctld was not observed" in result.stdout
