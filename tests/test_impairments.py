import math
import unittest

import numpy as np

from controllab.core.impairments import AntiAliasFilter, JitterSchedule, Quantizer, SensorFilter


class QuantizerTests(unittest.TestCase):
    def test_scalar_quantization_step_offset_and_signed_error(self):
        quantizer = Quantizer(step=0.5)
        cases = [(-1.26, -1.5), (-0.75, -1.0), (-0.25, -0.5), (0.0, 0.0),
                 (0.25, 0.5), (0.75, 1.0), (1.26, 1.5)]
        for value, expected in cases:
            with self.subTest(value=value):
                quantized, error = quantizer.apply(value)
                self.assertIsInstance(quantized, float)
                self.assertIsInstance(error, float)
                self.assertAlmostEqual(quantized, expected, places=15)
                self.assertAlmostEqual(error, quantized - value, places=15)
                self.assertLessEqual(abs(error), quantizer.step / 2.0 + 1e-15)

        offset_quantizer = Quantizer(step=0.2, offset=0.05)
        quantized, error = offset_quantizer.apply(0.36)
        self.assertAlmostEqual(quantized, 0.45, places=15)
        self.assertAlmostEqual(error, 0.09, places=15)
        self.assertAlmostEqual((quantized - offset_quantizer.offset) / offset_quantizer.step,
                               2.0, places=15)

    def test_half_step_ties_round_away_from_zero(self):
        quantizer = Quantizer(step=1.0)
        values = np.array([-2.5, -1.5, -0.5, 0.5, 1.5, 2.5])
        expected = np.array([-3.0, -2.0, -1.0, 1.0, 2.0, 3.0])
        quantized, error = quantizer.apply_array(values)
        np.testing.assert_array_equal(quantized, expected)
        np.testing.assert_allclose(error, expected - values, atol=0.0, rtol=0.0)

    def test_array_quantization_preserves_input_and_error_bound(self):
        rng = np.random.default_rng(20261023)
        values = rng.uniform(-100.0, 100.0, size=(7, 11))
        before = values.copy()
        quantizer = Quantizer(step=0.25, offset=0.1)
        quantized, error = quantizer.apply_array(values)

        np.testing.assert_array_equal(values, before)
        self.assertEqual(quantized.shape, values.shape)
        self.assertEqual(error.shape, values.shape)
        self.assertFalse(np.shares_memory(quantized, values))
        self.assertFalse(np.shares_memory(error, values))
        self.assertTrue(np.all(np.isfinite(quantized)))
        self.assertTrue(np.all(np.isfinite(error)))
        self.assertLessEqual(float(np.max(np.abs(error))), quantizer.step / 2.0 + 1e-12)
        levels = (quantized - quantizer.offset) / quantizer.step
        np.testing.assert_allclose(levels, np.round(levels), atol=1e-12, rtol=0.0)

    def test_empty_and_multidimensional_arrays(self):
        quantizer = Quantizer(step=0.1)
        quantized, error = quantizer.apply_array(np.empty((0, 3)))
        self.assertEqual(quantized.shape, (0, 3))
        self.assertEqual(error.shape, (0, 3))
        quantized, error = quantizer.apply_array([[0.14, -0.14], [0.16, -0.16]])
        self.assertEqual(quantized.shape, (2, 2))
        np.testing.assert_allclose(quantized, [[0.1, -0.1], [0.2, -0.2]], atol=1e-15)
        np.testing.assert_allclose(error, [[-0.04, 0.04], [0.04, -0.04]], atol=1e-15)

    def test_rejects_bool_nonfinite_complex_and_non_numeric(self):
        quantizer = Quantizer(step=0.5)
        bad_scalars = [float("nan"), float("inf"), float("-inf"), True, False, np.bool_(True)]
        for value in bad_scalars:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    quantizer.apply(value)
                with self.assertRaises(ValueError):
                    quantizer.apply_array([value])

        bad_arrays = [
            np.array([0.0, float("nan")]),
            np.array([0.0, float("inf")]),
            np.array([True, False]),
            [1.0, False],
            np.array([1.0 + 2.0j]),
            ["1.0", "2.0"],
            [1.0, None],
        ]
        for values in bad_arrays:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    quantizer.apply_array(values)

    def test_rejects_invalid_step_and_offset(self):
        for step in (0.0, -0.5, float("nan"), float("inf"), True, None):
            with self.subTest(step=step):
                with self.assertRaises(ValueError):
                    Quantizer(step)
        for offset in (float("nan"), float("inf"), float("-inf"), True, None):
            with self.subTest(offset=offset):
                with self.assertRaises(ValueError):
                    Quantizer(0.5, offset)

    def test_unrepresentable_quantization_fails_instead_of_returning_inf(self):
        with self.assertRaises(ValueError):
            Quantizer(step=1e-300).apply(1e308)


class JitterScheduleTests(unittest.TestCase):
    def test_zero_jitter_is_strictly_uniform(self):
        schedule = JitterSchedule(dt=0.02, jitter_fraction=0.0, seed=123)
        intervals = schedule.intervals(64)
        self.assertEqual(intervals.shape, (64,))
        np.testing.assert_array_equal(intervals, np.full(64, 0.02))
        self.assertEqual(schedule.mean_dt, 0.02)
        self.assertEqual(schedule.max_relative_jitter, 0.0)

    def test_jittered_intervals_are_positive_bounded_reproducible_and_seeded(self):
        schedule = JitterSchedule(dt=0.02, jitter_fraction=0.25, seed=42)
        intervals = schedule.intervals(4000)

        self.assertEqual(intervals.shape, (4000,))
        self.assertTrue(np.all(np.isfinite(intervals)))
        self.assertTrue(np.all(intervals > 0.0))
        self.assertGreaterEqual(float(np.min(intervals)), 0.02 * 0.75)
        self.assertLessEqual(float(np.max(intervals)), 0.02 * 1.25)
        self.assertLessEqual(schedule.max_relative_jitter, 0.25 + 1e-12)
        self.assertGreater(schedule.max_relative_jitter, 0.20)
        self.assertAlmostEqual(schedule.mean_dt, 0.02, delta=5e-4)
        self.assertAlmostEqual(schedule.mean_dt, float(np.mean(intervals)), places=15)
        self.assertGreater(float(np.std(intervals)), 0.0)
        np.testing.assert_array_equal(intervals, schedule.intervals(4000))

        same_seed = JitterSchedule(0.02, 0.25, 42).intervals(4000)
        np.testing.assert_array_equal(intervals, same_seed)
        other_seed = JitterSchedule(0.02, 0.25, 43).intervals(4000)
        self.assertFalse(np.array_equal(intervals, other_seed))

        prefix = schedule.intervals(100)
        np.testing.assert_array_equal(prefix, schedule.intervals(500)[:100])

    def test_half_jitter_stays_strictly_positive(self):
        schedule = JitterSchedule(dt=0.01, jitter_fraction=0.5, seed=7)
        intervals = schedule.intervals(2000)
        self.assertTrue(np.all(intervals >= 0.005))
        self.assertTrue(np.all(intervals <= 0.015))
        self.assertLessEqual(schedule.max_relative_jitter, 0.5 + 1e-12)

    def test_empty_intervals_and_stats_fallback(self):
        schedule = JitterSchedule(dt=0.05, jitter_fraction=0.2, seed=1)
        intervals = schedule.intervals(0)
        self.assertEqual(intervals.shape, (0,))
        self.assertEqual(schedule.mean_dt, 0.05)
        self.assertEqual(schedule.max_relative_jitter, 0.0)

    def test_rejects_invalid_parameters(self):
        for dt in (0.0, -0.1, float("nan"), float("inf"), True, None):
            with self.subTest(dt=dt):
                with self.assertRaises(ValueError):
                    JitterSchedule(dt)
        for fraction in (-1e-12, 0.5000001, float("nan"), float("inf"), True):
            with self.subTest(fraction=fraction):
                with self.assertRaises(ValueError):
                    JitterSchedule(0.01, fraction)
        for seed in (-1, 1.5, True, None):
            with self.subTest(seed=seed):
                with self.assertRaises(ValueError):
                    JitterSchedule(0.01, 0.1, seed)
        schedule = JitterSchedule(0.01, 0.1, seed=0)
        for count in (-1, 1.5, True):
            with self.subTest(count=count):
                with self.assertRaises(ValueError):
                    schedule.intervals(count)


class SensorFilterTests(unittest.TestCase):
    def test_step_response_matches_analytic_backward_euler_solution(self):
        tf, dt, n = 0.2, 0.01, 1200
        alpha = tf / (tf + dt)
        filt = SensorFilter(tf, dt)
        outputs = np.array([filt.update(1.0) for _ in range(n)])
        expected = 1.0 - alpha ** np.arange(1, n + 1)
        np.testing.assert_allclose(outputs, expected, atol=1e-9, rtol=0.0)
        self.assertTrue(np.all(np.diff(outputs) >= 0.0))

    def test_reset_sets_initial_measurement(self):
        filt = SensorFilter(tf=0.3, dt=0.02)
        filt.reset(2.5)
        self.assertAlmostEqual(filt.update(2.5), 2.5, places=15)
        self.assertLess(filt.update(0.0), 2.5)
        self.assertGreater(filt.update(0.0), 0.0)

    def test_zero_tf_is_exact_pass_through(self):
        filt = SensorFilter(tf=0.0, dt=0.01)
        values = np.array([1.5, -2.0, 0.0, 4.0])
        before = values.copy()
        outputs = np.array([filt.update(value) for value in values])
        np.testing.assert_array_equal(outputs, values)
        np.testing.assert_array_equal(values, before)
        self.assertEqual(filt.phase_lag_deg(123.0), 0.0)

    def test_phase_lag_matches_continuous_prototype_at_low_frequency(self):
        tf, dt = 0.1, 0.001
        filt = SensorFilter(tf, dt)
        alpha = tf / (tf + dt)
        self.assertAlmostEqual(filt.phase_lag_deg(1.0 / (2.0 * math.pi * tf)), 45.0, places=12)
        for frequency in (0.02, 0.05, 0.2, 1.0):
            with self.subTest(frequency=frequency):
                theta = 2.0 * math.pi * frequency * dt
                response = (1.0 - alpha) / (1.0 - alpha * np.exp(-1j * theta))
                measured_lag = math.degrees(-np.angle(response))
                self.assertAlmostEqual(measured_lag, filt.phase_lag_deg(frequency), delta=0.06)

        phases = [filt.phase_lag_deg(f) for f in (0.0, 1.0, 10.0, 100.0)]
        self.assertEqual(phases[0], 0.0)
        self.assertTrue(all(b > a for a, b in zip(phases, phases[1:])))
        self.assertLess(phases[-1], 90.0)

    def test_rejects_invalid_parameters_and_inputs(self):
        for tf in (-1e-12, float("nan"), float("inf"), True, None):
            with self.subTest(tf=tf):
                with self.assertRaises(ValueError):
                    SensorFilter(tf, 0.01)
        for dt in (0.0, -0.01, float("nan"), float("inf"), True):
            with self.subTest(dt=dt):
                with self.assertRaises(ValueError):
                    SensorFilter(0.1, dt)
        filt = SensorFilter(0.1, 0.01)
        for bad in (float("nan"), float("inf"), float("-inf"), True, None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    filt.update(bad)
                with self.assertRaises(ValueError):
                    filt.reset(bad)
        for frequency in (-1.0, float("nan"), float("inf"), True):
            with self.subTest(frequency=frequency):
                with self.assertRaises(ValueError):
                    filt.phase_lag_deg(frequency)

    def test_finite_inputs_produce_finite_outputs(self):
        filt = SensorFilter(0.05, 0.002)
        values = np.sin(np.linspace(0.0, 20.0, 2000))
        before = values.copy()
        outputs = np.array([filt.update(value) for value in values])
        np.testing.assert_array_equal(values, before)
        self.assertTrue(np.all(np.isfinite(outputs)))
        self.assertFalse(np.any(np.isnan(outputs)))


class AntiAliasFilterTests(unittest.TestCase):
    def test_cutoff_and_dc_attenuation(self):
        filt = AntiAliasFilter(cutoff_hz=10.0, dt=0.01)
        self.assertAlmostEqual(filt.attenuation_db(0.0), 0.0, places=15)
        self.assertAlmostEqual(filt.attenuation_db(10.0), -3.0102999566398125, places=9)
        self.assertEqual(filt.attenuation_db(50.0), -math.inf)
        self.assertGreater(filt.attenuation_db(1.0), -0.1)

    def test_attenuation_is_monotone_approaching_nyquist(self):
        filt = AntiAliasFilter(cutoff_hz=10.0, dt=0.01)
        frequencies = [0.0, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 40.0, 49.0, 49.9]
        attenuations = [filt.attenuation_db(f) for f in frequencies]
        for lower, upper in zip(attenuations, attenuations[1:]):
            self.assertLess(upper, lower)
        self.assertLess(attenuations[-1], -50.0)
        self.assertEqual(filt.attenuation_db(50.0), -math.inf)

    def test_step_response_is_stable_monotone_and_reaches_unity(self):
        filt = AntiAliasFilter(cutoff_hz=10.0, dt=0.01)
        outputs = np.array([filt.update(1.0) for _ in range(1000)])
        self.assertTrue(np.all(np.isfinite(outputs)))
        self.assertTrue(np.all(outputs >= -1e-12))
        self.assertTrue(np.all(outputs <= 1.0 + 1e-12))
        self.assertTrue(np.all(np.diff(outputs) >= -1e-15))
        self.assertAlmostEqual(float(outputs[-1]), 1.0, places=12)

    def test_reset_preserves_constant_input(self):
        filt = AntiAliasFilter(cutoff_hz=5.0, dt=0.02)
        filt.reset(3.0)
        self.assertAlmostEqual(filt.update(3.0), 3.0, places=14)
        self.assertLess(filt.update(0.0), 3.0)

    def test_rejects_invalid_cutoff_and_dt(self):
        for cutoff in (0.0, -1.0, float("nan"), float("inf"), True):
            with self.subTest(cutoff=cutoff):
                with self.assertRaises(ValueError):
                    AntiAliasFilter(cutoff, 0.01)
        for dt in (0.0, -0.01, float("nan"), float("inf"), True):
            with self.subTest(dt=dt):
                with self.assertRaises(ValueError):
                    AntiAliasFilter(10.0, dt)
        with self.assertRaises(ValueError):
            AntiAliasFilter(5.0, 0.1)  # cutoff == Nyquist
        with self.assertRaises(ValueError):
            AntiAliasFilter(6.0, 0.1)  # cutoff > Nyquist

    def test_rejects_invalid_frequency_and_input(self):
        filt = AntiAliasFilter(10.0, 0.01)
        for frequency in (-0.1, 50.0001, float("nan"), float("inf"), True):
            with self.subTest(frequency=frequency):
                with self.assertRaises(ValueError):
                    filt.attenuation_db(frequency)
        for bad in (float("nan"), float("inf"), float("-inf"), True, None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    filt.update(bad)
                with self.assertRaises(ValueError):
                    filt.reset(bad)

    def test_finite_inputs_produce_finite_outputs(self):
        filt = AntiAliasFilter(2.0, 0.01)
        values = np.cos(np.linspace(0.0, 10.0, 1000))
        before = values.copy()
        outputs = np.array([filt.update(value) for value in values])
        np.testing.assert_array_equal(values, before)
        self.assertTrue(np.all(np.isfinite(outputs)))
        self.assertFalse(np.any(np.isnan(outputs)))


if __name__ == "__main__":
    unittest.main()
