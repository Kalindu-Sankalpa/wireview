"""Time ranges shared by the desktop client and the history service."""

DAY = 24 * 60 * 60
RETENTION = 90 * DAY
RANGES = {"5 min": (300, 2), "1 hour": (3600, 60), "24 hours": (DAY, 300),
          "7 days": (7 * DAY, 3600), "30 days": (30 * DAY, 14400),
          "90 days": (RETENTION, 43200)}


def history_horizon(span):
    """Maximum distance into history from the current time."""
    return min(RETENTION - span, DAY) if span <= 3600 else RETENTION - span
