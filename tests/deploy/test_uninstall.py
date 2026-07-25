"""uninstall.sh: removes only SWLer-owned units, never config or data,
tolerates a missing user bus, and prints purely-manual cleanup guidance."""

from tests.deploy.conftest import assert_no_forbidden_calls


def _installed(sandbox):
    assert sandbox.run("install.sh").returncode == 0
    # A pre-existing catalog database that must survive uninstall.
    db = sandbox.home / ".local" / "share" / "swler" / "swler.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"precious catalog")
    return db


def test_uninstall_removes_units_and_keeps_config_and_data(sandbox):
    db = _installed(sandbox)
    result = sandbox.run("uninstall.sh")
    assert result.returncode == 0, result.stderr
    assert not (sandbox.unit_dir / "swler.service").exists()
    assert not (sandbox.unit_dir / "swler-rigctld.service").exists()
    assert (sandbox.config_dir / "config.toml").is_file()  # config kept
    assert db.read_bytes() == b"precious catalog"  # data kept
    calls = sandbox.calls()
    assert "disable --now swler.service" in calls
    assert "disable --now swler-rigctld.service" in calls
    assert "systemctl --user daemon-reload" in calls
    assert_no_forbidden_calls(sandbox)
    # Cleanup commands are printed with resolved absolute paths, DANGER-labeled.
    assert "DANGER" in result.stdout
    assert str(db) in result.stdout  # resolved db_path, honoring the config
    assert f"rm -r {sandbox.config_dir}" in result.stdout  # %q: plain when safe
    assert ".backup" in result.stdout  # backup command offered first


def test_uninstall_quotes_paths_with_spaces_and_quotes(sandbox):
    """R5: printed commands are printf-%q quoted so a hostile-looking path can
    never break a copy-pasted destructive command."""
    _installed(sandbox)
    result = sandbox.run("uninstall.sh", env={"SWLER_STUB_QUOTE_DB": "1"})
    assert result.returncode == 0, result.stderr
    out = result.stdout
    # db_path is $HOME/da ta/it's.db — space and single quote must be escaped.
    assert "da\\ ta/it\\'s.db" in out
    assert "da\\ ta/it\\'s.db-wal" in out
    assert "DANGER" in out  # absolute path, so deletion commands still print


def test_uninstall_omits_deletion_for_relative_db_path(sandbox):
    _installed(sandbox)
    result = sandbox.run("uninstall.sh", env={"SWLER_STUB_REL_DB": "1"})
    assert result.returncode == 0, result.stderr
    assert "NOT absolute" in result.stdout  # prominent warning
    assert "DANGER" not in result.stdout
    assert "rm -f" not in result.stdout  # no destructive command printed
    assert "rm -r" not in result.stdout


def test_uninstall_without_user_bus_still_removes_unit_files(sandbox):
    db = _installed(sandbox)
    result = sandbox.run("uninstall.sh", env={"SWLER_STUB_NO_BUS": "1"})
    assert result.returncode == 0, result.stderr
    assert not (sandbox.unit_dir / "swler.service").exists()
    assert not (sandbox.unit_dir / "swler-rigctld.service").exists()
    assert "user manager unreachable" in result.stderr  # warning, not failure
    assert db.read_bytes() == b"precious catalog"
    assert "disable --now" not in sandbox.calls().replace(
        "systemctl --user show-environment", ""
    )  # no stop/disable attempted without a bus


def test_uninstall_is_idempotent(sandbox):
    _installed(sandbox)
    assert sandbox.run("uninstall.sh").returncode == 0
    result = sandbox.run("uninstall.sh")
    assert result.returncode == 0
    assert "nothing to remove" in result.stdout


def test_app_only_uninstall_never_touches_foreign_rigctld_unit(sandbox):
    sandbox.unit_dir.mkdir(parents=True)
    foreign = sandbox.unit_dir / "swler-rigctld.service"
    foreign.write_text("foreign daemon unit\n")
    assert sandbox.run("install.sh", "--external-rigctld").returncode == 0
    log_before = sandbox.calls()
    result = sandbox.run("uninstall.sh")
    assert result.returncode == 0, result.stderr
    assert foreign.read_text() == "foreign daemon unit\n"
    new_calls = sandbox.calls()[len(log_before):]
    assert "disable --now swler-rigctld.service" not in new_calls
    assert "was not created by SWLer and was left untouched" in result.stderr
