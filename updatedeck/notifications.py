"""Testable desktop notifications with XDG-state dedupe."""

from __future__ import annotations

from pathlib import Path

from . import APP_ID, APP_NAME, SCHEMA_VERSION
from .model import Update, updates_from_payload
from .util import (
    atomic_write_json,
    c_environment,
    host_command_available,
    host_exec_enabled,
    iso_now,
    read_json_file,
    run_command,
    state_dir,
    which,
)

MAX_STATE_ENTRIES = 1000


def notification_state_path() -> Path:
    return state_dir() / "notified.json"


def notification_key(update: Update) -> str:
    return f"{update.identity()}:{update.candidate_version or ''}"


def _load_state(path: Path) -> dict[str, dict]:
    data = read_json_file(path)
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return {}
    notified = data.get("notified")
    if not isinstance(notified, dict):
        return {}
    return {key: value for key, value in notified.items() if isinstance(key, str) and isinstance(value, dict)}


def _save_state(path: Path, notified: dict[str, dict]) -> None:
    if len(notified) > MAX_STATE_ENTRIES:
        keep = list(notified.items())[-MAX_STATE_ENTRIES:]
        notified = dict(keep)
    atomic_write_json(
        path,
        {"schema_version": SCHEMA_VERSION, "notified": notified},
    )


def send_new_update_notifications(
    payload: dict,
    *,
    state_path: Path | None = None,
    runner=run_command,
    which_fn=which,
) -> dict:
    """Notify once per source+identity+candidate version.

    Returns a small result dict; failure to notify never fails the check.
    """

    path = state_path or notification_state_path()
    updates = updates_from_payload(payload)
    notified = _load_state(path)
    new_updates = [update for update in updates if notification_key(update) not in notified]
    if not new_updates:
        return {"status": "ok", "sent": False, "reason": "no new updates", "new": 0}

    if not host_command_available("notify-send", which_fn=which_fn):
        missing = "flatpak-spawn" if host_exec_enabled() else "notify-send"
        return {
            "status": "error",
            "sent": False,
            "error": f"{missing} was not found on PATH",
            "new": len(new_updates),
        }

    lines = []
    for update in new_updates[:5]:
        version = update.candidate_version or "unknown version"
        lines.append(f"{update.name} ({update.source_label()}) {version}")
    if len(new_updates) > 5:
        lines.append(f"and {len(new_updates) - 5} more")
    count = len(new_updates)
    title = f"{count} update{'s' if count != 1 else ''} available"
    argv = [
        "notify-send",
        f"--app-name={APP_NAME}",
        f"--icon={APP_ID}",
        title,
        "\n".join(lines),
    ]
    result = runner(argv, env=c_environment(), timeout=10)
    if not result.ok:
        detail = result.stderr.strip() or result.error or f"exit {result.returncode}"
        return {
            "status": "error",
            "sent": False,
            "error": f"notify-send failed: {detail}",
            "new": count,
        }

    now = iso_now()
    for update in new_updates:
        notified[notification_key(update)] = {
            "notified_at": now,
            "candidate_version": update.candidate_version,
            "name": update.name,
        }
    try:
        _save_state(path, notified)
    except OSError as exc:
        return {
            "status": "error",
            "sent": True,
            "error": f"notification sent but dedupe state could not be saved: {exc}",
            "new": count,
        }
    return {"status": "ok", "sent": True, "new": count, "argv": argv}