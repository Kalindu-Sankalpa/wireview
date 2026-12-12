"""Offline map origin and geographic link geometry."""
from functools import lru_cache
import math
import os
from pathlib import Path
import re


def zone_coordinates(value):
    match = re.fullmatch(r"([+-][0-9]{4}(?:[0-9]{2})?)([+-][0-9]{5}(?:[0-9]{2})?)", value)
    if not match:
        return None

    def coordinate(part, digits):
        degrees = int(part[1:digits + 1])
        minutes = int(part[digits + 1:digits + 3])
        seconds = int(part[digits + 3:] or "0")
        return math.copysign(degrees + minutes / 60 + seconds / 3600,
                             -1 if part[0] == "-" else 1)

    return coordinate(match[1], 2), coordinate(match[2], 3)


@lru_cache(maxsize=1)
def timezone_points():
    zones = {}
    try:
        rows = Path("/usr/share/zoneinfo/zone.tab").read_text().splitlines()
    except OSError:
        return zones
    for row in rows:
        if row.startswith("#"):
            continue
        fields = row.split("\t")
        if len(fields) >= 3 and (coordinates := zone_coordinates(fields[1])) is not None:
            zones[fields[2]] = (fields[0], *coordinates)
    return zones


def system_origin():
    zone = os.getenv("TZ", "").removeprefix(":")
    if not zone or zone.startswith("/"):
        zone = os.path.realpath(zone or "/etc/localtime").partition("/zoneinfo/")[2]
    entry = timezone_points().get(zone)
    if entry is None:
        return None
    _, latitude, longitude = entry
    return latitude, longitude, zone.rsplit("/", 1)[-1].replace("_", " ")


@lru_cache(maxsize=2048)
def route_segments(origin, destination, steps=32):
    """Sample the shortest globe connection and split it at the map seam."""
    def vector(point):
        lat, lon = map(math.radians, point)
        return math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)

    first, last = vector(origin), vector(destination)
    angle = math.acos(max(-1., min(1., sum(a * b for a, b in zip(first, last)))))
    if angle < 1e-8:
        return []
    sine = math.sin(angle)
    points = [origin]
    for index in range(1, steps):
        fraction = index / steps
        if abs(sine) < 1e-8:
            longitude = origin[1] + fraction * ((destination[1] - origin[1] + 180) % 360 - 180)
            points.append((origin[0] + fraction * (destination[0] - origin[0]),
                           (longitude + 180) % 360 - 180))
        else:
            p, q = math.sin((1 - fraction) * angle) / sine, math.sin(fraction * angle) / sine
            x, y, z = (p * a + q * b for a, b in zip(first, last))
            points.append((math.degrees(math.atan2(z, math.hypot(x, y))),
                           math.degrees(math.atan2(y, x))))
    points.append(destination)
    segments = [[origin]]
    for (lat0, lon0), (lat1, lon1) in zip(points, points[1:]):
        distance = lon1 - lon0
        if abs(distance) > 180:
            edge = 180 if distance < 0 else -180
            unwrapped = lon1 + 2 * edge
            latitude = lat0 if unwrapped == lon0 else (
                lat0 + (lat1 - lat0) * (edge - lon0) / (unwrapped - lon0))
            segments[-1].append((latitude, edge))
            segments.append([(latitude, -edge)])
        segments[-1].append((lat1, lon1))
    return segments
