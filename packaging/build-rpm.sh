#!/usr/bin/env bash
# Build the UpdateDeck .rpm (noarch) into dist/.
#   packaging/build-rpm.sh          needs: rpm-build, desktop-file-utils
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/updatedeck/__init__.py")

top=$(mktemp -d)
trap 'rm -rf "$top"' EXIT
rpmbuild -bb --quiet \
    --define "_topdir $top" \
    --define "updatedeck_version $version" \
    --define "updatedeck_src $here" \
    --define "updatedeck_date $(LC_ALL=C date '+%a %b %d %Y')" \
    "$here/packaging/updatedeck.spec"
mkdir -p "$here/dist"
find "$top/RPMS" -name '*.rpm' -exec cp -t "$here/dist" {} +
ls -1 "$here"/dist/updatedeck-"$version"-*.rpm