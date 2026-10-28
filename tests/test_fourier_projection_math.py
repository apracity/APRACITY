"""Numeric identities behind the explicit circle-to-waveform sample mapping."""
import math
import unittest

import numpy as np

from controllab.core.fourier_lab import (
    decompose, frequency_probe, projection_frame, reconstruct_selected,
)


class FourierProjectionMathTests(unittest.TestCase):
    def known_record(self):
        t = np.arange(200)/100
        first = 1.2*np.cos(2*np.pi*2*t+.3)
        second = .35*np.cos(2*np.pi*7*t-.5)
        values = -.4+first+second
        return decompose(t, values), first, second

    def test_explicit_geometry_matches_known_cosine_and_clockwise_from_top_angle(self):
        spectrum, first, _ = self.known_record()
        for sample in (0, 1, 13, 37, 101, 199):
            with self.subTest(sample=sample):
                frame = projection_frame(spectrum, 4, sample)
                theta = 2*np.pi*4*sample/200+.3
                self.assertAlmostEqual(frame["amplitude"], 1.2, places=13)
                self.assertAlmostEqual(frame["phase"], .3, places=13)
                self.assertAlmostEqual(frame["theta"], theta, places=12)
                self.assertAlmostEqual(frame["value"], first[sample], places=12)
                self.assertAlmostEqual(frame["auxiliary"], 1.2*math.sin(theta), places=12)
                self.assertAlmostEqual(frame["auxiliary"]**2+frame["value"]**2, 1.2**2, places=12)

    def test_frame_uses_fft_time_grid_despite_tolerated_timestamp_rounding(self):
        n, fs = 101, 50
        t = 123+np.arange(n)/fs
        t[1:-1:2] += 1e-8
        spectrum = decompose(t, np.cos(2*np.pi*7*np.arange(n)/n))
        for sample in (1, 25, n-1):
            frame = projection_frame(spectrum, 7, sample)
            self.assertEqual(frame["t"], sample/spectrum["sample_rate"])
            self.assertAlmostEqual(frame["theta"], 2*np.pi*7*sample/n, places=12)
        self.assertGreater(abs(projection_frame(spectrum, 7, 1)["t"]-spectrum["t"][1]), 1e-9)

    def test_frame_and_frequency_probe_are_the_same_selected_sample(self):
        spectrum, _, _ = self.known_record()
        for remove_mean in (False, True):
            for index in (0, 4, 14, 100):
                probe = frequency_probe(spectrum, index, remove_mean=remove_mean)
                for sample in (0, 61, 199):
                    with self.subTest(index=index, sample=sample, remove_mean=remove_mean):
                        frame = projection_frame(spectrum, index, sample, remove_mean=remove_mean)
                        self.assertAlmostEqual(frame["theta"], probe["angle"][sample], places=12)
                        self.assertAlmostEqual(frame["value"], probe["wave"][sample], places=12)
                        self.assertAlmostEqual(frame["amplitude"], probe["amplitude"], places=13)

    def test_unselected_current_probe_does_not_leak_into_reconstruction(self):
        spectrum, first, second = self.known_record()
        frame = projection_frame(spectrum, 14, 7, selected=[4])
        self.assertAlmostEqual(frame["value"], second[7], places=13)
        self.assertAlmostEqual(frame["sum"], -.4+first[7], places=13)
        self.assertEqual([index for index, _ in frame["terms"]], [4])
        self.assertNotAlmostEqual(frame["sum"], -.4+first[7]+second[7], places=8)

    def test_signed_mean_and_selected_terms_match_analytic_signal(self):
        spectrum, first, second = self.known_record()
        for sample in (0, 7, 83, 199):
            frame = projection_frame(spectrum, 4, sample, selected=[14, 0, 4])
            self.assertAlmostEqual(frame["mean"], -.4, places=14)
            self.assertEqual([index for index, _ in frame["terms"]], [4, 14])
            self.assertAlmostEqual(frame["sum"], -.4+first[sample]+second[sample], places=12)
            self.assertAlmostEqual(frame["raw"], spectrum["signal"][sample], places=14)

    def test_arbitrary_even_and_odd_selections_match_inverse_transform(self):
        rng = np.random.default_rng(9301)
        for n in (5, 16, 101, 200):
            spectrum = decompose(np.arange(n)/50, rng.normal(size=n))
            selected = [0, 1, n//2]
            for remove_mean in (False, True):
                expected, _ = reconstruct_selected(spectrum, selected, keep_mean=not remove_mean)
                actual = [projection_frame(spectrum, 1, i, selected, remove_mean)["sum"] for i in range(n)]
                np.testing.assert_allclose(actual, expected, atol=4e-14)

    def test_empty_and_repeated_frequency_selection_are_not_extra_terms(self):
        spectrum, _, _ = self.known_record()
        empty = projection_frame(spectrum, 4, 35)
        self.assertEqual(empty["terms"], [])
        self.assertAlmostEqual(empty["sum"], -.4, places=14)
        single = projection_frame(spectrum, 4, 35, selected=[4, 14])
        repeated = projection_frame(spectrum, 4, 35, selected=[14, 4, 4, 0, 14, 0])
        self.assertEqual(single["terms"], repeated["terms"])
        self.assertEqual(single["sum"], repeated["sum"])

    def test_dc_negative_value_is_a_stationary_signed_projection(self):
        spectrum = decompose(np.arange(17)/50, np.full(17, -.25))
        for sample in (0, 8, 16):
            frame = projection_frame(spectrum, 0, sample, selected=[0])
            self.assertEqual(frame["frequency"], 0)
            self.assertEqual(frame["amplitude"], .25)
            self.assertAlmostEqual(frame["phase"], np.pi)
            self.assertAlmostEqual(frame["value"], -.25)
            self.assertAlmostEqual(frame["auxiliary"], 0, places=14)
            self.assertEqual(frame["mean"], -.25)
            self.assertEqual(frame["sum"], -.25)

    def test_removing_mean_zeroes_dc_but_preserves_raw_measurement_and_other_component(self):
        spectrum, first, second = self.known_record()
        frame = projection_frame(spectrum, 0, 31, selected=[0, 4, 14], remove_mean=True)
        self.assertEqual(frame["mean"], 0)
        self.assertEqual(frame["amplitude"], 0)
        self.assertEqual(frame["value"], 0)
        self.assertEqual(frame["auxiliary"], 0)
        self.assertAlmostEqual(frame["sum"], first[31]+second[31], places=12)
        self.assertEqual(frame["raw"], spectrum["signal"][31])
        self.assertAlmostEqual(frame["raw"]-frame["sum"], -.4, places=12)

    def test_even_nyquist_uses_single_amplitude_and_only_two_sampled_directions(self):
        n = 40
        values = .3-2*(-1.)**np.arange(n)
        spectrum = decompose(np.arange(n)/100, values)
        for sample in range(n):
            frame = projection_frame(spectrum, n//2, sample, selected=[n//2])
            self.assertAlmostEqual(frame["amplitude"], 2, places=13)
            self.assertAlmostEqual(frame["value"], -2*(-1.)**sample, places=12)
            self.assertAlmostEqual(frame["auxiliary"], 0, places=12)
            self.assertAlmostEqual(frame["sum"], values[sample], places=12)

    def test_odd_last_bin_keeps_its_conjugate_pair_and_factor_two(self):
        n, k, amplitude, phase = 41, 20, .7, .42
        theta = 2*np.pi*k*np.arange(n)/n+phase
        spectrum = decompose(np.arange(n)/100, amplitude*np.cos(theta))
        for sample in (0, 1, 17, n-1):
            frame = projection_frame(spectrum, k, sample, selected=[k])
            self.assertAlmostEqual(frame["amplitude"], amplitude, places=12)
            self.assertAlmostEqual(frame["phase"], phase, places=12)
            self.assertAlmostEqual(frame["value"], amplitude*np.cos(theta[sample]), places=12)

    def test_invalid_indices_and_samples_reject_boolean_and_noninteger_values(self):
        spectrum, _, _ = self.known_record()
        for bad in (-1, 101, 1.0, 1.5, True, np.bool_(False), "4", None):
            with self.subTest(index=bad), self.assertRaises(ValueError):
                projection_frame(spectrum, bad, 0)
            with self.subTest(selected=bad), self.assertRaises(ValueError):
                projection_frame(spectrum, 4, 0, selected=[bad])
        for bad in (-1, 200, 1.0, 1.5, True, np.bool_(False), "4", None):
            with self.subTest(sample=bad), self.assertRaises(ValueError):
                projection_frame(spectrum, 4, bad)
        valid = projection_frame(spectrum, np.int64(4), np.int64(3), selected=[np.int64(14)])
        self.assertEqual(valid["sample"], 3)

    def test_projection_does_not_mutate_the_source_record_or_coefficients(self):
        spectrum, _, _ = self.known_record()
        before = {key: value.copy() for key, value in spectrum.items() if isinstance(value, np.ndarray)}
        projection_frame(spectrum, 4, 17, selected=[14, 4, 0, 14], remove_mean=True)
        for key, expected in before.items():
            with self.subTest(column=key):
                np.testing.assert_array_equal(spectrum[key], expected)


if __name__ == "__main__":
    unittest.main()
