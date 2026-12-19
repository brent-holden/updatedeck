"""Exact GNOME Software handoff commands.

Flatpak updates resolve by AppStream ID; RPM updates resolve by package name.
UpdateDeck never assumes ``appstream://<pkgname>`` works for RPMs.
"""

from __future__ import annotations

import subprocess

from .model import Update
from .util import host_command_available, host_exec_argv, host_exec_enabled


def handoff_argv(update: Update) -> list[str] | None:
    if update.source == "flatpak":
        target = update.app_id or update.package
        if not target:
            return None
        return ["gnome-software", f"--details={target}"]
    if update.source == "dnf":
        if not update.package:
            return None
        return ["gnome-software", f"--details-pkg={update.package}"]
    return None


def gnome_software_available() -> bool:
    return host_command_available("gnome-software")


def launch_handoff(update: Update) -> list[str]:
    argv = handoff_argv(update)
    if argv is None:
        raise ValueError("this update has no GNOME Software handoff target")
    if not gnome_software_available():
        missing = "flatpak-spawn" if host_exec_enabled() else "gnome-software"
        raise FileNotFoundError(f"{missing} was not found on PATH")
    argv = host_exec_argv(argv)
    subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
        close_fds=True,
        start_new_session=True,
    )
    return argv