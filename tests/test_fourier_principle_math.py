"""Analytic projections and inverse identities behind the linked Fourier view."""
import math
import unittest

import numpy as np

from controllab.core.fourier_lab import decompose, frequency_probe, reconstruct_selected


class FourierPrincipleMathTests(unittest.TestCase):
    def test_matching_winding_keeps_known_complex_coefficient_and_other_bin_cancels(self):
        n, fs = 240, 120
        t = np.arange(n)/fs
        first = 1.7*np.cos(2*np.pi*3*t+.45)
        second = .6*np.cos(2*np.pi*17*t-.8)
        s = decompose(t, -.3+first+second)
        for k, amplitude, phase, wave in ((6, 1.7, .45, first), (34, .6, -.8, second)):
            with self.subTest(k=k):
                probe = frequency_probe(s, k)
                expected = amplitude/2*np.exp(1j*phase)
                self.assertAlmostEqual(abs(probe["coefficient"]-expected), 0, places=13)
                self.assertAlmostEqual(abs(np.mean(probe["wound"])-expected), 0, places=13)
                self.assertAlmostEqual(probe["amplitude"], amplitude, places=13)
                self.assertAlmostEqual(probe["phase"], phase, places=13)
                np.testing.assert_allclose(probe["wave"], wave, atol=4e-14)
                self.assertEqual(probe["factor"], 2)
        wrong = frequency_probe(s, 7)
        self.assertLess(abs(np.mean(wrong["wound"])), 2e-14)
        self.assertLess(wrong["amplitude"], 2e-14)

    def test_prefix_means_use_all_samples_up_to_each_cursor(self):
        values = np.array([2., -1., .5, 4., -.2, -3., .1, 1., 2.5])
        probe = frequency_probe(decompose(np.arange(len(values))*.04, values), 2)
        for stop in (1, 3, 5, len(values)):
            # Independent scalar definition of the DFT inner product.
            expected = sum(value*complex(math.cos(-2*math.pi*2*i/len(values)),
                                         math.sin(-2*math.pi*2*i/len(values)))
                           for i, value in enumerate(values[:stop]))/stop
            self.assertAlmostEqual(abs(probe["prefix_mean"][stop-1]-expected), 0, places=13)

    def test_negative_dc_has_single_amplitude_and_correct_signed_projection(self):
        t = np.arange(200)/100
        values = -2.5+.4*np.cos(2*np.pi*6*t)
        probe = frequency_probe(decompose(t+123, values), 0)
        self.assertEqual(probe["factor"], 1)
        self.assertAlmostEqual(probe["amplitude"], 2.5)
        self.assertAlmostEqual(abs(probe["phase"]), np.pi)
        np.testing.assert_allclose(probe["wave"], -2.5, atol=1e-14)
        np.testing.assert_allclose(probe["wound"], values, atol=1e-14)

    def test_even_nyquist_is_not_doubled_and_does_not_claim_unobservable_input_phase(self):
        n = 100
        t = np.arange(n)/100
        for phase in (.4, 2.4):
            with self.subTest(phase=phase):
                values = 1.7*np.cos(np.pi*np.arange(n)+phase)
                s = decompose(t, values)
                probe = frequency_probe(s, n//2)
                self.assertEqual(probe["factor"], 1)
                self.assertAlmostEqual(probe["amplitude"], abs(1.7*np.cos(phase)), places=12)
                np.testing.assert_allclose(probe["wave"], values, atol=8e-14)
                selected, _ = reconstruct_selected(s, [n//2], keep_mean=False)
                np.testing.assert_allclose(selected, values, atol=8e-14)

    def test_last_odd_length_bin_has_a_conjugate_partner(self):
        n, k, amplitude, phase = 101, 50, 1.8, -.35
        values = amplitude*np.cos(2*np.pi*k*np.arange(n)/n+phase)
        s = decompose(np.arange(n)/n, values)
        probe = frequency_probe(s, k)
        self.assertEqual(probe["factor"], 2)
        self.assertAlmostEqual(probe["amplitude"], amplitude, places=12)
        self.assertAlmostEqual(probe["phase"], phase, places=12)
        np.testing.assert_allclose(probe["wave"], values, atol=1e-13)

    def test_remove_mean_changes_dc_but_preserves_nonzero_frequency_projection(self):
        t = np.arange(128)/64
        values = 7+1.2*np.sin(2*np.pi*4*t)
        s = decompose(t, values)
        raw = frequency_probe(s, 8)
        centered = frequency_probe(s, 8, remove_mean=True)
        np.testing.assert_allclose(centered["signal"], values-7, atol=3e-15)
        self.assertEqual(centered["coefficient"], raw["coefficient"])
        np.testing.assert_array_equal(centered["wave"], raw["wave"])
        dc = frequency_probe(s, 0, remove_mean=True)
        self.assertEqual(dc["coefficient"], 0j)
        self.assertEqual(dc["amplitude"], 0)
        np.testing.assert_array_equal(dc["wave"], 0)
        self.assertLess(abs(np.mean(centered["wound"])-centered["coefficient"]), 2e-14)

    def test_constant_centered_record_has_no_fake_wound_path_or_component(self):
        for n in (101, 200):
            with self.subTest(n=n):
                s = decompose(np.arange(n)/50, np.full(n, -.000133))
                for k in (0, 1, n//2):
                    probe = frequency_probe(s, k, remove_mean=True)
                    self.assertEqual(probe["coefficient"], 0j)
                    np.testing.assert_array_equal(probe["signal"], 0)
                    np.testing.assert_array_equal(probe["wound"], 0)
                    np.testing.assert_array_equal(probe["prefix_mean"], 0)
                    np.testing.assert_array_equal(probe["wave"], 0)

    def test_adding_every_single_bin_reconstructs_arbitrary_odd_and_even_records(self):
        random = np.random.default_rng(720)
        for n in (17, 18, 101):
            with self.subTest(n=n):
                values = random.normal(size=n)
                s = decompose(np.arange(n)*.02, values)
                individual_sum = sum(frequency_probe(s, k)["wave"] for k in range(len(s["coeff"])))
                np.testing.assert_allclose(individual_sum, values, atol=8e-14)
                selected, _ = reconstruct_selected(s, range(len(s["coeff"])))
                np.testing.assert_allclose(selected, values, atol=2e-14)
                np.testing.assert_allclose(individual_sum, selected, atol=8e-14)

    def test_selected_projection_matches_independent_inverse_fft_and_is_idempotent(self):
        random = np.random.default_rng(13)
        for n in (64, 65):
            values = random.normal(size=n)
            s = decompose(np.arange(n)/100, values)
            for keep_mean in (False, True):
                with self.subTest(n=n, keep_mean=keep_mean):
                    bins = [0, 2, 5, n//2, 2]
                    expected_fft = np.zeros(n//2+1, dtype=complex)
                    fft = np.fft.rfft(values)
                    expected_fft[[2, 5, n//2]] = fft[[2, 5, n//2]]
                    if keep_mean:
                        expected_fft[0] = fft[0]
                    actual, mask = reconstruct_selected(s, bins, keep_mean=keep_mean)
                    np.testing.assert_allclose(actual, np.fft.irfft(expected_fft, n=n), atol=2e-14)
                    self.assertEqual(mask[0], keep_mean)
                    self.assertEqual(np.count_nonzero(mask), 3+int(keep_mean))
                    np.testing.assert_array_equal(reconstruct_selected(s, set(bins), keep_mean)[0], actual)

    def test_empty_selection_and_mean_choice_are_explicit(self):
        values = 3+np.cos(2*np.pi*np.arange(64)/64)
        s = decompose(np.arange(64)/64, values)
        zero, mask = reconstruct_selected(s, [], keep_mean=False)
        np.testing.assert_array_equal(zero, 0)
        self.assertFalse(np.any(mask))
        mean, mask = reconstruct_selected(s, [], keep_mean=True)
        np.testing.assert_allclose(mean, 3, atol=1e-14)
        self.assertEqual(np.count_nonzero(mask), 1)
        self.assertTrue(mask[0])

    def test_gradual_orthogonal_projection_reduces_error_by_the_removed_bin_energy(self):
        n = 128
        values = np.random.default_rng(25).normal(size=n)
        s = decompose(np.arange(n)/100, values)
        coefficients = np.fft.rfft(values)/n
        previous_error = float(np.mean((values-np.mean(values))**2))
        chosen = []
        for k in (1, 4, n//2, 20):
            chosen.append(k)
            selected, _ = reconstruct_selected(s, chosen)
            error = float(np.mean((values-selected)**2))
            energy = abs(coefficients[k])**2*(1 if k == n//2 else 2)
            self.assertLessEqual(error, previous_error+1e-14)
            self.assertAlmostEqual(previous_error-error, energy, places=13)
            previous_error = error

    def test_illegal_bin_indices_reject_without_mutating_spectrum(self):
        values = np.random.default_rng(9).normal(size=16)
        s = decompose(np.arange(16)/50, values)
        original_values, original_coeff = s["signal"].copy(), s["coeff"].copy()
        for k in (-1, 9, True, np.bool_(False), 1.0, 1.5, "1", None, complex(1), np.nan):
            with self.subTest(k=repr(k)):
                with self.assertRaises(ValueError):
                    frequency_probe(s, k)
                with self.assertRaises(ValueError):
                    reconstruct_selected(s, [k])
        frequency_probe(s, np.int64(1), remove_mean=True)
        reconstruct_selected(s, [np.int64(1)], keep_mean=False)
        np.testing.assert_array_equal(s["signal"], original_values)
        np.testing.assert_array_equal(s["coeff"], original_coeff)


if __name__ == "__main__":
    unittest.main()
