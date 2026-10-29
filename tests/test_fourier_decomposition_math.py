"""Record-based decomposition checked against time-domain sums and Parseval."""
import math
import unittest

import numpy as np

from controllab.core.fourier_lab import decompose, frequency_probe, ranked_reconstruction


class RankedReconstructionTests(unittest.TestCase):
    def test_energy_ranking_handles_nyquist_instead_of_sorting_peak_amplitudes(self):
        n = 64
        sample = np.arange(n)
        interior = 1.2*np.cos(2*np.pi*4*sample/n)
        nyquist = np.where(sample % 2, -1., 1.)
        s = decompose(sample/64, 20+interior+nyquist)
        result = ranked_reconstruction(s, 1)
        self.assertEqual(result["indices"].tolist(), [32])
        self.assertAlmostEqual(result["energy"][32], 1.)
        self.assertAlmostEqual(result["energy"][4], .72)
        np.testing.assert_allclose(result["reconstructed"], 20+nyquist, atol=1e-14)
        self.assertAlmostEqual(result["rms"], 1.2/math.sqrt(2))
        self.assertAlmostEqual(result["explained_energy"], 1/1.72)

    def test_energy_obeys_time_domain_parseval_for_odd_and_even_lengths(self):
        rng = np.random.default_rng(20261029)
        for n in (5, 18, 101, 840):
            values = rng.normal(size=n)+3.2
            result = ranked_reconstruction(decompose(np.arange(n)*.02, values), n//2)
            with self.subTest(n=n):
                self.assertAlmostEqual(float(np.sum(result["energy"])), float(np.mean(values**2)), places=12)
                self.assertAlmostEqual(result["ac_energy"], float(np.mean((values-np.mean(values))**2)), places=12)
                self.assertAlmostEqual(result["captured_energy"], result["ac_energy"], places=12)
                self.assertEqual(result["explained_energy"], 1.)

    def test_zero_components_is_explicit_mean_or_zero(self):
        sample = np.arange(80)
        values = -2.4+1.1*np.sin(2*np.pi*3*sample/80)
        s = decompose(sample/40, values)
        for keep_mean in (False, True):
            result = ranked_reconstruction(s, 0, keep_mean)
            with self.subTest(keep_mean=keep_mean):
                np.testing.assert_allclose(result["reconstructed"], -2.4 if keep_mean else 0, atol=1e-14)
                np.testing.assert_allclose(result["residual"], values+2.4, atol=1e-14)
                self.assertAlmostEqual(result["rms"], 1.1/math.sqrt(2))
                self.assertEqual(result["indices"].size, 0)
                self.assertEqual(result["explained_energy"], 0.)
                self.assertEqual(result["mask"][0], keep_mean)

    def test_all_components_restore_nonperiodic_records_at_original_samples(self):
        for n in (17, 18, 101, 840):
            sample = np.arange(n)
            # No integer number of cycles; also includes discontinuities and a trend.
            values = .04*sample + np.sin(.137*sample) + np.where(sample > n//3, 2., 0.)
            s = decompose(sample*.02+1234, values)
            for keep_mean in (False, True):
                result = ranked_reconstruction(s, n//2, keep_mean)
                target = values if keep_mean else values-np.mean(values)
                with self.subTest(n=n, keep_mean=keep_mean):
                    np.testing.assert_allclose(result["reconstructed"], target, atol=2e-14)
                    np.testing.assert_allclose(result["residual"], 0, atol=5e-14)
                    self.assertLess(result["rms"], 1e-14)
                    self.assertEqual(result["explained_energy"], 1.)

    def test_each_orthogonal_added_component_reduces_mse_by_its_energy(self):
        n = 37
        values = np.random.default_rng(19).normal(size=n)
        s = decompose(np.arange(n)/50, values)
        previous = ranked_reconstruction(s, 0)
        for count in range(1, n//2+1):
            current = ranked_reconstruction(s, count)
            k = int(current["indices"][-1])
            # Independently project original samples onto the two reference waves.
            cos = np.cos(2*np.pi*k*np.arange(n)/n)
            sin = np.sin(2*np.pi*k*np.arange(n)/n)
            contribution = 2*np.mean(values*cos)**2 + 2*np.mean(values*sin)**2
            with self.subTest(count=count):
                self.assertAlmostEqual(previous["rms"]**2-current["rms"]**2, contribution, places=13)
                self.assertLessEqual(current["rms"], previous["rms"]+1e-14)
                self.assertGreaterEqual(current["explained_energy"]+1e-14, previous["explained_energy"])
            previous = current

    def test_explained_varying_energy_does_not_hide_bad_fit_behind_large_mean(self):
        sample = np.arange(100)
        values = 1000+2*np.cos(2*np.pi*3*sample/100)+np.sin(2*np.pi*7*sample/100)
        s = decompose(sample/50, values)
        one = ranked_reconstruction(s, 1)
        self.assertAlmostEqual(one["explained_energy"], .8, places=12)
        self.assertAlmostEqual(one["rms"], 1/math.sqrt(2), places=12)
        no_mean = ranked_reconstruction(s, 1, keep_mean=False)
        np.testing.assert_allclose(one["residual"], no_mean["residual"], atol=2e-13)
        self.assertEqual(one["explained_energy"], no_mean["explained_energy"])

    def test_constant_zero_and_negative_records_have_no_fabricated_ac_energy(self):
        for n, value in ((17, 0.), (18, -.000133), (101, -4.)):
            s = decompose(np.arange(n)*.02, np.full(n, value))
            for count in (0, 1, n//2):
                for keep_mean in (False, True):
                    result = ranked_reconstruction(s, count, keep_mean)
                    with self.subTest(n=n, count=count, keep_mean=keep_mean):
                        np.testing.assert_array_equal(result["energy"][1:], 0)
                        np.testing.assert_array_equal(result["residual"], 0)
                        np.testing.assert_array_equal(result["reconstructed"], value if keep_mean else 0)
                        self.assertEqual(result["rms"], 0.)
                        self.assertEqual(result["explained_energy"], 1.)
                        self.assertEqual(result["order"].tolist(), list(range(1, n//2+1)))

    def test_invalid_counts_reject_and_valid_numpy_integer_is_accepted(self):
        s = decompose(np.arange(16)/50, np.arange(16, dtype=float))
        original_values, original_coeff = s["signal"].copy(), s["coeff"].copy()
        for count in (-1, 9, True, np.bool_(False), 1., 1.5, "1", None, complex(1), np.nan, np.inf):
            with self.subTest(count=repr(count)), self.assertRaisesRegex(ValueError, "整数"):
                ranked_reconstruction(s, count)
        self.assertEqual(len(ranked_reconstruction(s, np.int64(1))["indices"]), 1)
        ranked_reconstruction(s, 8, keep_mean=False)
        np.testing.assert_array_equal(s["signal"], original_values)
        np.testing.assert_array_equal(s["coeff"], original_coeff)


class ExplicitReferenceProjectionTests(unittest.TestCase):
    def test_products_and_running_means_equal_independent_scalar_inner_products(self):
        values = np.array([2., -1., .5, 4., -.2, -3., .1, 1., 2.5])
        s = decompose(np.arange(len(values))*.04, values)
        for k in (0, 2, 4):
            p = frequency_probe(s, k)
            expected_cos = [math.cos(2*math.pi*k*i/len(values)) for i in range(len(values))]
            expected_sin = [math.sin(2*math.pi*k*i/len(values)) for i in range(len(values))]
            with self.subTest(k=k):
                np.testing.assert_allclose(p["reference_cos"], expected_cos, atol=1e-14)
                np.testing.assert_allclose(p["reference_sin"], expected_sin, atol=1e-14)
                np.testing.assert_allclose(p["product_cos"], values*expected_cos, atol=1e-14)
                np.testing.assert_allclose(p["product_sin"], values*expected_sin, atol=1e-14)
                for stop in (1, 4, len(values)):
                    expected_c = sum(values[i]*expected_cos[i] for i in range(stop))/stop
                    expected_s = sum(values[i]*expected_sin[i] for i in range(stop))/stop
                    self.assertAlmostEqual(p["prefix_cos"][stop-1], expected_c, places=13)
                    self.assertAlmostEqual(p["prefix_sin"][stop-1], expected_s, places=13)

    def test_known_component_weights_explain_amplitude_phase_and_wave(self):
        n, k, amplitude, phase = 240, 6, 1.7, .45
        sample = np.arange(n)
        wave = amplitude*np.cos(2*np.pi*k*sample/n+phase)
        values = -.3+wave+.6*np.cos(2*np.pi*34*sample/n-.8)
        s = decompose(sample/120, values)
        p = frequency_probe(s, k)
        self.assertAlmostEqual(p["cosine_weight"], amplitude*math.cos(phase), places=13)
        self.assertAlmostEqual(p["sine_weight"], -amplitude*math.sin(phase), places=13)
        self.assertAlmostEqual(math.hypot(p["cosine_weight"], p["sine_weight"]), amplitude, places=13)
        self.assertAlmostEqual(math.atan2(-p["sine_weight"], p["cosine_weight"]), phase, places=13)
        explicit_wave = p["cosine_weight"]*p["reference_cos"]+p["sine_weight"]*p["reference_sin"]
        np.testing.assert_allclose(explicit_wave, wave, atol=3e-14)
        off_target = frequency_probe(s, k+1)
        self.assertLess(abs(off_target["cosine_weight"]), 1e-14)
        self.assertLess(abs(off_target["sine_weight"]), 1e-14)

    def test_dc_and_even_nyquist_have_zero_sine_reference_and_are_not_doubled(self):
        n = 100
        sample = np.arange(n)
        alternating = np.where(sample % 2, -1., 1.)
        values = -3+1.7*alternating
        s = decompose(sample/100, values)
        for k, weight in ((0, -3.), (n//2, 1.7)):
            p = frequency_probe(s, k)
            with self.subTest(k=k):
                self.assertEqual(p["factor"], 1)
                self.assertAlmostEqual(p["cosine_weight"], weight, places=13)
                self.assertAlmostEqual(p["sine_weight"], 0., places=13)
                np.testing.assert_array_equal(p["reference_sin"], 0)
                np.testing.assert_array_equal(p["product_sin"], 0)
                np.testing.assert_array_equal(p["prefix_sin"], 0)
                np.testing.assert_array_equal(p["wound"].imag, 0)
                np.testing.assert_array_equal(p["reference_cos"], 1 if k == 0 else alternating)
                self.assertAlmostEqual(np.mean(p["product_cos"]), weight, places=13)

    def test_odd_last_bin_uses_both_references_and_doubles_their_means(self):
        n, k, phase = 101, 50, -.35
        sample = np.arange(n)
        values = 1.8*np.cos(2*np.pi*k*sample/n+phase)
        p = frequency_probe(decompose(sample/101, values), k)
        self.assertEqual(p["factor"], 2)
        self.assertGreater(np.max(np.abs(p["reference_sin"])), .9)
        self.assertAlmostEqual(p["cosine_weight"], 2*np.mean(p["product_cos"]), places=12)
        self.assertAlmostEqual(p["sine_weight"], 2*np.mean(p["product_sin"]), places=12)
        explicit_wave = p["cosine_weight"]*p["reference_cos"]+p["sine_weight"]*p["reference_sin"]
        np.testing.assert_allclose(explicit_wave, values, atol=1e-13)

    def test_constant_record_products_and_prefixes_share_one_reference(self):
        n, value = 200, -.000133
        s = decompose(np.arange(n)/50, np.full(n, value))
        for k in (0, n//2):
            p = frequency_probe(s, k)
            expected_cos = np.ones(n) if k == 0 else np.where(np.arange(n) % 2, -1., 1.)
            expected_product = value*expected_cos
            expected_prefix = np.cumsum(expected_product)/np.arange(1, n+1)
            with self.subTest(k=k):
                np.testing.assert_array_equal(p["product_cos"], expected_product)
                np.testing.assert_array_equal(p["wound"].real, expected_product)
                np.testing.assert_array_equal(p["product_sin"], 0)
                np.testing.assert_array_equal(p["prefix_sin"], 0)
                np.testing.assert_allclose(p["prefix_cos"], expected_prefix, atol=1e-18)
                self.assertEqual(p["prefix_cos"][-1], value if k == 0 else 0.)

    def test_constant_centered_products_and_stabilized_last_mean_are_exact_zero(self):
        for n in (101, 200):
            s = decompose(np.arange(n)/50, np.full(n, -.000133))
            original = s["signal"].copy()
            for k in (0, 1, n//2):
                p = frequency_probe(s, k, remove_mean=True)
                with self.subTest(n=n, k=k):
                    for key in ("product_cos", "product_sin", "prefix_cos", "prefix_sin"):
                        np.testing.assert_array_equal(p[key], 0)
                    self.assertEqual(p["cosine_weight"], 0.)
                    self.assertEqual(p["sine_weight"], 0.)
            np.testing.assert_array_equal(s["signal"], original)


if __name__ == "__main__":
    unittest.main()
