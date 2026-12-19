"""libadwaita application entry point."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk

from .. import APP_ID, APP_NAME
from .window import UpdateDeckWindow


class UpdateDeckApplication(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self.connect("activate", self.on_activate)

    def on_activate(self, app):
        window = self.props.active_window
        if window is None:
            window = UpdateDeckWindow(application=self)
        window.present()


def run_gui() -> int:
    GLib.set_prgname(APP_ID)
    GLib.set_application_name(APP_NAME)
    Gtk.Window.set_default_icon_name(APP_ID)
    app = UpdateDeckApplication()
    return app.run(None)