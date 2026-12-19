"""The UpdateDeck inbox: source filters, source errors, and release-note details."""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango

from .. import APP_NAME
from ..appstream import load_or_build_index, notes_for_update
from ..cache import load_check
from ..cli import perform_check
from ..handoff import gnome_software_available, handoff_argv, launch_handoff
from ..model import SOURCE_LABELS, STATUS_ERROR, STATUS_PARTIAL, STATUS_UNAVAILABLE, Update, updates_from_payload
from ..util import age_seconds, human_age

FILTER_SOURCES = (None, "dnf", "flatpak", "appimage")
SOURCE_ICONS = {
    "dnf": "package-x-generic-symbolic",
    "flatpak": "application-x-executable-symbolic",
    "appimage": "application-x-executable-symbolic",
}


class DetailsView(Gtk.Box):
    def __init__(self, window: "UpdateDeckWindow"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.window = window
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self.empty = Adw.StatusPage()
        self.empty.set_icon_name("software-update-available-symbolic")
        self.empty.set_title("Select an update")
        self.empty.set_description(
            "Choose an update to see its installed/candidate versions and release notes."
        )
        self.append(self.empty)

        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.content.set_visible(False)
        self.append(self.content)

        self.name_label = Gtk.Label(xalign=0, wrap=True)
        self.name_label.add_css_class("title-1")
        self.content.append(self.name_label)

        self.context_label = Gtk.Label(xalign=0, wrap=True)
        self.context_label.add_css_class("dim-label")
        self.content.append(self.context_label)

        self.summary_label = Gtk.Label(xalign=0, wrap=True)
        self.content.append(self.summary_label)

        self.version_grid = Gtk.Grid(column_spacing=16, row_spacing=6)
        self.version_grid.set_margin_top(8)
        self.version_grid.set_margin_bottom(8)
        self.content.append(self.version_grid)
        self.version_values: dict[str, Gtk.Label] = {}
        for row, key in enumerate(
            (
                "Installed",
                "Candidate",
                "Package / App ID",
                "Architecture",
                "Branch",
                "Repository",
                "Metadata cache",
            )
        ):
            key_label = Gtk.Label(label=f"{key}:", xalign=0)
            key_label.add_css_class("dim-label")
            value_label = Gtk.Label(xalign=0, wrap=True, selectable=True)
            self.version_grid.attach(key_label, 0, row, 1, 1)
            self.version_grid.attach(value_label, 1, row, 1, 1)
            self.version_values[key] = value_label

        self.notes_heading = Gtk.Label(xalign=0)
        self.notes_heading.add_css_class("heading")
        self.content.append(self.notes_heading)

        self.notes_label = Gtk.Label(xalign=0, yalign=0, wrap=True, selectable=True)
        self.notes_label.set_use_markup(False)
        self.content.append(self.notes_label)

        self.open_button = Gtk.Button(label="Open in Software")
        self.open_button.add_css_class("suggested-action")
        self.open_button.set_halign(Gtk.Align.START)
        self.open_button.set_margin_top(12)
        self.open_button.connect("clicked", self.on_open_clicked)
        self.content.append(self.open_button)
        self.current_update: Update | None = None

    def show_empty(self) -> None:
        self.current_update = None
        self.content.set_visible(False)
        self.empty.set_visible(True)

    def show_update(self, update: Update, notes: dict) -> None:
        self.current_update = update
        self.empty.set_visible(False)
        self.content.set_visible(True)
        self.name_label.set_text(update.name)
        self.context_label.set_text(update.context_label())
        self.summary_label.set_text(update.summary or "")
        self.summary_label.set_visible(bool(update.summary))
        source_info = {}
        if self.window.payload:
            source_info = self.window.payload.get("sources", {}).get(update.source, {})
        cache_age = source_info.get("cache_age_seconds")
        values = {
            "Installed": update.installed_version or "Unknown",
            "Candidate": update.candidate_version or "Unknown",
            "Package / App ID": update.app_id or update.package,
            "Architecture": update.arch or "Unknown",
            "Branch": update.branch or "Not applicable",
            "Repository": update.repository or update.remote or "Not applicable",
            "Metadata cache": human_age(cache_age) if cache_age is not None else "Unknown",
        }
        for key, value in values.items():
            self.version_values[key].set_text(value)

        label = notes.get("label") or "Release notes"
        self.notes_heading.set_text(label)
        text = notes.get("text") or ""
        if not text:
            text = "No release notes available."
        if notes.get("url"):
            text = f"{text}\n\nMore information: {notes['url']}"
        self.notes_label.set_text(text)
        if notes.get("version_mismatch"):
            self.notes_heading.add_css_class("warning")
        else:
            self.notes_heading.remove_css_class("warning")

        argv = handoff_argv(update)
        available = argv is not None and gnome_software_available()
        self.open_button.set_sensitive(available)
        if argv is None:
            self.open_button.set_tooltip_text("This source has no GNOME Software handoff")
        elif not gnome_software_available():
            self.open_button.set_tooltip_text("GNOME Software was not found on PATH")
        else:
            self.open_button.set_tooltip_text(" ".join(argv))

    def on_open_clicked(self, _button):
        if self.current_update is None:
            return
        try:
            launch_handoff(self.current_update)
        except (OSError, ValueError) as exc:
            self.window.show_toast(str(exc))


class UpdateDeckWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title(APP_NAME)
        self.set_default_size(980, 680)
        self.updates: list[Update] = []
        self.filtered: list[Update] = []
        self.payload: dict | None = None
        self.index = None
        self._refreshing = False
        self._error_lines: list[str] = []

        self.toast_overlay = Adw.ToastOverlay()
        toolbar = Adw.ToolbarView()

        header = Adw.HeaderBar()
        self.refresh_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.refresh_button.set_tooltip_text("Re-read local package caches (never refreshes repositories)")
        self.refresh_button.connect("clicked", lambda _button: self.refresh())
        header.pack_start(self.refresh_button)
        self.spinner = Gtk.Spinner()
        header.pack_end(self.spinner)
        toolbar.add_top_bar(header)

        self.banner = Adw.Banner()
        self.banner.set_use_markup(False)
        self.banner.set_revealed(False)
        self.banner.set_button_label("Details")
        self.banner.connect("button-clicked", self.show_error_details)
        toolbar.add_top_bar(self.banner)

        filter_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        filter_box.set_margin_top(8)
        filter_box.set_margin_bottom(8)
        filter_box.set_margin_start(12)
        filter_box.set_margin_end(12)
        filter_box.append(Gtk.Label(label="Source:"))
        self.filter_dropdown = Gtk.DropDown.new_from_strings(
            ["All sources", "RPM", "Flatpak", "AppImage"]
        )
        self.filter_dropdown.connect("notify::selected", self.on_filter_changed)
        filter_box.append(self.filter_dropdown)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        filter_box.append(spacer)
        self.count_label = Gtk.Label()
        self.count_label.add_css_class("dim-label")
        filter_box.append(self.count_label)

        self.split = Adw.NavigationSplitView()
        sidebar = Adw.NavigationPage(title="Updates")
        sidebar_toolbar = Adw.ToolbarView()
        sidebar_toolbar.add_top_bar(filter_box)

        self.stack = Gtk.Stack()
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class("navigation-sidebar")
        self.listbox.connect("row-selected", self.on_row_selected)
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.set_child(self.listbox)
        self.scrolled.set_vexpand(True)
        self.stack.add_named(self.scrolled, "list")

        self.empty_status = Adw.StatusPage()
        self.empty_status.set_icon_name("emblem-ok-symbolic")
        self.empty_status.set_title("No updates")
        self.empty_status.set_description("No updates match the selected source.")
        self.stack.add_named(self.empty_status, "empty")
        sidebar_toolbar.set_content(self.stack)
        sidebar.set_child(sidebar_toolbar)

        self.details = DetailsView(self)
        content = Adw.NavigationPage(title="Details")
        content.set_child(self.details)
        self.split.set_sidebar(sidebar)
        self.split.set_content(content)
        toolbar.set_content(self.split)
        self.toast_overlay.set_child(toolbar)
        self.set_content(self.toast_overlay)

        self.load_cached_results()

    # ---- data loading -------------------------------------------------
    def load_cached_results(self) -> None:
        cached = load_check()
        if cached.ok:
            self.payload = cached.payload
            self.updates = updates_from_payload(cached.payload)
            self.refresh_view()
            age = human_age(cached.age_seconds)
            self.empty_status.set_description(
                f"No updates match the selected source. Cache checked {age}."
            )
        elif cached.error:
            self.show_banner(f"Cached results were ignored: {cached.error}")

    def refresh(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        self.refresh_button.set_sensitive(False)
        self.spinner.start()
        thread = threading.Thread(target=self._refresh_worker, daemon=True)
        thread.start()

    def _refresh_worker(self) -> None:
        try:
            payload = perform_check("all", write_cache=True)
            error = None
        except Exception as exc:  # defensive: never show a traceback
            payload = None
            error = f"{type(exc).__name__}: {exc}"
        GLib.idle_add(self._refresh_done, payload, error)

    def _refresh_done(self, payload: dict | None, error: str | None) -> bool:
        self._refreshing = False
        self.refresh_button.set_sensitive(True)
        self.spinner.stop()
        if error is not None or payload is None:
            self.show_toast(f"Update check failed: {error or 'unknown error'}")
            return False
        self.payload = payload
        self.updates = updates_from_payload(payload)
        self.index = None
        self.refresh_view()
        count = len(self.updates)
        self.show_toast(f"{count} update{'s' if count != 1 else ''} found")
        return False

    # ---- view ---------------------------------------------------------
    def on_filter_changed(self, *_args) -> None:
        self.refresh_view()

    def selected_source(self) -> str | None:
        selected = self.filter_dropdown.get_selected()
        if 0 <= selected < len(FILTER_SOURCES):
            return FILTER_SOURCES[selected]
        return None

    def refresh_view(self) -> None:
        source = self.selected_source()
        self.filtered = [update for update in self.updates if source is None or update.source == source]
        while True:
            row = self.listbox.get_first_child()
            if row is None:
                break
            self.listbox.remove(row)
        for update in self.filtered:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(update.name)
            row.set_subtitle(f"{update.context_label()} · {update.version_label()}")
            row.set_activatable(True)
            icon = Gtk.Image.new_from_icon_name(
                SOURCE_ICONS.get(update.source, "software-update-available-symbolic")
            )
            row.add_prefix(icon)
            candidate = Gtk.Label(label=update.candidate_version or "unknown")
            candidate.add_css_class("dim-label")
            candidate.set_ellipsize(Pango.EllipsizeMode.END)
            candidate.set_max_width_chars(24)
            row.add_suffix(candidate)
            self.listbox.append(row)
        age = age_seconds(self.payload.get("generated_at")) if self.payload else None
        if age is None:
            self.count_label.set_text(f"{len(self.filtered)} of {len(self.updates)}")
        else:
            stale = " (stale)" if age > 24 * 3600 else ""
            self.count_label.set_text(
                f"{len(self.filtered)} of {len(self.updates)} · "
                f"checked {human_age(age)}{stale}"
            )
        self.stack.set_visible_child_name("list" if self.filtered else "empty")
        self.update_error_banner()
        if not self.filtered:
            self.details.show_empty()

    def update_error_banner(self) -> None:
        error_lines: list[str] = []
        unavailable_lines: list[str] = []
        if self.payload:
            for source, result in self.payload.get("sources", {}).items():
                label = SOURCE_LABELS.get(source, source)
                line = f"{label}: {result.get('error') or result['status']}"
                if result.get("status") in (STATUS_ERROR, STATUS_PARTIAL):
                    error_lines.append(line)
                elif result.get("status") == STATUS_UNAVAILABLE:
                    unavailable_lines.append(line)
        # Real source failures take priority over optional tools that are
        # simply not installed. The details dialog keeps every diagnostic.
        self._error_lines = error_lines + unavailable_lines
        if error_lines:
            summary = error_lines[0]
            if len(self._error_lines) > 1:
                summary += f" (+{len(self._error_lines) - 1} more)"
            self.show_banner(summary)
        elif unavailable_lines and len(unavailable_lines) == len(
            self.payload.get("sources", {}) if self.payload else {}
        ):
            self.show_banner("No update sources are available.")
        else:
            self.banner.set_revealed(False)

    def show_banner(self, text: str) -> None:
        self.banner.set_title(text)
        self.banner.set_revealed(True)

    def show_error_details(self, _banner=None) -> None:
        body = "\n".join(self._error_lines) if self._error_lines else "No source diagnostics."
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Source diagnostics",
            body=body,
        )
        dialog.set_heading_use_markup(False)
        dialog.set_body_use_markup(False)
        dialog.add_response("close", "Close")
        dialog.set_default_response("close")
        dialog.connect("response", lambda dialog, _response: dialog.destroy())
        dialog.present()

    def on_row_selected(self, _listbox, row) -> None:
        if row is None:
            self.details.show_empty()
            return
        index = row.get_index()
        if index < 0 or index >= len(self.filtered):
            self.details.show_empty()
            return
        update = self.filtered[index]
        try:
            if self.index is None:
                self.index = load_or_build_index()
            notes = notes_for_update(self.index, update)
        except Exception as exc:
            notes = {
                "status": "error",
                "label": "Release notes unavailable",
                "text": f"Could not read AppStream metadata: {exc}",
                "url": None,
                "version_mismatch": False,
            }
        self.details.show_update(update, notes)
        self.split.set_show_content(True)

    def show_toast(self, title: str) -> None:
        toast = Adw.Toast(title=title)
        toast.set_use_markup(False)
        self.toast_overlay.add_toast(toast)