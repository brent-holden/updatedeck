"""Prove the suite cannot reach the network, host desktop, or real packages."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from updatedeck.util import HOST_EXEC_COMMANDS


def test_environment_is_temporary_and_guarded(tmp_path):
    assert os.environ.get("UPDATEDECK_TEST_GUARD") == "1"
    assert os.environ.get("GSETTINGS_BACKEND") == "memory"
    assert os.environ.get("GTK_A11Y") == "none"
    for variable in (
        "HOME",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "XDG_RUNTIME_DIR",
    ):
        value = Path(os.environ[variable]).resolve()
        assert value.is_relative_to(tmp_path.resolve()), (variable, value)
    assert Path(os.environ["XDG_RUNTIME_DIR"]).stat().st_mode & 0o777 == 0o700


def test_ipv4_and_ipv6_sockets_are_blocked():
    with pytest.raises(PermissionError):
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(PermissionError):
        socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    # Unix-domain sockets remain available (D-Bus, X11, tempfile helpers).
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    left.close()
    right.close()


def test_display_and_session_bus_are_not_the_hosts():
    host_display = os.environ.get("UPDATEDECK_HOST_DISPLAY", "")
    host_bus = os.environ.get("UPDATEDECK_HOST_DBUS", "")
    if os.environ.get("UPDATEDECK_HEADLESS") == "1":
        assert os.environ.get("DISPLAY"), "headless run must provide private Xvfb"
        assert os.environ["DISPLAY"] != host_display
        assert os.environ.get("DBUS_SESSION_BUS_ADDRESS"), "headless run needs private D-Bus"
        assert os.environ["DBUS_SESSION_BUS_ADDRESS"] != host_bus
        assert "/run/user/" not in os.environ["DBUS_SESSION_BUS_ADDRESS"]
        assert os.environ.get("UPDATEDECK_PRIVATE_DBUS") == "1"
    else:
        assert "DISPLAY" not in os.environ
        assert "WAYLAND_DISPLAY" not in os.environ
        assert "DBUS_SESSION_BUS_ADDRESS" not in os.environ
    assert "DBUS_SYSTEM_BUS_ADDRESS" not in os.environ


def test_real_host_tools_are_not_on_the_safe_path(safe_bin):
    for name in HOST_EXEC_COMMANDS | {"xdg-open", "pkexec", "apt-get", "dpkg"}:
        assert not (Path(safe_bin) / name).exists(), name
    # The fakes are first on PATH, so ordinary names resolve to them.
    assert Path(os.environ["PATH"].split(os.pathsep)[0]).name == "fakebin"


def test_real_package_and_desktop_commands_are_refused():
    for argv in (
        ["/usr/bin/dnf5", "--version"],
        ["/usr/bin/rpm", "-qa"],
        ["/usr/bin/flatpak", "remotes"],
        ["/usr/bin/systemctl", "--user", "daemon-reload"],
        ["/usr/bin/gnome-software", "--version"],
        ["/usr/bin/notify-send", "hello"],
        ["/usr/bin/xdg-open", "https://example.invalid"],
    ):
        with pytest.raises(PermissionError):
            subprocess.run(argv, capture_output=True, timeout=10)
    with pytest.raises(PermissionError):
        subprocess.Popen(["harmless-name"], executable="/usr/bin/dnf5")


def test_fake_host_tools_are_allowed():
    result = subprocess.run(
        ["systemctl", "--user", "daemon-reload"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_os_exec_cannot_reach_real_host_tools():
    with pytest.raises(PermissionError):
        os.execvp("/usr/bin/dnf5", ["/usr/bin/dnf5", "--version"])
    with pytest.raises(PermissionError):
        os.execv("/usr/bin/dnf5", ["/usr/bin/dnf5", "--version"])


def test_child_python_inherits_network_and_host_tool_guard():
    child_code = (
        "import socket, subprocess;"
        "socket.socket(socket.AF_INET, socket.SOCK_STREAM)"
    )
    result = subprocess.run(
        [sys.executable, "-c", child_code],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert "AF_INET/AF_INET6 sockets are disabled" in result.stderr

    child_code = (
        "import subprocess;"
        "subprocess.run(['/usr/bin/dnf5', '--version'], capture_output=True)"
    )
    result = subprocess.run(
        [sys.executable, "-c", child_code],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert "host tool" in result.stderr