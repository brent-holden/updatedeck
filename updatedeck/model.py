"""Normalized update records, source results, identity, and deterministic merging."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from . import SCHEMA_VERSION
from .util import age_seconds, iso_now

SOURCE_ORDER = {"dnf": 0, "flatpak": 1, "appimage": 2}
SOURCE_LABELS = {"dnf": "RPM", "flatpak": "Flatpak", "appimage": "AppImage"}

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_ERROR = "error"
STATUS_UNAVAILABLE = "unavailable"


@dataclass
class Update:
    source: str
    package: str
    name: str
    installed_version: str | None = None
    candidate_version: str | None = None
    arch: str | None = None
    branch: str | None = None
    installation: str | None = None
    remote: str | None = None
    app_id: str | None = None
    summary: str | None = None
    repository: str | None = None

    def identity(self) -> str:
        """Stable identity: source + installation/remote + package + arch/branch."""

        if self.source == "dnf":
            parts = ["dnf", self.package, self.arch or ""]
        elif self.source == "flatpak":
            parts = [
                "flatpak",
                self.installation or "",
                self.remote or "",
                self.app_id or self.package,
                self.arch or "",
                self.branch or "",
            ]
        else:
            parts = [
                self.source,
                self.installation or "",
                self.remote or "",
                self.app_id or self.package,
                self.arch or "",
                self.branch or "",
            ]
        return ":".join(parts)

    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)

    def context_label(self) -> str:
        bits = [self.source_label()]
        if self.installation:
            bits.append(self.installation)
        if self.remote:
            bits.append(self.remote)
        return " · ".join(bits)

    def version_label(self) -> str:
        installed = self.installed_version or "unknown"
        candidate = self.candidate_version or "unknown"
        return f"{installed} → {candidate}"

    def to_dict(self) -> dict:
        return {
            "identity": self.identity(),
            "source": self.source,
            "installation": self.installation,
            "remote": self.remote,
            "package": self.package,
            "app_id": self.app_id,
            "name": self.name,
            "summary": self.summary,
            "installed_version": self.installed_version,
            "candidate_version": self.candidate_version,
            "arch": self.arch,
            "branch": self.branch,
            "repository": self.repository,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Update":
        if not isinstance(data, dict):
            raise ValueError("update record is not an object")
        source = data.get("source")
        package = data.get("package")
        name = data.get("name") or package
        if not isinstance(source, str) or not isinstance(package, str) or not isinstance(name, str):
            raise ValueError("update record is missing source/package/name")

        def optional_string(key: str) -> str | None:
            value = data.get(key)
            return value if isinstance(value, str) and value else None

        return cls(
            source=source,
            package=package,
            name=name,
            installed_version=optional_string("installed_version"),
            candidate_version=optional_string("candidate_version"),
            arch=optional_string("arch"),
            branch=optional_string("branch"),
            installation=optional_string("installation"),
            remote=optional_string("remote"),
            app_id=optional_string("app_id"),
            summary=optional_string("summary"),
            repository=optional_string("repository"),
        )


@dataclass
class SourceResult:
    source: str
    status: str
    checked_at: str
    error: str | None = None
    updates: list[Update] = field(default_factory=list)
    cache_age_seconds: int | None = None
    cache_path: str | None = None
    details: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "checked_at": self.checked_at,
            "status": self.status,
            "error": self.error,
            "cache_age_seconds": self.cache_age_seconds,
            "cache_path": self.cache_path,
            "details": self.details,
            "updates": [update.to_dict() for update in self.updates],
        }

    @classmethod
    def from_dict(cls, source: str, data: dict) -> "SourceResult":
        if not isinstance(data, dict):
            raise ValueError("source result is not an object")
        status = data.get("status")
        checked_at = data.get("checked_at")
        if not isinstance(status, str) or not isinstance(checked_at, str):
            raise ValueError("source result is missing status/checked_at")
        raw_updates = data.get("updates", [])
        if not isinstance(raw_updates, list):
            raise ValueError("source updates is not a list")
        updates = [Update.from_dict(item) for item in raw_updates]
        error = data.get("error")
        details = data.get("details", [])
        if not isinstance(details, list):
            details = []
        cache_age = data.get("cache_age_seconds")
        return cls(
            source=source,
            status=status,
            checked_at=checked_at,
            error=error if isinstance(error, str) else None,
            updates=updates,
            cache_age_seconds=cache_age if isinstance(cache_age, int) else None,
            cache_path=data.get("cache_path") if isinstance(data.get("cache_path"), str) else None,
            details=[item for item in details if isinstance(item, dict)],
        )


def sort_key(update: Update) -> tuple:
    return (
        SOURCE_ORDER.get(update.source, 99),
        (update.name or update.package).casefold(),
        update.package,
        update.installation or "",
        update.remote or "",
        update.arch or "",
        update.branch or "",
        update.candidate_version or "",
        update.identity(),
    )


def merge_updates(updates: Iterable[Update]) -> list[Update]:
    """Dedupe exact identities while preserving cross-source/installation duplicates."""

    best: dict[str, Update] = {}
    for update in updates:
        key = update.identity()
        current = best.get(key)
        if current is None:
            best[key] = update
            continue
        candidate_key = (
            update.candidate_version is not None,
            update.installed_version is not None,
            update.candidate_version or "",
            update.installed_version or "",
            update.summary or "",
            update.name,
        )
        current_key = (
            current.candidate_version is not None,
            current.installed_version is not None,
            current.candidate_version or "",
            current.installed_version or "",
            current.summary or "",
            current.name,
        )
        if candidate_key > current_key:
            best[key] = update
    return sorted(best.values(), key=sort_key)


def build_check_payload(results: list[SourceResult]) -> dict:
    sources: dict[str, dict] = {}
    all_updates: list[Update] = []
    for result in results:
        sources[result.source] = result.to_dict()
        all_updates.extend(result.updates)
    merged = merge_updates(all_updates)
    by_source: dict[str, int] = {}
    for update in merged:
        by_source[update.source] = by_source.get(update.source, 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": iso_now(),
        "sources": sources,
        "updates": [update.to_dict() for update in merged],
        "summary": {"total": len(merged), "by_source": by_source},
    }


def updates_from_payload(payload: dict) -> list[Update]:
    raw = payload.get("updates", [])
    if not isinstance(raw, list):
        return []
    updates: list[Update] = []
    for item in raw:
        try:
            updates.append(Update.from_dict(item))
        except ValueError:
            continue
    return updates


def source_results_from_payload(payload: dict) -> list[SourceResult]:
    raw = payload.get("sources", {})
    if not isinstance(raw, dict):
        return []
    results = []
    for source in ("dnf", "flatpak", "appimage"):
        if source in raw:
            try:
                results.append(SourceResult.from_dict(source, raw[source]))
            except ValueError:
                continue
    return results


def cache_is_stale(payload: dict, max_age_seconds: int = 24 * 3600) -> bool:
    age = age_seconds(payload.get("generated_at"))
    return age is None or age > max_age_seconds