import math
import tkinter as tk
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from types import SimpleNamespace

from controllab.ui.design_theme import PALETTE
from controllab.ui.plot_widget import Plot


class PlotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.update_idletasks()
        cls.root.destroy()

    def setUp(self):
        self.plot = Plot(self.root, "原始 & 处理后", "V", include_zero=False)
        self.xs = [100.0 + i * 0.1 for i in range(101)]
        self.ys = [1000.0 + i * 0.001 for i in range(101)]
        self.plot.set_data([("信号", "#335f74", self.xs, self.ys, False)])

    def tearDown(self):
        self.plot.destroy()

    def event(self, fraction=0.5, delta=0):
        left, top, right, bottom, *_ = self.plot.geometry_data()
        return SimpleNamespace(x=left + (right - left) * fraction, y=(top + bottom) / 2, delta=delta)

    def test_extent_uses_actual_first_sample_for_late_live_window(self):
        self.assertEqual(self.plot.visible_x_range(), (100.0, 110.0))
        geometry = self.plot.geometry_data()
        pixels = self.plot._pixel_points(self.xs, self.ys, geometry)
        self.assertAlmostEqual(pixels[0][0], geometry[0])
        self.assertAlmostEqual(pixels[-1][0], geometry[2])
        self.assertEqual(len(geometry), 7)

    def test_compact_plot_uses_allocated_height_without_clipping_axes(self):
        with patch.object(self.plot, "winfo_width", return_value=500), patch.object(self.plot, "winfo_height", return_value=120):
            self.plot.redraw()
            left, top, right, bottom, *_ = self.plot.geometry_data()
            self.assertLess(top, bottom)
            self.assertLess(bottom, 120)
            self.assertGreaterEqual(top, 40)
            text_bounds = [self.plot.bbox(item) for item in self.plot.find_all()
                           if self.plot.type(item) == "text"]
            self.assertTrue(all(bounds[3] <= 120 for bounds in text_bounds))

    def test_high_dc_offset_uses_local_y_scale_and_distinct_labels(self):
        _, _, _, _, lo, hi, _ = self.plot.geometry_data()
        self.assertGreater(lo, 999.9)
        self.assertLess(hi - lo, 0.13)
        labels = [self.plot._axis_text(lo + i * (hi - lo) / 4, hi - lo) for i in range(5)]
        self.assertEqual(len(set(labels)), 5)

    def test_roundoff_on_constant_gyro_is_not_drawn_as_large_steps(self):
        xs = [i * .02 for i in range(1693)]
        ys = [-0.000133] * len(xs)
        ys[500] += 8e-18
        self.plot.set_data([("gyro", "#335f74", xs, ys, False)])
        geometry = self.plot.geometry_data()
        points = self.plot._pixel_points(xs, ys, geometry)
        self.assertLess(max(y for x, y in points) - min(y for x, y in points), .01)
        lo, hi = geometry[4:6]
        self.assertEqual(len({self.plot._axis_text(lo+i*(hi-lo)/4, hi-lo) for i in range(5)}), 5)

    def test_real_small_sensor_variation_keeps_local_scale(self):
        self.plot.set_data([("gyro", "#335f74", [0, 1, 2], [-.000133, -.000132, -.000134], False)])
        lo, hi = self.plot.geometry_data()[4:6]
        self.assertLess(hi-lo, 3e-6)
        self.assertGreater(hi-lo, 2e-6)

    def test_include_zero_default_preserves_control_plot_baseline(self):
        other = Plot(self.root, "控制", "单位")
        try:
            other.set_data([("响应", "#335f74", [0, 1], [1000, 1001], False)])
            self.assertLess(other.geometry_data()[4], 0)
        finally:
            other.destroy()

    def test_wheel_zoom_is_anchored_at_cursor_and_stays_inside_extent(self):
        event = self.event(0.25, delta=120)
        anchor = self.plot._x_value(event.x)
        self.assertEqual(self.plot._wheel(event), "break")
        xmin, xmax = self.plot.visible_x_range()
        self.assertAlmostEqual(xmin, 100.5)
        self.assertAlmostEqual(xmax, 108.5)
        self.assertAlmostEqual((anchor - xmin) / (xmax - xmin), 0.25)
        for _ in range(20):
            self.plot._wheel(self.event(0.0, delta=-120))
        self.assertEqual(self.plot.visible_x_range(), (100.0, 110.0))

    def test_drag_selects_actual_numeric_x_range_and_calls_callback(self):
        selected = []
        self.plot.selection_callback = selected.append
        start, end = self.event(0.2), self.event(0.8)
        self.plot._select_start(start)
        self.plot._select_move(end)
        self.plot._select_end(end)
        self.assertAlmostEqual(self.plot.view_range[0], 102.0)
        self.assertAlmostEqual(self.plot.view_range[1], 108.0)
        self.assertEqual(selected, [self.plot.view_range])
        self.assertEqual(len(self.plot.find_withtag("selection")), 0)

    def test_right_drag_pans_and_clamps_to_record_bounds(self):
        self.plot.set_view_range(102, 108)
        start = self.event(0.5)
        self.plot._pan_start(start)
        self.plot._pan_move(self.event(0.75))
        xmin, xmax = self.plot.visible_x_range()
        self.assertAlmostEqual(xmin, 100.5)
        self.assertAlmostEqual(xmax, 106.5)
        self.plot._pan_move(self.event(2.0))
        self.assertEqual(self.plot.visible_x_range(), (100.0, 106.0))
        self.plot._pan_end(start)
        self.assertIsNone(self.plot._pan_origin)

    def test_reset_restores_auto_extent_and_new_live_data_follow(self):
        self.plot.set_view_range(102, 105)
        self.plot.reset_view()
        self.assertIsNone(self.plot.view_range)
        self.assertEqual(self.plot.visible_x_range(), (100.0, 110.0))
        self.plot.set_data([("信号", "#335f74", [200, 201, 202], [1, 2, 3], False)])
        self.assertEqual(self.plot.visible_x_range(), (200.0, 202.0))

    def test_visible_samples_determine_y_range_after_zoom(self):
        self.plot.set_data([("局部变化", "#335f74", [100, 101, 102, 103, 104], [0, 1000.01, 1000.02, 1000.03, 0], False)])
        self.plot.set_view_range(101, 103)
        self.assertGreater(self.plot.geometry_data()[4], 1000.0)
        self.assertLess(self.plot.geometry_data()[5] - self.plot.geometry_data()[4], 0.03)

    def test_hover_uses_nearest_real_sample_and_marks_missing_ranges(self):
        self.assertEqual(Plot.nearest_sample([10, 11, 13], [1, 2, 9], 11.2), (11.0, 2.0))
        self.assertEqual(Plot.nearest_sample([10, 11, 13], [1, 2, 9], 12.9), (13.0, 9.0))
        self.assertIsNone(Plot.nearest_sample([10, 11, 13], [1, 2, 9], 13.1))
        self.assertIsNone(Plot.nearest_sample([], [], 1))
        self.plot.set_data([("完整", "#335f74", [100, 110], [1, 2], False),
                            ("短记录", "#3f7657", [102, 104], [3, 4], True)])
        self.assertEqual(self.plot.hover_values(109), [("完整", (110.0, 2.0)), ("短记录", None)])
        self.plot.hover(self.event(0.9))
        text_items = [item for item in self.plot.find_withtag("cursor") if self.plot.type(item) == "text"]
        self.assertTrue(text_items)

    def test_minmax_decimation_preserves_narrow_positive_negative_spikes(self):
        xs, ys = list(range(10000)), [0.0] * 10000
        ys[3333], ys[3334], ys[7001] = 20.0, -30.0, 50.0
        decimated = Plot.sampled(xs, ys)
        self.assertLessEqual(len(decimated), 1302)
        for index in (3333, 3334, 7001):
            self.assertIn((index, ys[index]), decimated)
        self.assertEqual(decimated[0], (0, 0.0))
        self.assertEqual(decimated[-1], (9999, 0.0))

    def test_native_series_clipping_never_draws_outside_axes(self):
        self.plot.set_data([("尖峰", "#335f74", [100, 101, 102, 103, 104], [-1e6, 1, 2, 3, 1e6], False)])
        self.plot.set_view_range(101, 103)
        left, top, right, bottom, *_ = self.plot.geometry_data()
        self.assertTrue(self.plot.find_withtag("series"))
        for item in self.plot.find_withtag("series"):
            coordinates = self.plot.coords(item)
            for x, y in zip(coordinates[::2], coordinates[1::2]):
                self.assertGreaterEqual(x, left - 1e-7)
                self.assertLessEqual(x, right + 1e-7)
                self.assertGreaterEqual(y, top - 1e-7)
                self.assertLessEqual(y, bottom + 1e-7)

    def test_svg_tracks_zoom_theme_units_and_escapes_text(self):
        self.plot.x_name, self.plot.x_unit = "f", "Hz"
        self.plot.set_view_range(102, 104)
        text = self.plot.svg()
        svg = ET.fromstring(text)
        namespace = {"s": "http://www.w3.org/2000/svg"}
        self.assertEqual(svg.find("s:rect", namespace).attrib["fill"], PALETTE["card"])
        labels = [node.text for node in svg.findall("s:text", namespace)]
        self.assertIn("原始 & 处理后", labels)
        self.assertIn("f / Hz", labels)
        x_labels = [float(node.text) for node in svg.findall("s:text", namespace) if node.attrib.get("text-anchor") == "middle"]
        self.assertAlmostEqual(x_labels[0], 102.0)
        self.assertAlmostEqual(x_labels[-1], 104.0)
        for line in svg.findall("s:polyline", namespace):
            self.assertEqual(line.attrib["clip-path"], "url(#plot-area)")
            values = [float(value) for point in line.attrib["points"].split() for value in point.split(",")]
            self.assertTrue(all(math.isfinite(value) for value in values))
        self.assertNotIn("nan", text.lower())

    def test_bad_plot_data_is_rejected_without_replacing_good_data(self):
        original = self.plot.series
        for xs, ys in (([1, 2], [1]), ([1, 2], [float("nan"), 2]), ([2, 1], [1, 2])):
            with self.subTest(xs=xs), self.assertRaises(ValueError):
                self.plot.set_data([("错误", "#335f74", xs, ys, False)])
            self.assertIs(self.plot.series, original)
        for bounds in ((2, 1), (1, 1), (float("nan"), 2)):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                self.plot.set_view_range(*bounds)

    def test_empty_and_single_point_plots_remain_finite(self):
        for xs, ys in (([], []), ([101], [1000])):
            self.plot.reset_view()
            self.plot.set_data([("记录", "#335f74", xs, ys, False)])
            self.assertTrue(all(math.isfinite(value) for value in self.plot.geometry_data()))
            ET.fromstring(self.plot.svg())


if __name__ == "__main__":
    unittest.main(verbosity=2)
