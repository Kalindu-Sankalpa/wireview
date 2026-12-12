from datetime import datetime
import os
from pathlib import Path
import socket
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from wireview.linux import APP, LinkCounters
from wireview.insights import address_scope, summarize_destinations
from wireview.protocol import request
from wireview.service import Handler, Monitor, Server, configure_control_socket
from wireview.ranges import DAY
from wireview.store import History, period_start


class Collector:
    def __init__(self, uid):
        self.app = APP.pack(4, 8, uid)
        self.identities = {self.app: (uid, "/opt/bin/browser")}
        self.identity_warning = None
        self.rules = set()
        self.failed = False

    def seed(self):
        pass

    def sample(self):
        return {self.app: (100, 50)}, {}, 0

    def desired_keys(self, uid, paths):
        return {self.app} if "/opt/bin/browser" in paths else set()

    def apply_rules(self, uid, paths):
        if self.failed:
            raise OSError("Test: kernel update failed")
        self.rules = set(paths)
        return self.desired_keys(uid, paths)


class Links:
    def sample(self):
        return 120, 60, ["enp3s0"]


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.now = int(datetime(2026, 2, 7, 12).timestamp())
        self.db = History(self.path / "history.sqlite")
        self.addCleanup(self.db.db.close)
        self.collector = Collector(os.getuid())
        self.monitor = Monitor(os.getuid(), self.db, self.collector, Links())

    def test_alerts_history_retention_and_month_boundary(self):
        self.db.set_budget(250, 31)
        self.monitor.sample(self.now)
        self.monitor.sample(self.now + 1)
        self.monitor.sample(self.now + 2)
        alerts = self.db.alerts()
        self.assertEqual([a["kind"] for a in alerts], ["limit", "app"])
        self.assertEqual(self.db.budget(self.now + 2)["used"], 540)
        reset = int(datetime(2026, 2, 28).timestamp())
        self.assertEqual(period_start(reset, 31), reset)
        self.assertEqual(self.db.budget(reset)["used"], 0)
        self.assertEqual(sum(p[1] for p in self.db.graph(self.now - 60, self.now + 2, 2)), 360)
        self.db.purge(self.now + 91 * DAY)
        self.assertEqual(self.db.alerts(), [])
        self.assertFalse(self.db.graph(self.now - DAY, self.now + DAY, 60))

    def test_saved_block_restores_on_new_service_instance(self):
        self.monitor.sample(self.now)
        app = "/opt/bin/browser"
        self.assertEqual(self.monitor.set_block(app, True), {"blocked": True})
        reopened = History(self.path / "history.sqlite")
        self.addCleanup(reopened.db.close)
        replacement = Collector(os.getuid())
        restarted = Monitor(os.getuid(), reopened, replacement, Links())
        self.assertEqual(replacement.rules, {app})
        self.assertEqual(restarted.applied, {app})
        restarted.set_block(app, False)
        self.assertEqual(self.db.rules(), set())

    def test_failed_block_is_not_persisted(self):
        self.monitor.sample(self.now)
        self.collector.failed = True
        with self.assertRaisesRegex(OSError, "kernel update failed"):
            self.monitor.set_block("/opt/bin/browser", True)
        self.assertEqual(self.db.rules(), set())
        self.assertFalse(self.monitor.filter_ok)

    def test_missing_collector_preserves_link_totals(self):
        monitor = Monitor(os.getuid(), self.db, None, Links())
        monitor.sample(self.now)
        self.assertFalse(monitor.capture_ok)
        self.assertFalse(monitor.filter_ok)
        self.assertEqual(self.db.budget(self.now)["used"], 180)
        self.assertEqual(self.db.usage(self.now - 60, self.now), [])

    def test_footer_scopes_follow_application_and_history_selection(self):
        self.db.ingest(self.now - 125, (120, 30), {}, {}, link_ok=True, attributed=True,
                       destinations=[("/browser", "8.8.8.8", 443, 6, 100, 25),
                                     ("/browser", "192.168.1.2", 445, 6, 20, 10),
                                     ("/other", "8.8.4.4", 53, 17, 700, 200)])
        self.db.ingest(self.now - 15, (0, 0), {}, {}, link_ok=False, attributed=True,
                       destinations=[("/browser", "8.8.8.8", 443, 6, 400, 50)])
        with patch("wireview.service.time.time", return_value=self.now):
            live = self.monitor.reply({"op": "snapshot", "app": "/browser", "summary": True})
            older = self.monitor.reply({"op": "snapshot", "app": "/browser", "summary": True,
                                        "offset": 90})
        self.assertEqual(live["scopes"], {"Internet": [500, 75], "Local": [20, 10]})
        self.assertEqual(older["scopes"], {"Internet": [100, 25], "Local": [20, 10]})
        self.assertEqual(live["navigator"], older["navigator"])
        self.assertLess(older["navigator"]["start"], older["start"])

    def test_live_rate_uses_elapsed_time_and_stops_when_stale(self):
        self.monitor.sample(self.now, elapsed=2.0)
        self.assertEqual(self.monitor.rate(self.now, ""), [60., 30.])
        self.assertEqual(self.monitor.rate(self.now, "/opt/bin/browser"), [50., 25.])
        self.assertEqual(self.monitor.rate(self.now, "/idle"), [0., 0.])
        self.assertIsNone(self.monitor.rate(self.now + 5, ""))
        self.monitor.sample(self.now + 15, elapsed=15.0)
        self.assertIsNone(self.monitor.rate(self.now + 15, ""))

    def test_selected_history_time_excludes_the_incomplete_end_minute(self):
        self.db.ingest(self.now - 120, (200, 50), {}, {}, link_ok=True, attributed=False)
        self.db.ingest(self.now - 85, (400, 100), {}, {}, link_ok=True, attributed=False)
        first = self.now + 5
        second = self.now + 20
        target = self.now - 70
        with patch("wireview.service.time.time", return_value=first):
            a = self.monitor.reply({"op": "snapshot", "at": target})
        with patch("wireview.service.time.time", return_value=second):
            b = self.monitor.reply({"op": "snapshot", "at": target})
        self.assertEqual(a["now"], b["now"])
        self.assertEqual(a["graph"], b["graph"])
        self.assertEqual(a["graph"], [])

    def test_five_minute_history_covers_five_complete_minutes(self):
        for minute in range(1, 8):
            self.db.ingest(self.now - 60 * minute, (minute * 60, 0), {}, {},
                           link_ok=True, attributed=False)
        with patch("wireview.service.time.time", return_value=self.now + 30):
            data = self.monitor.reply({"op": "snapshot", "at": self.now + 19})
        self.assertEqual((data["start"], data["now"] + 1), (self.now - 300, self.now))
        self.assertEqual([point[1] for point in data["graph"]], [300, 240, 180, 120, 60])
        self.assertEqual(data["graph_bounds"][-1], [self.now - 60, self.now])

    def test_notification_preferences_mute_delivery_and_keep_activity(self):
        def event(kind, title):
            with self.db.db:
                self.db.alert(self.now, kind, title, "")

        def delivered():
            alerts = self.monitor.reply({"op": "alerts", "after": 0})["alerts"]
            return [alert["title"] for alert in alerts]

        def set_enabled(kind, enabled):
            return self.monitor.reply({"op": "notification", "kind": kind, "enabled": enabled})

        event("app", "First app")
        self.assertEqual(delivered(), ["First app"])
        set_enabled("app", False)
        event("app", "Muted category")
        event("limit", "Over allowance")
        event("firewall", "Blocked")
        self.assertEqual(delivered(), ["Over allowance"])
        set_enabled("desktop", False)
        event("limit", "Muted globally")
        self.assertEqual(delivered(), [])
        set_enabled("app", True)
        set_enabled("desktop", True)
        self.assertEqual(delivered(), [])
        event("app", "Future app")
        self.assertEqual(delivered(), ["Future app"])
        reopened = History(self.path / "history.sqlite")
        try:
            self.assertEqual([alert["title"] for alert in reopened.desktop_alerts(0)], ["Future app"])
            self.assertEqual(len(reopened.activity()["alerts"]), 6)
        finally:
            reopened.db.close()

    def test_idle_app_samples_are_zero_but_outages_are_missing(self):
        self.db.ingest(self.now, (0, 0), {}, {}, link_ok=True, attributed=True, elapsed=1)
        self.db.ingest(self.now + 1, (0, 0), {}, {}, link_ok=True, attributed=False, elapsed=1)
        self.db.ingest(self.now + 2, (0, 0), {}, {}, link_ok=True, attributed=True, elapsed=1.5)
        self.assertEqual(self.db.graph(self.now, self.now + 2, 1, "/idle"),
                         [[self.now, 0, 0, 1.], [self.now + 2, 0, 0, 1.5]])

    def test_live_snapshot_marks_unavailable_collection_and_excludes_lead_from_totals(self):
        for stamp, captured in ((self.now - 301, True), (self.now - 1, False), (self.now, True)):
            self.db.ingest(stamp, (10, 20), {"/app": (30, 40)}, {},
                           link_ok=True, attributed=captured, elapsed=1)
        with patch("wireview.service.time.time", return_value=self.now):
            data = self.monitor.reply({"op": "snapshot", "app": "/app"})
        self.assertIn(self.now - 1, data["graph_gaps"])
        self.assertEqual([point[0] for point in data["graph_lead"]], [self.now - 301])
        self.assertEqual(sum(point[1] for point in data["graph"]), 30)

    def test_activity_search_and_cursor_include_older_events(self):
        with self.db.db:
            self.db.alert(self.now, "firewall", "Application blocked", "Écho")
            for item in range(210):
                self.db.alert(self.now + item, "app", "New network application", str(item))
        matches = self.db.activity(kind="firewall", search="éCHO")["alerts"]
        self.assertEqual(len(matches), 1)
        page = self.db.activity()
        older = self.db.activity(before=page["next"])
        self.assertLess(older["alerts"][0]["id"], page["alerts"][-1]["id"])


class LinkTests(unittest.TestCase):
    def test_physical_totals_exclude_vpn_and_loopback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for interface in ("wlo1", "lo", "tun0"):
                directory = root / interface
                (directory / "statistics").mkdir(parents=True)
                (directory / "ifindex").write_text("2")
                (directory / "statistics/rx_bytes").write_text("100")
                (directory / "statistics/tx_bytes").write_text("100")
            (root / "wlo1/device").mkdir()
            counters = LinkCounters(sysfs=root)
            for interface in ("wlo1", "lo", "tun0"):
                (root / interface / "statistics/rx_bytes").write_text("600")
                (root / interface / "statistics/tx_bytes").write_text("200")
            self.assertEqual(counters.sample(), (500, 100, ["wlo1"]))
            (root / "wlo1/ifindex").write_text("3")
            self.assertEqual(counters.sample(), (0, 0, ["wlo1"]))


class DestinationTests(unittest.TestCase):
    def test_range_app_filter_and_destination_breakdowns(self):
        class Geography:
            reader = True

            def lookup(self, ip):
                return ({"country": "United States", "lat": 38, "lon": -97}
                        if ip == "8.8.8.8" else {})

        now = int(datetime(2026, 2, 7, 12).timestamp())
        db = History(":memory:")
        self.addCleanup(db.db.close)
        db.ingest(now + 5, (0, 0), {}, {}, link_ok=False, attributed=True, destinations=[
            ("/firefox", "8.8.8.8", 53, 17, 100, 50),
            ("/firefox", "192.168.0.4", 445, 6, 20, 15),
            ("/steam", "8.8.8.8", 443, 6, 400, 200),
        ])
        db.ingest(now + 41, (0, 0), {}, {}, link_ok=False, attributed=True, destinations=[
            ("/firefox", "8.8.8.8", 53, 17, 25, 10),
        ])
        filtered = summarize_destinations(db.destinations(now, now + 50, "/firefox"), Geography())
        self.assertEqual(filtered["hosts"][0], {"name": "8.8.8.8", "rx": 125, "tx": 60})
        self.assertEqual(filtered["types"][0]["name"], "DNS")
        self.assertEqual(filtered["scopes"][1], {"name": "Local", "rx": 20, "tx": 15})
        self.assertEqual(filtered["points"][0]["name"], "United States")
        active = summarize_destinations(db.destinations(now, now + 50, live=True), Geography())
        self.assertEqual([row["name"] for row in active["types"]], ["DNS"])
        self.assertEqual(active["types"][0]["rx"], 25)
        self.assertEqual(address_scope("::ffff:192.168.0.4"), "Local")
        db.purge(now + 91 * DAY)
        self.assertEqual(list(db.destinations(now, now + 60)), [])


class ProtocolTests(unittest.TestCase):
    def test_socket_permissions_with_ownership_transfer_and_no_fowner(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "control.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.bind(str(path))
                owns_socket = True
                real_chmod = os.chmod

                def restricted_chmod(target, mode):
                    if not owns_socket:
                        raise PermissionError("chmod requires ownership without CAP_FOWNER")
                    real_chmod(target, mode)

                def transfer(target, uid, gid):
                    nonlocal owns_socket
                    self.assertEqual((target, uid, gid), (path, 1000, -1))
                    owns_socket = False

                with patch("wireview.service.os.chmod", side_effect=restricted_chmod), \
                     patch("wireview.service.os.chown", side_effect=transfer):
                    configure_control_socket(path, 1000)
                self.assertFalse(owns_socket)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_unix_protocol_decodes_settings_and_verifies_peer(self):
        class FakeMonitor:
            uid = os.getuid()

            def reply(self, data):
                return {"received": data}

        with tempfile.TemporaryDirectory() as tmp, Server(
            str(Path(tmp) / "control.sock"), Handler
        ) as server:
            server.monitor = FakeMonitor()
            thread = threading.Thread(target=server.handle_request)
            thread.start()
            try:
                self.assertEqual(request("budget", socket_path=server.server_address, limit=250),
                                 {"received": {"op": "budget", "limit": 250}})
            finally:
                thread.join(2)

            server.monitor.uid += 1
            thread = threading.Thread(target=server.handle_request)
            thread.start()
            try:
                with self.assertRaises(OSError):
                    request("snapshot", socket_path=server.server_address)
            finally:
                thread.join(2)


if __name__ == "__main__":
    unittest.main()
