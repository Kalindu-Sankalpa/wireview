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
from .service import RANGES, history_horizon
from .store import RETENTION

CSS = """
window { background: #131923; color: #eef2f6; font-family: Sans; }
headerbar.topbar { background: #1b2432; color: #eef2f6; border-bottom: 1px solid #354157;
                   padding: 7px 12px; box-shadow: none; }
.brand { color: #81e8bd; font-size: 18px; font-weight: 800; letter-spacing: -.6px; }
.muted { color: #9eacbc; }
.heading { font-size: 23px; font-weight: 800; letter-spacing: -.6px; }
.subtitle { color: #9eacbc; font-size: 13px; }
.content { padding: 12px 18px; }
.card { background: #1b2432; border: 1px solid #354157; border-radius: 12px; padding: 12px; }
.traffic-toolbar { padding: 3px 0 8px; border-bottom: 1px solid #354157; }
.mode-switch { background: #131923; border-radius: 9px; padding: 3px; }
.traffic-footer { background: #1b2432; border-top: 1px solid #354157; padding: 12px 20px; }
.total { font-size: 22px; font-weight: 800; }
.direction-value { font-size: 17px; font-weight: 750; }
.summary-network { padding-left: 16px; border-left: 1px solid #354157; }
.summary-network progressbar trough { min-height: 5px; background: #303d50; }
.summary-network progressbar progress { min-height: 5px; background: #8e98e9; }
.metric { font-size: 24px; font-weight: 750; }
.section { font-size: 17px; font-weight: 700; }
.status { color: #f4bf79; }
.download { color: #81e8bd; font-weight: 650; }
.upload { color: #a7b4ff; font-weight: 650; }
row { background: transparent; border-bottom: 1px solid #293442; }
list { background: transparent; }
.table-row { padding: 7px 8px; }
.breakdown { padding-right: 6px; }
.chip { font-size: 12px; color: #aebad0; }
.accent { color: #b2a4ff; }
button { border-radius: 8px; min-height: 28px; }
.traffic-footer scale slider { background: #a9bfd8; border-color: #69849f; }
.traffic-footer scale trough { background: #30415a; }
button.nav, button.mode { background: transparent; color: #b6c4d3; border: 0; box-shadow: none;
                         padding: 5px 9px; font-weight: 600; }
button.nav:checked { background: #254248; color: #a0f2da; }
button.mode:checked { background: #2c3850; color: #d9dfff; }
button.nav:hover, button.mode:hover { background: #303b4f; }
button.suggested-action { background: #78ddb0; color: #12271f; }
button.destructive-action { color: #ffabab; }
"""

LIGHT_CSS = """
window { background: #f5f5f0; color: #1b283a; }
headerbar.topbar, .traffic-footer { background: #fffefa; border-color: #c9d2dc; color: #1b283a; }
.traffic-toolbar, .summary-network { border-color: #d4ddeb; }
.mode-switch { background: #ecedf2; }
.summary-network progressbar trough { background: #e2e7ef; }
.summary-network progressbar progress { background: #6659a6; }
.brand, .download { color: #006858; }
.muted, .subtitle, .chip { color: #4d6078; }
.upload, .accent { color: #5744a3; }
.card { background: #fff; border-color: #d4ddeb; }
list, list row, list row image, popover contents { color: #1b283a; }
popover contents { background: #fffefa; border-color: #c9d2dc; }
entry, searchentry, spinbutton {
    background: #fffefa; color: #1b283a; border-color: #aebdce; box-shadow: none;
}
button { background: #f5f6f8; color: #263956; border-color: #b6c4d3; box-shadow: none; }
button:hover { background: #e9edf3; }
button:checked { background: #dfe8f2; color: #263956; }
button.nav, button.mode { color: #35465c; }
button.nav:hover, button.mode:hover { background: #e2e7ef; }
button.nav:checked { background: #d4e8e4; color: #145054; }
button.mode:checked { background: #dadff1; color: #303c70; }
button.destructive-action { background: #f8e9e5; color: #8d3225; border-color: #dfa796; }
button.destructive-action:hover { background: #f3d8d0; }
button.suggested-action { background: #d4e9df; color: #174d3b; border-color: #9ecbb9; }
.traffic-footer scale slider { background: #fff; border-color: #667c9a; }
.traffic-footer scale trough { background: #c9d5e4; }
.status { color: #8d3225; }
row { border-color: #d4ddeb; }
"""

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


def size(number):
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(number) < 1000 or unit == "PB":
            return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}"
        number /= 1000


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


class Demo:
    def __init__(self):
        self.limit, self.reset = 30 * 10**9, 1
        self.blocks = set()

    def __call__(self, operation, **data):
        if operation == "block":
            if data["blocked"]:
                self.blocks.add(data["app"])
            else:
                self.blocks.discard(data["app"])
            return {}
        if operation == "budget":
            self.limit, self.reset = data["limit"], data["reset"]
            return {}
        span, bucket = RANGES[data["range"]]
        now = int(time.time()) - min(data.get("offset", 0), RETENTION - span)
        start = now - span
        graph = []
        names = ["Firefox", "Steam", "Ubuntu Software", "Discord", "System services"]
        for i in range(span // bucket + 1):
            shape = 0.12 + abs(math.sin(i * .14)) * .47 + abs(math.sin(i * .39)) * .12
            burst = math.exp(-((i % 101 - 58) / 15) ** 2) * .50
            scale = .4 if data["app"] else 1
            graph.append([start + i * bucket, int((shape + burst) * 950000 * bucket * scale),
                          int((shape / 2 + burst / 3) * 720000 * bucket * scale), bucket])
        apps = [{"id": name, "name": name, "path": f"/demo/{name.lower().replace(' ', '-')}",
                 "rx": 64_500_000 // (i + 1), "tx": 6_310_000 // (i + 1)}
                for i, name in enumerate(names)]
        example_destinations = [
            ("104.16.133.229", "HTTPS", "United States", 37.77, -122.42, 45_500_000, 6_000_000),
            ("203.0.113.25", "QUIC / HTTPS", "Singapore", 1.35, 103.82, 21_000_000, 2_100_000),
            ("198.51.100.43", "HTTPS", "Germany", 50.11, 8.68, 11_000_000, 990_000),
            ("192.168.1.18", "SMB", "Local network", None, None, 7_100_000, 1_300_000),
            ("192.168.1.1", "DNS", "Local network", None, None, 450_000, 55_000),
        ]
        if data["app"]:
            example_destinations = example_destinations[:2]
        scopes = {}
        for _, _, _, lat, _, rx, tx in example_destinations:
            amounts = scopes.setdefault("Local" if lat is None else "Internet", [0, 0])
            amounts[0] += rx
            amounts[1] += tx
        if data.get("live"):
            example_destinations = example_destinations[:2]
        details = {key: [] for key in ("hosts", "types", "countries", "scopes", "points")}
        for address, protocol, country, lat, lon, rx, tx in example_destinations:
            for key, name in (("hosts", address), ("types", protocol), ("countries", country),
                              ("scopes", "Local" if lat is None else "Internet")):
                row = next((r for r in details[key] if r["name"] == name), None)
                if row:
                    row["rx"] += rx
                    row["tx"] += tx
                else:
                    details[key].append({"name": name, "rx": rx, "tx": tx})
            if lat is not None:
                details["points"].append({"name": country, "lat": lat, "lon": lon, "rx": rx, "tx": tx})
        details["geo"] = True
        navigator_end = now + min(data.get("offset", 0), RETENTION - span)
        navigator_start = navigator_end - history_horizon(span) - span
        step = max(1, (navigator_end - navigator_start) // 120)
        navigator = {"start": navigator_start, "end": navigator_end, "bucket": step,
                     "graph": [[stamp, int((.15 + abs(math.sin(i * .20))) * 750000 * step),
                                int((.10 + abs(math.cos(i * .31))) * 230000 * step), step]
                               for i, stamp in enumerate(range(navigator_start, navigator_end + 1, step))]}
        return {"now": now, "start": start, "bucket": bucket, "graph": graph,
                "apps": apps, "alerts": [{"time": now - 240, "kind": "app",
                                          "title": "New network application", "body": "Firefox"}],
                "budget": {"limit": self.limit, "reset": self.reset, "used": 7800000000},
                "status": {"capture": True, "filter": True, "warning": None, "links": ["Demo"]},
                "saved": sorted(self.blocks), "active": sorted(self.blocks), "details": details,
                "scopes": scopes, "navigator": navigator,
                "neighbors": {"available": True, "rows": [
                    {"address": "192.168.1.1", "link": "wlo1", "mac": "02:00:00:00:01:01",
                     "state": "REACHABLE"},
                    {"address": "192.168.1.18", "link": "wlo1", "mac": "02:00:00:00:01:18",
                     "state": "STALE"},
                ]},
                "resources": {"cpu": 17.5, "memory": [5_650_000_000, 16_000_000_000],
                              "disk": [140_000_000_000, 512_000_000_000],
                              "temperatures": [{"name": "CPU package", "celsius": 46.0}]}}


class Dashboard(Gtk.Application):
    def __init__(self, demo):
        super().__init__(application_id="io.wireview.DesktopDemo" if demo else "io.wireview.Desktop")
        self.call = Demo() if demo else request
        self.demo = demo
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.data = None
        self.interval = "5 min"
        self.app_filter = ""
        self.tab = "Overview"
        self.mode = "Timeline"
        self.live_map = False
        self.land = self.load_land()
        self.map_zoom = 1.
        self.map_shift = (0., 0.)
        self.light = False
        self.offset = 0
        self.search_queries = {}
        self.error = None
        self.pending = False
        self.action_pending = False
        self.row_signature = None

    def do_activate(self):
        if (existing := self.get_active_window()) is not None:
            existing.present()
            return
        self.window = Gtk.ApplicationWindow(application=self, title="Wireview")
        self.window.set_icon_name("io.wireview.Desktop")
        self.window.set_default_size(1120, 740)
        self.provider = Gtk.CssProvider()
        self.provider.load_from_data(CSS.encode())
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
        Gtk.StyleContext.add_provider_for_display(self.window.get_display(), self.provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        root = box(True)
        topbar = Gtk.HeaderBar()
        topbar.add_css_class("topbar")
        self.window.set_titlebar(topbar)
        brand = box(False, 6)
        icon = Path(__file__).with_name("io.wireview.Desktop.svg")
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(icon), 26, 26, True)
        brand.append(Gtk.Image.new_from_paintable(Gdk.Texture.new_for_pixbuf(pixbuf)))
        brand.append(label("Wireview"))
        brand.add_css_class("brand")
        topbar.pack_start(brand)
        nav = box(False, 3)
        topbar.set_title_widget(nav)
        self.content = box(True, 9)
        self.content.add_css_class("content")
        self.content.set_vexpand(True)
        root.append(self.content)
        self.title = label(self.tab, "heading")
        self.content.append(self.title)
        self.status = label("", "subtitle")
        self.status.set_wrap(True)
        self.content.append(self.status)
        self.stack = Gtk.Stack(vexpand=True)
        self.content.append(self.stack)
        self.nav_buttons = {}
        previous = None
        for name, title, icon in SECTIONS:
            toggle = Gtk.ToggleButton(child=icon_label(title, icon))
            toggle.add_css_class("nav")
            toggle.set_tooltip_text(title)
            if previous:
                toggle.set_group(previous)
            previous = toggle
            toggle.connect("toggled", self.switch, name)
            nav.append(toggle)
            self.nav_buttons[name] = toggle
        toggler = Gtk.ToggleButton(icon_name="weather-clear-symbolic")
        toggler.set_tooltip_text("Use light theme")
        toggler.connect("toggled", self.change_theme)
        topbar.pack_end(toggler)

        overview = box(True, 12)
        self.stack.add_named(overview, "Overview")
        chart_card = box(True, 10)
        chart_card.add_css_class("card")
        bar = Gtk.CenterBox()
        bar.add_css_class("traffic-toolbar")
        bar.set_start_widget(self.build_filter())
        modes = box(False, 3)
        modes.add_css_class("mode-switch")
        self.mode_buttons = {}
        previous = None
        for name, title, icon in TRAFFIC_MODES:
            toggle = Gtk.ToggleButton(child=icon_label(title, icon))
            toggle.add_css_class("mode")
            if previous:
                toggle.set_group(previous)
            previous = toggle
            modes.append(toggle)
            self.mode_buttons[name] = toggle
        self.mode_buttons[self.mode].set_active(True)
        for name, toggle in self.mode_buttons.items():
            toggle.connect("toggled", self.select_mode, name)
        bar.set_center_widget(modes)
        dropdown = Gtk.DropDown.new_from_strings(list(RANGES))
        dropdown.connect("notify::selected", self.select_range)
        bar.set_end_widget(dropdown)
        chart_card.append(bar)
        self.chart_caption = label("Computer-wide link totals", "muted")
        chart_card.append(self.chart_caption)
        self.chart = Gtk.DrawingArea(content_height=238, hexpand=True, vexpand=True)
        self.chart.set_draw_func(self.draw)
        pointer = Gtk.EventControllerMotion()
        pointer.connect("motion", self.chart_motion)
        self.chart.add_controller(pointer)
        chart_card.set_vexpand(True)
        self.views = Gtk.Stack(vexpand=True)
        self.views.add_named(self.chart, "Timeline")
        self.setup_breakdown()
        self.setup_map()
        chart_card.append(self.views)
        overview.append(chart_card)

        self.apps = self.filtered_view("Applications", "Search applications")
        self.firewall = self.filtered_view("Firewall", "Search firewall rules")

        alerts = box(True, 14)
        self.stack.add_named(alerts, "Activity")
        budget = box(True, 12)
        budget.add_css_class("card")
        budget.append(label("Monthly network allowance", "section"))
        self.usage_label = label("", "muted")
        budget.append(self.usage_label)
        controls = box(False, 10)
        controls.append(label("Limit (GB)"))
        self.limit = Gtk.SpinButton.new_with_range(0, 10_000_000, 1)
        self.limit.set_digits(2)
        controls.append(self.limit)
        controls.append(label("Reset day"))
        self.reset = Gtk.SpinButton.new_with_range(1, 31, 1)
        controls.append(self.reset)
        self.save_button = button("Save limit", self.save_budget, "suggested-action")
        controls.append(self.save_button)
        budget.append(controls)
        budget.append(label("Internet and local network · upload + download · 0 disables alerts", "muted"))
        alerts.append(budget)
        activity_search = Gtk.SearchEntry(placeholder_text="Search application, limit, or firewall events")
        activity_search.connect("search-changed", self.search_changed, "Activity")
        alerts.append(activity_search)
        self.alerts, scroll = list_area()
        alerts.append(scroll)
        self.last_budget = None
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

        root.append(self.build_footer())
        self.nav_buttons["Overview"].set_active(True)
        self.window.set_child(root)
        self.window.present()
        self.refresh()
        GLib.timeout_add_seconds(2, self.refresh)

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
        controls.append(button("−", lambda *_: self.zoom_map(1 / 1.3)))
        controls.append(button("+", lambda *_: self.zoom_map(1.3)))
        controls.append(button("Reset", lambda *_: self.zoom_map(None)))
        wrapper.append(controls)
        self.map = Gtk.DrawingArea(content_height=250, vexpand=True, hexpand=True)
        self.map.set_draw_func(self.draw_map)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.begin_pan)
        drag.connect("drag-update", self.pan)
        self.map.add_controller(drag)
        wrapper.append(self.map)
        self.views.add_named(wrapper, "Map")

    def filtered_view(self, name, placeholder):
        wrapper = box(True, 12)
        search = Gtk.SearchEntry(placeholder_text=placeholder)
        search.connect("search-changed", self.search_changed, name)
        wrapper.append(search)
        rows, scroll = list_area()
        wrapper.append(scroll)
        self.stack.add_named(wrapper, name)
        return rows

    def search_changed(self, entry, view):
        self.search_queries[view] = entry.get_text().strip().casefold()
        self.row_signature = None
        self.render()

    def change_theme(self, toggle):
        self.light = toggle.get_active()
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", not self.light)
        self.provider.load_from_data((CSS + (LIGHT_CSS if self.light else "")).encode())
        toggle.set_icon_name("weather-clear-night-symbolic" if self.light else "weather-clear-symbolic")
        toggle.set_tooltip_text("Use dark theme" if self.light else "Use light theme")
        self.chart.queue_draw()
        self.map.queue_draw()
        self.navigator.queue_draw()

    def select_mode(self, toggle, name):
        if not toggle.get_active():
            return
        self.mode = name
        self.views.set_visible_child_name(self.mode)
        self.render()
        self.refresh()

    def toggle_live_map(self, toggle):
        self.live_map = toggle.get_active()
        if self.live_map:
            self.history_position.set_value(0)
        self.refresh()

    def scrub(self, slider):
        fraction = slider.get_value() / 1000
        horizon = history_horizon(RANGES[self.interval][0])
        self.offset = int(horizon * fraction)
        slider.set_sensitive(bool(horizon))
        if self.offset and self.live_map:
            self.live_toggle.set_active(False)
        self.history_label.set_text("Live" if not self.offset else
                                    datetime.fromtimestamp(time.time() - self.offset).strftime("%b %d, %H:%M"))
        self.navigator.queue_draw()
        self.refresh()

    def zoom_map(self, factor):
        if factor is None:
            self.map_zoom = 1.
            self.map_shift = (0., 0.)
        else:
            self.map_zoom = min(8., max(1., self.map_zoom * factor))
        self.map.queue_draw()

    def begin_pan(self, *_):
        self.drag_anchor = self.map_shift

    def pan(self, _gesture, dx, dy):
        self.map_shift = (self.drag_anchor[0] + dx, self.drag_anchor[1] + dy)
        self.map.queue_draw()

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
            self.title.set_text(name)
            self.title.set_visible(name != "Overview")
            self.stack.set_visible_child_name(name)
            self.render()
            self.refresh()

    def select_range(self, dropdown, _):
        self.interval = list(RANGES)[dropdown.get_selected()]
        self.scrub(self.history_position)

    def clear(self, *_):
        self.app_filter = ""
        self.filter_popover.popdown()
        self.refresh()

    def inspect(self, _, app):
        self.app_filter = app
        self.filter_popover.popdown()
        self.nav_buttons["Overview"].set_active(True)
        self.refresh()

    def refresh(self):
        if self.pending or self.action_pending:
            return True
        self.pending = True
        filters = self.filters()
        period, app, tab, mode, offset, live = filters
        wait = self.executor.submit(self.call, "snapshot", range=period, app=app,
                                    details=tab == "Overview" and mode != "Timeline",
                                    offset=offset, live=live, system=tab, summary=True)
        wait.add_done_callback(lambda future: GLib.idle_add(self.received, future, filters))
        return True

    def filters(self):
        return (self.interval, self.app_filter, self.tab, self.mode, self.offset, self.live_map)

    def received(self, future, filters):
        self.pending = False
        if filters != self.filters():
            self.refresh()
            return False
        try:
            self.data = future.result()
            self.error = None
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
        task = self.executor.submit(self.call, operation, **data)
        task.add_done_callback(lambda future: GLib.idle_add(self.changed, future))

    def changed(self, future):
        self.action_pending = False
        try:
            future.result()
        except (OSError, ValueError) as exc:
            dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                       buttons=Gtk.ButtonsType.CLOSE, text=str(exc))
            dialog.connect("response", lambda window, _: window.destroy())
            dialog.present()
        self.refresh()
        return False

    def save_budget(self, *_):
        self.mutate("budget", limit=round(self.limit.get_value() * 10**9),
                    reset=self.reset.get_value_as_int())

    def block(self, _, app, blocked):
        self.mutate("block", app=app, blocked=blocked)

    def render(self):
        if self.data is None:
            self.status.set_text(self.error or "Connecting to the local service…")
            self.update_footer({}, "")
            self.save_button.set_sensitive(False)
            for view in (self.apps, self.firewall, self.alerts):
                child_list(view)
            self.row_signature = None
            self.chart.queue_draw()
            self.map.queue_draw()
            return
        data = self.data
        status = data["status"]
        messages = ["Demo · sample traffic and simulated controls"] if self.demo else []
        if status["links"] and not self.demo:
            messages.append("Network links: " + ", ".join(status["links"]))
        if not status["links"]:
            messages.append("No network link totals available")
        for name in ("warning", "filter_warning", "peer_warning"):
            if status.get(name) and status[name] not in messages:
                messages.append(status[name])
        self.status.set_text("  ·  ".join(messages))
        budget = data["budget"]
        self.save_button.set_sensitive(True)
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
        self.update_footer(data, selected)
        self.filter_label.set_text(selected if selected else "Filter")
        self.filter_button.set_tooltip_text(f"Filter: {selected}" if selected
                                            else "Choose which application to show")
        captions = {"Timeline": "Computer-wide link totals",
                    "Breakdown": "Socket traffic by application and destination",
                    "Map": "Public destination locations"}
        caption = captions[self.mode]
        self.chart_caption.set_text(f"{selected} · {caption.lower()}" if selected else caption)
        query = self.search_queries.get(self.tab, "")
        matching = [item for item in rows if query in (item["name"] + " " + item["path"]).casefold()]
        detail = data.get("details") or {}
        signature = (self.tab, self.mode, self.app_filter, rows, data["saved"], data["active"],
                     status["filter"], data["alerts"], detail, data.get("neighbors"),
                     data.get("resources"), query)
        if signature != self.row_signature:
            self.row_signature = signature
            if self.tab == "Overview":
                if self.mode == "Breakdown":
                    self.render_breakdowns([a for a in rows if a["id"] == self.app_filter]
                                           if self.app_filter else rows, detail)
                elif self.mode == "Map":
                    if not detail.get("geo"):
                        summary = "Add an offline GeoIP City database to locate public destinations."
                    elif not detail.get("points"):
                        summary = "No geolocated destinations for this selection."
                    else:
                        count = len(detail["points"])
                        summary = f"{count} approximate location" + ("s" if count != 1 else "")
                    self.map_caption.set_text(summary)
                    self.map.queue_draw()
            elif self.tab == "Applications":
                self.app_rows(self.apps, matching)
            elif self.tab == "Firewall":
                self.app_rows(self.firewall, [a for a in matching if a["path"]], firewall=True)
            elif self.tab == "Activity":
                child_list(self.alerts)
                events = [a for a in data["alerts"]
                          if query in (a["title"] + " " + a["body"] + " " + a["kind"]).casefold()]
                if not events:
                    self.alerts.append(label("No matching events", "muted"))
                for event in events:
                    row = box(True, 4)
                    row.set_margin_top(10)
                    row.set_margin_bottom(10)
                    row.append(label(event["title"]))
                    stamp = datetime.fromtimestamp(event["time"]).strftime("%b %d, %H:%M")
                    row.append(label(f'{event["body"]}  ·  {stamp}', "muted"))
                    self.alerts.append(row)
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
        newest = points[-1] if points else None
        bucket = data.get("bucket", 1)
        fresh = newest and data["now"] - newest[0] <= bucket * 2 and not self.offset
        for index, widget in ((1, self.rx_rate), (2, self.tx_rate)):
            widget.set_text(size(newest[index] / min(bucket, max(1, newest[3]))) + "/s"
                            if fresh else "—")
        scopes = data.get("scopes", {})
        totals = {scope: sum(values) for scope, values in scopes.items()}
        combined = sum(totals.values())
        has_destinations = bool(totals) and bool(status.get("capture"))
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
        cr.set_source_rgb(*((.88, .93, .99) if self.light else (.075, .12, .20)))
        cr.paint()
        scale = min(width / 360, height / 174) * .94 * self.map_zoom
        shift_x, shift_y = self.map_shift

        def project(lat, lon):
            return width / 2 + shift_x + lon * scale, height / 2 + shift_y - (lat - 1) * scale

        cr.set_line_width(1)
        cr.set_source_rgba(.46, .59, .78, .22)
        for lon in range(-180, 181, 30):
            cr.move_to(*project(-84, lon))
            cr.line_to(*project(84, lon))
        for lat in range(-60, 61, 30):
            cr.move_to(*project(lat, -180))
            cr.line_to(*project(lat, 180))
        cr.stroke()
        cr.set_source_rgb(*((.61, .70, .83) if self.light else (.18, .27, .40)))
        for ring in self.land:
            cr.move_to(*project(ring[0][1], ring[0][0]))
            for lon, lat in ring[1:]:
                cr.line_to(*project(lat, lon))
            cr.close_path()
            cr.fill()

        points = ((self.data or {}).get("details") or {}).get("points", [])
        biggest = max((p["rx"] + p["tx"] for p in points), default=1)
        cr.set_font_size(11)
        labeled = []
        for point in points:
            x, y = project(point["lat"], point["lon"])
            radius = 4 + 10 * math.sqrt((point["rx"] + point["tx"]) / biggest)
            cr.new_sub_path()
            cr.arc(x, y, radius, 0, 2 * math.pi)
            cr.set_source_rgba(.49, .92, .72, .52)
            cr.fill_preserve()
            cr.set_source_rgb(*((.09, .44, .35) if self.light else (.62, .99, .84)))
            cr.stroke()
            if len(labeled) < 6 and all(math.hypot(x - px, y - py) > 70 for px, py in labeled):
                cr.move_to(x + radius + 4, y + 4)
                cr.show_text(point["name"])
                labeled.append((x, y))

    def chart_motion(self, controller, x, _y):
        area = controller.get_widget()
        data = self.data or {}
        points = data.get("graph", [])
        width = area.get_width() - 86
        if not points or width <= 0 or not 72 <= x <= 72 + width:
            area.set_tooltip_text(None)
            return
        time_at_pointer = data["start"] + (data["now"] - data["start"]) * (x - 72) / width
        stamp, rx, tx, count = min(points, key=lambda point: abs(point[0] - time_at_pointer))
        if abs(stamp - time_at_pointer) > data["bucket"]:
            area.set_tooltip_text("No measurements at this time")
            return
        timestamp = datetime.fromtimestamp(stamp).strftime("%b %d, %H:%M:%S")
        seconds = min(data["bucket"], max(1, count))
        area.set_tooltip_text(f"{timestamp} · ↓ {size(rx / seconds)}/s · ↑ {size(tx / seconds)}/s")

    def app_rows(self, view, rows, firewall=False):
        child_list(view)
        if not rows:
            view.append(label("No applications in this range", "muted"))
        for item in rows:
            app = item["id"]
            row = box(False, 12)
            row.set_margin_top(7)
            row.set_margin_bottom(7)
            app_icon = Gtk.Image.new_from_icon_name("application-x-executable-symbolic")
            app_icon.set_pixel_size(20)
            row.append(app_icon)
            names = box(True, 3)
            names.set_hexpand(True)
            names.append(label(item["name"]))
            if firewall:
                path = label(item["path"], "muted")
                path.set_ellipsize(3)
                names.append(path)
            row.append(names)
            row.append(label("↓ " + size(item["rx"]), "download"))
            row.append(label("↑ " + size(item["tx"]), "upload"))
            if firewall:
                saved = app in self.data["saved"]
                active = app in self.data["active"]
                available = self.data["status"]["filter"]
                if active:
                    state = "Blocked"
                elif saved:
                    state = "Saved · unconfirmed"
                else:
                    state = "Allowed" if available else "Unavailable"
                badge = icon_label(state, "changes-prevent-symbolic" if saved else "security-high-symbolic")
                badge.add_css_class("status" if saved else "muted")
                row.append(badge)
                action = Gtk.Button(child=icon_label("Unblock" if saved else "Block",
                                                     "changes-allow-symbolic" if saved else
                                                     "changes-prevent-symbolic"))
                if not saved:
                    action.add_css_class("destructive-action")
                action.connect("clicked", lambda widget, a=app, b=not saved: self.block(widget, a, b))
                action.set_sensitive(self.data["status"]["filter"])
                row.append(action)
            else:
                action = button("View", lambda w, a=app: self.inspect(w, a))
                row.append(action)
            view.append(row)

    def navigate_at(self, _, _press, x, _y):
        navigator = (self.data or {}).get("navigator", {})
        horizon = history_horizon(RANGES[self.interval][0])
        width = self.navigator.get_width()
        if not navigator or not horizon or width <= 0:
            return
        extent = navigator["end"] - navigator["start"]
        offset = max(0., min(horizon, (1 - x / width) * extent))
        self.history_position.set_value(round(1000 * offset / horizon))

    def draw_navigator(self, _area, cr, width, height):
        cr.set_source_rgb(*((.90, .92, .94) if self.light else (.085, .108, .152)))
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
                for value, color in ((point[1], (.27, .70, .60)), (point[2], (.53, .45, .77))):
                    level = (height - 4) * value / highest
                    cr.set_source_rgb(*color)
                    cr.rectangle(x, bottom - level, band, level)
                    cr.fill()
                    bottom -= level
        span = RANGES[self.interval][0]
        right = min(width, max(0, width * (extent - self.offset) / extent))
        left = max(0, min(right - 4, right - width * span / extent))
        cr.set_source_rgba(.52, .58, .94, .25)
        cr.rectangle(left, 0, right - left, height)
        cr.fill_preserve()
        cr.set_source_rgba(.47, .49, .91, .9)
        cr.set_line_width(1.5)
        cr.stroke()

    def draw(self, area, cr, width, height):
        left, right, top, bottom = 72, width - 14, 18, height - 30
        if right <= left or bottom <= top:
            return
        data = self.data or {}
        points = data.get("graph", [])
        cr.set_font_size(11)
        if not points:
            cr.set_source_rgb(.62, .68, .74)
            cr.move_to(left, height / 2)
            cr.show_text("No measurements in this range")
            return
        bucket = data["bucket"]
        maximum = max(1, max(max(rx, tx) / min(bucket, max(1, samples))
                             for _, rx, tx, samples in points))
        for i in range(5):
            y = bottom - (bottom - top) * i / 4
            cr.set_source_rgb(*((.81, .85, .92) if self.light else (.20, .25, .31)))
            cr.move_to(left, y)
            cr.line_to(right, y)
            cr.stroke()
            cr.set_source_rgb(*((.29, .36, .46) if self.light else (.62, .68, .74)))
            cr.move_to(0, y + 4)
            cr.show_text(size(maximum * i / 4) + "/s")
        span = max(1, data["now"] - data["start"])
        for i in range(4):
            fraction = i / 3
            x = left + (right - left) * fraction
            stamp = datetime.fromtimestamp(data["start"] + span * fraction)
            caption = stamp.strftime("%b %d" if span >= 86400 else "%H:%M")
            cr.move_to(max(left, min(x - 13, right - 40)), height - 8)
            cr.show_text(caption)

        def paint(segment, color):
            fill = cairo.LinearGradient(0, top, 0, bottom)
            fill.add_color_stop_rgba(0, *color, .58)
            fill.add_color_stop_rgba(1, *color, .12)
            cr.set_source(fill)
            cr.move_to(segment[0][0], bottom)
            for x, y in segment:
                cr.line_to(x, y)
            cr.line_to(segment[-1][0], bottom)
            cr.close_path()
            cr.fill()
            cr.set_source_rgb(*color)
            cr.set_line_width(2)
            if len(segment) == 1:
                x, y = segment[0]
                cr.arc(x, y, 2, 0, 2 * math.pi)
                cr.fill()
                return
            cr.move_to(*segment[0])
            for point in segment[1:]:
                cr.line_to(*point)
            cr.stroke()

        colors = ((2, (.37, .25, .72)), (1, (.05, .52, .45))) if self.light else (
            (2, (.64, .54, .99)), (1, (.32, .91, .72)))
        for index, color in colors:
            segment, previous = [], None
            for point in points:
                if previous is not None and point[0] - previous > bucket:
                    paint(segment, color)
                    segment = []
                previous = point[0]
                x = left + (right - left) * (point[0] - data["start"]) / span
                rate = point[index] / min(bucket, max(1, point[3]))
                segment.append((x, bottom - (bottom - top) * rate / maximum))
            if segment:
                paint(segment, color)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    if not Gtk.init_check():
        parser.exit(1, "Wireview needs an active graphical desktop session.\n")
    raise SystemExit(Dashboard(args.demo).run([]))


if __name__ == "__main__":
    main()
