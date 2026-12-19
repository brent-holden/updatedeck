from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta, timezone

from updatedeck import cache as cache_module
from updatedeck.cache import check_cache_path, load_check, save_check
from updatedeck.model import (
    STATUS_OK,
    SourceResult,
    Update,
    build_check_payload,
    cache_is_stale,
    merge_updates,
    updates_from_payload,
)


def make_update(**overrides):
    values = dict(
        source="flatpak",
        package="org.example.App",
        app_id="org.example.App",
        name="Example",
        installed_version="1.0",
        candidate_version="2.0",
        arch="x86_64",
        branch="stable",
        installation="system",
        remote="flathub",
    )
    values.update(overrides)
    return Update(**values)


def test_identity_preserves_installation_remote_and_branch():
    system = make_update()
    user = make_update(installation="user")
    beta = make_update(branch="beta")
    other_remote = make_update(remote="fedora")
    identities = {update.identity() for update in (system, user, beta, other_remote)}
    assert len(identities) == 4
    assert "system" in system.identity()
    assert "flathub" in system.identity()
    assert "stable" in system.identity()


def test_merge_dedupes_exact_identity_only():
    system = make_update()
    duplicate = make_update(candidate_version="2.1", summary="better metadata")
    user = make_update(installation="user")
    rpm = make_update(
        source="dnf",
        package="example",
        app_id=None,
        name="Example",
        installation=None,
        remote=None,
        branch=None,
    )
    merged = merge_updates([system, duplicate, user, rpm])
    assert len(merged) == 3
    kept = next(update for update in merged if update.identity() == system.identity())
    assert kept.candidate_version == "2.1"
    assert {update.source for update in merged} == {"dnf", "flatpak"}


def test_merge_sorting_is_deterministic():
    updates = [
        make_update(name="Zulu", package="zulu", app_id="zulu"),
        make_update(
            name="alpha",
            package="alpha-pkg",
            app_id=None,
            source="dnf",
            installation=None,
            remote=None,
        ),
        make_update(name="Beta", package="beta", app_id="beta"),
    ]
    first = [update.identity() for update in merge_updates(updates)]
    second = [update.identity() for update in merge_updates(reversed(updates))]
    assert first == second
    assert first[0].startswith("dnf:")
    assert [update.name for update in merge_updates(updates)[1:]] == ["Beta", "Zulu"]


def test_check_payload_contract():
    result = SourceResult(
        source="dnf",
        status=STATUS_OK,
        checked_at="2026-12-18T10:00:00+00:00",
        updates=[make_update(source="dnf", package="firefox", name="Firefox")],
    )
    payload = build_check_payload([result])
    assert payload["schema_version"] == 1
    assert payload["sources"]["dnf"]["status"] == "ok"
    assert payload["sources"]["dnf"]["checked_at"] == "2026-12-18T10:00:00+00:00"
    assert payload["sources"]["dnf"]["error"] is None
    assert payload["sources"]["dnf"]["updates"][0]["package"] == "firefox"
    assert payload["summary"]["total"] == 1
    assert payload["summary"]["by_source"] == {"dnf": 1}


def test_cache_roundtrip_and_permissions(fake_env):
    payload = build_check_payload(
        [
            SourceResult(
                source="dnf",
                status=STATUS_OK,
                checked_at="2026-12-18T10:00:00+00:00",
                updates=[make_update(source="dnf", package="firefox", name="Firefox")],
            )
        ]
    )
    path = save_check(payload)
    assert path == check_cache_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    loaded = load_check()
    assert loaded.ok
    assert loaded.payload["summary"]["total"] == 1
    assert loaded.age_seconds is not None


def test_corrupt_and_wrong_schema_cache_are_ignored(fake_env):
    path = check_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    loaded = load_check()
    assert not loaded.ok
    assert "corrupt" in loaded.error

    path.write_text(json.dumps({"schema_version": 999, "sources": {}, "updates": []}), encoding="utf-8")
    loaded = load_check()
    assert not loaded.ok
    assert "unsupported schema" in loaded.error


def test_cache_with_malformed_update_is_ignored(fake_env):
    path = check_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "generated_at": "2026-12-18T10:00:00+00:00",
                "sources": {"dnf": {"status": "ok", "checked_at": "x", "updates": "bad"}},
                "updates": [],
            }
        ),
        encoding="utf-8",
    )
    loaded = load_check()
    assert not loaded.ok


def test_cache_with_malformed_top_level_update_is_ignored(fake_env):
    path = check_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "generated_at": "2026-12-18T10:00:00+00:00",
                "sources": {},
                "updates": [{"source": "dnf"}],
            }
        ),
        encoding="utf-8",
    )
    loaded = load_check()
    assert not loaded.ok


def test_stale_cache_detection():
    fresh = {"generated_at": datetime.now(timezone.utc).isoformat()}
    old = {"generated_at": (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()}
    assert cache_is_stale(fresh) is False
    assert cache_is_stale(old) is True
    assert cache_is_stale({}) is True


def test_updates_from_payload_skips_bad_records():
    payload = {
        "updates": [
            {"source": "dnf", "package": "ok", "name": "OK"},
            {"source": "dnf"},
            "not an object",
        ]
    }
    updates = updates_from_payload(payload)
    assert len(updates) == 1
    assert updates[0].package == "ok"