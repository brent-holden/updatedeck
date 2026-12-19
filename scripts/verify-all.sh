#!/usr/bin/env bash
# Run every verification step used for the README test report.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

echo "== pytest =="
python3 -m pytest

echo "== CLI integration (fake PATH, temporary HOME/XDG) =="
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/home" "$TMP/cache" "$TMP/config" "$TMP/data" "$TMP/state" "$TMP/runtime" "$TMP/bin"
chmod 700 "$TMP/runtime"
cat > "$TMP/bin/updatedeck" <<'EOF'
#!/bin/sh
exit 0
EOF
chmod +x "$TMP/bin/updatedeck"
HOME="$TMP/home" \
XDG_CACHE_HOME="$TMP/cache" \
XDG_CONFIG_HOME="$TMP/config" \
XDG_DATA_HOME="$TMP/data" \
XDG_STATE_HOME="$TMP/state" \
XDG_RUNTIME_DIR="$TMP/runtime" \
PATH="$ROOT/tests/fakebin:$TMP/bin:/usr/bin:/bin" \
UPDATEDECK_FIXTURES="$ROOT/tests/fixtures" \
UPDATEDECK_ARGV_LOG="$TMP/argv.jsonl" \
UPDATEDECK_APPSTREAM_PATHS="$ROOT/tests/fixtures/appstream" \
UPDATEDECK_APPSTREAM_SYSTEM_DIRS="" \
UPDATEDECK_FLATPAK_SYSTEM_DIR="$TMP/no-flatpak-system" \
UPDATEDECK_FLATPAK_USER_DIR="$TMP/no-flatpak-user" \
UPDATEDECK_DNF_CACHE_DIRS="" \
FAKE_FLATPAK_REMOTE_FAIL=debug-origin \
GSETTINGS_BACKEND=memory \
    python3 -m updatedeck check --json > "$TMP/check.json"
python3 - "$TMP/check.json" "$TMP/argv.jsonl" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1]))
assert payload["schema_version"] == 1
assert payload["summary"]["total"] == 6, payload["summary"]
assert payload["sources"]["dnf"]["status"] == "ok"
assert payload["sources"]["flatpak"]["status"] == "partial"
entries = [json.loads(line) for line in open(sys.argv[2]) if line.strip()]
assert any(entry["exe"] == "dnf5" and entry["argv"] == ["--cacheonly", "check-update", "--json"] for entry in entries)
forbidden = {"upgrade", "install", "remove", "erase", "distro-sync", "refresh", "--refresh", "update", "uninstall"}
for entry in entries:
    assert not forbidden.intersection(entry["argv"]), entry
print("CLI_INTEGRATION_OK")
PY

echo "== desktop-file-validate =="
desktop-file-validate data/io.github.updatedeck.UpdateDeck.desktop

echo "== appstreamcli validate --no-net =="
appstreamcli validate --no-net data/io.github.updatedeck.UpdateDeck.metainfo.xml

echo "== systemd-analyze --user verify =="
PATH="$TMP/bin:/usr/bin:/bin" systemd-analyze --user verify data/updatedeck.service data/updatedeck.timer

echo "== GTK smoke (Xvfb + D-Bus) =="
./scripts/gtk-smoke.sh

echo "VERIFY_ALL_OK"