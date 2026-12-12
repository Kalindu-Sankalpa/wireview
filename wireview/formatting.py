"""Presentation of byte measurements shared by the desktop views."""


def size(number):
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(number) < 1000 or unit == "PB":
            return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}"
        number /= 1000
