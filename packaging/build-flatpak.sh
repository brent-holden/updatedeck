#!/usr/bin/env bash
# Build the UpdateDeck Flatpak bundle and an unsigned local repository.
#
#   packaging/build-flatpak.sh
#
# Needs: flatpak-builder, flatpak, and (from Flathub, per-user or system):
#   org.gnome.Platform//51 org.gnome.Sdk//51
#
# Output:
#   dist/flatpak-repo/                  unsigned OSTree repository
#   dist/updatedeck-<version>.flatpak   single-file bundle
set -euo pipefail

cd "$(dirname "$0")/.."

APP=io.github.updatedeck.UpdateDeck
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' updatedeck/__init__.py)
mkdir -p dist

flatpak-builder --user --force-clean --install-deps-from=flathub \
    --state-dir=dist/.flatpak-builder \
    --repo=dist/flatpak-repo \
    dist/flatpak-build \
    "flatpak/$APP.yml"

flatpak build-bundle \
    --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    dist/flatpak-repo "dist/updatedeck-$VERSION.flatpak" "$APP"

ls -la "dist/updatedeck-$VERSION.flatpak"
echo "Unsigned local repository: dist/flatpak-repo"