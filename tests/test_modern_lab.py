"""Numerical reference and time-alignment checks specific to the teaching laboratory."""
import math
import unittest

import numpy as np
from numpy.testing import assert_allclose
from scipy.linalg import expm, solve_discrete_are
from scipy.signal import place_poles

from controllab.core.modern_lab import DT, compare_observers, feedback, modal_structure, pendulum, spring


def reference_model(k=4.0, c=1.0, m=1.0):
    block = np.array([[0, 1, 0], [-k / m, -c / m, 1 / m], [0, 0, 0]])
    exact = expm(block * DT)
    return exact[:2, :2], exact[:2, 2:]


class ModernLabTests(unittest.TestCase):
    def test_cart_underdamped_critical_overdamped_and_sample_hold(self):
        for m, c, k in ((1, 0, 4), (1, 4, 4), (0.5, 4, 2), (2, 1, 8)):
            with self.subTest(m=m, c=c, k=k):
                run = spring(m, c, k, 0.25, -0.5, 2.0, "sine")
                a, b = reference_model(k, c, m)
                x = np.column_stack((run.data["p"], run.data["v"]))
                assert_allclose(x[0], [0.25, -0.5])
                assert_allclose(run.data["u"], 2 * np.sin(np.pi * run.time))
                assert_allclose(x[1:], x[:-1] @ a.T + run.data["u"][:-1, None] * b.T, atol=1e-13)

    def test_observer_uses_current_prior_and_actual_held_input(self):
        a, b = reference_model()
        c = np.array([[1.0, 0.0]])
        poles = np.linalg.eigvals(a)
        desired = abs(poles) ** 4 * np.exp(1j * np.angle(poles))
        ld = place_poles(a.T, c.T, desired).gain_matrix.T
        k = place_poles(a, b, np.exp(np.array([-2.0, -3.0]) * DT)).gain_matrix
        for sigma in (0.0, 0.01):
            data = feedback(limit=0.6, noise=sigma).data
            x = np.column_stack((data["p"], data["v"]))
            prior = np.column_stack((data["ph"], data["vh"]))
            e = x - prior
            n = data["y"] - data["p"]
            assert_allclose(e[0], [-0.15, 0.3])
            assert_allclose(e, np.column_stack((data["ep"], data["ev"])))
            assert_allclose(e[1:], e[:-1] @ (a - ld @ c).T - n[:-1, None] * ld.T, atol=3e-13)
            assert_allclose(data["request"], 0.8 - ((prior - [0.2, 0.0]) @ k.T).ravel(), atol=2e-13)
            assert_allclose(data["u"], np.clip(data["request"], -0.6, 0.6))
            self.assertTrue(np.any(abs(data["request"]) > 0.6))
            assert_allclose(x[1:], x[:-1] @ a.T + data["u"][:-1, None] * b.T, atol=1e-13)
            self.assertEqual(np.any(n != 0), sigma > 0)

    def test_noise_comparisons_and_actual_stiffness(self):
        plain = feedback(offset=False, noise=0.0)
        assert_allclose(plain.data["ev"], 0.0, atol=1e-13)
        slow = feedback(noise=0.01, factor=2)
        fast = feedback(noise=0.01, factor=8)
        assert_allclose(slow.data["y"] - slow.data["p"], fast.data["y"] - fast.data["p"], atol=1e-14)
        steady = slow.time >= 4.0
        self.assertGreater(np.linalg.norm(fast.data["ev"][steady]), np.linalg.norm(slow.data["ev"][steady]))
        mismatch = feedback(stiffness=5.0, offset=False).data
        a, b = reference_model(k=5.0)
        x = np.column_stack((mismatch["p"], mismatch["v"]))
        assert_allclose(x[1:], x[:-1] @ a.T + mismatch["u"][:-1, None] * b.T, atol=1e-13)
        self.assertGreater(abs(mismatch["r"][-1] - mismatch["p"][-1]), 0.01)

    def test_regulation_from_nonzero_position(self):
        data = feedback(r=0.0, p0=0.2, offset=False).data
        assert_allclose([data["p"][0], data["ph"][0]], [0.2, 0.2])
        self.assertLess(data["u"][0], 0.0)
        self.assertLess(abs(data["p"][-1]), 1e-6)

    def test_discrete_lqr_and_feedback_source(self):
        a, b = reference_model()
        for ideal, qy, qv, r in ((True, 25, 1, 1), (False, 100, 4, 0.1)):
            data = feedback(method="lqr", ideal=ideal, qy=qy, qv=qv, effort=r).data
            p = solve_discrete_are(a, b, np.diag([qy, qv]), np.array([[r]]))
            k = np.linalg.solve(r + b.T @ p @ b, b.T @ p @ a)
            self.assertTrue(np.max(abs(np.linalg.eigvals(a - b @ k))) < 1)
            x = np.column_stack((data["p"], data["v"]) if ideal else (data["ph"], data["vh"]))
            assert_allclose(data["request"], 0.8 - ((x - [0.2, 0.0]) @ k.T).ravel(), atol=2e-12)

    def test_pendulum_against_analytic_oscillator_and_conservation(self):
        run = pendulum(60.0, 0.5, 0.0)
        w = math.sqrt(9.81)
        start = math.pi / 3
        d, t = run.data, run.time
        assert_allclose(d["linear"], start * np.cos(w * t) + 0.5 / w * np.sin(w * t), atol=1e-9)
        assert_allclose(d["rate"], -start * w * np.sin(w * t) + 0.5 * np.cos(w * t), atol=2e-9)
        energy = d["omega"] ** 2 / 2 + 9.81 * (1 - np.cos(d["theta"]))
        assert_allclose(energy, energy[0], atol=3e-9, rtol=0)
        assert_allclose(d["error"], d["theta"] - d["linear"])
        for angle in (5, 120):
            run = pendulum(angle)
            self.assertEqual(run.data["theta"][0], run.data["linear"][0])
            self.assertEqual(run.data["omega"][0], run.data["rate"][0])
            maximum = np.max(abs(run.data["error"]))
            self.assertTrue(maximum < 0.001 if angle == 5 else maximum > 1)


class ModernStructureTests(unittest.TestCase):
    def test_actuator_and_sensor_coupling_change_different_ranks(self):
        isolated = modal_structure(input_coupling=0, force=0)
        forced = modal_structure(input_coupling=0, force=2)
        self.assertIn("可控秩 1/2", forced.design)
        self.assertIn("可观秩 2/2", forced.design)
        np.testing.assert_array_equal(isolated.data["x2"], forced.data["x2"])
        hidden = modal_structure(output_coupling=0, force=2)
        self.assertIn("可控秩 2/2", hidden.design)
        self.assertIn("可观秩 1/2", hidden.design)
        np.testing.assert_array_equal(hidden.data["y"], hidden.data["x1"])
        self.assertFalse(np.array_equal(hidden.data["x2"], forced.data["x2"]))

    def test_estimators_compare_identical_noisy_measurements(self):
        first = compare_observers()
        retuned = compare_observers(measurement_var=.03)
        for key in ("p", "v", "u", "y", "pl", "vl"):
            np.testing.assert_array_equal(first.data[key], retuned.data[key])
        self.assertFalse(np.allclose(first.data["vk"], retuned.data["vk"]))
        np.testing.assert_allclose(first.data["ek"], first.data["v"] - first.data["vk"])


class ModernLessonUiTests(unittest.TestCase):
    def test_every_lesson_renders_and_time_controls_share_one_sample(self):
        import tkinter as tk
        from controllab.ui.modern_lab import ModernLab, LESSONS, FIELDS

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        window = ModernLab(root)
        window.withdraw()
        for name in LESSONS:
            window.lesson.set(name)
            window.show_lesson()
            self.assertIn(LESSONS[name][0].splitlines()[0], window.reading.get("1.0", "end"))
        for topic in FIELDS:
            window.model.set(topic)
            window.change_model()
            window.step()
            self.assertTrue(all(figure.run is window.run and figure.index == 1 for figure in window.figures))
            window.seek("200")
            self.assertEqual(window.run.time[window.index], 4.0)
            window.reset()
            self.assertEqual(window.index, 0)


if __name__ == "__main__":
    unittest.main()
