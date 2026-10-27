"""Known signals and DFT identities, independent of the GUI implementation."""
import unittest
import numpy as np

from controllab.core.fourier_lab import (Component, alias_frequency, decompose,
    path_reconstruct, path_spectrum, path_vectors, preset_components, preset_path,
    reconstruct, reconstruct_band, resample_path, synthesize)


class FourierMathTests(unittest.TestCase):
    def test_cosine_phase_and_sine_convention(self):
        t, y, waves = synthesize([Component(2, 3, 60), Component(1, .5, -90)], 100, 2)
        np.testing.assert_allclose(y, 3*np.cos(4*np.pi*t+np.pi/3)+.5*np.sin(2*np.pi*t), atol=2e-14)
        self.assertEqual(len(t), 200)
        self.assertLess(t[-1], 2)
        np.testing.assert_allclose(sum(waves), y)

    def test_known_amplitude_frequency_phase_and_negative_dc(self):
        t = np.arange(200)/100
        y = -2 + 3*np.cos(2*np.pi*7*t+np.pi/3)
        s = decompose(t+12, y)
        self.assertAlmostEqual(s["coeff"][0].real, -2)
        k = s["order"][0]
        self.assertAlmostEqual(s["frequency"][k], 7)
        self.assertAlmostEqual(s["amplitude"][k], 3)
        self.assertAlmostEqual(s["phase"][k], 60)
        rebuilt, mask = reconstruct(s, 1)
        np.testing.assert_allclose(rebuilt, y, atol=8e-14)
        self.assertEqual(np.count_nonzero(mask), 2)

    def test_nyquist_not_doubled_and_odd_last_bin_is_doubled(self):
        for n, k in ((100, 50), (101, 50)):
            with self.subTest(n=n):
                t = np.arange(n)/n
                y = 2*np.cos(2*np.pi*k*t)
                s = decompose(t, y)
                self.assertAlmostEqual(s["amplitude"][k], 2)
                rebuilt, _ = reconstruct(s, len(s["order"]))
                np.testing.assert_allclose(rebuilt, y, atol=2e-14)

    def test_dc_only_retains_signed_mean(self):
        t = np.arange(50)/10
        s = decompose(t, -3+np.sin(2*np.pi*.4*t))
        rebuilt, _ = reconstruct(s, 0)
        np.testing.assert_allclose(rebuilt, -3, atol=1e-14)

    def test_all_bins_reconstruct_arbitrary_odd_and_even_data(self):
        rng = np.random.default_rng(123)
        for n in (5, 64, 101, 1024):
            y = rng.normal(size=n)
            s = decompose(np.arange(n)*.02, y)
            rebuilt, _ = reconstruct(s, len(s["order"]))
            np.testing.assert_allclose(rebuilt, y, atol=2e-14)

    def test_more_bins_never_increase_residual_energy(self):
        t, y, _ = synthesize(preset_components("方波"))
        s = decompose(t, y)
        errors = [np.linalg.norm(reconstruct(s, k)[0]-y) for k in range(10)]
        self.assertTrue(all(b <= a+1e-12 for a, b in zip(errors, errors[1:])))

    def test_parseval_real_spectrum(self):
        y = np.random.default_rng(77).normal(size=100)
        s = decompose(np.arange(100)/100, y)
        energy = abs(s["coeff"][0])**2 + abs(s["coeff"][-1])**2 + 2*np.sum(abs(s["coeff"][1:-1])**2)
        self.assertAlmostEqual(float(energy), float(np.mean(y*y)))

    def test_noninteger_cycles_have_leakage(self):
        t, y, _ = synthesize([Component(2.25, 1)], 100, 1)
        s = decompose(t, y)
        rebuilt, _ = reconstruct(s, 1)
        self.assertGreater(np.sqrt(np.mean((rebuilt-y)**2)), .1)

    def test_alias_signed_frequency_preserves_phase_at_samples(self):
        for f in (60, 140, -60, 50, 100):
            t = np.arange(200)/100
            folded = alias_frequency(f, 100)
            self.assertGreaterEqual(folded, -50)
            self.assertLess(folded, 50)
            np.testing.assert_allclose(np.cos(2*np.pi*f*t+.7), np.cos(2*np.pi*folded*t+.7), atol=4e-13)
        self.assertAlmostEqual(alias_frequency(60, 100), -40)

    def test_square_and_triangle_preset_convergence_away_from_edges(self):
        for name in ("方波", "三角波", "锯齿波", "正弦"):
            t, y, _ = synthesize(preset_components(name), 1000, 1)
            self.assertTrue(np.all(np.isfinite(y)))
        _, square, _ = synthesize(preset_components("方波"), 1000, 1)
        self.assertAlmostEqual(square[250], 1, delta=.05)
        _, triangle, _ = synthesize(preset_components("三角波"), 1000, 1)
        self.assertAlmostEqual(triangle[250], 1, delta=.03)

    def test_real_data_rejected_before_fft_if_irregular_or_nonfinite(self):
        for t, y in (([0, .1, .21, .3], [1]*4), ([0, .1, .1, .3], [1]*4),
                     ([0, .1, .2, .3], [1, 1, np.nan, 1]), ([0, .1], [1, 1]),
                     ([0, .1, .2, .3], [1, 1, 1])):
            with self.subTest(t=t), self.assertRaises(ValueError):
                decompose(t, y)

    def test_component_and_resource_limits(self):
        for components, fs, duration in (([], 100, 2), ([Component(1, np.nan)], 100, 2),
                ([Component(-1, 1)], 100, 2), ([Component(1, -1)], 100, 2),
                ([Component(1, 1)]*33, 100, 2), ([Component(1, 1)], 1e9, 1),
                ([Component(1, 1)], 0, 2), ([Component(1, 1)], 100, 2000),
                ([Component(1, 1)], 1e-300, 1e301)):
            with self.subTest(fs=fs, n=len(components)), self.assertRaises(ValueError):
                synthesize(components, fs, duration)

    def test_bad_reconstruction_counts_rejected(self):
        s = decompose(np.arange(10), np.ones(10))
        for k in (-1, 1.2, 100, True):
            with self.subTest(k=k), self.assertRaises(ValueError):
                reconstruct(s, k)

    def test_frequency_band_removes_known_interference_and_preserves_mean(self):
        t = np.arange(1000)/100
        wanted = 2+np.cos(2*np.pi*3*t+.4)
        s = decompose(t, wanted+.3*np.cos(2*np.pi*17*t))
        rebuilt, mask = reconstruct_band(s, 0, 5)
        np.testing.assert_allclose(rebuilt, wanted, atol=4e-14)
        self.assertTrue(mask[0])
        centered, _ = reconstruct_band(s, 0, 5, keep_mean=False)
        np.testing.assert_allclose(centered, wanted-2, atol=4e-14)

    def test_constant_data_does_not_create_fft_noise_after_dc_removal(self):
        t = np.arange(1693)/50
        y = np.full(len(t), -.000133)
        s = decompose(t, y)
        np.testing.assert_array_equal(s["coeff"][1:], 0)
        for y_out in (reconstruct(s, 3, keep_mean=False)[0], reconstruct_band(s, 0, 25, keep_mean=False)[0]):
            np.testing.assert_array_equal(y_out, 0)

    def test_band_rejects_out_of_range_and_nonfinite_cutoffs(self):
        s = decompose(np.arange(100)/50, np.ones(100))
        for low, high in ((-1, 4), (5, 2), (0, 26), (0, np.nan), (0, np.inf)):
            with self.subTest(low=low, high=high), self.assertRaises(ValueError):
                reconstruct_band(s, low, high)

    def test_band_edge_nyquist_and_zero_width_band(self):
        t = np.arange(100)/100
        y = 3+2*np.cos(2*np.pi*50*t)
        s = decompose(t, y)
        rebuilt, _ = reconstruct_band(s, 50, 50, keep_mean=False)
        np.testing.assert_allclose(rebuilt, y-3, atol=2e-14)
        dc, _ = reconstruct_band(s, 0, 0)
        np.testing.assert_allclose(dc, 3, atol=2e-14)


class PathFourierTests(unittest.TestCase):
    def test_resampling_equal_arc_length_and_no_duplicate_endpoint(self):
        z = resample_path([0, 1, 1+1j, 1j, 0], 8)
        np.testing.assert_allclose(abs(np.roll(z, -1)-z), .5)
        self.assertNotEqual(z[0], z[-1])

    def test_circle_has_single_rotation_and_undoubled_radius(self):
        for direction in (1, -1):
            z = 2+3j+1.5*np.exp(direction*2j*np.pi*np.arange(513)/512)
            s = path_spectrum(z)
            k = s["order"][0]
            self.assertEqual(s["frequency"][k], direction)
            self.assertAlmostEqual(abs(s["coeff"][k]), 1.5, places=10)
            np.testing.assert_allclose(path_reconstruct(s, 1, np.arange(512)/512), s["points"], atol=1e-12)

    def test_full_complex_reconstruction_for_all_presets(self):
        for name in ("圆", "心形", "星形", "方形"):
            s = path_spectrum(preset_path(name))
            rebuilt = path_reconstruct(s, 511, np.arange(512)/512)
            np.testing.assert_allclose(rebuilt, s["points"], atol=2e-13)
            self.assertAlmostEqual(abs(path_reconstruct(s, 16, 0)-path_reconstruct(s, 16, 1)), 0, places=12)

    def test_chain_tip_equals_reconstruction(self):
        s = path_spectrum(preset_path("心形"))
        for phase in (0, .1, .75):
            self.assertAlmostEqual(abs(s["coeff"][0]+sum(path_vectors(s, 12, phase))-path_reconstruct(s, 12, phase)), 0)

    def test_bad_strokes_and_counts_rejected(self):
        for z in ([0, 0, 0], [0, 1], [0, 1, np.nan], [[0, 1, 2]]):
            with self.subTest(z=z), self.assertRaises(ValueError):
                path_spectrum(z)
        s = path_spectrum(preset_path("圆"))
        for k in (-1, 1.5, 512, True):
            with self.subTest(k=k), self.assertRaises(ValueError):
                path_reconstruct(s, k, .2)


if __name__ == "__main__":
    unittest.main()
