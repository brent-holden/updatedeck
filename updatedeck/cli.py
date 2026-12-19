"""Command-line interface for UpdateDeck's read-only workflow."""

from __future__ import annotations

import argparse
import json
import sys

from . import APP_NAME, SCHEMA_VERSION, __version__
from .appstream import discover_catalogs, load_or_build_index, notes_for_component
from .cache import load_check, save_check
from .model import (
    STATUS_ERROR,
    STATUS_OK,
    STATUS_PARTIAL,
    SOURCE_LABELS,
    SourceResult,
    Update,
    build_check_payload,
    updates_from_payload,
)
from .sources import appimage, dnf, flatpak
from .util import human_age, iso_now

SOURCE_CHOICES = ("all", "dnf", "flatpak", "appimage")


def run_checks(source: str = "all") -> list[SourceResult]:
    selected = ("dnf", "flatpak", "appimage") if source == "all" else (source,)
    results: list[SourceResult] = []
    for name in selected:
        try:
            if name == "dnf":
                result = dnf.check_dnf()
            elif name == "flatpak":
                result = flatpak.check_flatpak()
            else:
                result = appimage.check_appimage()
        except Exception as exc:  # a broken adapter must not hide other sources
            result = SourceResult(
                source=name,
                status=STATUS_ERROR,
                checked_at=iso_now(),
                error=f"{type(exc).__name__}: {exc}",
            )
        results.append(result)
    return results


def perform_check(source: str = "all", *, write_cache: bool = True) -> dict:
    payload = build_check_payload(run_checks(source))
    if write_cache:
        try:
            save_check(payload)
        except OSError as exc:
            payload["cache_error"] = f"could not write cache: {exc}"
    return payload


def _print_source_text(result: SourceResult) -> None:
    label = SOURCE_LABELS.get(result.source, result.source)
    if result.status == STATUS_UNAVAILABLE:
        print(f"{label}: unavailable ({result.error})")
        return
    if result.status == STATUS_ERROR:
        print(f"{label}: error ({result.error})")
        return
    count = len(result.updates)
    suffix = ""
    if result.cache_age_seconds is not None:
        suffix = f"; metadata cache {human_age(result.cache_age_seconds)}"
    print(f"{label}: {count} update{'s' if count != 1 else ''}{suffix}")
    for update in result.updates:
        context = update.context_label()
        print(f"  {update.name} [{context}] {update.version_label()}")
        if update.summary:
            print(f"      {update.summary}")


def cmd_check(args: argparse.Namespace) -> int:
    payload = perform_check(args.source, write_cache=not args.no_cache)
    notification = None
    if args.notify:
        from .notifications import send_new_update_notifications

        notification = send_new_update_notifications(payload)
        payload["notification"] = notification
        if args.json and notification.get("status") == STATUS_ERROR:
            print(notification.get("error", "notification failed"), file=sys.stderr)

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        for result in payload["sources"].values():
            source_result = SourceResult.from_dict(result["source"], result)
            _print_source_text(source_result)
            if result.get("error") and result["status"] in (STATUS_ERROR, STATUS_PARTIAL):
                print(f"  diagnostic: {result['error']}", file=sys.stderr)
        if payload["summary"]["total"] == 0:
            print("No updates available.")
        if notification is not None and notification.get("status") == STATUS_ERROR:
            print(notification.get("error", "notification failed"), file=sys.stderr)
        if payload.get("cache_error"):
            print(payload["cache_error"], file=sys.stderr)

    completed = any(
        result["status"] in (STATUS_OK, STATUS_PARTIAL)
        for result in payload["sources"].values()
    )
    return 0 if completed else 1


def _find_cached_update(query: str) -> Update | None:
    cached = load_check()
    if not cached.ok:
        return None
    updates = updates_from_payload(cached.payload)
    for update in updates:
        if query in (update.package, update.app_id):
            return update
    folded = query.casefold()
    for update in updates:
        if update.name.casefold() == folded:
            return update
    return None


def _component_for_query(index, query: str, update: Update | None):
    if update is not None:
        if update.source == "dnf":
            candidates = index.find_rpm(update.package)
            if update.candidate_version:
                for candidate in candidates:
                    if any(
                        release.version == update.candidate_version
                        for release in candidate.releases
                    ):
                        return "rpm", candidate
            if candidates:
                return "rpm", candidates[0]
        elif update.source == "flatpak":
            component = index.find_flatpak(update.app_id or update.package, remote=update.remote)
            if component is not None:
                return "flatpak", component
        elif update.app_id:
            component = index.find_flatpak(update.app_id)
            if component is not None:
                return "flatpak", component
    matches = index.find_any(query)
    if matches:
        return matches[0]
    return None, None


def cmd_notes(args: argparse.Namespace) -> int:
    query = args.app_or_package
    try:
        index = load_or_build_index()
    except Exception as exc:
        print(f"could not read AppStream metadata: {exc}", file=sys.stderr)
        return 1
    update = _find_cached_update(query)
    kind, component = _component_for_query(index, query, update)
    if component is None:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "query": query,
            "status": "not_found",
            "match": None,
            "update": update.to_dict() if update else None,
            "component": None,
            "notes": None,
            "index_errors": index.errors,
        }
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
        else:
            print(f"No AppStream metadata found for '{query}'.")
            print("No release notes available.")
        return 0

    notes = notes_for_component(component, update.candidate_version if update else None)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "query": query,
        "status": "ok",
        "match": kind,
        "update": update.to_dict() if update else None,
        "component": {
            "component_id": component.component_id,
            "name": component.name,
            "summary": component.summary,
            "pkgnames": component.pkgnames,
            "origin": component.origin,
            "source_path": component.source_path,
        },
        "notes": notes,
        "index_errors": index.errors,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(f"{component.name}")
        if component.summary:
            print(component.summary)
        print(f"Match: {kind} ({component.component_id})")
        print(f"{notes['label']}:")
        if notes["text"]:
            print(notes["text"])
        else:
            print("No release notes available.")
        if notes.get("url"):
            print(f"More information: {notes['url']}")
    return 0


def cmd_sources(args: argparse.Namespace) -> int:
    from .util import host_exec_enabled, which

    def tool_path(name: str) -> str | None:
        if host_exec_enabled():
            if which("flatpak-spawn") is None:
                return None
            return f"flatpak-spawn --host {name}"
        return which(name)

    catalogs = discover_catalogs()
    data = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": iso_now(),
        "sources": {
            "dnf": {
                "tool": "dnf5",
                "path": tool_path("dnf5"),
                "cache": dnf.dnf_cache_info()[1],
                "cache_age_seconds": dnf.dnf_cache_info()[0],
            },
            "flatpak": {
                "tool": "flatpak",
                "path": tool_path("flatpak"),
                "system_installation": str(flatpak.system_flatpak_dir()),
                "user_installation": str(flatpak.user_flatpak_dir()),
            },
            "appimage": {
                "tool": "Gear Lever (flatpak)",
                "path": tool_path("flatpak"),
                "app_id": appimage.GEAR_LEVER_ID,
            },
        },
        "appstream": {
            "catalogs": [
                {
                    "path": str(catalog.path),
                    "origin": catalog.origin,
                    "installation": catalog.installation,
                }
                for catalog in catalogs
            ],
        },
    }
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))
        return 0
    for name, info in data["sources"].items():
        label = SOURCE_LABELS.get(name, name)
        path = info.get("path") or "not found"
        print(f"{label}: {info['tool']} ({path})")
        if name == "dnf":
            age = info.get("cache_age_seconds")
            print(f"  metadata cache: {info.get('cache') or 'unknown'} ({human_age(age)})")
        if name == "flatpak":
            print(f"  system: {info['system_installation']}")
            print(f"  user:   {info['user_installation']}")
    print(f"AppStream catalogs: {len(catalogs)}")
    for catalog in catalogs:
        origin = f" [{catalog.installation}/{catalog.origin}]" if catalog.origin else ""
        print(f"  {catalog.path}{origin}")
    return 0


def cmd_install_timer(args: argparse.Namespace) -> int:
    from .timer import install_timer, uninstall_timer

    if args.uninstall:
        result = uninstall_timer()
    else:
        result = install_timer(args.interval)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        if result["status"] == "ok":
            if args.uninstall:
                print("UpdateDeck timer removed.")
            else:
                print(f"UpdateDeck timer installed ({result['interval']}).")
                print(f"Units: {result['unit_dir']}")
                print(f"Command: {result['exec_start']} check --notify")
        else:
            print(result.get("error") or "timer operation failed", file=sys.stderr)
    return 0 if result["status"] == "ok" else 1


def cmd_gui(_args: argparse.Namespace | None = None) -> int:
    try:
        from .ui.application import run_gui

        return run_gui()
    except Exception as exc:
        print(f"could not start the UpdateDeck GUI: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="updatedeck",
        description=(
            "Read-only update inbox for Fedora. Never refreshes repository "
            "metadata and never installs updates."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    check = subparsers.add_parser("check", help="check for updates using local caches only")
    check.add_argument("--json", action="store_true", help="emit the stable JSON result")
    check.add_argument("--source", choices=SOURCE_CHOICES, default="all")
    check.add_argument(
        "--no-cache",
        action="store_true",
        help="do not write the normalized JSON cache",
    )
    check.add_argument(
        "--notify",
        action="store_true",
        help="send a desktop notification for newly seen updates",
    )
    check.set_defaults(func=cmd_check)

    notes = subparsers.add_parser("notes", help="show AppStream release notes")
    notes.add_argument("app_or_package", metavar="APP_OR_PACKAGE")
    notes.add_argument("--json", action="store_true", help="emit JSON")
    notes.set_defaults(func=cmd_notes)

    sources = subparsers.add_parser("sources", help="show source tools and catalog locations")
    sources.add_argument("--json", action="store_true", help="emit JSON")
    sources.set_defaults(func=cmd_sources)

    timer = subparsers.add_parser(
        "install-timer", help="install the optional user-level systemd timer"
    )
    timer.add_argument("--interval", choices=("hourly", "daily", "weekly"), default="daily")
    timer.add_argument("--uninstall", action="store_true", help="remove the user timer")
    timer.add_argument("--json", action="store_true", help="emit JSON")
    timer.set_defaults(func=cmd_install_timer)

    gui = subparsers.add_parser("gui", help="open the GTK update inbox")
    gui.set_defaults(func=cmd_gui)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        return cmd_gui()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())