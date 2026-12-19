"""Safe, bounded AppStream XML/XML.gz indexing and release-note selection.

Catalogs are discovered from the system swcatalog locations and the default
system/user Flatpak appstream directories. Symlink targets and parallel
``.xml``/``.xml.gz`` copies are deduplicated. Parsing is streaming, DTDs and
external entities are rejected, and descriptions are converted to plain text
through an allowlist rather than ever being treated as Pango markup.
"""

from __future__ import annotations

import gzip
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .util import atomic_write_json, cache_dir, read_json_file

APPSTREAM_INDEX_SCHEMA = 1
MAX_COMPRESSED_BYTES = 64 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 128 * 1024 * 1024
MAX_INDEX_CACHE_BYTES = 128 * 1024 * 1024
MAX_DESCRIPTION_CHARS = 64 * 1024
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def current_locale() -> str:
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(variable)
        if value:
            value = value.split(".", 1)[0].split("@", 1)[0]
            if value and value not in {"C", "POSIX"}:
                return value
            return "C"
    return "C"


@dataclass
class CatalogFile:
    path: Path
    origin: str | None = None
    installation: str | None = None

    def key(self) -> tuple[str, str | None, str | None]:
        return (str(self.path), self.origin, self.installation)


@dataclass
class Release:
    version: str | None
    date: str | None = None
    timestamp: int | None = None
    description: str = ""
    url: str | None = None

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "date": self.date,
            "timestamp": self.timestamp,
            "description": self.description,
            "url": self.url,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Release":
        if not isinstance(data, dict):
            raise ValueError("release is not an object")
        timestamp = data.get("timestamp")
        return cls(
            version=data.get("version") if isinstance(data.get("version"), str) else None,
            date=data.get("date") if isinstance(data.get("date"), str) else None,
            timestamp=timestamp if isinstance(timestamp, int) else None,
            description=data.get("description") if isinstance(data.get("description"), str) else "",
            url=data.get("url") if isinstance(data.get("url"), str) else None,
        )


@dataclass
class Component:
    component_id: str
    type: str
    name: str
    summary: str | None = None
    pkgnames: list[str] = field(default_factory=list)
    releases: list[Release] = field(default_factory=list)
    source_path: str = ""
    origin: str | None = None
    installation: str | None = None

    def to_dict(self) -> dict:
        return {
            "component_id": self.component_id,
            "type": self.type,
            "name": self.name,
            "summary": self.summary,
            "pkgnames": self.pkgnames,
            "releases": [release.to_dict() for release in self.releases],
            "source_path": self.source_path,
            "origin": self.origin,
            "installation": self.installation,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Component":
        if not isinstance(data, dict):
            raise ValueError("component is not an object")
        component_id = data.get("component_id")
        name = data.get("name")
        if not isinstance(component_id, str) or not isinstance(name, str):
            raise ValueError("component is missing id/name")
        raw_releases = data.get("releases", [])
        if not isinstance(raw_releases, list):
            raw_releases = []
        pkgnames = data.get("pkgnames", [])
        if not isinstance(pkgnames, list):
            pkgnames = []
        return cls(
            component_id=component_id,
            type=data.get("type") if isinstance(data.get("type"), str) else "",
            name=name,
            summary=data.get("summary") if isinstance(data.get("summary"), str) else None,
            pkgnames=[item for item in pkgnames if isinstance(item, str)],
            releases=[Release.from_dict(item) for item in raw_releases],
            source_path=data.get("source_path") if isinstance(data.get("source_path"), str) else "",
            origin=data.get("origin") if isinstance(data.get("origin"), str) else None,
            installation=data.get("installation")
            if isinstance(data.get("installation"), str)
            else None,
        )


class UnsafeXML(ValueError):
    pass


class _ScanReader:
    """File wrapper that caps decompressed bytes and rejects DTD/entities."""

    def __init__(self, raw, max_bytes: int):
        self.raw = raw
        self.max_bytes = max_bytes
        self.total = 0
        self.tail = b""

    def read(self, size: int = -1) -> bytes:
        data = self.raw.read(size)
        if not data:
            return b""
        self.total += len(data)
        if self.total > self.max_bytes:
            raise UnsafeXML(f"decompressed XML exceeds {self.max_bytes} bytes")
        window = self.tail + data
        lowered = window.lower()
        if b"<!doctype" in lowered or b"<!entity" in lowered:
            raise UnsafeXML("DTD/entity declarations are not allowed in AppStream catalogs")
        self.tail = window[-32:]
        return data

    def close(self) -> None:
        try:
            self.raw.close()
        except OSError:
            pass


def _child(elem, name: str):
    for child in list(elem):
        if local_name(child.tag) == name:
            return child
    return None


def _children(elem, name: str):
    return [child for child in list(elem) if local_name(child.tag) == name]


def _text(elem) -> str:
    if elem is None:
        return ""
    return "".join(elem.itertext()).strip()


def _localized_child(elem, name: str, locale: str):
    first = None
    c_fallback = None
    base_match = None
    exact = None
    base = locale.split("_", 1)[0] if locale else "C"
    for child in list(elem):
        if local_name(child.tag) != name:
            continue
        if first is None:
            first = child
        lang = child.get(XML_LANG) or "C"
        if lang == "C":
            c_fallback = child
        elif lang == locale:
            exact = child
        elif lang == base:
            base_match = child
    for candidate in (exact, base_match, c_fallback, first):
        if candidate is not None:
            return candidate
    return None


def _render_children(elem, out: list[str]) -> None:
    if elem.text:
        out.append(elem.text)
    for child in list(elem):
        _render_element(child, out)
        if child.tail:
            out.append(child.tail)


def _render_element(elem, out: list[str]) -> None:
    tag = local_name(elem.tag)
    if tag == "br":
        out.append("\n")
        return
    if tag == "li":
        out.append("• ")
        _render_children(elem, out)
        out.append("\n")
        return
    if tag == "p":
        _render_children(elem, out)
        out.append("\n\n")
        return
    if tag in {"ul", "ol"}:
        out.append("\n")
        _render_children(elem, out)
        out.append("\n")
        return
    if tag == "pre":
        out.append("\n")
        _render_children(elem, out)
        out.append("\n")
        return
    if tag == "a":
        start = len(out)
        _render_children(elem, out)
        text = "".join(out[start:]).strip()
        href = elem.get("href")
        if href and not text:
            out.append(href)
        elif href and href not in text:
            out.append(f" ({href})")
        return
    # Unknown markup is not interpreted; only its text content survives.
    _render_children(elem, out)


def description_to_text(elem) -> str:
    if elem is None:
        return ""
    out: list[str] = []
    _render_children(elem, out)
    text = "".join(out).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(char for char in text if char >= " " or char in "\n\t")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > MAX_DESCRIPTION_CHARS:
        text = text[:MAX_DESCRIPTION_CHARS].rstrip() + "…"
    return text


def _parse_release(elem, locale: str) -> Release:
    version = elem.get("version")
    date = elem.get("date")
    timestamp = None
    raw_timestamp = elem.get("timestamp")
    if raw_timestamp:
        try:
            timestamp = int(raw_timestamp)
        except ValueError:
            timestamp = None
    if not date and timestamp is not None:
        try:
            date = datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            date = None
    url = None
    for url_elem in _children(elem, "url"):
        url_type = url_elem.get("type")
        if url_type in (None, "details"):
            candidate = _text(url_elem)
            if candidate:
                url = candidate
                break
    description_elem = _localized_child(elem, "description", locale)
    return Release(
        version=version if isinstance(version, str) and version else None,
        date=date if isinstance(date, str) and date else None,
        timestamp=timestamp,
        description=description_to_text(description_elem),
        url=url,
    )


def parse_component(
    elem, source_path: str, origin: str | None, installation: str | None, locale: str
) -> Component | None:
    component_id = _text(_child(elem, "id"))
    if not component_id:
        return None
    component_type = elem.get("type") or ""
    name = _text(_localized_child(elem, "name", locale)) or component_id
    summary = _text(_localized_child(elem, "summary", locale)) or None
    pkgnames = [text for text in (_text(node) for node in _children(elem, "pkgname")) if text]
    releases: list[Release] = []
    releases_elem = _child(elem, "releases")
    if releases_elem is not None:
        for release_elem in _children(releases_elem, "release"):
            releases.append(_parse_release(release_elem, locale))
    return Component(
        component_id=component_id,
        type=component_type,
        name=name,
        summary=summary,
        pkgnames=pkgnames,
        releases=releases,
        source_path=source_path,
        origin=origin,
        installation=installation,
    )


def _parse_catalog(catalog: CatalogFile, locale: str) -> tuple[list[Component], dict | None]:
    path = catalog.path
    try:
        if path.stat().st_size > MAX_COMPRESSED_BYTES:
            raise UnsafeXML(f"compressed catalog exceeds {MAX_COMPRESSED_BYTES} bytes")
        raw = path.open("rb")
    except OSError as exc:
        return [], {"path": str(path), "error": str(exc)}
    except UnsafeXML as exc:
        return [], {"path": str(path), "error": f"UnsafeXML: {exc}"}

    gzip_raw = None
    try:
        if path.name.endswith(".gz"):
            gzip_raw = gzip.GzipFile(fileobj=raw, mode="rb")
            stream = _ScanReader(gzip_raw, MAX_DECOMPRESSED_BYTES)
        else:
            stream = _ScanReader(raw, MAX_DECOMPRESSED_BYTES)
        components: list[Component] = []
        try:
            for _event, elem in ET.iterparse(stream, events=("end",)):
                if local_name(elem.tag) == "component":
                    try:
                        component = parse_component(
                            elem,
                            str(path),
                            catalog.origin,
                            catalog.installation,
                            locale,
                        )
                    except Exception:
                        # One malformed/unrelated component must not poison
                        # the rest of the catalog.
                        component = None
                    if component is not None:
                        components.append(component)
                    elem.clear()
        finally:
            stream.close()
            if gzip_raw is not None:
                gzip_raw.close()
        return components, None
    except Exception as exc:
        # gzip, XML, encoding, and DTD failures are all per-file failures.
        return [], {"path": str(path), "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            raw.close()
        except OSError:
            pass


def _extra_catalogs(extra) -> list[CatalogFile]:
    catalogs: list[CatalogFile] = []
    for item in extra or ():
        if isinstance(item, CatalogFile):
            catalogs.append(item)
        else:
            catalogs.append(CatalogFile(Path(item)))
    return catalogs


def _env_catalogs() -> list[CatalogFile]:
    value = os.environ.get("UPDATEDECK_APPSTREAM_PATHS")
    if not value:
        return []
    catalogs: list[CatalogFile] = []
    for raw_path in value.split(os.pathsep):
        if not raw_path:
            continue
        path = Path(raw_path)
        if path.is_dir():
            for pattern in ("*.xml", "*.xml.gz"):
                for child in sorted(path.glob(pattern)):
                    if child.is_file():
                        catalogs.append(CatalogFile(child))
        elif path.is_file():
            catalogs.append(CatalogFile(path))
    return catalogs


def system_catalog_dirs() -> list[Path]:
    override = os.environ.get("UPDATEDECK_APPSTREAM_SYSTEM_DIRS")
    if override is not None:
        return [Path(item) for item in override.split(os.pathsep) if item]
    return [Path("/usr/share/swcatalog/xml"), Path("/var/cache/swcatalog/xml")]


def discover_catalogs(extra=()) -> list[CatalogFile]:
    catalogs: list[CatalogFile] = []
    for directory in system_catalog_dirs():
        if not directory.is_dir():
            continue
        for pattern in ("*.xml", "*.xml.gz"):
            for path in sorted(directory.glob(pattern)):
                if path.is_file():
                    catalogs.append(CatalogFile(path))

    from .sources.flatpak import system_flatpak_dir, user_flatpak_dir

    for base, installation in (
        (system_flatpak_dir(), "system"),
        (user_flatpak_dir(), "user"),
    ):
        appstream_dir = base / "appstream"
        if not appstream_dir.is_dir():
            continue
        for active in sorted(appstream_dir.glob("*/*/active")):
            if not active.is_dir():
                continue
            remote = active.parent.parent.name
            for filename in ("appstream.xml", "appstream.xml.gz"):
                path = active / filename
                if path.is_file():
                    catalogs.append(CatalogFile(path, origin=remote, installation=installation))
    catalogs.extend(_env_catalogs())
    catalogs.extend(_extra_catalogs(extra))
    return dedupe_catalogs(catalogs)


def dedupe_catalogs(catalogs: list[CatalogFile]) -> list[CatalogFile]:
    """Drop duplicate symlink targets and parallel .xml/.xml.gz copies."""

    result: list[CatalogFile] = []
    seen_targets: set[str] = set()
    seen_copies: set[str] = set()
    for catalog in catalogs:
        path = catalog.path
        try:
            target = str(path.resolve(strict=True))
        except OSError:
            target = str(path.absolute())
        copy_key = str(path)
        if copy_key.endswith(".gz"):
            copy_key = copy_key[:-3]
        target_copy = target[:-3] if target.endswith(".gz") else target
        if target in seen_targets or copy_key in seen_copies or target_copy in seen_copies:
            continue
        seen_targets.add(target)
        seen_copies.add(copy_key)
        seen_copies.add(target_copy)
        result.append(catalog)
    return result


def _signature(catalogs: list[CatalogFile], locale: str) -> dict:
    files = []
    for catalog in catalogs:
        try:
            stat = catalog.path.stat()
            files.append(
                [
                    str(catalog.path),
                    catalog.origin,
                    catalog.installation,
                    stat.st_dev,
                    stat.st_ino,
                    stat.st_size,
                    stat.st_mtime_ns,
                ]
            )
        except OSError as exc:
            files.append([str(catalog.path), catalog.origin, catalog.installation, "error", str(exc)])
    return {"schema": APPSTREAM_INDEX_SCHEMA, "locale": locale, "files": files}


def index_cache_path() -> Path:
    return cache_dir() / "appstream-index.json"


def build_index(
    catalogs: list[CatalogFile] | None = None, *, locale: str | None = None, extra=()
) -> "AppStreamIndex":
    locale = locale or current_locale()
    if catalogs is None:
        catalogs = discover_catalogs(extra)
    components: list[Component] = []
    errors: list[dict] = []
    for catalog in catalogs:
        parsed, error = _parse_catalog(catalog, locale)
        components.extend(parsed)
        if error is not None:
            errors.append(error)
    return AppStreamIndex(components, catalogs, errors, locale=locale)


def load_or_build_index(
    *,
    extra=(),
    locale: str | None = None,
    use_cache: bool = True,
    cache_path: Path | None = None,
) -> "AppStreamIndex":
    locale = locale or current_locale()
    catalogs = discover_catalogs(extra)
    signature = _signature(catalogs, locale)
    path = cache_path or index_cache_path()
    if use_cache:
        cached = read_json_file(path, max_bytes=MAX_INDEX_CACHE_BYTES)
        if isinstance(cached, dict) and cached.get("signature") == signature:
            try:
                components = [Component.from_dict(item) for item in cached.get("components", [])]
                errors = [item for item in cached.get("errors", []) if isinstance(item, dict)]
                return AppStreamIndex(
                    components, catalogs, errors, locale=locale, cache_hit=True
                )
            except (ValueError, TypeError):
                pass
    index = build_index(catalogs, locale=locale)
    if use_cache:
        try:
            atomic_write_json(
                path,
                {
                    "signature": signature,
                    "components": [component.to_dict() for component in index.components],
                    "errors": index.errors,
                },
            )
        except OSError:
            pass
    return index


class AppStreamIndex:
    def __init__(
        self,
        components: list[Component],
        catalogs: list[CatalogFile] | None = None,
        errors: list[dict] | None = None,
        *,
        locale: str = "C",
        cache_hit: bool = False,
    ):
        self.components = components
        self.catalogs = catalogs or []
        self.errors = errors or []
        self.locale = locale
        self.cache_hit = cache_hit
        self._rpm: dict[str, list[Component]] = {}
        self._flatpak: dict[str, list[Component]] = {}
        for component in components:
            for pkgname in component.pkgnames:
                self._rpm.setdefault(pkgname, []).append(component)
            keys = {component.component_id}
            if component.component_id.endswith(".desktop"):
                keys.add(component.component_id[: -len(".desktop")])
            else:
                keys.add(component.component_id + ".desktop")
            for key in keys:
                self._flatpak.setdefault(key, []).append(component)

    def find_rpm(self, package: str) -> list[Component]:
        return list(self._rpm.get(package, []))

    def find_flatpak(self, app_id: str, remote: str | None = None) -> Component | None:
        candidates = list(self._flatpak.get(app_id, []))
        if not candidates and app_id.endswith(".desktop"):
            candidates = list(self._flatpak.get(app_id[: -len(".desktop")], []))
        if not candidates:
            return None
        if remote:
            for component in candidates:
                if component.origin == remote:
                    return component
        return candidates[0]

    def find_any(self, query: str) -> list[tuple[str, Component]]:
        matches: list[tuple[str, Component]] = []
        seen: set[int] = set()
        for component in self.find_rpm(query):
            matches.append(("rpm", component))
            seen.add(id(component))
        component = self.find_flatpak(query)
        if component is not None and id(component) not in seen:
            matches.append(("flatpak", component))
        return matches


def _release_label(version: str | None) -> str:
    return version if version else "unknown version"


def notes_for_component(
    component: Component, candidate_version: str | None = None
) -> dict:
    """Select the candidate's exact release, or honestly label a fallback."""

    base = {
        "status": "no_notes",
        "component_id": component.component_id,
        "name": component.name,
        "summary": component.summary,
        "candidate_version": candidate_version,
        "notes_version": None,
        "version_mismatch": False,
        "label": "No release notes available",
        "text": "",
        "url": None,
        "source_path": component.source_path,
        "origin": component.origin,
    }

    exact = None
    if candidate_version:
        for release in component.releases:
            if release.version == candidate_version:
                exact = release
                break
    if exact is not None:
        base["notes_version"] = exact.version
        base["url"] = exact.url
        if exact.description:
            base["status"] = "ok"
            base["label"] = "Release notes"
            base["text"] = exact.description
        # An exact release without a description must not borrow notes from
        # another version; the honest fallback stays in place.
        return base

    fallback = next((release for release in component.releases if release.description), None)
    if fallback is not None:
        version_label = _release_label(fallback.version)
        if candidate_version:
            label = (
                f"Release notes for version {version_label} "
                f"(available update is {candidate_version})"
            )
        else:
            label = f"Latest release notes (version {version_label})"
        base.update(
            {
                "status": "ok",
                "notes_version": fallback.version,
                "version_mismatch": bool(
                    candidate_version and fallback.version != candidate_version
                ),
                "label": label,
                "text": fallback.description,
                "url": fallback.url,
            }
        )
        return base

    # No description anywhere: keep an exact release URL if one exists, but
    # never borrow notes from a different version.
    if exact is not None and exact.url:
        base["url"] = exact.url
    return base


def notes_for_update(index: AppStreamIndex, update) -> dict:
    component: Component | None = None
    if update.source == "dnf":
        candidates = index.find_rpm(update.package)
        if update.candidate_version:
            for candidate in candidates:
                if any(
                    release.version == update.candidate_version
                    for release in candidate.releases
                ):
                    component = candidate
                    break
        if component is None and candidates:
            component = candidates[0]
    elif update.source == "flatpak":
        component = index.find_flatpak(update.app_id or update.package, remote=update.remote)
    elif update.app_id:
        component = index.find_flatpak(update.app_id)

    if component is None:
        return {
            "status": "not_found",
            "component_id": None,
            "name": update.name,
            "summary": update.summary,
            "candidate_version": update.candidate_version,
            "notes_version": None,
            "version_mismatch": False,
            "label": "No release notes available",
            "text": "",
            "url": None,
            "source_path": None,
            "origin": None,
        }
    return notes_for_component(component, update.candidate_version)