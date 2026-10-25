import unittest
import math

import numpy as np

from controllab.core.data_analysis import ALGORITHMS, demo_data, process_signal


class SignalProcessingTests(unittest.TestCase):
    def setUp(self):
        self.t = np.arange(1000) / 100

    def test_constant_preservation_and_detrend_mean_removal(self):
        for algorithm in ALGORITHMS:
            with self.subTest(algorithm=algorithm):
                result = process_signal(self.t, np.full(1000, 3.2), algorithm,
                                        {"center": 20, "cutoff": 5})
                expected = 0 if algorithm == "detrend" else 3.2
                np.testing.assert_allclose(result.processed, expected, atol=1e-9)

    def test_moving_average_causal_prefix_and_window_one(self):
        t = np.arange(5, dtype=float)
        result = process_signal(t, [0, 0, 3, 0, 0], "moving_average", {"window": 3})
        np.testing.assert_allclose(result.processed, [0, 0, 1, 1, 1])
        result = process_signal(t, [0, 0, 3, 0, 0], "moving_average", {"window": 1})
        np.testing.assert_array_equal(result.processed, [0, 0, 3, 0, 0])

    def test_window_one_is_exact_identity_for_small_sensor_values(self):
        y = -0.000133 + np.arange(1693) * 1e-9
        result = process_signal(np.arange(len(y)) * .02, y, "moving_average", {"window": 1})
        np.testing.assert_array_equal(result.processed, y)
        self.assertEqual(result.stats["residual_rms"], 0)
        self.assertFalse(result.stats["raw_constant"])

    def test_constant_gyro_capture_stays_exactly_constant_for_all_windows(self):
        y = np.full(1693, -0.000133)
        for window in (1, 11, 1001):
            with self.subTest(window=window):
                result = process_signal(np.arange(len(y)) * .02, y, "moving_average", {"window": window})
                np.testing.assert_array_equal(result.processed, y)
                self.assertEqual(result.stats["raw_std"], 0)
                self.assertEqual(result.stats["processed_std"], 0)
                self.assertTrue(result.stats["raw_constant"])
                self.assertIn("整段测量值完全相同", result.info)

    def test_offset_moving_average_matches_independent_prefix_means(self):
        y = 1000 + np.random.default_rng(6050).normal(0, .001, 2107)
        window = 31
        result = process_signal(np.arange(len(y)) * .02, y, "moving_average", {"window": window})
        expected = [math.fsum(y[max(0, i-window+1):i+1]) / min(i+1, window)
                    for i in range(len(y))]
        np.testing.assert_allclose(result.processed, expected, rtol=0, atol=3e-13)

    def test_median_removes_isolated_impulse_without_changing_constant(self):
        y = np.full(1000, 2.0)
        y[500] = 20
        result = process_signal(self.t, y, "median", {"window": 5})
        np.testing.assert_array_equal(result.processed, np.full(1000, 2.0))

    def test_lowpass_has_expected_sinusoidal_attenuation(self):
        fs, frequency, cutoff = 100, 20, 2
        y = np.sin(2 * np.pi * frequency * self.t)
        result = np.array(process_signal(self.t, y, "lowpass", {"cutoff": cutoff}).processed)
        alpha = 1 - np.exp(-2 * np.pi * cutoff / fs)
        expected = alpha / abs(1 - (1 - alpha) * np.exp(-2j * np.pi * frequency / fs))
        measured = np.std(result[200:]) / np.std(y[200:])
        self.assertAlmostEqual(measured, expected, places=10)

    def test_butterworth_keeps_slow_component_and_reduces_fast_component(self):
        t = np.arange(4000) / 200
        y = np.sin(2*np.pi*1*t) + np.sin(2*np.pi*40*t)
        result = process_signal(t, y, "butterworth", {"cutoff": 5})
        tail = np.array(result.processed)[1000:]
        tail_t = t[1000:]
        slow_amplitude = 2 * abs(np.mean(tail * np.exp(-2j*np.pi*tail_t)))
        fast_amplitude = 2 * abs(np.mean(tail * np.exp(-2j*np.pi*40*tail_t)))
        self.assertGreater(slow_amplitude, 0.98)
        self.assertLess(fast_amplitude, 0.02)

    def test_notch_centered_on_interference_rejects_it(self):
        t = np.arange(8000) / 200
        y = np.sin(2*np.pi*50*t) + np.sin(2*np.pi*2*t)
        result = np.array(process_signal(t, y, "notch", {"center": 50, "quality": 20}).processed)
        remaining = result[4000:] - np.sin(2*np.pi*2*t[4000:])
        # Small nonzero phase shift at 2 Hz is allowed; the 50 Hz component vanishes.
        self.assertLess(np.std(remaining), 0.005)

    def test_savgol_preserves_quadratic_including_edges(self):
        y = 1.2 + 2*self.t + 0.1*self.t**2
        result = process_signal(self.t, y, "savgol", {"window": 21, "polyorder": 2})
        np.testing.assert_allclose(result.processed, y, atol=1e-10)

    def test_kalman_q_and_r_change_tracking_as_explained(self):
        y = np.zeros(1000)
        y[500:] = 1
        slow = process_signal(self.t, y, "kalman", {"q": 0.001, "r": 0.1})
        fast_q = process_signal(self.t, y, "kalman", {"q": 1, "r": 0.1})
        slow_r = process_signal(self.t, y, "kalman", {"q": 0.001, "r": 10})
        self.assertGreater(fast_q.processed[510], slow.processed[510])
        self.assertLess(slow_r.processed[510], slow.processed[510])
        self.assertGreater(slow.stats["covariance_last"], 0)

    def test_kalman_with_zero_q_matches_running_average(self):
        values = np.arange(5, dtype=float)
        result = process_signal(values, values, "kalman", {"q": 0, "r": 0.2})
        np.testing.assert_allclose(result.processed, [0, 0.5, 1, 1.5, 2], atol=1e-14)

    def test_detrend_removes_known_line(self):
        y = 4 + 2*self.t
        result = process_signal(self.t, y, "detrend", {"degree": 1})
        np.testing.assert_allclose(result.processed, 0, atol=1e-12)

    def test_one_sided_fft_amplitude_dc_and_nyquist(self):
        fs, n = 100, 1000
        t = np.arange(n) / fs
        y = 3 + 2 * np.cos(2*np.pi*5*t) + 0.5 * (-1.0)**np.arange(n)
        result = process_signal(t, y, "raw")
        freqs, spectrum = np.array(result.frequencies), np.array(result.raw_spectrum)
        self.assertAlmostEqual(freqs[50], 5)
        self.assertAlmostEqual(spectrum[0], 3, places=12)
        self.assertAlmostEqual(spectrum[50], 2, places=12)
        self.assertAlmostEqual(spectrum[-1], 0.5, places=12)

    def test_odd_length_fft_highest_bin_is_doubled(self):
        n = 999
        t = np.arange(n, dtype=float)
        y = 2 * np.cos(2*np.pi*((n-1)//2)*np.arange(n)/n)
        result = process_signal(t, y, "raw")
        self.assertAlmostEqual(result.raw_spectrum[-1], 2, places=10)

    def test_truth_metrics_are_optional_and_not_inferred(self):
        y = np.sin(self.t)
        without_truth = process_signal(self.t, y, "moving_average")
        self.assertNotIn("rmse_raw", without_truth.stats)
        self.assertNotIn("rmse_processed", without_truth.stats)
        with_truth = process_signal(self.t, y, "moving_average", truth=y)
        self.assertEqual(with_truth.stats["rmse_raw"], 0)
        self.assertGreater(with_truth.stats["rmse_processed"], 0)

    def test_irregular_timestamps_are_reported_and_results_map_back(self):
        t = np.cumsum(np.tile([0.008, 0.012], 500))
        y = np.ones(1000)*2
        result = process_signal(t, y, "butterworth", {"cutoff": 5})
        self.assertTrue(result.stats["irregular"])
        self.assertIn("线性插值", result.info)
        self.assertEqual(len(result.processed), len(t))
        np.testing.assert_allclose(result.processed, 2, atol=1e-11)

    def test_lowpass_uses_actual_time_intervals(self):
        t = np.array([0, 0.01, 0.02, 0.1, 0.2])
        y = [0, 1, 1, 1, 1]
        result = process_signal(t, y, "lowpass", {"cutoff": 1})
        np.testing.assert_allclose(result.processed, 1-np.exp(-2*np.pi*t), atol=1e-12)

    def test_invalid_input_data_and_lengths(self):
        cases = [([0,1,2,3], [0]*4), ([0,1,1,3,4], [0]*5), ([0,1,2,3,4], [0]*4),
                 ([0,1,2,3,4], [0,1,float("nan"),0,0]), ([0,1,2,3,4], [0,1,2+1j,0,0]),
                 ([[0,1,2,3,4]], [[0]*5])]
        for t, y in cases:
            with self.subTest(t=t), self.assertRaises(ValueError):
                process_signal(t, y, "raw")

    def test_invalid_parameters_have_explicit_errors(self):
        for algorithm, params in [("median", {"window": 4}), ("median", {"window": True}),
                                  ("lowpass", {"cutoff": 50}), ("notch", {"quality": 0}),
                                  ("savgol", {"window": 5, "polyorder": 5}),
                                  ("kalman", {"r": 0}), ("kalman", {"q": -1}),
                                  ("detrend", {"degree": 1.2}), ("raw", {"unknown": 1})]:
            with self.subTest(algorithm=algorithm, params=params), self.assertRaises(ValueError):
                process_signal(self.t, np.ones(1000), algorithm, params)

    def test_demo_is_repeatable_and_has_real_reference(self):
        a, b = demo_data(), demo_data()
        self.assertEqual(a, b)
        self.assertGreater(np.std(np.array(a["signal"])-a["truth"]), 0.2)
        self.assertEqual(len(a["t"]), len(a["truth"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
