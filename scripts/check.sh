#!/usr/bin/env bash
# Read-only health check for a SWLer installation. Prints PASS/WARN/FAIL
# lines and exits 1 if anything FAILed. Never writes, never runs elevated
# commands, never probes beyond this machine.
set -uo pipefail

case "${1:-}" in
    -h|--help)
        echo "Usage: check.sh — read-only SWLer installation check"; exit 0 ;;
    "") : ;;
    *) echo "Usage: check.sh" >&2; exit 2 ;;
esac

DEFAULT_DEVICE="/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_IC-7300_02028554-if00-port0"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname -- "$SCRIPT_DIR")"
VENV="$REPO_DIR/.venv"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
UNIT_DIR="$CONFIG_HOME/systemd/user"
SWLER_CONFIG_DIR="$CONFIG_HOME/swler"

fails=0
pass() { echo "PASS  $*"; }
warn() { echo "WARN  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }

# --- venv ------------------------------------------------------------------

if [ -x "$VENV/bin/swler" ]; then
    pyversion="$("$VENV/bin/python" -V 2>&1)"
    case "$pyversion" in
        "Python 3.14"*) pass "venv: $pyversion at $VENV" ;;
        *) fail "venv python is '$pyversion', expected Python 3.14" ;;
    esac
else
    fail "venv: $VENV/bin/swler missing — create the venv and install:
      python3.14 -m venv $REPO_DIR/.venv
      $VENV/bin/pip install -e '$REPO_DIR[dev]'"
fi

# --- config ----------------------------------------------------------------

host="" ; app_port="" ; rigctld_host="" ; rigctld_port="" ; db_path="" ; audio_source=""
if [ -x "$VENV/bin/python" ]; then
    if config_dump="$("$VENV/bin/python" "$SCRIPT_DIR/_config_dump.py" 2>&1)"; then
        host="$(printf '%s\n' "$config_dump" | sed -n 's/^host=//p')"
        app_port="$(printf '%s\n' "$config_dump" | sed -n 's/^port=//p')"
        rigctld_host="$(printf '%s\n' "$config_dump" | sed -n 's/^rigctld_host=//p')"
        rigctld_port="$(printf '%s\n' "$config_dump" | sed -n 's/^rigctld_port=//p')"
        db_path="$(printf '%s\n' "$config_dump" | sed -n 's/^db_path=//p')"
        audio_source="$(printf '%s\n' "$config_dump" | sed -n 's/^audio_source=//p')"
        if [ -f "$SWLER_CONFIG_DIR/config.toml" ]; then
            pass "config: $SWLER_CONFIG_DIR/config.toml valid (host=$host port=$app_port rigctld_port=$rigctld_port)"
            perms="$(stat -c '%a' "$SWLER_CONFIG_DIR/config.toml" 2>/dev/null)" || perms=""
            if [ -n "$perms" ] && [ $(( 8#$perms & 8#077 )) -ne 0 ]; then
                warn "config permissions: config.toml is mode $perms (group/other
      readable). Recommended: chmod 600 (this script never changes it)"
            fi
        else
            warn "config: no config.toml at $SWLER_CONFIG_DIR — built-in defaults in use (host=$host port=$app_port)"
        fi
    else
        fail "config: $config_dump"
    fi
else
    warn "config: cannot validate without the venv"
fi

# The native rigctld unit always listens on 127.0.0.1; a different configured
# rigctld_host means the app would talk past the service this repo installs.
if [ -n "$rigctld_host" ] && [ "$rigctld_host" != "127.0.0.1" ]; then
    if [ -f "$UNIT_DIR/swler-rigctld.service" ]; then
        fail "rigctld_host is '$rigctld_host' but the installed native
      swler-rigctld.service listens on 127.0.0.1 only — the app is NOT using
      the native service. Set rigctld_host = \"127.0.0.1\" or uninstall it."
    else
        warn "rigctld_host is '$rigctld_host' (not 127.0.0.1) — the native
      swler-rigctld.service cannot be used with this config."
    fi
fi
if [ -n "$db_path" ]; then
    case "$db_path" in
        /*) : ;;
        *) fail "db_path resolves to the relative path '$db_path' — unstable
      under systemd (undefined working directory). Use an absolute path or
      ~/... in config.toml." ;;
    esac
fi

# --- database --------------------------------------------------------------

if [ -n "$db_path" ]; then
    if [ -f "$db_path" ]; then
        pass "database: $db_path ($(wc -c < "$db_path") bytes)"
    else
        warn "database: $db_path does not exist yet — created on first service start"
    fi
fi

# --- external tools --------------------------------------------------------

if command -v rigctld >/dev/null 2>&1; then
    pass "rigctld: $(command -v rigctld)"
else
    fail "rigctld missing — install manually: sudo apt install libhamlib-utils"
fi
if command -v ffmpeg >/dev/null 2>&1; then
    pass "ffmpeg: $(command -v ffmpeg)"
else
    warn "ffmpeg missing — audio streaming needs it: sudo apt install ffmpeg"
fi
if command -v sqlite3 >/dev/null 2>&1; then
    pass "sqlite3: $(command -v sqlite3) (needed for the documented backup command)"
else
    warn "sqlite3 missing — backups need it: sudo apt install sqlite3"
fi

# --- radio device and serial permissions -----------------------------------

device="$DEFAULT_DEVICE"
if [ -f "$UNIT_DIR/swler-rigctld.service" ]; then
    configured="$(sed -n 's/^ExecStart=.* -r \([^ ]*\) .*/\1/p' "$UNIT_DIR/swler-rigctld.service")"
    [ -n "$configured" ] && device="$configured"
fi
if [ -e "$device" ]; then
    pass "radio device present: $device"
else
    warn "radio device absent: $device
      (unplugged or powered off is fine — systemd retries rigctld every 10 s;
      list candidates with: ls -l /dev/serial/by-id/)"
fi
if id -nG 2>/dev/null | tr ' ' '\n' | grep -qx dialout; then
    pass "serial permissions: user is in the 'dialout' group"
else
    fail "serial permissions: user NOT in 'dialout' — run, then re-login:
      sudo usermod -a -G dialout $USER"
fi

# --- systemd units ---------------------------------------------------------

for unit in swler-rigctld.service swler.service; do
    if [ -f "$UNIT_DIR/$unit" ]; then
        pass "unit installed: $UNIT_DIR/$unit"
    else
        warn "unit not installed: $UNIT_DIR/$unit (run scripts/install.sh)"
    fi
done
if systemctl --user show-environment >/dev/null 2>&1; then
    for unit in swler-rigctld.service swler.service; do
        state="$(systemctl --user is-active "$unit" 2>/dev/null)" || true
        case "$state" in
            active) pass "unit active: $unit" ;;
            *) warn "unit not active: $unit (state: ${state:-unknown}) — start with:
      systemctl --user enable --now swler-rigctld.service swler.service" ;;
        esac
    done
    if command -v loginctl >/dev/null 2>&1; then
        linger="$(loginctl show-user "$USER" -p Linger 2>/dev/null)" || linger=""
        case "$linger" in
            Linger=yes) pass "lingering enabled: services survive logout and start at boot" ;;
            *) warn "lingering not enabled — services stop at logout and do not
      start at boot. Enable with: loginctl enable-linger $USER
      Verify: loginctl show-user $USER -p Linger  ->  Linger=yes" ;;
        esac
    fi
else
    warn "systemd user manager unreachable (no user bus in this session) —
      unit activity and lingering not checked. Re-run from a desktop/login
      session, or after: loginctl enable-linger $USER"
fi

# --- app reachability (local machine only, never probed remotely) ----------

if [ -n "$app_port" ]; then
    listening=0
    if command -v ss >/dev/null 2>&1; then
        if ss -ltn 2>/dev/null | grep -q ":$app_port "; then
            listening=1
            pass "app port $app_port is listening"
        else
            warn "app port $app_port is not listening (service not started?)"
        fi
    fi
    # Local-only probe: IPv4 loopback for IPv4/any/localhost binds, bracketed
    # IPv6 loopback for IPv6 binds. Any other configured host is printed as a
    # manual URL and never probed. --noproxy '*' keeps an environment proxy
    # from redirecting the loopback request off-machine.
    probe_url=""
    case "$host" in
        0.0.0.0|127.0.0.1|localhost) probe_url="http://127.0.0.1:$app_port/health" ;;
        ::|::1) probe_url="http://[::1]:$app_port/health" ;;
    esac
    if [ -n "$probe_url" ]; then
        if [ "$listening" -eq 1 ] && command -v curl >/dev/null 2>&1; then
            if health="$(curl -fsS --noproxy '*' --max-time 5 "$probe_url" 2>&1)"; then
                pass "health: $health"
            else
                fail "health probe failed on $probe_url: $health"
            fi
        else
            echo "INFO  verify manually: curl --noproxy '*' $probe_url"
        fi
    else
        echo "INFO  app bound to '$host' — not probed automatically. Verify manually:
      curl http://$host:$app_port/health"
    fi
fi

# --- audio, LAN, Tailscale (manual verification commands) ------------------

if [ -n "$audio_source" ]; then
    pass "audio_source configured: $audio_source
      (verify it exists: pactl list sources short)"
else
    warn "audio_source not set — audio streaming disabled. Discover the
      IC-7300 capture source with: pactl list sources short"
fi
cat <<EOF
INFO  reachability is verified manually, never probed by this script:
      LAN:       ip -4 addr        then open http://<this-ip>:${app_port:-8073}/
      Tailscale: tailscale ip -4   then open http://<tailscale-ip>:${app_port:-8073}/
EOF

# ---------------------------------------------------------------------------

if [ "$fails" -gt 0 ]; then
    echo "RESULT: $fails check(s) FAILED"
    exit 1
fi
echo "RESULT: all checks passed (warnings above, if any, are informational)"
