"""Per-installation, per-remote, cache-only Flatpak adapter.

``flatpak remote-ls --updates --cached`` can fail for an entire command when a
single remote has no cached summary. We therefore enumerate remotes first and
query each one independently, preserving successful remotes and recording the
failed ones. Runtime refs are excluded with ``--app``.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from ..model import (
    STATUS_ERROR,
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNAVAILABLE,
    SourceResult,
    Update,
)
from ..util import (
    c_environment,
    host_command_available,
    host_exec_enabled,
    iso_now,
    newest_mtime,
    run_command,
    xdg_data_home,
)

REMOTE_LS_COLUMNS = "application,version,arch,branch,name:full,description:full"
LIST_COLUMNS = "application,version,arch,branch,name:full"


def system_flatpak_dir() -> Path:
    override = os.environ.get("UPDATEDECK_FLATPAK_SYSTEM_DIR")
    return Path(override) if override else Path("/var/lib/flatpak")


def user_flatpak_dir() -> Path:
    override = os.environ.get("UPDATEDECK_FLATPAK_USER_DIR")
    if override:
        return Path(override)
    if host_exec_enabled():
        # Flatpak redirects XDG_DATA_HOME into ~/.var/app/<id>/data. The host
        # user installation is $HOME/.local/share/flatpak (--filesystem=host
        # keeps the real host $HOME visible).
        return Path.home() / ".local" / "share" / "flatpak"
    return xdg_data_home() / "flatpak"


def installation_dir(installation: str) -> Path:
    return system_flatpak_dir() if installation == "system" else user_flatpak_dir()


def remotes_argv(installation: str) -> list[str]:
    return ["flatpak", f"--{installation}", "remotes", "--columns=name"]


def remote_ls_argv(installation: str, remote: str) -> list[str]:
    return [
        "flatpak",
        f"--{installation}",
        "remote-ls",
        "--updates",
        "--cached",
        "--app",
        f"--columns={REMOTE_LS_COLUMNS}",
        "--",
        remote,
    ]


def list_argv(installation: str) -> list[str]:
    return ["flatpak", f"--{installation}", "list", "--app", f"--columns={LIST_COLUMNS}"]


def parse_remotes(stdout: str) -> list[str]:
    remotes = []
    for line in stdout.splitlines():
        name = line.strip()
        if name and name not in remotes:
            remotes.append(name)
    return remotes


def _split_columns(line: str, count: int) -> list[str]:
    # Keep the final column intact even if a name/description contains tabs.
    parts = line.rstrip("\n").split("\t", count - 1)
    if len(parts) < count:
        parts.extend([""] * (count - len(parts)))
    return [part.strip() for part in parts[:count]]


def parse_remote_ls(stdout: str) -> list[dict]:
    entries: list[dict] = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        application, version, arch, branch, name, description = _split_columns(line, 6)
        if not application:
            continue
        entries.append(
            {
                "application": application,
                "version": version or None,
                "arch": arch or None,
                "branch": branch or None,
                "name": name or application,
                "description": description or None,
            }
        )
    return entries


def parse_flatpak_list(stdout: str) -> dict[tuple[str, str | None, str | None], list[str | None]]:
    installed: dict[tuple[str, str | None, str | None], list[str | None]] = {}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        application, version, arch, branch, _name = _split_columns(line, 5)
        if not application:
            continue
        installed.setdefault((application, arch or None, branch or None), []).append(version or None)
    return installed


def join_flatpak_installed(
    installed: dict[tuple[str, str | None, str | None], list[str | None]],
    application: str,
    arch: str | None,
    branch: str | None,
) -> str | None:
    values = installed.get((application, arch, branch))
    if values:
        known = sorted(value for value in values if value)
        if known:
            return known[-1]
        return None
    if arch and branch:
        # The update has a full identity; do not borrow another arch/branch.
        return None
    # Only an incomplete update record may use an unambiguous app-level join.
    matches = [
        value
        for (app, _arch, _branch), versions in installed.items()
        if app == application
        for value in versions
    ]
    unique = sorted({value for value in matches if value})
    if len(unique) == 1:
        return unique[0]
    return None


def remote_cache_info(installation: str, remote: str) -> tuple[int | None, str | None]:
    base = installation_dir(installation) / "appstream" / remote
    actives = sorted(base.glob("*/active"))
    if not actives:
        return None, None
    targets = []
    for active in actives:
        try:
            targets.append(active.resolve(strict=True))
        except OSError:
            continue
    if not targets:
        return None, None
    mtime = newest_mtime(targets)
    if mtime is None:
        return None, str(targets[0])
    return max(0, int(time.time() - mtime)), str(targets[0])


def check_flatpak(*, env: dict[str, str] | None = None) -> SourceResult:
    checked_at = iso_now()
    if not host_command_available("flatpak", env=env):
        return SourceResult(
            source="flatpak",
            status=STATUS_UNAVAILABLE,
            checked_at=checked_at,
            error="flatpak was not found on PATH",
        )

    run_env = env or c_environment()
    details: list[dict] = []
    errors: list[str] = []
    had_any_success = False
    had_remote_success = False
    had_remotes = False
    updates: list[Update] = []
    cache_ages: list[int] = []
    cache_paths: list[str] = []

    for installation in ("system", "user"):
        remotes_result = run_command(remotes_argv(installation), env=run_env)
        if not remotes_result.ok or remotes_result.truncated:
            detail = (
                remotes_result.stderr.strip()
                or remotes_result.error
                or f"exit {remotes_result.returncode}"
            )
            if remotes_result.truncated:
                detail = "output exceeded the safety limit"
            message = f"{installation}: could not list remotes: {detail}"
            errors.append(message)
            details.append(
                {
                    "installation": installation,
                    "remote": None,
                    "status": STATUS_ERROR,
                    "error": message,
                }
            )
            continue
        had_any_success = True
        remotes = parse_remotes(remotes_result.stdout)
        if remotes:
            had_remotes = True

        installed: dict[tuple[str, str | None, str | None], list[str | None]] = {}
        list_result = run_command(list_argv(installation), env=run_env)
        if list_result.ok and not list_result.truncated:
            installed = parse_flatpak_list(list_result.stdout)
        else:
            detail = list_result.stderr.strip() or list_result.error or "unavailable"
            if list_result.truncated:
                detail = "output exceeded the safety limit"
            details.append(
                {
                    "kind": "warning",
                    "installation": installation,
                    "message": f"installed Flatpak versions unavailable: {detail}",
                }
            )

        for remote in remotes:
            result = run_command(remote_ls_argv(installation, remote), env=run_env)
            age, path = remote_cache_info(installation, remote)
            if age is not None:
                cache_ages.append(age)
            if path is not None:
                cache_paths.append(path)
            if not result.ok or result.truncated:
                detail = result.stderr.strip() or result.error or f"exit {result.returncode}"
                if result.truncated:
                    detail = "output exceeded the safety limit"
                message = f"{installation}/{remote}: {detail}"
                errors.append(message)
                details.append(
                    {
                        "installation": installation,
                        "remote": remote,
                        "status": STATUS_ERROR,
                        "error": message,
                        "cache_age_seconds": age,
                        "cache_path": path,
                    }
                )
                continue
            had_any_success = True
            had_remote_success = True
            entries = parse_remote_ls(result.stdout)
            for entry in entries:
                application = entry["application"]
                updates.append(
                    Update(
                        source="flatpak",
                        package=application,
                        app_id=application,
                        name=entry["name"],
                        summary=entry["description"],
                        arch=entry["arch"],
                        branch=entry["branch"],
                        installation=installation,
                        remote=remote,
                        installed_version=join_flatpak_installed(
                            installed, application, entry["arch"], entry["branch"]
                        ),
                        candidate_version=entry["version"],
                    )
                )
            details.append(
                {
                    "installation": installation,
                    "remote": remote,
                    "status": STATUS_OK,
                    "error": None,
                    "updates": len(entries),
                    "cache_age_seconds": age,
                    "cache_path": path,
                }
            )

    if not errors:
        status = STATUS_OK
    elif had_remote_success:
        status = STATUS_PARTIAL
    elif had_remotes:
        # Remotes were enumerated but every per-remote query failed.
        status = STATUS_ERROR
    elif had_any_success:
        # One installation failed while another was reachable but had no remotes.
        status = STATUS_PARTIAL
    else:
        status = STATUS_ERROR

    return SourceResult(
        source="flatpak",
        status=status,
        checked_at=checked_at,
        error="; ".join(errors) if errors else None,
        updates=updates,
        cache_age_seconds=max(cache_ages) if cache_ages else None,
        cache_path=cache_paths[0] if cache_paths else None,
        details=details,
    )