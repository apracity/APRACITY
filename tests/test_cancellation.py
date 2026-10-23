import copy
import math
import threading
import unittest
from dataclasses import asdict
from unittest.mock import patch

import controllab.core.control_core as control_core
from controllab.core.control_core import Config, PID, SimulationCancelled, simulate


class CancelOnCheck:
    """在确定次数的采样边界请求取消，无线程计时或 sleep 依赖。"""

    def __init__(self, stop_on):
        self.stop_on = stop_on
        self.checks = 0

    def is_set(self):
        self.checks += 1
        return self.checks >= self.stop_on


class SimulationCancellationTests(unittest.TestCase):
    def test_pre_cancelled_simulation_never_updates_controller_or_plant(self):
        event = threading.Event()
        event.set()
        for controller in ("pid", "lqr", "mpc"):
            config = Config(controller=controller, dt=.02, duration=.4, horizon=8)
            with self.subTest(controller=controller), patch('controllab.core.control_core.advance') as advance:
                with patch.object(PID, "step") as pid_step:
                    with self.assertRaises(SimulationCancelled):
                        simulate(config, cancel_event=event)
                advance.assert_not_called()
                pid_step.assert_not_called()

    def test_custom_event_is_observed_at_each_sample_and_bounds_extra_work(self):
        event = CancelOnCheck(7)
        real_step = PID.step
        with patch.object(PID, "step", autospec=True, side_effect=real_step) as step:
            with patch('controllab.core.control_core.advance', wraps=control_core.advance) as advance:
                with self.assertRaises(SimulationCancelled):
                    simulate(Config(duration=10), cancel_event=event)
        self.assertEqual(event.checks, 7)
        self.assertEqual(step.call_count, 6)
        self.assertEqual(advance.call_count, 6)

    def test_mid_loop_real_event_stops_at_the_next_sample_boundary(self):
        event = threading.Event()
        original_advance = control_core.advance
        calls = []
        def update_then_cancel(*args):
            result = original_advance(*args)
            calls.append(result)
            if len(calls) == 3:
                event.set()
            return result
        with patch('controllab.core.control_core.advance', side_effect=update_then_cancel):
            with self.assertRaises(SimulationCancelled):
                simulate(Config(duration=10), cancel_event=event)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(math.isfinite(value) for pair in calls for value in pair))

    def test_cancelled_call_never_returns_a_partial_trace(self):
        results = {"previous": "retained"}
        event = CancelOnCheck(10)
        with self.assertRaises(SimulationCancelled):
            results["new_trace"] = simulate(Config(), cancel_event=event)
        self.assertEqual(results, {"previous": "retained"})

    def test_cancellation_at_final_sample_does_not_publish_truncated_result(self):
        config = Config(dt=.01, duration=.2)
        sample_count = math.floor(config.duration/config.dt+1e-9)+1
        event = CancelOnCheck(sample_count)
        real_step = PID.step
        with patch.object(PID, "step", autospec=True, side_effect=real_step) as step:
            with self.assertRaises(SimulationCancelled):
                simulate(config, cancel_event=event)
        self.assertEqual(step.call_count, sample_count-1)
        self.assertEqual(event.checks, sample_count)

    def test_unset_event_preserves_numerical_identity_for_every_control_mode(self):
        cases = [
            Config(model="second", kp=1.8, ki=2.5, kd=.55, noise=.01, delay=.015,
                   disturbance=-.2, disturb_at=.3, dt=.02, duration=.6),
            Config(model="position", cascade=True, kp=3, ki=0, inner_kp=2, inner_ki=8,
                   dt=.02, duration=.6),
            Config(controller="lqr", model="position", qy=15, qv=1, effort=.4,
                   noise=.01, delay=.015, dt=.02, duration=.6),
            Config(controller="mpc", model="first", qv=0, limit=1.4, horizon=8,
                   noise=.01, disturbance=-.1, disturb_at=.2, dt=.02, duration=.4),
        ]
        for config in cases:
            with self.subTest(controller=config.controller, cascade=config.cascade):
                expected = simulate(copy.deepcopy(config))
                actual = simulate(copy.deepcopy(config), cancel_event=threading.Event())
                self.assertEqual(asdict(actual), asdict(expected))

    def test_invalid_config_is_rejected_before_consulting_cancel_event(self):
        for config in (Config(dt=0), Config(controller="unknown"), Config(controller="mpc", horizon=1)):
            event = CancelOnCheck(1)
            with self.subTest(config=config), self.assertRaises(ValueError):
                simulate(config, cancel_event=event)
            self.assertEqual(event.checks, 0)

    def test_cancelled_simulation_does_not_mutate_input_configuration(self):
        config = Config(controller="mpc", model="first", horizon=8, dt=.02, duration=.4)
        original = asdict(config)
        with self.assertRaises(SimulationCancelled):
            simulate(config, cancel_event=CancelOnCheck(5))
        self.assertEqual(asdict(config), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
