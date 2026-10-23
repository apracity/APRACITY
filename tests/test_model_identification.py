import math
import random
import unittest

import numpy as np

from controllab.core.model_identification import identify_model, simulate_fitted


def experiment(count=600, dt=0.02, gain=1.8, tau=0.35, delay=3, offset=0.4, noise=0.0):
    """Independent exact-ZOH generator with explicit pre-record equilibrium."""
    rng = random.Random(314159)
    u, level = [], 0.0
    for k in range(count):
        if k % 17 == 0:
            level = rng.uniform(-1.5, 2.0)
        u.append(level)
    t = [k * dt for k in range(count)]
    state, a = offset + gain * u[0], math.exp(-dt / tau)
    clean = [state]
    for k in range(count - 1):
        applied = u[max(0, k - delay)]
        state = a * state + (1 - a) * (gain * applied + offset)
        clean.append(state)
    y = [value + rng.gauss(0, noise) for value in clean]
    return t, u, y


class IdentificationTests(unittest.TestCase):
    def test_exact_zoh_recovers_gain_tau_delay_and_dc_offset(self):
        t, u, y = experiment()
        result = identify_model(t, u, y, max_delay=8)
        self.assertTrue(result.transferable)
        self.assertAlmostEqual(result.gain, 1.8, places=10)
        self.assertAlmostEqual(result.tau, 0.35, places=10)
        self.assertAlmostEqual(result.delay, 0.06, places=10)
        self.assertAlmostEqual(result.offset, 0.4, places=10)
        self.assertEqual(result.stats["delay_samples"], 3)
        self.assertLess(result.stats["validation_rmse"], 1e-10)
        self.assertGreater(result.stats["validation_r2"], 0.999999999)

    def test_zero_delay_has_no_spurious_one_sample_transport_delay(self):
        t, u, y = experiment(delay=0)
        result = identify_model(t, u, y, max_delay=8)
        self.assertEqual(result.stats["delay_samples"], 0)
        self.assertEqual(result.delay, 0)
        transition = next(k for k in range(1, len(u)) if u[k] != u[k - 1])
        expected = result.a * y[transition] + result.b * u[transition] + result.intercept
        self.assertAlmostEqual(result.fit_y[transition + 1], expected, places=11)
        self.assertNotAlmostEqual(result.fit_y[transition + 1], result.fit_y[transition], places=5)

    def test_noise_still_recovers_parameters_and_heldout_dynamics(self):
        t, u, y = experiment(count=1200, noise=0.01)
        result = identify_model(t, u, y, max_delay=8)
        self.assertAlmostEqual(result.gain, 1.8, delta=0.03)
        self.assertAlmostEqual(result.tau, 0.35, delta=0.03)
        self.assertEqual(result.stats["delay_samples"], 3)
        self.assertGreater(result.stats["validation_r2"], 0.99)
        self.assertTrue(result.transferable)

    def test_all_predictions_align_and_warmup_is_not_scored(self):
        t, u, y = experiment()
        result = identify_model(t, u, y)
        self.assertEqual(len(result.fit_y), len(t))
        self.assertEqual(len(result.one_step_y), len(t))
        self.assertTrue(all(math.isfinite(v) for v in result.fit_y + result.one_step_y))
        warmup = result.stats["warmup_samples"]
        self.assertEqual(warmup, 4)
        self.assertEqual(result.fit_y[:warmup], y[:warmup])
        train_end = result.stats["train_end"]
        expected = math.sqrt(np.mean((np.array(y[warmup:train_end]) - result.fit_y[warmup:train_end]) ** 2))
        self.assertAlmostEqual(result.stats["train_rmse"], expected, places=12)

    def test_validation_outputs_do_not_fit_coefficients_or_reseed_free_run(self):
        t, u, y = experiment(delay=0)
        original = identify_model(t, u, y, max_delay=0)
        changed = y[:]
        cut = original.stats["train_end"]
        changed[cut:] = [value + 3 for value in changed[cut:]]
        poisoned = identify_model(t, u, changed, max_delay=0)
        self.assertEqual((original.a, original.b, original.intercept), (poisoned.a, poisoned.b, poisoned.intercept))
        self.assertEqual(original.fit_y, poisoned.fit_y)
        self.assertGreater(poisoned.stats["validation_rmse"], 2.9)
        self.assertFalse(poisoned.transferable)
        self.assertFalse(poisoned.stats["parameters_fit_on_validation"])

    def test_validation_failure_is_not_hidden_by_one_step_feedback(self):
        t, u, y = experiment(delay=0)
        cut = int(len(y) * 0.7)
        # An unmodelled offset disturbance makes output feedback predictions
        # appear much better than a genuine free-run validation.
        y[cut:] = [value + 2 for value in y[cut:]]
        result = identify_model(t, u, y, max_delay=0)
        self.assertGreater(result.stats["validation_rmse"], 1.9)
        self.assertLess(result.stats["one_step_rmse"], 0.3)
        self.assertFalse(result.transferable)

    def test_negative_gain_is_diagnostic_and_cannot_map_positive_template(self):
        result = identify_model(*experiment(gain=-1.8))
        self.assertFalse(result.transferable)
        self.assertTrue(result.stats["stable"])
        self.assertFalse(result.stats["positive_gain"])
        self.assertLess(result.stats["discrete_steady_gain"], 0)
        self.assertEqual((result.gain, result.tau, result.delay, result.offset), (None,) * 4)

    def test_negative_discrete_pole_is_not_a_continuous_inertia(self):
        t, u, _ = experiment(delay=0)
        y = [0.0]
        for value in u[:-1]:
            y.append(-0.4 * y[-1] + 0.8 * value + 0.1)
        result = identify_model(t, u, y, max_delay=0)
        self.assertAlmostEqual(result.a, -0.4, places=10)
        self.assertTrue(result.stats["stable"])
        self.assertFalse(result.stats["mapping_valid"])
        self.assertFalse(result.transferable)

    def test_unstable_discrete_model_is_not_transferred(self):
        t, u, _ = experiment(count=120, delay=0)
        y = [0.0]
        for value in u[:-1]:
            y.append(1.015 * y[-1] + 0.1 * value + 0.01)
        result = identify_model(t, u, y, max_delay=0)
        self.assertAlmostEqual(result.a, 1.015, places=10)
        self.assertFalse(result.stats["stable"])
        self.assertFalse(result.transferable)
        self.assertIsNone(result.tau)

    def test_centered_scaling_handles_large_offsets_and_input_units(self):
        t, u, y = experiment()
        large_u = [value * 1e6 + 1e9 for value in u]
        large_y = [value + 1e9 for value in y]
        result = identify_model(t, large_u, large_y, max_delay=8)
        self.assertAlmostEqual(result.gain * 1e6, 1.8, places=5)
        self.assertAlmostEqual(result.tau, 0.35, places=5)
        self.assertEqual(result.stats["delay_samples"], 3)
        self.assertLess(result.stats["condition_number"], 100)

    def test_constant_input_is_rejected(self):
        t, u, y = experiment()
        with self.assertRaisesRegex(ValueError, "输入 u.*基本不变"):
            identify_model(t, [1.0] * len(u), y)

    def test_constant_output_is_rejected(self):
        t, u, y = experiment()
        with self.assertRaisesRegex(ValueError, "输出 y.*基本不变"):
            identify_model(t, u, [0.0] * len(y))

    def test_excitation_only_in_validation_is_rejected(self):
        t, u, y = experiment()
        u[:int(len(u) * 0.7)] = [1.0] * int(len(u) * 0.7)
        with self.assertRaisesRegex(ValueError, "激励不足"):
            identify_model(t, u, y)

    def test_rank_deficient_data_does_not_invent_a_model(self):
        t, u, _ = experiment()
        y = [2 * value + 1 for value in u]
        with self.assertRaisesRegex(ValueError, "相关性过高"):
            identify_model(t, u, y, max_delay=0)

    def test_flat_validation_input_is_disclosed(self):
        t, u, y = experiment()
        cut, a = int(len(t) * 0.7), math.exp(-0.02 / 0.35)
        for k in range(cut, len(u)):
            u[k] = 1.0
        for k in range(cut - 1, len(y) - 1):
            y[k + 1] = a * y[k] + (1 - a) * (1.8 * u[max(0, k - 3)] + 0.4)
        result = identify_model(t, u, y)
        self.assertFalse(result.stats["validation_input_excited"])
        self.assertIn("验证段输入没有明显变化", result.explanation)

    def test_bad_times_and_nonfinite_data_are_rejected(self):
        t, u, y = experiment()
        for field in (0, 1, 2):
            arrays = [t[:], u[:], y[:]]
            arrays[field][20] = float("nan")
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "非有限"):
                identify_model(*arrays)
        for time in (t[:20] + [t[19]] + t[21:], t[:20] + [-1.0] + t[21:]):
            with self.assertRaisesRegex(ValueError, "严格递增"):
                identify_model(time, u, y)

    def test_irregular_sampling_is_not_silently_resampled(self):
        t, u, y = experiment()
        t[20] += 0.002
        with self.assertRaisesRegex(ValueError, "等间隔.*重采样"):
            identify_model(t, u, y)

    def test_minimum_dataset_and_delay_limit(self):
        result = identify_model(*experiment(count=30, delay=0))
        self.assertEqual(result.stats["sample_count"], 30)
        self.assertEqual(result.stats["max_delay_searched"], 8)
        for delay in (-1, 31, True, 1.5):
            with self.subTest(delay=delay), self.assertRaises(ValueError):
                identify_model(*experiment(), max_delay=delay)

    def test_invalid_method_and_shapes_have_actionable_errors(self):
        data = experiment()
        with self.assertRaisesRegex(ValueError, "辨识方法"):
            identify_model(*data, method="invented")
        with self.assertRaisesRegex(ValueError, "至少有 30"):
            identify_model(*[values[:20] for values in data])
        with self.assertRaisesRegex(ValueError, "等长"):
            identify_model(data[0], data[1][:-1], data[2])
        with self.assertRaisesRegex(ValueError, "一维"):
            identify_model([data[0]], data[1], data[2])

    def test_replay_reproduces_fit_without_validation_output_feedback(self):
        t, u, y = experiment()
        result = identify_model(t, u, y)
        np.testing.assert_allclose(simulate_fitted(t, u, result), result.fit_y, rtol=1e-13, atol=1e-13)
        np.testing.assert_allclose(simulate_fitted(t, u, result, initial_y=y[0]), y, rtol=1e-11, atol=1e-11)
        with self.assertRaisesRegex(ValueError, "采样周期"):
            simulate_fitted([2 * time for time in t], u, result)


class StepIdentificationTests(unittest.TestCase):
    @staticmethod
    def step_data(irregular=False, gain=1.6):
        dt, onset, tau, delay, u0, u1, offset = 0.01, 20, 0.4, 0.075, 0.3, 1.2, 0.7
        t = [k * dt + (0.001 * math.sin(k) if irregular else 0) for k in range(1200)]
        u = [u0 if k < onset else u1 for k in range(len(t))]
        before = gain * u0 + offset
        y = [before if time <= t[onset] + delay else gain * u1 + offset + (before - gain * u1 - offset) * math.exp(-(time - t[onset] - delay) / tau) for time in t]
        return t, u, y

    def test_crossing_estimate_and_fractional_delay_replay(self):
        data = self.step_data()
        result = identify_model(*data, method="step")
        self.assertAlmostEqual(result.gain, 1.6, delta=1e-8)
        self.assertAlmostEqual(result.tau, 0.4, delta=0.0002)
        self.assertAlmostEqual(result.delay, 0.075, delta=0.0002)
        self.assertAlmostEqual(result.offset, 0.7, delta=1e-8)
        self.assertLess(result.stats["validation_rmse"], 1e-6)
        self.assertTrue(result.transferable)
        self.assertFalse(result.stats["independent_validation"])
        self.assertTrue(result.stats["parameters_fit_on_validation"])
        self.assertIn("不属于独立留出验证", result.explanation)
        np.testing.assert_allclose(simulate_fitted(data[0], data[1], result), result.fit_y)

    def test_crossing_method_can_use_original_irregular_timestamps(self):
        result = identify_model(*self.step_data(irregular=True), method="step")
        self.assertFalse(result.stats["uniform_sampling"])
        self.assertAlmostEqual(result.tau, 0.4, delta=0.0003)
        self.assertLess(result.stats["validation_rmse"], 1e-6)

    def test_negative_step_gain_does_not_transfer(self):
        result = identify_model(*self.step_data(gain=-1.6), method="step")
        self.assertFalse(result.transferable)
        self.assertEqual((result.gain, result.tau, result.delay, result.offset), (None,) * 4)

    def test_step_estimate_rejects_multichange_experiment(self):
        with self.assertRaisesRegex(ValueError, "恰好一个"):
            identify_model(*experiment(), method="step")


if __name__ == "__main__":
    unittest.main(verbosity=2)
