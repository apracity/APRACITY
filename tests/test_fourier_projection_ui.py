"""Timeline, numeric mapping and actual canvas geometry; never opens hardware."""
import unittest

import numpy as np

from controllab.core.fourier_lab import projection_frame
from tests import test_fourier_principle_ui as principle_fixture


class FourierProjectionUITests(unittest.TestCase):
    # Reuse fixture functions without subclassing/importing the TestCase class:
    # discovery must not execute all principle tests a second time here.
    setUp = principle_fixture.FourierPrincipleUITests.setUp
    tearDown = principle_fixture.FourierPrincipleUITests.tearDown
    known_example = principle_fixture.FourierPrincipleUITests.known_example

    def test_canvas_links_are_horizontal_and_trace_stops_at_the_mapped_sample(self):
        self.known_example()
        self.p.view.set("映射投影")
        self.root.geometry("1180x760")
        self.root.deiconify()
        self.root.update()
        for sample in (0, 12, 40, 62, 100, 199):
            with self.subTest(sample=sample):
                self.p.seek_to(1. if sample == 199 else (sample+.25)/200)
                self.root.update()
                cv = self.p.canvas
                vector = cv.coords(cv.find_withtag("mapping_vector")[0])
                projection = cv.coords(cv.find_withtag("mapping_project")[0])
                link = cv.coords(cv.find_withtag("mapping_link")[0])
                self.assertAlmostEqual(vector[-1], projection[1], places=9)
                self.assertAlmostEqual(projection[1], projection[3], places=9)
                self.assertAlmostEqual(link[1], link[3], places=9)
                self.assertAlmostEqual(link[1], projection[3], places=9)
                self.assertAlmostEqual((vector[1]-vector[3])/self.p.regions["mapping_axis"][1],
                                       np.sin(2*np.pi*2*sample/100), places=12)
                trace = cv.coords(cv.find_withtag("mapping_trace_purple")[0])
                self.assertLessEqual(max(trace[::2]), link[2]+1e-9)
                self.assertAlmostEqual(trace[-2], link[2], places=9)
                self.assertAlmostEqual(trace[-1], link[3], places=9)

    def test_default_guided_view_updates_numeric_frame_without_visible_geometry(self):
        self.known_example()
        self.assertEqual(self.p.view.get(), "逐项分解")
        previous_note = self.p.time_note.get()
        self.p.regions.clear()
        self.p.set_progress(.125)
        frame = self.p.mapping_state
        expected = projection_frame(self.ui.spectrum, self.p.index, 25, selected=self.p.selected)
        self.assertEqual(frame["sample"], 25)
        for key in ("t", "theta", "value", "auxiliary", "mean", "sum", "raw"):
            with self.subTest(value=key):
                self.assertAlmostEqual(frame[key], expected[key], places=13)
        self.assertAlmostEqual(self.p.time_value.get(), .125)
        self.assertNotEqual(self.p.time_note.get(), previous_note)
        self.assertTrue(self.p.time_note.get())

    def test_seek_pauses_playback_and_synchronizes_parent_and_timeline(self):
        self.known_example()
        self.ui.toggle_play()
        self.assertTrue(self.ui.playing)
        self.assertIsNotNone(self.ui.job)
        self.p.seek_to(.375)
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.assertAlmostEqual(self.ui.phase, .375)
        self.assertAlmostEqual(self.p.progress, .375)
        self.assertAlmostEqual(self.p.time_value.get(), .375)
        self.assertEqual(self.p.mapping_state["sample"], 75)

    def test_previous_next_sample_advance_one_index_and_clamp_record_edges(self):
        self.known_example()
        self.p.seek_to(0)
        self.p.step_sample(-1)
        self.assertEqual(self.p.mapping_state["sample"], 0)
        self.p.step_sample(1)
        self.assertEqual(self.p.mapping_state["sample"], 1)
        self.p.step_sample(1)
        self.assertEqual(self.p.mapping_state["sample"], 2)
        self.p.step_sample(-1)
        self.assertEqual(self.p.mapping_state["sample"], 1)
        self.p.seek_to(1)
        last = len(self.p.spectrum["signal"])-1
        self.p.step_sample(1)
        self.assertEqual(self.p.mapping_state["sample"], last)
        self.p.step_sample(-1)
        self.assertEqual(self.p.mapping_state["sample"], last-1)
        self.assertAlmostEqual(self.ui.phase, self.p.progress)

    def test_quarter_turn_uses_nearest_available_sample_and_high_frequency_still_advances(self):
        self.known_example()
        n = len(self.p.spectrum["signal"])
        self.p.choose(4)
        self.p.quarter_turn()
        expected = max(1, int(round(n/(4*4))))
        self.assertEqual(self.p.mapping_state["sample"], expected)
        self.p.choose(n//2)
        self.p.quarter_turn()
        self.assertEqual(self.p.mapping_state["sample"], 1)
        self.assertAlmostEqual(self.ui.phase, self.p.progress)

    def test_dc_quarter_turn_keeps_time_and_constant_projection(self):
        self.known_example()
        self.p.choose(0)
        self.p.seek_to(.4)
        before = self.p.mapping_state.copy()
        self.p.quarter_turn()
        self.assertEqual(self.p.mapping_state["sample"], before["sample"])
        self.assertAlmostEqual(self.p.mapping_state["value"], .2, places=13)
        self.assertAlmostEqual(self.ui.phase, .4)
        self.assertIn("0 Hz", self.p.caption.get())

    def test_switching_views_preserves_time_and_selected_reconstruction(self):
        self.known_example()
        self.p.clear_selection()
        self.p.choose(4)
        self.p.add()
        self.p.seek_to(.4)
        expected = self.p.reconstructed.copy()
        for view in ("分解全貌", "映射投影"):
            with self.subTest(view=view):
                self.p.view.set(view)
                self.root.update()
                self.assertAlmostEqual(self.ui.phase, .4)
                self.assertAlmostEqual(self.p.progress, .4)
                self.assertEqual(self.p.mapping_state["sample"], 80)
                self.assertEqual(self.p.selected, {4})
                np.testing.assert_array_equal(self.p.reconstructed, expected)

    def test_complete_reference_option_changes_no_data_or_mapping_values(self):
        self.known_example()
        self.p.seek_to(.31)
        probe = self.p.probe
        values = self.p.display_signal.copy()
        reconstruction = self.p.reconstructed.copy()
        before = self.p.mapping_state.copy()
        for show in (True, False):
            self.p.reference.set(show)
            self.p.schedule()
            self.root.update_idletasks()
            self.assertIs(self.p.probe, probe)
            self.assertAlmostEqual(self.p.progress, .31)
            self.assertEqual(self.p.mapping_state, before)
            np.testing.assert_array_equal(self.p.display_signal, values)
            np.testing.assert_array_equal(self.p.reconstructed, reconstruction)

    def test_mapping_sum_uses_selected_terms_instead_of_current_unselected_probe(self):
        self.known_example()
        self.p.clear_selection()
        self.p.choose(4)
        self.p.add()
        self.p.choose(14)
        self.p.seek_to(.17)
        frame = self.p.mapping_state
        self.assertEqual([index for index, _ in frame["terms"]], [4])
        expected = projection_frame(self.p.spectrum, 14, 34, selected=[4])
        self.assertAlmostEqual(frame["sum"], expected["sum"], places=13)
        self.assertAlmostEqual(frame["value"], expected["value"], places=13)
        self.assertNotAlmostEqual(frame["sum"], expected["sum"]+expected["value"], places=8)

    def test_seek_clamps_outside_record_and_leaving_the_page_cancels_playback(self):
        self.known_example()
        self.p.seek_to(-.1)
        self.assertEqual(self.p.mapping_state["sample"], 0)
        self.assertEqual(self.ui.phase, 0)
        self.p.seek_to(1.1)
        self.assertEqual(self.p.mapping_state["sample"], len(self.p.spectrum["signal"])-1)
        self.assertEqual(self.ui.phase, 1)
        self.ui.toggle_play()
        self.lab.fourier_page_visible(False)
        self.assertFalse(self.ui.playing)
        self.assertIsNone(self.ui.job)
        self.lab.shutdown()
        self.assertTrue(self.p.dead)
        self.assertIsNone(self.p.pending)


if __name__ == "__main__":
    unittest.main()
