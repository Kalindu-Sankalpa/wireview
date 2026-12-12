"""Traffic chart geometry and a steady animation clock."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class LiveClock:
    wall: float
    monotonic: float

    def end_at(self, monotonic):
        return self.wall + max(0, monotonic - self.monotonic)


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


def traffic_curves(points, bucket, direction):
    segments = []
    current = []
    for row in points:
        stamp, duration = row[0], row[3]
        if current and stamp - current[-1][0] > bucket:
            segments.append(current)
            current = []
        current.append((stamp, row[direction] / max(.05, duration)))
    if current:
        segments.append(current)
    return [(segment[0], monotone_beziers(segment)) for segment in segments]


def time_ticks(start, end):
    intervals = (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600,
                 7200, 14400, 21600, 43200, 86400, 172800, 604800, 1209600, 2592000)
    threshold = (end - start) / 5
    spacing = next((interval for interval in intervals if interval >= threshold), intervals[-1])
    first = math.ceil(start / spacing) * spacing
    return range(first, int(end) + 1, spacing)
