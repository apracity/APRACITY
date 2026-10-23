import copy
import csv
import io
import math
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from controllab.core.control_core import (Config, PID, PRESETS, Trace, advance, csv_text, export_c,
                          identify_first_order, metrics, read_csv, simulate, trace_from_rows)


class DynamicsTests(unittest.TestCase):
    def test_first_order_analytic_solution(self):
        y, _ = advance("first", 0, 0, 2, 0.5, 1.5, 0.25, 5, 0.3)
        self.assertAlmostEqual(y, 3 * (1 - math.exp(-2)), places=13)

    def test_second_order_against_matrix_exponential(self):
        # 独立数值库作为检验基准，不作为应用运行依赖。
        import numpy as np
        from scipy.linalg import expm
        for zeta in (0.0, 0.35, 1.0, 1.8, 5.0):
            with self.subTest(zeta=zeta):
                wn, gain, dt, u = 7, 1.4, 0.05, 0.6
                augmented = np.array([[0, 1, 0], [-wn**2, -2*zeta*wn, gain*wn**2], [0, 0, 0]])
                expected = expm(augmented * dt) @ np.array([0.2, -0.1, u])
                actual = advance("second", 0.2, -0.1, u, dt, gain, 0.25, wn, zeta)
                np.testing.assert_allclose(actual, expected[:2], rtol=1e-11, atol=1e-12)

    def test_integrating_models_exact(self):
        y, v = advance("double", 2, 3, 4, 0.1, 2, 0.25, 5, 0.3)
        self.assertAlmostEqual(y, 2.34)
        self.assertAlmostEqual(v, 3.8)
        y, v = advance("position", 0, 0, 1, 0.5, 2, 0.25, 5, 0.3)
        self.assertAlmostEqual(v, 2 * (1 - math.exp(-2)))
        self.assertAlmostEqual(y, 1 - 0.5 * (1 - math.exp(-2)))

    def test_sampled_proportional_feedback_matches_recurrence(self):
        c = Config(kp=1.2, ki=0, gain=1.4, tau=0.3, dt=0.01)
        tr = simulate(c)
        a = math.exp(-c.dt / c.tau)
        pole = a - (1 - a) * c.gain * c.kp
        steady = c.gain * c.kp / (1 + c.gain * c.kp)
        for k in (0, 1, 10, 50, 600):
            self.assertAlmostEqual(tr.y[k], steady * (1 - pole**k), places=12)

    def test_fractional_delay_has_no_early_effect(self):
        c = Config(kp=1, ki=0, delay=0.015, dt=0.01)
        tr = simulate(c)
        self.assertEqual(tr.y[1], 0)
        self.assertAlmostEqual(tr.y[2], 1 - math.exp(-0.005 / c.tau), places=12)

    def test_presets_are_bounded_and_key_modes_track(self):
        for name, config in PRESETS.items():
            with self.subTest(name=name):
                tr = simulate(copy.deepcopy(config))
                self.assertTrue(all(abs(u) <= config.limit for u in tr.u))
                self.assertTrue(all(math.isfinite(y) for y in tr.y))
                if name.startswith(("01", "02", "03", "04")):
                    self.assertLess(abs(tr.y[-1] - config.target), 0.015)


class ControllerTests(unittest.TestCase):
    def test_new_modes_do_not_export_a_different_pid_controller(self):
        for method in ("lqr", "mpc"):
            with self.subTest(method=method), self.assertRaisesRegex(ValueError, "PID"):
                export_c(Config(controller=method))

    def test_legacy_parameters_keep_pid_mode(self):
        c = Config.from_dict({"kp":1.6,"ki":5,"dt":0.01})
        self.assertEqual(c.controller,"pid")
        self.assertEqual((c.b, c.c, c.integral_separation), (1.0, 0.0, 0.0))
        self.assertAlmostEqual(simulate(c).y[-1],simulate(Config()).y[-1],places=12)

    def test_derivative_has_no_setpoint_kick(self):
        pid = PID(0, 0, 1, 0.01, 0.02, 100)
        self.assertEqual(pid.step(0, 0), 0)
        self.assertEqual(pid.step(100, 0), 0)
        self.assertAlmostEqual(pid.step(100, 0.03), -1)

    def test_default_2dof_pid_matches_legacy_implementation(self):
        class LegacyPID:
            def __init__(self, kp, ki, kd, dt, tf, limit, antiwindup):
                self.kp, self.ki, self.kd = kp, ki, kd
                self.dt, self.tf, self.limit = dt, tf, limit
                self.antiwindup = antiwindup
                self.integral = self.derivative = self.previous = 0.0
                self.ready = False

            def step(self, reference, measured):
                error = reference - measured
                raw = -(measured - self.previous) / self.dt if self.ready else 0.0
                alpha = self.tf / (self.tf + self.dt)
                self.derivative = alpha * self.derivative + (1 - alpha) * raw
                self.previous, self.ready = measured, True
                delta_i = self.ki * self.dt * error
                candidate = self.integral + delta_i
                proposed = self.kp * error + candidate + self.kd * self.derivative
                blocked = (proposed > self.limit and delta_i > 0) or (proposed < -self.limit and delta_i < 0)
                if not (self.antiwindup and blocked):
                    self.integral = candidate
                raw_output = self.kp * error + self.integral + self.kd * self.derivative
                return max(-self.limit, min(self.limit, raw_output))

        pairs = [(0, 0), (1, 0), (1, .25), (.8, .9), (2, 1.1), (-.5, 1.3), (0, .05), (1, 2.9)]
        for antiwindup in (False, True):
            with self.subTest(antiwindup=antiwindup):
                pid = PID(1.6, 5, .3, .01, .02, 3, antiwindup)
                legacy = LegacyPID(1.6, 5, .3, .01, .02, 3, antiwindup)
                self.assertEqual((pid.b, pid.c, pid.integral_separation), (1.0, 0.0, 0.0))
                for reference, measured in pairs:
                    self.assertEqual(pid.step(reference, measured), legacy.step(reference, measured))
                    self.assertEqual(pid.integral, legacy.integral)
                    self.assertEqual(pid.derivative, legacy.derivative)
                    self.assertEqual(pid.previous, legacy.previous)

    def test_b_weight_reduces_overshoot_and_leaves_disturbance_path(self):
        base = Config(kp=1.6, ki=5, kd=.2, limit=20, duration=8, disturbance=-.4, disturb_at=3)
        full = simulate(replace(base, b=1.0))
        reduced = simulate(replace(base, b=.5))
        overshoot_full = metrics(full, base.limit)["overshoot"]
        overshoot_reduced = metrics(reduced, base.limit)["overshoot"]
        self.assertGreater(overshoot_full, 1.0)
        self.assertLess(overshoot_reduced, overshoot_full)

        # 对象与仿真均为线性且未触发限幅时，d→y 的响应与 b 无关。
        paths = {}
        for b in (1.0, .5):
            config = replace(base, b=b)
            without = simulate(replace(config, disturbance=0))
            with_disturbance = simulate(config)
            self.assertLess(max(map(abs, with_disturbance.u)), config.limit)
            paths[b] = [with_y - without_y for with_y, without_y in zip(with_disturbance.y, without.y)]
        self.assertLess(max(abs(full_y - half_y) for full_y, half_y in zip(paths[1.0], paths[.5])), 1e-12)

    def test_derivative_setpoint_weight_adds_kick_only_when_requested(self):
        quiet = PID(0, 0, 1, .01, .02, 1e6, True, 1.0, 0.0, 0.0)
        self.assertEqual(quiet.step(10, 0), 0)
        self.assertEqual(quiet.step(10, 0), 0)
        self.assertEqual(quiet.derivative, 0)

        kicking = PID(0, 0, 1, .01, .02, 1e6, True, 1.0, 1.0, 0.0)
        self.assertGreater(kicking.step(10, 0), 300)
        self.assertGreater(kicking.derivative, 300)
        primed = PID(0, 0, 1, .01, .02, 1e6, True, 1.0, 1.0, 0.0)
        self.assertEqual(primed.step(0, 0), 0)
        self.assertGreater(primed.step(10, 0), 300)

    def test_integral_separation_freezes_without_clearing_then_resumes(self):
        pid = PID(0, 1, 0, .1, 0, 100, True, 1.0, 0.0, .5)
        for _ in range(5):
            pid.step(.2, 0)
        seeded = pid.integral
        self.assertGreater(seeded, 0)
        for _ in range(10):
            self.assertEqual(pid.step(10, 0), seeded)
        self.assertEqual(pid.integral, seeded)
        pid.step(.2, 0)
        self.assertGreater(pid.integral, seeded)

        # 积分分离与抗饱和同时生效：大误差不累积，回到阈值内也只能积到限幅。
        limited = PID(0, 1, 0, .1, 0, .05, True, 1.0, 0.0, 5.0)
        for _ in range(10):
            limited.step(10, 0)
        self.assertEqual(limited.integral, 0)
        for _ in range(20):
            limited.step(.1, 0)
        self.assertGreater(limited.integral, 0)
        self.assertLessEqual(limited.integral, .05 + 1e-12)

    def test_cascade_outer_uses_2dof_parameters(self):
        base = Config(model="position", cascade=True, kp=3, ki=.5, kd=.1, duration=4, limit=5)
        changed = simulate(replace(base, b=.5, c=.5, integral_separation=.1))
        self.assertNotEqual(changed.y, simulate(base).y)

    def test_config_validates_2dof_bounds(self):
        Config(b=0, c=0, integral_separation=0).validate()
        Config(b=1, c=1, integral_separation=1e6).validate()
        for data in ({"b": -1e-9}, {"b": 1.0000001}, {"c": -1e-9}, {"c": 1.0000001},
                     {"integral_separation": -1e-9}, {"integral_separation": 1e6 + .001}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                Config.from_dict(data)

    def test_antiwindup_freezes_then_releases(self):
        pid = PID(0, 1, 0, 0.1, 0, 1)
        for _ in range(100):
            pid.step(10, 0)
        self.assertLessEqual(pid.integral, 1)
        self.assertLess(pid.step(-1, 0), 1)
        unprotected = PID(0, 1, 0, 0.1, 0, 1, False)
        for _ in range(100):
            unprotected.step(10, 0)
        self.assertGreater(unprotected.integral, 90)
        self.assertEqual(unprotected.step(-1, 0), 1)

    def test_config_rejects_invalid_values_and_structures(self):
        for data in ({"kp": float("nan")}, {"dt": 0}, {"gain": -1}, {"duration": 120, "dt": 0.0001},
                     {"cascade": True, "model": "first"}, {"kp": True}, {"unknown": 1},
                     {"antiwindup": "yes"}, {"frequency": 60, "signal": "sine"}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                Config.from_dict(data)

    def test_c_export_contains_fixed_sample_and_cascade(self):
        h, c = export_c(Config(model="position", cascade=True, dt=0.02,
                               b=0.4, c=0.3, integral_separation=0.5))
        self.assertIn("Control_Update", h)
        self.assertIn("0.02f", c)
        self.assertIn("&state->inner, u, measured_rate", c)
        self.assertIn("isfinite", c)
        self.assertIn("b * r - y", c)
        self.assertIn("y - c * r", c)
        self.assertIn("sep > 0.0f && (e > sep || e < -sep)", c)
        self.assertIn("0.4f, 0.3f, 0.5f", c)
        self.assertIn("1.0f, 0.0f, 0.0f", c)


class DataTests(unittest.TestCase):
    def test_csv_roundtrip_and_ms_mapping(self):
        tr = simulate(Config())
        rows = list(csv.DictReader(io.StringIO(csv_text(tr))))
        for row in rows:
            row["time_ms"] = str(float(row["time_s"]) * 1000)
        loaded = trace_from_rows(rows, "time_ms", "reference", "output", "control", True)
        self.assertAlmostEqual(loaded.t[-1], 6)
        self.assertAlmostEqual(loaded.y[-1], tr.y[-1], places=8)

    def test_csv_bad_values_and_repeated_times_report_line(self):
        rows = [{"t": str(i), "r": "1", "y": "0"} for i in range(5)]
        for value in ("NaN", "bad", ""):
            bad = copy.deepcopy(rows)
            bad[2]["y"] = value
            with self.assertRaisesRegex(ValueError, "第 4 行"):
                trace_from_rows(bad, "t", "r", "y")
        rows[2]["t"] = "1"
        with self.assertRaisesRegex(ValueError, "严格递增"):
            trace_from_rows(rows, "t", "r", "y")

    def test_csv_encoding_and_delimiter(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "记录.csv"
            path.write_bytes(("时间;目标;输出\n" + "\n".join(f"{i};1;{i/10}" for i in range(6))).encode("gb18030"))
            headers, rows = read_csv(path)
            self.assertEqual(headers, ["时间", "目标", "输出"])
            self.assertEqual(len(rows), 6)

    def test_positive_and_negative_step_metrics(self):
        for sign in (1, -1):
            t = [i * 0.001 for i in range(6001)]
            y = [sign * (1 - math.exp(-v)) for v in t]
            tr = Trace(t, [sign] * len(t), y, [0] * len(t), y, [0] * len(t))
            m = metrics(tr)
            self.assertEqual(m["overshoot"], 0)
            self.assertAlmostEqual(m["rise"], math.log(9), places=5)
            self.assertAlmostEqual(m["settling"], -math.log(0.02), delta=0.001)

    def test_multistep_does_not_report_step_metrics(self):
        m = metrics(simulate(Config(signal="sine")))
        self.assertIsNone(m["overshoot"])
        self.assertGreater(m["rmse"], 0)

    def test_nonsettling_response_has_no_settling_time(self):
        tr = Trace([0, 1, 2, 3, 4], [1]*5, [0, 0.5, 0.9, 1, 0.8], [0]*5, [0]*5, [0]*5)
        self.assertIsNone(metrics(tr)["settling"])

    def test_fopdt_identification_against_known_response(self):
        t = [i * 0.01 for i in range(701)]
        u = [0 if v < 1 else 2 for v in t]
        y = [0 if v <= 1.12 else 2.8 * (1 - math.exp(-(v - 1.12) / 0.45)) for v in t]
        tr = Trace(t, [2.8]*len(t), y, u, y, [0]*len(t))
        result = identify_first_order(tr)
        self.assertAlmostEqual(result["gain"], 1.4, places=4)
        self.assertAlmostEqual(result["tau"], 0.45, delta=0.001)
        self.assertAlmostEqual(result["delay"], 0.12, delta=0.001)

    def test_identification_rejects_feedback_like_input(self):
        with self.assertRaisesRegex(ValueError, "恰好一个"):
            identify_first_order(simulate(Config()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
