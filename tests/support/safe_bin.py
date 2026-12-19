"""Build a PATH directory that cannot reach host package/desktop tools.

The directory contains symlinks to ordinary host utilities (python3, bash,
coreutils, ...) but deliberately omits package managers, service managers,
and desktop launchers. Tests put tests/fakebin first, so those names resolve
to the logging fakes instead.
"""

from __future__ import annotations

import os
from pathlib import Path

BLOCKED_NAMES = frozenset(
    {
        "apt",
        "apt-get",
        "dbus-send",
        "dnf",
        "dnf5",
        "docker",
        "dpkg",
        "dpkg-deb",
        "flatpak",
        "flatpak-spawn",
        "gdbus",
        "gio",
        "gnome-software",
        "packagekitd",
        "pkcon",
        "pkexec",
        "podman",
        "rpm",
        "rpmbuild",
        "systemctl",
        "systemd-run",
        "notify-send",
        "sudo",
        "doas",
        "xdg-open",
        "yum",
    }
)


def build_safe_bin(destination: Path, source_dirs: tuple[str, ...] = ("/usr/bin", "/bin")) -> Path:
    """Populate *destination* with safe symlinks and return it."""

    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    seen = set()
    for directory in source_dirs:
        root = Path(directory)
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            name = entry.name
            if name in seen or name in BLOCKED_NAMES:
                continue
            seen.add(name)
            try:
                if not entry.is_file() or not os.access(entry, os.X_OK):
                    continue
            except OSError:
                continue
            target = destination / name
            if target.exists() or target.is_symlink():
                continue
            try:
                target.symlink_to(entry)
            except OSError:
                continue
    return destination