from __future__ import annotations

import json
import os
from pathlib import Path

from updatedeck.sources.dnf import DNF_CHECK_ARGV, RPM_QA_ARGV
from updatedeck.sources.flatpak import LIST_COLUMNS, REMOTE_LS_COLUMNS


def load_json(result):
    assert result.stdout, result.stderr
    return json.loads(result.stdout)


def test_cli_check_json_contract_and_cache(fake_env):
    result = fake_env.run_cli("check", "--json")
    assert result.returncode == 0, result.stderr
    payload = load_json(result)
    assert payload["schema_version"] == 1
    assert set(payload["sources"]) == {"dnf", "flatpak", "appimage"}
    for source in payload["sources"].values():
        assert {"checked_at", "status", "error", "updates"} <= set(source)
    assert payload["sources"]["dnf"]["status"] == "ok"
    assert len(payload["sources"]["dnf"]["updates"]) == 3
    assert payload["sources"]["flatpak"]["status"] == "partial"
    assert "debug-origin" in payload["sources"]["flatpak"]["error"]
    assert payload["sources"]["appimage"]["status"] == "unavailable"
    assert payload["summary"]["total"] == 6  # 3 RPM + 3 Flatpak
    assert (fake_env.cache / "updatedeck" / "check.json").exists()


def test_cli_check_partial_failure_still_exits_zero(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_DNF_MODE", "error")
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    result = fake_env.run_cli("check", "--json")
    assert result.returncode == 0, result.stderr
    payload = load_json(result)
    assert payload["sources"]["dnf"]["status"] == "error"
    assert payload["sources"]["flatpak"]["status"] == "partial"
    assert len(payload["sources"]["flatpak"]["updates"]) == 3


def test_cli_total_failure_exits_nonzero(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_DNF_MODE", "error")
    result = fake_env.run_cli("check", "--source", "dnf", "--json")
    assert result.returncode == 1
    payload = load_json(result)
    assert payload["sources"]["dnf"]["status"] == "error"


def test_cli_source_filter(fake_env):
    result = fake_env.run_cli("check", "--source", "dnf", "--json")
    assert result.returncode == 0
    payload = load_json(result)
    assert set(payload["sources"]) == {"dnf"}


def test_cli_no_cache_flag(fake_env):
    result = fake_env.run_cli("check", "--source", "dnf", "--no-cache", "--json")
    assert result.returncode == 0
    assert not (fake_env.cache / "updatedeck" / "check.json").exists()


def test_cli_exact_argv_no_real_package_operations(fake_env):
    result = fake_env.run_cli("check", "--json")
    assert result.returncode == 0
    assert fake_env.argv_for("dnf5") == [DNF_CHECK_ARGV[1:]]
    assert fake_env.argv_for("rpm") == [RPM_QA_ARGV[1:]]
    flatpak_calls = fake_env.argv_for("flatpak")
    assert ["--system", "remotes", "--columns=name"] in flatpak_calls
    assert ["--user", "remotes", "--columns=name"] in flatpak_calls
    assert [
        "--system",
        "list",
        "--app",
        f"--columns={LIST_COLUMNS}",
    ] in flatpak_calls
    assert [
        "--system",
        "remote-ls",
        "--updates",
        "--cached",
        "--app",
        f"--columns={REMOTE_LS_COLUMNS}",
        "--",
        "flathub",
    ] in flatpak_calls
    assert [
        "--system",
        "info",
        "it.mijorus.gearlever",
    ] in flatpak_calls
    forbidden = {
        "upgrade",
        "install",
        "reinstall",
        "remove",
        "erase",
        "distro-sync",
        "refresh",
        "--refresh",
        "update",
        "uninstall",
    }
    for entry in fake_env.argv():
        assert not forbidden.intersection(entry["argv"]), entry


def test_cli_notes_exact_candidate(fake_env, appstream_fixtures):
    check = fake_env.run_cli("check", "--source", "dnf", "--json")
    assert check.returncode == 0
    result = fake_env.run_cli(
        "notes",
        "firefox",
        "--json",
        extra_env={"UPDATEDECK_APPSTREAM_PATHS": str(appstream_fixtures / "fedora.xml")},
    )
    assert result.returncode == 0, result.stderr
    payload = load_json(result)
    assert payload["status"] == "ok"
    assert payload["match"] == "rpm"
    assert payload["component"]["component_id"] == "org.mozilla.firefox.desktop"
    assert payload["update"]["candidate_version"] == "133.0-1.fc45"
    assert payload["notes"]["version_mismatch"] is False
    assert "Candidate notes with a link" in payload["notes"]["text"]


def test_cli_notes_flatpak_id(fake_env, appstream_fixtures):
    result = fake_env.run_cli(
        "notes",
        "org.gnome.TextEditor",
        "--json",
        extra_env={"UPDATEDECK_APPSTREAM_PATHS": str(appstream_fixtures)},
    )
    assert result.returncode == 0, result.stderr
    payload = load_json(result)
    assert payload["status"] == "ok"
    assert payload["match"] == "flatpak"
    assert "Bug fixes & improvements." in payload["notes"]["text"]


def test_cli_notes_not_found_is_success(fake_env):
    result = fake_env.run_cli("notes", "does.not.exist", "--json")
    assert result.returncode == 0, result.stderr
    payload = load_json(result)
    assert payload["status"] == "not_found"
    assert payload["notes"] is None


def test_cli_sources_json(fake_env, appstream_fixtures):
    result = fake_env.run_cli(
        "sources",
        "--json",
        extra_env={"UPDATEDECK_APPSTREAM_PATHS": str(appstream_fixtures / "fedora.xml")},
    )
    assert result.returncode == 0, result.stderr
    payload = load_json(result)
    assert payload["sources"]["dnf"]["tool"] == "dnf5"
    assert payload["sources"]["flatpak"]["tool"] == "flatpak"
    assert payload["appstream"]["catalogs"][0]["path"].endswith("fedora.xml")