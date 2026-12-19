#!/usr/bin/env bash
# Hermetic test runner: private Xvfb + private D-Bus + temporary HOME/XDG.
#
#   tests/headless.sh
#
# No host display, session bus, network (AF_INET/AF_INET6), package manager,
# service manager, or desktop launcher is reachable. Package/desktop commands
# resolve to the logging fakes in tests/fakebin; everything else comes from a
# temporary safe-bin directory containing ordinary user-space utilities.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d -t updatedeck-headless.XXXXXX)"
XVFB_PID=""

cleanup() {
    if [[ -n "$XVFB_PID" ]]; then
        kill "$XVFB_PID" 2>/dev/null || true
        wait "$XVFB_PID" 2>/dev/null || true
    fi
    rm -rf "$WORK"
}
trap cleanup EXIT INT TERM

# Remember the host values only so the isolation test can prove they differ.
export UPDATEDECK_HOST_DISPLAY="${DISPLAY:-}"
export UPDATEDECK_HOST_DBUS="${DBUS_SESSION_BUS_ADDRESS:-}"
unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS DBUS_SYSTEM_BUS_ADDRESS
unset AT_SPI_BUS_ADDRESS XAUTHORITY

# Pick an unused X display and start a private, Unix-socket-only Xvfb.
display_num=90
while [[ -e "/tmp/.X11-unix/X$display_num" || -e "/tmp/.X$display_num-lock" ]]; do
    display_num=$((display_num + 1))
done
/usr/bin/Xvfb ":$display_num" -screen 0 1280x900x24 -nolisten tcp -noreset \
    >"$WORK/xvfb.log" 2>&1 &
XVFB_PID=$!
export DISPLAY=":$display_num"
ready=0
for _ in $(seq 1 200); do
    if [[ -S "/tmp/.X11-unix/X$display_num" ]]; then
        ready=1
        break
    fi
    sleep 0.05
done
if [[ "$ready" != 1 ]]; then
    echo "private Xvfb did not start" >&2
    cat "$WORK/xvfb.log" >&2
    exit 1
fi

# Temporary HOME/XDG directories; nothing may read or write the real ones.
mkdir -p "$WORK/home" "$WORK/cache" "$WORK/config" "$WORK/data" \
    "$WORK/state" "$WORK/runtime"
chmod 700 "$WORK/runtime"
export HOME="$WORK/home"
export XDG_CACHE_HOME="$WORK/cache"
export XDG_CONFIG_HOME="$WORK/config"
export XDG_DATA_HOME="$WORK/data"
export XDG_STATE_HOME="$WORK/state"
export XDG_RUNTIME_DIR="$WORK/runtime"

export GSETTINGS_BACKEND=memory
export GTK_A11Y=none
export GDK_BACKEND=x11
export NO_AT_BRIDGE=1
export PYTHONDONTWRITEBYTECODE=1
export UPDATEDECK_HEADLESS=1
export UPDATEDECK_PRIVATE_DBUS=1
export UPDATEDECK_TEST_GUARD=1

# Safe PATH: logging fakes first, then ordinary utilities with package
# managers, service managers, and desktop launchers removed.
SAFE_BIN="$WORK/safe-bin"
/usr/bin/python3 - "$ROOT" "$SAFE_BIN" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]) / "tests" / "support"))
from safe_bin import build_safe_bin

build_safe_bin(Path(sys.argv[2]))
PY
export PATH="$ROOT/tests/fakebin:$SAFE_BIN"
export PYTHONPATH="$ROOT/tests/support:$ROOT${PYTHONPATH:+:$PYTHONPATH}"

echo "headless: DISPLAY=$DISPLAY (host: ${UPDATEDECK_HOST_DISPLAY:-none})"
echo "headless: private D-Bus via dbus-run-session"
echo "headless: HOME=$HOME"
echo "headless: PATH=$PATH"

cd "$ROOT"
dbus-run-session -- bash -euo pipefail -c '
    echo "headless: DBUS_SESSION_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS"
    python3 -m pytest
    python3 tests/gtk_smoke.py
'