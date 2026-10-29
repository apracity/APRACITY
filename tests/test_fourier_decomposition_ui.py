"""Real-record UI handoff with explicitly synthetic, nonperiodic sample data.

These tests exercise the same SignalLab path as a received record. They do not
read the user's capture buffer or open serial hardware.
"""
import unittest
from unittest.mock import patch

import numpy as np

from controllab.core.fourier_lab import decompose, projection_frame
from tests import test_fourier_principle_ui as principle_fixture


class FourierDecompositionUITests(unittest.TestCase):
    setUp = principle_fixture.FourierPrincipleUITests.setUp
    tearDown = principle_fixture.FourierPrincipleUITests.tearDown

    def recording(self, n=840):
        t = np.arange(n)/50.
        # Deliberately not periodic at the record boundary: many DFT bins are
        # needed to recover the samples, like a finite motion recording.
        values = (.3 + np.sin(2*np.pi*(.23*t+.018*t*t))
                  + .7*np.exp(-((t-4.3)/.11)**2)
                  - .4*(t > 7.13) + .09*np.sin(2*np.pi*8.31*t))
        self.lab.set_data(t, values, name="测试合成记录：非周期运动形态")
        self.ui.show_principle()
        self.root.update()
        return t, values

    @staticmethod
    def energy_order(values):
        coeff = np.fft.rfft(values)/len(values)
        energy = 2*np.abs(coeff)**2
        energy[0] /= 2
        if len(values) % 2 == 0:
            energy[-1] /= 2
        return np.argsort(-energy[1:], kind="stable")+1

    def test_received_record_defaults_to_nonconstant_three_component_preview(self):
        _, values = self.recording()
        order = self.energy_order(values)
        self.assertEqual(self.p.view.get(), "逐项分解")
        self.assertEqual(self.p.selected, set(order[:3]))
        np.testing.assert_array_equal(self.p.ranked_order, order)
        self.assertEqual(int(self.p.count.get()), 3)
        self.assertGreater(np.ptp(self.p.reconstructed), .1)
        self.assertLess(self.p.rms, np.std(values))
        np.testing.assert_array_equal(self.p.spectrum["signal"], values)
        np.testing.assert_array_equal(self.lab.dataset["signal"], values)
        self.assertIn("非周期运动形态", self.ui.source_banner.get())
        self.assertEqual(self.ui.source_kind, "recording")

    def test_known_two_frequency_example_does_not_add_numerical_roundoff_bins(self):
        self.ui.known_frequency_example()
        self.ui.show_principle()
        self.root.update()
        self.assertEqual(self.p.selected, {4, 14})
        self.assertEqual(int(self.p.count.get()), 2)
        np.testing.assert_allclose(self.p.reconstructed, self.ui.spectrum["signal"], atol=2e-14)

    def test_next_component_reduces_residual_and_previous_restores_previous_sum(self):
        _, values = self.recording()
        self.p.clear_selection()
        np.testing.assert_allclose(self.p.reconstructed, np.mean(values), atol=2e-14)
        previous_rms = self.p.rms
        snapshots = []
        for expected_count in range(1, 7):
            self.p.next_component()
            self.assertEqual(len(self.p.selected), expected_count)
            self.assertLessEqual(self.p.rms, previous_rms+1e-14)
            snapshots.append((self.p.reconstructed.copy(), self.p.rms, set(self.p.selected)))
            previous_rms = self.p.rms
        self.p.previous_component()
        np.testing.assert_allclose(self.p.reconstructed, snapshots[-2][0], atol=2e-14)
        self.assertAlmostEqual(self.p.rms, snapshots[-2][1], places=13)
        self.assertEqual(self.p.selected, snapshots[-2][2])
        self.p.count.set("0")
        self.p.apply_count()
        self.p.previous_component()
        self.assertEqual(self.p.selected, set())

    def test_all_components_recovers_arbitrary_samples_and_exceeds_old_32_item_limit(self):
        _, values = self.recording()
        self.p.keep_everything()
        self.assertEqual(len(self.p.selected), len(values)//2)
        self.assertGreater(len(self.p.selected), 32)
        np.testing.assert_allclose(self.p.reconstructed, values, atol=2e-14)
        self.assertLess(self.p.rms, 2e-14)
        self.assertEqual(int(self.p.count.get()), len(values)//2)
        self.p.next_component()
        self.assertEqual(len(self.p.selected), len(values)//2)

    def test_removed_mean_uses_centered_reference_and_does_not_modify_input(self):
        _, values = self.recording(n=839)
        self.p.remove_mean.set(True)
        self.p.mean_changed()
        self.p.keep_everything()
        expected = values-np.mean(values)
        np.testing.assert_allclose(self.p.display_signal, expected, atol=2e-14)
        np.testing.assert_allclose(self.p.reconstructed, expected, atol=2e-14)
        self.assertLess(self.p.rms, 2e-14)
        np.testing.assert_array_equal(self.p.spectrum["signal"], values)
        np.testing.assert_array_equal(self.lab.dataset["signal"], values)

    def test_invalid_count_preserves_applied_selection_and_reconstruction(self):
        self.recording()
        original = self.p.reconstructed.copy()
        selected = set(self.p.selected)
        for text in ("-1", "421", "3.5", "nan", ""):
            with self.subTest(text=text):
                self.p.count.set(text)
                self.p.apply_count()
                self.assertEqual(self.p.selected, selected)
                np.testing.assert_array_equal(self.p.reconstructed, original)

    def test_energy_ranking_accounts_for_single_nyquist_component(self):
        n = 200
        t = np.arange(n)/100.
        values = .2+1.1*(-1.)**np.arange(n)+1.4*np.cos(2*np.pi*4*np.arange(n)/n)
        self.lab.set_data(t, values, name="测试合成记录：Nyquist 能量权重")
        self.root.update()
        self.assertEqual(int(self.p.ranked_order[0]), n//2)
        self.p.count.set("1")
        self.p.apply_count()
        self.assertEqual(self.p.selected, {n//2})
        np.testing.assert_allclose(self.p.reconstructed, .2+1.1*(-1.)**np.arange(n), atol=2e-14)
        self.assertAlmostEqual(self.p.rms, 1.4/np.sqrt(2), places=12)

    def test_constant_record_has_only_mean_and_no_manufactured_motion(self):
        self.lab.set_data(np.arange(200)/50., np.full(200, -.125), name="测试合成记录：常量")
        self.root.update()
        self.assertEqual(self.p.selected, set())
        self.assertEqual(int(self.p.count.get()), 0)
        self.assertEqual(self.p.index, 0)
        np.testing.assert_array_equal(self.p.reconstructed, -.125)
        self.assertEqual(self.p.rms, 0)
        self.p.remove_mean.set(True)
        self.p.mean_changed()
        np.testing.assert_array_equal(self.p.reconstructed, 0.)
        self.assertEqual(self.p.rms, 0)

    def test_loading_new_record_replaces_old_choices_with_new_significant_components(self):
        self.recording()
        self.p.keep_everything()
        t = np.arange(600)/50.
        values = -.1+.4*np.sin(2*np.pi*3*t)
        self.lab.set_data(t, values, name="测试合成记录：单频新片段")
        self.root.update()
        self.assertEqual(self.p.selected, {36})
        self.assertEqual(int(self.p.count.get()), 1)
        self.assertAlmostEqual(self.p.probe["frequency"], 3)
        np.testing.assert_allclose(self.p.reconstructed, values, atol=2e-14)
        self.assertIn("单频新片段", self.ui.source_banner.get())

    def test_live_notice_preserves_snapshot_until_read_then_default_tracks_new_record(self):
        self.recording()
        original_spectrum = self.p.spectrum
        original_selection = set(self.p.selected)
        t = np.arange(350)/50.
        values = .5*np.sin(2*np.pi*4*t)
        self.lab.set_data(t, values, name="测试合成记录：持续采集快照", live=True)
        self.assertIs(self.p.spectrum, original_spectrum)
        self.assertEqual(self.p.selected, original_selection)
        self.assertIn("有新采集数据", self.ui.source_banner.get())
        self.ui.load_analysis("recording")
        self.assertEqual(self.p.selected, {28})
        self.assertEqual(len(self.p.spectrum["signal"]), 350)
        np.testing.assert_allclose(self.p.reconstructed, values, atol=2e-14)

    def test_all_frequency_selection_can_be_sent_to_analysis_without_changing_raw_source(self):
        _, values = self.recording()
        self.p.keep_everything()
        self.p.send()
        self.root.update()
        self.assertEqual(self.ui.current_tab(), "analysis")
        self.assertEqual(self.ui.analysis_applied["mode"], "selected")
        self.assertEqual(len(self.ui.analysis_applied["bins"]), len(values)//2)
        np.testing.assert_allclose(self.ui.reconstructed, values, atol=2e-14)
        np.testing.assert_array_equal(self.lab.dataset["signal"], values)

    def test_switching_views_preserves_selected_record_and_hidden_page_cancels_playback(self):
        self.recording()
        selected = set(self.p.selected)
        expected = self.p.reconstructed.copy()
        self.p.seek_to(.4)
        for view in ("映射投影", "分解全貌", "逐项分解"):
            with self.subTest(view=view):
                self.p.view.set(view)
                self.root.update()
                self.assertEqual(self.p.selected, selected)
                self.assertAlmostEqual(self.p.progress, .4)
                np.testing.assert_array_equal(self.p.reconstructed, expected)
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.lab.fourier_page_visible(False)
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)

    def test_guided_steps_preserve_record_selection_and_pause_before_changing_explanation(self):
        _, values = self.recording()
        selected = set(self.p.selected)
        expected = self.p.reconstructed.copy()
        self.assertEqual(self.p.stage.get(), 1)
        self.p.seek_to(.37)
        for stage in (2, 3, 1):
            with self.subTest(stage=stage):
                self.ui.toggle_play()
                self.assertTrue(self.ui.playing)
                self.p.next_stage()
                self.root.update()
                self.assertEqual(self.p.stage.get(), stage)
                self.assertFalse(self.ui.playing)
                self.assertIsNone(self.ui.job)
                self.assertEqual(self.p.selected, selected)
                np.testing.assert_array_equal(self.p.spectrum["signal"], values)
                np.testing.assert_array_equal(self.p.reconstructed, expected)

    def test_count_changes_keep_the_same_sample_and_parent_playhead(self):
        self.recording()
        self.p.seek_to(.413)
        sample = self.p.mapping_state["sample"]
        for operation in (lambda: (self.p.count.set("7"), self.p.apply_count()),
                          self.p.next_component, self.p.previous_component,
                          self.p.clear_selection):
            with self.subTest(operation=operation):
                operation()
                self.root.update_idletasks()
                self.assertAlmostEqual(self.p.progress, .413, places=13)
                self.assertAlmostEqual(self.ui.phase, .413, places=13)
                self.assertAlmostEqual(self.p.time_value.get(), .413, places=13)
                self.assertEqual(self.p.mapping_state["sample"], sample)

    def test_full_record_animation_uses_four_terms_and_cached_sum_even_at_maximum_size(self):
        for n in (840, 150_000):
            with self.subTest(samples=n):
                t = np.arange(n)/50.
                values = .2+np.sin(2*np.pi*(.23*t+.000018*t*t))+.01*(t > 4.13)
                self.p.set_spectrum(decompose(t, values))
                self.p.keep_everything()
                self.assertEqual(len(self.p.selected), n//2)
                cached = self.p.reconstructed
                # A playback tick may calculate a few visible terms, but may
                # neither redo an inverse FFT nor traverse 75,000 components.
                with patch("controllab.ui.fourier_principle.projection_frame", wraps=projection_frame) as frame_call, \
                     patch("controllab.ui.fourier_principle.reconstruct_selected", side_effect=AssertionError("Reconstruction must stay cached")):
                    self.p.set_progress(.413)
                frame_call.assert_called_once()
                self.assertLessEqual(len(frame_call.call_args.args[3]), 4)
                self.assertIs(self.p.reconstructed, cached)
                frame = self.p.mapping_state
                sample = min(n-1, int(.413*n))
                self.assertEqual(frame["sample"], sample)
                self.assertEqual(frame["sum"], float(cached[sample]))
                self.assertAlmostEqual(frame["sum"], values[sample], places=12)
                self.assertEqual(frame["other_count"], n//2-4)
                self.assertAlmostEqual(frame["mean"]+sum(v for _, v in frame["terms"])+frame["other_sum"],
                                       frame["sum"], places=12)

    def test_clearing_centered_reconstruction_is_zero_and_explains_the_straight_line(self):
        _, values = self.recording()
        self.p.remove_mean.set(True)
        self.p.mean_changed()
        self.p.clear_selection()
        self.assertEqual(self.p.selected, set())
        self.assertEqual(int(self.p.count.get()), 0)
        np.testing.assert_array_equal(self.p.reconstructed, 0.)
        np.testing.assert_allclose(self.p.display_signal, values-np.mean(values), atol=2e-14)
        self.assertIn("0", self.p.caption.get())
        self.assertIn("直线", self.p.caption.get())
        self.assertIn("下一项", self.p.caption.get())
        self.assertAlmostEqual(self.p.rms, np.std(values), places=13)

    def test_extraction_stage_draws_the_actual_source_samples_above_reference_products(self):
        _, values = self.recording()
        self.p.stage.set(2)
        self.p.stage_changed()
        # Allocate canvas coordinates while keeping the root withdrawn; this
        # checks the plotted samples without interfering with native screenshots.
        with patch.object(self.p.canvas, "winfo_width", return_value=1040), \
             patch.object(self.p.canvas, "winfo_height", return_value=900):
            self.root.update_idletasks()
        self.assertIn("steps_source", self.p.regions)
        self.assertIn("steps_source", self.p.regions["cursor_graphs"])
        np.testing.assert_array_equal(self.p.cursor_values["steps_source"], values)
        cv = self.p.canvas
        source_lines = [item for item in cv.find_all()
                        if cv.type(item) == "line" and cv.itemcget(item, "fill") == self.p.colors["orange"]
                        and len(cv.coords(item)) == 2*len(values)]
        self.assertEqual(len(source_lines), 1)
        coordinates = np.asarray(cv.coords(source_lines[0])).reshape(-1, 2)
        left, top, right, bottom, lo, hi = self.p.regions["steps_source"]
        np.testing.assert_allclose(coordinates[:, 0], left+np.arange(len(values))/(len(values)-1)*(right-left), atol=1e-9)
        np.testing.assert_allclose(coordinates[:, 1], bottom-(values-lo)/(hi-lo)*(bottom-top), atol=1e-9)
        np.testing.assert_array_equal(self.lab.dataset["signal"], values)


if __name__ == "__main__":
    unittest.main()
