"""Hermetic GTK smoke test. Run under Xvfb + dbus-run-session, not via pytest."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
FIXTURES = PROJECT / "tests" / "fixtures"
FAKEBIN = PROJECT / "tests" / "fakebin"
SUPPORT = PROJECT / "tests" / "support"

if str(SUPPORT) not in sys.path:
    sys.path.insert(0, str(SUPPORT))

import updatedeck_test_guard  # noqa: E402
from safe_bin import build_safe_bin  # noqa: E402

# This is a test process too: no network, no real host tools, no shell=True.
updatedeck_test_guard.install()
os.environ["UPDATEDECK_TEST_GUARD"] = "1"

if not os.environ.get("DISPLAY"):
    print("GTK smoke requires DISPLAY (run via scripts/gtk-smoke.sh)", file=sys.stderr)
    raise SystemExit(2)

work = Path(tempfile.mkdtemp(prefix="updatedeck-gtk-smoke-"))
for name in ("home", "cache", "config", "data", "state", "runtime"):
    (work / name).mkdir()
(work / "runtime").chmod(0o700)
safe_bin = build_safe_bin(work / "safe-bin")
pythonpath = [str(SUPPORT), str(PROJECT)]
if os.environ.get("PYTHONPATH"):
    pythonpath.append(os.environ["PYTHONPATH"])
os.environ.update(
    {
        "HOME": str(work / "home"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "XDG_CONFIG_HOME": str(work / "config"),
        "XDG_DATA_HOME": str(work / "data"),
        "XDG_STATE_HOME": str(work / "state"),
        "XDG_RUNTIME_DIR": str(work / "runtime"),
        "PATH": os.pathsep.join([str(FAKEBIN), str(safe_bin)]),
        "PYTHONPATH": os.pathsep.join(pythonpath),
        "UPDATEDECK_TEST_GUARD": "1",
        "UPDATEDECK_ARGV_LOG": str(work / "argv.jsonl"),
        "UPDATEDECK_FIXTURES": str(FIXTURES),
        "UPDATEDECK_APPSTREAM_PATHS": str(FIXTURES / "appstream"),
        "UPDATEDECK_APPSTREAM_SYSTEM_DIRS": "",
        "UPDATEDECK_FLATPAK_SYSTEM_DIR": str(work / "no-flatpak-system"),
        "UPDATEDECK_FLATPAK_USER_DIR": str(work / "no-flatpak-user"),
        "UPDATEDECK_DNF_CACHE_DIRS": "",
        "GSETTINGS_BACKEND": "memory",
        "GTK_A11Y": "none",
        "NO_AT_BRIDGE": "1",
        "LC_ALL": "C",
        "LANG": "C",
    }
)
for variable in list(os.environ):
    if variable.startswith("FAKE_"):
        del os.environ[variable]
os.environ["FAKE_FLATPAK_REMOTE_FAIL"] = "debug-origin"

sys.path.insert(0, str(PROJECT))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk

from updatedeck import APP_ID
from updatedeck.cache import save_check
from updatedeck.model import STATUS_ERROR, STATUS_OK, STATUS_PARTIAL, SourceResult, Update, build_check_payload
from updatedeck.ui.application import UpdateDeckApplication
from updatedeck.ui.window import UpdateDeckWindow


def pump(seconds: float = 0.0) -> None:
    deadline = time.monotonic() + seconds
    while True:
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)
        if time.monotonic() >= deadline:
            return
        time.sleep(0.01)


def wait_until(predicate, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pump(0.05)
        if predicate():
            return True
    return predicate()


payload = build_check_payload(
    [
        SourceResult(
            source="dnf",
            status=STATUS_OK,
            checked_at="2026-12-18T10:00:00+00:00",
            updates=[
                Update(
                    source="dnf",
                    package="firefox",
                    name="Firefox",
                    installed_version="132.0-1.fc45",
                    candidate_version="133.0-1.fc45",
                    arch="x86_64",
                )
            ],
        ),
        SourceResult(
            source="flatpak",
            status=STATUS_PARTIAL,
            checked_at="2026-12-18T10:00:00+00:00",
            error="system/debug-origin: cached summary missing",
            updates=[
                Update(
                    source="flatpak",
                    package="org.gnome.TextEditor",
                    app_id="org.gnome.TextEditor",
                    name="GNOME Text Editor",
                    installed_version="46.0",
                    candidate_version="46.1",
                    arch="x86_64",
                    branch="stable",
                    installation="system",
                    remote="flathub",
                )
            ],
        ),
        SourceResult(
            source="appimage",
            status="unavailable",
            checked_at="2026-12-18T10:00:00+00:00",
            error="Gear Lever is not installed",
        ),
    ]
)
save_check(payload)

app = UpdateDeckApplication()
app.register(None)
window = UpdateDeckWindow(application=app)
window.present()
pump(0.2)

assert len(window.updates) == 2, window.updates
assert window.banner.get_revealed() is True
assert "debug-origin" in window.banner.get_title()
window.show_error_details()
pump(0.1)

window.filter_dropdown.set_selected(1)  # RPM
pump(0.1)
assert len(window.filtered) == 1
assert all(update.source == "dnf" for update in window.filtered)

window.listbox.select_row(window.listbox.get_row_at_index(0))
pump(0.2)
assert window.details.current_update is not None
assert window.details.current_update.package == "firefox"
assert window.details.notes_heading.get_text() == "Release notes"
assert "Candidate notes with a link" in window.details.notes_label.get_text()
assert window.details.open_button.get_sensitive() is True

window.refresh()
assert wait_until(lambda: not window._refreshing), "refresh did not finish"
pump(0.2)
assert len(window.updates) == 6, [update.identity() for update in window.updates]
assert window.banner.get_revealed() is True

window.filter_dropdown.set_selected(0)  # all
pump(0.1)
assert len(window.filtered) == 6

window.listbox.select_row(window.listbox.get_row_at_index(0))
pump(0.1)
assert window.details.current_update.source == "dnf"
window.details.open_button.emit("clicked")
assert wait_until(lambda: (work / "argv.jsonl").exists() and "gnome-software" in (work / "argv.jsonl").read_text())
argv_log = (work / "argv.jsonl").read_text()
assert '"--details-pkg=claude-code"' in argv_log, argv_log

window.destroy()
pump(0.1)
print(f"GTK_SMOKE_OK app_id={APP_ID} updates={len(window.updates)} banner={window.banner.get_revealed()}")