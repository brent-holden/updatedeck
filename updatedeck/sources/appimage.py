"""Optional Gear Lever AppImage discovery.

Gear Lever only gained a CLI in 3.0 and is itself a Flatpak
(``it.mijorus.gearlever``). Its ``--list-updates`` performs network checks and
may exit nonzero without Internet, so every failure here is isolated from the
dependable dnf/Flatpak core. Candidate versions may legitimately be null.
"""

from __future__ import annotations

import json
import re

from ..model import STATUS_ERROR, STATUS_OK, STATUS_UNAVAILABLE, SourceResult, Update
from ..util import c_environment, host_command_available, iso_now, run_command

GEAR_LEVER_ID = "it.mijorus.gearlever"
GEAR_LEVER_MIN_VERSION = (3, 0)
GEAR_LEVER_ARGV = ["flatpak", "run", GEAR_LEVER_ID, "--list-updates", "--json"]


def gear_lever_info_argv(installation: str) -> list[str]:
    return ["flatpak", f"--{installation}", "info", GEAR_LEVER_ID]


def parse_version(text: str) -> tuple[int, ...] | None:
    match = re.search(r"^\s*Version\s*:\s*(\S+)", text, re.MULTILINE | re.IGNORECASE)
    if not match:
        return None
    numbers = re.findall(r"\d+", match.group(1))
    if not numbers:
        return None
    return tuple(int(number) for number in numbers[:3])


def detect_gear_lever(*, env: dict[str, str] | None = None) -> tuple[tuple[int, ...] | None, str | None]:
    """Return (version, error). version is None when unavailable."""

    if not host_command_available("flatpak", env=env):
        return None, "flatpak was not found on PATH"
    run_env = env or c_environment()
    saw_install = False
    for installation in ("system", "user"):
        result = run_command(gear_lever_info_argv(installation), env=run_env)
        if result.ok:
            saw_install = True
            version = parse_version(result.stdout)
            if version is None:
                return None, "Gear Lever is installed but its version could not be determined"
            return version, None
        if result.returncode not in (1, 127) and result.error is None:
            # A real flatpak error (not simply "not installed") is diagnostic.
            saw_install = saw_install or False
    if saw_install:
        return None, "Gear Lever is installed but its version could not be determined"
    return None, "Gear Lever (it.mijorus.gearlever) is not installed"


def extract_json(text: str) -> object:
    """Tolerate logging before/after the JSON document on stdout."""

    decoder = json.JSONDecoder()
    try:
        return json.loads(text)
    except ValueError:
        pass
    # Logging is line-oriented, so only try JSON documents that begin at the
    # start of a line. This avoids quadratic scans on hostile output.
    for match in re.finditer(r"^[ \t]*([\[{])", text, re.MULTILINE):
        try:
            value, _end = decoder.raw_decode(text[match.start(1):])
            return value
        except ValueError:
            continue
    raise ValueError("no JSON document found in Gear Lever output")


def _string(entry: dict, *keys: str) -> str | None:
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def parse_gear_lever(stdout: str) -> list[dict]:
    data = extract_json(stdout)
    if not isinstance(data, dict):
        raise ValueError("Gear Lever JSON is not an object")
    if data.get("schema_version") != 1:
        raise ValueError(f"unsupported Gear Lever schema_version: {data.get('schema_version')!r}")
    entries: object = []
    for key in ("updates", "apps", "items", "applications"):
        if isinstance(data.get(key), list):
            entries = data[key]
            break
    if not isinstance(entries, list):
        raise ValueError("Gear Lever JSON has no updates array")

    parsed: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        path = _string(entry, "path", "file", "location")
        app_id = _string(entry, "app_id", "appid", "id", "desktop_id")
        name = _string(entry, "name", "app_name", "title")
        if not name:
            if path:
                name = path.rstrip("/").rsplit("/", 1)[-1]
                if name.endswith(".AppImage"):
                    name = name[: -len(".AppImage")]
            else:
                name = app_id
        if not name:
            continue
        parsed.append(
            {
                "name": name,
                "app_id": app_id,
                "path": path,
                "installed_version": _string(
                    entry, "version", "installed_version", "current_version"
                ),
                "candidate_version": _string(
                    entry, "available_version", "candidate_version", "latest_version", "new_version"
                ),
                "arch": _string(entry, "arch", "architecture"),
                "branch": _string(entry, "branch"),
            }
        )
    return parsed


def check_appimage(*, env: dict[str, str] | None = None) -> SourceResult:
    checked_at = iso_now()
    version, detect_error = detect_gear_lever(env=env)
    if version is None:
        return SourceResult(
            source="appimage",
            status=STATUS_UNAVAILABLE,
            checked_at=checked_at,
            error=detect_error,
        )
    if version < GEAR_LEVER_MIN_VERSION:
        return SourceResult(
            source="appimage",
            status=STATUS_UNAVAILABLE,
            checked_at=checked_at,
            error=(
                f"Gear Lever {'.'.join(map(str, version))} is too old; "
                "AppImage discovery requires Gear Lever 3.0 or newer"
            ),
        )

    run_env = env or c_environment()
    result = run_command(GEAR_LEVER_ARGV, env=run_env)
    if result.error is not None:
        return SourceResult(
            source="appimage",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error=f"could not run Gear Lever: {result.error}",
        )
    if result.timed_out:
        return SourceResult(
            source="appimage",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error="Gear Lever --list-updates timed out",
        )
    if result.truncated:
        return SourceResult(
            source="appimage",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error="Gear Lever output exceeded the safety limit",
        )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "no diagnostic output"
        return SourceResult(
            source="appimage",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error=f"Gear Lever exited {result.returncode}: {detail}",
        )
    try:
        entries = parse_gear_lever(result.stdout)
    except ValueError as exc:
        return SourceResult(
            source="appimage",
            status=STATUS_ERROR,
            checked_at=checked_at,
            error=f"could not parse Gear Lever output: {exc}",
        )

    updates = [
        Update(
            source="appimage",
            package=entry["app_id"] or entry["path"] or entry["name"],
            app_id=entry["app_id"],
            name=entry["name"],
            installed_version=entry["installed_version"],
            candidate_version=entry["candidate_version"],
            arch=entry["arch"],
            branch=entry["branch"],
        )
        for entry in entries
    ]
    return SourceResult(
        source="appimage",
        status=STATUS_OK,
        checked_at=checked_at,
        updates=updates,
        details=[{"kind": "gear_lever_version", "version": ".".join(map(str, version))}],
    )