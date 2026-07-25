#!/usr/bin/env bash
# Remove SWLer's user-level systemd units. This script removes ONLY unit files
# identifiable as SWLer-owned. It never deletes configuration, the catalog
# database, or an independently managed rigctld unit.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: uninstall.sh

Stops/disables the installed SWLer-owned units (warnings only if the user
manager is unreachable), removes their files, and reloads the user manager.
Configuration, data, and independently managed rigctld units are never touched.
EOF
}

case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    "") : ;;
    *) usage >&2; exit 2 ;;
esac

warn() { echo "uninstall.sh: warning: $*" >&2; }

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname -- "$SCRIPT_DIR")"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
UNIT_DIR="$CONFIG_HOME/systemd/user"
SWLER_CONFIG_DIR="$CONFIG_HOME/swler"

managed_rigctld=0
if [ -f "$UNIT_DIR/swler-rigctld.service" ] \
    && grep -q '^# User-level rigctld for SWLer' \
        "$UNIT_DIR/swler-rigctld.service"; then
    managed_rigctld=1
fi

if systemctl --user show-environment >/dev/null 2>&1; then
    for unit in swler.service swler-rigctld.service; do
        if [ -f "$UNIT_DIR/$unit" ] \
            && { [ "$unit" != "swler-rigctld.service" ] \
                || [ "$managed_rigctld" -eq 1 ]; }; then
            systemctl --user disable --now "$unit" 2>/dev/null \
                || warn "could not stop/disable $unit (not running)"
        fi
    done
    bus_ok=1
else
    warn "systemd user manager unreachable — units not stopped/disabled.
  If they are running, stop them later with:
  systemctl --user disable --now swler.service swler-rigctld.service"
    bus_ok=0
fi

removed=0
for unit in swler.service swler-rigctld.service; do
    if [ -f "$UNIT_DIR/$unit" ]; then
        if [ "$unit" = "swler-rigctld.service" ] \
            && [ "$managed_rigctld" -ne 1 ]; then
            warn "$UNIT_DIR/$unit was not created by SWLer and was left untouched"
            continue
        fi
        rm -f "$UNIT_DIR/$unit"
        echo "removed $UNIT_DIR/$unit"
        removed=1
    fi
done
[ "$removed" -eq 1 ] || echo "no SWLer unit files found in $UNIT_DIR — nothing to remove."

if [ "$bus_ok" -eq 1 ]; then
    systemctl --user daemon-reload 2>/dev/null || warn "daemon-reload failed"
fi

# Resolve the actual database path the app would use (honors XDG_DATA_HOME and
# a custom db_path). Falls back to the default location if the venv is gone.
DB_PATH="$DATA_HOME/swler/swler.db"
if [ -x "$REPO_DIR/.venv/bin/python" ]; then
    resolved="$("$REPO_DIR/.venv/bin/python" "$SCRIPT_DIR/_config_dump.py" 2>/dev/null \
        | sed -n 's/^db_path=//p')" || true
    [ -n "${resolved:-}" ] && DB_PATH="$resolved"
fi

# All printed commands are shell-quoted with printf %q so a path containing
# spaces or quotes can never break a copy-pasted command. Destructive commands
# are only printed for absolute resolved paths.
q_db="$(printf '%q' "$DB_PATH")"
q_db_wal="$(printf '%q' "$DB_PATH-wal")"
q_db_shm="$(printf '%q' "$DB_PATH-shm")"
q_cfg_dir="$(printf '%q' "$SWLER_CONFIG_DIR")"
q_cfg_file="$(printf '%q' "$SWLER_CONFIG_DIR/config.toml")"

cat <<EOF

Your configuration and data were KEPT:
  config:   $SWLER_CONFIG_DIR/config.toml
  database: $DB_PATH

To back them up first (recommended):
  sqlite3 $q_db ".backup '\$HOME/swler-backup.db'"
  cp $q_cfg_file "\$HOME/swler-config-backup.toml"
EOF

paths_absolute=1
case "$DB_PATH" in /*) : ;; *) paths_absolute=0 ;; esac
case "$SWLER_CONFIG_DIR" in /*) : ;; *) paths_absolute=0 ;; esac
if [ "$paths_absolute" -eq 1 ]; then
    cat <<EOF

DANGER — the following commands permanently DELETE your station catalog and
configuration. They are printed for reference only; this script never runs
them. Run them yourself only if you are sure:
  rm -f $q_db $q_db_wal $q_db_shm
  rm -r $q_cfg_dir
EOF
else
    cat <<EOF

WARNING: a resolved path above is NOT absolute (a relative db_path or
XDG override). Deletion commands are deliberately NOT printed, because a
relative path could delete the wrong files depending on where you run it.
Resolve the locations yourself before removing anything.
EOF
fi
