import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from scipy.optimize import minimize

from controllab.core.advanced_control import LQRController, MPCController, make_controller, state_matrices
from controllab.core.control_core import advance


def settings(**changes):
    data = dict(controller="lqr", model="first", gain=1.4, tau=0.25, wn=5.0, zeta=0.35,
                dt=0.02, limit=3.0, qy=10.0, qv=1.0, effort=0.3, horizon=20, smoothness=0.1)
    data.update(changes)
    return SimpleNamespace(**data)


def rollout_cost(controller, x, target, feedforward, plan, previous):
    cost, state = 0.0, np.array(x, dtype=float)
    for i, u in enumerate(plan):
        state = controller.a @ state + controller.b[:, 0] * u
        error = state - target
        weight = controller.p if i == len(plan)-1 else controller.q
        cost += float(error @ weight @ error) + controller.effort * (u-feedforward)**2
        cost += controller.smoothness * (u-previous)**2
        previous = u
    return cost


class StateModelTests(unittest.TestCase):
    def test_discrete_model_matches_independent_analytic_plant(self):
        for model in ("first", "second", "position", "double"):
            for dt in (0.001, 0.02, 0.15):
                with self.subTest(model=model, dt=dt):
                    c = settings(model=model, dt=dt)
                    a, b = state_matrices(c)
                    y, v = advance(model, 0.4, -0.3, 0.8, dt, c.gain, c.tau, c.wn, c.zeta)
                    x = [0.4] if model == "first" else [0.4, -0.3]
                    expected = [y] if model == "first" else [y, v]
                    np.testing.assert_allclose(a @ x + b[:, 0] * 0.8, expected, atol=1e-12, rtol=1e-12)

    def test_scalar_lqr_matches_quadratic_riccati_solution(self):
        controller = LQRController(settings())
        a, b = controller.a.item(), controller.b.item()
        q, r = controller.qy, controller.effort
        middle = r*(1-a*a)-q*b*b
        p = (-middle + math.sqrt(middle*middle + 4*b*b*q*r))/(2*b*b)
        expected_gain = b*p*a/(r+b*b*p)
        self.assertAlmostEqual(controller.k.item(), expected_gain, places=12)

    def test_riccati_residual_and_design_stability(self):
        for model in ("first", "second", "position", "double"):
            with self.subTest(model=model):
                ctrl = LQRController(settings(model=model))
                a, b, p = ctrl.a, ctrl.b, ctrl.p
                residual = a.T @ p @ a - p - (a.T @ p @ b) @ np.linalg.solve(ctrl.effort + b.T @ p @ b, b.T @ p @ a) + ctrl.q
                self.assertLess(np.max(np.abs(residual)), 1e-9)
                self.assertLess(np.max(np.abs(np.linalg.eigvals(a-b @ ctrl.k))), 1)


class LQRTests(unittest.TestCase):
    def test_stable_tracking_across_models(self):
        for model in ("first", "second", "position", "double"):
            with self.subTest(model=model):
                ctrl = LQRController(settings(model=model))
                x = np.zeros(ctrl.n)
                for _ in range(600):
                    u = ctrl.step(1.0, x[0], x[1] if ctrl.n > 1 else 0)
                    self.assertLessEqual(abs(u), ctrl.limit)
                    x = ctrl.a @ x + ctrl.b[:, 0] * u
                self.assertLess(abs(x[0]-1), 0.001)

    def test_weights_have_expected_aggressiveness(self):
        low = LQRController(settings(qy=1, limit=100)).step(1, 0)
        high = LQRController(settings(qy=100, limit=100)).step(1, 0)
        costly = LQRController(settings(qy=100, effort=10, limit=100)).step(1, 0)
        self.assertGreater(high, low)
        self.assertLess(costly, high)

    def test_saturation_and_bad_feedback(self):
        ctrl = LQRController(settings(limit=0.25))
        self.assertEqual(ctrl.step(100, -10), 0.25)
        self.assertEqual(ctrl.step(-100, 10), -0.25)
        with self.assertRaisesRegex(ValueError, "有限"):
            ctrl.step(1, float("nan"))


class MPCTests(unittest.TestCase):
    def test_unconstrained_terminal_cost_matches_lqr_first_move(self):
        for model in ("first", "second", "position", "double"):
            with self.subTest(model=model):
                c = settings(model=model, limit=1000, smoothness=0)
                lqr, mpc = LQRController(c), MPCController(c)
                self.assertAlmostEqual(mpc.step(1.0, 0.3, -0.2), lqr.step(1.0, 0.3, -0.2), places=9)

    def test_constrained_plan_matches_direct_rollout_optimizer(self):
        c = settings(model="position", dt=0.1, limit=0.7, qy=20, qv=0.3, effort=0.1, horizon=7, smoothness=0.8)
        ctrl = MPCController(c)
        x, target, ff = ctrl._values(1, 0.3, 0.5)
        previous = 0.15
        ctrl.previous = previous
        ctrl.step(1, *x)
        result = minimize(lambda plan: rollout_cost(ctrl, x, target, ff, plan, previous), np.zeros(c.horizon),
                          method="SLSQP", bounds=[(-c.limit, c.limit)]*c.horizon,
                          options={"ftol":1e-12,"maxiter":1000})
        self.assertTrue(result.success, result.message)
        np.testing.assert_allclose(ctrl.plan, result.x, atol=3e-6, rtol=2e-5)
        self.assertTrue(np.any(np.isclose(ctrl.plan, c.limit)))
        self.assertLessEqual(np.max(np.abs(ctrl.plan)), c.limit)

    def test_smoothness_weight_reduces_first_control_jump(self):
        responsive = MPCController(settings(controller="mpc", smoothness=0, limit=100)).step(1, 0)
        smooth = MPCController(settings(controller="mpc", smoothness=50, limit=100)).step(1, 0)
        self.assertLess(abs(smooth), abs(responsive))

    def test_receding_horizon_tracking_and_constraints(self):
        for model in ("first", "position", "double"):
            with self.subTest(model=model):
                ctrl = MPCController(settings(model=model, controller="mpc", limit=1.5))
                x = np.zeros(ctrl.n)
                for _ in range(450):
                    u = ctrl.step(0.7, x[0], x[1] if ctrl.n > 1 else 0)
                    self.assertLessEqual(abs(u), ctrl.limit)
                    x = ctrl.a @ x + ctrl.b[:, 0] * u
                self.assertLess(abs(x[0]-0.7), 0.003)
                self.assertEqual(len(ctrl.last_prediction["output"]), ctrl.horizon)

    def test_solver_failure_is_reported(self):
        ctrl = MPCController(settings(limit=0.1))
        failed = SimpleNamespace(success=False, x=np.zeros(ctrl.horizon), message="forced failure")
        with patch('controllab.core.advanced_control.minimize', return_value=failed), self.assertRaisesRegex(ValueError,"未收敛"):
            ctrl.step(1, 0)


class ValidationTests(unittest.TestCase):
    def test_invalid_parameter_partitions(self):
        for changes in ({"qy":0}, {"qv":-1}, {"effort":0}, {"gain":float("inf")}, {"model":"other"},
                        {"horizon":True}, {"horizon":2.5}, {"horizon":61}, {"smoothness":-1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                MPCController(settings(**changes))

    def test_factory_accepts_only_supported_algorithms(self):
        self.assertIsInstance(make_controller(settings(controller="lqr")), LQRController)
        self.assertIsInstance(make_controller(settings(controller="mpc")), MPCController)
        with self.assertRaisesRegex(ValueError,"请选择"):
            make_controller(settings(controller="unknown"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
