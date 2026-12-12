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
gi.require_foreign("cairo")
from gi.repository import Gio, GLib, Gtk

from .protocol import request
from .service import RANGES
from .store import RETENTION

CSS = """
window { background: #12171e; color: #eef2f6; font-family: Sans; }
.sidebar { background: #171e27; padding: 22px 15px; border-right: 1px solid #293442; }
.brand { color: #81e8bd; font-size: 23px; font-weight: 800; letter-spacing: -1px; }
.muted { color: #9eacbc; }
.heading { font-size: 30px; font-weight: 800; letter-spacing: -1px; }
.subtitle { color: #9eacbc; font-size: 13px; }
.content { padding: 24px 28px; }
.card { background: #1a222d; border: 1px solid #303d4d; border-radius: 12px; padding: 14px; }
.metric { font-size: 24px; font-weight: 750; }
.section { font-size: 17px; font-weight: 700; }
.status { color: #f4bf79; }
.download { color: #81e8bd; font-weight: 650; }
.upload { color: #a7b4ff; font-weight: 650; }
row { background: transparent; border-bottom: 1px solid #293442; }
list { background: transparent; }
.sidebar button { margin-bottom: 3px; }
.table-row { padding: 7px 8px; }
.breakdown { padding-right: 6px; }
.chip { font-size: 12px; color: #aebad0; }
.accent { color: #b2a4ff; }
button { border-radius: 8px; min-height: 28px; }
button.nav { background: transparent; color: #b6c4d3; border: 0; box-shadow: none; }
button.nav:checked { background: #253c3b; color: #a0f2ce; }
button.suggested-action { background: #78ddb0; color: #12271f; }
button.destructive-action { color: #ffabab; }
"""

LIGHT_CSS = """
window { background: #f3f5fa; color: #1c2940; }
.sidebar { background: #e7edf7; border-color: #c6d2e3; }
.brand, .download { color: #006858; }
.muted, .subtitle, .chip { color: #4d6078; }
.upload, .accent { color: #5744a3; }
.card { background: #fff; border-color: #d4ddeb; }
button.nav { color: #35465c; }
button.nav:checked { background: #d3e4ed; color: #145054; }
button.destructive-action, .status { color: #9c3d22; }
row { border-color: #d4ddeb; }
"""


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
        return {"now": now, "start": start, "bucket": bucket, "graph": graph,
                "apps": apps, "alerts": [{"time": now - 240, "kind": "app",
                                          "title": "New network application", "body": "Firefox"}],
                "budget": {"limit": self.limit, "reset": self.reset, "used": 7800000000},
                "status": {"capture": True, "filter": True, "warning": None, "links": ["Demo"]},
                "saved": sorted(self.blocks), "active": sorted(self.blocks), "details": details,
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
        self.window.set_default_size(1050, 730)
        self.provider = Gtk.CssProvider()
        self.provider.load_from_data(CSS.encode())
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
        Gtk.StyleContext.add_provider_for_display(self.window.get_display(), self.provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        root = box()
        nav = box(True, 14)
        nav.add_css_class("sidebar")
        nav.set_size_request(174, -1)
        nav.append(label("Wireview", "brand"))
        nav.append(label("NETWORK MONITOR", "muted"))
        self.content = box(True, 14)
        self.content.add_css_class("content")
        self.content.set_hexpand(True)
        root.append(nav)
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
        for name in ("Overview", "Applications", "Firewall", "Activity", "Devices", "Resources"):
            toggle = Gtk.ToggleButton(label=name)
            toggle.add_css_class("nav")
            if previous:
                toggle.set_group(previous)
            previous = toggle
            toggle.connect("toggled", self.switch, name)
            nav.append(toggle)
            self.nav_buttons[name] = toggle
        toggler = Gtk.ToggleButton(label="Light theme")
        toggler.connect("toggled", self.change_theme)
        nav.append(toggler)

        overview = box(True, 12)
        self.stack.add_named(overview, "Overview")
        metrics = box(False, 10)
        self.rx = self.metric(metrics, "Downloaded", "download")
        self.tx = self.metric(metrics, "Uploaded", "upload")
        self.month = self.metric(metrics, "This billing cycle", None)
        overview.append(metrics)

        chart_card = box(True, 10)
        chart_card.add_css_class("card")
        bar = box(False, 8)
        self.mode_select = Gtk.DropDown.new_from_strings(["Timeline", "Breakdown", "Map"])
        self.mode_select.connect("notify::selected", self.select_mode)
        bar.append(self.mode_select)
        spacer = box()
        spacer.set_hexpand(True)
        bar.append(spacer)
        self.clear_filter = button("Show whole computer", self.clear)
        self.clear_filter.set_visible(False)
        bar.append(self.clear_filter)
        dropdown = Gtk.DropDown.new_from_strings(list(RANGES))
        dropdown.connect("notify::selected", self.select_range)
        bar.append(dropdown)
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
        history_bar = box(False, 12)
        self.history_label = label("Live", "muted")
        self.history_position = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1000, 1)
        self.history_position.set_hexpand(True)
        self.history_position.set_inverted(True)
        self.history_position.set_tooltip_text("Move left to browse older traffic")
        self.history_position.connect("value-changed", self.scrub)
        history_bar.append(label("History", "muted"))
        history_bar.append(self.history_position)
        history_bar.append(self.history_label)
        chart_card.append(history_bar)
        overview.append(chart_card)
        self.top_heading = label("Top applications in this range", "section")
        overview.append(self.top_heading)
        self.top_apps, scroll = list_area()
        scroll.set_max_content_height(170)
        scroll.set_propagate_natural_height(True)
        scroll.set_vexpand(False)
        self.top_scroll = scroll
        overview.append(scroll)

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

        self.nav_buttons["Overview"].set_active(True)
        self.window.set_child(root)
        self.window.present()
        self.refresh()
        GLib.timeout_add_seconds(2, self.refresh)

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
        self.chart.queue_draw()
        self.map.queue_draw()

    def select_mode(self, dropdown, _):
        self.mode = ("Timeline", "Breakdown", "Map")[dropdown.get_selected()]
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
        span = RANGES[self.interval][0]
        horizon = min(RETENTION - span, 86400) if span <= 3600 else RETENTION - span
        self.offset = int(horizon * fraction)
        if self.offset and self.live_map:
            self.live_toggle.set_active(False)
        self.history_label.set_text("Live" if not self.offset else
                                    datetime.fromtimestamp(time.time() - self.offset).strftime("%b %d, %H:%M"))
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
            self.stack.set_visible_child_name(name)
            self.render()
            self.refresh()

    def select_range(self, dropdown, _):
        self.interval = list(RANGES)[dropdown.get_selected()]
        self.scrub(self.history_position)

    def clear(self, *_):
        self.app_filter = ""
        self.refresh()

    def inspect(self, _, app):
        self.app_filter = app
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
                                    offset=offset, live=live, system=tab)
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
        self.top_heading.set_visible(self.mode == "Timeline")
        self.top_scroll.set_visible(self.mode == "Timeline")
        if self.data is None:
            self.status.set_text(self.error or "Connecting to the local service…")
            for metric in (self.rx, self.tx, self.month):
                metric.set_text("—")
            self.save_button.set_sensitive(False)
            for view in (self.top_apps, self.apps, self.firewall, self.alerts):
                child_list(view)
            self.row_signature = None
            self.chart.queue_draw()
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
        points = data["graph"]
        self.rx.set_text(size(sum(p[1] for p in points)) if points else "—")
        self.tx.set_text(size(sum(p[2] for p in points)) if points else "—")
        budget = data["budget"]
        self.month.set_text(size(budget["used"]) if status["links"] else "—")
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
        self.clear_filter.set_visible(bool(self.app_filter))
        captions = {"Timeline": "Computer-wide link totals",
                    "Breakdown": "Socket traffic by application and destination",
                    "Map": "Public destination locations"}
        caption = captions[self.mode]
        self.chart_caption.set_text(f"{selected} · {caption.lower()}" if selected else caption)
        query = self.search_queries.get(self.tab, "")
        matching = [item for item in rows if query in (item["name"] + " " + item["path"]).casefold()]
        detail = data.get("details") or {}
        signature = (self.tab, self.mode, rows, data["saved"], data["active"],
                     status["filter"], data["alerts"], detail, data.get("neighbors"),
                     data.get("resources"), query)
        if signature != self.row_signature:
            self.row_signature = signature
            if self.tab == "Overview":
                self.app_rows(self.top_apps, [row for row in rows if row["rx"] or row["tx"]][:3])
                if self.mode == "Breakdown":
                    self.render_breakdowns(rows, detail)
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
                state = "Blocked" if app in self.data["active"] else ("Saved · unconfirmed" if saved else "Allowed")
                row.append(label(state, "status" if saved else "muted"))
                action = button("Unblock" if saved else "Block",
                                lambda w, a=app, b=not saved: self.block(w, a, b),
                                None if saved else "destructive-action")
                action.set_sensitive(self.data["status"]["filter"])
                row.append(action)
            else:
                action = button("View", lambda w, a=app: self.inspect(w, a))
                row.append(action)
            view.append(row)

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
