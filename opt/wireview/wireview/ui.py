"""GTK desktop interface. Run with --demo to preview with labeled sample data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import math
from pathlib import Path
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_foreign("cairo")
from gi.repository import Gio, GLib, Gtk

from .protocol import request
from .service import RANGES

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
button { border-radius: 8px; min-height: 28px; }
button.nav { background: transparent; color: #b6c4d3; border: 0; box-shadow: none; }
button.nav:checked { background: #253c3b; color: #a0f2ce; }
button.suggested-action { background: #78ddb0; color: #12271f; }
button.destructive-action { color: #ffabab; }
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
        now = int(time.time())
        span, bucket = RANGES[data["range"]]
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
        return {"now": now, "start": start, "bucket": bucket, "graph": graph,
                "apps": apps, "alerts": [{"time": now - 240, "kind": "app",
                                          "title": "New network application", "body": "Firefox"}],
                "budget": {"limit": self.limit, "reset": self.reset, "used": 7800000000},
                "status": {"capture": True, "filter": True, "warning": None, "links": ["Demo"]},
                "saved": sorted(self.blocks), "active": sorted(self.blocks)}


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
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(self.window.get_display(), provider,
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
        for name in ("Overview", "Applications", "Firewall", "Alerts"):
            toggle = Gtk.ToggleButton(label=name)
            toggle.add_css_class("nav")
            if previous:
                toggle.set_group(previous)
            previous = toggle
            toggle.connect("toggled", self.switch, name)
            nav.append(toggle)
            self.nav_buttons[name] = toggle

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
        heading = label("Traffic history", "section")
        heading.set_hexpand(True)
        bar.append(heading)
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
        chart_card.set_vexpand(True)
        chart_card.append(self.chart)
        overview.append(chart_card)
        overview.append(label("Top applications in this range", "section"))
        self.top_apps, scroll = list_area()
        scroll.set_max_content_height(170)
        scroll.set_propagate_natural_height(True)
        scroll.set_vexpand(False)
        overview.append(scroll)

        self.apps, scroll = list_area()
        self.stack.add_named(scroll, "Applications")
        self.firewall, scroll = list_area()
        self.stack.add_named(scroll, "Firewall")

        alerts = box(True, 14)
        self.stack.add_named(alerts, "Alerts")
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
        alerts.append(label("Recent notifications", "section"))
        self.alerts, scroll = list_area()
        alerts.append(scroll)
        self.last_budget = None

        self.nav_buttons["Overview"].set_active(True)
        self.window.set_child(root)
        self.window.present()
        self.refresh()
        GLib.timeout_add_seconds(2, self.refresh)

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

    def select_range(self, dropdown, _):
        self.interval = list(RANGES)[dropdown.get_selected()]
        self.refresh()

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
        filters = (self.interval, self.app_filter)
        wait = self.executor.submit(self.call, "snapshot", range=filters[0], app=filters[1])
        wait.add_done_callback(lambda future: GLib.idle_add(self.received, future, filters))
        return True

    def received(self, future, filters):
        self.pending = False
        if filters != (self.interval, self.app_filter):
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
        for name in ("warning", "filter_warning"):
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
        self.chart_caption.set_text(f"{selected} · application traffic" if selected
                                    else "Computer-wide link totals")
        signature = (self.tab, rows, data["saved"], data["active"], status["filter"], data["alerts"])
        if signature != self.row_signature:
            self.row_signature = signature
            if self.tab == "Overview":
                self.app_rows(self.top_apps, [row for row in rows if row["rx"] or row["tx"]][:3])
            elif self.tab == "Applications":
                self.app_rows(self.apps, rows)
            elif self.tab == "Firewall":
                self.app_rows(self.firewall, [a for a in rows if a["path"]], firewall=True)
            else:
                child_list(self.alerts)
                if not data["alerts"]:
                    self.alerts.append(label("No notifications yet", "muted"))
                for event in data["alerts"]:
                    row = box(True, 4)
                    row.set_margin_top(10)
                    row.set_margin_bottom(10)
                    row.append(label(event["title"]))
                    stamp = datetime.fromtimestamp(event["time"]).strftime("%b %d, %H:%M")
                    row.append(label(f'{event["body"]}  ·  {stamp}', "muted"))
                    self.alerts.append(row)
        self.chart.queue_draw()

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
            cr.set_source_rgb(.20, .25, .31)
            cr.move_to(left, y)
            cr.line_to(right, y)
            cr.stroke()
            cr.set_source_rgb(.62, .68, .74)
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
            cr.set_source_rgba(*color, .19)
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

        for index, color in ((2, (.65, .70, 1)), (1, (.49, .91, .73))):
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
