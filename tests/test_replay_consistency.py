"""Cross the actual simulator/replay boundary; observe feedback without hardware."""
import copy
import json
import unittest
from dataclasses import asdict, replace
from unittest.mock import patch

import numpy as np

from controllab.core.control_core import Config, simulate
from controllab.core.observer import StateObserver
from controllab.core.response_review import compare_recording


def replay(trace, config, offset=0., source=None):
    return compare_recording(trace.t, [r+offset for r in trace.r], [y+offset for y in trace.y],
                             trace.u, config, offset=offset, initial_rate=0., source=source)


class ReplayConsistencyTests(unittest.TestCase):
    def assert_simulator_parity(self, config, offset=0.):
        main = simulate(config)
        result = replay(main, config, offset=offset)
        np.testing.assert_allclose(result.model_y, np.asarray(main.y)+offset, atol=2e-10, rtol=0.)
        np.testing.assert_allclose(result.model_u, main.u, atol=2e-9, rtol=0.)
        self.assertLess(result.stats['output_rmse'], 2e-10)
        self.assertLess(result.stats['control_rmse'], 2e-9)
        return main, result

    def test_default_controllers_keep_existing_main_simulation_behavior(self):
        for model in ('first', 'second', 'position', 'double'):
            for delay in (0., .013):
                c = Config(model=model, dt=.02, duration=.6, delay=delay, target=.4,
                           kp=1.2, ki=.4, kd=.1)
                with self.subTest(model=model, delay=delay):
                    self.assert_simulator_parity(c)

    def test_pid_setpoint_weights_and_integral_separation_follow_main_path(self):
        variants = ((0., 0., 0.), (.4, .7, .15), (1., 1., .1))
        for model in ('first', 'second', 'position', 'double'):
            for delay in (0., .013):
                for b, d_weight, separation in variants:
                    c = Config(model=model, dt=.02, duration=.6, delay=delay, target=.6,
                               signal='square', frequency=2., kp=1.2, ki=.7, kd=.08,
                               b=b, c=d_weight, integral_separation=separation)
                    with self.subTest(model=model, delay=delay, b=b, c=d_weight, epsilon=separation):
                        self.assert_simulator_parity(c)

    def test_integral_separation_freezes_large_error_and_allows_exact_threshold(self):
        c = Config(kp=0., ki=2., kd=0., dt=.02, duration=.2, target=.2,
                   integral_separation=.1, limit=100.)
        frozen, review = self.assert_simulator_parity(c)
        self.assertTrue(all(value == 0. for value in frozen.u))
        self.assertTrue(all(value == 0. for value in review.model_u))
        boundary, _ = self.assert_simulator_parity(replace(c, integral_separation=.2))
        self.assertAlmostEqual(boundary.u[0], 2.*.02*.2)

    def test_cascade_only_outer_loop_uses_reference_weights_and_separation(self):
        c = Config(model='position', cascade=True, kp=1., ki=.5, kd=.1,
                   inner_kp=1.2, inner_ki=3., b=0., c=.4, integral_separation=.1,
                   dt=.02, tf=.02, duration=.8, target=.7, signal='square', frequency=2., delay=.013)
        main, result = self.assert_simulator_parity(c)
        # Outer integral is frozen. Its first weighted derivative yields a .7
        # velocity request; the inner PI remains b=1,c=0,epsilon=0.
        expected_outer = c.kd*c.c*c.target/(c.tf+c.dt)
        expected_inner = (c.inner_kp+c.inner_ki*c.dt)*expected_outer
        self.assertAlmostEqual(main.u[0], expected_inner)
        self.assertAlmostEqual(result.model_u[0], expected_inner)

    def test_lqr_mpc_observer_paths_match_simulation_across_models_and_delays(self):
        for controller in ('lqr', 'mpc'):
            for model in ('first', 'second', 'position', 'double'):
                for observer in ('luenberger', 'kalman'):
                    for delay in (0., .013):
                        c = Config(controller=controller, model=model, observer=observer,
                                   dt=.02, duration=.4, horizon=5, delay=delay, target=.3,
                                   signal='sine', frequency=1., limit=2., smoothness=.2,
                                   observer_pole_factor=2.5, observer_q=.003, observer_r=.02)
                        with self.subTest(controller=controller, model=model, observer=observer, delay=delay):
                            _, result = self.assert_simulator_parity(c)
                            self.assertTrue(result.stats['observer_enabled'])
                            self.assertEqual(result.stats['observer_mode'], observer)
                            self.assertEqual(result.stats['observer_initial_rate'], 0.)
                            self.assertEqual(result.stats['observer_feedback_timing'], 'previous_estimate_after_control_update')
                            self.assertFalse(result.stats['observer_delay_compensation'])

    def test_offset_coordinates_preserve_weighted_pid_and_observer_parity(self):
        for c in (Config(model='second', b=.2, c=.6, integral_separation=.2, kd=.1,
                         dt=.02, duration=.4, delay=.013),
                  Config(controller='lqr', model='position', observer='kalman',
                         dt=.02, duration=.4, delay=.013),
                  Config(controller='mpc', model='second', observer='luenberger',
                         dt=.02, duration=.4, delay=.013, horizon=5)):
            with self.subTest(controller=c.controller, observer=c.observer):
                _, result = self.assert_simulator_parity(c, offset=3.7)
                if result.stats['observer_enabled']:
                    self.assertEqual(result.stats['observer_initial_output'], 0.)

    def test_nonzero_initial_rate_is_never_used_as_hidden_observer_feedback(self):
        c = Config(controller='lqr', model='position', observer='luenberger',
                   dt=.02, duration=.2, delay=.013)
        resets, updates, controller_rates = [], [], []
        class RecordingObserver(StateObserver):
            def reset(self, y0=0., v0=0.):
                resets.append((y0, v0))
                return super().reset(y0, v0)
            def update(self, u, y):
                result = super().update(u, y)
                updates.append((u, y, result[1]))
                return result
        class RecordingController:
            def step(self, reference, measured, rate):
                controller_rates.append(rate)
                return 0.
        t = [k*c.dt for k in range(11)]
        raw_y, raw_u = [2.5]+[7.+k for k in range(10)], [.7]*11
        with patch('controllab.core.observer.StateObserver', RecordingObserver), \
             patch('controllab.core.advanced_control.make_controller', return_value=RecordingController()):
            result = compare_recording(t, [3.]*11, raw_y, raw_u, c, offset=2., initial_rate=1.7)
        self.assertEqual(resets[-1], (.5, 0.))
        self.assertEqual(controller_rates[0], 0.)
        np.testing.assert_allclose(controller_rates[1:], [entry[2] for entry in updates[:-1]], atol=0., rtol=0.)
        np.testing.assert_allclose([entry[0] for entry in updates], result.model_u, atol=0., rtol=0.)
        np.testing.assert_allclose([entry[1] for entry in updates], np.asarray(result.model_y)-2., atol=1e-15, rtol=0.)
        self.assertEqual(result.initial_rate, 1.7)
        self.assertEqual(result.stats['observer_initial_rate'], 0.)
        self.assertNotEqual(result.model_y[1], raw_y[1])
        self.assertIn('不把隐藏模型速度', ' '.join(result.warnings))

    def test_observed_replay_ignores_later_actual_output_and_input(self):
        for controller in ('lqr', 'mpc'):
            for observer in ('luenberger', 'kalman'):
                c = Config(controller=controller, model='position', observer=observer,
                           dt=.02, duration=.4, delay=.013, horizon=5)
                main = simulate(c)
                first = replay(main, c)
                raw_y, raw_u = main.y[:], main.u[:]
                for k in range(1, len(raw_y)):
                    raw_y[k] += .3*np.sin(k)
                    raw_u[k] += .2
                second = compare_recording(main.t, main.r, raw_y, raw_u, c, initial_rate=0.)
                with self.subTest(controller=controller, observer=observer):
                    self.assertEqual(first.model_y, second.model_y)
                    self.assertEqual(first.model_u, second.model_u)
                    self.assertGreater(second.stats['output_rmse'], .1)
                    self.assertGreater(second.stats['control_rmse'], .1)

    def test_observer_mode_is_not_silently_replaced_by_ideal_velocity(self):
        for observer in ('luenberger', 'kalman'):
            c = Config(controller='lqr', model='position', observer=observer,
                       dt=.02, duration=.6, target=1., delay=.013)
            main, active = self.assert_simulator_parity(c)
            ideal = replay(main, replace(c, observer='off'))
            with self.subTest(observer=observer):
                self.assertGreater(max(abs(a-b) for a, b in zip(active.model_u, ideal.model_u)), 1e-4)
                self.assertFalse(ideal.stats['observer_enabled'])

    def test_pid_and_cascade_ignore_observer_setting_like_main_simulator(self):
        for cascade in (False, True):
            c = Config(model='position' if cascade else 'first', cascade=cascade,
                       observer='kalman', b=.4, c=.3, integral_separation=.2,
                       dt=.02, duration=.4, delay=.013)
            with self.subTest(cascade=cascade), patch('controllab.core.observer.StateObserver', side_effect=AssertionError('PID 不构造观测器')):
                _, result = self.assert_simulator_parity(c)
                self.assertFalse(result.stats['observer_enabled'])
                self.assertEqual(result.stats['observer_mode'], 'off')
                self.assertIn('忽略 observer', ' '.join(result.warnings))

    def test_observer_config_and_raw_record_remain_independent_snapshots(self):
        c = Config(controller='lqr', model='second', observer='kalman', dt=.02, duration=.4)
        main = simulate(c)
        source = {'name': '原始采集', 'device_config_confirmed': True, 'tags': ['原始']}
        original_config, original_source = asdict(c), copy.deepcopy(source)
        result = replay(main, c, source=source)
        self.assertEqual(asdict(c), original_config)
        self.assertEqual(source, original_source)
        c.observer_q = .1
        source['tags'].append('被修改')
        main.y[1] = 99.
        self.assertEqual(result.config.observer_q, original_config['observer_q'])
        self.assertEqual(result.source, original_source)
        self.assertNotEqual(result.real_y[1], 99.)
        json.dumps(asdict(result), allow_nan=False)

    def test_observer_configuration_and_update_failure_have_clear_context(self):
        c = Config(controller='lqr', model='second', observer='kalman', dt=.02, duration=.2)
        t, r, y, u = [k*.02 for k in range(11)], [1.]*11, [0.]*11, [0.]*11
        with patch('controllab.core.observer.StateObserver', side_effect=ValueError('gain failure')):
            with self.assertRaisesRegex(ValueError, '速度观测器配置失败.*gain failure'):
                compare_recording(t, r, y, u, c, initial_rate=0.)
        with patch.object(StateObserver, 'update', side_effect=ValueError('innovation failure')):
            with self.assertRaisesRegex(ValueError, '速度观测器在 0 s 更新失败.*innovation failure'):
                compare_recording(t, r, y, u, c, initial_rate=0.)


if __name__ == '__main__':
    unittest.main()
