"""Synthetic snapshots for previewing Wireview without its service."""
import math
import time

from .ranges import RANGES, history_horizon


class Demo:
    def __init__(self):
        self.limit, self.reset = 30 * 10**9, 1
        self.blocks = set()
        self.notifications = {"desktop": True, "app": True, "limit": True}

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
        if operation == "notification":
            self.notifications[data["kind"]] = data["enabled"]
            return {"notifications": dict(self.notifications)}
        span, bucket = RANGES[data["range"]]
        current = int(time.time())
        anchor = data.get("at")
        offset = min(data.get("offset", 0) if anchor is None else max(0, current - anchor),
                     history_horizon(span))
        now = current - offset
        if offset:
            now -= now % 60 + 1
        start = now - span + int(bool(offset))
        graph = []
        names = ["Firefox", "Steam", "Ubuntu Software", "Discord", "System services"]
        live = span <= 300 and not offset
        lead = 5 if live else 0
        bucket = bucket if live else max(60, bucket)
        for stamp in range(start - lead, now + 1, bucket):
            duration = min(bucket, now + 1 - stamp)
            phase = (stamp % 3600) / 2
            shape = .14 + (1 + math.sin(phase * .19)) * .23 + (1 + math.sin(phase * .36)) * .07
            burst = math.exp(-((phase % 101 - 58) / 15) ** 2) * .50
            scale = .4 if data["app"] else 1
            graph.append([stamp, int((shape + burst) * 950000 * duration * scale),
                          int((shape / 2 + burst / 3) * 720000 * duration * scale), duration])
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
        navigator_end = current
        navigator_start = navigator_end - history_horizon(span) - span
        step = max(1, (navigator_end - navigator_start) // 120)
        navigator = {"start": navigator_start, "end": navigator_end, "bucket": step,
                     "graph": [[stamp, int((.15 + abs(math.sin(i * .20))) * 750000 * step),
                                int((.10 + abs(math.cos(i * .31))) * 230000 * step), step]
                               for i, stamp in enumerate(range(navigator_start, navigator_end + 1, step))]}
        alerts = [{"id": 1, "time": current - 240, "kind": "app",
                   "title": "New network application", "body": "Firefox"}]
        kind = data.get("activity_kind")
        query = data.get("activity_search", "")
        alerts = [event for event in alerts if (not kind or event["kind"] == kind)
                  and query in (event["title"] + " " + event["body"] + " " + event["kind"]).casefold()]
        return {"now": now, "start": start, "bucket": bucket,
                "graph": [point for point in graph if point[0] >= start],
                "graph_lead": [point for point in graph if point[0] < start],
                "graph_bounds": None if live else [[stamp, stamp + duration]
                                                   for stamp, _, _, duration in graph],
                "apps": apps, "alerts": alerts, "activity_next": None,
                "historical": bool(offset),
                "rate": None if offset else [value / graph[-1][3] for value in graph[-1][1:3]],
                "budget": {"limit": self.limit, "reset": self.reset, "used": 7800000000},
                "notifications": dict(self.notifications),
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
