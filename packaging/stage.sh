#!/usr/bin/env bash
# Install UpdateDeck into a root tree, as a system package lays it out.
# Shared by the .rpm and .deb builds.
#
#   packaging/stage.sh DESTDIR
#
#   /usr/bin/updatedeck                       launcher
#   /usr/share/updatedeck/updatedeck/         the Python package
#   /usr/share/applications, metainfo, icons, license
#   /usr/lib/systemd/user/updatedeck.{service,timer}
set -euo pipefail

dest="${1:?usage: stage.sh DESTDIR}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
id=io.github.updatedeck.UpdateDeck

install -d "$dest/usr/share/updatedeck"
rm -rf "$dest/usr/share/updatedeck/updatedeck"
cp -a "$here/updatedeck" "$dest/usr/share/updatedeck/updatedeck"
find "$dest/usr/share/updatedeck" -name __pycache__ -prune -exec rm -rf {} +
find "$dest/usr/share/updatedeck" -name '*.pyc' -delete

install -Dm 0755 "$here/packaging/updatedeck-launcher" "$dest/usr/bin/updatedeck"
install -Dm 0644 "$here/data/$id.desktop" "$dest/usr/share/applications/$id.desktop"
install -Dm 0644 "$here/data/$id.metainfo.xml" "$dest/usr/share/metainfo/$id.metainfo.xml"
install -Dm 0644 "$here/data/$id.svg" \
    "$dest/usr/share/icons/hicolor/scalable/apps/$id.svg"
install -Dm 0644 "$here/data/updatedeck.service" \
    "$dest/usr/lib/systemd/user/updatedeck.service"
install -Dm 0644 "$here/data/updatedeck.timer" \
    "$dest/usr/lib/systemd/user/updatedeck.timer"
install -Dm 0644 "$here/LICENSE" "$dest/usr/share/licenses/updatedeck/LICENSE"
install -Dm 0644 "$here/README.md" "$dest/usr/share/doc/updatedeck/README.md"