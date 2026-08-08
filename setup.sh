#!/usr/bin/env bash
# SWLer guided setup — the friendly front door.
#
# Contract (the inverse of scripts/install.sh, which never elevates):
#   - runs 'sudo apt-get install' and 'sudo usermod' ONLY after you confirm
#     each one individually; declining prints the manual command instead
#   - enables/starts user services only after you confirm
#   - never overwrites an existing config.toml; individual keys change only
#     after an explicit yes (a config this run just created is filled freely)
#   - all systemd unit rendering and validation is delegated to
#     scripts/install.sh, which never runs sudo
#
# Re-running is safe: completed steps detect themselves and are skipped.
# The fully manual path lives in README.md and does exactly what this does.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$SCRIPT_DIR"
VENV="$REPO_DIR/.venv"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
CONFIG_FILE="$CONFIG_HOME/swler/config.toml"
SERIAL_DIR="${_SWLER_SERIAL_DIR:-/dev/serial/by-id}"
APT_PACKAGES=(libhamlib-utils ffmpeg pulseaudio-utils sqlite3)

YES=0
MODE=""        # native | external | preview
DEVICE=""
CONFIG_CREATED=0
DEFERRED=()
CHOICE=""

# --- output helpers --------------------------------------------------------

if [ -t 1 ] && command -v tput >/dev/null 2>&1 \
    && [ "$(tput colors 2>/dev/null || echo 0)" -ge 8 ]; then
    C_CYAN="$(tput setaf 6)"; C_GREEN="$(tput setaf 2)"
    C_YELLOW="$(tput setaf 3)"; C_RED="$(tput setaf 1)"
    C_BOLD="$(tput bold)"; C_OFF="$(tput sgr0)"
else
    C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_BOLD=""; C_OFF=""
fi

say()   { printf '%s▶%s %s\n' "$C_CYAN" "$C_OFF" "$*"; }
ok()    { printf '%s✔%s %s\n' "$C_GREEN" "$C_OFF" "$*"; }
note()  { printf '%s!%s %s\n' "$C_YELLOW" "$C_OFF" "$*"; }
abort() { printf '%s✘ ERROR:%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; exit 1; }

section() {
    printf '\n%s%s%s\n' "$C_BOLD" "$*" "$C_OFF"
    printf '─%.0s' {1..60}
    printf '\n'
}

confirm() {  # confirm PROMPT [y|n]
    local prompt="$1" default="${2:-y}" hint reply
    if [ "$YES" -eq 1 ]; then
        [ "$default" = "y" ] && return 0 || return 1
    fi
    [ "$default" = "y" ] && hint="[Y/n]" || hint="[y/N]"
    while true; do
        if ! read -rp "  $prompt $hint " reply; then reply="$default"; fi
        reply="${reply:-$default}"
        case "$reply" in
            [Yy]*) return 0 ;;
            [Nn]*) return 1 ;;
            *) echo "  Please answer y or n." ;;
        esac
    done
}

choose() {  # choose PROMPT DEFAULT item...  -> sets CHOICE to 1-based index
    local prompt="$1" default="$2" reply i
    shift 2
    local items=("$@")
    if [ "$YES" -eq 1 ]; then CHOICE="$default"; return 0; fi
    for i in "${!items[@]}"; do
        printf '  %d) %s\n' "$((i + 1))" "${items[$i]}"
    done
    while true; do
        if ! read -rp "  $prompt [${default}] " reply; then reply="$default"; fi
        reply="${reply:-$default}"
        if [[ "$reply" =~ ^[0-9]+$ ]] && [ "$reply" -ge 1 ] \
            && [ "$reply" -le "${#items[@]}" ]; then
            CHOICE="$reply"
            return 0
        fi
        echo "  Please enter a number between 1 and ${#items[@]}."
    done
}

pause() {
    [ "$YES" -eq 1 ] && return 0
    read -rp "  Press Enter to continue… " _ || true
}

run_logged() {
    say "\$ $*"
    "$@"
}

defer() { DEFERRED+=("$1"); }

# --- argument parsing ------------------------------------------------------

usage() {
    cat <<'EOF'
Usage: setup.sh [--yes] [--external-rigctld | --device PATH]

Guided, interactive SWLer setup. Asks before anything that needs sudo,
never overwrites an existing config, and finishes with the same health
check as scripts/check.sh. The equivalent manual steps are in README.md.

  --yes              accept every default and never prompt (audio source
                     selection is skipped — set it later in config.toml)
  --external-rigctld you already run a local rigctld; SWLer will use it
  --device PATH      serial device path for the IC-7300
  -h, --help         show this help
EOF
}

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --yes) YES=1; shift ;;
            --external-rigctld)
                [ -z "$DEVICE" ] || abort "--external-rigctld cannot be combined with --device"
                MODE="external"; shift ;;
            --device)
                [ $# -ge 2 ] || { usage >&2; exit 2; }
                [ "$MODE" != "external" ] || abort "--device cannot be combined with --external-rigctld"
                MODE="native"; DEVICE="$2"; shift 2 ;;
            -h|--help) usage; exit 0 ;;
            *) usage >&2; exit 2 ;;
        esac
    done
}

# --- steps -----------------------------------------------------------------

preflight() {
    if [ "$(id -u)" -eq 0 ]; then
        abort "please run setup.sh as your normal user, not root.
Everything installs per-user; the script asks for sudo only where needed."
    fi
    [ -f "$REPO_DIR/config.example.toml" ] || abort \
        "run this from the SWLer repository (config.example.toml not found)"
    printf '\n%s┌──────────────────────────────────────────────────────────┐%s\n' "$C_BOLD" "$C_OFF"
    printf '%s│  SWLer guided setup                                      │%s\n' "$C_BOLD" "$C_OFF"
    printf '%s└──────────────────────────────────────────────────────────┘%s\n' "$C_BOLD" "$C_OFF"
    cat <<'EOF'

  This takes about five minutes. It will, with your permission:

    1. Install a few system packages (Hamlib, FFmpeg, audio tools)
    2. Set up SWLer's own Python environment
    3. Ask which radio setup you have
    4. Find your radio and its audio on this computer
    5. Install and start the background services
    6. Run a health check

  You can stop at any time and re-run ./setup.sh later — finished
  steps are skipped. Every sudo command is shown before it runs.
  Prefer to type the commands yourself? See README.md.
EOF
    pause
}

step_apt() {
    section "[Step 1 of 8] System packages"
    say "SWLer needs Hamlib (radio control), FFmpeg (audio streaming),"
    say "PulseAudio tools (find your radio's audio), and SQLite (backups)."
    if ! command -v dpkg >/dev/null 2>&1; then
        note "This is not a Debian/Ubuntu system — install these yourself:"
        note "  ${APT_PACKAGES[*]}"
        defer "Install system packages: ${APT_PACKAGES[*]}"
        return 0
    fi
    local missing=() pkg
    for pkg in "${APT_PACKAGES[@]}"; do
        dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
    done
    if ! command -v python3.14 >/dev/null 2>&1; then
        if apt-cache show python3.14 >/dev/null 2>&1; then
            missing+=(python3.14 python3.14-venv)
        else
            note "python3.14 is required but not found, and your package"
            note "archive does not offer it. Install Python 3.14 first"
            note "(see README.md), then re-run ./setup.sh."
            defer "Install Python 3.14 (see README.md), then re-run ./setup.sh"
        fi
    fi
    if [ "${#missing[@]}" -eq 0 ]; then
        ok "All system packages are already installed — skipping."
        return 0
    fi
    say "Missing: ${missing[*]}"
    if confirm "Install them now with sudo apt-get?" y; then
        if ! run_logged sudo apt-get install -y "${missing[@]}"; then
            note "Package installation failed. Install manually and re-run:"
            note "  sudo apt install ${missing[*]}"
            defer "sudo apt install ${missing[*]}"
        else
            ok "Packages installed."
        fi
    else
        note "Skipped. SWLer will not fully work without them. Manual command:"
        note "  sudo apt install ${missing[*]}"
        defer "sudo apt install ${missing[*]}"
    fi
}

step_python() {
    section "[Step 2 of 8] SWLer's Python environment"
    say "SWLer keeps its own private Python setup inside the repo (.venv),"
    say "so nothing touches your system Python."
    if [ -x "$VENV/bin/swler" ] \
        && [[ "$("$VENV/bin/python" -V 2>&1)" == "Python 3.14"* ]]; then
        ok "Python environment already set up — skipping."
        return 0
    fi
    command -v python3.14 >/dev/null 2>&1 || abort \
        "python3.14 not found on this system. Install it (see README.md),
then re-run ./setup.sh — everything completed so far is remembered."
    run_logged python3.14 -m venv "$VENV" \
        || abort "could not create the Python environment"
    run_logged "$VENV/bin/pip" install -r "$REPO_DIR/requirements.lock" \
        || abort "could not install SWLer's Python packages"
    run_logged "$VENV/bin/pip" install -e "$REPO_DIR" --no-deps \
        || abort "could not install SWLer itself"
    ok "Python environment ready."
}

step_radio_mode() {
    section "[Step 3 of 8] Your radio setup"
    if [ -n "$MODE" ]; then
        ok "Radio mode set from command line: $MODE — skipping the question."
        return 0
    fi
    say "How is (or will) your receiver be connected?"
    choose "Choose" 1 \
        "Icom IC-7300 over USB — SWLer runs everything (recommended)" \
        "I already run rigctld for my radio — SWLer connects to it" \
        "No radio yet — just set up the web app to look around"
    case "$CHOICE" in
        1) MODE="native" ;;
        2) MODE="external" ;;
        3) MODE="preview" ;;
    esac
    ok "Selected: $MODE mode."
}

step_device() {
    [ "$MODE" = "native" ] || return 0
    section "[Step 4 of 8] Finding your IC-7300"
    if [ -n "$DEVICE" ]; then
        validate_device "$DEVICE"
        ok "Using device from command line: $DEVICE"
        return 0
    fi
    say "Looking for the radio's USB serial port (it should be connected"
    say "and powered on)…"
    while true; do
        local found=()
        while IFS= read -r line; do
            [ -n "$line" ] && found+=("$line")
        done < <(find "$SERIAL_DIR" -maxdepth 1 -name '*IC-7300*' 2>/dev/null | sort)
        if [ "${#found[@]}" -eq 1 ]; then
            ok "Found: ${found[0]}"
            if confirm "Use this device?" y; then
                DEVICE="${found[0]}"
                validate_device "$DEVICE"
                return 0
            fi
        elif [ "${#found[@]}" -gt 1 ]; then
            choose "Several IC-7300 ports found — which one?" 1 "${found[@]}"
            DEVICE="${found[$((CHOICE - 1))]}"
            validate_device "$DEVICE"
            ok "Using: $DEVICE"
            return 0
        else
            note "No IC-7300 serial port found. Check that the radio is"
            note "connected by USB and powered on."
        fi
        if ! confirm "Scan again? (n = continue with the standard path; the service retries every 10 s until the radio appears)" n; then
            DEVICE=""
            note "Continuing with the standard IC-7300 device path."
            return 0
        fi
    done
}

validate_device() {
    [[ "$1" =~ ^/[A-Za-z0-9._/:@+-]+$ ]] || abort \
        "device path '$1' must be absolute and use only A-Za-z0-9._/:@+-"
}

config_value() {  # config_value KEY -> prints current resolved value
    "$VENV/bin/python" "$REPO_DIR/scripts/_config_dump.py" 2>/dev/null \
        | sed -n "s/^$1=//p"
}

set_config_key() {  # set_config_key KEY VALUE
    local key="$1" value="$2" tmp
    tmp="$(mktemp)"
    if awk -v key="$key" -v val="$value" '
        BEGIN { done = 0 }
        $0 ~ "^" key " = " { print key " = \"" val "\""; done = 1; next }
        { print }
        END { exit done ? 0 : 1 }
    ' "$CONFIG_FILE" > "$tmp"; then
        chmod 600 "$tmp"
        mv -f "$tmp" "$CONFIG_FILE"
        if ! "$VENV/bin/python" "$REPO_DIR/scripts/_config_dump.py" >/dev/null; then
            abort "config no longer validates after setting $key — inspect $CONFIG_FILE"
        fi
        ok "Set $key = \"$value\" in config.toml."
        return 0
    fi
    rm -f "$tmp"
    note "Could not find a '$key = …' line to update (hand-edited config?)."
    note "Edit $CONFIG_FILE yourself and set: $key = \"$value\""
    if [ "$YES" -eq 1 ]; then
        defer "Set $key = \"$value\" in $CONFIG_FILE"
        return 0
    fi
    pause
    "$VENV/bin/python" "$REPO_DIR/scripts/_config_dump.py" >/dev/null \
        || abort "config does not validate — inspect $CONFIG_FILE"
}

maybe_set_config_key() {  # respects an existing config's values
    local key="$1" value="$2" current="$3"
    if [ "$current" = "$value" ]; then
        ok "$key is already \"$value\" — skipping."
        return 0
    fi
    if [ "$CONFIG_CREATED" -eq 1 ]; then
        set_config_key "$key" "$value"
        return 0
    fi
    if [ "$YES" -eq 1 ]; then
        note "Your existing config sets $key = \"$current\"; leaving it alone."
        defer "If intended, set $key = \"$value\" in $CONFIG_FILE"
        return 0
    fi
    if confirm "Your config currently sets $key = \"$current\". Change it to \"$value\"?" y; then
        set_config_key "$key" "$value"
    else
        note "Kept $key = \"$current\"."
    fi
}

step_config() {
    section "[Step 5 of 8] Configuration file"
    if [ -f "$CONFIG_FILE" ]; then
        ok "Config exists at $CONFIG_FILE — it will not be overwritten."
    else
        mkdir -p "$(dirname "$CONFIG_FILE")"
        chmod 700 "$(dirname "$CONFIG_FILE")"
        cp "$REPO_DIR/config.example.toml" "$CONFIG_FILE"
        chmod 600 "$CONFIG_FILE"
        CONFIG_CREATED=1
        ok "Created $CONFIG_FILE from the example (private, mode 600)."
    fi
    "$VENV/bin/python" "$REPO_DIR/scripts/_config_dump.py" >/dev/null \
        || abort "config does not validate — inspect $CONFIG_FILE and re-run"
    local profile current
    case "$MODE" in
        native)  profile="ic7300" ;;
        external) profile="generic" ;;
        *) return 0 ;;
    esac
    current="$(config_value radio_profile)"
    maybe_set_config_key radio_profile "$profile" "$current"
}

step_audio() {
    section "[Step 6 of 8] Radio receive audio"
    say "SWLer streams the radio's USB audio to your browser. It needs to"
    say "know which audio input on this computer is the radio."
    if ! command -v pactl >/dev/null 2>&1; then
        note "pactl not found — skipping. Later, run 'pactl list sources short'"
        note "and put the source name in $CONFIG_FILE (audio_source)."
        defer "Set audio_source in $CONFIG_FILE (pactl list sources short)"
        return 0
    fi
    local current
    current="$(config_value audio_source)"
    if [ -n "$current" ] && [ "$CONFIG_CREATED" -eq 0 ]; then
        ok "audio_source is already set to: $current"
        if ! confirm "Keep it?" y; then
            pick_audio_source
        fi
        return 0
    fi
    if [ "$YES" -eq 1 ]; then
        note "Non-interactive run: audio source not chosen automatically."
        note "The example value is a guess and is wrong on most machines."
        defer "Set audio_source in $CONFIG_FILE (pactl list sources short)"
        return 0
    fi
    pick_audio_source
}

pick_audio_source() {
    local sources=() line default_index=1 i
    while IFS= read -r line; do
        [ -n "$line" ] && sources+=("$line")
    done < <(pactl list sources short 2>/dev/null \
        | awk '$2 !~ /\.monitor$/ { print $2 }')
    if [ "${#sources[@]}" -eq 0 ]; then
        note "No audio inputs found (is the radio's USB connected?)."
        note "Later: pactl list sources short → audio_source in $CONFIG_FILE"
        defer "Set audio_source in $CONFIG_FILE (pactl list sources short)"
        return 0
    fi
    for i in "${!sources[@]}"; do
        if printf '%s' "${sources[$i]}" \
            | grep -qiE 'IC-7300|USB_Audio_CODEC|Burr-Brown'; then
            default_index="$((i + 1))"
            break
        fi
    done
    say "Audio inputs on this computer (the IC-7300 usually appears as a"
    say "'USB Audio CODEC'):"
    choose "Which one is the radio? (the last entry skips)" \
        "$default_index" "${sources[@]}" "Skip — configure later"
    if [ "$CHOICE" -eq "$(( ${#sources[@]} + 1 ))" ]; then
        note "Skipped. Later: pactl list sources short → audio_source"
        defer "Set audio_source in $CONFIG_FILE (pactl list sources short)"
        return 0
    fi
    set_config_key audio_source "${sources[$((CHOICE - 1))]}"
}

step_install_units() {
    [ "$MODE" = "preview" ] && return 0
    section "[Step 7 of 8] Background services"
    say "Installing SWLer's user services (this uses scripts/install.sh,"
    say "which validates everything and never needs sudo)."
    local args=()
    if [ "$MODE" = "external" ]; then
        args+=(--external-rigctld)
    elif [ -n "$DEVICE" ]; then
        args+=(--device "$DEVICE")
    fi
    while ! run_logged bash "$REPO_DIR/scripts/install.sh" "${args[@]}"; do
        note "Unit installation failed (see the message above)."
        if ! confirm "Try again?" n; then
            abort "unit installation did not complete — fix the issue above and re-run ./setup.sh"
        fi
    done
    say "The services are installed but not started yet. The next three"
    say "questions turn them on."
    pause
    step_enable
    step_linger
    step_dialout
}

step_enable() {
    local units=(swler.service)
    [ "$MODE" = "native" ] && units=(swler-rigctld.service swler.service)
    if systemctl --user is-enabled "${units[@]}" >/dev/null 2>&1 \
        && systemctl --user is-active "${units[@]}" >/dev/null 2>&1; then
        ok "Services are already enabled and running — skipping."
        return 0
    fi
    say "Enabling starts SWLer now and at every boot."
    if confirm "Enable and start SWLer now?" y; then
        run_logged systemctl --user enable --now "${units[@]}" \
            || note "enable/start reported a problem — 'systemctl --user status ${units[*]}' has details"
        local app_port
        app_port="$(config_value port)"
        if command -v curl >/dev/null 2>&1 && [[ "$app_port" =~ ^[0-9]+$ ]]; then
            sleep 1
            if curl -fsS --noproxy '*' "http://127.0.0.1:$app_port/health" \
                >/dev/null 2>&1; then
                ok "SWLer is answering at http://127.0.0.1:$app_port/"
            else
                note "No answer yet at http://127.0.0.1:$app_port/health —"
                note "it may still be starting. The health check at the end retests."
            fi
        fi
    else
        note "Skipped. Manual command:"
        note "  systemctl --user enable --now ${units[*]}"
        defer "systemctl --user enable --now ${units[*]}"
    fi
}

step_linger() {
    if loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q 'Linger=yes'; then
        ok "Lingering is already enabled — SWLer survives logout. Skipping."
        return 0
    fi
    say "Lingering keeps SWLer running after you log out and starts it at"
    say "boot. Without it, the services stop when you log out."
    if confirm "Enable lingering for $USER?" y; then
        run_logged loginctl enable-linger "$USER" \
            || note "could not enable lingering — run 'loginctl enable-linger $USER' from a desktop session"
    else
        note "Skipped. Manual command:  loginctl enable-linger $USER"
        defer "loginctl enable-linger $USER"
    fi
}

step_dialout() {
    [ "$MODE" = "native" ] || return 0
    if id -nG 2>/dev/null | tr ' ' '\n' | grep -qx dialout; then
        ok "Your user can already open serial ports (dialout group). Skipping."
        return 0
    fi
    say "Your user is not in the 'dialout' group, so the radio's serial"
    say "port cannot be opened yet."
    if confirm "Add $USER to the dialout group with sudo?" y; then
        if run_logged sudo usermod -a -G dialout "$USER"; then
            note "IMPORTANT: log out and back in before the radio port works."
            note "Until then the health check will flag serial access — expected."
            defer "Log out and back in so the dialout group takes effect"
        else
            note "usermod failed. Manual command:  sudo usermod -a -G dialout $USER"
            defer "sudo usermod -a -G dialout $USER (then log out and back in)"
        fi
    else
        note "Skipped. Manual command:  sudo usermod -a -G dialout $USER"
        defer "sudo usermod -a -G dialout $USER (then log out and back in)"
    fi
}

step_check() {
    [ "$MODE" = "preview" ] && return 0
    section "[Step 8 of 8] Health check"
    say "Running the same read-only check you can repeat anytime with"
    say "scripts/check.sh:"
    echo
    CHECK_RC=0
    bash "$REPO_DIR/scripts/check.sh" || CHECK_RC=$?
}

finish_panel() {
    local app_port
    app_port="$(config_value port)"
    [[ "$app_port" =~ ^[0-9]+$ ]] || app_port=8073
    printf '\n%s┌──────────────────────────────────────────────────────────┐%s\n' "$C_BOLD" "$C_OFF"
    if [ "$MODE" = "preview" ]; then
        printf '%s│  Setup complete — preview mode                           │%s\n' "$C_BOLD" "$C_OFF"
    else
        printf '%s│  Setup complete                                          │%s\n' "$C_BOLD" "$C_OFF"
    fi
    printf '%s└──────────────────────────────────────────────────────────┘%s\n' "$C_BOLD" "$C_OFF"
    if [ "$MODE" = "preview" ]; then
        cat <<EOF

  To look around without a radio, run:
      $VENV/bin/swler
  then open  http://127.0.0.1:$app_port/  in a browser on this computer.
  Radio controls will show "disconnected" — that is expected.

  When your radio arrives, just run  ./setup.sh  again.
EOF
    else
        cat <<EOF

  Listen here:      http://127.0.0.1:$app_port/  (or this host's LAN address)
  Configuration:    $CONFIG_FILE
  Service logs:     journalctl --user -u swler.service -f
  Health check:     scripts/check.sh
  Remove services:  scripts/uninstall.sh
EOF
    fi
    if [ "${#DEFERRED[@]}" -gt 0 ]; then
        echo
        note "Things you chose to do later:"
        local item i=1
        for item in "${DEFERRED[@]}"; do
            printf '    %d. %s\n' "$i" "$item"
            i=$((i + 1))
        done
    fi
    echo
}

# --- main ------------------------------------------------------------------

main() {
    parse_args "$@"
    CHECK_RC=0
    preflight
    step_apt
    step_python
    step_radio_mode
    step_device
    step_config
    step_audio
    step_install_units
    step_check
    finish_panel
    exit "$CHECK_RC"
}

main "$@"
