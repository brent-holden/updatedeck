from __future__ import annotations

import time

import pytest

from updatedeck import timer as timer_module
from updatedeck.handoff import launch_handoff
from updatedeck.model import STATUS_OK, SourceResult, Update, build_check_payload
from updatedeck.notifications import send_new_update_notifications
from updatedeck.sources import dnf
from updatedeck.util import c_environment, host_exec_argv, run_command

HOST_COMMANDS = [
    "dnf5",
    "rpm",
    "flatpak",
    "systemctl",
    "notify-send",
    "gnome-software",
]


def make_update(**overrides):
    values = dict(
        source="dnf",
        package="firefox",
        name="Firefox",
        installed_version="132.0",
        candidate_version="133.0",
        arch="x86_64",
    )
    values.update(overrides)
    return Update(**values)


def notification_payload():
    return build_check_payload(
        [
            SourceResult(
                source="dnf",
                status=STATUS_OK,
                checked_at="2026-12-18T10:00:00+00:00",
                updates=[make_update()],
            )
        ]
    )


@pytest.mark.parametrize("command", HOST_COMMANDS)
def test_host_exec_argv_prefixes_exact_host_tools(command):
    env = {"UPDATEDECK_HOST_EXEC": "1"}
    assert host_exec_argv([command, "--help"], env=env) == [
        "flatpak-spawn",
        "--host",
        command,
        "--help",
    ]


def test_host_exec_argv_leaves_normal_commands_and_disabled_mode_unchanged():
    env = {"UPDATEDECK_HOST_EXEC": "1"}
    assert host_exec_argv(["python3", "-m", "updatedeck"], env=env) == [
        "python3",
        "-m",
        "updatedeck",
    ]
    assert host_exec_argv(["dnf5", "check-update"], env={"UPDATEDECK_HOST_EXEC": "0"}) == [
        "dnf5",
        "check-update",
    ]
    # Never double-prefix an already wrapped command.
    assert host_exec_argv(["flatpak-spawn", "--host", "dnf5"], env=env) == [
        "flatpak-spawn",
        "--host",
        "dnf5",
    ]


def test_run_command_host_exec_uses_fake_flatpak_spawn(fake_env, monkeypatch):
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    result = run_command(
        ["dnf5", "--cacheonly", "check-update", "--json"],
        env=c_environment(),
    )
    assert result.ok, result.stderr
    assert result.argv == (
        "flatpak-spawn",
        "--host",
        "dnf5",
        "--cacheonly",
        "check-update",
        "--json",
    )
    assert fake_env.argv_for("flatpak-spawn") == [
        ["--host", "dnf5", "--cacheonly", "check-update", "--json"]
    ]
    # The fake spawn execs the fake host tool, which logs its own argv.
    assert fake_env.argv_for("dnf5") == [["--cacheonly", "check-update", "--json"]]


def test_run_command_normal_mode_does_not_use_flatpak_spawn(fake_env):
    result = run_command(["dnf5", "--cacheonly", "check-update", "--json"], env=c_environment())
    assert result.ok, result.stderr
    assert fake_env.argv_for("flatpak-spawn") == []
    assert fake_env.argv_for("dnf5") == [["--cacheonly", "check-update", "--json"]]


def test_host_exec_absolute_host_tool_cannot_escape(fake_env, monkeypatch):
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    result = run_command(["/usr/bin/dnf5", "--version"], env=c_environment())
    assert not result.ok
    assert "host tool" in result.stderr


def test_check_dnf_host_exec_exact_argv(fake_env, monkeypatch):
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    result = dnf.check_dnf()
    assert result.status == STATUS_OK
    assert len(result.updates) == 3
    assert fake_env.argv_for("flatpak-spawn") == [
        ["--host", "dnf5", "--cacheonly", "check-update", "--json"],
        [
            "--host",
            "rpm",
            "-qa",
            "--qf",
            "%{NAME}\\t%{EPOCH}\\t%{VERSION}\\t%{RELEASE}\\t%{ARCH}\\n",
        ],
    ]


def test_flatpak_user_dir_uses_host_home_in_host_exec(monkeypatch, tmp_path):
    from updatedeck.sources import flatpak

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    monkeypatch.delenv("UPDATEDECK_FLATPAK_USER_DIR", raising=False)
    assert flatpak.user_flatpak_dir() == tmp_path / ".local" / "share" / "flatpak"


def test_flatpak_check_host_exec_exact_argv(fake_env, monkeypatch):
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    from updatedeck.sources import flatpak

    result = flatpak.check_flatpak()
    assert result.status == "partial"
    calls = fake_env.argv_for("flatpak-spawn")
    assert ["--host", "flatpak", "--system", "remotes", "--columns=name"] in calls
    assert [
        "--host",
        "flatpak",
        "--system",
        "remote-ls",
        "--updates",
        "--cached",
        "--app",
        "--columns=application,version,arch,branch,name:full,description:full",
        "--",
        "flathub",
    ] in calls
    for call in calls:
        assert call[:2] == ["--host", "flatpak"]


def test_notifications_host_exec_exact_argv(fake_env, monkeypatch, tmp_path):
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    result = send_new_update_notifications(
        notification_payload(), state_path=tmp_path / "notified.json"
    )
    assert result["status"] == "ok", result
    calls = fake_env.argv_for("flatpak-spawn")
    assert len(calls) == 1
    assert calls[0][:2] == ["--host", "notify-send"]
    assert calls[0][2:5] == [
        "--app-name=UpdateDeck",
        "--icon=io.github.updatedeck.UpdateDeck",
        "1 update available",
    ]


def test_timer_host_exec_exact_argv(fake_env, monkeypatch):
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    result = timer_module.install_timer("daily", config_home=fake_env.config)
    assert result["status"] == "ok", result
    assert fake_env.argv_for("flatpak-spawn") == [
        ["--host", "systemctl", "--user", "daemon-reload"],
        ["--host", "systemctl", "--user", "enable", "--now", "updatedeck.timer"],
    ]
    removed = timer_module.uninstall_timer(config_home=fake_env.config)
    assert removed["status"] == "ok", removed
    assert [
        "--host",
        "systemctl",
        "--user",
        "disable",
        "--now",
        "updatedeck.timer",
    ] in fake_env.argv_for("flatpak-spawn")


def test_handoff_host_exec_exact_argv(fake_env, monkeypatch):
    monkeypatch.setenv("UPDATEDECK_HOST_EXEC", "1")
    argv = launch_handoff(make_update())
    assert argv == ["flatpak-spawn", "--host", "gnome-software", "--details-pkg=firefox"]
    deadline = time.time() + 5
    while time.time() < deadline and not fake_env.argv_for("flatpak-spawn"):
        time.sleep(0.02)
    assert fake_env.argv_for("flatpak-spawn") == [
        ["--host", "gnome-software", "--details-pkg=firefox"]
    ]
    while time.time() < deadline and not fake_env.argv_for("gnome-software"):
        time.sleep(0.02)
    assert fake_env.argv_for("gnome-software") == [["--details-pkg=firefox"]]