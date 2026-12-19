"""Process-wide safety guard for UpdateDeck's test suite.

Installed by tests/conftest.py in the pytest process and by sitecustomize.py
in every Python child process spawned by the tests. It blocks:

* AF_INET/AF_INET6 sockets (no network from Python),
* shell=True subprocesses,
* real package-manager / desktop / privilege commands, even by absolute path.

The only allowed package/desktop tools are the logging fakes in tests/fakebin.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

_FAKEBIN = Path(__file__).resolve().parents[1] / "fakebin"
_BLOCKED_COMMANDS = frozenset(
    {
        "apt",
        "apt-get",
        "dbus-send",
        "dnf",
        "dnf5",
        "doas",
        "dpkg",
        "dpkg-deb",
        "flatpak",
        "flatpak-spawn",
        "gdbus",
        "gio",
        "gnome-software",
        "notify-send",
        "packagekitd",
        "pkcon",
        "pkexec",
        "rpm",
        "rpmbuild",
        "sudo",
        "systemctl",
        "systemd-run",
        "xdg-open",
        "yum",
    }
)
_INSTALLED = False


class GuardedSocket(socket.socket):
    """A socket that refuses IPv4/IPv6 but permits Unix-domain sockets."""

    def __init__(self, family=-1, type=-1, proto=-1, fileno=None):
        if family in (socket.AF_INET, socket.AF_INET6):
            raise PermissionError("AF_INET/AF_INET6 sockets are disabled in tests")
        super().__init__(family, type, proto, fileno)


def _is_fake(path: str) -> bool:
    try:
        return Path(path).resolve().is_relative_to(_FAKEBIN.resolve())
    except (OSError, ValueError):
        return False


def _check_executable(candidate, path: str | None = None) -> None:
    name = os.path.basename(os.fsdecode(os.fspath(candidate)))
    if name not in _BLOCKED_COMMANDS:
        return
    resolved = shutil.which(os.fsdecode(os.fspath(candidate)), path=path)
    if resolved is None or not _is_fake(resolved):
        raise PermissionError(
            f"{name} is a host tool; tests may only use tests/fakebin"
        )


class GuardedPopen(subprocess.Popen):
    """Popen that rejects shell invocations and real host tools."""

    def __init__(self, args, *popen_args, **kwargs):
        if kwargs.get("shell"):
            raise PermissionError("shell=True is disabled in tests")
        candidates = []
        if isinstance(args, (str, bytes, os.PathLike)):
            candidates.append(args)
        elif args:
            candidates.append(args[0])
        if kwargs.get("executable"):
            candidates.append(kwargs["executable"])
        env = kwargs.get("env")
        path = None if env is None else env.get("PATH", os.defpath)
        for candidate in candidates:
            _check_executable(candidate, path)
        super().__init__(args, *popen_args, **kwargs)


def _blocked_os_system(_command):
    raise PermissionError("os.system is disabled in tests")


def _check_exec_no_search(file) -> None:
    """Guard execv/execve, which do not search PATH."""

    name = os.path.basename(os.fsdecode(os.fspath(file)))
    if name not in _BLOCKED_COMMANDS:
        return
    path = Path(os.fsdecode(os.fspath(file)))
    if not path.is_absolute():
        path = Path.cwd() / path
    if not _is_fake(str(path)):
        raise PermissionError(
            f"{name} is a host tool; tests may only use tests/fakebin"
        )


def _execv_guard(file, _args):
    _check_exec_no_search(file)


def _execve_guard(file, _args, _env):
    _check_exec_no_search(file)


def _execvp_guard(file, _args):
    _check_executable(file, os.environ.get("PATH", os.defpath))


def _execvpe_guard(file, _args, env):
    _check_executable(file, env.get("PATH", os.defpath) if env is not None else None)


def _posix_spawn_guard(path, argv, env, *args, search_path: bool, **kwargs):
    if search_path:
        _check_executable(path, env.get("PATH", os.defpath))
        return _REAL_POSIX_SPAWNP(path, argv, env, *args, **kwargs)
    _check_exec_no_search(path)
    return _REAL_POSIX_SPAWN(path, argv, env, *args, **kwargs)


_REAL_EXECV = os.execv
_REAL_EXECVE = os.execve
_REAL_EXECVP = os.execvp
_REAL_EXECVPE = os.execvpe
_REAL_POSIX_SPAWN = getattr(os, "posix_spawn", None)
_REAL_POSIX_SPAWNP = getattr(os, "posix_spawnp", None)


def install() -> None:
    """Install the guard once per process."""

    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    socket.socket = GuardedSocket
    socket.SocketType = GuardedSocket
    subprocess.Popen = GuardedPopen
    os.system = _blocked_os_system

    def execv(file, args):
        _execv_guard(file, args)
        return _REAL_EXECV(file, args)

    def execve(file, args, env):
        _execve_guard(file, args, env)
        return _REAL_EXECVE(file, args, env)

    def execvp(file, args):
        _execvp_guard(file, args)
        return _REAL_EXECVP(file, args)

    def execvpe(file, args, env):
        _execvpe_guard(file, args, env)
        return _REAL_EXECVPE(file, args, env)

    os.execv = execv
    os.execve = execve
    os.execvp = execvp
    os.execvpe = execvpe

    if _REAL_POSIX_SPAWN is not None:
        def posix_spawn(path, argv, env, *args, **kwargs):
            return _posix_spawn_guard(
                path, argv, env, *args, search_path=False, **kwargs
            )

        os.posix_spawn = posix_spawn
    if _REAL_POSIX_SPAWNP is not None:
        def posix_spawnp(path, argv, env, *args, **kwargs):
            return _posix_spawn_guard(
                path, argv, env, *args, search_path=True, **kwargs
            )

        os.posix_spawnp = posix_spawnp