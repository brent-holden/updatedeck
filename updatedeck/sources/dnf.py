"""Cache-only dnf5 adapter.

The binding review established that ``dnf5 check-update --json`` exits 0 even
when upgrades exist, so the ``upgrades`` array is the source of truth. Exit
100 is only meaningful for the legacy plain-text mode. No code path here can
refresh repository metadata or start a transaction.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..model import STATUS_ERROR, STATUS_OK, STATUS_UNAVAILABLE, SourceResult, Update
from ..util import (
    c_environment,
    host_command_available,
    human_age,
    iso_now,
    newest_mtime,
    run_command,
    xdg_cache_home,
)

DNF_CHECK_ARGV = ["dnf5", "--cacheonly", "check-update", "--json"]
RPM_QA_ARGV = [
    "rpm",
    "-qa",
    "--qf",
    "%{NAME}\\t%{EPOCH}\\t%{VERSION}\\t%{RELEASE}\\t%{ARCH}\\n",
]


class DnfParseError(ValueError):
    pass


def parse_dnf_json(stdout: str) -> list[dict]:
    """Parse the ``upgrades`` array from ``dnf5 check-update --json``."""

    try:
        data = json.loads(stdout)
    except ValueError as exc:
        raise DnfParseError(f"invalid dnf5 JSON: {exc}") from exc
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        entries = data.get("upgrades", [])
        if entries is None:
            entries = []
    else:
        raise DnfParseError("dnf5 JSON is neither an object nor an array")
    if not isinstance(entries, list):
        raise DnfParseError("dnf5 JSON 'upgrades' is not an array")

    parsed: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            continue
        parsed.append(
            {
                "name": name,
                "arch": entry.get("arch") if isinstance(entry.get("arch"), str) else None,
                "evr": entry.get("evr") if isinstance(entry.get("evr"), str) else None,
                "repository": entry.get("repository")
                if isinstance(entry.get("repository"), str)
                else None,
            }
        )
    return parsed


def parse_dnf_plain(stdout: str, returncode: int) -> list[dict]:
    """Parse legacy ``dnf5 check-update`` text, where 100 means updates exist."""

    if returncode == 0:
        return []
    if returncode != 100:
        raise DnfParseError(f"dnf5 check-update exited {returncode}")
    parsed: list[dict] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.endswith(":"):
            continue
        lowered = line.casefold()
        if lowered.startswith(
            (
                "last metadata",
                "updating ",
                "updated ",
                "repositories",
                "security:",
                "package",
                "name ",
            )
        ):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name_arch, evr = parts[0], parts[1]
        repository = parts[2] if len(parts) >= 3 else None
        if "." not in name_arch:
            continue
        name, arch = name_arch.rsplit(".", 1)
        if not name or not arch:
            continue
        parsed.append({"name": name, "arch": arch, "evr": evr, "repository": repository})
    return parsed


def _format_installed_evr(epoch: str, version: str, release: str) -> str:
    if epoch and epoch not in {"(none)", "0"}:
        return f"{epoch}:{version}-{release}"
    return f"{version}-{release}"


def parse_rpm_qa(stdout: str) -> dict[tuple[str, str], list[str]]:
    """Map (name, arch) to installed EVR strings from the rpm -qa query."""

    installed: dict[tuple[str, str], list[str]] = {}
    for line in stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 5:
            continue
        name, epoch, version, release, arch = (part.strip() for part in parts)
        if not name or not version or not release or not arch:
            continue
        evr = _format_installed_evr(epoch, version, release)
        installed.setdefault((name, arch), []).append(evr)
    for values in installed.values():
        values.sort()
    return installed


def join_installed(
    installed: dict[tuple[str, str], list[str]], name: str, arch: str | None
) -> str | None:
    if arch:
        values = installed.get((name, arch))
        return values[-1] if values else None
    # Without an arch in the update record, only join an unambiguous package.
    matches = [values[-1] for (pkg, _arch), values in installed.items() if pkg == name and values]
    if len(matches) == 1:
        return matches[0]
    return None


def dnf_cache_locations() -> list[Path]:
    override = os.environ.get("UPDATEDECK_DNF_CACHE_DIRS")
    if override is not None:
        return [Path(item) for item in override.split(os.pathsep) if item]
    return [
        Path("/var/cache/libdnf5"),
        xdg_cache_home() / "libdnf5",
        Path.home() / ".cache" / "libdnf5",
    ]


def dnf_cache_info() -> tuple[int | None, str | None]:
    locations = dnf_cache_locations()
    existing = [path for path in locations if path.exists()]
    if not existing:
        return None, None
    mtime = newest_mtime(existing)
    if mtime is None:
        return None, str(existing[0])
    import time

    return max(0, int(time.time() - mtime)), str(existing[0])


def check_dnf(*, env: dict[str, str] | None = None) -> SourceResult:
    checked_at = iso_now()
    if not host_command_available("dnf5", env=env):
        return SourceResult(
            source="dnf",
            status=STATUS_UNAVAILABLE,
            checked_at=checked_at,
            error="dnf5 was not found on PATH",
        )

    run_env = env or c_environment()
    result = run_command(DNF_CHECK_ARGV, env=run_env)
    cache_age, cache_path = dnf_cache_info()

    if result.error is not None:
        return SourceResult(
            source="dnf",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error=f"could not run dnf5: {result.error}",
            cache_age_seconds=cache_age,
            cache_path=cache_path,
        )
    if result.timed_out:
        return SourceResult(
            source="dnf",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error="dnf5 check-update timed out",
            cache_age_seconds=cache_age,
            cache_path=cache_path,
        )
    if result.truncated:
        return SourceResult(
            source="dnf",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error="dnf5 check-update output exceeded the safety limit",
            cache_age_seconds=cache_age,
            cache_path=cache_path,
        )
    if result.returncode == 100:
        # JSON mode must exit 0; 100 is only accepted for the plain parser.
        return SourceResult(
            source="dnf",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error=(
                "dnf5 --json unexpectedly exited 100; refusing to guess whether "
                f"updates exist: {result.stderr.strip() or result.stdout.strip()}"
            ),
            cache_age_seconds=cache_age,
            cache_path=cache_path,
        )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "no diagnostic output"
        return SourceResult(
            source="dnf",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error=f"dnf5 check-update exited {result.returncode}: {detail}",
            cache_age_seconds=cache_age,
            cache_path=cache_path,
        )

    try:
        entries = parse_dnf_json(result.stdout)
    except DnfParseError as exc:
        return SourceResult(
            source="dnf",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error=str(exc),
            cache_age_seconds=cache_age,
            cache_path=cache_path,
        )

    installed: dict[tuple[str, str], list[str]] = {}
    rpm_warning: str | None = None
    rpm_result = run_command(RPM_QA_ARGV, env=run_env)
    if rpm_result.ok:
        installed = parse_rpm_qa(rpm_result.stdout)
    else:
        detail = rpm_result.stderr.strip() or rpm_result.error or "unavailable"
        rpm_warning = f"installed RPM versions unavailable: {detail}"

    updates: list[Update] = []
    for entry in entries:
        name = entry["name"]
        arch = entry.get("arch")
        updates.append(
            Update(
                source="dnf",
                package=name,
                name=name,
                arch=arch,
                installed_version=join_installed(installed, name, arch),
                candidate_version=entry.get("evr"),
                repository=entry.get("repository"),
            )
        )

    details = []
    if rpm_warning:
        details.append({"kind": "warning", "message": rpm_warning})
    if cache_age is not None:
        details.append(
            {
                "kind": "cache",
                "message": f"dnf metadata cache is {human_age(cache_age)}",
                "age_seconds": cache_age,
                "path": cache_path,
            }
        )
    return SourceResult(
        source="dnf",
        status=STATUS_OK,
        checked_at=checked_at,
        updates=updates,
        cache_age_seconds=cache_age,
        cache_path=cache_path,
        details=details,
    )