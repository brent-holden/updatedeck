"""Small, dependency-free helpers: bounded subprocesses, XDG paths, atomic JSON."""

from __future__ import annotations

import json
import os
import selectors
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_OUTPUT = 4 * 1024 * 1024  # 4 MiB per stream

HOST_EXEC_ENV = "UPDATEDECK_HOST_EXEC"
HOST_EXEC_COMMANDS = frozenset(
    {"dnf5", "rpm", "flatpak", "systemctl", "notify-send", "gnome-software"}
)
FLATPAK_SPAWN = "flatpak-spawn"


@dataclass(frozen=True)
class CommandResult:
    """Result of a bounded, shell-free subprocess call."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    truncated: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and self.error is None


def _terminate(process: subprocess.Popen) -> None:
    try:
        process.kill()
    except (ProcessLookupError, PermissionError):
        pass


def host_exec_enabled(env: dict[str, str] | None = None) -> bool:
    """Return True when host commands should be routed through flatpak-spawn.

    The Flatpak build sets ``UPDATEDECK_HOST_EXEC=1`` in the sandbox. An
    explicit *env* mapping wins over the process environment so callers can
    test the behavior without mutating global state.
    """

    if env is not None and HOST_EXEC_ENV in env:
        return env[HOST_EXEC_ENV] == "1"
    return os.environ.get(HOST_EXEC_ENV) == "1"


def host_exec_argv(
    argv: list[str] | tuple[str, ...],
    *,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Prefix host-only commands with ``flatpak-spawn --host`` when enabled.

    Only the exact host tool names in ``HOST_EXEC_COMMANDS`` are wrapped; the
    command is never interpreted by a shell and an existing flatpak-spawn
    prefix is left alone.
    """

    parts = [str(part) for part in argv]
    if not parts or not host_exec_enabled(env):
        return parts
    if os.path.basename(parts[0]) in HOST_EXEC_COMMANDS:
        return [FLATPAK_SPAWN, "--host", *parts]
    return parts


def host_command_available(
    name: str,
    *,
    env: dict[str, str] | None = None,
    which_fn=None,
) -> bool:
    """Check a host tool directly, or flatpak-spawn when host exec is active."""

    lookup = which_fn or which
    if host_exec_enabled(env):
        return lookup(FLATPAK_SPAWN) is not None
    return lookup(name) is not None


def run_command(
    argv: list[str] | tuple[str, ...],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_output: int = DEFAULT_MAX_OUTPUT,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
) -> CommandResult:
    """Run *argv* without a shell, bounding wall time and captured output.

    Both stdout and stderr are drained concurrently so a chatty child cannot
    deadlock us. If either stream exceeds *max_output*, the child is killed and
    the result is marked truncated. No package-manager transaction can be
    smuggled through a shell because shell=False and argv is a sequence.

    With ``UPDATEDECK_HOST_EXEC=1`` (the Flatpak sandbox), host tools are
    transparently invoked through ``flatpak-spawn --host``.
    """

    argv = tuple(host_exec_argv(argv, env=env))
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=cwd,
            shell=False,
            bufsize=0,
        )
    except OSError as exc:
        return CommandResult(argv, 127, "", "", error=str(exc))

    assert process.stdout is not None and process.stderr is not None
    selector = selectors.DefaultSelector()
    stdout_fd = process.stdout.fileno()
    stderr_fd = process.stderr.fileno()
    streams = {stdout_fd: process.stdout, stderr_fd: process.stderr}
    buffers: dict[int, bytearray] = {fd: bytearray() for fd in streams}
    for fd in streams:
        os.set_blocking(fd, False)
        selector.register(fd, selectors.EVENT_READ)

    deadline = time.monotonic() + timeout
    timed_out = False
    truncated = False
    open_fds = set(streams)

    try:
        while open_fds:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                _terminate(process)
                break
            events = selector.select(min(remaining, 0.25))
            if not events:
                continue
            for key, _mask in events:
                fd = key.fd
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    if fd in open_fds:
                        open_fds.discard(fd)
                        try:
                            selector.unregister(fd)
                        except (KeyError, ValueError):
                            pass
                    continue
                buf = buffers[fd]
                buf.extend(chunk)
                if len(buf) > max_output:
                    del buf[max_output:]
                    truncated = True
                    _terminate(process)
                    open_fds.clear()
                    break
    finally:
        selector.close()
        for stream in streams.values():
            try:
                stream.close()
            except OSError:
                pass

    try:
        returncode = process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _terminate(process)
        returncode = process.wait()
    if timed_out:
        returncode = 124

    def decode(fd: int) -> str:
        return bytes(buffers[fd]).decode("utf-8", errors="replace")

    return CommandResult(
        argv=argv,
        returncode=returncode,
        stdout=decode(stdout_fd),
        stderr=decode(stderr_fd),
        timed_out=timed_out,
        truncated=truncated,
    )


def c_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a copy of the environment with stable C-locale parsing."""

    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    if extra:
        env.update(extra)
    return env


def which(name: str) -> str | None:
    return shutil.which(name)


def _xdg_path(env_name: str, fallback: str) -> Path:
    value = os.environ.get(env_name)
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / fallback


def xdg_cache_home() -> Path:
    return _xdg_path("XDG_CACHE_HOME", ".cache")


def xdg_state_home() -> Path:
    return _xdg_path("XDG_STATE_HOME", ".local/state")


def xdg_config_home() -> Path:
    return _xdg_path("XDG_CONFIG_HOME", ".config")


def xdg_data_home() -> Path:
    return _xdg_path("XDG_DATA_HOME", ".local/share")


def cache_dir() -> Path:
    return xdg_cache_home() / "updatedeck"


def state_dir() -> Path:
    return xdg_state_home() / "updatedeck"


def config_dir() -> Path:
    return xdg_config_home() / "updatedeck"


def atomic_write_json(path: Path, data: object, mode: int = 0o600) -> None:
    """Write JSON atomically with user-only permissions."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, sort_keys=True, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_json_file(path: Path, max_bytes: int = 64 * 1024 * 1024) -> object | None:
    """Read JSON, returning None for missing, oversized, or malformed files."""

    try:
        path = Path(path)
        if path.stat().st_size > max_bytes:
            return None
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def age_seconds(iso_timestamp: str | None, *, now: datetime | None = None) -> int | None:
    parsed = parse_iso(iso_timestamp)
    if parsed is None:
        return None
    reference = now or utc_now()
    return max(0, int((reference - parsed).total_seconds()))


def human_age(seconds: int | None) -> str:
    if seconds is None:
        return "unknown"
    if seconds < 60:
        return "just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = hours // 24
    return f"{days} day{'s' if days != 1 else ''} ago"


def newest_mtime(paths: list[Path], *, max_entries: int = 400) -> float | None:
    """Best-effort newest mtime under *paths*, bounded for safety."""

    newest: float | None = None
    seen = 0
    for root in paths:
        try:
            if root.is_file():
                newest = max(newest or 0.0, root.stat().st_mtime)
                continue
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                depth = len(Path(dirpath).relative_to(root).parts)
                if depth >= 3:
                    dirnames[:] = []
                for filename in filenames:
                    seen += 1
                    if seen > max_entries:
                        return newest
                    try:
                        mtime = (Path(dirpath) / filename).stat().st_mtime
                    except OSError:
                        continue
                    newest = max(newest or 0.0, mtime)
        except OSError:
            continue
    return newest