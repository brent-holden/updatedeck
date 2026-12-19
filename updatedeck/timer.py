"""Idempotent, user-only systemd timer installation.

This is the only UpdateDeck command that writes outside its cache/state. It
never uses sudo and only touches $XDG_CONFIG_HOME/systemd/user.
"""

from __future__ import annotations

from pathlib import Path

from .util import (
    atomic_write_text,
    c_environment,
    host_command_available,
    host_exec_enabled,
    run_command,
    which,
    xdg_config_home,
)

SERVICE_FILENAME = "updatedeck.service"
TIMER_FILENAME = "updatedeck.timer"
INTERVALS = ("hourly", "daily", "weekly")


def service_unit(exec_start: str = "/usr/bin/env updatedeck") -> str:
    return f"""[Unit]
Description=UpdateDeck read-only update check
Documentation=https://github.com/bholden/updatedeck

[Service]
Type=oneshot
ExecStart={exec_start} check --notify
"""


def timer_unit(interval: str = "daily") -> str:
    if interval not in INTERVALS:
        raise ValueError(f"unsupported timer interval: {interval}")
    return f"""[Unit]
Description=Check for updates with UpdateDeck
Documentation=https://github.com/bholden/updatedeck

[Timer]
OnCalendar={interval}
Persistent=true
RandomizedDelaySec=15m

[Install]
WantedBy=timers.target
"""


def user_unit_dir(config_home: Path | None = None) -> Path:
    return (config_home or xdg_config_home()) / "systemd" / "user"


def install_timer(
    interval: str = "daily",
    *,
    config_home: Path | None = None,
    runner=run_command,
    which_fn=which,
) -> dict:
    if interval not in INTERVALS:
        return {"status": "error", "error": f"unsupported interval: {interval}"}
    unit_dir = user_unit_dir(config_home)
    exec_start = which_fn("updatedeck") or str(Path.home() / ".local" / "bin" / "updatedeck")
    service_path = unit_dir / SERVICE_FILENAME
    timer_path = unit_dir / TIMER_FILENAME
    try:
        atomic_write_text(service_path, service_unit(exec_start))
        atomic_write_text(timer_path, timer_unit(interval))
    except OSError as exc:
        return {"status": "error", "error": f"could not write user units: {exc}"}

    if not host_command_available("systemctl", which_fn=which_fn):
        missing = "flatpak-spawn" if host_exec_enabled() else "systemctl"
        return {
            "status": "error",
            "error": f"{missing} was not found; unit files were written but not enabled",
            "unit_dir": str(unit_dir),
            "exec_start": exec_start,
        }

    env = c_environment()
    daemon_reload = runner(["systemctl", "--user", "daemon-reload"], env=env)
    if not daemon_reload.ok:
        detail = daemon_reload.stderr.strip() or daemon_reload.error or "unknown error"
        return {
            "status": "error",
            "error": f"systemctl --user daemon-reload failed: {detail}",
            "unit_dir": str(unit_dir),
            "exec_start": exec_start,
        }
    enable = runner(["systemctl", "--user", "enable", "--now", TIMER_FILENAME], env=env)
    if not enable.ok:
        detail = enable.stderr.strip() or enable.error or "unknown error"
        return {
            "status": "error",
            "error": f"systemctl --user enable --now failed: {detail}",
            "unit_dir": str(unit_dir),
            "exec_start": exec_start,
        }
    return {
        "status": "ok",
        "unit_dir": str(unit_dir),
        "exec_start": exec_start,
        "interval": interval,
        "service": str(service_path),
        "timer": str(timer_path),
    }


def uninstall_timer(
    *,
    config_home: Path | None = None,
    runner=run_command,
    which_fn=which,
) -> dict:
    unit_dir = user_unit_dir(config_home)
    errors = []
    if host_command_available("systemctl", which_fn=which_fn):
        env = c_environment()
        result = runner(
            ["systemctl", "--user", "disable", "--now", TIMER_FILENAME], env=env
        )
        if not result.ok and result.returncode != 0:
            detail = result.stderr.strip() or result.error
            if detail:
                errors.append(detail)
    removed = []
    for filename in (SERVICE_FILENAME, TIMER_FILENAME):
        path = unit_dir / filename
        try:
            path.unlink()
            removed.append(str(path))
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(str(exc))
    if host_command_available("systemctl", which_fn=which_fn):
        runner(["systemctl", "--user", "daemon-reload"], env=c_environment())
    return {
        "status": "error" if errors else "ok",
        "error": "; ".join(errors) if errors else None,
        "removed": removed,
    }