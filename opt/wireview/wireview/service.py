"""Boot service. Only the configured desktop account can use its Unix socket."""
import argparse
from collections import defaultdict
import json
import logging
import os
from pathlib import Path
import signal
import socket
import socketserver
import struct
import time

from .linux import APP, Kernel, LinkCounters, PIN, UNKNOWN
from .insights import Geography, Hardware, address_scope, local_neighbors, summarize_destinations
from .protocol import MAX_REQUEST, SOCKET
from .store import DAY, RETENTION, TOTAL, UNATTRIBUTED, History

LOG = logging.getLogger(__name__)
RANGES = {"5 min": (300, 2), "1 hour": (3600, 60), "24 hours": (DAY, 300),
          "7 days": (7 * DAY, 3600), "30 days": (30 * DAY, 14400),
          "90 days": (RETENTION, 43200)}


def history_horizon(span):
    """Maximum distance into history from the current time."""
    return min(RETENTION - span, DAY) if span <= 3600 else RETENTION - span


class Monitor:
    def __init__(self, uid, database, collector, links):
        self.uid = uid
        self.db = database
        self.collector = collector
        self.links = links
        self.next_seed = 0
        self.applied = set()
        self.interfaces = []
        self.usage_valid = False
        self.capture_ok = False
        self.filter_ok = False
        self.capture_warning = "Collector is starting."
        self.filter_warning = "Packet filtering is starting."
        self.next_purge = 0
        self.geography = Geography()
        self.hardware = Hardware()
        self.resources = {}
        self.peer_warning = None
        self.details_cache = None
        self.scopes_cache = None
        self.navigator_cache = None
        self.restore()

    def rule_paths(self, rules):
        return {path for app in rules if (path := self.db.app_path(app))}

    def restore(self):
        if self.collector is None:
            self.capture_warning = self.filter_warning = "Linux collector unavailable. See the service log."
            return
        rules = self.db.rules()
        try:
            wanted = self.collector.apply_rules(self.uid, self.rule_paths(rules))
            self.applied = {
                app for app in rules
                if (path := self.db.app_path(app))
                and self.collector.desired_keys(self.uid, {path}) & wanted
            }
            self.filter_ok = True
            self.filter_warning = None
        except OSError as error:
            self.filter_ok = False
            self.filter_warning = "Could not confirm all blocking rules."
            LOG.error("Cannot restore blocking rules: %s", error)

    def sample(self, now):
        if now >= self.next_purge:
            self.db.purge(now)
            self.next_purge = now + 3600
        try:
            rx, tx, self.interfaces = self.links.sample()
        except OSError:
            rx, tx, self.interfaces = 0, 0, []
        self.usage_valid = bool(self.interfaces)
        traffic = defaultdict(lambda: (0, 0))
        applications = {}
        destinations = []
        self.resources = self.hardware.sample()
        if self.collector is not None:
            if now >= self.next_seed:
                self.collector.seed()
                self.restore()
                self.next_seed = now + 3
            try:
                delta, _, lost = self.collector.sample()
                # Resolve processes created since the last inventory before committing their first bytes.
                if any(key != UNKNOWN and key not in self.collector.identities and (rx or tx)
                       for key, (rx, tx) in delta.items()):
                    self.collector.seed()
                    self.restore()
                for key, (received, sent) in delta.items():
                    _, _, uid = APP.unpack(key)
                    if uid not in (self.uid, 0):
                        continue
                    if (uid == self.uid and (identity := self.collector.identities.get(key))
                            and (received or sent)):
                        path = identity[1]
                        applications[path] = (Path(path).name, path)
                        app = path
                    else:
                        app = UNATTRIBUTED
                    before_rx, before_tx = traffic[app]
                    traffic[app] = before_rx + received, before_tx + sent
                self.capture_ok = True
                self.capture_warning = ("Some packets could not be attributed."
                                        if lost else self.collector.identity_warning)
            except OSError as error:
                self.capture_ok = False
                self.capture_warning = "Application statistics are incomplete."
                LOG.warning("Collector sample failed: %s", error)
            if self.capture_ok and hasattr(self.collector, "sample_peers"):
                try:
                    for key, address, port, proto, received, sent in self.collector.sample_peers():
                        _, _, uid = APP.unpack(key)
                        if uid not in (self.uid, 0):
                            continue
                        path = self.collector.identities.get(key, (None, UNATTRIBUTED))[1]
                        app = path if uid == self.uid else UNATTRIBUTED
                        destinations.append((app, address, port, proto, received, sent))
                    self.peer_warning = None
                except OSError as error:
                    LOG.warning("Destination sample failed: %s", error)
                    self.peer_warning = "Destination measurements are incomplete."
        self.db.ingest(now, (rx, tx), traffic, applications,
                       link_ok=self.usage_valid, attributed=self.capture_ok,
                       destinations=destinations)

    def set_block(self, app, blocked):
        path = self.db.app_path(app)
        if not path or app != path:
            raise ValueError("Choose a known application.")
        if self.collector is None:
            raise OSError("Packet filtering is unavailable.")
        old = self.db.rules()
        new = (old | {app}) if blocked else (old - {app})
        if blocked and not self.collector.desired_keys(self.uid, {path}):
            raise OSError("The executable could not be identified. Open the application and try again.")
        try:
            self.collector.apply_rules(self.uid, self.rule_paths(new))
            event = (int(time.time()), Path(path).name) if old != new else None
            self.db.set_rule(app, blocked, event)
        except Exception:
            self.restore()
            raise
        self.applied = (self.applied | {app}) if blocked else (self.applied - {app})
        return {"blocked": blocked}

    def reply(self, request):
        now = int(time.time())
        match request.get("op"):
            case "snapshot":
                span, bucket = RANGES.get(request.get("range", "5 min"), (300, 2))
                offset = request.get("offset", 0)
                if type(offset) is not int or offset < 0:
                    raise ValueError("Invalid history position.")
                end = now - min(offset, RETENTION - span)
                live = span <= 300 and offset == 0
                start = end - span
                if not live:
                    bucket = max(60, bucket)
                    start -= start % 60
                app = request.get("app", TOTAL)
                if not isinstance(app, str):
                    raise ValueError("Invalid application.")
                response = {"now": end, "start": start, "bucket": bucket,
                        "graph": self.db.graph(start, end, bucket, app, recent=live),
                        "apps": self.db.usage(start, end, live=live),
                        "alerts": self.db.alerts(), "budget": self.db.budget(now),
                        "status": {"capture": self.capture_ok,
                                   "warning": self.capture_warning,
                                   "filter": self.filter_ok,
                                   "filter_warning": self.filter_warning,
                                   "peer_warning": self.peer_warning,
                                   "links": self.interfaces},
                        "saved": sorted(self.db.rules()),
                        "active": sorted(self.applied) if self.filter_ok else []}
                if request.get("details") is True:
                    live_destinations = request.get("live") is True and not offset
                    key = (span, offset, app, live_destinations)
                    cache = self.details_cache
                    if cache is None or cache[0] != key or not 0 <= now - cache[1] < 5:
                        detail = summarize_destinations(
                            self.db.destinations(start, end, app, live_destinations), self.geography)
                        self.details_cache = (key, now, detail)
                    response["details"] = self.details_cache[2]
                if request.get("summary") is True:
                    key = (span, offset, app)
                    cache = self.scopes_cache
                    if cache is None or cache[0] != key or not 0 <= now - cache[1] < 5:
                        groups = {}
                        for address, rx, tx in self.db.destination_totals(start, end, app):
                            totals = groups.setdefault(address_scope(address), [0, 0])
                            totals[0] += rx
                            totals[1] += tx
                        self.scopes_cache = (key, now, groups)
                    response["scopes"] = self.scopes_cache[2]
                    key = (span, app)
                    cache = self.navigator_cache
                    if cache is None or cache[0] != key or not 0 <= now - cache[1] < 15:
                        extent = history_horizon(span) + span
                        begin = now - extent
                        begin -= begin % 60
                        step = max(60, ((extent + 9599) // 9600) * 60)
                        self.navigator_cache = (key, now, {
                            "start": begin, "end": now, "bucket": step,
                            "graph": self.db.graph(begin, now, step, app, recent=False),
                        })
                    response["navigator"] = self.navigator_cache[2]
                if request.get("system") == "Devices":
                    response["neighbors"] = local_neighbors()
                if request.get("system") == "Resources":
                    response["resources"] = self.resources
                return response
            case "alerts":
                after = request.get("after", 0)
                if type(after) is not int or after < 0:
                    raise ValueError("Invalid alert cursor.")
                return {"alerts": self.db.alerts(after)}
            case "block":
                app, blocked = request.get("app"), request.get("blocked")
                if not isinstance(app, str) or type(blocked) is not bool:
                    raise ValueError("Invalid blocking request.")
                return self.set_block(app, blocked)
            case "budget":
                limit, reset = request.get("limit"), request.get("reset")
                if type(limit) is not int or not 0 <= limit <= 10**16:
                    raise ValueError("Enter a usage limit from 0 to 10,000,000 GB.")
                if type(reset) is not int or not 1 <= reset <= 31:
                    raise ValueError("Choose a reset day from 1 to 31.")
                self.db.set_budget(limit, reset)
                return {"budget": self.db.budget(now)}
            case _:
                raise ValueError("Unknown request.")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(1)
        _, uid, _ = struct.unpack("=iii", self.request.getsockopt(socket.SOL_SOCKET,
                                                                 socket.SO_PEERCRED, 12))
        if uid != self.server.monitor.uid:
            return
        try:
            message = self.rfile.readline(MAX_REQUEST + 1)
            if not message.endswith(b"\n") or len(message) > MAX_REQUEST:
                return
            data = json.loads(message)
            if not isinstance(data, dict):
                raise ValueError("Invalid request.")
            response = self.server.monitor.reply(data)
        except (OSError, ValueError, TypeError) as error:
            response = {"error": str(error)}
        except Exception:
            LOG.exception("Service request failed")
            response = {"error": "The service could not complete the request."}
        try:
            self.wfile.write(json.dumps(response).encode() + b"\n")
        except OSError:
            pass


class Server(socketserver.UnixStreamServer):
    timeout = .25


def configure_control_socket(path, uid):
    # The service can transfer ownership, but cannot chmod files it no longer owns.
    os.chmod(path, 0o600)
    os.chown(path, uid, -1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--uid", type=int)
    parser.add_argument("--database", default="/var/lib/wireview/history.sqlite")
    parser.add_argument("--object", default="/opt/wireview/build/traffic.bpf.o")
    parser.add_argument("--socket", default=SOCKET)
    parser.add_argument("--interface", action="append", default=[])
    parser.add_argument("--detach", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.detach:
        Kernel.detach()
        return
    if not args.uid or args.uid < 0:
        parser.error("Supply the UID of your non-root desktop account.")
    os.umask(0o077)
    path = Path(args.socket)
    path.unlink(missing_ok=True)
    collector = None
    try:
        collector = Kernel(args.object)
    except (OSError, AttributeError):
        LOG.exception("Linux collector did not load; providing link totals where available.")
    monitor = Monitor(args.uid, History(args.database), collector, LinkCounters(args.interface))
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        with Server(str(path), Handler) as server:
            server.monitor = monitor
            configure_control_socket(path, args.uid)
            deadline = time.monotonic()
            while not stopping:
                if time.monotonic() >= deadline:
                    monitor.sample(int(time.time()))
                    deadline = time.monotonic() + 1
                server.handle_request()
    finally:
        path.unlink(missing_ok=True)
        if collector:
            collector.close()


if __name__ == "__main__":
    main()
