from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
FIXTURES = PROJECT / "tests" / "fixtures"
FAKEBIN = PROJECT / "tests" / "fakebin"
SUPPORT = PROJECT / "tests" / "support"

if str(SUPPORT) not in sys.path:
    sys.path.insert(0, str(SUPPORT))

import updatedeck_test_guard  # noqa: E402
from safe_bin import build_safe_bin  # noqa: E402

# The pytest process itself is guarded: no IPv4/IPv6 sockets, no shell=True,
# and no real package-manager/desktop commands.
updatedeck_test_guard.install()


@pytest.fixture(scope="session")
def safe_bin(tmp_path_factory):
    """PATH directory with ordinary tools but no package/desktop managers."""

    return build_safe_bin(tmp_path_factory.mktemp("safe-bin"))


@pytest.fixture(autouse=True)
def hermetic_environment(tmp_path, monkeypatch, safe_bin):
    """Isolate every test from the host session, network, and package tools."""

    home = tmp_path / "home"
    cache = tmp_path / "cache"
    config = tmp_path / "config"
    data = tmp_path / "data"
    state = tmp_path / "state"
    runtime = tmp_path / "runtime"
    for directory in (home, cache, config, data, state, runtime):
        directory.mkdir(parents=True, exist_ok=True)
    runtime.chmod(0o700)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv(
        "PATH",
        os.pathsep.join([str(FAKEBIN), str(safe_bin)]),
    )
    pythonpath = [str(SUPPORT), str(PROJECT)]
    if os.environ.get("PYTHONPATH"):
        pythonpath.append(os.environ["PYTHONPATH"])
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(pythonpath))
    monkeypatch.setenv("UPDATEDECK_TEST_GUARD", "1")
    monkeypatch.setenv("GSETTINGS_BACKEND", "memory")
    monkeypatch.setenv("GTK_A11Y", "none")
    monkeypatch.setenv("NO_AT_BRIDGE", "1")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    # Native helpers that ignore the Python socket guard still cannot reach
    # the network: all proxy variables point at a closed local port.
    for variable in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(variable, "http://127.0.0.1:9")
    monkeypatch.setenv("no_proxy", "")
    monkeypatch.setenv("NO_PROXY", "")
    # Never let a test talk to the developer's session bus or display. The
    # headless runner supplies its own private Xvfb/D-Bus and marks itself.
    for variable in ("DBUS_SYSTEM_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS"):
        monkeypatch.delenv(variable, raising=False)
    if os.environ.get("UPDATEDECK_HEADLESS") != "1":
        for variable in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            monkeypatch.delenv(variable, raising=False)


@dataclass
class FakeEnv:
    root: Path
    home: Path
    cache: Path
    config: Path
    data: Path
    state: Path
    argv_log: Path
    fixtures: Path = FIXTURES

    def argv(self) -> list[dict]:
        if not self.argv_log.exists():
            return []
        entries = []
        for line in self.argv_log.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
        return entries

    def argv_for(self, executable: str) -> list[list[str]]:
        return [entry["argv"] for entry in self.argv() if entry["exe"] == executable]

    def run_cli(self, *args: str, extra_env: dict[str, str] | None = None, timeout: int = 60):
        env = os.environ.copy()
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, "-m", "updatedeck", *args],
            cwd=PROJECT,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )


@pytest.fixture
def fake_env(tmp_path, monkeypatch, safe_bin) -> FakeEnv:
    home = tmp_path / "home"
    cache = tmp_path / "cache"
    config = tmp_path / "config"
    data = tmp_path / "data"
    state = tmp_path / "state"
    runtime = tmp_path / "runtime"
    for directory in (home, cache, config, data, state, runtime):
        directory.mkdir(parents=True, exist_ok=True)
    runtime.chmod(0o700)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("PATH", os.pathsep.join([str(FAKEBIN), str(safe_bin)]))
    monkeypatch.setenv("UPDATEDECK_ARGV_LOG", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("UPDATEDECK_FIXTURES", str(FIXTURES))
    monkeypatch.setenv("UPDATEDECK_APPSTREAM_PATHS", "")
    monkeypatch.setenv("UPDATEDECK_APPSTREAM_SYSTEM_DIRS", "")
    monkeypatch.setenv("UPDATEDECK_FLATPAK_SYSTEM_DIR", str(tmp_path / "empty-flatpak-system"))
    monkeypatch.setenv("UPDATEDECK_FLATPAK_USER_DIR", str(tmp_path / "empty-flatpak-user"))
    monkeypatch.setenv("UPDATEDECK_DNF_CACHE_DIRS", "")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    monkeypatch.setenv("GSETTINGS_BACKEND", "memory")
    for variable in (
        "FAKE_DNF_MODE",
        "FAKE_DNF_EXIT",
        "FAKE_DNF_STDERR",
        "FAKE_RPM_MODE",
        "FAKE_FLATPAK_REMOTES_FAIL",
        "FAKE_FLATPAK_LIST_FAIL",
        "FAKE_GEARLEVER_INSTALLED",
        "FAKE_GEARLEVER_VERSION",
        "FAKE_GEARLEVER_MODE",
        "FAKE_SYSTEMCTL_EXIT",
        "FAKE_NOTIFY_EXIT",
    ):
        monkeypatch.delenv(variable, raising=False)
    # One broken remote is the realistic default: it must not hide the others.
    monkeypatch.setenv("FAKE_FLATPAK_REMOTE_FAIL", "debug-origin")
    return FakeEnv(
        root=tmp_path,
        home=home,
        cache=cache,
        config=config,
        data=data,
        state=state,
        argv_log=tmp_path / "argv.jsonl",
    )


@pytest.fixture
def appstream_fixtures() -> Path:
    return FIXTURES / "appstream"


@pytest.fixture
def dnf_fixtures() -> Path:
    return FIXTURES / "dnf"


@pytest.fixture
def flatpak_fixtures() -> Path:
    return FIXTURES / "flatpak"