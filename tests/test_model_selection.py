"""Physical generators use independent augmented-matrix exponentials."""
import copy
import json
import math
import random
import threading
import unittest
from dataclasses import asdict
from unittest.mock import patch

import numpy as np
from scipy.linalg import expm

from controllab.core.control_core import Config, SimulationCancelled, simulate
from controllab.core.model_identification import identify_model, simulate_fitted
from controllab.core.model_selection import identify_candidates, replay_model


def physical_record(kind, count=480, dt=0.02, gain=1.4, tau=0.32, wn=4.0,
                    zeta=0.3, delay=2, origin=0.35, initial_delta=0.17, rate=0.13, noise=0):
    rng = random.Random(20261023)
    inputs, level = [], 0.0
    for k in range(count):
        if k % 17 == 0:
            level = rng.uniform(-1.2, 1.5)
        inputs.append(level)
    if kind == "first":
        ac, bc = np.array([[-1/tau]]), np.array([gain/tau])
        initial = np.array([initial_delta])
    elif kind == "second":
        ac, bc = np.array([[0, 1], [-wn*wn, -2*zeta*wn]]), np.array([0, gain*wn*wn])
        initial = np.array([initial_delta, rate])
    elif kind == "position":
        ac, bc = np.array([[0, 1], [0, -1/tau]]), np.array([0, gain/tau])
        initial = np.array([initial_delta, rate])
    else:
        ac, bc = np.array([[0, 1], [0, 0]]), np.array([0, gain])
        initial = np.array([initial_delta, rate])
    n = len(bc)
    augmented = np.zeros((n+1, n+1))
    augmented[:n, :n], augmented[:n, n] = ac, bc
    transition = expm(augmented*dt)
    a, b = transition[:n, :n], transition[:n, n]
    state, outputs = initial.copy(), []
    for k in range(count):
        outputs.append(float(origin+state[0]+rng.gauss(0, noise)))
        state = a@state+b*inputs[max(0, k-delay)]
    return [k*dt for k in range(count)], inputs, outputs


class ModelSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records, cls.results = {}, {}
        for kind in ("first", "second", "position", "double"):
            cls.records[kind] = physical_record(kind)
            cls.results[kind] = identify_model(*cls.records[kind], method="auto", max_delay=5)

    def test_four_physical_templates_selected_without_euler_or_delay_shift(self):
        for kind, result in self.results.items():
            with self.subTest(kind=kind):
                self.assertEqual(result.model_kind, kind, result.explanation)
                self.assertTrue(result.transferable, result.explanation)
                self.assertAlmostEqual(result.gain, 1.4, delta=0.003)
                self.assertAlmostEqual(result.delay, 0.04, places=7)
                self.assertLess(result.stats["validation_rmse"], 1e-5)
                self.assertGreater(result.stats["validation_r2"], 0.99999)
                if kind in ("first", "position"):
                    self.assertAlmostEqual(result.tau, 0.32, delta=0.003)
                if kind == "second":
                    self.assertAlmostEqual(result.wn, 4, delta=0.005)
                    self.assertAlmostEqual(result.zeta, 0.3, delta=0.003)

    def test_initial_states_and_integrator_origin_have_explicit_semantics(self):
        for kind, result in self.results.items():
            with self.subTest(kind=kind):
                self.assertAlmostEqual(result.initial_output, 0.52, delta=1e-4)
                if kind != "first":
                    self.assertAlmostEqual(result.initial_rate, 0.13, delta=1e-4)
                self.assertTrue(result.stats["initial_state_estimated"])
                self.assertEqual(result.stats["warmup_samples"], 0)
                if kind in ("first", "second"):
                    self.assertAlmostEqual(result.offset, 0.35, delta=1e-4)
                    self.assertEqual(result.stats["offset_semantics"], "zero_input_equilibrium")
                else:
                    self.assertAlmostEqual(result.offset, 0.52, delta=1e-4)
                    self.assertEqual(result.stats["offset_semantics"], "initial_output_origin_not_equilibrium")

    def test_free_replay_matches_fitted_curves_and_never_resets_validation_state(self):
        for kind, result in self.results.items():
            with self.subTest(kind=kind):
                t, u, _ = self.records[kind]
                np.testing.assert_allclose(replay_model(t, u, result), result.fit_y, atol=1e-7, rtol=1e-8)
                np.testing.assert_allclose(simulate_fitted(t, u, result), result.fit_y, atol=1e-7, rtol=1e-8)
                self.assertFalse(result.stats["parameters_fit_on_validation"])
                self.assertTrue(result.stats["selection_used_validation"])

    def test_each_recommendation_is_a_real_valid_config_and_reproducible_simulation(self):
        for kind, result in self.results.items():
            with self.subTest(kind=kind):
                config = Config.from_dict(result.recommended_config)
                self.assertEqual(config.model, kind)
                self.assertEqual(config.controller, "pid")
                self.assertEqual(config.cascade, kind == "position")
                trace = simulate(config)
                self.assertTrue(all(math.isfinite(value) for value in trace.y))
                self.assertTrue(all(abs(value) <= config.limit for value in trace.u))
                self.assertLess(abs(trace.y[-1]-config.target), 0.12)
                if kind == "position":
                    self.assertIn("独立速度反馈", result.explanation)
                    self.assertIn("CL1", result.explanation)

    def test_all_candidate_summaries_and_full_result_are_json_safe(self):
        for result in self.results.values():
            self.assertEqual({item["model_kind"] for item in result.candidates}, {"first", "second", "position", "double"})
            json.dumps(asdict(result), allow_nan=False)
            self.assertIn("复杂度", result.explanation)
            self.assertIn("不能当作独立新实验", result.explanation)

    def test_zero_delay_has_no_added_transport_sample(self):
        result = identify_candidates(*physical_record("second", delay=0), max_delay=4)
        self.assertEqual(result.model_kind, "second")
        self.assertEqual(result.delay, 0)
        self.assertLess(result.stats["validation_rmse"], 1e-5)

    def test_noisy_second_order_recovers_shape_and_rejects_wrong_first_template(self):
        result = identify_model(*physical_record("second", noise=0.01), method="auto", max_delay=5)
        self.assertEqual(result.model_kind, "second", result.explanation)
        self.assertAlmostEqual(result.gain, 1.4, delta=0.03)
        self.assertAlmostEqual(result.wn, 4, delta=0.05)
        self.assertAlmostEqual(result.zeta, 0.3, delta=0.03)
        self.assertTrue(result.transferable, result.explanation)
        first = next(item for item in result.candidates if item["model_kind"] == "first")
        self.assertGreater(first["validation_rmse"], result.stats["validation_rmse"]*5)

    def test_large_output_offset_does_not_change_identified_dynamics(self):
        t, u, y = self.records["first"]
        shifted = identify_candidates(t, u, [value+1e6 for value in y], max_delay=5)
        self.assertEqual(shifted.model_kind, "first")
        self.assertAlmostEqual(shifted.gain, 1.4, delta=1e-4)
        self.assertAlmostEqual(shifted.tau, 0.32, delta=1e-4)
        self.assertAlmostEqual(shifted.offset, 1e6+0.35, delta=1e-3)

    def test_validation_targets_do_not_fit_any_models_coefficients(self):
        t, u, y = self.records["second"]
        original = identify_candidates(t, u, y, max_delay=0)
        cut, altered = int(len(y)*0.7), y[:]
        altered[cut:] = [value+2 for value in altered[cut:]]
        poisoned = identify_candidates(t, u, altered, max_delay=0)
        before = {item["model_kind"]: item for item in original.candidates}
        after = {item["model_kind"]: item for item in poisoned.candidates}
        for kind in before:
            for key in ("gain", "tau", "wn", "zeta", "train_rmse"):
                self.assertEqual(before[kind].get(key), after[kind].get(key), (kind, key))
        self.assertFalse(poisoned.transferable)

    def test_negative_gain_stays_diagnostic_instead_of_becoming_positive_controller(self):
        result = identify_candidates(*physical_record("first", gain=-1.4), max_delay=3)
        self.assertFalse(result.transferable)
        self.assertIsNone(result.gain)
        self.assertEqual(result.recommended_config, {})
        self.assertFalse(result.stats["positive_gain"])

    def test_missing_excitation_and_irregular_or_short_data_have_actionable_errors(self):
        t, u, y = self.records["first"]
        with self.assertRaisesRegex(ValueError, "输入 u.*基本不变"):
            identify_candidates(t, [1.0]*len(u), y)
        one_step = [0 if i < 60 else 1 for i in range(len(u))]
        with self.assertRaisesRegex(ValueError, "更充分激励"):
            identify_candidates(t, one_step, y)
        jitter = t[:]
        jitter[40] += 0.002
        with self.assertRaisesRegex(ValueError, "等间隔"):
            identify_candidates(jitter, u, y)
        with self.assertRaisesRegex(ValueError, "60"):
            identify_candidates(t[:40], u[:40], y[:40])

    def test_pre_cancel_and_during_residual_cancel_are_cooperative(self):
        token = threading.Event()
        token.set()
        with self.assertRaises(SimulationCancelled):
            identify_model(*self.records["first"], method="auto", cancel_event=token)
        class CountingCancel:
            def __init__(self):
                self.calls = 0
            def is_set(self):
                self.calls += 1
                return self.calls > 6
        with self.assertRaises(SimulationCancelled):
            identify_candidates(*self.records["second"], cancel_event=CountingCancel())

    def test_finite_work_budget_and_record_limit_are_enforced(self):
        with patch('controllab.core.model_selection.AUTO_BUDGET_SECONDS', -1), self.assertRaisesRegex(ValueError, "预算"):
            identify_candidates(*self.records["first"])
        with patch('controllab.core.model_selection.AUTO_MAX_SAMPLES', 100), self.assertRaisesRegex(ValueError, "截取"):
            identify_candidates(*self.records["first"])

    def test_unsupported_template_does_not_get_automatic_controller(self):
        t, u, y = self.records["first"]
        rng = random.Random(111)
        unrelated = [rng.gauss(0, 1) for _ in y]
        result = identify_candidates(t, u, unrelated, max_delay=3)
        self.assertFalse(result.transferable)
        self.assertEqual(result.recommended_config, {})
        self.assertTrue(result.stats["rejection_reasons"])

    def test_undersampled_and_too_short_dynamic_records_remain_diagnostic(self):
        fast = identify_candidates(*physical_record("first", count=320, tau=0.0001), max_delay=2)
        self.assertFalse(fast.transferable)
        self.assertEqual(fast.recommended_config, {})
        self.assertTrue(any("采样" in reason for reason in fast.stats["rejection_reasons"]))
        slow = identify_candidates(*physical_record("position", count=320, tau=90), max_delay=2)
        self.assertFalse(slow.transferable)
        self.assertTrue(any("记录过短" in reason for reason in slow.stats["rejection_reasons"]))

    def test_noise_on_integrating_models_does_not_force_stable_first_order(self):
        for kind in ("position", "double"):
            with self.subTest(kind=kind):
                result = identify_candidates(*physical_record(kind, count=320, noise=0.01), max_delay=2)
                self.assertEqual(result.model_kind, kind, result.explanation)
                self.assertTrue(result.transferable, result.explanation)
                self.assertFalse(result.stats["stable"])
                self.assertTrue(result.stats["template_admissible"])
                self.assertEqual(result.stats["open_loop_stability"], "integrating")

    def test_single_frequency_or_ramp_is_not_claimed_to_identify_four_templates(self):
        t, _, _ = self.records["first"]
        for inputs in ([math.sin(time*3) for time in t], [1+time for time in t]):
            y, decay = [0.4], math.exp(-0.02/0.32)
            for value in inputs[:-1]:
                y.append(decay*y[-1]+1.4*(1-decay)*value)
            with self.assertRaisesRegex(ValueError, "单一|充分激励"):
                identify_candidates(t, inputs, y)

    def test_complex_data_and_unbounded_units_are_rejected(self):
        t, u, y = self.records["first"]
        with self.assertRaisesRegex(ValueError, "实数"):
            identify_candidates(t, [complex(value, 1) for value in u], y)
        with self.assertRaisesRegex(ValueError, "数量级"):
            identify_candidates(t, [value*1e150 for value in u], y)

    def test_new_sampling_period_and_fractional_relative_delay_replay(self):
        # Reuse the independently identified second-order model at a new Ts.
        # Matrix exponentials propagate the exact continuous state between all
        # delayed input events, independently of the application's advance().
        result = self.results["second"]
        _, inputs, _ = self.records["second"]
        times = [index*0.013 for index in range(len(inputs))]
        ac = np.array([[0.0, 1.0], [-16.0, -2*0.3*4]])
        augmented = np.zeros((3, 3))
        augmented[:2, :2], augmented[:2, 2] = ac, [0.0, 1.4*16]
        state, expected = np.array([0.17, 0.13]), [0.52]
        events = np.asarray(times)+0.04
        for start, end in zip(times, times[1:]):
            cuts = [start]+[float(value) for value in events if start < value < end]+[end]
            for left, right in zip(cuts, cuts[1:]):
                index = max(0, int(np.searchsorted(events, (left+right)/2, side="right"))-1)
                transition = expm(augmented*(right-left))
                state = transition[:2, :2]@state+transition[:2, 2]*inputs[index]
            expected.append(float(state[0]+0.35))
        np.testing.assert_allclose(replay_model(times, inputs, result), expected, atol=1e-7, rtol=1e-7)

    def test_partial_search_budget_cannot_enable_automatic_adoption(self):
        import controllab.core.model_selection as model_selection
        original = model_selection._fit_delay
        calls = []
        def limited(*args, **kwargs):
            calls.append(1)
            if len(calls) > 2:
                raise model_selection._BudgetExceeded()
            return original(*args, **kwargs)
        with patch('controllab.core.model_selection._fit_delay', side_effect=limited):
            result = identify_candidates(*self.records["first"], max_delay=2)
        self.assertTrue(result.stats["budget_exhausted"])
        self.assertFalse(result.transferable)
        self.assertEqual(result.recommended_config, {})
        self.assertEqual(len(result.candidates), 4)
        json.dumps(asdict(result), allow_nan=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
