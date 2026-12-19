from __future__ import annotations

from updatedeck.model import STATUS_ERROR, STATUS_OK, STATUS_UNAVAILABLE
from updatedeck.sources import appimage


def test_parse_version():
    assert appimage.parse_version("Name: Gear Lever\nVersion: 3.1.2\n") == (3, 1, 2)
    assert appimage.parse_version("no version here") is None


def test_gear_lever_absent_is_unavailable(fake_env):
    result = appimage.check_appimage()
    assert result.status == STATUS_UNAVAILABLE
    assert "not installed" in result.error


def test_gear_lever_old_version_is_unavailable(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_GEARLEVER_INSTALLED", "1")
    monkeypatch.setenv("FAKE_GEARLEVER_VERSION", "2.9.0")
    result = appimage.check_appimage()
    assert result.status == STATUS_UNAVAILABLE
    assert "too old" in result.error
    assert fake_env.argv_for("flatpak") == [
        ["--system", "info", "it.mijorus.gearlever"]
    ]


def test_gear_lever_updates_with_null_candidate(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_GEARLEVER_INSTALLED", "1")
    monkeypatch.setenv("FAKE_GEARLEVER_MODE", "updates")
    result = appimage.check_appimage()
    assert result.status == STATUS_OK
    assert len(result.updates) == 1
    update = result.updates[0]
    assert update.name == "MyApp"
    assert update.app_id == "com.example.MyApp"
    assert update.installed_version == "1.0"
    assert update.candidate_version is None
    assert fake_env.argv_for("flatpak") == [
        ["--system", "info", "it.mijorus.gearlever"],
        ["run", "it.mijorus.gearlever", "--list-updates", "--json"],
    ]


def test_gear_lever_empty(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_GEARLEVER_INSTALLED", "1")
    monkeypatch.setenv("FAKE_GEARLEVER_MODE", "empty")
    result = appimage.check_appimage()
    assert result.status == STATUS_OK
    assert result.updates == []


def test_gear_lever_malformed_output(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_GEARLEVER_INSTALLED", "1")
    monkeypatch.setenv("FAKE_GEARLEVER_MODE", "malformed")
    result = appimage.check_appimage()
    assert result.status == STATUS_ERROR
    assert "parse" in result.error


def test_gear_lever_schema_mismatch(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_GEARLEVER_INSTALLED", "1")
    monkeypatch.setenv("FAKE_GEARLEVER_MODE", "old-schema")
    result = appimage.check_appimage()
    assert result.status == STATUS_ERROR
    assert "schema_version" in result.error


def test_gear_lever_network_failure_is_isolated(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_GEARLEVER_INSTALLED", "1")
    monkeypatch.setenv("FAKE_GEARLEVER_MODE", "fail")
    result = appimage.check_appimage()
    assert result.status == STATUS_ERROR
    assert "Internet" in result.error
    assert result.updates == []


def test_extract_json_tolerates_logging():
    value = appimage.extract_json('log line\n{"schema_version": 1, "updates": []}\nbye\n')
    assert value == {"schema_version": 1, "updates": []}