"""Offline widget workflows: handoff, rejected edits, playback ownership and export."""
import csv
from pathlib import Path
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.plot_widget import Plot
from controllab.ui.signal_lab import SignalLab
from tests.test_signal_workflow import ScrollFrame


class FourierUITests(unittest.TestCase):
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
        self.root.update()

    def tearDown(self):
        self.lab.shutdown()
        self.root.update_idletasks()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def test_lazy_cached_embedded_view_does_not_open_a_window(self):
        ui = self.ui
        self.lab.close_fourier()
        self.lab.open_fourier()
        self.assertIs(self.lab.fourier_lab, ui)
        self.assertIs(ui.winfo_toplevel(), self.root)
        self.assertTrue(ui.active)
        self.assertEqual(len(ui.tabs.tabs()), 3)

    def test_invalid_edit_preserves_components_and_applied_result(self):
        previous, result = list(self.ui.components), self.ui.synthetic
        self.ui.freq.set("nan")
        self.ui.edit_component("add")
        self.assertEqual(self.ui.components, previous)
        self.assertIs(self.ui.synthetic, result)
        self.assertIn("未应用", self.ui.message.get())
        self.ui.fs.set("0")
        self.assertFalse(self.ui.calculate_synthesis())
        self.assertIs(self.ui.synthetic, result)

    def test_covered_controls_are_excluded_from_keyboard_traversal(self):
        from controllab.ui.navigation_focus import _registries
        registry = _registries[self.root]
        self.assertFalse(registry._active(str(self.lab.time_plot)))
        self.assertTrue(registry._active(str(self.ui.component_list)))
        self.lab.close_fourier()
        self.assertTrue(registry._active(str(self.lab.time_plot)))

    def test_custom_components_change_output_and_signal_handoff_is_explicit(self):
        original = self.lab.dataset
        self.ui.wave_name.set("正弦")
        self.ui.apply_wave()
        self.ui.freq.set("3")
        self.ui.amp.set("2")
        self.ui.angle.set("30")
        self.ui.edit_component("add")
        t, y = self.ui.synthetic
        np.testing.assert_allclose(y, np.sin(2*np.pi*t)+2*np.cos(6*np.pi*t+np.pi/6), atol=2e-14)
        self.assertIs(self.lab.dataset, original)
        self.ui.send_synthetic()
        np.testing.assert_allclose(self.lab.dataset["signal"], y)
        self.assertEqual(self.lab.dataset["name"], "傅里叶合成（模拟）")
        self.assertIsNone(self.lab.dataset["truth"])
        self.assertIsNone(self.lab.dataset["u"])
        self.assertFalse(self.ui.active)

    def test_recording_snapshot_and_complete_reconstruction(self):
        t = np.arange(101)/50
        y = .7+np.sin(t*8)
        self.lab.set_data(t, y, name="真实记录快照")
        self.assertTrue(self.ui.load_analysis("recording"))
        self.lab.dataset["signal"][0] = 999
        self.assertAlmostEqual(self.ui.spectrum["signal"][0], .7)
        self.ui.keep_all()
        np.testing.assert_allclose(self.ui.reconstructed, y, atol=1e-14)
        self.assertTrue(self.ui.reconstruction_plot.series[1][4])
        self.assertFalse(self.ui.reconstruction_plot.series[0][4])

    def test_frequency_selection_shows_its_individual_contribution(self):
        self.ui.wave_name.set("正弦")
        self.ui.apply_wave()
        self.ui.load_analysis("synthetic")
        k = self.ui.spectrum["order"][0]
        self.ui.bin_list.selection_set(str(k))
        self.ui.select_bin()
        selected = self.ui.reconstruction_plot.series[2]
        np.testing.assert_allclose(selected[3], self.ui.synthetic[1], atol=3e-14)
        self.assertIn("选中", selected[0])

    def test_irregular_recording_does_not_replace_previous_spectrum(self):
        old = self.ui.spectrum
        self.lab.dataset = {"t": [0, .1, .24, .3], "signal": [1, 2, 3, 4], "name": "bad"}
        self.assertFalse(self.ui.load_analysis("recording"))
        self.assertIs(self.ui.spectrum, old)
        self.assertIn("重采样", self.ui.message.get())

    def test_pause_cancelled_on_close_sidebar_hide_tab_switch_and_shutdown(self):
        self.ui.tabs.select(self.ui.panes["path"])
        self.root.update()
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.assertIsNotNone(self.ui.job)
        self.lab.fourier_page_visible(False)
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.lab.fourier_page_visible(True)
        self.ui.toggle_play()
        self.ui.tabs.select(self.ui.panes["analysis"])
        self.root.update()
        self.assertFalse(self.ui.playing)
        self.ui.tabs.select(self.ui.panes["path"])
        self.root.update()
        self.ui.toggle_play()
        self.lab.close_fourier()
        self.assertIsNone(self.ui.job)
        self.lab.open_fourier()
        self.ui.toggle_play()
        self.ui.shutdown()
        self.assertIsNone(self.ui.job)

    def test_animation_advances_and_can_step_while_paused(self):
        self.ui.tabs.select(self.ui.panes["path"])
        self.root.update()
        self.ui.toggle_play()
        self.ui.after_cancel(self.ui.job)
        self.ui.last_tick = time.monotonic()-.1
        self.ui.tick()
        self.assertGreater(self.ui.phase, .015)
        self.ui.pause()
        old = self.ui.phase
        self.ui.step()
        self.assertAlmostEqual(self.ui.phase, old+.01)
        self.assertIsNone(self.ui.job)

    def test_hand_drawn_stroke_and_reset_do_not_mutate_recording(self):
        old = self.lab.dataset
        self.ui.enable_drawing()
        self.ui.stroke_start(SimpleNamespace(x=20, y=20))
        for x, y in ((120, 20), (120, 140), (20, 140), (20, 20)):
            self.ui.stroke_move(SimpleNamespace(x=x, y=y))
        self.ui.stroke_end(SimpleNamespace(x=20, y=20))
        self.assertFalse(self.ui.draw_mode)
        self.assertEqual(len(self.ui.path_spec["points"]), 512)
        self.ui.circle_count.set("999")
        previous = self.ui.path_curve
        self.assertFalse(self.ui.update_path())
        self.assertIs(self.ui.path_curve, previous)
        self.ui.reset()
        self.assertEqual(self.ui.circle_count.get(), "16")
        self.assertEqual(self.ui.freq.get(), "1")
        self.assertEqual(self.ui.adjustments[0][1].get(), "0.1")
        self.assertIs(self.lab.dataset, old)

    def test_csv_export_all_three_experiments_matches_applied_data(self):
        with tempfile.TemporaryDirectory() as directory:
            for mode in self.ui.panes:
                with self.subTest(mode=mode):
                    self.ui.tabs.select(self.ui.panes[mode])
                    self.root.update()
                    path = Path(directory)/f"{mode}.csv"
                    with patch("controllab.ui.fourier_ui.filedialog.asksaveasfilename", return_value=str(path)):
                        self.ui.export()
                    with path.open(encoding="utf-8-sig", newline="") as stream:
                        rows = list(csv.reader(stream))
                    self.assertGreater(len(rows), 100)
                    self.assertEqual(len(rows[0]), 5 if mode == "path" else 3 if mode == "analysis" else 2)


if __name__ == "__main__":
    unittest.main()
