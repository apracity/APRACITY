"""Independent continuous-matrix / causal-recursion checks of design tools."""
from dataclasses import asdict
import math
import threading
import unittest

import numpy as np
from scipy.linalg import expm

from controllab.core.classical_design import design_compensator, uncertainty_scan
from controllab.core.control_core import Config, SimulationCancelled, metrics


def continuous_parts(c):
    if c.model == "first":
        return np.array([[-1/c.tau]]), np.array([c.gain/c.tau])
    a = np.array([[0., 1.], [0., 0.]])
    if c.model == "second":
        a[1] = [-c.wn*c.wn, -2*c.zeta*c.wn]
        return a, np.array([0., c.gain*c.wn*c.wn])
    if c.model == "position":
        a[1, 1] = -1/c.tau
        return a, np.array([0., c.gain/c.tau])
    return a, np.array([0., c.gain])


def causal_compensator_response(c, b, a, count):
    """Step a physical ODE with expm, separate input delay and sensor state."""
    plant, input_vector = continuous_parts(c)
    augmented = np.zeros((len(plant)+1, len(plant)+1))
    augmented[:-1, :-1], augmented[:-1, -1] = plant, input_vector
    state = np.zeros(len(plant))
    history, errors, output = [], [], []
    filtered, alpha = 0., c.measurement_tf/(c.measurement_tf+c.dt)
    for k in range(count):
        output.append(state[0])
        filtered = alpha*filtered+(1-alpha)*state[0]
        errors.append(1.-filtered)
        u = sum(value*errors[k-j] for j, value in enumerate(b) if k >= j)
        u -= sum(value*history[k-j] for j, value in enumerate(a[1:], 1) if k >= j)
        history.append(u/a[0])
        start = k*c.dt-c.delay
        source = math.floor(start/c.dt+1e-9)
        split = min(c.dt, max(0., (source+1)*c.dt+c.delay-k*c.dt))
        for index, span in ((source, split), (source+1, c.dt-split)):
            if span > 1e-12:
                matrix = expm(augmented*span)
                state = matrix[:-1, :-1]@state+matrix[:-1, -1]*(history[index] if index >= 0 else 0.)
    return np.array(output)


class ClassicalDesignTests(unittest.TestCase):
    def test_zoh_and_fractional_delay_match_independent_ode_recursion_for_all_plants(self):
        for model in ("first", "second", "position", "double"):
            for delay in (0., .025):
                with self.subTest(model=model, delay=delay):
                    c = Config(model=model, delay=delay, duration=.8, dt=.01, measurement_tf=.035)
                    result = design_compensator(c, gain=.4, mode="p", maximum_gain=2.)
                    expected = causal_compensator_response(c, result["b"], result["a"], len(result["t"]))
                    np.testing.assert_allclose(result["output"], expected, atol=2e-10, rtol=2e-10)

    def test_lead_and_lag_match_independent_bilinear_coefficients_and_causal_step(self):
        c = Config(model="second", delay=.015, duration=.8, measurement_tf=.03)
        for mode, zero, pole in (("lead", 1., 5.), ("lag", 5., 1.)):
            with self.subTest(mode=mode):
                gain = .7
                result = design_compensator(c, gain=gain, zero_hz=zero, pole_hz=pole, mode=mode)
                wz, wp, scale = 2*np.pi*zero, 2*np.pi*pole, 2/c.dt
                b = gain*(wp/wz)*np.array([scale+wz, -scale+wz])/(scale+wp)
                a = np.array([1., (-scale+wp)/(scale+wp)])
                np.testing.assert_allclose(result["b"], b, atol=1e-14)
                np.testing.assert_allclose(result["a"], a, atol=1e-14)
                expected = causal_compensator_response(c, b, a, len(result["t"]))
                np.testing.assert_allclose(result["output"], expected, atol=3e-10, rtol=3e-10)

    def test_known_first_order_root_locus_and_current_gain_pole_are_correct(self):
        c = Config(gain=2., tau=.3)
        result = design_compensator(c, gain=1.3, mode="p", maximum_gain=4.)
        zoh = math.exp(-c.dt/c.tau)
        expected = zoh-result["gains"]*c.gain*(1-zoh)
        self.assertEqual(result["branches"].shape, (len(result["gains"]), 1))
        np.testing.assert_allclose(result["branches"][:, 0], expected, atol=1e-14)
        np.testing.assert_allclose(result["poles"], [zoh-1.3*c.gain*(1-zoh)], atol=1e-14)
        self.assertEqual(result["stable"], bool(abs(result["poles"][0]) < 1-1e-9))

    def test_zero_gain_is_zero_output_and_does_not_change_active_controller(self):
        c = Config(kp=4, ki=6, controller="lqr")
        original = asdict(c)
        result = design_compensator(c, gain=0., mode="p")
        np.testing.assert_array_equal(result["output"], 0.)
        self.assertEqual(asdict(c), original)
        self.assertIn("不替换当前控制器", result["note"])

    def test_frequency_curve_uses_exact_discrete_lowpass_feedback(self):
        c = Config(gain=1.7, tau=.22, measurement_tf=.04)
        gain = .6
        result = design_compensator(c, gain=gain, mode="p")
        f = result["frequency"]
        z = np.exp(2j*np.pi*f*c.dt)
        decay = math.exp(-c.dt/c.tau)
        plant = c.gain*(1-decay)/(z-decay)
        alpha = c.measurement_tf/(c.measurement_tf+c.dt)
        h = (1-alpha)/(1-alpha/z)
        expected = gain*plant*h
        np.testing.assert_allclose(result["magnitude_db"], 20*np.log10(abs(expected)), atol=2e-12)
        np.testing.assert_allclose(result["phase_deg"], np.unwrap(np.angle(expected))*180/np.pi, atol=2e-12)

    def test_invalid_design_is_rejected_without_mutating_config(self):
        c = Config()
        old = asdict(c)
        for kwargs in ({"mode": "unknown"}, {"gain": -1}, {"gain": 21}, {"gain": float("nan")},
                       {"mode": "lead", "zero_hz": 5, "pole_hz": 1},
                       {"mode": "lag", "zero_hz": 1, "pole_hz": 5}, {"pole_hz": 50.}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                design_compensator(c, **kwargs)
        self.assertEqual(asdict(c), old)

    def test_uncertainty_nominal_and_metrics_match_actual_scenario_trace(self):
        c = Config(duration=.8, measurement_tf=.03, measurement_quantum=.01)
        old = asdict(c)
        result = uncertainty_scan(c, percent=20, delay_extra=.02)
        self.assertEqual(result["scenarios"][0]["label"], "名义")
        for scenario in result["scenarios"]:
            self.assertEqual(scenario["config"].measurement_tf, .03)
            self.assertEqual(scenario["config"].measurement_quantum, .01)
            expected = metrics(scenario["trace"], scenario["config"].limit)
            for key, value in expected.items():
                self.assertEqual(scenario["stats"][key], value)
        self.assertEqual(asdict(c), old)
        zero = uncertainty_scan(c, percent=0, delay_extra=0)
        self.assertEqual(len(zero["scenarios"]), 1)

    def test_uncertainty_can_be_cancelled(self):
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(SimulationCancelled):
            uncertainty_scan(Config(), cancel_event=cancelled)

    def test_double_integrator_sweep_does_not_invent_a_time_constant(self):
        result = uncertainty_scan(Config(model="double", kp=4, ki=0, kd=3, duration=.8), percent=20, delay_extra=.02)
        self.assertTrue(all("tau" not in item["label"] for item in result["scenarios"]))
        # Nominal plus K-/K+ crossed with physical delay 0/.02.
        self.assertEqual(len(result["scenarios"]), 5)

    def test_high_order_delay_and_oversized_design_are_rejected_before_roots(self):
        from unittest.mock import patch
        with patch("controllab.core.classical_design.np.roots", side_effect=AssertionError("No huge matrix")):
            for config in (Config(delay=2, dt=.01), Config(dt=.0001, duration=6)):
                with self.subTest(config=config), self.assertRaises(ValueError):
                    design_compensator(config)


if __name__ == "__main__":
    unittest.main()
