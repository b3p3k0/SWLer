"""Hermetic sandbox for the deploy scripts: fake repo, stub commands, no user
systemd bus, no hardware, no network. Every stub logs its argv to a file kept
OUTSIDE the fingerprinted tree so read-only assertions stay meaningful."""

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

_PY_STUB = """#!/bin/sh
echo "python $*" >> "{log}"
case "$*" in
  *_config_dump.py*)
    if [ "${{SWLER_STUB_CONFIG_FAIL:-}}" = "1" ]; then
      echo "config error: port must be between 1 and 65535, got 99999" >&2
      exit 2
    fi
    port=8073
    [ "${{SWLER_STUB_ALT_PORT:-}}" = "1" ] && port=9999
    host=0.0.0.0
    [ "${{SWLER_STUB_HOST_V6:-}}" = "1" ] && host=::
    rig_host=127.0.0.1
    [ "${{SWLER_STUB_REMOTE_RIGCTLD:-}}" = "1" ] && rig_host=192.168.1.50
    db="$HOME/.local/share/swler/swler.db"
    [ "${{SWLER_STUB_REL_DB:-}}" = "1" ] && db="relative/swler.db"
    [ "${{SWLER_STUB_QUOTE_DB:-}}" = "1" ] && db="$HOME/da ta/it's.db"
    printf 'host=%s\\nport=%s\\n' "$host" "$port"
    printf 'rigctld_host=%s\\nrigctld_port=4532\\n' "$rig_host"
    printf 'radio_profile=%s\\n' "${{SWLER_STUB_RADIO_PROFILE:-ic7300}}"
    printf 'db_path=%s\\n' "$db"
    printf 'audio_source=\\nseed_catalog=true\\n'
    ;;
  -V) echo "Python 3.14.0" ;;
esac
"""

_SS_STUB = """#!/bin/sh
echo "ss $*" >> "{log}"
if [ "${{SWLER_STUB_LISTENING:-}}" = "1" ]; then
  echo "LISTEN 0 128 *:8073 *:*"
  echo "LISTEN 0 128 *:9999 *:*"
fi
"""

_CURL_STUB = """#!/bin/sh
echo "curl $*" >> "{log}"
printf '{{"status": "ok", "version": "0.1.0"}}'
"""

_SYSTEMCTL_STUB = """#!/bin/sh
echo "systemctl $*" >> "{log}"
case "$*" in
  *show-environment*)
    [ "${{SWLER_STUB_NO_BUS:-}}" = "1" ] && exit 1
    exit 0 ;;
  *is-active*) echo "inactive"; exit 3 ;;
esac
exit 0
"""

_ANALYZE_STUB = """#!/bin/sh
echo "systemd-analyze $*" >> "{log}"
[ "${{SWLER_STUB_VERIFY_FAIL:-}}" = "1" ] && {{ echo "stub verify error" >&2; exit 1; }}
exit 0
"""

_ID_STUB = """#!/bin/sh
echo "id $*" >> "{log}"
case "$*" in
  -u) if [ "${{SWLER_STUB_ROOT:-}}" = "1" ]; then echo 0; else echo 1000; fi; exit 0 ;;
esac
if [ "${{SWLER_STUB_NO_DIALOUT:-}}" = "1" ]; then echo "user cdrom"; else echo "user cdrom dialout"; fi
"""

_LOGINCTL_STUB = """#!/bin/sh
echo "loginctl $*" >> "{log}"
if [ "${{SWLER_STUB_LINGER:-}}" = "yes" ]; then echo "Linger=yes"; else echo "Linger=no"; fi
"""

_SUDO_STUB = """#!/bin/sh
echo "sudo $*" >> "{log}"
exec "$@"
"""

_APT_GET_STUB = """#!/bin/sh
echo "apt-get $*" >> "{log}"
[ "${{SWLER_STUB_APT_FAIL:-}}" = "1" ] && exit 100
exit 0
"""

_APT_CACHE_STUB = """#!/bin/sh
echo "apt-cache $*" >> "{log}"
exit 0
"""

_DPKG_STUB = """#!/bin/sh
echo "dpkg $*" >> "{log}"
if [ "$1" = "-s" ]; then
  for pkg in ${{SWLER_STUB_MISSING_PKGS:-}}; do
    [ "$2" = "$pkg" ] && exit 1
  done
  exit 0
fi
exit 0
"""

_PACTL_STUB = """#!/bin/sh
echo "pactl $*" >> "{log}"
case "$*" in
  "list sources short")
    [ "${{SWLER_STUB_NO_SOURCES:-}}" = "1" ] && exit 0
    printf '1\\talsa_input.usb-Burr-Brown_USB_Audio_CODEC-00.analog-stereo\\tmodule\\ts16le\\tRUNNING\\n'
    printf '2\\talsa_input.pci-0000_00_1f.3.analog-stereo\\tmodule\\ts16le\\tIDLE\\n'
    printf '3\\talsa_output.pci-0000_00_1f.3.analog-stereo.monitor\\tmodule\\ts16le\\tIDLE\\n'
    ;;
esac
exit 0
"""

_PYTHON314_STUB = """#!/bin/sh
echo "python3.14 $*" >> "{log}"
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  mkdir -p "$3/bin"
  cp "{venvtpl}/python" "$3/bin/python"
  cp "{venvtpl}/pip" "$3/bin/pip"
  cp "{venvtpl}/swler" "$3/bin/swler"
fi
exit 0
"""

_PIP_STUB = """#!/bin/sh
echo "pip $*" >> "{log}"
exit 0
"""

_PLAIN_STUB = """#!/bin/sh
echo "{name} $*" >> "{log}"
exit 0
"""


# Every real tool the scripts may use. PATH is restricted to the stub dir
# plus symlinks to exactly these, so nothing host-specific (a real systemctl,
# systemd-analyze, curl, ...) can ever leak into a test.
_REAL_TOOLS = (
    "bash", "cat", "cp", "mkdir", "chmod", "sed", "dirname", "tr", "grep",
    "rm", "wc", "ls", "mktemp", "mv", "stat", "awk", "find", "sort", "sleep",
    "printf", "tput",
)


class Sandbox:
    def __init__(self, tmp_path: Path):
        self.root = tmp_path
        self.repo = tmp_path / "repo"
        self.home = tmp_path / "home"
        self.stubbin = tmp_path / "stubbin"
        self.realbin = tmp_path / "realbin"
        self.log = tmp_path / "calls.log"  # outside repo/ and home/

    @property
    def unit_dir(self) -> Path:
        return self.home / ".config" / "systemd" / "user"

    @property
    def config_dir(self) -> Path:
        return self.home / ".config" / "swler"

    def calls(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    @property
    def path_env(self) -> str:
        return f"{self.stubbin}:{self.realbin}"

    def run(self, script: str, *args: str, env: dict[str, str] | None = None,
            home: Path | None = None,
            input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        run_env = {
            "HOME": str(home if home is not None else self.home),
            "PATH": self.path_env,
            "USER": "user",
        }
        if env:
            run_env.update(env)
        target = self.repo / "scripts" / script
        if not target.exists():
            target = self.repo / script  # repo-root scripts (setup.sh)
        return subprocess.run(
            [str(self.realbin / "bash"), str(target), *args],
            capture_output=True, text=True, env=run_env, timeout=30,
            input=input_text,
        )

    def fingerprint(self) -> dict[str, str]:
        """Content hash of every file under repo/ and home/ (log excluded)."""
        digest: dict[str, str] = {}
        for base in (self.repo, self.home):
            for path in sorted(base.rglob("*")):
                if path.is_file():
                    digest[str(path.relative_to(self.root))] = hashlib.sha256(
                        path.read_bytes()
                    ).hexdigest()
        return digest


def _write_stub(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(0o755)


@pytest.fixture
def sandbox(tmp_path):
    box = Sandbox(tmp_path)
    (box.repo / "scripts").mkdir(parents=True)
    for name in ("install.sh", "uninstall.sh", "check.sh", "_config_dump.py"):
        shutil.copy(REPO / "scripts" / name, box.repo / "scripts" / name)
    shutil.copytree(REPO / "systemd", box.repo / "systemd")
    shutil.copy(REPO / "config.example.toml", box.repo / "config.example.toml")
    shutil.copy(REPO / "setup.sh", box.repo / "setup.sh")
    shutil.copy(REPO / "requirements.lock", box.repo / "requirements.lock")
    venv_bin = box.repo / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    _write_stub(venv_bin / "python", _PY_STUB.format(log=box.log))
    _write_stub(venv_bin / "swler", "#!/bin/sh\nexit 0\n")
    _write_stub(venv_bin / "pip", _PIP_STUB.format(log=box.log))
    # Template tree a `python3.14 -m venv` stub call copies into place, so the
    # venv-creation path produces a working fake environment.
    venv_tpl = box.root / "venvtpl"
    venv_tpl.mkdir()
    _write_stub(venv_tpl / "python", _PY_STUB.format(log=box.log))
    _write_stub(venv_tpl / "swler", "#!/bin/sh\nexit 0\n")
    _write_stub(venv_tpl / "pip", _PIP_STUB.format(log=box.log))
    box.home.mkdir()
    box.stubbin.mkdir()
    box.realbin.mkdir()
    for name in _REAL_TOOLS:
        real = shutil.which(name)
        assert real is not None, f"required tool missing on host: {name}"
        (box.realbin / name).symlink_to(real)
    _write_stub(box.stubbin / "systemctl", _SYSTEMCTL_STUB.format(log=box.log))
    _write_stub(box.stubbin / "systemd-analyze", _ANALYZE_STUB.format(log=box.log))
    _write_stub(box.stubbin / "id", _ID_STUB.format(log=box.log))
    _write_stub(box.stubbin / "loginctl", _LOGINCTL_STUB.format(log=box.log))
    for name in ("rigctld", "ffmpeg", "sqlite3", "usermod"):
        _write_stub(box.stubbin / name, _PLAIN_STUB.format(name=name, log=box.log))
    _write_stub(box.stubbin / "pactl", _PACTL_STUB.format(log=box.log))
    _write_stub(box.stubbin / "ss", _SS_STUB.format(log=box.log))
    _write_stub(box.stubbin / "curl", _CURL_STUB.format(log=box.log))
    _write_stub(box.stubbin / "sudo", _SUDO_STUB.format(log=box.log))
    _write_stub(box.stubbin / "apt-get", _APT_GET_STUB.format(log=box.log))
    _write_stub(box.stubbin / "apt-cache", _APT_CACHE_STUB.format(log=box.log))
    _write_stub(box.stubbin / "dpkg", _DPKG_STUB.format(log=box.log))
    _write_stub(
        box.stubbin / "python3.14",
        _PYTHON314_STUB.format(log=box.log, venvtpl=venv_tpl),
    )
    # run() builds a minimal env (HOME/PATH/USER only), so XDG variables from
    # the developer's session can never leak into the sandboxed scripts.
    return box


FORBIDDEN_CALLS = ("sudo", "apt", "pip", "usermod", "enable-linger")


def assert_no_forbidden_calls(box: Sandbox) -> None:
    log = box.calls()
    for word in FORBIDDEN_CALLS:
        assert word not in log, f"forbidden command in stub log: {word}\n{log}"
    for line in log.splitlines():
        assert not line.startswith("systemctl") or (
            " enable " not in f" {line} " and " start " not in f" {line} "
        ), f"service was enabled/started: {line}"


def assert_setup_policy(box: Sandbox) -> None:
    """setup.sh may elevate, but only in the sanctioned shapes: apt-get and
    usermod always arrive through sudo (so the user saw and confirmed the
    sudo line), while user-scope commands are never wrapped in sudo."""
    log = box.calls()
    lines = log.splitlines()
    for line in lines:
        if line.startswith(("apt-get ", "usermod ")):
            assert f"sudo {line}" in log, f"privileged call not via sudo: {line}"
        if line.startswith("sudo "):
            rest = line.removeprefix("sudo ")
            assert rest.startswith(("apt-get ", "usermod ")), (
                f"sudo used for a user-scope command: {line}"
            )
        if line.startswith("pip "):
            assert " install " in f" {line} ", f"unexpected pip call: {line}"
