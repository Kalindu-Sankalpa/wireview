"""GTK desktop interface. Run with --demo to preview with labeled sample data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import math
from pathlib import Path
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .protocol import request
from .ranges import RANGES, history_horizon
from .demo import Demo
from .app_list import AppTable
from .formatting import size
from .map_geometry import MapCamera, connection_arc, system_origin
from .motion_tabs import MotionTabs
from .styles import draw_palette, gray, theme_css
from .timeline import LIVE_BUFFER, MAX_EDGE_HOLD, LiveClock, Playhead, fade_progress, time_ticks, traffic_curves

SECTIONS = (
    ("Overview", "Traffic", "utilities-system-monitor-symbolic"),
    ("Applications", "Apps", "view-app-grid-symbolic"),
    ("Firewall", "Firewall", "security-high-symbolic"),
    ("Activity", "Activity", "document-open-recent-symbolic"),
    ("Devices", "Devices", "network-workgroup-symbolic"),
    ("Resources", "Hardware", "computer-symbolic"),
)
TRAFFIC_MODES = (
    ("Timeline", "Graph", "power-profile-performance-symbolic"),
    ("Breakdown", "Breakdown", "view-list-symbolic"),
    ("Map", "Map", "web-browser-symbolic"),
)


def box(vertical=False, spacing=0):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                   spacing=spacing)


def label(text, css=None):
    widget = Gtk.Label(label=text, xalign=0)
    if css:
        widget.add_css_class(css)
    return widget


def button(text, handler, css=None):
    widget = Gtk.Button(label=text)
    if css:
        widget.add_css_class(css)
    widget.connect("clicked", handler)
    return widget


def icon_label(text, icon):
    content = box(False, 6)
    image = Gtk.Image.new_from_icon_name(icon)
    image.set_pixel_size(16)
    content.append(image)
    content.append(label(text))
    return content


def child_list(widget):
    while (child := widget.get_first_child()) is not None:
        widget.remove(child)


def list_area():
    view = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
    scroll.set_child(view)
    scroll.set_min_content_height(100)
    scroll.set_vexpand(True)
    return view, scroll


class Dashboard(Gtk.Application):
    def __init__(self, demo):
        super().__init__(application_id="io.wireview.DesktopDemo" if demo else "io.wireview.Desktop")
        self.call = Demo() if demo else request
        self.demo = demo
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.data = None
        self.preferences_path = Path(GLib.get_user_config_dir()) / "wireview" / "desktop.json"
        preferences = self.load_preferences()
        saved_interval = preferences.get("range")
        self.interval = saved_interval if isinstance(saved_interval, str) and saved_interval in RANGES else "5 min"
        self.app_filter = ""
        self.tab = "Overview"
        self.mode = "Timeline"
        self.live_map = False
        self.land = self.load_land()
        self.map_land_path = self.build_land_path()
        self.map_camera = MapCamera()
        self.map_pointer = None
        self.drag_anchor = None
        self.light = preferences.get("light") is True
        self.animations = preferences.get("animations") is not False
        self.default_origin = system_origin()
        self.map_origin = self.default_origin
        saved_origin = preferences.get("map_origin")
        if (isinstance(saved_origin, list) and len(saved_origin) == 2
                and all(type(value) in (int, float) for value in saved_origin)
                and -90 <= saved_origin[0] <= 90 and -180 <= saved_origin[1] <= 180):
            self.map_origin = (*saved_origin, "Custom origin")
        self.offset = 0
        self.history_origin = None
        self.history_at = None
        self.activity_kind = ""
        self.activity_before = None
        self.app_options = {}
        self.last_data_filters = None
        self.status_message = None
        self.search_queries = {}
        self.error = None
        self.pending = False
        self.action_pending = False
        self.row_signature = None
        self.last_poll = 0.
        self.live_clock = None
        self.live_playhead = Playhead()
        self.chart_tick = None
        self.last_chart_frame = None
        self.last_chart_key = None
        self.chart_fade = None
        self.axis_fade = None
        self.curve_source = None
        self.curve_key = None
        self.curve_points = []
        self.curves = {}

    def load_preferences(self):
        if self.demo:
            return {}
        try:
            saved = json.loads(self.preferences_path.read_text())
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_preferences(self):
        if self.demo:
            return
        try:
            self.preferences_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            settings = {"light": self.light, "range": self.interval, "animations": self.animations}
            if self.map_origin != self.default_origin and self.map_origin is not None:
                settings["map_origin"] = list(self.map_origin[:2])
            GLib.file_set_contents(str(self.preferences_path), json.dumps(settings).encode())
        except (OSError, GLib.Error):
            pass

    def do_activate(self):
        if (existing := self.get_active_window()) is not None:
            existing.present()
            return
        self.window = Gtk.ApplicationWindow(application=self, title="Wireview")
        self.window.connect("notify::fullscreened", self.map_fullscreen_changed)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.map_shortcuts)
        self.window.add_controller(keys)
        self.window.set_icon_name("io.wireview.Desktop")
        self.window.set_default_size(1120, 740)
        self.provider = Gtk.CssProvider()
        self.provider.load_from_data(theme_css(self.light, self.motion_enabled()).encode())
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", not self.light)
        Gtk.Settings.get_default().connect("notify::gtk-enable-animations", self.motion_preference_changed)
        Gtk.StyleContext.add_provider_for_display(self.window.get_display(), self.provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        root = box(True)
        topbar = Gtk.HeaderBar()
        topbar.add_css_class("topbar")
        settings = Gtk.Settings.get_default()
        settings.connect("notify::gtk-decoration-layout", self.update_header_layout, topbar)
        self.update_header_layout(settings, None, topbar)
        self.window.set_titlebar(topbar)
        brand = box(False, 6)
        icon = Path(__file__).with_name("io.wireview.Desktop.svg")
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(icon), 26, 26, True)
        brand.append(Gtk.Image.new_from_paintable(Gdk.Texture.new_for_pixbuf(pixbuf)))
        brand.append(label("Wireview"))
        brand.add_css_class("brand")
        topbar.pack_start(brand)
        self.nav_rail = MotionTabs(lambda: self.light, self.motion_enabled)
        topbar.set_title_widget(self.nav_rail)
        self.content = box(True, 9)
        self.content.add_css_class("content")
        self.content.set_vexpand(True)
        root.append(self.content)
        self.title = label(self.tab, "heading")
        self.content.append(self.title)
        self.status_line = box(False, 10)
        self.connection_badge = label("Connecting", "connection")
        self.status_line.append(self.connection_badge)
        self.status = label("", "subtitle")
        self.status.set_wrap(True)
        self.status.set_hexpand(True)
        self.status_line.append(self.status)
        self.content.append(self.status_line)
        self.stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=220 if self.motion_enabled() else 0)
        self.content.append(self.stack)
        self.nav_buttons = {}
        previous = None
        for name, title, icon in SECTIONS:
            toggle = Gtk.ToggleButton(child=icon_label(title, icon))
            toggle.set_tooltip_text(title)
            if previous:
                toggle.set_group(previous)
            previous = toggle
            self.nav_rail.append(toggle)
            toggle.connect("toggled", self.switch, name)
            self.nav_buttons[name] = toggle
        settings_button = Gtk.ToggleButton(icon_name="emblem-system-symbolic", group=previous)
        settings_button.add_css_class("settings-button")
        settings_button.set_tooltip_text("Settings")
        settings_button.update_property([Gtk.AccessibleProperty.LABEL], ["Settings"])
        settings_button.connect("toggled", self.switch, "Settings")
        self.nav_buttons["Settings"] = settings_button
        topbar.pack_end(settings_button)

        overview = box(True, 12)
        self.stack.add_named(overview, "Overview")
        chart_card = box(True, 10)
        chart_card.add_css_class("card")
        bar = Gtk.CenterBox()
        bar.add_css_class("traffic-toolbar")
        bar.set_start_widget(self.build_filter())
        self.mode_rail = MotionTabs(lambda: self.light, self.motion_enabled)
        self.mode_buttons = {}
        previous = None
        for name, title, icon in TRAFFIC_MODES:
            toggle = Gtk.ToggleButton(child=icon_label(title, icon))
            if previous:
                toggle.set_group(previous)
            previous = toggle
            self.mode_rail.append(toggle)
            self.mode_buttons[name] = toggle
        self.mode_buttons[self.mode].set_active(True)
        for name, toggle in self.mode_buttons.items():
            toggle.connect("toggled", self.select_mode, name)
        bar.set_center_widget(self.mode_rail)
        self.range_select = Gtk.DropDown.new_from_strings(list(RANGES))
        self.range_select.set_selected(list(RANGES).index(self.interval))
        self.range_select.set_tooltip_text("Traffic range")
        bar.set_end_widget(self.range_select)
        chart_card.append(bar)
        chart_header = box(False, 14)
        self.chart_caption = label("Computer-wide link totals", "muted")
        self.chart_caption.set_hexpand(True)
        self.chart_caption.set_tooltip_text("The five-minute view buffers incoming samples briefly "
                                             "to keep the line aligned with the live edge.")
        chart_header.append(self.chart_caption)
        self.chart_legend = box(False, 14)
        for text, upload in (("Download", False), ("Upload", True)):
            key = box(False, 6)
            line = Gtk.DrawingArea(content_width=17, content_height=8, valign=Gtk.Align.CENTER)
            line.set_draw_func(self.draw_legend_line, upload)
            key.append(line)
            key.append(label(text, "legend"))
            self.chart_legend.append(key)
        chart_header.append(self.chart_legend)
        chart_card.append(chart_header)
        self.chart = Gtk.DrawingArea(content_height=238, hexpand=True, vexpand=True)
        self.chart.set_draw_func(self.draw)
        self.chart.connect("map", lambda *_: self.sync_graph_motion())
        self.chart.connect("unmap", lambda *_: self.sync_graph_motion())
        pointer = Gtk.EventControllerMotion()
        pointer.connect("motion", self.chart_motion)
        self.chart.add_controller(pointer)
        chart_card.set_vexpand(True)
        self.views = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=190 if self.motion_enabled() else 0)
        self.views.add_named(self.chart, "Timeline")
        self.setup_breakdown()
        self.setup_map()
        chart_card.append(self.views)
        overview.append(chart_card)

        self.apps = self.filtered_view("Applications", "Search applications", False)
        self.firewall = self.filtered_view("Firewall", "Search firewall rules", True)

        alerts = box(True, 14)
        self.stack.add_named(alerts, "Activity")
        activity_search = Gtk.SearchEntry(placeholder_text="Search application, limit, or firewall events")
        activity_search.connect("search-changed", self.search_changed, "Activity")
        activity_search.set_hexpand(True)
        events_bar = box(False, 10)
        events_bar.append(activity_search)
        activity_selector = Gtk.DropDown.new_from_strings(["All events", "New apps", "Usage limits",
                                                          "Firewall"])
        activity_selector.connect("notify::selected", self.select_activity)
        events_bar.append(activity_selector)
        alerts.append(events_bar)
        self.alerts, scroll = list_area()
        self.alerts.add_css_class("data-table")
        alerts.append(scroll)
        pager = box(False, 8)
        pager.set_halign(Gtk.Align.END)
        self.latest_events = button("Latest", lambda *_: self.page_activity(None))
        self.older_events = button("Older", self.older_activity)
        pager.append(self.latest_events)
        pager.append(self.older_events)
        alerts.append(pager)
        devices = box(True, 12)
        devices.append(label("Devices observed on this computer’s network links", "subtitle"))
        self.devices, scroll = list_area()
        devices.append(scroll)
        self.stack.add_named(devices, "Devices")
        resources = box(True, 12)
        meters = box(False, 12)
        self.cpu = self.metric(meters, "CPU", "accent")
        self.memory = self.metric(meters, "Memory", None)
        self.disk = self.metric(meters, "System disk", None)
        resources.append(meters)
        resources.append(label("Temperature sensors", "section"))
        self.temperatures, scroll = list_area()
        resources.append(scroll)
        self.stack.add_named(resources, "Resources")
        self.setup_settings()

        self.footer = self.build_footer()
        root.append(self.footer)
        self.nav_buttons["Overview"].set_active(True)
        self.window.set_child(root)
        self.window.present()
        self.refresh()
        GLib.timeout_add(250, self.poll)

    @staticmethod
    def update_header_layout(settings, _, topbar):
        layout = settings.get_property("gtk-decoration-layout")
        if layout is not None:
            topbar.set_decoration_layout(":".join(
                ",".join(item for item in side.split(",") if item.strip() != "icon")
                for side in layout.split(":")))

    @staticmethod
    def settings_card(title):
        card = box(True, 4)
        card.add_css_class("card")
        heading = label(title, "section")
        heading.set_margin_bottom(6)
        card.append(heading)
        return card

    @staticmethod
    def settings_row(card, title, description, control, *, first=False, caption=None):
        row = box(False, 16)
        row.add_css_class("settings-row")
        if not first:
            row.add_css_class("settings-divider")
        text = box(True, 3)
        text.set_hexpand(True)
        text.append(label(title, "row-title"))
        if caption is None and description:
            caption = label(description, "muted")
        if caption is not None:
            caption.set_wrap(True)
            text.append(caption)
        row.append(text)
        if control is not None:
            control.set_valign(Gtk.Align.CENTER)
            if isinstance(control, (Gtk.Switch, Gtk.DropDown, Gtk.SpinButton)):
                control.update_property([Gtk.AccessibleProperty.LABEL], [title])
            row.append(control)
        card.append(row)

    def setup_settings(self):
        grid = Gtk.Grid(column_homogeneous=True, column_spacing=14, row_spacing=14,
                        valign=Gtk.Align.START)
        appearance = self.settings_card("Appearance")
        self.theme_select = Gtk.DropDown.new_from_strings(["Dark", "Light"])
        self.theme_select.set_selected(int(self.light))
        self.theme_select.connect("notify::selected", self.change_theme)
        self.settings_row(appearance, "Theme", None, self.theme_select, first=True)
        motion = Gtk.Switch(active=self.animations)
        motion.connect("notify::active", self.change_animations)
        self.settings_row(appearance, "Animations", "Animate graphs, tabs, and page changes when "
                          "desktop animations are enabled.", motion)
        grid.attach(appearance, 0, 0, 1, 1)

        notifications = self.settings_card("Desktop notifications")
        self.notification_switches = {}
        self.updating_notifications = False
        for kind, title, detail in (
            ("desktop", "Show notifications", "Activity keeps a record of alerts."),
            ("app", "New applications", "An application uses the network for the first time."),
            ("limit", "Monthly usage limit", "Total traffic reaches your monthly allowance."),
        ):
            toggle = Gtk.Switch(sensitive=False)
            toggle.connect("notify::active", self.change_notification, kind)
            self.notification_switches[kind] = toggle
            self.settings_row(notifications, title, detail, toggle, first=kind == "desktop")
        grid.attach(notifications, 1, 0, 1, 1)

        traffic = self.settings_card("Traffic and map")
        self.settings_range = Gtk.DropDown.new_from_strings(list(RANGES))
        self.settings_range.set_selected(list(RANGES).index(self.interval))
        self.settings_range.connect("notify::selected", self.select_range)
        self.range_select.connect("notify::selected", self.select_range)
        self.settings_row(traffic, "Traffic range", "The selected range is remembered when you reopen Wireview.",
                          self.settings_range, first=True)
        origin_actions = box(False, 6)
        origin_actions.append(button("Set on map", self.open_origin_picker))
        self.settings_origin_reset = button("Use time zone", self.restore_map_origin)
        origin_actions.append(self.settings_origin_reset)
        self.settings_origin = label("", "muted")
        self.settings_row(traffic, "Map origin", None, origin_actions, caption=self.settings_origin)
        self.update_origin_caption()
        self.settings_row(traffic, "Traffic history", "Minute totals are kept for 90 days.", None)
        firewall = button("Open firewall", lambda *_: self.nav_buttons["Firewall"].set_active(True))
        self.settings_row(traffic, "Application blocks", "Manage saved block rules.", firewall)
        grid.attach(traffic, 0, 1, 1, 1)

        budget = self.settings_card("Monthly allowance")
        self.limit = Gtk.SpinButton.new_with_range(0, 10_000_000, 1)
        self.limit.set_digits(2)
        self.settings_row(budget, "Limit (GB)", "Counts uploads and downloads on Internet and local networks. "
                          "Set to 0 to disable the allowance.", self.limit, first=True)
        self.reset = Gtk.SpinButton.new_with_range(1, 31, 1)
        self.settings_row(budget, "Monthly reset day", "Shorter months reset on their last day.", self.reset)
        self.usage_label = label("Waiting for usage data", "muted")
        self.save_button = button("Save allowance", self.save_budget, "suggested-action")
        self.settings_row(budget, "Current billing cycle", None, self.save_button, caption=self.usage_label)
        self.last_budget = None
        grid.attach(budget, 1, 1, 1, 1)

        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=grid)
        self.stack.add_named(scroll, "Settings")

    def update_notification_controls(self, preferences):
        self.updating_notifications = True
        for kind, toggle in self.notification_switches.items():
            if preferences and not self.action_pending:
                toggle.set_active(preferences[kind])
            toggle.set_sensitive(bool(preferences) and not self.action_pending
                                 and (kind == "desktop" or preferences["desktop"]))
        self.updating_notifications = False

    def change_notification(self, toggle, _, kind):
        if not self.updating_notifications:
            self.mutate("notification", kind=kind, enabled=toggle.get_active())

    def build_filter(self):
        filter_content = icon_label("Filter", "view-filter-symbolic")
        self.filter_label = filter_content.get_last_child()
        self.filter_label.set_max_width_chars(18)
        self.filter_label.set_ellipsize(3)
        self.filter_button = Gtk.MenuButton(child=filter_content)
        self.filter_button.set_tooltip_text("Choose which application to show")
        self.filter_popover = Gtk.Popover()
        content = box(True, 8)
        content.set_size_request(250, -1)
        self.filter_search = Gtk.SearchEntry(placeholder_text="Filter by application")
        self.filter_search.connect("search-changed", lambda *_: self.fill_filter())
        content.append(self.filter_search)
        content.append(button("All traffic", self.clear))
        self.filter_rows, scroll = list_area()
        scroll.set_max_content_height(220)
        scroll.set_propagate_natural_height(True)
        content.append(scroll)
        self.filter_popover.set_child(content)
        self.filter_popover.connect("notify::visible", lambda *_: self.fill_filter())
        self.filter_button.set_popover(self.filter_popover)
        return self.filter_button

    def fill_filter(self):
        if not self.filter_popover.get_visible():
            return
        query = self.filter_search.get_text().strip().casefold()
        apps = (self.data or {}).get("apps", [])
        child_list(self.filter_rows)
        matches = [item for item in apps if query in (item["name"] + " " + item["path"]).casefold()]
        for app in matches[:100]:
            action = button(app["name"], lambda widget, name=app["id"]: self.inspect(widget, name))
            self.filter_rows.append(action)
        if not matches:
            self.filter_rows.append(label("No matching applications", "muted"))

    def build_footer(self):
        footer = box(True, 8)
        footer.add_css_class("traffic-footer")
        numbers = box(False, 16)
        self.rx, self.rx_rate = self.direction(numbers, "Download", "go-down-symbolic", "download")
        self.tx, self.tx_rate = self.direction(numbers, "Upload", "go-up-symbolic", "upload")
        totals = box(True, 4)
        totals.set_hexpand(True)
        self.range_title = label("Selected range", "chip")
        self.total = label("—", "total")
        self.month = label("—", "muted")
        totals.append(self.range_title)
        totals.append(self.total)
        totals.append(self.month)
        numbers.append(totals)
        network = Gtk.Grid(column_spacing=10, row_spacing=5, hexpand=True, valign=Gtk.Align.CENTER)
        network.add_css_class("summary-network")
        network.set_tooltip_text("LAN and WAN are estimated from observed socket destinations. "
                                 "Link totals measure a different set of traffic.")
        self.scope_rows = {}
        for row, (scope, name) in enumerate((("Local", "LAN"), ("Internet", "WAN"))):
            network.attach(label(name, "chip"), 0, row, 1, 1)
            amount = label("—")
            amount.set_width_chars(10)
            network.attach(amount, 1, row, 1, 1)
            track = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
            track.set_size_request(100, -1)
            network.attach(track, 2, row, 1, 1)
            self.scope_rows[scope] = (amount, track)
        numbers.append(network)
        footer.append(numbers)

        self.navigator = Gtk.DrawingArea(content_height=28, hexpand=True)
        self.navigator.set_tooltip_text("Click the preview or drag the history slider to browse traffic")
        self.navigator.set_draw_func(self.draw_navigator)
        click = Gtk.GestureClick()
        click.connect("released", self.navigate_at)
        self.navigator.add_controller(click)
        footer.append(self.navigator)
        bar = box(False, 12)
        self.history_position = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1000, 1)
        self.history_position.set_hexpand(True)
        self.history_position.set_inverted(True)
        self.history_position.set_tooltip_text("Move left to browse older traffic")
        self.history_position.connect("value-changed", self.scrub)
        self.history_label = label("Live", "muted")
        self.history_label.set_width_chars(15)
        self.history_label.set_xalign(1)
        bar.append(label("History", "chip"))
        bar.append(self.history_position)
        bar.append(self.history_label)
        bar.append(button("Now", lambda *_: self.history_position.set_value(0)))
        footer.append(bar)
        return footer

    @staticmethod
    def direction(parent, title, icon, color):
        cell = box(True, 4)
        cell.set_hexpand(True)
        heading = icon_label(title, icon)
        heading.add_css_class(color)
        amount = label("—", "direction-value")
        speed = label("—", "muted")
        cell.append(heading)
        cell.append(amount)
        cell.append(speed)
        parent.append(cell)
        return amount, speed

    @staticmethod
    def load_land():
        try:
            data = json.loads(Path(__file__).with_name("world.geojson").read_text())
            rings = []
            for feature in data["features"]:
                geometry = feature["geometry"]
                polygons = (geometry["coordinates"] if geometry["type"] == "MultiPolygon"
                            else [geometry["coordinates"]])
                rings.extend(polygon[0] for polygon in polygons if polygon)
            return rings
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def build_land_path(self):
        surface = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        cr = cairo.Context(surface)
        for ring in self.land:
            cr.move_to(*ring[0])
            for point in ring[1:]:
                cr.line_to(*point)
            cr.close_path()
        return cr.copy_path()

    def setup_breakdown(self):
        grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        grid.add_css_class("breakdown")
        self.breakdowns = {}
        for i, (key, title) in enumerate((
            ("apps", "Applications"), ("hosts", "Destination IPs"),
            ("types", "Traffic types"), ("countries", "Countries"),
        )):
            card = box(True, 9)
            card.add_css_class("card")
            card.append(label(title, "section"))
            rows = box(True, 8)
            card.append(rows)
            self.breakdowns[key] = rows
            grid.attach(card, i % 2, i // 2, 1, 1)
        scope = box(True, 9)
        scope.add_css_class("card")
        scope.append(label("Traffic by destination", "section"))
        self.breakdowns["scopes"] = box(True, 8)
        scope.append(self.breakdowns["scopes"])
        grid.attach(scope, 0, 2, 2, 1)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(grid)
        self.views.add_named(scroll, "Breakdown")

    def setup_map(self):
        wrapper = box(True, 8)
        controls = box(False, 8)
        self.map_caption = label("Approximate IP locations", "muted")
        self.map_caption.set_hexpand(True)
        self.map_caption.set_wrap(True)
        controls.append(self.map_caption)
        self.live_toggle = Gtk.ToggleButton(label="Recent only")
        self.live_toggle.set_tooltip_text("Show destinations observed in the last 30 seconds")
        self.live_toggle.connect("toggled", self.toggle_live_map)
        controls.append(self.live_toggle)
        self.pick_origin = Gtk.ToggleButton(label="Set origin")
        self.pick_origin.set_tooltip_text("Place the origin of geographic links on the map")
        self.pick_origin.connect("toggled", self.origin_mode_changed)
        controls.append(self.pick_origin)
        for text, tip, factor in (("−", "Zoom out", 1 / 1.3), ("+", "Zoom in", 1.3),
                                  ("Reset", "Fill the map and reset the view", None)):
            action = button(text, lambda *_, factor=factor: self.zoom_map(factor))
            action.set_tooltip_text(tip)
            controls.append(action)
        self.fullscreen_button = button("Fullscreen", self.toggle_map_fullscreen)
        self.fullscreen_button.set_tooltip_text("Open the map fullscreen (F11)")
        controls.append(self.fullscreen_button)
        wrapper.append(controls)
        self.map = Gtk.DrawingArea(content_height=250, vexpand=True, hexpand=True)
        self.map.set_draw_func(self.draw_map)
        self.map.set_cursor_from_name("grab")
        self.map.set_tooltip_text("Scroll to zoom at the pointer. Click and drag to pan.")
        self.map_drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        self.map_drag.connect("drag-begin", self.begin_pan)
        self.map_drag.connect("drag-update", self.pan)
        self.map_drag.connect("drag-end", self.end_pan)
        self.map.add_controller(self.map_drag)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self.scroll_map)
        self.map.add_controller(scroll)
        pointer = Gtk.EventControllerMotion()
        pointer.connect("enter", self.move_map_pointer)
        pointer.connect("motion", self.move_map_pointer)
        pointer.connect("leave", self.leave_map)
        self.map.add_controller(pointer)
        origin_click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        origin_click.connect("released", self.place_origin)
        self.map.add_controller(origin_click)
        wrapper.append(self.map)
        foot = box(False, 10)
        self.origin_caption = label("", "muted")
        self.origin_caption.set_hexpand(True)
        self.origin_caption.set_wrap(True)
        foot.append(self.origin_caption)
        self.default_origin_button = button("Use time zone", self.restore_map_origin)
        foot.append(self.default_origin_button)
        self.geo_credit = Gtk.LinkButton.new_with_label("https://db-ip.com/", "IP geolocation by DB-IP")
        self.geo_credit.set_visible(False)
        foot.append(self.geo_credit)
        wrapper.append(foot)
        self.update_origin_caption()
        self.views.add_named(wrapper, "Map")

    def update_origin_caption(self):
        origin = "No origin set"
        if self.map_origin is not None:
            suffix = " · system time zone" if self.map_origin == self.default_origin else ""
            origin = self.map_origin[2] + suffix
        if self.pick_origin.get_active():
            caption = "Click the map to place your origin."
        elif self.map_origin is None:
            caption = "Set an origin to show links to destinations."
        else:
            caption = f"{origin} · Geographic links to approximate destinations"
        self.origin_caption.set_text(caption)
        can_reset = self.default_origin is not None and self.map_origin != self.default_origin
        self.default_origin_button.set_visible(can_reset)
        if hasattr(self, "settings_origin"):
            self.settings_origin.set_text(origin)
            self.settings_origin_reset.set_sensitive(can_reset)

    def open_origin_picker(self, *_):
        self.nav_buttons["Overview"].set_active(True)
        self.mode_buttons["Map"].set_active(True)
        self.pick_origin.set_active(True)

    def origin_mode_changed(self, toggle):
        self.map.set_cursor_from_name("crosshair" if toggle.get_active() else "grab")
        self.update_origin_caption()

    def move_map_pointer(self, _controller, x, y):
        self.map_pointer = x, y

    def leave_map(self, *_):
        self.map_pointer = None

    def place_origin(self, _gesture, _presses, x, y):
        if not self.pick_origin.get_active():
            return
        viewport = self.map_camera.viewport(self.map.get_width(), self.map.get_height())
        lat, lon = viewport.unproject(x, y)
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            self.map_origin = (round(lat, 2), round(lon, 2), "Custom origin")
            self.pick_origin.set_active(False)
            self.map.queue_draw()
            self.save_preferences()

    def restore_map_origin(self, *_):
        self.map_origin = self.default_origin
        self.update_origin_caption()
        self.map.queue_draw()
        self.save_preferences()

    def toggle_map_fullscreen(self, *_):
        if self.window.is_fullscreen():
            self.window.unfullscreen()
        elif self.tab == "Overview" and self.mode == "Map":
            self.window.fullscreen()

    def map_fullscreen_changed(self, window, _):
        expanded = window.is_fullscreen()
        self.footer.set_visible(not expanded and self.tab != "Settings")
        self.status_line.set_visible(not expanded)
        self.fullscreen_button.set_label("Exit fullscreen" if expanded else "Fullscreen")
        self.fullscreen_button.set_tooltip_text("Exit fullscreen (Esc)" if expanded
                                                else "Open the map fullscreen (F11)")
        if expanded:
            self.content.add_css_class("map-expanded")
        else:
            self.content.remove_css_class("map-expanded")

    def map_shortcuts(self, _controller, key, _hardware_key, _modifiers):
        if key == Gdk.KEY_Escape and self.window.is_fullscreen():
            self.window.unfullscreen()
            return True
        if key == Gdk.KEY_F11 and self.tab == "Overview" and self.mode == "Map":
            self.toggle_map_fullscreen()
            return True
        return False

    def filtered_view(self, name, placeholder, firewall):
        wrapper = box(True, 12)
        search = Gtk.SearchEntry(placeholder_text=placeholder)
        search.connect("search-changed", self.search_changed, name)
        search.set_hexpand(True)
        toolbar = box(False, 10)
        toolbar.append(search)
        sort = Gtk.DropDown.new_from_strings(["Most traffic", "Download", "Upload", "Name"])
        sort.connect("notify::selected", lambda *_: self.view_option_changed())
        toolbar.append(sort)
        select = Gtk.ToggleButton(label="Blocked only" if firewall else "With traffic")
        select.connect("toggled", lambda *_: self.view_option_changed())
        toolbar.append(select)
        self.app_options[name] = sort, select
        wrapper.append(toolbar)
        table = AppTable(self.block if firewall else self.inspect, firewall)
        header = box(False, 14)
        header.add_css_class("table-heading")
        app = label("Application", "muted")
        app.set_hexpand(True)
        header.append(app)
        for title in ("Downloaded", "Uploaded"):
            amount = label(title, "muted")
            amount.set_width_chars(11)
            amount.set_xalign(1)
            header.append(amount)
        if firewall:
            state = label("Rule", "muted")
            state.set_width_chars(15)
            header.append(state)
        spacer = Gtk.Box()
        spacer.set_size_request(99, -1)
        header.append(spacer)
        wrapper.append(header)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(table.widget)
        wrapper.append(scroll)
        self.stack.add_named(wrapper, name)
        return table

    def search_changed(self, entry, view):
        self.search_queries[view] = entry.get_text().strip().casefold()
        if view == "Activity":
            self.page_activity(None)
            return
        self.view_option_changed()

    def view_option_changed(self):
        self.row_signature = None
        self.render()

    def select_activity(self, selector, _):
        self.activity_kind = ("", "app", "limit", "firewall")[selector.get_selected()]
        self.page_activity(None)

    def page_activity(self, before):
        self.activity_before = before
        self.refresh()

    def older_activity(self, *_):
        if (before := (self.data or {}).get("activity_next")) is not None:
            self.page_activity(before)

    def change_theme(self, selector, _):
        self.light = selector.get_selected() == 1
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", not self.light)
        self.provider.load_from_data(theme_css(self.light, self.motion_enabled()).encode())
        self.chart.queue_draw()
        self.map.queue_draw()
        self.navigator.queue_draw()
        self.nav_rail.redraw()
        self.mode_rail.redraw()
        self.chart_legend.queue_draw()
        self.save_preferences()

    def change_animations(self, toggle, _):
        self.animations = toggle.get_active()
        self.motion_preference_changed()
        self.save_preferences()

    def motion_preference_changed(self, *_):
        motion = self.motion_enabled()
        self.provider.load_from_data(theme_css(self.light, motion).encode())
        self.stack.set_transition_duration(220 if motion else 0)
        self.views.set_transition_duration(190 if motion else 0)
        self.sync_graph_motion()
        self.chart.queue_draw()
        self.nav_rail.redraw()
        self.mode_rail.redraw()

    def select_mode(self, toggle, name):
        if not toggle.get_active():
            return
        self.mode = name
        if name != "Map" and self.window.is_fullscreen():
            self.window.unfullscreen()
        self.chart_legend.set_visible(name == "Timeline")
        self.views.set_visible_child_name(self.mode)
        self.render()
        self.refresh()

    def draw_legend_line(self, _area, cr, width, height, upload):
        palette = draw_palette(self.light)
        cr.set_source_rgb(*gray(palette.upload if upload else palette.download))
        cr.set_line_width(1.5 if upload else 2.2)
        cr.move_to(0, height / 2)
        cr.line_to(width, height / 2)
        cr.stroke()

    def toggle_live_map(self, toggle):
        self.live_map = toggle.get_active()
        if self.live_map:
            self.history_position.set_value(0)
        self.refresh()

    def scrub(self, slider):
        fraction = slider.get_value() / 1000
        horizon = history_horizon(RANGES[self.interval][0])
        self.offset = int(horizon * fraction)
        if self.offset:
            if self.history_origin is None:
                self.history_origin = int(time.time())
            self.history_at = self.history_origin - self.offset
        else:
            self.history_origin = self.history_at = None
        slider.set_sensitive(bool(horizon))
        if self.offset and self.live_map:
            self.live_toggle.set_active(False)
        self.history_label.set_text("Live" if self.history_at is None else
                                    datetime.fromtimestamp(self.history_at).strftime("%b %d, %H:%M"))
        self.navigator.queue_draw()
        self.render()
        self.refresh()

    def zoom_map(self, factor, pointer=None):
        if factor is None:
            self.map_camera.reset()
        else:
            width, height = self.map.get_width(), self.map.get_height()
            x, y = pointer if pointer is not None else (width / 2, height / 2)
            self.map_camera.zoom_at(width, height, x, y, factor)
        self.map.queue_draw()

    def scroll_map(self, controller, _dx, dy):
        if not dy:
            return False
        wheel = controller.get_unit() == Gdk.ScrollUnit.WHEEL
        units = -.17 * dy if wheel else -.008 * dy
        self.zoom_map(math.exp(max(-.8, min(.8, units))), self.map_pointer)
        return True

    def begin_pan(self, *_):
        if not self.pick_origin.get_active():
            self.drag_anchor = self.map_camera.viewport(self.map.get_width(), self.map.get_height())
            self.map.set_cursor_from_name("grabbing")

    def pan(self, _gesture, dx, dy):
        if self.drag_anchor is None or self.pick_origin.get_active():
            return
        self.map_camera.drag_from(self.drag_anchor, dx, dy)
        self.map.queue_draw()

    def end_pan(self, *_):
        self.drag_anchor = None
        self.map.set_cursor_from_name("crosshair" if self.pick_origin.get_active() else "grab")

    def metric(self, parent, title, color):
        card = box(True, 6)
        card.set_hexpand(True)
        card.add_css_class("card")
        card.append(label(title, color or "muted"))
        value = label("—", "metric")
        card.append(value)
        parent.append(card)
        return value

    def switch(self, toggle, name):
        if toggle.get_active():
            self.tab = name
            if name != "Overview" and self.window.is_fullscreen():
                self.window.unfullscreen()
            self.title.set_text(name)
            self.title.set_visible(name != "Overview")
            self.footer.set_visible(name != "Settings" and not self.window.is_fullscreen())
            self.stack.set_visible_child_name(name)
            self.render()
            self.refresh()

    def select_range(self, dropdown, _):
        index = dropdown.get_selected()
        interval = list(RANGES)[index]
        if interval == self.interval:
            return
        self.interval = interval
        self.range_select.set_selected(index)
        self.settings_range.set_selected(index)
        self.scrub(self.history_position)
        self.save_preferences()

    def clear(self, *_):
        self.app_filter = ""
        self.filter_popover.popdown()
        self.render()
        self.refresh()

    def inspect(self, _, app):
        self.app_filter = app
        self.filter_popover.popdown()
        self.nav_buttons["Overview"].set_active(True)
        self.render()
        self.refresh()

    def refresh(self):
        if self.pending or self.action_pending:
            return True
        self.pending = True
        self.last_poll = time.monotonic()
        filters = self.filters()
        period, app, tab, mode, offset, live, anchor, activity = filters
        wait = self.executor.submit(self.call, "snapshot", range=period, app=app,
                                    details=tab == "Overview" and mode != "Timeline",
                                    offset=offset, at=anchor, live=live, system=tab, summary=True,
                                    **activity)
        wait.add_done_callback(lambda future: GLib.idle_add(self.received, future, filters))
        return True

    def poll(self):
        live_graph = self.tab == "Overview" and self.mode == "Timeline" and self.history_at is None
        cadence = .75 if live_graph and self.interval == "5 min" else 2.
        if time.monotonic() - self.last_poll >= cadence:
            self.refresh()
        return True

    def filters(self):
        activity = ({"activity_kind": self.activity_kind,
                     "activity_search": self.search_queries.get("Activity", ""),
                     "activity_before": self.activity_before} if self.tab == "Activity" else {})
        return (self.interval, self.app_filter, self.tab, self.mode, self.offset, self.live_map,
                self.history_at, activity)

    def received(self, future, filters):
        self.pending = False
        if filters != self.filters():
            self.refresh()
            return False
        try:
            self.data = future.result()
            self.last_data_filters = filters
            self.error = None
            wall, monotonic = time.time(), time.monotonic()
            if self.live_clock is None or abs(self.live_clock.end_at(monotonic) - wall) > 5:
                self.live_clock = LiveClock(wall, monotonic)
                self.live_playhead = Playhead()
        except (OSError, ValueError) as error:
            self.error = f"Service unavailable · {error}"
            self.data = None
        self.render()
        return False

    def mutate(self, operation, **data):
        if self.action_pending:
            return
        self.action_pending = True
        self.status.set_text("Saving…")
        self.save_button.set_sensitive(False)
        self.limit.set_sensitive(False)
        self.reset.set_sensitive(False)
        self.update_notification_controls((self.data or {}).get("notifications"))
        for row in self.firewall.rows.values():
            row.action.set_sensitive(False)
        task = self.executor.submit(self.call, operation, **data)
        task.add_done_callback(lambda future: GLib.idle_add(self.changed, future))

    def changed(self, future):
        self.action_pending = False
        try:
            future.result()
            self.status_message = (time.monotonic() + 4, "Saved")
        except (OSError, ValueError) as exc:
            dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                       buttons=Gtk.ButtonsType.CLOSE, text=str(exc))
            dialog.connect("response", lambda window, _: window.destroy())
            dialog.present()
        self.row_signature = None
        self.refresh()
        return False

    def save_budget(self, *_):
        self.limit.update()
        self.reset.update()
        self.mutate("budget", limit=round(self.limit.get_value() * 10**9),
                    reset=self.reset.get_value_as_int())

    def block(self, _, app, blocked):
        self.mutate("block", app=app, blocked=blocked)

    def view_snapshot(self):
        current = self.filters()
        if self.data is None or self.last_data_filters is None:
            return {}
        measurement = (0, 1, 4, 6)
        if any(current[i] != self.last_data_filters[i] for i in measurement):
            return {}
        return self.data

    def render(self):
        self.sync_graph_motion()
        self.update_notification_controls((self.data or {}).get("notifications"))
        if self.data is None:
            self.set_connection("Offline" if self.error else "Connecting", False)
            self.status.set_text(self.error or "Connecting to the local service…")
            self.update_footer({}, "")
            self.save_button.set_sensitive(False)
            self.limit.set_sensitive(False)
            self.reset.set_sensitive(False)
            self.usage_label.set_text("Waiting for usage data")
            self.older_events.set_sensitive(False)
            self.latest_events.set_sensitive(False)
            for table in (self.apps, self.firewall):
                table.update([], empty="Waiting for the Wireview service")
            for view in (self.alerts, self.devices, self.temperatures):
                child_list(view)
            for value in (self.cpu, self.memory, self.disk):
                value.set_text("—")
            self.map_caption.set_text("Waiting for the Wireview service")
            self.row_signature = None
            self.chart.queue_draw()
            self.map.queue_draw()
            return
        data = self.data
        status = data["status"]
        healthy = bool(status["capture"] and status["filter"] and status["links"]
                       and not (status.get("warning") or status.get("peer_warning")))
        self.set_connection("Demo" if self.demo else ("Live" if healthy else "Limited coverage"),
                            healthy)
        messages = ["Sample traffic and simulated controls"] if self.demo else []
        if status["links"] and not self.demo:
            messages.append("Network links: " + ", ".join(status["links"]))
        if not status["links"]:
            messages.append("No network link totals available")
        for name in ("warning", "filter_warning", "peer_warning"):
            if status.get(name) and status[name] not in messages:
                messages.append(status[name])
        if self.status_message and self.status_message[0] > time.monotonic():
            messages.append(self.status_message[1])
        self.status.set_text("  ·  ".join(messages))
        budget = data["budget"]
        self.save_button.set_sensitive(not self.action_pending)
        self.limit.set_sensitive(not self.action_pending)
        self.reset.set_sensitive(not self.action_pending)
        values = budget["limit"], budget["reset"]
        if values != self.last_budget:
            self.limit.set_value(values[0] / 10**9)
            self.reset.set_value(values[1])
            self.last_budget = values
        description = f'{size(budget["used"])} measured'
        if budget["limit"]:
            description += f' of {size(budget["limit"])}'
        self.usage_label.set_text(description)
        rows = data["apps"]
        selected = next((a["name"] for a in rows if a["id"] == self.app_filter), self.app_filter)
        self.update_footer(self.view_snapshot(), selected)
        self.filter_label.set_text(selected if selected else "Filter")
        self.filter_button.set_tooltip_text(f"Filter: {selected}" if selected
                                            else "Choose which application to show")
        captions = {"Timeline": "Application socket traffic" if selected else "Computer-wide link totals",
                    "Breakdown": "Socket traffic by application and destination",
                    "Map": "Public destination locations"}
        caption = captions[self.mode]
        self.chart_caption.set_text(f"{selected} · {caption.lower()}" if selected else caption)
        query = self.search_queries.get(self.tab, "")
        matching = [item for item in rows if query in (item["name"] + " " + item["path"]).casefold()]
        detail = data.get("details") or {}
        signature = (self.tab, self.mode, self.app_filter, rows, data["saved"], data["active"],
                     status["filter"], data["alerts"], detail, data.get("neighbors"),
                     data.get("resources"), query, data.get("activity_next"), self.action_pending)
        if signature != self.row_signature:
            self.row_signature = signature
            if self.tab == "Overview":
                if self.mode == "Breakdown":
                    self.render_breakdowns([a for a in rows if a["id"] == self.app_filter]
                                           if self.app_filter else rows, detail)
                elif self.mode == "Map":
                    if not detail.get("geo"):
                        summary = "Offline IP location data unavailable."
                    elif not detail.get("points"):
                        summary = "No geolocated destinations for this selection."
                    else:
                        count = len(detail["points"])
                        summary = f"{count} approximate location" + ("s" if count != 1 else "")
                    self.map_caption.set_text(summary)
                    self.geo_credit.set_visible(detail.get("geo_source") == "db-ip")
                    self.map.queue_draw()
            elif self.tab == "Applications":
                self.apps.update(self.sorted_apps(matching))
            elif self.tab == "Firewall":
                self.firewall.update(self.sorted_apps(matching, data["saved"], True),
                                     saved=data["saved"], active=data["active"],
                                     available=status["filter"], pending=self.action_pending)
            elif self.tab == "Activity":
                child_list(self.alerts)
                events = [a for a in data["alerts"]
                          if query in (a["title"] + " " + a["body"] + " " + a["kind"]).casefold()]
                if not events:
                    self.alerts.append(label("No matching events", "muted"))
                for event in events:
                    row = box(True, 4)
                    row.add_css_class("app-row")
                    icon = {"firewall": "security-high-symbolic", "limit": "alarm-symbolic",
                            "app": "view-app-grid-symbolic"}.get(event["kind"],
                                                              "document-open-recent-symbolic")
                    row.append(icon_label(event["title"], icon))
                    stamp = datetime.fromtimestamp(event["time"]).strftime("%b %d, %H:%M")
                    row.append(label(f'{event["body"]}  ·  {stamp}', "muted"))
                    self.alerts.append(row)
                self.older_events.set_sensitive(data.get("activity_next") is not None)
                self.latest_events.set_sensitive(self.activity_before is not None)
            elif self.tab == "Devices":
                neighbors = data.get("neighbors", {})
                child_list(self.devices)
                for device in neighbors.get("rows", []):
                    row = box(True, 5)
                    row.add_css_class("table-row")
                    row.append(label(device["address"], "section"))
                    row.append(label(f'{device["link"]}  ·  {device["mac"]}  ·  {device["state"]}', "muted"))
                    self.devices.append(row)
                if not neighbors.get("rows"):
                    self.devices.append(label("No neighbors observed" if neighbors.get("available")
                                              else "Neighbor information unavailable", "muted"))
            elif self.tab == "Resources":
                readings = data.get("resources", {})
                cpu = readings.get("cpu")
                self.cpu.set_text("—" if cpu is None else f"{cpu:.0f}%")
                for name, widget in (("memory", self.memory), ("disk", self.disk)):
                    value = readings.get(name)
                    widget.set_text(" / ".join(map(size, value)) if value else "—")
                child_list(self.temperatures)
                for sensor in readings.get("temperatures", []):
                    row = box(False, 12)
                    row.add_css_class("table-row")
                    name = label(sensor["name"])
                    name.set_hexpand(True)
                    row.append(name)
                    row.append(label(f'{sensor["celsius"]:.1f} °C', "accent"))
                    self.temperatures.append(row)
                if not readings.get("temperatures"):
                    self.temperatures.append(label("No readable temperature sensors", "muted"))
        self.chart.queue_draw()

    def set_connection(self, title, healthy):
        self.connection_badge.set_text(title)
        if healthy:
            self.connection_badge.add_css_class("online")
        else:
            self.connection_badge.remove_css_class("online")

    def sorted_apps(self, rows, saved=(), firewall=False):
        sort, select = self.app_options["Firewall" if firewall else "Applications"]
        if firewall:
            rows = [row for row in rows if row["path"]
                    and (not select.get_active() or row["id"] in saved)]
        elif select.get_active():
            rows = [row for row in rows if row["rx"] or row["tx"]]
        keys = (lambda row: -row["rx"] - row["tx"], lambda row: -row["rx"],
                lambda row: -row["tx"], lambda row: row["name"].casefold())
        key = keys[sort.get_selected()]
        return sorted(rows, key=lambda row: (key(row), row["name"].casefold(), row["id"]))

    def update_footer(self, data, selected):
        points = data.get("graph", [])
        subtotal_rx = sum(point[1] for point in points)
        subtotal_tx = sum(point[2] for point in points)
        self.rx.set_text(size(subtotal_rx) if points else "—")
        self.tx.set_text(size(subtotal_tx) if points else "—")
        self.total.set_text(size(subtotal_rx + subtotal_tx) if points else "—")
        range_text = f"{self.interval} · {selected}" if selected else f"{self.interval} total"
        self.range_title.set_text(range_text)
        self.range_title.set_ellipsize(3)
        self.range_title.set_max_width_chars(24)
        budget = data.get("budget", {})
        status = data.get("status", {})
        self.month.set_text(f'{size(budget["used"])} this billing cycle'
                            if budget and status.get("links") else "Billing cycle unavailable")
        rate = data.get("rate")
        for index, widget in enumerate((self.rx_rate, self.tx_rate)):
            widget.set_text(size(rate[index]) + "/s" if rate is not None else "—")
        scopes = data.get("scopes", {})
        totals = {scope: sum(values) for scope, values in scopes.items()}
        combined = sum(totals.values())
        has_destinations = bool(totals)
        for scope, (amount, progress) in self.scope_rows.items():
            observed = totals.get(scope, 0)
            amount.set_text(size(observed) if has_destinations else "—")
            progress.set_fraction(observed / combined if combined else 0.)
        self.navigator.queue_draw()

    def render_breakdowns(self, apps, details):
        for key, container in self.breakdowns.items():
            child_list(container)
            rows = apps if key == "apps" else details.get(key, [])
            rows = [row for row in rows if row["rx"] or row["tx"]][:8]
            maximum = max((row["rx"] + row["tx"] for row in rows), default=1)
            if not rows:
                container.append(label("No measurements in this range", "muted"))
            for item in rows:
                record = box(True, 3)
                line = box(False, 8)
                name = label(item["name"])
                name.set_ellipsize(3)
                name.set_hexpand(True)
                line.append(name)
                received, sent = item["rx"], item["tx"]
                line.append(label("↓ " + size(received), "download"))
                line.append(label("↑ " + size(sent), "upload"))
                record.append(line)
                meter = Gtk.ProgressBar(fraction=(received + sent) / maximum)
                meter.set_tooltip_text("Combined upload and download relative to the largest row")
                record.append(meter)
                container.append(record)

    def draw_map(self, area, cr, width, height):
        palette = draw_palette(self.light)
        cr.set_source_rgb(*gray(palette.ocean))
        cr.paint()
        viewport = self.map_camera.viewport(width, height)
        project = viewport.project

        cr.set_line_width(1)
        cr.set_source_rgba(*gray(.53), .22)
        for lon in range(-180, 181, 30):
            cr.move_to(*project(-84, lon))
            cr.line_to(*project(84, lon))
        for lat in range(-60, 61, 30):
            cr.move_to(*project(lat, -180))
            cr.line_to(*project(lat, 180))
        cr.stroke()
        cr.set_source_rgb(*gray(palette.land))
        cr.save()
        cr.translate(*project(0, 0))
        cr.scale(viewport.scale, -viewport.scale)
        cr.append_path(self.map_land_path)
        cr.fill()
        cr.restore()

        points = (self.view_snapshot().get("details") or {}).get("points", [])
        biggest = max((p["rx"] + p["tx"] for p in points), default=1)
        if self.map_origin is not None:
            origin = project(*self.map_origin[:2])
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            for point in points:
                weight = math.sqrt((point["rx"] + point["tx"]) / biggest)
                endpoint = project(point["lat"], point["lon"])
                arc = connection_arc(origin, endpoint, max_lift=34 * viewport.scale)
                if not arc:
                    continue
                cr.set_source_rgba(*gray(palette.marker), .40 + .39 * weight)
                cr.set_line_width(1.1 + .9 * weight)
                cr.move_to(*origin)
                incoming, outgoing, target = arc
                cr.curve_to(*incoming, *outgoing, *target)
                cr.stroke()
            x, y = origin
            cr.new_sub_path()
            cr.arc(x, y, 5, 0, 2 * math.pi)
            cr.set_source_rgb(*gray(palette.download))
            cr.fill_preserve()
            cr.set_source_rgb(*gray(palette.ocean))
            cr.set_line_width(1.5)
            cr.stroke()
        cr.set_font_size(11)
        labeled = []
        for point in points:
            x, y = project(point["lat"], point["lon"])
            radius = 4 + 10 * math.sqrt((point["rx"] + point["tx"]) / biggest)
            cr.new_sub_path()
            cr.arc(x, y, radius, 0, 2 * math.pi)
            cr.set_source_rgba(*gray(palette.marker), .42)
            cr.fill_preserve()
            cr.set_source_rgb(*gray(palette.download))
            cr.stroke()
            if len(labeled) < 6 and all(math.hypot(x - px, y - py) > 70 for px, py in labeled):
                cr.move_to(x + radius + 4, y + 4)
                cr.show_text(point["name"])
                labeled.append((x, y))

    def chart_motion(self, controller, x, _y):
        area = controller.get_widget()
        data = self.view_snapshot()
        points = data.get("graph", [])
        width = area.get_width() - 86
        if not points or self.chart_fade or width <= 0 or not 72 <= x <= 72 + width:
            area.set_tooltip_text(None)
            return
        start, end = self.plot_window(data)
        time_at_pointer = start + (end - start) * (x - 72) / width
        bounds = data.get("graph_bounds")
        sample = None
        if bounds is not None:
            for point, (begin, stop) in zip(points, bounds, strict=True):
                if begin <= time_at_pointer < stop or time_at_pointer == stop == end:
                    sample = (begin, *point[1:])
                    break
        else:
            nearest = min(points, key=lambda point: abs(point[0] - time_at_pointer))
            if abs(nearest[0] - time_at_pointer) <= data["bucket"]:
                sample = nearest
        if sample is None:
            area.set_tooltip_text("No measurements at this time")
            return
        stamp, rx, tx, count = sample
        timestamp = datetime.fromtimestamp(stamp).strftime("%b %d, %H:%M:%S")
        seconds = max(.05, count)
        area.set_tooltip_text(f"{timestamp} · ↓ {size(rx / seconds)}/s · ↑ {size(tx / seconds)}/s")

    def motion_enabled(self):
        return self.animations and Gtk.Settings.get_default().get_property("gtk-enable-animations")

    def animate_chart(self, data):
        return bool(data.get("graph") and data.get("graph_bounds") is None
                    and self.live_clock is not None and self.history_at is None
                    and not data.get("historical") and self.motion_enabled())

    def plot_window(self, data):
        if data.get("graph_bounds") is not None:
            return data["start"], data["now"] + 1
        fine = (self.interval == "5 min" and data["bucket"] <= 2
                and not data.get("historical") and self.history_at is None and data["graph"])
        span = RANGES[self.interval][0]
        if self.animate_chart(data):
            monotonic = time.monotonic()
            end = self.live_clock.end_at(monotonic)
            if fine:
                end = self.live_playhead.advance(end, data["graph"][-1][0], monotonic)
            return end - span, end
        if fine:
            buffered = data["now"] - LIVE_BUFFER
            end = max(buffered - MAX_EDGE_HOLD, min(buffered, data["graph"][-1][0]))
            return end - span, end
        return data["start"], data["now"]

    def sync_graph_motion(self):
        data = self.view_snapshot()
        moving = self.chart.get_mapped() and self.motion_enabled() and (
            self.animate_chart(data) or self.chart_fade is not None)
        if moving and self.chart_tick is None:
            self.chart_tick = self.chart.add_tick_callback(self.tick_graph)
        elif not moving and self.chart_tick is not None:
            self.chart.remove_tick_callback(self.chart_tick)
            self.chart_tick = None

    def tick_graph(self, widget, _clock):
        if self.motion_enabled() and (self.animate_chart(self.view_snapshot()) or self.chart_fade):
            widget.queue_draw()
            return True
        self.chart_tick = None
        return False

    def prepare_curves(self, data):
        points = data["graph"]
        bounds = data.get("graph_bounds")
        key = (self.interval, self.app_filter, self.history_at)
        if self.curve_source is points and self.curve_key == key:
            return
        guard = data.get("graph_lead", [])
        if bounds is None and not guard and self.curve_key == key and self.history_at is None:
            oldest = data["start"]
            # Include enough past samples to cover the buffered left edge too.
            guard = [p for p in self.curve_points if oldest - LIVE_BUFFER - data["bucket"] * 2 <= p[0] < oldest
                     and p[0] < points[0][0]]
        self.curve_key, self.curve_source = key, points
        self.curve_points = guard + points
        self.curves = {direction: traffic_curves(self.curve_points, data["bucket"], direction,
                                                 data.get("graph_gaps", ()), bounds=bounds)
                       for direction in (1, 2)}
        self.curve_maximum = max(1, max(max(rx, tx) / max(.05, samples)
                                      for _, rx, tx, samples in self.curve_points)) * 1.05

    def navigate_at(self, _, _press, x, _y):
        navigator = (self.data or {}).get("navigator", {})
        horizon = history_horizon(RANGES[self.interval][0])
        width = self.navigator.get_width()
        if not navigator or not horizon or width <= 0:
            return
        extent = navigator["end"] - navigator["start"]
        offset = max(0., min(horizon, (1 - x / width) * extent))
        self.history_origin = navigator["end"]
        self.history_position.set_value(round(1000 * offset / horizon))

    def draw_navigator(self, _area, cr, width, height):
        palette = draw_palette(self.light)
        cr.set_source_rgb(*gray(palette.track))
        cr.paint()
        navigator = (self.data or {}).get("navigator", {})
        if not navigator:
            return
        start, end = navigator["start"], navigator["end"]
        extent = max(1, end - start)
        points = navigator["graph"]
        if points:
            highest = max(1, max(p[1] + p[2] for p in points))
            band = max(1., width * navigator["bucket"] / extent)
            for point in points:
                x = width * (point[0] - start) / extent
                bottom = height - 2
                for value, color in ((point[1], palette.download), (point[2], palette.upload)):
                    level = (height - 4) * value / highest
                    cr.set_source_rgba(*gray(color), .65)
                    cr.rectangle(x, bottom - level, band, level)
                    cr.fill()
                    bottom -= level
        span = RANGES[self.interval][0]
        end_at = self.history_at if self.history_at is not None else end
        right = min(width, max(0, width * (end_at - start) / extent))
        left = max(0, min(right - 4, right - width * span / extent))
        cr.set_source_rgba(*gray(palette.download), .12)
        cr.rectangle(left, 0, right - left, height)
        cr.fill_preserve()
        cr.set_source_rgba(*gray(palette.download), .78)
        cr.set_line_width(1.5)
        cr.stroke()

    def draw(self, area, cr, width, height):
        data = self.view_snapshot()
        waiting = not data and self.data is not None and self.motion_enabled()
        key = self.interval, self.app_filter
        now = time.monotonic()
        if self.data is None:
            self.last_chart_frame = self.last_chart_key = self.chart_fade = self.axis_fade = None
        # Keep the last plot visible until the selected range is ready.
        frame = self.last_chart_frame if waiting else None
        if data.get("graph"):
            self.prepare_curves(data)
            start, end = self.plot_window(data)
            frame = start, end, self.chart_scale(key, now, data), self.curves
        if (data and self.motion_enabled() and self.last_chart_frame is not None
                and self.last_chart_key != key):
            previous = self.last_chart_frame
            if self.chart_fade and fade_progress(self.chart_fade[1], now) < .5:
                previous = self.chart_fade[0]
            self.chart_fade = previous, now
            self.sync_graph_motion()
        if not waiting:
            self.last_chart_key, self.last_chart_frame = key, frame
        if self.chart_fade and self.motion_enabled():
            previous, started = self.chart_fade
            progress = fade_progress(started, now)
            if progress < 1.:
                for layer, alpha in ((previous, 1 - progress), (frame, progress)):
                    if alpha > 0:
                        cr.push_group()
                        self.draw_chart_frame(cr, width, height, layer)
                        cr.pop_group_to_source()
                        cr.paint_with_alpha(alpha)
                return
        self.chart_fade = None
        self.draw_chart_frame(cr, width, height, frame)

    def chart_scale(self, key, now, data):
        maximum = self.curve_maximum
        if self.last_chart_frame is None or self.last_chart_key != key or not self.animate_chart(data):
            self.axis_fade = None
            return maximum
        previous = self.last_chart_frame[2]
        if self.axis_fade is None and abs(maximum - previous) > previous * .04:
            self.axis_fade = previous, maximum, now
        elif self.axis_fade is not None and maximum != self.axis_fade[1]:
            self.axis_fade = previous, maximum, now
        if self.axis_fade is not None:
            start, end, began = self.axis_fade
            progress = fade_progress(began, now)
            if progress != 1.:
                return start + (end - start) * progress
            self.axis_fade = None
            return maximum
        return max(maximum, previous)

    def draw_chart_frame(self, cr, width, height, frame):
        left, right, top, bottom = 72, width - 14, 18, height - 30
        if right <= left or bottom <= top:
            return
        palette = draw_palette(self.light)
        cr.set_font_size(11)
        if frame is None:
            cr.set_source_rgb(*gray(palette.ink))
            cr.move_to(left, height / 2)
            cr.show_text("No measurements in this range")
            return
        start, end, maximum, series = frame
        span = max(1, end - start)
        ink = gray(palette.ink)
        grid = gray(palette.rule)
        for i in range(5):
            y = bottom - (bottom - top) * i / 4
            cr.set_source_rgb(*grid)
            cr.move_to(left, y)
            cr.line_to(right, y)
            cr.stroke()
            cr.set_source_rgb(*ink)
            cr.move_to(0, y + 4)
            cr.show_text(size(maximum * i / 4) + "/s")

        def x_pixel(stamp):
            return left + (right - left) * (stamp - start) / span

        def project(point):
            stamp, rate = point
            return x_pixel(stamp), bottom - (bottom - top) * rate / maximum

        cr.save()
        cr.rectangle(left, top, right - left, height - top)
        cr.clip()
        for tick in time_ticks(start, end):
            x = x_pixel(tick)
            cr.set_source_rgba(*grid, .38)
            cr.move_to(x, top)
            cr.line_to(x, bottom)
            cr.stroke()
            caption = datetime.fromtimestamp(tick).strftime("%b %d" if span >= 86400 else "%H:%M")
            half = cr.text_extents(caption).width / 2
            if left + half <= x <= right - half:
                cr.set_source_rgb(*ink)
                cr.move_to(x - half, height - 8)
                cr.show_text(caption)
        cr.restore()
        cr.save()
        cr.rectangle(left, top, right - left, bottom - top + 2)
        cr.clip()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)

        def paint(origin, curves, value, upload):
            color = gray(value)
            first = project(origin)
            if not curves:
                cr.new_path()
                cr.arc(*first, 2, 0, 2 * math.pi)
                cr.set_source_rgb(*color)
                cr.fill()
                return
            cr.new_path()
            cr.move_to(*first)
            for incoming, outgoing, target in curves:
                cr.curve_to(*project(incoming), *project(outgoing), *project(target))
            outline = cr.copy_path()
            cr.line_to(x_pixel(curves[-1][-1][0]), bottom)
            cr.line_to(first[0], bottom)
            cr.close_path()
            fill = cairo.LinearGradient(0, top, 0, bottom)
            fill.add_color_stop_rgba(0, *color, .15 if upload else .26)
            fill.add_color_stop_rgba(1, *color, 0.)
            cr.set_source(fill)
            cr.fill()
            cr.set_source_rgb(*color)
            cr.set_line_width(1.5 if upload else 2.2)
            cr.append_path(outline)
            cr.stroke()

        for index, color in ((1, palette.download), (2, palette.upload)):
            for origin, curves in series[index]:
                paint(origin, curves, color, index == 2)
        cr.restore()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    if not Gtk.init_check():
        parser.exit(1, "Wireview needs an active graphical desktop session.\n")
    raise SystemExit(Dashboard(args.demo).run([]))


if __name__ == "__main__":
    main()
