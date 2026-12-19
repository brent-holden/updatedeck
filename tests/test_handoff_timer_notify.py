from __future__ import annotations

import json
import stat
import time
from pathlib import Path

import pytest

from updatedeck import timer as timer_module
from updatedeck.handoff import handoff_argv, launch_handoff
from updatedeck.model import STATUS_OK, SourceResult, Update, build_check_payload
from updatedeck.notifications import notification_key, send_new_update_notifications
from updatedeck.timer import install_timer, service_unit, timer_unit, uninstall_timer

PROJECT = Path(__file__).resolve().parents[1]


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


def test_handoff_argv_exact():
    assert handoff_argv(make_update()) == ["gnome-software", "--details-pkg=firefox"]
    flatpak = make_update(
        source="flatpak",
        package="org.gnome.TextEditor",
        app_id="org.gnome.TextEditor",
        installation="system",
        remote="flathub",
    )
    assert handoff_argv(flatpak) == ["gnome-software", "--details=org.gnome.TextEditor"]
    appimage = make_update(source="appimage", package="app.AppImage", app_id=None)
    assert handoff_argv(appimage) is None


def test_launch_handoff_uses_fake_gnome_software(fake_env):
    argv = launch_handoff(make_update())
    assert argv == ["gnome-software", "--details-pkg=firefox"]
    deadline = time.time() + 5
    while time.time() < deadline and not fake_env.argv_for("gnome-software"):
        time.sleep(0.02)
    assert fake_env.argv_for("gnome-software") == [["--details-pkg=firefox"]]


def test_launch_handoff_missing_binary(fake_env, monkeypatch, tmp_path):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    with pytest.raises(FileNotFoundError):
        launch_handoff(make_update())


def test_data_units_match_timer_module():
    assert (PROJECT / "data" / "updatedeck.service").read_text() == service_unit()
    assert (PROJECT / "data" / "updatedeck.timer").read_text() == timer_unit("daily")


def test_install_timer_writes_user_units_and_is_idempotent(fake_env):
    first = install_timer("daily", config_home=fake_env.config)
    assert first["status"] == "ok", first
    unit_dir = fake_env.config / "systemd" / "user"
    service = unit_dir / "updatedeck.service"
    timer = unit_dir / "updatedeck.timer"
    assert service.exists() and timer.exists()
    assert stat.S_IMODE(service.stat().st_mode) == 0o600
    assert stat.S_IMODE(timer.stat().st_mode) == 0o600
    assert "check --notify" in service.read_text()
    assert "OnCalendar=daily" in timer.read_text()
    assert fake_env.argv_for("systemctl") == [
        ["--user", "daemon-reload"],
        ["--user", "enable", "--now", "updatedeck.timer"],
    ]

    second = install_timer("daily", config_home=fake_env.config)
    assert second["status"] == "ok"
    assert service.read_text() == service_unit(second["exec_start"])
    assert timer.read_text() == timer_unit("daily")
    assert fake_env.argv_for("systemctl")[-2:] == [
        ["--user", "daemon-reload"],
        ["--user", "enable", "--now", "updatedeck.timer"],
    ]


def test_install_timer_rejects_bad_interval(fake_env):
    result = install_timer("sometimes", config_home=fake_env.config)
    assert result["status"] == "error"


def test_install_timer_systemctl_failure(fake_env, monkeypatch):
    monkeypatch.setenv("FAKE_SYSTEMCTL_EXIT", "1")
    result = install_timer("daily", config_home=fake_env.config)
    assert result["status"] == "error"
    assert "daemon-reload" in result["error"]


def test_uninstall_timer_removes_units(fake_env):
    install_timer("daily", config_home=fake_env.config)
    result = uninstall_timer(config_home=fake_env.config)
    assert result["status"] == "ok", result
    unit_dir = fake_env.config / "systemd" / "user"
    assert not (unit_dir / "updatedeck.service").exists()
    assert not (unit_dir / "updatedeck.timer").exists()
    assert ["--user", "disable", "--now", "updatedeck.timer"] in fake_env.argv_for("systemctl")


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


def test_notifications_dedupe_by_source_identity_candidate(fake_env, tmp_path):
    state_path = tmp_path / "notified.json"
    payload = notification_payload()
    first = send_new_update_notifications(payload, state_path=state_path)
    assert first["status"] == "ok"
    assert first["sent"] is True
    assert first["new"] == 1
    assert state_path.exists()
    assert stat.S_IMODE(state_path.stat().st_mode) == 0o600
    calls = fake_env.argv_for("notify-send")
    assert len(calls) == 1
    assert calls[0][:3] == [
        "--app-name=UpdateDeck",
        "--icon=io.github.updatedeck.UpdateDeck",
        "1 update available",
    ]
    assert "Firefox (RPM) 133.0" in calls[0][3]

    second = send_new_update_notifications(payload, state_path=state_path)
    assert second["sent"] is False
    assert second["reason"] == "no new updates"
    assert len(fake_env.argv_for("notify-send")) == 1


def test_notifications_new_candidate_triggers_again(fake_env, tmp_path):
    state_path = tmp_path / "notified.json"
    payload = notification_payload()
    send_new_update_notifications(payload, state_path=state_path)
    payload["updates"][0]["candidate_version"] = "134.0"
    result = send_new_update_notifications(payload, state_path=state_path)
    assert result["sent"] is True
    assert len(fake_env.argv_for("notify-send")) == 2


def test_notifications_missing_notify_send(fake_env, monkeypatch, tmp_path):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    state_path = tmp_path / "notified.json"
    result = send_new_update_notifications(notification_payload(), state_path=state_path)
    assert result["status"] == "error"
    assert not state_path.exists()


def test_notifications_failure_does_not_mark_seen(fake_env, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_NOTIFY_EXIT", "1")
    state_path = tmp_path / "notified.json"
    result = send_new_update_notifications(notification_payload(), state_path=state_path)
    assert result["status"] == "error"
    assert result["sent"] is False
    assert not state_path.exists()


def test_notification_key_includes_candidate():
    update = make_update()
    assert notification_key(update).endswith(":133.0")
    assert notification_key(update) != notification_key(make_update(candidate_version="134.0"))