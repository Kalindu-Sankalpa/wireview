"""Traffic chart geometry and a steady animation clock."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class LiveClock:
    wall: float
    monotonic: float

    def end_at(self, monotonic):
        return self.wall + max(0, monotonic - self.monotonic)

LIVE_BUFFER = 2.5
MAX_EDGE_HOLD = 3.
FADE_SECONDS = .24


def fade_progress(started, now):
    fraction = min(1., max(0., (now - started) / FADE_SECONDS))
    return fraction * fraction * (3. - 2. * fraction)


@dataclass
class Playhead:
    """Tracks buffered time and slows at the last measured point."""
    edge: float | None = None
    updated: float | None = None

    def advance(self, wall, newest, monotonic):
        buffered = wall - LIVE_BUFFER
        # Absorb delivery jitter but allow a sustained outage to become visible.
        target = max(buffered - MAX_EDGE_HOLD, min(buffered, newest))
        if self.edge is None or self.updated is None or target < self.edge:
            self.edge = target
        else:
            elapsed = max(0, monotonic - self.updated)
            self.edge = min(target, self.edge + elapsed * 1.24)
        self.updated = monotonic
        return self.edge


def monotone_beziers(points):
    """Return cubic controls that stay within the adjacent measured values."""
    widths = [b[0] - a[0] for a, b in zip(points, points[1:])]
    slopes = [(b[1] - a[1]) / width for a, b, width in zip(points, points[1:], widths)]
    if not slopes:
        return []
    tangent = [slopes[0]]
    for h0, h1, d0, d1 in zip(widths, widths[1:], slopes, slopes[1:]):
        if d0 * d1 <= 0:
            tangent.append(0.)
        else:
            w0, w1 = 2 * h1 + h0, h1 + 2 * h0
            tangent.append((w0 + w1) / (w0 / d0 + w1 / d1))
    tangent.append(slopes[-1])
    curves = []
    for i, (first, last, width) in enumerate(zip(points, points[1:], widths)):
        x0, y0 = first
        x1, y1 = last
        arm = width / 3
        lo, hi = sorted((y0, y1))
        curves.append(((x0 + arm, min(hi, max(lo, y0 + arm * tangent[i]))),
                       (x1 - arm, min(hi, max(lo, y1 - arm * tangent[i + 1]))), last))
    return curves


def traffic_curves(points, bucket, direction, gaps=(), bounds=None):
    if bounds is not None:
        return bucket_curves(points, direction, bounds)
    gaps = frozenset(gaps)
    segments = []
    current = []
    for row in points:
        stamp, duration = row[0], row[3]
        if current:
            distance = stamp - current[-1][0]
            # Flooring two samples about one second apart can leave an unused
            # timestamp. An explicitly unavailable sample remains a break.
            jitter = (bucket == 1 and distance == 2 and .95 <= duration <= 1.5
                      and stamp - 1 not in gaps)
            if distance > bucket and not jitter:
                segments.append(current)
                current = []
        current.append((stamp, row[direction] / max(.05, duration)))
    if current:
        segments.append(current)
    return [(segment[0], monotone_beziers(segment)) for segment in segments]


def bucket_curves(points, direction, bounds):
    """Plot each measured average at the center of its recorded interval."""
    segments = []
    current = []
    last_end = None
    for row, (begin, end) in zip(points, bounds, strict=True):
        rate = row[direction] / max(.05, row[3])
        if last_end is not None and begin > last_end:
            current.append((last_end, current[-1][1]))
            segments.append(current)
            current = []
        if not current:
            current.append((begin, rate))
        current.append(((begin + end) / 2, rate))
        last_end = end
    if current:
        current.append((last_end, current[-1][1]))
        segments.append(current)
    return [(segment[0], monotone_beziers(segment)) for segment in segments]


def time_ticks(start, end):
    intervals = (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600,
                 7200, 14400, 21600, 43200, 86400, 172800, 604800, 1209600, 2592000)
    threshold = (end - start) / 5
    spacing = next((interval for interval in intervals if interval >= threshold), intervals[-1])
    first = math.ceil(start / spacing) * spacing
    return range(first, int(end) + 1, spacing)
