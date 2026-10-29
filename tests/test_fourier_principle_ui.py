"""Hidden-window workflows for the linked Fourier explanation and handoff."""
import time
import csv
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import numpy as np

from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.plot_widget import Plot
from controllab.ui.signal_lab import SignalLab
from tests.test_signal_workflow import ScrollFrame


class FourierPrincipleUITests(unittest.TestCase):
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
        self.p = self.ui.principle
        self.root.update()

    def tearDown(self):
        self.lab.shutdown()
        self.root.update_idletasks()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def known_example(self):
        self.ui.known_frequency_example()
        self.ui.show_principle()
        self.root.update()
        self.assertEqual(self.ui.current_tab(), "principle")
        self.assertEqual(self.ui.source_kind, "synthetic")
        self.assertIn("波形叠加", self.ui.source_banner.get())

    def test_main_frequency_and_adjacent_bin_have_different_winding_averages(self):
        self.known_example()
        self.p.strongest()
        self.assertAlmostEqual(self.p.probe["frequency"], 2)
        self.assertAlmostEqual(self.p.probe["amplitude"], 1)
        self.assertAlmostEqual(abs(self.p.probe["coefficient"]), .5)
        self.p.offset()
        self.assertAlmostEqual(self.p.probe["frequency"], 2.5)
        self.assertLess(abs(self.p.probe["coefficient"]), 1e-13)
        self.assertLess(self.p.probe["amplitude"], 1e-13)
        self.p.strongest()
        self.assertAlmostEqual(self.p.probe["frequency"], 2)

    def test_synthetic_parameter_changes_refresh_linked_record_without_replacing_actual_input(self):
        actual = self.lab.dataset
        self.known_example()
        self.ui.component_list.selection_set("1")
        self.ui.select_component()
        self.ui.amp.set("2")
        self.ui.angle.set("45")
        self.ui.edit_component("edit")
        self.p.strongest()
        self.assertAlmostEqual(self.p.probe["amplitude"], 2)
        self.assertAlmostEqual(np.rad2deg(self.p.probe["phase"]), 45)
        self.assertIs(self.lab.dataset, actual)

    def test_frequency_change_resets_playhead_and_loop_can_show_the_last_average(self):
        self.known_example()
        self.ui.phase = .8
        self.p.set_progress(.8)
        self.p.offset()
        self.assertEqual(self.ui.phase, 0)
        self.assertEqual(self.p.progress, 0)
        self.ui.phase = .995
        self.ui.step()
        self.assertEqual(self.ui.phase, 1)
        self.assertEqual(self.p.progress, 1)
        self.ui.step()
        self.assertAlmostEqual(self.ui.phase, .01)

    def test_centered_csv_preserves_original_measurement_column(self):
        self.known_example()
        self.p.remove_mean.set(True)
        self.p.mean_changed()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/"principle.csv"
            with patch("controllab.ui.fourier_ui.filedialog.asksaveasfilename", return_value=str(output)):
                self.ui.export()
            with output.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            raw = np.array([float(row["y"]) for row in rows])
            shown = np.array([float(row["displayed_y"]) for row in rows])
            np.testing.assert_array_equal(raw, self.ui.spectrum["signal"])
            np.testing.assert_allclose(shown, raw-.2, atol=2e-14)

    def test_adding_known_components_progressively_recovers_signal_and_removing_restores_error(self):
        self.known_example()
        self.p.clear_selection()  # Explicitly replay the addition from its DC-only baseline.
        initial_error = self.p.rms
        self.p.choose(4)  # 200 points at 100 Hz: each bin is .5 Hz.
        self.p.add()
        self.assertLess(self.p.rms, initial_error)
        self.assertAlmostEqual(self.p.rms, .35/np.sqrt(2), places=12)
        self.p.choose(14)
        self.p.add()
        self.assertEqual(self.p.selected, {4, 14})
        self.assertLess(self.p.rms, 2e-14)
        np.testing.assert_allclose(self.p.reconstructed, self.ui.spectrum["signal"], atol=2e-14)
        self.p.add()  # A repeated click must not double a component.
        self.assertEqual(self.p.selected, {4, 14})
        self.assertLess(self.p.rms, 2e-14)
        self.p.remove()
        self.assertEqual(self.p.selected, {4})
        self.assertAlmostEqual(self.p.rms, .35/np.sqrt(2), places=12)
        self.p.clear_selection()
        self.assertEqual(self.p.selected, set())
        np.testing.assert_allclose(self.p.reconstructed, .2, atol=2e-14)
        self.assertAlmostEqual(self.p.rms, initial_error, places=12)

    def test_self_selected_reconstruction_can_be_sent_to_analysis_and_signal_processing(self):
        self.known_example()
        self.p.clear_selection()
        for index in (4, 14):
            self.p.choose(index)
            self.p.add()
        expected = self.p.reconstructed.copy()
        original_snapshot = self.p.spectrum
        self.p.send()
        self.root.update()
        self.assertEqual(self.ui.current_tab(), "analysis")
        self.assertEqual(self.ui.analysis_method.get(), "原理页自选频率")
        self.assertEqual(self.ui.analysis_applied["mode"], "selected")
        self.assertEqual(self.ui.analysis_applied["bins"], [4, 14])
        np.testing.assert_allclose(self.ui.reconstructed, expected, atol=2e-14)
        self.assertTrue(self.ui.send_reconstructed())
        self.assertEqual(self.lab.key(), "raw")
        np.testing.assert_allclose(self.lab.dataset["signal"], expected, atol=2e-14)
        np.testing.assert_allclose(self.lab.result.processed, expected, atol=2e-14)
        self.assertEqual(self.lab.last_fourier_processing["mode"], "selected")
        self.assertIs(self.p.spectrum, original_snapshot)
        self.assertFalse(self.ui.active)

    def test_replacing_with_recording_clears_example_choices_and_preserves_source_identity(self):
        self.known_example()
        self.p.clear_selection()
        self.p.choose(4)
        self.p.add()
        t = np.arange(600)/50
        values = -.15+.4*np.sin(2*np.pi*3*t)
        self.lab.set_data(t, values, name="用户记录：运动片段", seq=list(range(600)))
        self.root.update()
        self.assertEqual(self.ui.source_kind, "recording")
        self.assertIn("用户记录：运动片段", self.ui.source_banner.get())
        self.assertNotIn("波形叠加", self.ui.source_banner.get())
        self.assertEqual(self.p.selected, {36})
        self.assertIs(self.p.spectrum, self.ui.spectrum)
        self.assertEqual(len(self.p.spectrum["signal"]), 600)
        self.assertAlmostEqual(self.p.probe["frequency"], 3)
        self.assertAlmostEqual(self.p.probe["amplitude"], .4)
        np.testing.assert_array_equal(self.p.spectrum["signal"], values)

    def test_live_recording_notice_does_not_mix_frequency_grids_until_explicit_read(self):
        self.known_example()
        self.p.clear_selection()
        self.p.choose(4)
        self.p.add()
        previous = self.p.spectrum
        t = np.arange(350)/50
        self.lab.set_data(t, np.sin(2*np.pi*4*t), name="新接收片段", live=True)
        self.assertIs(self.p.spectrum, previous)
        self.assertEqual(self.p.selected, {4})
        self.assertIn("有新采集数据", self.ui.source_banner.get())
        self.ui.load_analysis("recording")
        self.assertEqual(self.p.selected, {28})
        self.assertEqual(len(self.p.spectrum["signal"]), 350)
        self.assertAlmostEqual(self.p.probe["frequency"], 4)
        self.assertIn("新接收片段", self.ui.source_banner.get())

    def test_constant_record_explains_dc_and_mean_removal_produces_exact_zero(self):
        t = np.arange(200)/50
        self.lab.set_data(t, [-.125]*200, name="静止记录")
        self.p.strongest()
        self.assertEqual(self.p.index, 0)
        self.assertEqual(self.p.probe["frequency"], 0)
        self.assertIn("相同", self.p.caption.get())
        self.assertIn("0 Hz", self.p.caption.get())
        np.testing.assert_allclose(self.p.reconstructed, -.125, atol=1e-16)
        self.p.remove_mean.set(True)
        self.p.mean_changed()
        np.testing.assert_array_equal(self.p.reconstructed, 0)
        np.testing.assert_array_equal(self.p.probe["signal"], 0)
        np.testing.assert_array_equal(self.p.probe["wound"], 0)
        np.testing.assert_array_equal(self.p.probe["wave"], 0)
        self.assertEqual(self.p.rms, 0)
        self.p.add()  # Explicitly adding 0 Hz restores the mean choice.
        self.assertFalse(self.p.remove_mean.get())
        np.testing.assert_allclose(self.p.reconstructed, -.125, atol=1e-16)

    def test_irregular_new_record_invalidates_principle_instead_of_retaining_old_demo(self):
        self.known_example()
        self.p.choose(4)
        self.p.add()
        self.lab.set_data([0, .01, .024, .03, .04], [1, 2, 3, 4, 5], name="不规则时间记录")
        self.assertIsNone(self.p.spectrum)
        self.assertIsNone(self.p.probe)
        self.assertEqual(self.p.selected, set())
        self.assertIn("不能分解", self.p.caption.get())
        self.assertIn("不规则时间记录", self.ui.source_banner.get())
        self.assertIn("已清除旧图", self.ui.source_banner.get())

    def test_frequency_entry_snaps_to_real_bin_and_invalid_values_preserve_last_probe(self):
        self.known_example()
        self.p.frequency.set("2.1")
        self.assertTrue(self.p.probe_entered())
        self.assertEqual(self.p.index, 4)
        self.assertAlmostEqual(self.p.probe["frequency"], 2)
        probe = self.p.probe
        for text in ("nan", "-1", "51", "not a number"):
            with self.subTest(text=text):
                self.p.frequency.set(text)
                self.assertFalse(self.p.probe_entered())
                self.assertIs(self.p.probe, probe)
                self.assertIn("未切换", self.p.caption.get())

    def test_animation_step_and_play_use_same_progress_and_leave_no_job_when_hidden(self):
        self.known_example()
        before = self.ui.phase
        self.ui.step()
        self.assertAlmostEqual(self.ui.phase, before+.01)
        self.assertAlmostEqual(self.p.progress, self.ui.phase)
        self.assertIsNone(self.ui.job)
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.ui.after_cancel(self.ui.job)
        self.ui.last_tick = time.monotonic()-.1
        self.ui.tick()
        self.assertGreater(self.ui.phase, before+.02)
        self.assertAlmostEqual(self.p.progress, self.ui.phase)
        self.lab.fourier_page_visible(False)
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.lab.fourier_page_visible(True)
        self.ui.toggle_play()
        self.ui.tabs.select(self.ui.panes["analysis"])
        self.root.update()
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.lab.shutdown()
        self.assertTrue(self.p.dead)
        self.assertIsNone(self.p.pending)
        self.assertIsNone(self.ui.job)


if __name__ == "__main__":
    unittest.main()
