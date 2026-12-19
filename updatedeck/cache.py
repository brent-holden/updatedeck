"""Versioned, atomic, corrupt-tolerant JSON cache for check results."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import SCHEMA_VERSION
from .model import source_results_from_payload
from .util import age_seconds, atomic_write_json, cache_dir, iso_now, read_json_file

CACHE_FILENAME = "check.json"


@dataclass
class CacheLoad:
    payload: dict | None
    error: str | None = None
    age_seconds: int | None = None

    @property
    def ok(self) -> bool:
        return self.payload is not None


def check_cache_path() -> Path:
    return cache_dir() / CACHE_FILENAME


def save_check(payload: dict) -> Path:
    path = check_cache_path()
    atomic_write_json(path, payload)
    return path


def _valid_payload(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("schema_version") != SCHEMA_VERSION:
        return False
    if not isinstance(data.get("generated_at"), str):
        return False
    if not isinstance(data.get("sources"), dict):
        return False
    if not isinstance(data.get("updates"), list):
        return False
    # Validate every source and update up front; a corrupt cache must never
    # crash the UI or CLI.
    try:
        from .model import SourceResult

        for source, raw in data["sources"].items():
            SourceResult.from_dict(source, raw)
        from .model import Update

        for raw_update in data["updates"]:
            Update.from_dict(raw_update)
    except Exception:
        return False
    return True


def load_check() -> CacheLoad:
    path = check_cache_path()
    if not path.exists():
        return CacheLoad(None)
    data = read_json_file(path)
    if not _valid_payload(data):
        return CacheLoad(None, error="cache is corrupt or uses an unsupported schema")
    return CacheLoad(data, age_seconds=age_seconds(data.get("generated_at")))


def write_empty_cache() -> Path:
    return save_check(
        {
            "schema_version": SCHEMA_VERSION,
            "generated_at": iso_now(),
            "sources": {},
            "updates": [],
            "summary": {"total": 0, "by_source": {}},
        }
    )