from __future__ import annotations

from updatedeck.model import STATUS_ERROR, STATUS_OK, STATUS_PARTIAL
from updatedeck.sources import flatpak


def test_parse_remote_ls_and_list(flatpak_fixtures):
    entries = flatpak.parse_remote_ls((flatpak_fixtures / "remote-ls-system-flathub.txt").read_text())
    assert len(entries) == 2
    assert entries[0] == {
        "application": "org.gnome.TextEditor",
        "version": "46.1",
        "arch": "x86_64",
        "branch": "stable",
        "name": "GNOME Text Editor",
        "description": "Simple text editor",
    }
    installed = flatpak.parse_flatpak_list((flatpak_fixtures / "list-system.txt").read_text())
    assert installed[("org.gnome.TextEditor", "x86_64", "stable")] == ["46.0"]


def test_parse_remote_ls_null_version():
    entries = flatpak.parse_remote_ls("org.example.App\t\tx86_64\tstable\tExample\tSummary\n")
    assert entries[0]["version"] is None


def test_parse_remote_ls_keeps_tabs_in_last_column():
    entries = flatpak.parse_remote_ls(
        "org.example.App\t1.0\tx86_64\tstable\tExample\tSummary\twith tab\n"
    )
    assert entries[0]["description"] == "Summary\twith tab"


def test_check_flatpak_per_remote_failure_preserves_success(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    result = flatpak.check_flatpak()
    assert result.status == STATUS_PARTIAL
    assert "debug-origin" in result.error
    packages = {(u.installation, u.remote, u.package) for u in result.updates}
    assert ("system", "flathub", "org.gnome.TextEditor") in packages
    assert ("user", "flathub", "org.gnome.TextEditor") in packages
    assert ("system", "flathub", "org.mozilla.firefox") in packages
    # System/user duplicates and different branches are distinct identities.
    assert len(result.updates) == 3
    identities = {u.identity() for u in result.updates}
    assert len(identities) == 3


def test_flatpak_join_does_not_borrow_another_branch():
    installed = {("org.example.App", "x86_64", "stable"): ["1.0"]}
    assert flatpak.join_flatpak_installed(installed, "org.example.App", "x86_64", "stable") == "1.0"
    assert flatpak.join_flatpak_installed(installed, "org.example.App", "x86_64", "beta") is None
    assert flatpak.join_flatpak_installed(installed, "org.example.App", "aarch64", "stable") is None


def test_flatpak_installed_versions_join(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    result = flatpak.check_flatpak()
    system_editor = next(
        u for u in result.updates if u.installation == "system" and u.package == "org.gnome.TextEditor"
    )
    user_editor = next(
        u for u in result.updates if u.installation == "user" and u.package == "org.gnome.TextEditor"
    )
    assert system_editor.installed_version == "46.0"
    assert system_editor.candidate_version == "46.1"
    assert user_editor.installed_version == "46.0"
    assert user_editor.branch == "beta"


def test_flatpak_exact_argv_and_no_transactions(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    flatpak.check_flatpak()
    calls = fake_env.argv_for("flatpak")
    assert ["--system", "remotes", "--columns=name"] in calls
    assert ["--user", "remotes", "--columns=name"] in calls
    assert [
        "--system",
        "list",
        "--app",
        "--columns=application,version,arch,branch,name:full",
    ] in calls
    assert [
        "--system",
        "remote-ls",
        "--updates",
        "--cached",
        "--app",
        "--columns=application,version,arch,branch,name:full,description:full",
        "--",
        "flathub",
    ] in calls
    assert [
        "--user",
        "remote-ls",
        "--updates",
        "--cached",
        "--app",
        "--columns=application,version,arch,branch,name:full,description:full",
        "--",
        "flathub",
    ] in calls
    forbidden = {"install", "update", "uninstall", "remove", "repair", "build-update-repo"}
    for argv in calls:
        assert not forbidden.intersection(argv)
        if "remote-ls" in argv:
            assert "--cached" in argv
            assert "--app" in argv


def test_flatpak_all_remotes_fail_is_error(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "flathub,debug-origin")
    result = flatpak.check_flatpak()
    assert result.status == STATUS_ERROR
    assert result.updates == []
    assert "flathub" in result.error


def test_flatpak_installation_failure_isolated(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_FLATPAK_REMOTES_FAIL", "system")
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    result = flatpak.check_flatpak()
    assert result.status == STATUS_PARTIAL
    assert any(update.installation == "user" for update in result.updates)


def test_flatpak_list_failure_leaves_null_installed(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_FLATPAK_LIST_FAIL", "system")
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    result = flatpak.check_flatpak()
    system_updates = [u for u in result.updates if u.installation == "system"]
    assert system_updates
    assert all(update.installed_version is None for update in system_updates)
    assert any(detail.get("kind") == "warning" for detail in result.details)


def test_flatpak_missing_tool(fake_env, monkeypatch, tmp_path):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    result = flatpak.check_flatpak()
    assert result.status == STATUS_ERROR or result.status == "unavailable"
    assert result.updates == []