"""Analytic and canvas checks for the synchronized Fourier teaching animations.

All widgets belong to a withdrawn test window. Fixed viewport dimensions make
the pixel assertions repeatable without opening or changing a user's window.
"""
import math
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

import numpy as np

from controllab.core.fourier_lab import Component, path_reconstruct
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.plot_widget import Plot
from controllab.ui.signal_lab import SignalLab
from tests.test_signal_workflow import ScrollFrame


class FourierTeachingAnimationTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, trace: self.errors.append(str(value))
        apply_styles(self.root, "Microsoft YaHei UI")
        self.lab = SignalLab(self.root, Plot, ScrollFrame, PALETTE, "Microsoft YaHei UI", tk.StringVar())
        self.lab.pack(fill="both", expand=True)
        self.lab.open_fourier()
        self.ui = self.lab.fourier_lab
        self.animation = self.ui.synthesis_animation
        self.dimensions = []
        for canvas in (self.animation.canvas, self.ui.path_canvas):
            for name, value in (("winfo_width", 1000), ("winfo_height", 600)):
                viewport = patch.object(canvas, name, return_value=value)
                viewport.start()
                self.dimensions.append(viewport)
        self.root.update()

    def tearDown(self):
        self.lab.shutdown()
        self.root.update_idletasks()
        for viewport in reversed(self.dimensions):
            viewport.stop()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def select_tab(self, name):
        self.ui.tabs.select(self.ui.panes[name])
        self.root.update()

    def apply_components(self, components, duration=2):
        self.ui.components = list(components)
        self.ui.duration.set(str(duration))
        self.ui.refresh_components()
        self.assertTrue(self.ui.calculate_synthesis(), self.ui.message.get())
        self.animation.draw()

    def coords(self, canvas, tag):
        self.assertEqual(len(canvas.find_withtag(tag)), 1, tag)
        return canvas.coords(tag)

    def center(self, canvas, tag):
        left, top, right, bottom = self.coords(canvas, tag)
        return np.array([(left+right)/2, (top+bottom)/2])

    def test_three_frequency_sum_and_vectors_share_the_output_point_height(self):
        self.select_tab("synthesis")
        components = [Component(2, 1.2, 30), Component(7, .35, -45), Component(0, .4, 180)]
        self.apply_components(components)
        canvas = self.animation.canvas
        for progress in (0., .12345, .43789, .875, 1.):
            with self.subTest(progress=progress):
                self.ui.seek_animation(progress)
                seconds = progress*2
                angles = [2*math.pi*c.frequency*seconds+math.radians(c.phase) for c in components]
                expected = np.array([c.amplitude*math.cos(a) for c, a in zip(components, angles)])
                auxiliary = np.array([c.amplitude*math.sin(a) for c, a in zip(components, angles)])
                frame = self.animation.frame
                np.testing.assert_allclose(frame["values"], expected, atol=2e-14)
                self.assertAlmostEqual(frame["sum"], sum(expected), places=13)
                self.assertAlmostEqual(frame["auxiliary"], sum(auxiliary), places=13)
                self.assertAlmostEqual(frame["time"], seconds, places=14)
                cx, zero, unit = self.animation.regions["rotor"]
                start = np.array([cx, zero])
                for i in range(len(components)):
                    vector = self.coords(canvas, f"synthesis_vector_{i}")
                    np.testing.assert_allclose(vector[:2], start, atol=1e-10)
                    end = start+np.array([auxiliary[i], -expected[i]])*unit
                    np.testing.assert_allclose(vector[2:], end, atol=1e-10)
                    start = end
                point = self.center(canvas, "synthesis_output_point")
                endpoint = self.center(canvas, "synthesis_endpoint")
                np.testing.assert_allclose(endpoint, start, atol=1e-10)
                self.assertAlmostEqual(point[1], zero-sum(expected)*unit, places=10)
                self.assertAlmostEqual(endpoint[1], point[1], places=10)
                projection = self.coords(canvas, "synthesis_projection")
                np.testing.assert_allclose(projection[:2], endpoint, atol=1e-10)
                np.testing.assert_allclose(projection[2:], point, atol=1e-10)
                np.testing.assert_allclose(self.coords(canvas, "synthesis_output_trace")[-2:], point, atol=1e-10)

    def test_component_trace_points_use_each_components_actual_current_value(self):
        self.select_tab("synthesis")
        components = [Component(1, .7, -90), Component(3, 1.3, 40)]
        self.apply_components(components)
        self.ui.seek_animation(.13789)
        canvas = self.animation.canvas
        left, _, right, _ = self.animation.regions["output"]
        for _, _, _, row in self.animation.traces[1:]:
            i, baseline, unit = row
            c = components[i]
            value = c.amplitude*math.cos(2*math.pi*c.frequency*2*.13789+math.radians(c.phase))
            point = self.center(canvas, f"synthesis_point_{i}")
            np.testing.assert_allclose(point, [left+.13789*(right-left), baseline-value*unit], atol=1e-10)
            np.testing.assert_allclose(self.coords(canvas, f"synthesis_trace_{i}")[-2:], point, atol=1e-10)

    def test_dragging_a_waveform_pauses_and_updates_the_parent_timeline(self):
        self.select_tab("synthesis")
        self.animation.draw()
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.assertIsNotNone(self.ui.job)
        left, top, right, bottom = self.animation.regions["output"]
        self.animation.drag(SimpleNamespace(x=left+.373*(right-left), y=(top+bottom)/2))
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.assertAlmostEqual(self.ui.phase, .373, places=13)
        self.assertAlmostEqual(self.animation.progress, .373, places=13)
        self.assertAlmostEqual(self.ui.timeline_value.get(), .373, places=13)
        self.assertAlmostEqual(self.animation.frame["time"], .373*self.ui.synth_duration, places=13)
        self.animation.drag(SimpleNamespace(x=right+100, y=top+10))
        self.assertEqual(self.ui.phase, 1.)
        self.assertEqual(self.animation.progress, 1.)

    def test_editing_frequency_amplitude_and_phase_refreshes_applied_animation(self):
        self.select_tab("synthesis")
        actual_record = self.lab.dataset
        self.apply_components([Component(1, 1, -90), Component(2, .5, 0)])
        self.ui.seek_animation(.6)
        self.ui.component_list.selection_set("1")
        self.ui.select_component()
        self.ui.freq.set("4")
        self.ui.amp.set("1.7")
        self.ui.angle.set("65")
        self.ui.edit_component("edit")
        self.assertEqual(self.animation.components[1], Component(4, 1.7, 65))
        self.assertEqual(self.ui.phase, 0.)
        self.assertEqual(self.animation.progress, 0.)
        self.ui.seek_animation(.213)
        seconds = .426
        expected = math.sin(2*math.pi*seconds)+1.7*math.cos(8*math.pi*seconds+math.radians(65))
        self.assertAlmostEqual(self.animation.frame["sum"], expected, places=12)
        t, y = self.ui.synthetic
        np.testing.assert_allclose(y, np.sin(2*np.pi*t)+1.7*np.cos(8*np.pi*t+np.deg2rad(65)), atol=3e-14)
        self.assertIs(self.lab.dataset, actual_record)

    def test_dc_zero_amplitude_and_32_terms_have_finite_consistent_rendering(self):
        self.select_tab("synthesis")
        self.apply_components([Component(0, .8, 180), Component(9, 0, 33)])
        for progress in (0., .19, 1.):
            self.ui.seek_animation(progress)
            self.assertAlmostEqual(self.animation.frame["sum"], -.8, places=13)
        self.apply_components([Component(0, 0, 0), Component(7, 0, 90)])
        self.ui.seek_animation(.317)
        self.assertEqual(self.animation.frame["sum"], 0.)
        cx, zero, _ = self.animation.regions["rotor"]
        np.testing.assert_allclose(self.center(self.animation.canvas, "synthesis_endpoint"), [cx, zero])
        components = [Component(i, 1/(i+1), i*13-90) for i in range(32)]
        self.apply_components(components)
        self.animation.selected.set("32")
        self.animation.draw()
        self.ui.seek_animation(.23157)
        expected = sum(c.amplitude*math.cos(2*math.pi*c.frequency*.46314+math.radians(c.phase)) for c in components)
        self.assertAlmostEqual(self.animation.frame["sum"], expected, places=12)
        canvas = self.animation.canvas
        for i in range(32):
            self.coords(canvas, f"synthesis_vector_{i}")
        self.coords(canvas, "synthesis_point_31")
        for item in canvas.find_all():
            self.assertTrue(np.all(np.isfinite(canvas.coords(item))))

    def test_switching_tabs_cancels_synthesis_playback(self):
        self.select_tab("synthesis")
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.assertIsNotNone(self.ui.job)
        self.select_tab("path")
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.select_tab("analysis")
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)

    def test_small_viewport_scroll_keeps_components_reachable_and_drag_uses_content_y(self):
        self.select_tab("synthesis")
        self.apply_components([Component(i+1, .5, i*20) for i in range(4)])
        canvas = self.animation.canvas
        self.ui.seek_animation(.41)
        expected_sum = self.animation.frame["sum"]
        with patch.object(canvas, "winfo_width", return_value=520), \
                patch.object(canvas, "winfo_height", return_value=280):
            self.animation.draw()
            region = tuple(float(value) for value in canvas.cget("scrollregion").split())
            self.assertGreater(region[3], 280)
            self.assertEqual(self.animation.scrollbar.winfo_manager(), "pack")
            for i in range(4):
                point = self.center(canvas, f"synthesis_point_{i}")
                self.assertLess(point[1], region[3])
            self.assertAlmostEqual(self.animation.frame["sum"], expected_sum, places=13)
            canvas.yview_moveto(.7)
            self.assertGreater(canvas.canvasy(10), self.animation.regions["output"][1])
            left, _, right, _ = self.animation.regions["output"]
            self.animation.drag(SimpleNamespace(x=left+.62*(right-left), y=10))
            self.assertAlmostEqual(self.ui.phase, .62, places=13)
        with patch.object(canvas, "winfo_height", return_value=900):
            self.animation.draw()
            self.assertEqual(self.animation.scrollbar.winfo_manager(), "")
            self.assertAlmostEqual(self.ui.phase, .62, places=13)
            self.assertAlmostEqual(self.animation.progress, .62, places=13)

    def test_left_table_selection_highlights_that_component_and_shorter_signal_resets_selection(self):
        self.select_tab("synthesis")
        components = [Component(i+1, 1/(i+1), i*17) for i in range(8)]
        self.apply_components(components)
        self.ui.component_list.selection_set("7")
        self.ui.select_component()
        self.assertEqual(self.animation.selected.get(), "8")
        self.assertEqual(self.ui.freq.get(), "8")
        canvas = self.animation.canvas
        self.assertGreater(float(canvas.itemcget("synthesis_vector_7", "width")),
                           float(canvas.itemcget("synthesis_vector_0", "width")))
        self.coords(canvas, "synthesis_point_7")
        self.apply_components([Component(2, .3, 10)])
        self.assertEqual(self.animation.selected.get(), "1")
        self.assertEqual(tuple(self.animation.selector.cget("values")), ("1",))
        self.assertEqual(canvas.find_withtag("synthesis_point_7"), ())
        self.coords(canvas, "synthesis_point_0")

    def test_repeated_frames_keep_canvas_items_and_circle_bindings_bounded_and_hide_cancels_timer(self):
        self.select_tab("synthesis")
        self.animation.draw()
        synthesis_items = len(self.animation.canvas.find_all())
        for progress in np.linspace(.01, .99, 25):
            self.ui.seek_animation(float(progress))
            self.assertEqual(len(self.animation.canvas.find_all()), synthesis_items)
        self.select_tab("path")
        self.ui.draw_path()
        path_items = len(self.ui.path_canvas.find_all())
        circle_bindings = tuple(self.ui.path_canvas._tclCommands)
        for progress in np.linspace(.01, .99, 25):
            self.ui.seek_animation(float(progress))
            self.assertEqual(len(self.ui.path_canvas.find_all()), path_items)
            self.assertEqual(tuple(self.ui.path_canvas._tclCommands), circle_bindings)
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.assertIsNotNone(self.ui.job)
        self.ui.set_active(False)
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.ui.toggle_play()
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)

    def test_path_tip_matches_analytic_reconstruction_and_exact_trail_end(self):
        self.select_tab("path")
        self.ui.set_path_count(16)
        canvas = self.ui.path_canvas
        for progress in (.00013, .12345, .98765, 1.):
            with self.subTest(progress=progress):
                self.ui.seek_animation(progress)
                tip = self.center(canvas, "path_tip")
                np.testing.assert_allclose(self.coords(canvas, "path_trace")[-2:], tip, atol=1e-10)
                final_vector = self.coords(canvas, "path_vector_15")
                np.testing.assert_allclose(final_vector[-2:], tip, atol=1e-10)
                first_vector = self.coords(canvas, "path_vector_0")
                first_bin = self.ui.path_spec["order"][0]
                coefficient = self.ui.path_spec["coeff"][first_bin]
                scale = math.hypot(first_vector[2]-first_vector[0], first_vector[3]-first_vector[1])/abs(coefficient)
                expected = path_reconstruct(self.ui.path_spec, 16, progress)-self.ui.path_spec["coeff"][0]
                analytic_pixel = [first_vector[0]+expected.real*scale, first_vector[1]-expected.imag*scale]
                np.testing.assert_allclose(tip, analytic_pixel, atol=1e-9)

    def test_path_zero_circles_is_stationary_and_selection_keeps_trace_visible(self):
        self.select_tab("path")
        self.ui.set_path_count(0)
        canvas = self.ui.path_canvas
        self.ui.seek_animation(.1)
        first_tip = self.center(canvas, "path_tip")
        self.ui.seek_animation(.9)
        np.testing.assert_array_equal(self.center(canvas, "path_tip"), first_tip)
        self.assertEqual(canvas.find_withtag("path_vector"), ())
        self.assertIn("0 个旋转圆", canvas.itemcget("path_inspector", "text"))
        self.ui.set_path_count(4)
        self.ui.select_path_circle(3)
        self.assertEqual(self.ui.path_selected.get(), 3)
        self.assertEqual(canvas.itemcget("path_vector_3", "fill"), PALETTE["purple"])
        self.assertIn("#4", canvas.itemcget("path_inspector", "text"))
        self.ui.path_show_target.set(False)
        self.ui.draw_path()
        self.assertEqual(canvas.find_withtag("path_reference"), ())
        self.assertTrue(canvas.find_withtag("path_full_curve"))
        self.assertTrue(canvas.find_withtag("path_tip"))
        self.ui.seek_animation(.275)
        np.testing.assert_allclose(self.coords(canvas, "path_trace")[-2:], self.center(canvas, "path_tip"), atol=1e-10)


if __name__ == "__main__":
    unittest.main()
