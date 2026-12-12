"""Native tab row with a shared animated selection indicator."""
import math
import time

from gi.repository import Gtk

from .styles import draw_palette, gray
from .timeline import fade_progress


class MotionTabs(Gtk.Overlay):
    def __init__(self, is_light):
        super().__init__(halign=Gtk.Align.CENTER)
        self.add_css_class("tab-rail")
        self.is_light = is_light
        self.active = None
        self.target = None
        self.origin = None
        self.started = 0.
        self.tick_id = None

        self.canvas = Gtk.DrawingArea(can_target=False)
        self.canvas.set_draw_func(self.draw_indicator)
        self.canvas.connect("unmap", self.stop_tick)
        self.set_child(self.canvas)
        self.row = Gtk.Box(spacing=3)
        for edge in ("top", "bottom", "start", "end"):
            getattr(self.row, f"set_margin_{edge}")(3)
        self.add_overlay(self.row)
        self.set_measure_overlay(self.row, True)

    def append(self, button):
        button.add_css_class("rail-tab")
        button.connect("toggled", self.selected)
        self.row.append(button)

    def selected(self, button):
        if button.get_active():
            self.active = button
            self.redraw()

    def redraw(self):
        self.canvas.queue_draw()

    def stop_tick(self, *_):
        if self.tick_id is not None:
            self.canvas.remove_tick_callback(self.tick_id)
            self.tick_id = None

    def tick(self, widget, _clock):
        widget.queue_draw()
        if not self.motion_enabled() or fade_progress(self.started, time.monotonic()) >= 1.:
            self.tick_id = None
            return False
        return True

    @staticmethod
    def motion_enabled():
        return Gtk.Settings.get_default().get_property("gtk-enable-animations")

    def rectangle_at(self, now):
        if self.origin is None or not self.motion_enabled():
            return self.target
        progress = fade_progress(self.started, now)
        return tuple(start + (end - start) * progress
                     for start, end in zip(self.origin, self.target))

    def draw_indicator(self, _canvas, cr, _width, _height):
        if self.active is None:
            return
        success, area = self.active.compute_bounds(self.canvas)
        if not success:
            return
        bounds = (area.get_x(), area.get_y(), area.get_width(), area.get_height())
        if bounds[2] <= 0 or bounds[3] <= 0:
            return
        now = time.monotonic()
        if self.target != bounds:
            self.origin = self.rectangle_at(now) if self.target is not None else None
            self.target, self.started = bounds, now
            if self.origin is not None and self.motion_enabled() and self.tick_id is None:
                self.tick_id = self.canvas.add_tick_callback(self.tick)
        x, y, width, height = self.rectangle_at(now)
        x, y, width, height = x + .5, y + .5, width - 1, height - 1
        r = min(6., width / 2, height / 2)
        for ox, oy, beginning in ((x + width - r, y + r, -90),
                                  (x + width - r, y + height - r, 0),
                                  (x + r, y + height - r, 90),
                                  (x + r, y + r, 180)):
            cr.arc(ox, oy, r, math.radians(beginning), math.radians(beginning + 90))
        cr.close_path()
        palette = draw_palette(self.is_light())
        cr.set_source_rgb(*gray(palette.tab))
        cr.fill_preserve()
        cr.set_source_rgb(*gray(palette.tab_border))
        cr.set_line_width(1.)
        cr.stroke()
