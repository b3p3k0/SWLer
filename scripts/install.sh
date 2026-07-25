#!/usr/bin/env bash
# Install SWLer's user-level systemd units. Safe by design:
#   - never runs sudo, apt, pip, loginctl, usermod
#   - never enables or starts a service (exact commands are printed instead)
#   - never overwrites an existing config.toml
#   - never touches the catalog database
# Elevated or judgment-requiring steps are printed with expected results.
set -euo pipefail

DEFAULT_DEVICE="/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_IC-7300_02028554-if00-port0"

usage() {
    cat <<'EOF'
Usage: install.sh [--device PATH | --external-rigctld]

By default, renders the verified IC-7300 rigctld unit and the SWLer unit.
With --external-rigctld, installs only SWLer and leaves an existing loopback
rigctld entirely under the user's control. Nothing is enabled or started.

  --device PATH  absolute serial device path for the IC-7300
                 (default: the stable /dev/serial/by-id path for the rig)
  --external-rigctld
                 use an existing rigctld at the configured loopback port;
                 do not install or manage swler-rigctld.service
  -h, --help     show this help
EOF
}

fail() { echo "install.sh: error: $*" >&2; exit 1; }
warn() { echo "install.sh: warning: $*" >&2; }

# Reject anything that could break unit syntax or need shell/systemd quoting:
# absolute path, portable filename characters only (plus : @ +), so rendered
# ExecStart argv stays explicit and shell-free. We fail clearly rather than
# attempt systemd quoting.
validate_path() {
    local label="$1" value="$2"
    [[ "$value" =~ ^/[A-Za-z0-9._/:@+-]+$ ]] || fail \
        "$label '$value' must be an absolute path using only A-Za-z0-9._/:@+- \
(no spaces, quotes, or control characters)"
}

device="$DEFAULT_DEVICE"
external_rigctld=0
while [ $# -gt 0 ]; do
    case "$1" in
        --device)
            [ $# -ge 2 ] || { usage >&2; exit 2; }
            [ "$external_rigctld" -eq 0 ] || fail \
                "--device cannot be combined with --external-rigctld"
            device="$2"; shift 2 ;;
        --external-rigctld)
            [ "$device" = "$DEFAULT_DEVICE" ] || fail \
                "--external-rigctld cannot be combined with --device"
            external_rigctld=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname -- "$SCRIPT_DIR")"
VENV="$REPO_DIR/.venv"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
UNIT_DIR="$CONFIG_HOME/systemd/user"
SWLER_CONFIG_DIR="$CONFIG_HOME/swler"

# --- preflight -------------------------------------------------------------

[ -x "$VENV/bin/swler" ] || fail \
    "$VENV/bin/swler not found — create the venv first:
  python3.14 -m venv $REPO_DIR/.venv
  $VENV/bin/pip install -e '$REPO_DIR[dev]'"
pyversion="$("$VENV/bin/python" -V 2>&1)" || fail "cannot run $VENV/bin/python"
case "$pyversion" in
    "Python 3.14"*) : ;;
    *) fail "expected Python 3.14 in the venv, found: $pyversion" ;;
esac

RIGCTLD=""
if [ "$external_rigctld" -eq 0 ]; then
    RIGCTLD="$(command -v rigctld)" || fail \
        "rigctld not found on PATH. Install Hamlib manually, then re-run:
  sudo apt install libhamlib-utils
Expected result: 'rigctld --version' prints a Hamlib version string."
fi

validate_path "venv path" "$VENV"
if [ "$external_rigctld" -eq 0 ]; then
    validate_path "--device" "$device"
    validate_path "rigctld path" "$RIGCTLD"
fi
# The XDG base directories are baked into swler.service as Environment=
# directives so the systemd runtime sees exactly the config and database this
# installer validates — they must satisfy the same no-quoting path contract.
validate_path "XDG config home" "$CONFIG_HOME"
validate_path "XDG data home" "$DATA_HOME"
if [ "$external_rigctld" -eq 0 ] && [ ! -e "$device" ]; then
    warn "serial device $device is not present right now.
  Installing anyway: systemd will retry rigctld every 10 s and pick the radio
  up when it is connected and powered. Verify the path later with:
  ls -l /dev/serial/by-id/"
fi

# --- config (create only if absent; never overwrite) -----------------------

if [ -f "$SWLER_CONFIG_DIR/config.toml" ]; then
    echo "config: $SWLER_CONFIG_DIR/config.toml exists — left untouched."
else
    mkdir -p "$SWLER_CONFIG_DIR"
    chmod 700 "$SWLER_CONFIG_DIR"
    cp "$REPO_DIR/config.example.toml" "$SWLER_CONFIG_DIR/config.toml"
    chmod 600 "$SWLER_CONFIG_DIR/config.toml"
    echo "config: created $SWLER_CONFIG_DIR/config.toml from config.example.toml (mode 600)."
    echo "  Review it — especially audio_source — before starting the service."
fi

config_dump="$("$VENV/bin/python" "$SCRIPT_DIR/_config_dump.py")" || fail \
    "config validation failed (see message above). Fix $SWLER_CONFIG_DIR/config.toml and re-run."
rigctld_port="$(printf '%s\n' "$config_dump" | sed -n 's/^rigctld_port=//p')"
[[ "$rigctld_port" =~ ^[0-9]+$ ]] || fail "could not read rigctld_port from config"
app_port="$(printf '%s\n' "$config_dump" | sed -n 's/^port=//p')"
[[ "$app_port" =~ ^[0-9]+$ ]] || fail "could not read port from config"
rigctld_host="$(printf '%s\n' "$config_dump" | sed -n 's/^rigctld_host=//p')"
if [ "$rigctld_host" != "127.0.0.1" ]; then
    fail "config sets rigctld_host = '$rigctld_host'. This installer supports
loopback rigctld only. Set rigctld_host = \"127.0.0.1\" in
$SWLER_CONFIG_DIR/config.toml and keep the daemon local to the SWLer host."
fi
radio_profile="$(printf '%s\n' "$config_dump" | sed -n 's/^radio_profile=//p')"
case "$radio_profile" in ic7300|generic) : ;; *)
    fail "could not read a valid radio_profile from config" ;; esac
if [ "$external_rigctld" -eq 0 ] && [ "$radio_profile" != "ic7300" ]; then
    fail "the bundled swler-rigctld.service is specifically for the IC-7300,
but radio_profile is '$radio_profile'. Use radio_profile = \"ic7300\", or
re-run with --external-rigctld for your own daemon."
fi
db_path="$(printf '%s\n' "$config_dump" | sed -n 's/^db_path=//p')"
case "$db_path" in
    /*) : ;;
    *) fail "config resolves db_path to the relative path '$db_path'. Under
systemd the working directory is undefined, so a relative database path is
unstable. Use an absolute path or ~/... (which the app expands) in
$SWLER_CONFIG_DIR/config.toml." ;;
esac

# --- render units (safe literal substitution, no sed on user input) --------
# Units are rendered into a private staging directory under their exact final
# names and verified there BEFORE anything replaces the installed units or the
# user manager reloads. A verify failure leaves pre-existing units untouched.

render() {
    local template="$1" out="$2" content
    content="$(cat "$template")"
    content="${content//@RIGCTLD@/$RIGCTLD}"
    content="${content//@DEVICE@/$device}"
    content="${content//@RIGCTLD_PORT@/$rigctld_port}"
    content="${content//@VENV@/$VENV}"
    content="${content//@CONFIG_HOME@/$CONFIG_HOME}"
    content="${content//@DATA_HOME@/$DATA_HOME}"
    case "$content" in
        *@RIGCTLD@*|*@DEVICE@*|*@RIGCTLD_PORT@*|*@VENV@*|*@CONFIG_HOME@*|*@DATA_HOME@*)
            fail "unrendered token remains in $out" ;;
    esac
    printf '%s\n' "$content" > "$out"
}

STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
units=(swler.service)
if [ "$external_rigctld" -eq 0 ]; then
    render "$REPO_DIR/systemd/swler.service.in" "$STAGING/swler.service"
    render "$REPO_DIR/systemd/swler-rigctld.service.in" "$STAGING/swler-rigctld.service"
    units=(swler-rigctld.service swler.service)
else
    render "$REPO_DIR/systemd/swler-external.service.in" "$STAGING/swler.service"
fi

if command -v systemd-analyze >/dev/null 2>&1; then
    verify_paths=()
    for unit in "${units[@]}"; do verify_paths+=("$STAGING/$unit"); done
    if systemd-analyze --user verify "${verify_paths[@]}"; then
        echo "units: systemd-analyze verify passed (staged)."
    else
        fail "systemd-analyze verify reported problems with the rendered units
(see above). Existing installed units, if any, were left untouched and the
user manager was NOT reloaded."
    fi
else
    echo "units: systemd-analyze not found — verify skipped (content was validated during rendering)."
fi

mkdir -p "$UNIT_DIR"
if [ "$external_rigctld" -eq 0 ] \
    && [ -f "$UNIT_DIR/swler-rigctld.service" ] \
    && ! grep -q '^# User-level rigctld for SWLer' \
        "$UNIT_DIR/swler-rigctld.service"; then
    fail "$UNIT_DIR/swler-rigctld.service already exists but was not created by
SWLer. It was left untouched; choose --external-rigctld or resolve the unit
name conflict yourself."
fi
for unit in "${units[@]}"; do
    # Copy into the target directory, then rename: the final path flips over
    # in one atomic step even though staging is on another filesystem.
    cp "$STAGING/$unit" "$UNIT_DIR/.$unit.tmp"
    mv -f "$UNIT_DIR/.$unit.tmp" "$UNIT_DIR/$unit"
done
if [ "$external_rigctld" -eq 1 ]; then
    echo "units: installed $UNIT_DIR/swler.service only (external rigctld left untouched)"
    if [ -f "$UNIT_DIR/swler-rigctld.service" ]; then
        warn "$UNIT_DIR/swler-rigctld.service already exists and was left untouched.
  Ensure only one daemon owns 127.0.0.1:$rigctld_port before starting SWLer."
    fi
else
    echo "units: installed $UNIT_DIR/swler-rigctld.service and $UNIT_DIR/swler.service"
fi

if systemctl --user daemon-reload 2>/dev/null; then
    echo "units: user manager reloaded."
else
    warn "could not reach the systemd user manager (no user bus?).
  Run 'systemctl --user daemon-reload' from a normal desktop/login session."
fi

# --- manual next steps (this script deliberately stops here) ---------------

if [ "$external_rigctld" -eq 1 ]; then
cat <<EOF

Install prepared files and reloaded the user manager only. Nothing was
enabled or started. Manual next steps:

1. Confirm your existing rigctld is listening on 127.0.0.1:$rigctld_port in
   normal (non-VFO) protocol mode. SWLer does not install or manage it.

2. Enable and start SWLer:
     systemctl --user enable --now swler.service
   Expected: 'systemctl --user status swler.service' shows 'active (running)'
   and http://127.0.0.1:$app_port/health returns {"status": "ok", ...}.

3. Start at boot / keep running after logout (requires lingering):
     loginctl enable-linger $USER
   Expected: 'loginctl show-user $USER -p Linger' prints 'Linger=yes'.
   Without linger the services stop at logout and do not start at boot.
EOF
else
cat <<EOF

Install prepared files and reloaded the user manager only. Nothing was
enabled or started. Manual next steps:

1. Enable and start both services:
     systemctl --user enable --now swler-rigctld.service swler.service
   Expected: 'systemctl --user status swler.service' shows 'active (running)'
   and http://127.0.0.1:$app_port/health returns {"status": "ok", ...}.
   (rigctld shows repeated restarts until the radio is connected — that is
   the intended retry loop, not a fault.)

2. Start at boot / keep running after logout (requires lingering):
     loginctl enable-linger $USER
   Expected: 'loginctl show-user $USER -p Linger' prints 'Linger=yes'.
   Without linger the services stop at logout and do not start at boot.
EOF

if id -nG 2>/dev/null | tr ' ' '\n' | grep -qx dialout; then
    echo "3. Serial access: user is already in the 'dialout' group — nothing to do."
else
    cat <<EOF
3. Serial access: this user is NOT in the 'dialout' group. rigctld cannot
   open the radio until you run (then log out and back in):
     sudo usermod -a -G dialout $USER
   Expected: 'id -nG' lists 'dialout' after the new login.
EOF
fi
fi
