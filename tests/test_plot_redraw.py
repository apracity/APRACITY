"""Resize scheduling against real Tk canvases; the root stays withdrawn."""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from controllab.ui.frequency_plot import FrequencyPlot
from controllab.ui.plot_widget import Plot


PLOT_TYPES = (Plot, FrequencyPlot)
COLOR = "#a45a36"


class PlotRedrawTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1024x768")
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, trace: self.errors.append(
            f"{kind.__name__}: {value}")
        self.root.update_idletasks()

    def tearDown(self):
        self.assertEqual(self.root.state(), "withdrawn")
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def make_plot(self, kind, parent=None):
        plot = kind(parent or self.root, "Resize test", "V", width=620, height=300)
        plot.place(x=0, y=0, width=620, height=300)
        self.root.update_idletasks()
        plot.set_data([("original", COLOR, [1, 2, 3], [0, 1, 0], False)])
        self.assertEqual((plot.winfo_width(), plot.winfo_height()), (620, 300))
        return plot

    def allocate(self, plot, width, height):
        plot.place_configure(width=width, height=height)
        self.root.update_idletasks()
        self.assertEqual((plot.winfo_width(), plot.winfo_height()), (width, height))

    @staticmethod
    def configure_event(plot, width, height):
        # A withdrawn Windows window suppresses native Configure delivery. Call
        # its bound handler explicitly while retaining real layout/idle/drawing.
        plot._on_configure(SimpleNamespace(widget=plot, width=width, height=height))

    def assert_curve_reaches_right_axis(self, plot, width):
        right = width - (24 if isinstance(plot, Plot) else 28)
        curves = [plot.coords(item) for item in plot.find_all()
                  if plot.type(item) == "line" and plot.itemcget(item, "fill") == COLOR
                  and len(plot.coords(item)) > 4]
        self.assertTrue(curves)
        self.assertAlmostEqual(max(max(coords[::2]) for coords in curves), right)

    def test_configure_burst_draws_once_at_final_actual_size(self):
        for kind in PLOT_TYPES:
            with self.subTest(plot=kind.__name__):
                plot = self.make_plot(kind)
                self.allocate(plot, 760, 340)
                with patch.object(plot, "redraw", wraps=plot.redraw) as redraw:
                    for width, height in ((660, 310), (700, 320), (760, 340), (760, 340)):
                        self.configure_event(plot, width, height)
                    self.assertEqual(redraw.call_count, 0)
                    self.root.update_idletasks()
                    self.assertEqual(redraw.call_count, 1)
                    self.assert_curve_reaches_right_axis(plot, 760)
                    # A later resize still schedules and paints its final size.
                    self.allocate(plot, 680, 320)
                    self.configure_event(plot, 680, 320)
                    self.root.update_idletasks()
                    self.assertEqual(redraw.call_count, 2)
                    self.assert_curve_reaches_right_axis(plot, 680)

    def test_unchanged_or_returned_size_does_not_rebuild_items(self):
        for kind in PLOT_TYPES:
            with self.subTest(plot=kind.__name__):
                plot = self.make_plot(kind)
                items = plot.find_all()
                with patch.object(plot, "redraw", wraps=plot.redraw) as redraw:
                    for _ in range(4):
                        self.configure_event(plot, 620, 300)
                    self.root.update_idletasks()
                    self.assertEqual(redraw.call_count, 0)
                    # The allocation returns to its drawn size before idle.
                    self.configure_event(plot, 700, 320)
                    self.configure_event(plot, 620, 300)
                    self.root.update_idletasks()
                    self.assertEqual(redraw.call_count, 0)
                    self.assertEqual(plot.find_all(), items)

    def test_set_data_is_synchronous_and_consumes_pending_resize(self):
        for kind in PLOT_TYPES:
            with self.subTest(plot=kind.__name__):
                plot = self.make_plot(kind)
                self.allocate(plot, 740, 330)
                self.configure_event(plot, 740, 330)
                with patch.object(plot, "redraw", wraps=plot.redraw) as redraw:
                    plot.set_data([("updated", COLOR, [1, 2, 3], [0, 2, 1], False)])
                    self.assertEqual(redraw.call_count, 1)
                    labels = [plot.itemcget(item, "text") for item in plot.find_all()
                              if plot.type(item) == "text"]
                    self.assertIn("updated", labels)
                    self.assert_curve_reaches_right_axis(plot, 740)
                    self.root.update_idletasks()
                    self.assertEqual(redraw.call_count, 1)

    def test_explicit_redraw_consumes_pending_resize(self):
        for kind in PLOT_TYPES:
            with self.subTest(plot=kind.__name__):
                plot = self.make_plot(kind)
                self.allocate(plot, 720, 330)
                self.configure_event(plot, 720, 330)
                with patch.object(plot, "redraw", wraps=plot.redraw) as redraw:
                    plot.redraw()
                    self.assertEqual(redraw.call_count, 1)
                    self.assert_curve_reaches_right_axis(plot, 720)
                    self.root.update_idletasks()
                    self.assertEqual(redraw.call_count, 1)

    def test_zoom_remains_synchronous_with_a_pending_resize(self):
        plot = self.make_plot(Plot)
        self.allocate(plot, 700, 330)
        self.configure_event(plot, 700, 330)
        with patch.object(plot, "redraw", wraps=plot.redraw) as redraw:
            plot.set_view_range(1.5, 2.5)
            self.assertEqual(redraw.call_count, 1)
            self.assertEqual(plot.visible_x_range(), (1.5, 2.5))
            self.assert_curve_reaches_right_axis(plot, 700)
            self.root.update_idletasks()
            self.assertEqual(redraw.call_count, 1)

    def test_destroy_cancels_tcl_callback_before_it_can_run(self):
        for kind in PLOT_TYPES:
            for destroy_parent in (False, True):
                with self.subTest(plot=kind.__name__, destroy_parent=destroy_parent):
                    host = tk.Frame(self.root)
                    host.place(x=0, y=0, width=900, height=500)
                    plot = self.make_plot(kind, host)
                    self.allocate(plot, 700, 320)
                    self.configure_event(plot, 700, 320)
                    pending = plot._resize_after
                    self.assertIsNotNone(pending)
                    self.assertIn(pending, self.root.tk.call("after", "info"))
                    with patch.object(plot, "redraw", wraps=plot.redraw) as redraw:
                        (host if destroy_parent else plot).destroy()
                        self.assertNotIn(pending, self.root.tk.call("after", "info"))
                        self.root.update()
                        self.assertEqual(redraw.call_count, 0)


if __name__ == "__main__":
    unittest.main()
