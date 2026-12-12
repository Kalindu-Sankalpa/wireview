import unittest

from wireview.map_geometry import MapCamera, connection_arc, zone_coordinates
from wireview.timeline import LiveClock, Playhead, fade_progress, monotone_beziers, time_ticks, traffic_curves


class TimelineTests(unittest.TestCase):
    def test_cubic_curve_passes_through_points_without_overshooting(self):
        points = [(0, 5), (1, 0), (2, 8), (4, 3), (5, 3)]
        curves = monotone_beziers(points)
        self.assertEqual([curve[-1] for curve in curves], points[1:])
        for start, (first, second, end) in zip(points, curves):
            for step in range(11):
                t = step / 10
                y = ((1 - t)**3 * start[1] + 3 * (1 - t)**2 * t * first[1]
                     + 3 * (1 - t) * t**2 * second[1] + t**3 * end[1])
                self.assertGreaterEqual(y, min(start[1], end[1]) - 1e-12)
                self.assertLessEqual(y, max(start[1], end[1]) + 1e-12)

    def test_curves_do_not_bridge_missing_measurements(self):
        points = [[10, 4, 3, 1], [11, 2, 1, 1], [14, 6, 5, 2]]
        paths = traffic_curves(points, 1, 1)
        self.assertEqual([origin for origin, _ in paths], [(10, 4), (14, 3)])
        self.assertEqual(paths[0][1][-1][-1], (11, 2))
        self.assertEqual(paths[1][1], [])

    def test_history_curves_fill_recorded_intervals_and_stop_at_gaps(self):
        points = [[0, 300, 120, 60], [60, 180, 60, 60], [180, 240, 60, 60]]
        bounds = [[0, 60], [60, 120], [180, 240]]
        paths = traffic_curves(points, 60, 1, bounds=bounds)
        self.assertEqual([origin for origin, _ in paths], [(0, 5), (180, 4)])
        self.assertEqual([curves[-1][-1] for _, curves in paths], [(120, 3), (240, 4)])

    def test_window_clock_moves_at_subsecond_intervals_and_ticks_stay_anchored(self):
        clock = LiveClock(1200.5, 10.)
        self.assertAlmostEqual(clock.end_at(10.125), 1200.625)
        self.assertAlmostEqual(clock.end_at(10.25) - clock.end_at(10.125), .125)
        self.assertEqual(list(time_ticks(900.125, 1200.125)),
                         list(time_ticks(900.25, 1200.25)))

    def test_one_tick_of_jitter_is_joined_unless_collection_failed(self):
        points = [[20, 4, 3, 1], [22, 2, 1, 1.18], [24, 5, 2, 1.15]]
        self.assertEqual(len(traffic_curves(points, 1, 1)), 1)
        paths = traffic_curves(points, 1, 1, gaps=[21])
        self.assertEqual([origin[0] for origin, _ in paths], [20, 22])
        points[1][3] = 2.02
        self.assertEqual(len(traffic_curves(points, 1, 1)), 2)

    def test_playhead_waits_at_newest_sample_then_eases_forward(self):
        player = Playhead()
        self.assertEqual(player.advance(104., 102, 1.), 101.5)
        self.assertEqual(player.advance(104.5, 102, 1.5), 102.)
        self.assertEqual(player.advance(105.25, 102, 2.25), 102.)
        resumed = player.advance(105.35, 105, 2.35)
        self.assertGreater(resumed, 102.)
        self.assertLess(resumed, 102.2)
        self.assertEqual(Playhead().advance(112., 102, 1.), 106.5)

    def test_crossfade_has_intermediate_opacity(self):
        self.assertEqual(fade_progress(1., 1.), 0.)
        self.assertAlmostEqual(fade_progress(1., 1.12), .5)
        self.assertEqual(fade_progress(1., 1.25), 1.)


class MapTests(unittest.TestCase):
    def test_connection_is_one_bow_without_breaking_at_the_map_seam(self):
        viewport = MapCamera().viewport(1000, 400)
        origin = viewport.project(12., 173.)
        destination = viewport.project(25., -145.)
        first, second, end = connection_arc(origin, destination, 80)
        self.assertEqual(end, destination)
        self.assertTrue(origin[0] > first[0] > second[0] > end[0])
        # Both cubic tangents come from the same quadratic control point.
        first_control = tuple(a + 1.5 * (b - a) for a, b in zip(origin, first))
        second_control = tuple(a + 1.5 * (b - a) for a, b in zip(end, second))
        for a, b in zip(first_control, second_control):
            self.assertAlmostEqual(a, b)
        self.assertLess(first_control[1], (origin[1] + destination[1]) / 2)
        self.assertIsNone(connection_arc(origin, origin, 80))

    def test_initial_map_covers_wide_and_tall_viewports(self):
        for width, height in ((1850, 520), (700, 610)):
            viewport = MapCamera().viewport(width, height)
            left, top = viewport.project(85, -180)
            right, bottom = viewport.project(-85, 180)
            self.assertLessEqual(left, 1e-7)
            self.assertLessEqual(top, 1e-7)
            self.assertGreaterEqual(right + 1e-7, width)
            self.assertGreaterEqual(bottom + 1e-7, height)

    def test_wheel_zoom_keeps_the_point_under_the_cursor(self):
        camera = MapCamera(zoom=2.)
        pointer = 680., 275.
        prior = camera.viewport(1000, 500).unproject(*pointer)
        camera.zoom_at(1000, 500, *pointer, 1.4)
        current = camera.viewport(1000, 500)
        for coordinate, expected in zip(current.project(*prior), pointer):
            self.assertAlmostEqual(coordinate, expected)

    def test_drag_moves_the_map_with_the_pointer_and_clamps_at_edges(self):
        camera = MapCamera(zoom=2.5)
        viewport = camera.viewport(1100, 550)
        coordinate = viewport.unproject(550, 275)
        camera.drag_from(viewport, 85, -65)
        actual = camera.viewport(1100, 550).project(*coordinate)
        self.assertAlmostEqual(actual[0], 635)
        self.assertAlmostEqual(actual[1], 210)
        camera.drag_from(viewport, 1e6, -1e6)
        clamped = camera.viewport(1100, 550)
        self.assertAlmostEqual(clamped.project(0, -180)[0], 0)
        self.assertAlmostEqual(clamped.project(-85, 0)[1], 550)

    def test_time_zone_coordinate_format(self):
        self.assertEqual(zone_coordinates("+0656+07951"), (6 + 56/60, 79 + 51/60))
        self.assertAlmostEqual(zone_coordinates("-273612+1530150")[0], -27.603333333)
        self.assertIsNone(zone_coordinates("UTC"))


if __name__ == "__main__":
    unittest.main()
