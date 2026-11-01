import copy
from dataclasses import asdict
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from scipy.linalg import expm

from controllab.core.model_identification import identify_model
from controllab.core.model_validation import validate_independent


def physical_record(kind, n=200, dt=.02, gain=1.4, tau=.32, wn=4., zeta=.3, rate=.1):
    t = np.arange(n)*dt
    u = np.where(np.arange(n)//17 % 2, .8, -.2)+.1*np.sin(.4*np.arange(n))
    if kind == "first":
        a, b, state = np.array([[-1/tau]]), np.array([gain/tau]), np.array([.2])
    elif kind == "second":
        a, b, state = np.array([[0, 1], [-wn*wn, -2*zeta*wn]]), np.array([0, gain*wn*wn]), np.array([.2, rate])
    elif kind == "position":
        a, b, state = np.array([[0, 1], [0, -1/tau]]), np.array([0, gain/tau]), np.array([.2, rate])
    else:
        a, b, state = np.array([[0, 1], [0, 0]]), np.array([0, gain]), np.array([.2, rate])
    dim = len(b)
    matrix = np.zeros((dim+1, dim+1))
    matrix[:dim, :dim], matrix[:dim, dim] = a, b
    transition = expm(matrix*dt)
    output = []
    for k in range(n):
        output.append(float(state[0]+.35))
        state = transition[:dim, :dim]@state+transition[:dim, dim]*u[max(0, k-2)]
    result = SimpleNamespace(model_kind=kind, gain=gain, tau=tau, wn=wn, zeta=zeta, delay=2*dt,
        offset=.35, initial_output=99., initial_rate=55., fit_y=[99.], stats={"method": "auto"})
    return result, t, u, np.asarray(output)


class IndependentValidationTests(unittest.TestCase):
    def test_four_fixed_models_match_independent_matrix_exponential_without_refitting(self):
        for kind in ("first", "second", "position", "double"):
            with self.subTest(model=kind):
                model, t, u, y = physical_record(kind)
                before = copy.deepcopy(vars(model))
                with patch("controllab.core.model_identification.identify_model", side_effect=AssertionError("no fitting")):
                    result = validate_independent(model, t, u, y, initial_rate=.1, open_loop=True)
                np.testing.assert_allclose(result["predicted"], y, atol=1e-12)
                self.assertLess(result["rmse"], 1e-12)
                self.assertFalse(result["parameters_refitted"])
                self.assertTrue(result["first_sample_excluded"])
                self.assertFalse(result["correlation_resolvable"])
                np.testing.assert_array_equal(result["autocorrelation"], 0.)
                self.assertEqual(vars(model), before)

    def test_later_test_measurements_do_not_change_model_replay(self):
        model, t, u, y = physical_record("first")
        one = validate_independent(model, t, u, y)
        disturbed = y.copy()
        disturbed[100:] += .5
        two = validate_independent(model, t, u, disturbed)
        np.testing.assert_array_equal(one["predicted"], two["predicted"])
        self.assertGreater(two["rmse"], .3)
        self.assertAlmostEqual(two["segments"][-1]["rmse"], .5, places=10)

    def test_discrete_arx_uses_fixed_coefficients_and_rejects_other_sample_period(self):
        _, t, u, y = physical_record("first", n=400)
        model = identify_model(t, u, y, method="arx", max_delay=4)
        result = validate_independent(model, t+20, u, y)
        self.assertLess(result["rmse"], 1e-12)
        with self.assertRaisesRegex(ValueError, "采样周期"):
            validate_independent(model, t*2, u, y)

    def test_same_training_record_rejected_as_independent_validation(self):
        model, t, u, y = physical_record("first")
        with self.assertRaisesRegex(ValueError, "完全相同"):
            validate_independent(model, t, u, y, training_record={"t": t, "u": u, "y": y})
        with self.assertRaisesRegex(ValueError, "完全相同"):
            validate_independent(model, t+100, u, y, training_record={"t": t, "u": u, "y": y})

    def test_correlations_have_correct_lag_direction_and_closed_loop_is_not_judged(self):
        model, t, u, y = physical_record("first", n=500)
        rng = np.random.default_rng(42)
        u[:] = rng.normal(size=len(u))
        baseline = validate_independent(model, t, u, y)["predicted"]
        actual = baseline.copy()
        actual[4:] += u[:-4]
        result = validate_independent(model, t, u, actual, lags=12, open_loop=False)
        self.assertEqual(int(np.argmax(result["input_correlation"])), 4)
        self.assertGreater(result["input_correlation"][4], .97)
        self.assertTrue(any("不据此" in note for note in result["notes"]))
        self.assertNotIn("white_noise_pass", result)
        self.assertNotIn("model_correct", result)

    def test_constant_outputs_have_no_spurious_r_squared(self):
        model, t, u, y = physical_record("first")
        result = validate_independent(model, t, np.zeros_like(u), np.full_like(y, .35))
        self.assertIsNone(result["r2"])
        self.assertLess(result["rmse"], 1e-14)
        np.testing.assert_array_equal(result["autocorrelation"], 0.)

    def test_input_data_are_not_changed_and_invalid_records_do_not_replay(self):
        model, t, u, y = physical_record("first")
        original = [a.copy() for a in (t, u, y)]
        validate_independent(model, t, u, y)
        for a, b in zip((t, u, y), original):
            np.testing.assert_array_equal(a, b)
        cases = ((t[:29], u[:29], y[:29]), (t, u[:-1], y), (t[::-1], u, y), (t, u*np.nan, y))
        for record in cases:
            with self.subTest(record=record[0][:2]), self.assertRaises(ValueError):
                validate_independent(model, *record)
        with self.assertRaises(ValueError):
            validate_independent(model, t, u, y, initial_rate=float("inf"))


if __name__ == "__main__":
    unittest.main()
