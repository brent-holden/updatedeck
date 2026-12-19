#!/usr/bin/env bash
# Build the UpdateDeck .deb (all architectures) into dist/.
#
#   packaging/build-deb.sh          needs: dpkg-deb, or podman (uses Ubuntu 26.04)
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/updatedeck/__init__.py")
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT

"$here/packaging/stage.sh" "$root"
# Debian keeps the licence and changelog in /usr/share/doc/<package>/.
rm -rf "$root/usr/share/licenses"
install -d "$root/usr/share/doc/updatedeck"
cat > "$root/usr/share/doc/updatedeck/copyright" <<'COPYRIGHT'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: UpdateDeck
Source: https://github.com/brent-holden/updatedeck

Files: *
Copyright: 2026 UpdateDeck contributors
License: MIT
 Permission is hereby granted, free of charge, to any person obtaining a
 copy of this software and associated documentation files (the "Software"),
 to deal in the Software without restriction, including without limitation
 the rights to use, copy, modify, merge, publish, distribute, sublicense,
 and/or sell copies of the Software, and to permit persons to whom the
 Software is furnished to do so, subject to the following conditions:
 .
 The above copyright notice and this permission notice shall be included in
 all copies or substantial portions of the Software.
 .
 THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
 FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
 DEALINGS IN THE SOFTWARE.
COPYRIGHT
printf 'updatedeck (%s) unstable; urgency=medium\n\n  * UpdateDeck %s; see https://github.com/brent-holden/updatedeck/releases\n\n -- Brent Holden <brent.holden@gmail.com>  %s\n' \
    "$version" "$version" "$(LC_ALL=C date -R)" | gzip -9n > "$root/usr/share/doc/updatedeck/changelog.gz"
chmod 0644 "$root/usr/share/doc/updatedeck/"*

install -d "$root/DEBIAN"
size=$(du -sk --exclude=DEBIAN "$root" | cut -f1)
cat > "$root/DEBIAN/control" <<CONTROL
Package: updatedeck
Version: $version
Section: gnome
Priority: optional
Architecture: all
Maintainer: Brent Holden <brent.holden@gmail.com>
Installed-Size: $size
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, libglib2.0-bin
Recommends: flatpak, gnome-software, libnotify-bin, systemd
Suggests: dnf5 | dnf, rpm
Homepage: https://github.com/brent-holden/updatedeck
Description: Read-only update inbox for RPM, Flatpak, and AppImage updates
 UpdateDeck gathers available RPM, Flatpak, and optional AppImage updates
 into one read-only GTK4/libadwaita inbox. It reads local package caches only:
 it never refreshes repository metadata and never installs, removes, or
 upgrades anything. Release notes come from local AppStream catalogs when a
 defensible match exists, and the actual transaction is handed off to GNOME
 Software.
CONTROL

mkdir -p "$here/dist"
out="$here/dist/updatedeck_${version}_all.deb"
if command -v dpkg-deb >/dev/null 2>&1; then
    dpkg-deb --build --root-owner-group -Zxz "$root" "$out" >/dev/null
else
    command -v podman >/dev/null 2>&1 || {
        echo "need dpkg-deb or podman to build the .deb" >&2
        exit 1
    }
    podman run --rm \
        -v "$root:/pkg:Z" \
        -v "$here/dist:/out:Z" \
        docker.io/library/ubuntu:26.04 \
        dpkg-deb --build --root-owner-group -Zxz /pkg "/out/$(basename "$out")" >/dev/null
fi
echo "$out"