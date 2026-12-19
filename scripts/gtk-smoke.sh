#!/usr/bin/env bash
# Hermetic GTK smoke test: Xvfb + private D-Bus + temporary HOME/XDG.
# tests/headless.sh is the full runner; this is the standalone smoke entry
# point used by scripts/verify-all.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if ! command -v xvfb-run >/dev/null 2>&1; then
    echo "xvfb-run is required for the GTK smoke test" >&2
    exit 1
fi
if ! command -v dbus-run-session >/dev/null 2>&1; then
    echo "dbus-run-session is required for the GTK smoke test" >&2
    exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/home" "$WORK/cache" "$WORK/config" "$WORK/data" \
    "$WORK/state" "$WORK/runtime"
chmod 700 "$WORK/runtime"
export HOME="$WORK/home"
export XDG_CACHE_HOME="$WORK/cache"
export XDG_CONFIG_HOME="$WORK/config"
export XDG_DATA_HOME="$WORK/data"
export XDG_STATE_HOME="$WORK/state"
export XDG_RUNTIME_DIR="$WORK/runtime"
export PYTHONPATH="$ROOT/tests/support:$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export UPDATEDECK_TEST_GUARD=1
export GDK_BACKEND=x11
export GSETTINGS_BACKEND=memory
export GTK_A11Y=none
export NO_AT_BRIDGE=1
unset DBUS_SESSION_BUS_ADDRESS DBUS_SYSTEM_BUS_ADDRESS WAYLAND_DISPLAY

exec xvfb-run -a dbus-run-session -- python3 "$ROOT/tests/gtk_smoke.py"