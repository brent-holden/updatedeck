from __future__ import annotations

import stat
import sys

from updatedeck.util import atomic_write_json, c_environment, run_command


def test_run_command_never_uses_a_shell(tmp_path):
    marker = tmp_path / "shell-was-used"
    argument = f"$(touch {marker}); echo not-a-shell"
    result = run_command([sys.executable, "-c", "import sys; print(sys.argv[1])", argument])
    assert result.ok, result.stderr
    assert result.stdout.strip() == argument
    assert not marker.exists()


def test_run_command_bounds_output():
    result = run_command(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.write('x' * 200000); sys.stderr.write('y' * 200000)",
        ],
        max_output=1000,
    )
    assert result.truncated is True
    assert len(result.stdout) <= 1000
    assert len(result.stderr) <= 1000


def test_run_command_times_out():
    result = run_command(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        timeout=0.2,
    )
    assert result.timed_out is True
    assert result.returncode == 124


def test_c_environment_forces_c_locale():
    env = c_environment({"EXTRA": "1"})
    assert env["LC_ALL"] == "C"
    assert env["LANG"] == "C"
    assert env["EXTRA"] == "1"


def test_atomic_write_json_permissions(tmp_path):
    path = tmp_path / "nested" / "state.json"
    atomic_write_json(path, {"schema_version": 1})
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700