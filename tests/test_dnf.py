from __future__ import annotations

import json

import pytest

from updatedeck.model import STATUS_ERROR, STATUS_OK, STATUS_UNAVAILABLE
from updatedeck.sources import dnf

DNF_ARGV = ["--cacheonly", "check-update", "--json"]
RPM_ARGV = ["-qa", "--qf", "%{NAME}\\t%{EPOCH}\\t%{VERSION}\\t%{RELEASE}\\t%{ARCH}\\n"]


def test_parse_dnf_json_updates(dnf_fixtures):
    entries = dnf.parse_dnf_json((dnf_fixtures / "updates.json").read_text())
    assert [entry["name"] for entry in entries] == ["firefox", "kernel", "claude-code"]
    assert entries[0] == {
        "name": "firefox",
        "arch": "x86_64",
        "evr": "133.0-1.fc45",
        "repository": "updates",
    }


def test_parse_dnf_json_empty_and_malformed(dnf_fixtures):
    assert dnf.parse_dnf_json((dnf_fixtures / "empty.json").read_text()) == []
    with pytest.raises(dnf.DnfParseError):
        dnf.parse_dnf_json((dnf_fixtures / "malformed.json").read_text())


def test_parse_dnf_plain_exit_100_and_zero(dnf_fixtures):
    text = (dnf_fixtures / "plain_updates.txt").read_text()
    entries = dnf.parse_dnf_plain(text, 100)
    assert [entry["name"] for entry in entries] == ["firefox", "kernel"]
    assert entries[0]["arch"] == "x86_64"
    assert entries[0]["evr"] == "133.0-1.fc45"
    assert dnf.parse_dnf_plain(text, 0) == []
    with pytest.raises(dnf.DnfParseError):
        dnf.parse_dnf_plain("boom", 1)


def test_installed_join_does_not_borrow_another_arch():
    installed = {("foo", "x86_64"): ["1.0-1.fc45"]}
    assert dnf.join_installed(installed, "foo", "x86_64") == "1.0-1.fc45"
    assert dnf.join_installed(installed, "foo", "i686") is None
    assert dnf.join_installed(installed, "foo", None) == "1.0-1.fc45"


def test_check_dnf_cache_only_json_and_installed_join(fake_env):
    result = dnf.check_dnf()
    assert result.status == STATUS_OK
    assert result.error is None
    assert len(result.updates) == 3
    firefox = next(update for update in result.updates if update.package == "firefox")
    assert firefox.installed_version == "132.0-1.fc45"
    assert firefox.candidate_version == "133.0-1.fc45"
    assert firefox.arch == "x86_64"
    claude = next(update for update in result.updates if update.package == "claude-code")
    assert claude.installed_version is None
    assert fake_env.argv_for("dnf5") == [DNF_ARGV]
    assert fake_env.argv_for("rpm") == [RPM_ARGV]


def test_check_dnf_exit_zero_with_updates_is_success(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_DNF_MODE", "updates")
    monkeypatch.setenv("FAKE_DNF_EXIT", "0")
    result = dnf.check_dnf()
    assert result.status == STATUS_OK
    assert len(result.updates) == 3


def test_check_dnf_empty(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_DNF_MODE", "empty")
    result = dnf.check_dnf()
    assert result.status == STATUS_OK
    assert result.updates == []


def test_check_dnf_error_preserves_stderr(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_DNF_MODE", "error")
    monkeypatch.setenv("FAKE_DNF_STDERR", "cached metadata is corrupt\n")
    result = dnf.check_dnf()
    assert result.status == STATUS_ERROR
    assert "cached metadata is corrupt" in result.error
    assert result.updates == []


def test_check_dnf_json_exit_100_is_not_accepted(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_DNF_MODE", "exit100")
    result = dnf.check_dnf()
    assert result.status == STATUS_ERROR
    assert "100" in result.error


def test_check_dnf_malformed_json(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_DNF_MODE", "malformed")
    result = dnf.check_dnf()
    assert result.status == STATUS_ERROR
    assert "invalid dnf5 JSON" in result.error


def test_check_dnf_rpm_failure_leaves_null_versions(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_RPM_MODE", "fail")
    result = dnf.check_dnf()
    assert result.status == STATUS_OK
    assert len(result.updates) == 3
    assert all(update.installed_version is None for update in result.updates)
    assert any(detail.get("kind") == "warning" for detail in result.details)


def test_check_dnf_missing_tool(fake_env, monkeypatch, tmp_path):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    result = dnf.check_dnf()
    assert result.status == STATUS_UNAVAILABLE
    assert "dnf5" in result.error


def test_no_transaction_or_refresh_argv(fake_env):
    dnf.check_dnf()
    forbidden = {"upgrade", "install", "remove", "erase", "distro-sync", "refresh", "--refresh"}
    for entry in fake_env.argv():
        assert not forbidden.intersection(entry["argv"])
        if entry["exe"] == "dnf5":
            assert entry["argv"][0] == "--cacheonly"