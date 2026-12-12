"""Application table. Rows survive refreshes so controls retain keyboard focus."""
from pathlib import Path

from gi.repository import Gio, Gtk, Pango

from .formatting import size


def text(value="", css=None):
    item = Gtk.Label(label=value, xalign=0, ellipsize=Pango.EllipsizeMode.END)
    if css:
        item.add_css_class(css)
    return item


class AppRow(Gtk.ListBoxRow):
    def __init__(self, application, icon, firewall, action):
        super().__init__(selectable=False, activatable=False)
        self.rank = 0
        self.saved = False
        self.application = application["id"]
        line = Gtk.Box(spacing=14)
        line.add_css_class("app-row")
        image = Gtk.Image.new_from_gicon(icon)
        image.set_pixel_size(22)
        line.append(image)
        identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        identity.append(text(application["name"], "row-title"))
        if application["path"]:
            location = text(application["path"], "muted")
            location.set_tooltip_text(application["path"])
            identity.append(location)
        line.append(identity)
        self.download = text(css="download")
        self.upload = text(css="upload")
        for amount in (self.download, self.upload):
            amount.set_width_chars(11)
            amount.set_xalign(1)
            line.append(amount)
        if firewall:
            self.state = text(css="state-badge")
            self.state.set_width_chars(15)
            line.append(self.state)
        self.action = Gtk.Button()
        self.action.set_size_request(99, -1)
        self.action.connect("clicked", lambda widget: action(widget, self.application, not self.saved)
                            if firewall else action(widget, self.application))
        line.append(self.action)
        self.set_child(line)

    def update(self, application, rank, saved, active, available, pending):
        self.rank = rank
        self.download.set_text(size(application["rx"]))
        self.upload.set_text(size(application["tx"]))
        if hasattr(self, "state"):
            self.saved = saved
            if not available:
                state = "Saved · unverified" if saved else "Unavailable"
            elif active:
                state = "Blocked"
            elif saved:
                state = "Saved · pending"
            else:
                state = "Allowed"
            self.state.set_text(state)
            self.state.remove_css_class("blocked")
            if active and available:
                self.state.add_css_class("blocked")
            title = "Unblock" if saved else "Block"
            if self.action.get_label() != title:
                self.action.set_label(title)
            if saved:
                self.action.remove_css_class("destructive-action")
            else:
                self.action.add_css_class("destructive-action")
            self.action.set_sensitive(available and not pending)
        elif self.action.get_label() != "View":
            self.action.set_label("View")


class AppTable:
    def __init__(self, action, firewall=False):
        self.firewall = firewall
        self.action = action
        self.rows = {}
        self.icons = {}
        for app in Gio.AppInfo.get_all():
            executable = app.get_executable()
            if executable and app.get_icon():
                self.icons.setdefault(Path(executable).name, app.get_icon())
        self.default_icon = Gio.ThemedIcon.new("application-x-executable-symbolic")
        self.widget = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.widget.add_css_class("data-table")
        self.widget.set_sort_func(lambda first, second: first.rank - second.rank)
        self.empty = text("No matching applications", "muted")
        self.empty.set_margin_top(24)
        self.empty.set_margin_bottom(24)
        self.empty.set_halign(Gtk.Align.CENTER)
        self.widget.set_placeholder(self.empty)

    def update(self, applications, *, saved=(), active=(), available=False,
               pending=False, empty="No matching applications"):
        known = {app["id"] for app in applications}
        for identifier in self.rows.keys() - known:
            self.widget.remove(self.rows.pop(identifier))
        self.empty.set_text(empty)
        changed_order = False
        for rank, app in enumerate(applications):
            identifier = app["id"]
            row = self.rows.get(identifier)
            if row is None:
                icon = self.icons.get(Path(app["path"]).name, self.default_icon)
                row = AppRow(app, icon, self.firewall, self.action)
                self.rows[identifier] = row
                row.rank = rank
                self.widget.append(row)
            changed_order |= row.rank != rank
            row.update(app, rank, identifier in saved, identifier in active, available, pending)
        if changed_order:
            self.widget.invalidate_sort()
