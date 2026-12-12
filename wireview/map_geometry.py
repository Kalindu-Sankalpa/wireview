"""Offline map origin and geographic link geometry."""
from dataclasses import dataclass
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


WORLD_WIDTH = 360.
WORLD_HEIGHT = 170.
HOME_LATITUDE = 12.
MAX_ZOOM = 12.


def clamp(value, lower, upper):
    return min(upper, max(lower, value))


@dataclass(frozen=True)
class MapViewport:
    width: float
    height: float
    scale: float
    latitude: float
    longitude: float

    def project(self, latitude, longitude):
        return (self.width / 2 + (longitude - self.longitude) * self.scale,
                self.height / 2 - (latitude - self.latitude) * self.scale)

    def unproject(self, x, y):
        return (self.latitude - (y - self.height / 2) / self.scale,
                self.longitude + (x - self.width / 2) / self.scale)


@dataclass
class MapCamera:
    """Track the center in degrees so zoom and resize share the same projection."""
    zoom: float = 1.
    latitude: float = HOME_LATITUDE
    longitude: float = 0.

    def viewport(self, width, height):
        horizontal = width / WORLD_WIDTH
        vertical = height / WORLD_HEIGHT
        cover = max(horizontal, vertical, 1e-6)
        fit = min(horizontal, vertical)
        scale = max(fit, cover * self.zoom)
        limit_lon = max(0., (WORLD_WIDTH - width / scale) / 2)
        limit_lat = max(0., (WORLD_HEIGHT - height / scale) / 2)
        return MapViewport(width, height, scale,
                           clamp(self.latitude, -limit_lat, limit_lat),
                           clamp(self.longitude, -limit_lon, limit_lon))

    def reset(self):
        self.zoom, self.latitude, self.longitude = 1., HOME_LATITUDE, 0.

    def zoom_at(self, width, height, x, y, factor):
        if width <= 0 or height <= 0:
            return
        horizontal, vertical = width / WORLD_WIDTH, height / WORLD_HEIGHT
        lower = min(horizontal, vertical) / max(horizontal, vertical)
        old = self.viewport(width, height)
        latitude, longitude = old.unproject(x, y)
        self.zoom = clamp(max(self.zoom, lower) * factor, lower, MAX_ZOOM)
        scale = self.viewport(width, height).scale
        self.latitude = latitude + (y - height / 2) / scale
        self.longitude = longitude - (x - width / 2) / scale
        self._clamp_center(width, height)

    def drag_from(self, viewport, dx, dy):
        self.latitude = viewport.latitude + dy / viewport.scale
        self.longitude = viewport.longitude - dx / viewport.scale
        self._clamp_center(viewport.width, viewport.height)

    def _clamp_center(self, width, height):
        viewport = self.viewport(width, height)
        self.latitude, self.longitude = viewport.latitude, viewport.longitude


def connection_arc(origin, destination, max_lift):
    """Convert one bowed quadratic into a cubic for Cairo.

    Both endpoints use the same flat map as their pins. The arc represents the
    connection between them and deliberately avoids tracing over a map seam.
    """
    x0, y0 = origin
    x1, y1 = destination
    dx, dy = x1 - x0, y1 - y0
    distance = math.hypot(dx, dy)
    if distance < 1e-6:
        return None
    bend = min(distance * .27, max_lift) / distance
    direction = 1 if dx >= 0 else -1
    cx = (x0 + x1) / 2 + direction * bend * dy
    cy = (y0 + y1) / 2 - direction * bend * dx
    incoming = (x0 + (cx - x0) * 2 / 3, y0 + (cy - y0) * 2 / 3)
    outgoing = (x1 + (cx - x1) * 2 / 3, y1 + (cy - y1) * 2 / 3)
    return incoming, outgoing, destination
