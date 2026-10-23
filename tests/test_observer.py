"""Tests for the discrete state observers and their LQR / MPC integration.

The observer math is pure numerics; one optional App smoke test checks that the
velocity-estimation controls appear only for LQR / MPC.  No hardware is used.
"""

import copy
import math
import random
import unittest
from dataclasses import asdict, replace
from unittest.mock import patch

import numpy as np

from controllab.core.advanced_control import LQRController, make_controller, state_matrices
from controllab.core.control_core import Config, OBSERVERS, Trace, advance, simulate
from controllab.core.observer import StateObserver


MODELS = ("first", "second", "position", "double")


def make_config(model, **changes):
    data = dict(model=model, controller="pid", signal="step", gain=1.0,
                tau=0.3, wn=4.0, zeta=0.5, kp=2.0, ki=0.0, kd=1.0,
                dt=0.01, duration=4.0, target=1.0, limit=5.0)
    data.update(changes)
    return Config(**data)


def run_observer(observer, trace, start=50, use_measured=False):
    """Feed simulated samples; return (errors, estimates) after each update."""
    observer.reset(0.0, 0.0)
    errors, estimates = [], []
    measurement = trace.measured if use_measured else trace.y
    for k in range(start, len(trace.t)):
        y_hat, v_hat = observer.update(trace.u[k], measurement[k])
        if observer.n == 1:
            true_state = np.array([trace.y[k]])
            estimate = np.array([y_hat])
        else:
            true_state = np.array([trace.y[k], trace.rate[k]])
            estimate = np.array([y_hat, v_hat])
        if not np.all(np.isfinite(estimate)):
            raise AssertionError("observer returned a non-finite estimate")
        errors.append(float(np.linalg.norm(estimate - true_state)))
        estimates.append(estimate)
    return np.asarray(errors), np.asarray(estimates)


def first_index_below(values, threshold):
    indices = np.flatnonzero(values <= threshold)
    return int(indices[0]) if len(indices) else None


class ObserverConvergenceTests(unittest.TestCase):
    def test_all_four_models_converge_from_zero(self):
        for model in MODELS:
            with self.subTest(model=model):
                config = make_config(model)
                trace = simulate(config)
                observer = StateObserver(config)
                errors, _ = run_observer(observer, trace)
                # Start with the observer at zero while the plant is already
                # moving, so this is a genuine non-zero initial error.
                self.assertGreater(float(errors[0]), 0.05)
                self.assertLess(float(np.max(errors[-50:])), 1e-4)
                self.assertTrue(all(math.isfinite(value) for value in errors))

    def test_pole_factor_five_converges_faster_than_two(self):
        for model in MODELS:
            with self.subTest(model=model):
                config = make_config(model)
                trace = simulate(config)
                slow = StateObserver(config, pole_factor=2.0)
                fast = StateObserver(config, pole_factor=5.0)
                slow_errors, _ = run_observer(slow, trace)
                fast_errors, _ = run_observer(fast, trace)
                slow_step = first_index_below(slow_errors, 0.01)
                fast_step = first_index_below(fast_errors, 0.01)
                self.assertIsNotNone(slow_step)
                self.assertIsNotNone(fast_step)
                self.assertLess(fast_step, slow_step)
                self.assertLess(np.max(np.abs(fast.info()["poles"])),
                                np.max(np.abs(slow.info()["poles"])))

    def test_kalman_is_smoother_than_high_gain_luenberger(self):
        config = make_config("first", noise=0.02, duration=6.0,
                             kp=2.0, ki=0.0, kd=0.5)
        trace = simulate(config)
        luenberger = StateObserver(config, pole_factor=10.0)
        kalman = StateObserver(config, kind="kalman", pole_factor=3.0,
                               process_var=1e-5, measurement_var=0.02 ** 2)
        luenberger_errors, _ = run_observer(luenberger, trace, start=0, use_measured=True)
        kalman_errors, _ = run_observer(kalman, trace, start=0, use_measured=True)
        tail = slice(len(trace.t) // 2, None)
        # Loose thresholds: both filters see the same noise, Kalman should
        # trade tracking for smoothness better than the intentionally high gain.
        self.assertLess(float(np.var(kalman_errors[tail])),
                        0.70 * float(np.var(luenberger_errors[tail])))
        self.assertLess(float(np.max(np.abs(kalman_errors[tail]))),
                        0.85 * float(np.max(np.abs(luenberger_errors[tail]))))


class ObserverApiTests(unittest.TestCase):
    def test_non_finite_or_non_numeric_inputs_are_rejected(self):
        for kind in ("luenberger", "kalman"):
            with self.subTest(kind=kind):
                observer = StateObserver(make_config("position"), kind=kind)
                bad_inputs = [
                    (float("nan"), 0.0),
                    (0.0, float("inf")),
                    (float("-inf"), 0.0),
                    (None, 0.0),
                    (True, 0.0),
                    ("1.0", 0.0),
                ]
                for u, y in bad_inputs:
                    with self.assertRaises(ValueError):
                        observer.update(u, y)
                with self.assertRaises(ValueError):
                    observer.reset(float("nan"))
                with self.assertRaises(ValueError):
                    observer.reset(0.0, float("inf"))
                y_hat, v_hat = observer.update(0.0, 0.0)
                self.assertTrue(math.isfinite(y_hat))
                self.assertTrue(math.isfinite(v_hat))

    def test_first_order_has_no_fake_velocity_state(self):
        config = make_config("first")
        observer = StateObserver(config)
        y_hat, v_hat = observer.update(0.3, 0.2)
        self.assertTrue(math.isfinite(y_hat))
        self.assertEqual(v_hat, 0.0)
        info = observer.info()
        self.assertEqual(info["state_names"], ["输出"])
        self.assertEqual(len(info["poles"]), 1)
        self.assertEqual(len(info["gain"]), 1)

    def test_input_config_is_not_modified_and_dict_is_accepted(self):
        config = make_config("position")
        snapshot = asdict(config)
        StateObserver(config)
        StateObserver(config, kind="kalman")
        self.assertEqual(asdict(config), snapshot)

        data = asdict(config)
        data_snapshot = copy.deepcopy(data)
        observer = StateObserver(data)
        self.assertEqual(data, data_snapshot)
        self.assertEqual(observer.model, config.model)

    def test_documented_pole_rule_and_controller_based_poles(self):
        config = make_config("position")
        observer = StateObserver(config, pole_factor=3.0)
        info = observer.info()
        self.assertEqual(info["kind"], "luenberger")
        for base, pole in zip(info["base_poles"], info["poles"]):
            radius = abs(base)
            expected = radius ** 3.0 if radius < 1.0 - 1e-9 else 1.0 / 3.0
            self.assertAlmostEqual(abs(pole), expected, places=10)
            self.assertAlmostEqual(np.angle(pole), np.angle(base), places=10)
        a, _ = state_matrices(config)
        c = np.array([[1.0, 0.0]])
        gain = np.asarray(info["gain"], dtype=float).reshape(-1, 1)
        np.testing.assert_allclose(
            np.sort_complex(np.linalg.eigvals(a - gain @ c)),
            np.sort_complex(np.asarray(info["poles"])), atol=1e-9)

        lqr_config = make_config("position", controller="lqr")
        lqr_observer = StateObserver(lqr_config, pole_factor=3.0)
        lqr_info = lqr_observer.info()
        self.assertEqual(lqr_info["base_source"], "controller")
        controller = LQRController(lqr_config)
        expected_base = np.linalg.eigvals(controller.a - controller.b @ controller.k)
        np.testing.assert_allclose(
            np.sort_complex(np.asarray(lqr_info["base_poles"])),
            np.sort_complex(expected_base), atol=1e-9)
        self.assertNotIn("已实机验证", lqr_info["assumptions"])
        self.assertFalse(lqr_info["delay_compensation"])


class ObserverIntegrationTests(unittest.TestCase):
    """LQR / MPC wiring: timing, default-off compatibility and estimation quality."""

    TRACE_FIELDS = ("t", "r", "y", "u", "measured", "rate")

    def assert_trace_equal(self, left, right):
        for field in self.TRACE_FIELDS:
            self.assertEqual(getattr(left, field), getattr(right, field), field)

    def test_off_matches_frozen_legacy_loop_pointwise(self):
        cases = (("lqr", "position"), ("lqr", "second"), ("mpc", "position"), ("mpc", "second"))
        for method, model in cases:
            for delay in (0.0, 0.015):
                with self.subTest(method=method, model=model, delay=delay):
                    config = Config(controller=method, model=model, qy=10, qv=1, effort=0.4,
                                    dt=0.02, duration=3, target=1, limit=5, noise=0.01,
                                    delay=delay)
                    self.assertEqual(config.observer, "off", "default must stay off")
                    current = simulate(config)
                    legacy = legacy_advanced_trace(config)
                    self.assert_trace_equal(current, legacy)
                    self.assertEqual(current.controller_info, legacy.controller_info)
                    self.assertNotIn("速度估计", current.controller_info)
                    # Explicit off must be identical to the default as well.
                    self.assert_trace_equal(current, simulate(replace(config, observer="off")))

    def test_observer_update_consumes_current_u_after_control(self):
        config = Config(controller="lqr", model="position", qy=10, qv=1, effort=0.4,
                        dt=0.02, duration=1.0, observer="luenberger",
                        observer_pole_factor=3.0)
        created = []

        class RecordingStateObserver(StateObserver):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.calls = []
                self.returns = []
                created.append(self)

            def update(self, u, y):
                result = super().update(u, y)
                self.calls.append((u, y))
                self.returns.append(result)
                return result

        with patch('controllab.core.observer.StateObserver', RecordingStateObserver):
            trace = simulate(config)
        self.assertEqual(len(created), 1)
        observer = created[0]
        # update() receives exactly the control just computed and the current
        # measurement; it is not fed a future or not-yet-measured sample.
        self.assertEqual(observer.calls, list(zip(trace.u, trace.measured)))
        controller = LQRController(config)
        self.assertEqual(trace.u[0], controller.step(trace.r[0], trace.measured[0], 0.0))
        # Sample 1 uses the velocity returned by sample 0's update: a one-sample
        # estimate delay, never a measurement from the future.
        self.assertEqual(trace.u[1],
                         controller.step(trace.r[1], trace.measured[1], observer.returns[0][1]))

    def test_pid_and_cascade_ignore_observer_with_explicit_hint(self):
        for config in (Config(controller="pid", observer="luenberger"),
                       Config(controller="pid", model="position", cascade=True,
                              observer="kalman")):
            with self.subTest(controller=config.controller, cascade=config.cascade):
                enabled = simulate(config)
                off = simulate(replace(config, observer="off"))
                self.assert_trace_equal(enabled, off)
                self.assertIn("仅用于 LQR / MPC", enabled.controller_info)
                self.assertEqual(off.controller_info, "")

    def test_position_lqr_luenberger_stays_stable_and_tracks(self):
        config = Config(controller="lqr", model="position", qy=15, qv=1, effort=0.4,
                        dt=0.02, duration=6, limit=5, observer="luenberger",
                        observer_pole_factor=3.0)
        trace = simulate(config)
        self.assertTrue(all(math.isfinite(value) for value in trace.y + trace.u + trace.rate))
        self.assertLess(abs(trace.y[-1] - config.target), 0.02)
        self.assertLessEqual(max(map(abs, trace.u)), config.limit)
        ideal = simulate(replace(config, observer="off"))
        self.assertGreater(max(abs(a - b) for a, b in zip(trace.u, ideal.u)), 1e-3,
                           "observer should actually influence the controller")
        self.assertIn("Luenberger", trace.controller_info)

    def test_kalman_input_jitter_below_high_gain_luenberger(self):
        base = Config(controller="lqr", model="position", qy=10, qv=1, effort=1.0,
                      limit=10, noise=0.02, dt=0.02, duration=8, target=1)
        luenberger = simulate(replace(base, observer="luenberger", observer_pole_factor=8.0))
        kalman = simulate(replace(base, observer="kalman", observer_q=1e-5,
                                  observer_r=0.02 ** 2))

        def input_jitter(trace):
            values = [u for t, u in zip(trace.t, trace.u) if t >= 1.0]
            differences = [later - earlier for earlier, later in zip(values, values[1:])]
            return math.sqrt(sum(value * value for value in differences) / len(differences))

        kalman_jitter, luenberger_jitter = input_jitter(kalman), input_jitter(luenberger)
        # Loose threshold: Q/R are noise-variance assumptions, not exact tuning.
        self.assertLess(kalman_jitter, 0.85 * luenberger_jitter)
        self.assertLess(abs(kalman.y[-1] - base.target), 0.05)
        self.assertLess(abs(luenberger.y[-1] - base.target), 0.05)

    def test_first_order_observer_does_not_fabricate_velocity(self):
        for kind in ("luenberger", "kalman"):
            with self.subTest(kind=kind):
                config = Config(controller="lqr", model="first", observer=kind)
                trace = simulate(config)
                off = simulate(replace(config, observer="off"))
                self.assertEqual(trace.rate, [0.0] * len(trace.t))
                self.assert_trace_equal(trace, off)
                self.assertIn("没有速度状态", trace.controller_info)

    def test_config_validates_observer_enum_and_bounds(self):
        defaults = Config()
        self.assertEqual((defaults.observer, defaults.observer_pole_factor,
                          defaults.observer_q, defaults.observer_r),
                         ("off", 3.0, 1e-4, 1e-2))
        legacy = Config.from_dict({"kp": 1.6, "ki": 5, "dt": 0.01})
        self.assertEqual(legacy.observer, "off", "old JSON without new fields stays valid")
        for data in ({"observer": "off"}, {"observer": "luenberger"}, {"observer": "kalman"},
                     {"observer_pole_factor": 1.5}, {"observer_pole_factor": 8.0},
                     {"observer_q": 1e-9}, {"observer_q": 1.0},
                     {"observer_r": 1e-9}, {"observer_r": 1e6}):
            with self.subTest(valid=data):
                Config.from_dict(data)
        for data in ({"observer": "LQR"}, {"observer": "理想速度"}, {"observer": 1},
                     {"observer": True}, {"observer_pole_factor": 1.49},
                     {"observer_pole_factor": 8.01}, {"observer_q": 0},
                     {"observer_q": -1e-9}, {"observer_q": 1.0000001},
                     {"observer_r": 0}, {"observer_r": -1}, {"observer_r": 1e6 + 1}):
            with self.subTest(invalid=data), self.assertRaises(ValueError):
                Config.from_dict(data)


def legacy_advanced_trace(config):
    """Frozen copy of the pre-observer LQR/MPC simulation loop.

    Kept in the test as a regression oracle: it uses the ideal velocity and the
    original propagation/delay arithmetic.  Default ``observer="off"`` must
    reproduce it point by point.
    """
    c = config.validate()
    advanced = make_controller(c)
    trace = Trace([], [], [], [], [], [])
    trace.controller_info = advanced.describe()
    rng, y, v, history = random.Random(42), 0.0, 0.0, []
    count = math.floor(c.duration / c.dt + 1e-9)
    for k in range(count + 1):
        t = k * c.dt
        if c.signal == "step":
            r = c.target
        elif c.signal == "square":
            r = c.target if (t * c.frequency) % 1 < 0.5 else -c.target
        else:
            r = c.target * math.sin(2 * math.pi * c.frequency * t)
        measured = y + rng.gauss(0, c.noise) if c.noise else y
        u = advanced.step(r, measured, v)
        for seq, val in zip((trace.t, trace.r, trace.y, trace.u, trace.measured, trace.rate),
                            (t, r, y, u, measured, v)):
            seq.append(val)
        history.append(u)
        if k == count:
            break
        start = t - c.delay
        idx = math.floor(start / c.dt + 1e-9)
        boundary = (idx + 1) * c.dt + c.delay
        first_dt = min(c.dt, max(0.0, boundary - t))
        disturbance = c.disturbance if t >= c.disturb_at - 1e-10 else 0.0
        for source_idx, span in ((idx, first_dt), (idx + 1, c.dt - first_dt)):
            if span > 1e-12:
                applied = (history[source_idx] if source_idx >= 0 else 0.0) + disturbance
                y, v = advance(c.model, y, v, applied, span, c.gain, c.tau, c.wn, c.zeta)
    return trace


class ObserverUiTests(unittest.TestCase):
    """Lightweight Tk smoke test; no screenshot and no hardware."""

    @classmethod
    def setUpClass(cls):
        import tkinter as tk
        from controllab.app import App
        try:
            with patch.object(App, "reveal", lambda application: application.withdraw()):
                cls.app = App()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"Tk unavailable: {exc}") from exc
        cls.app.auto.set(False)
        cls.app.cancel_simulation()
        if cls.app._startup_id:
            cls.app.after_cancel(cls.app._startup_id)
            cls.app._startup_id = None

    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for name in ("pending", "_startup_id"):
            identifier = getattr(app, name, None)
            if identifier:
                try:
                    app.after_cancel(identifier)
                except Exception:
                    pass
                setattr(app, name, None)
        for identifier in ("_sim_poll_id", "_usage_poll_id"):
            value = getattr(app, identifier, None)
            if value:
                try:
                    app.after_cancel(value)
                except Exception:
                    pass
        for panel in (app.tuning_panel, app.review_panel, app.signal_lab, app.identification,
                      app.debug_panel, app.frequency_panel, app.capture_health, app.review_health):
            try:
                panel.shutdown()
            except Exception:
                pass
        app.destroy()

    def test_observer_controls_show_only_for_lqr_mpc(self):
        app = self.app
        app.set_config(Config(controller="lqr"))
        app.update_idletasks()
        self.assertEqual(str(app.observer_panel.winfo_manager()), "pack")
        self.assertEqual(app.variables["observer"].get(), OBSERVERS["off"])
        self.assertEqual(str(app.observer_box.cget("state")), "readonly")
        self.assertEqual(str(app.entries["observer_pole_factor"].cget("state")), "disabled")
        app.variables["observer"].set(OBSERVERS["luenberger"])
        app.update_fields()
        self.assertEqual(str(app.entries["observer_pole_factor"].cget("state")), "normal")
        self.assertEqual(str(app.entries["observer_q"].cget("state")), "disabled")
        app.variables["observer"].set(OBSERVERS["kalman"])
        app.update_fields()
        self.assertEqual(str(app.entries["observer_pole_factor"].cget("state")), "disabled")
        self.assertEqual(str(app.entries["observer_q"].cget("state")), "normal")
        self.assertEqual(str(app.entries["observer_r"].cget("state")), "normal")
        self.assertIn("不弥补未建模动态", app.observer_help.cget("text"))
        # PID / cascade hides the whole panel even if a loaded config has a value.
        app.set_config(Config(controller="pid", observer="kalman"))
        app.update_idletasks()
        self.assertEqual(str(app.observer_panel.winfo_manager()), "")
        self.assertIn("忽略", app.controller_help.cget("text"))
        self.assertEqual(app.get_config().observer, "kalman")

    def test_observer_config_round_trips_through_ui(self):
        app = self.app
        config = Config(controller="mpc", model="position", observer="kalman",
                        observer_pole_factor=4.5, observer_q=2e-5, observer_r=3e-3)
        app.set_config(config)
        loaded = app.get_config()
        self.assertEqual(loaded.observer, "kalman")
        self.assertAlmostEqual(loaded.observer_pole_factor, 4.5)
        self.assertAlmostEqual(loaded.observer_q, 2e-5)
        self.assertAlmostEqual(loaded.observer_r, 3e-3)


if __name__ == "__main__":
    unittest.main()

