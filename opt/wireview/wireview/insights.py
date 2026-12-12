"""Local destination metadata, network neighbors, and hardware readings."""
from functools import lru_cache
from collections import defaultdict
from ipaddress import ip_address, ip_network
import json
from pathlib import Path
import shutil
import subprocess

from .map_geometry import timezone_points

LOCAL = tuple(ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "127.0.0.0/8", "fc00::/7", "fe80::/10", "::1/128",
))
SERVICES = {
    (6, 80): "HTTP", (6, 443): "HTTPS", (17, 443): "QUIC / HTTPS",
    (6, 53): "DNS", (17, 53): "DNS", (17, 5353): "mDNS",
    (17, 1900): "SSDP", (17, 67): "DHCP", (17, 68): "DHCP",
    (17, 546): "DHCPv6", (17, 547): "DHCPv6", (17, 123): "NTP",
    (6, 22): "SSH", (6, 445): "SMB",
}


@lru_cache(maxsize=8192)
def address_scope(address):
    host = ip_address(address)
    if getattr(host, "ipv4_mapped", None):
        return address_scope(str(host.ipv4_mapped))
    if host.is_multicast:
        local_multicast = (host.packed[1] & 15) in (1, 2, 5) if host.version == 6 else (
            host in ip_network("224.0.0.0/24") or host in ip_network("239.0.0.0/8"))
        return "Local" if local_multicast else "Other"
    if any(host in network for network in LOCAL):
        return "Local"
    return "Internet" if host.is_global else "Other"


def traffic_type(protocol, port):
    transport = {1: "ICMP", 6: "TCP", 17: "UDP", 58: "ICMPv6"}.get(protocol)
    return SERVICES.get((protocol, port), transport or "Other IP")


def summarize_destinations(rows, geography):
    hosts, types, regions, scopes, points = (defaultdict(lambda: [0, 0]) for _ in range(5))

    for address, port, protocol, rx, tx in rows:
        scope = address_scope(address)
        geo = geography.lookup(address)
        country = "Local network" if scope == "Local" else geo.get("country", "Unknown location")
        groups = [(hosts, address), (types, traffic_type(protocol, port)),
                  (regions, country), (scopes, scope)]
        if "lat" in geo and "lon" in geo:
            groups.append((points, (round(geo["lat"], 2), round(geo["lon"], 2), country)))
        for group, key in groups:
            group[key][0] += rx
            group[key][1] += tx

    def ranking(group, limit):
        return sorted(group.items(), key=lambda item: (-sum(item[1]), item[0]))[:limit]

    return {
        **{key: [{"name": name, "rx": rx, "tx": tx}
                  for name, (rx, tx) in ranking(group, limit)]
           for key, group, limit in (("hosts", hosts, 30), ("types", types, 20),
                                     ("countries", regions, 30), ("scopes", scopes, 3))},
        "points": [{"lat": lat, "lon": lon, "name": name, "rx": rx, "tx": tx}
                   for (lat, lon, name), (rx, tx) in ranking(points, 100)],
        "geo": geography.reader is not None,
        "geo_source": getattr(geography, "source", None),
    }


class Geography:
    def __init__(self, path="/etc/wireview/geoip.mmdb"):
        self.reader = None
        self.source = None
        self.country_points = {}
        for code, lat, lon in timezone_points().values():
            self.country_points.setdefault(code, (lat, lon))
        try:
            points = Path(__file__).with_name("country-points.json")
            self.country_points.update(json.loads(points.read_text()))
        except (OSError, ValueError):
            pass
        try:
            import maxminddb
        except ImportError:
            return
        bundled = Path(__file__).with_name("dbip-country-lite.mmdb")
        for candidate, source in ((Path(path), "custom"), (bundled, "db-ip")):
            try:
                self.reader = maxminddb.open_database(str(candidate))
            except (OSError, ValueError, maxminddb.InvalidDatabaseError):
                continue
            self.source = source
            break

    @lru_cache(maxsize=8192)
    def lookup(self, address):
        if not self.reader or address_scope(address) != "Internet":
            return {}
        try:
            data = self.reader.get(address) or {}
            country = data.get("country") or data.get("registered_country") or {}
            location = data.get("location", {})
            lat, lon = location.get("latitude"), location.get("longitude")
            code = country.get("iso_code", "")
            result = {"country": country.get("names", {}).get("en", code or "Unknown location")}
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    result.update(lat=lat, lon=lon)
                    return result
            if code in self.country_points:
                lat, lon = self.country_points[code]
                result.update(lat=lat, lon=lon)
            return result
        except (ValueError, OSError):
            return {}


def local_neighbors():
    """Read the host's existing ARP and NDP cache without probing other devices."""
    try:
        run = subprocess.run(["/usr/sbin/ip", "-j", "neigh", "show"], check=True,
                             capture_output=True, text=True, timeout=.8)
        neighbors = json.loads(run.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"available": False, "rows": []}
    rows = []
    for entry in neighbors:
        if not entry.get("lladdr") or not entry.get("dst"):
            continue
        rows.append({"address": entry["dst"], "link": entry.get("dev", ""),
                     "mac": entry["lladdr"], "state": " / ".join(entry.get("state", []))})
    return {"available": True, "rows": sorted(rows, key=lambda row: (row["link"], row["address"]))}


class Hardware:
    def __init__(self):
        self.previous_cpu = None
        self.sample()

    @staticmethod
    def read(path):
        try:
            return Path(path).read_text().strip()
        except OSError:
            return ""

    def sample(self):
        cpu, memory, disk = None, None, None
        try:
            values = tuple(map(int, self.read("/proc/stat").splitlines()[0].split()[1:9]))
            if len(values) == 8:
                current = (sum(values), values[3] + values[4])
                if self.previous_cpu:
                    total, idle = (a - b for a, b in zip(current, self.previous_cpu))
                    if total > 0:
                        cpu = min(100, max(0, 100 * (total - idle) / total))
                self.previous_cpu = current
        except (IndexError, ValueError):
            pass
        try:
            meminfo = {line.split(":")[0]: int(line.split()[1]) * 1024
                       for line in self.read("/proc/meminfo").splitlines()
                       if line.startswith(("MemTotal:", "MemAvailable:"))}
            memory = [meminfo["MemTotal"] - meminfo["MemAvailable"], meminfo["MemTotal"]]
        except (KeyError, ValueError):
            pass
        try:
            usage = shutil.disk_usage("/")
            disk = [usage.used, usage.total]
        except OSError:
            pass
        temperatures = []
        for sensor in Path("/sys/class/hwmon").glob("hwmon*/temp*_input"):
            try:
                degrees = int(self.read(sensor)) / 1000
                if -40 <= degrees <= 150:
                    prefix = sensor.name.removesuffix("_input")
                    name = self.read(sensor.parent / "name") or "Sensor"
                    channel = self.read(sensor.parent / (prefix + "_label")) or prefix
                    temperatures.append({"name": f"{name} · {channel}", "celsius": degrees})
            except ValueError:
                continue
        return {"cpu": cpu, "memory": memory, "disk": disk,
                "temperatures": sorted(temperatures, key=lambda row: row["name"])[:30]}
