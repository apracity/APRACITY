"""Filter source ownership, applied results, canvas interactions and playback."""
import csv
import math
from pathlib import Path
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from controllab.core.fourier_lab import Component
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.plot_widget import Plot
from controllab.ui.signal_lab import SignalLab
from tests.test_signal_workflow import ScrollFrame


class FourierFilterUITests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, tb: self.errors.append(str(value))
        apply_styles(self.root, "Microsoft YaHei UI")
        self.lab = SignalLab(self.root, Plot, ScrollFrame, PALETTE, "Microsoft YaHei UI", tk.StringVar())
        self.lab.pack(fill="both", expand=True)
        self.lab.open_fourier()
        self.ui = self.lab.fourier_lab
        self.panel = self.ui.filter_panel
        self.dimensions = []
        # Hidden test windows keep the user's windows untouched; allocate real
        # Canvas coordinate systems rather than depending on desktop geometry.
        for canvas in (self.panel.time_plot, self.panel.frequency_plot):
            for method, value in (("winfo_width", 900), ("winfo_height", 260)):
                size = patch.object(canvas, method, return_value=value)
                size.start()
                self.dimensions.append(size)
        self.select_filter()
        self.panel.time_plot.redraw()
        self.panel.frequency_plot.redraw()

    def tearDown(self):
        self.lab.shutdown()
        self.root.update_idletasks()
        for size in reversed(self.dimensions):
            size.stop()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def select_filter(self):
        self.ui.tabs.select(self.ui.panes["filter"])
        self.root.update()

    def frequency_event(self, frequency):
        left, top, right, bottom, low, high = self.panel.regions["spectrum"]
        return SimpleNamespace(x=left+(frequency-low)/(high-low)*(right-left), y=(top+bottom)/2)

    def wait_applied(self):
        deadline = time.monotonic()+2
        while self.panel.pending is not None and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.005)
        self.assertIsNone(self.panel.pending, "Dragged filter was not applied within the bounded wait")

    def test_bypass_preserves_every_sample_and_owns_a_copy_of_the_input(self):
        t = np.arange(301)/50
        values = .7+np.sin(2*np.pi*3*t)+.15*np.cos(2*np.pi*11*t)
        self.lab.set_data(t, values, name="滤波独立输入")
        self.select_filter()
        self.panel.method.set("旁路")
        self.panel.frequency.set("not a frequency")
        self.panel.quality.set("nan")
        self.assertTrue(self.panel.load_source("recording"), self.panel.status.get())
        result = self.panel.result
        np.testing.assert_array_equal(result.input, values)
        np.testing.assert_array_equal(result.output, values)
        np.testing.assert_array_equal(result.input_amplitude, result.output_amplitude)
        original = self.lab.dataset
        self.assertEqual(self.panel.source_kind, "recording")
        self.assertIn("实际记录快照", self.panel.source_note.get())
        original["signal"][0] = 99.
        self.assertEqual(result.input[0], values[0])
        self.assertEqual(self.panel.source_record["signal"][0], values[0])
        self.assertIs(self.lab.dataset, original)
        self.assertIn("旁路", self.panel.status.get())

    def test_changing_synthetic_components_updates_only_a_synthetic_source(self):
        original = self.lab.dataset
        self.assertTrue(self.panel.load_source("synthetic"))
        self.ui.components = [Component(2, .8, 45)]
        self.ui.refresh_components()
        self.assertTrue(self.ui.calculate_synthesis())
        np.testing.assert_array_equal(self.panel.result.input, self.ui.synthetic[1])
        self.assertIs(self.lab.dataset, original)
        self.assertTrue(self.panel.load_source("recording"))
        recording_result = self.panel.result
        recording_snapshot = self.panel.source_record
        self.ui.components = [Component(7, 1.3, -70)]
        self.ui.refresh_components()
        self.assertTrue(self.ui.calculate_synthesis())
        self.assertIs(self.panel.result, recording_result)
        self.assertIs(self.panel.source_record, recording_snapshot)
        self.assertEqual(self.panel.source_kind, "recording")
        self.assertIs(self.lab.dataset, original)

    def test_new_recording_keeps_the_filter_snapshot_until_explicitly_read(self):
        self.assertTrue(self.panel.load_source("recording"))
        previous = self.panel.result
        t = np.arange(401)/80
        values = np.sin(2*np.pi*5*t)
        self.lab.set_data(t, values, name="下一份采集记录", live=True)
        self.assertIs(self.panel.result, previous)
        self.assertNotIn("下一份采集记录", self.panel.source_note.get())
        self.assertTrue(self.panel.load_source("recording"))
        self.assertIn("下一份采集记录", self.panel.source_note.get())
        np.testing.assert_array_equal(self.panel.result.input, values)
        self.assertAlmostEqual(self.panel.result.sample_rate, 80)

    def test_fixing_parameters_after_a_failed_synthetic_refresh_loads_the_new_signal(self):
        self.assertTrue(self.panel.load_source("synthetic"))
        previous = self.panel.result
        self.panel.frequency.set("nan")
        self.ui.components = [Component(4, .6, 65)]
        self.ui.refresh_components()
        self.assertTrue(self.ui.calculate_synthesis())
        latest = self.ui.synthetic[1].copy()
        self.assertIs(self.panel.result, previous)
        self.assertTrue(self.panel.source_error)
        self.assertEqual(self.panel.pending_source_kind, "synthetic")
        self.panel.frequency.set("3")
        self.assertTrue(self.panel.apply_filter(), self.panel.status.get())
        self.assertIsNot(self.panel.result, previous)
        np.testing.assert_array_equal(self.panel.result.input, latest)
        np.testing.assert_array_equal(self.panel.source_record["signal"], latest)
        self.assertFalse(self.panel.source_error)
        self.assertFalse(self.panel.dirty)
        self.assertIsNone(self.panel.pending_source_kind)
        self.assertEqual(self.panel.source_kind, "synthetic")

    def test_pending_recording_read_is_not_replaced_by_an_unrelated_synthetic_edit(self):
        previous = self.panel.result
        malformed = {"t": [0, .01, .024, .03, .04], "signal": [1, 2, 3, 4, 5]}
        with patch.object(self.panel, "get_recording", return_value=malformed):
            self.assertFalse(self.panel.load_source("recording"))
            self.ui.components = [Component(3, .9, 20)]
            self.ui.refresh_components()
            self.assertTrue(self.ui.calculate_synthesis())
        self.assertIs(self.panel.result, previous)
        self.assertTrue(self.panel.source_error)
        self.assertEqual(self.panel.pending_source_kind, "recording")
        t = np.arange(401)/80
        values = .4+np.cos(2*np.pi*5*t)
        self.lab.set_data(t, values, name="修复时间戳后的实际记录")
        self.select_filter()
        self.assertTrue(self.panel.apply_filter(), self.panel.status.get())
        self.assertEqual(self.panel.source_kind, "recording")
        self.assertIsNone(self.panel.pending_source_kind)
        np.testing.assert_array_equal(self.panel.result.input, values)
        self.assertIn("修复时间戳后的实际记录", self.panel.source_note.get())

    def test_invalid_parameters_preserve_applied_result_and_block_export(self):
        old = self.panel.result
        self.panel.frequency.set("nan")
        self.assertFalse(self.panel.apply_filter())
        self.assertIs(self.panel.result, old)
        self.assertTrue(self.panel.dirty)
        self.assertIn("未应用", self.panel.status.get())
        with self.assertRaisesRegex(ValueError, "应用滤波参数"):
            self.panel.export_rows()
        self.panel.method.set("陷波")
        self.panel.frequency.set("7")
        self.panel.quality.set("0")
        self.assertFalse(self.panel.apply_filter())
        self.assertIs(self.panel.result, old)
        self.panel.quality.set("10")
        self.assertTrue(self.panel.apply_filter(), self.panel.status.get())
        self.assertFalse(self.panel.dirty)
        self.assertEqual(self.panel.result.kind, "notch")
        self.assertAlmostEqual(self.panel.result.frequency, 7)

    def test_failed_source_read_keeps_and_identifies_the_previous_snapshot(self):
        previous, snapshot = self.panel.result, self.panel.source_record
        previous_note = self.panel.source_note.get()
        malformed = {"t": [0, .01, .024, .03, .04], "signal": [1, 2, 3, 4, 5], "name": "不规则新记录"}
        with patch.object(self.panel, "get_recording", return_value=malformed):
            self.assertFalse(self.panel.load_source("recording"))
        self.assertIs(self.panel.result, previous)
        self.assertIs(self.panel.source_record, snapshot)
        self.assertTrue(self.panel.source_error)
        self.assertIn("读取失败", self.panel.status.get())
        self.assertIn("上次已应用快照", self.panel.status.get())
        self.assertEqual(self.panel.source_note.get(), previous_note)
        with self.assertRaisesRegex(ValueError, "成功读取输入"):
            self.panel.export_rows()
        self.assertTrue(self.panel.load_source("synthetic"))
        self.assertFalse(self.panel.source_error)

    def test_unstable_notch_bandwidth_is_rejected_without_replacing_the_applied_result(self):
        previous = self.panel.result
        self.panel.method.set("陷波")
        self.panel.frequency.set("7")
        self.panel.quality.set("0.1")
        self.assertFalse(self.panel.apply_filter())
        self.assertIs(self.panel.result, previous)
        self.assertTrue(self.panel.dirty)
        self.assertIn("未应用", self.panel.status.get())
        with self.assertRaisesRegex(ValueError, "应用滤波参数"):
            self.panel.export_rows()

    def test_dragging_filter_pauses_playback_and_coalesces_into_one_applied_result(self):
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        previous = self.panel.result
        self.panel.place_filter(self.frequency_event(7.))
        first_pending = self.panel.pending
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.assertIsNotNone(first_pending)
        self.assertTrue(self.panel.dirty)
        self.assertAlmostEqual(float(self.panel.frequency.get()), 7.)
        self.panel.place_filter(self.frequency_event(5.))
        self.assertNotEqual(self.panel.pending, first_pending)
        self.assertNotIn(first_pending, self.root.tk.call("after", "info"))
        self.wait_applied()
        self.assertFalse(self.panel.dirty)
        self.assertIsNot(self.panel.result, previous)
        self.assertAlmostEqual(self.panel.result.frequency, 5.)
        self.assertIn("fc=5", self.panel.time_plot.title)

    def test_right_click_probe_changes_inspection_without_reapplying_the_filter(self):
        previous = self.panel.result
        cutoff = self.panel.frequency.get()
        self.panel.probe_at(self.frequency_event(7.))
        self.assertEqual(self.panel.frequency.get(), cutoff)
        self.assertIs(self.panel.result, previous)
        self.assertFalse(self.panel.dirty)
        self.assertIsNone(self.panel.pending)
        self.assertAlmostEqual(float(self.panel.probe_frequency.get()), 7.)
        self.assertIn("7 Hz", self.panel.inspector.get())
        self.assertIn("17.60%", self.panel.inspector.get())
        self.assertIn("-143.93", self.panel.inspector.get())

    def test_time_drag_pauses_and_maps_both_points_to_the_same_actual_sample(self):
        self.ui.toggle_play()
        left, top, right, bottom, low, high = self.panel.regions["time"]
        seconds = self.panel.result.t[-1]*.375
        self.panel.drag_time(SimpleNamespace(x=left+(seconds-low)/(high-low)*(right-left), y=(top+bottom)/2))
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.assertAlmostEqual(self.ui.phase, .375)
        self.assertAlmostEqual(self.ui.timeline_value.get(), .375)
        sample = int(.375*(len(self.panel.result.t)-1))
        self.assertEqual(self.panel.frame["sample"], sample)
        self.assertEqual(self.panel.frame["input"], self.panel.result.input[sample])
        self.assertEqual(self.panel.frame["output"], self.panel.result.output[sample])
        geometry = self.panel.time_plot.cached_geometry
        left, top, right, bottom, lo, hi, _ = geometry
        expected_x = left+(self.panel.result.t[sample]-low)/(high-low)*(right-left)
        for tag, value in (("filter_input_point", self.panel.result.input[sample]),
                           ("filter_output_point", self.panel.result.output[sample])):
            x1, y1, x2, y2 = self.panel.time_plot.coords(tag)
            self.assertAlmostEqual((x1+x2)/2, expected_x)
            self.assertAlmostEqual((y1+y2)/2, bottom-(value-lo)/(hi-lo)*(bottom-top))

    def test_leaving_the_filter_cancels_both_pending_updates_and_parent_playback(self):
        self.panel.place_filter(self.frequency_event(7.))
        pending = self.panel.pending
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.ui.tabs.select(self.ui.panes["path"])
        self.root.update()
        self.assertFalse(self.panel.active)
        self.assertIsNone(self.panel.pending)
        self.assertNotIn(pending, self.root.tk.call("after", "info"))
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.select_filter()
        self.panel.place_filter(self.frequency_event(9.))
        self.lab.close_fourier()
        self.assertFalse(self.panel.active)
        self.assertIsNone(self.panel.pending)

    def test_csv_exports_applied_input_and_output_and_refuses_unapplied_parameters(self):
        result = self.panel.result
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)/"filter.csv"
            with patch("controllab.ui.fourier_ui.filedialog.asksaveasfilename", return_value=str(target)):
                self.ui.export()
            with target.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.reader(stream)
                self.assertEqual(next(reader), ["t", "input", "filtered"])
                rows = np.asarray([[float(value) for value in row] for row in reader])
            np.testing.assert_array_equal(rows[:, 0], result.t)
            np.testing.assert_array_equal(rows[:, 1], result.input)
            np.testing.assert_array_equal(rows[:, 2], result.output)
            self.panel.frequency.set("8")
            with patch("controllab.ui.fourier_ui.filedialog.asksaveasfilename") as choose_file:
                self.ui.export()
            choose_file.assert_not_called()
            self.assertIn("应用滤波参数", self.ui.message.get())

    def test_playback_uses_cached_results_and_does_not_accumulate_canvas_items(self):
        before = self.panel.result
        self.panel.set_progress(.01)
        initial_items = len(self.panel.time_plot.find_all())
        with patch("controllab.ui.fourier_filter.filter_experiment") as compute:
            for progress in np.linspace(.02, .98, 20):
                self.ui.seek_animation(float(progress))
                self.assertEqual(len(self.panel.time_plot.find_all()), initial_items)
            compute.assert_not_called()
        self.assertIs(self.panel.result, before)
        self.assertEqual(len(self.panel.frequency_plot.find_withtag("filter_gain_axis")), 3)
        gain_lines = len(self.panel.frequency_plot.find_all())
        for _ in range(4):
            self.panel.frequency_plot.redraw()
            self.assertEqual(len(self.panel.frequency_plot.find_all()), gain_lines)

    def test_odd_sample_count_full_spectrum_reaches_nyquist_beyond_the_last_fft_bin(self):
        t = np.arange(301)/100
        values = np.cos(2*np.pi*7*t)
        self.lab.set_data(t, values, name="奇数点频谱范围")
        self.select_filter()
        self.assertTrue(self.panel.load_source("recording"))
        self.panel.frequency_plot.reset_view()
        result = self.panel.result
        nyquist = result.sample_rate/2
        self.assertLess(result.frequencies[-1], nyquist)
        low, high = self.panel.frequency_plot.visible_x_range()
        self.assertEqual(low, 0.)
        self.assertAlmostEqual(high, nyquist)
        left, _, right, _, low, high = self.panel.regions["spectrum"]
        gain = self.panel.frequency_plot.coords("filter_gain")
        self.assertAlmostEqual(gain[0], left)
        self.assertAlmostEqual(gain[-2], right)
        self.assertAlmostEqual(high, nyquist)

    def test_gain_curve_and_drag_mapping_remain_correct_when_zoomed_between_fft_bins(self):
        plot = self.panel.frequency_plot
        plot.set_view_range(4.001, 4.002)
        left, top, right, bottom, low, high = self.panel.regions["spectrum"]
        self.assertAlmostEqual(low, 4.001)
        self.assertAlmostEqual(high, 4.002)
        gain = np.asarray(plot.coords("filter_gain")).reshape(-1, 2)
        self.assertGreater(len(gain), 10)
        self.assertTrue(np.all(np.isfinite(gain)))
        self.assertAlmostEqual(gain[0, 0], left)
        self.assertAlmostEqual(gain[-1, 0], right)
        self.assertGreaterEqual(float(np.min(gain[:, 1])), top)
        self.assertLessEqual(float(np.max(gain[:, 1])), bottom)
        # Independent bilinear-transform magnitude of a second-order lowpass.
        frequency = (low+high)/2
        fs, cutoff = self.panel.result.sample_rate, self.panel.result.frequency
        ratio = math.tan(math.pi*frequency/fs)/math.tan(math.pi*cutoff/fs)
        expected = 1/math.sqrt(1+ratio**4)
        middle = gain[len(gain)//2]
        observed = (bottom-middle[1])/(bottom-top)*1.12
        self.assertAlmostEqual(observed, expected, places=10)
        requested = 4.00175
        self.panel.place_filter(self.frequency_event(requested))
        self.assertAlmostEqual(float(self.panel.frequency.get()), requested)
        self.wait_applied()
        self.assertAlmostEqual(self.panel.result.frequency, requested)
        self.assertEqual(plot.visible_x_range(), (low, high))
        marker = plot.coords("filter_marker")
        expected_x = left+(requested-low)/(high-low)*(right-left)
        self.assertAlmostEqual(marker[0], expected_x, places=6)
        self.assertAlmostEqual(marker[2], expected_x, places=6)


if __name__ == "__main__":
    unittest.main()
