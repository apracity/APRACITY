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
        self.assertEqual(len(ui.tabs.tabs()), 5)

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
        self.ui.tabs.select(self.ui.panes["synthesis"])
        self.root.update()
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

    def test_opens_current_recording_instead_of_a_synthetic_default(self):
        self.assertEqual(self.ui.source_kind, "recording")
        self.assertEqual(self.ui.current_tab(), "analysis")
        np.testing.assert_array_equal(self.ui.spectrum["signal"], self.lab.dataset["signal"])
        self.assertIn(self.lab.dataset["name"], self.ui.source_banner.get())

    def test_first_open_with_irregular_record_does_not_fall_back_to_demo(self):
        self.ui.shutdown()
        self.ui.destroy()
        self.lab.fourier_lab = None
        self.lab.set_data([0, .01, .024, .03, .04], [1, 2, 3, 4, 5], name="首次打开的不规则记录")
        self.lab.open_fourier()
        self.ui = self.lab.fourier_lab
        self.assertIsNone(self.ui.spectrum)
        self.assertIn("首次打开的不规则记录", self.ui.source_banner.get())
        self.assertIn("已清除旧图", self.ui.source_banner.get())
        self.assertIn("重采样", self.ui.analysis_state.get())

    def test_manual_serial_handoff_replaces_old_synthetic_plot(self):
        from controllab.io.serial_transport import ProtocolParser, encode_frame
        from controllab.ui.debug_ui import DebugPanel
        self.ui.load_analysis("synthetic", select=True)
        self.assertEqual(len(self.ui.spectrum["signal"]), 200)
        def receive(data, navigate=False, live=False):
            self.lab.set_data(data["t"], data["signal"], name=data["name"], u=data["u"], r=data["r"],
                              seq=data.get("seq"), transport_stats=data.get("transport_stats"), live=live)
        with patch("controllab.ui.debug_ui.list_ports", return_value=[]):
            panel = DebugPanel(self.root, Plot, PALETTE, "Microsoft YaHei UI", tk.StringVar(), receive)
        try:
            parser = ProtocolParser()
            panel.rows = parser.feed(b"".join(encode_frame(i, i*20, .5, 2+np.sin(2*np.pi*3*i/50), 1)
                                               for i in range(600)))
            panel.source_name = "串口采集交接验证"
            self.assertTrue(panel.publish(navigate=True))
            self.root.update()
            self.assertEqual(self.ui.current_tab(), "analysis")
            self.assertEqual(self.ui.source_kind, "recording")
            self.assertEqual(len(self.ui.spectrum["signal"]), 600)
            self.assertAlmostEqual(self.ui.spectrum["sample_rate"], 50)
            self.assertEqual(self.ui.source_record["seq"], list(range(600)))
            self.assertIn("串口采集交接验证", self.ui.source_banner.get())
        finally:
            panel.shutdown()
            panel.destroy()

    def test_live_snapshot_is_stable_and_refresh_notice_is_explicit(self):
        old = self.ui.spectrum
        t = np.arange(300)/50
        self.lab.set_data(t, np.sin(t*4), name="持续采集", live=True)
        self.assertIs(self.ui.spectrum, old)
        self.assertIn("有新采集数据", self.ui.source_banner.get())
        self.assertIn("上次快照", self.ui.source_banner.get())
        self.ui.load_analysis("recording")
        self.assertEqual(len(self.ui.spectrum["signal"]), 300)

    def test_band_result_handoff_preserves_metadata_without_double_filtering(self):
        t = np.arange(500)/50
        expected = 2+np.sin(2*np.pi*2*t)
        y = expected+.3*np.cos(2*np.pi*12*t)
        u, r, seq = [1.]*500, [3.]*500, list(range(500))
        self.lab.set_data(t, y, u=u, r=r, seq=seq, name="设备原始记录")
        self.ui.band_high.set("5")
        self.assertTrue(self.ui.update_analysis())
        snapshot = self.ui.spectrum
        self.assertTrue(self.ui.send_reconstructed())
        np.testing.assert_allclose(self.lab.dataset["signal"], expected, atol=4e-14)
        np.testing.assert_array_equal(self.lab.result.processed, self.lab.dataset["signal"])
        self.assertEqual(self.lab.key(), "raw")
        self.assertEqual(self.lab.dataset["u"], u)
        self.assertEqual(self.lab.dataset["r"], r)
        self.assertEqual(self.lab.dataset["seq"], seq)
        self.assertEqual(self.lab.last_fourier_processing["high"], 5)
        self.assertIs(self.ui.spectrum, snapshot)
        self.assertFalse(self.ui.active)
        self.ui.restore_source()
        np.testing.assert_array_equal(self.lab.dataset["signal"], y)
        self.assertEqual(self.lab.dataset["name"], "设备原始记录")

    def test_irregular_manual_handoff_clears_stale_demo_instead_of_faking_success(self):
        self.ui.load_analysis("synthetic")
        self.lab.set_data([0, .01, .024, .03, .04], [1, 2, 3, 4, 5], name="不规则记录")
        self.assertIsNone(self.ui.spectrum)
        self.assertEqual(self.ui.reconstruction_plot.series, [])
        self.assertIn("已清除旧图", self.ui.source_banner.get())
        self.assertFalse(self.ui.send_reconstructed())

    def test_constant_record_dc_removal_is_zero_and_returned_as_such(self):
        t = np.arange(200)/50
        self.lab.set_data(t, [-.000133]*200, truth=[0.]*200, name="静止采集")
        self.ui.remove_mean.set(True)
        self.assertTrue(self.ui.update_analysis())
        np.testing.assert_array_equal(self.ui.reconstructed, 0)
        self.assertIn("整段读数相同", self.ui.analysis_state.get())
        self.assertTrue(self.ui.send_reconstructed())
        np.testing.assert_array_equal(self.lab.dataset["signal"], 0)
        self.assertIsNone(self.lab.dataset["truth"])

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
                    self.assertEqual(len(rows[0]), 5 if mode in ("path", "principle") else 3 if mode in ("analysis", "filter") else 2)


if __name__ == "__main__":
    unittest.main()
