"""Rules must distinguish observations from unproved fault mechanisms."""
from dataclasses import asdict
import json
import threading
import unittest

import numpy as np

from controllab.core.control_core import Config, SimulationCancelled
from controllab.core.diagnosis import diagnose_recording


def codes(result):
    return [item.code for item in result.items]


class DiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.c = Config()
        self.t = np.arange(1000)*self.c.dt
        self.r = np.ones(1000)

    def test_normal_tracking_has_no_fault_certificate(self):
        result = diagnose_recording(self.t, self.r, self.r, np.ones(1000), self.c)
        self.assertEqual(result.items, [])
        self.assertTrue(any('不表示' in s for s in result.warnings))
        json.dumps(asdict(result), allow_nan=False)

    def test_sample_period_mismatch_does_not_change_configuration(self):
        result = diagnose_recording(self.t*2, self.r, self.r, np.ones(1000), self.c)
        self.assertIn('timing_mismatch', codes(result))
        self.assertEqual(self.c.dt, .01)
        text = str(asdict(result))
        self.assertIn('遥测发送周期', text)
        self.assertIn('PC', text)

    def test_clock_jitter_is_seen_without_invented_delays(self):
        t = np.r_[0., np.cumsum(np.resize([.009, .011], 999))]
        result = diagnose_recording(t, self.r, self.r, np.ones(1000), self.c)
        self.assertIn('timing_mismatch', codes(result))
        self.assertNotIn('oscillation_frequency_hz', codes(result))

    def test_duplicate_and_backward_time_return_only_repair_advice(self):
        for t in ([0., .01, .01, .02], [0., .02, .01, .03]):
            result = diagnose_recording(t, [1.]*4, [0.]*4, [3.]*4, self.c)
            self.assertEqual(codes(result), ['invalid_timestamps'])
            self.assertFalse(result.stats['timestamps_valid'])

    def test_long_saturation_uses_actual_input_and_limit(self):
        result = diagnose_recording(self.t, self.r, np.zeros(1000), np.full(1000, self.c.limit), self.c)
        self.assertIn('sustained_limit_contact', codes(result))
        self.assertAlmostEqual(result.stats['saturation_fraction'], 1.)
        self.assertAlmostEqual(result.stats['longest_saturation_s'], self.t[-1])
        self.assertIn('可达', str(asdict(result)))

    def test_short_saturation_pulse_is_not_long_saturation(self):
        u = np.ones(1000)
        u[10:12] = self.c.limit
        result = diagnose_recording(self.t, self.r, np.zeros(1000), u, self.c)
        self.assertNotIn('sustained_limit_contact', codes(result))

    def test_over_limit_means_parameter_or_unit_check_not_saturation(self):
        result = diagnose_recording(self.t, self.r, np.zeros(1000), np.full(1000, 100.), self.c)
        self.assertIn('configured_limit_mismatch', codes(result))
        self.assertNotIn('sustained_limit_contact', codes(result))

    def test_nonzero_hold_force_alone_is_not_windup(self):
        result = diagnose_recording(self.t, self.r, self.r, np.ones(1000), self.c)
        self.assertEqual(result.items, [])
        self.assertIsNone(result.stats['opposing_push_fraction'])

    def test_stationary_tracking_oscillation_has_measured_spectral_evidence(self):
        y = self.r+.2*np.sin(2*np.pi*2*self.t)
        result = diagnose_recording(self.t, self.r, y, np.sin(2*np.pi*2*self.t), self.c)
        self.assertIn('persistent_tracking_oscillation', codes(result))
        self.assertAlmostEqual(result.stats['oscillation_frequency_hz'], 2., delta=.1)
        self.assertIn('不能单独证明', str(asdict(result)))
        self.assertNotIn('增加 Ki', str(asdict(result)))

    def test_periodic_reference_is_not_autonomous_oscillation_evidence(self):
        r = np.sin(2*np.pi*2*self.t)
        y = .8*np.sin(2*np.pi*2*(self.t-.1))
        result = diagnose_recording(self.t, r, y, .5*r, self.c)
        self.assertNotIn('persistent_tracking_oscillation', codes(result))

    def test_decaying_ringing_is_not_called_persistent(self):
        y = self.r+.3*np.exp(-self.t)*np.sin(2*np.pi*2*self.t)
        result = diagnose_recording(self.t, self.r, y, np.ones(1000), self.c)
        self.assertNotIn('persistent_tracking_oscillation', codes(result))

    def test_white_noise_does_not_get_narrowband_fault(self):
        for seed in (10, 201, 12345):
            y = self.r+np.random.default_rng(seed).normal(0, .1, 1000)
            result = diagnose_recording(self.t, self.r, y, np.ones(1000), self.c)
            self.assertNotIn('persistent_tracking_oscillation', codes(result))
            self.assertNotIn('discrete_level_hint', codes(result))

    def test_rounded_levels_are_precision_clue_not_limit_cycle(self):
        y = np.tile(np.repeat([0., .1, .2, .3, .2, .1], 10), 20)
        t = np.arange(len(y))*.01
        result = diagnose_recording(t, np.linspace(0., 1., len(y)), y, np.zeros(len(y)), self.c)
        self.assertIn('discrete_level_hint', codes(result))
        self.assertAlmostEqual(result.stats['quantization_step_hint'], .1)
        self.assertIn('不等于极限环', str(asdict(result)))

    def test_short_and_missing_channels_have_actionable_collection_plan(self):
        result = diagnose_recording(np.arange(10)*.01, None, np.zeros(10), None, self.c)
        self.assertIn('insufficient_data', codes(result))
        self.assertIn('missing_channels', codes(result))
        for item in result.items:
            self.assertTrue(item.evidence)
            self.assertTrue(item.verify)
            self.assertTrue(item.next_experiment)

    def test_nonuniform_grid_cannot_trigger_fft_oscillation_rule(self):
        t = self.t.copy()
        t[500:] += .01
        y = self.r+.2*np.sin(2*np.pi*2*t)
        result = diagnose_recording(t, self.r, y, np.ones(1000), self.c)
        self.assertNotIn('persistent_tracking_oscillation', codes(result))

    def test_evidence_order_and_three_item_limit(self):
        t = self.t*2
        y = np.round(.3*np.sin(2*np.pi*2*t), 1)
        result = diagnose_recording(t, self.r, y, np.full(1000, self.c.limit), self.c)
        self.assertLessEqual(len(result.items), 3)
        self.assertEqual(result.items[0].code, 'timing_mismatch')
        self.assertEqual(result.items[1].code, 'sustained_limit_contact')
        self.assertNotIn('probability', asdict(result))

    def test_optional_stale_timing_cannot_override_raw_clock(self):
        result = diagnose_recording(self.t*2, self.r, self.r, np.ones(1000), self.c,
            timing={'stats': {'timestamps_valid': True, 'dt_ratio': 1., 'jitter_cv': 0.}},
            frequency={'stats': {'closed_loop_stable': True}})
        self.assertIn('timing_mismatch', codes(result))
        self.assertTrue(result.stats['timing_recomputed_from_raw'])

    def test_invalid_data_and_config_fail_clearly(self):
        for kwargs in ({'t': [0., float('nan')]}, {'y': [0., float('inf')]},
                       {'u': [0.]}, {'config': {}}, {'r': [1.]}, {'frequency': []}):
            args = dict(t=[0., .01], r=[1., 1.], y=[0., 0.], u=[0., 0.], config=self.c)
            args.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                diagnose_recording(**args)

    def test_cancelled_run_stops_without_parameter_changes(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(SimulationCancelled):
            diagnose_recording(self.t, self.r, self.r, np.ones(1000), self.c, cancel_event=event)
        self.assertEqual(self.c, Config())


if __name__ == '__main__':
    unittest.main()
