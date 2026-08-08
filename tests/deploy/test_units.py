"""Content assertions on the unit templates and shell syntax of the scripts."""

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

RIGCTLD_UNIT = (REPO / "systemd" / "swler-rigctld.service.in").read_text()
SWLER_UNIT = (REPO / "systemd" / "swler.service.in").read_text()
EXTERNAL_UNIT = (REPO / "systemd" / "swler-external.service.in").read_text()


def directives(text):
    """Unit content without comment lines (comments may mention flags)."""
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


def _exec_start(text):
    return next(
        line for line in text.splitlines() if line.startswith("ExecStart=")
    )


def test_rigctld_unit_receive_only_loopback_contract():
    exec_start = _exec_start(RIGCTLD_UNIT)
    assert "-m 3073" in exec_start  # IC-7300 Hamlib model
    assert "-s 19200" in exec_start  # approved baud
    assert "-P NONE" in exec_start  # PTT disabled: receive-only
    assert "-T 127.0.0.1" in exec_start  # loopback only, never exposed
    assert "--vfo" not in directives(RIGCTLD_UNIT)  # vfo breaks reply framing
    assert "-t @RIGCTLD_PORT@" in exec_start  # port comes from config
    assert "-r @DEVICE@" in exec_start


def test_swler_unit_contract():
    assert _exec_start(SWLER_UNIT) == "ExecStart=@VENV@/bin/swler"
    assert "Wants=swler-rigctld.service" in SWLER_UNIT  # not Requires=
    assert "Requires=" not in directives(SWLER_UNIT)
    assert "After=swler-rigctld.service" in SWLER_UNIT
    # R1: the runtime is pinned to the installer-validated XDG directories.
    assert "Environment=XDG_CONFIG_HOME=@CONFIG_HOME@" in directives(SWLER_UNIT)
    assert "Environment=XDG_DATA_HOME=@DATA_HOME@" in directives(SWLER_UNIT)


def test_external_swler_unit_has_no_daemon_lifecycle_dependency():
    assert _exec_start(EXTERNAL_UNIT) == "ExecStart=@VENV@/bin/swler"
    assert "rigctld.service" not in directives(EXTERNAL_UNIT)
    assert "Environment=XDG_CONFIG_HOME=@CONFIG_HOME@" in directives(EXTERNAL_UNIT)
    assert "Environment=XDG_DATA_HOME=@DATA_HOME@" in directives(EXTERNAL_UNIT)


@pytest.mark.parametrize(
    "text",
    [RIGCTLD_UNIT, SWLER_UNIT, EXTERNAL_UNIT],
    ids=["rigctld", "swler", "external"],
)
def test_units_common_policies(text):
    assert "UMask=0077" in text  # newly created files stay private
    assert "Restart=on-failure" in text
    assert "WantedBy=default.target" in text
    assert "ListenStream" not in directives(text)  # no socket activation


def test_all_template_tokens_are_rendered_by_install():
    install = (REPO / "scripts" / "install.sh").read_text()
    import re

    templates = RIGCTLD_UNIT + SWLER_UNIT + EXTERNAL_UNIT
    for token in set(re.findall(r"@[A-Z_]+@", templates)):
        assert f"{token}" in install, f"install.sh does not render {token}"


@pytest.mark.parametrize(
    "script",
    ["scripts/install.sh", "scripts/uninstall.sh", "scripts/check.sh", "setup.sh"],
)
def test_scripts_pass_bash_syntax_check(script):
    result = subprocess.run(
        ["bash", "-n", str(REPO / script)],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
