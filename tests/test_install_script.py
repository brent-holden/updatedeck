from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
APP_ID = "io.github.updatedeck.UpdateDeck"


def installer_env(tmp_path, safe_bin):
    home = tmp_path / "home"
    data = tmp_path / "data"
    config = tmp_path / "config"
    for directory in (home, data, config):
        directory.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "HOME": str(home),
            "XDG_DATA_HOME": str(data),
            "XDG_CONFIG_HOME": str(config),
            # Safe utilities only; the logging fakes come first.
            "PATH": os.pathsep.join(
                [str(PROJECT / "tests" / "fakebin"), str(safe_bin)]
            ),
            "USER": "tester",
        }
    )
    return env, home, data, config


def test_install_and_uninstall_user_local(tmp_path, safe_bin):
    env, home, data, config = installer_env(tmp_path, safe_bin)
    result = subprocess.run(
        ["bash", str(PROJECT / "install.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    launcher = home / ".local" / "bin" / "updatedeck"
    assert launcher.exists()
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o755
    assert (data / "updatedeck" / "updatedeck" / "cli.py").exists()
    assert (data / "applications" / f"{APP_ID}.desktop").exists()
    assert (data / "metainfo" / f"{APP_ID}.metainfo.xml").exists()
    assert (data / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg").exists()
    assert (data / "updatedeck" / "systemd" / "updatedeck.timer").exists()

    version = subprocess.run(
        [str(launcher), "--version"], env=env, capture_output=True, text=True, timeout=30
    )
    assert version.returncode == 0, version.stderr
    assert "UpdateDeck 0.1.0" in version.stdout

    removed = subprocess.run(
        ["bash", str(PROJECT / "install.sh"), "--uninstall"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert removed.returncode == 0, removed.stderr
    assert not launcher.exists()
    assert not (data / "updatedeck").exists()
    assert not (data / "applications" / f"{APP_ID}.desktop").exists()