import unittest
import numpy as np
from controllab.core.spectral_analysis import analyze_spectrum, band_power


class SpectralAnalysisTests(unittest.TestCase):
    def test_window_corrects_coherent_sinusoid_and_retains_signed_mean_separately(self):
        t = np.arange(1000)/100.
        y = 2+3*np.sin(2*np.pi*7*t)
        for window in ("hann", "boxcar"):
            with self.subTest(window=window):
                r = analyze_spectrum(t, y, window=window, segment=200)
                self.assertAlmostEqual(r["amplitude"][70], 3, places=11)
                self.assertAlmostEqual(r["amplitude"][0], 2, places=11)
                self.assertAlmostEqual(r["mean"], 2, places=11)
                np.testing.assert_array_equal(y, r["raw"])

    def test_welch_density_integrates_to_sine_mean_square_and_band_power(self):
        t = np.arange(2000)/100.
        r = analyze_spectrum(t, 2*np.sin(2*np.pi*10*t), segment=200)
        self.assertAlmostEqual(r["psd_integral"], 2, places=11)
        self.assertAlmostEqual(band_power(r, 8, 12), 2, places=11)
        self.assertLess(band_power(r, 20, 40), 1e-20)

    def test_time_frequency_follows_two_separate_frequency_intervals(self):
        t = np.arange(2000)/100.
        y = np.where(t < 10, np.sin(2*np.pi*4*t), np.sin(2*np.pi*16*t))
        r = analyze_spectrum(t, y, segment=200)
        f = r["time_frequency"]
        peak = f[np.argmax(r["time_power"], axis=0)]
        np.testing.assert_allclose(peak[r["time_centers"] < 9], 4, atol=.5)
        np.testing.assert_allclose(peak[r["time_centers"] > 11], 16, atol=.5)

    def test_dc_mean_removal_is_explicit_and_does_not_change_raw(self):
        t = np.arange(300)/50.
        y = np.full(300, -.125)
        r = analyze_spectrum(t, y, remove_mean=True)
        np.testing.assert_array_equal(r["displayed"], 0)
        np.testing.assert_array_equal(r["psd"], 0)
        np.testing.assert_array_equal(r["time_power"], 0)
        np.testing.assert_array_equal(y, r["raw"])
        self.assertEqual(r["mean"], -.125)

    def test_even_nyquist_is_not_doubled(self):
        t = np.arange(200)/50.
        r = analyze_spectrum(t, (-1.)**np.arange(200), window="boxcar", segment=200)
        self.assertAlmostEqual(r["amplitude"][-1], 1, places=12)
        self.assertAlmostEqual(r["psd_integral"], 1, places=12)

    def test_time_frequency_view_is_bounded_for_long_records(self):
        t = np.arange(10000)/100.
        r = analyze_spectrum(t, np.sin(t), segment=4)
        self.assertLessEqual(len(r["time_centers"]), 600)
        self.assertEqual(r["time_power"].shape[1], len(r["time_centers"]))

    def test_irregular_clock_invalid_window_and_segment_are_rejected(self):
        t = np.arange(10)/100.
        for kwargs in ({"segment": 3}, {"segment": True}, {"segment": 4.5}, {"window": "fake"}, {"remove_mean": 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                analyze_spectrum(t, np.ones(10), **kwargs)
        t[5] += .005
        with self.assertRaises(ValueError):
            analyze_spectrum(t, np.ones(10))

    def test_band_bounds_and_segment_clamp(self):
        r = analyze_spectrum(np.arange(10)/100., np.ones(10), segment=1000)
        self.assertEqual(r["segment"], 10)
        for bounds in ((-1, 2), (4, 2), (0, 51), (0, float("nan"))):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                band_power(r, *bounds)


if __name__ == "__main__":
    unittest.main()
