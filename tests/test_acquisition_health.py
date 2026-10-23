"""Acquisition evidence checked against known clocks and constructed records."""
import json
import threading
import unittest
from dataclasses import asdict
from unittest.mock import patch

import numpy as np

from controllab.core.acquisition_health import analyze_acquisition
from controllab.core.control_core import SimulationCancelled


class AcquisitionHealthTests(unittest.TestCase):
    def test_uniform_clock_has_declared_period_and_unknown_loss(self):
        t = np.arange(1001)*.01
        result = analyze_acquisition(t, np.ones(len(t)), declared_dt=.01)
        stats = result.stats
        self.assertAlmostEqual(stats['effective_fs'], 100.)
        self.assertAlmostEqual(stats['mean_dt'], .01)
        self.assertAlmostEqual(stats['median_dt'], .01)
        self.assertAlmostEqual(stats['dt_ratio'], 1.)
        self.assertLess(stats['jitter_cv'], 1e-12)
        self.assertIsNone(stats['sequence_missing_count'])
        self.assertFalse(stats['spectrum_available'])
        json.dumps(asdict(result), allow_nan=False)

    def test_constructed_jitter_and_gap_statistics_are_not_filtered(self):
        gaps = np.array([.009, .011]*50+[.04])
        t = np.r_[0., np.cumsum(gaps)]
        stats = analyze_acquisition(t, np.arange(len(t))).stats
        self.assertAlmostEqual(stats['mean_dt'], float(np.mean(gaps)))
        self.assertAlmostEqual(stats['std_dt'], float(np.std(gaps)))
        self.assertAlmostEqual(stats['jitter_cv'], np.std(gaps)/np.mean(gaps))
        self.assertAlmostEqual(stats['max_gap'], .04)
        self.assertAlmostEqual(stats['p95_gap'], np.percentile(gaps, 95))
        self.assertAlmostEqual(stats['p99_gap'], np.percentile(gaps, 99))
        self.assertTrue(stats['irregular'])

    def test_nonuniform_record_never_interpolates_or_uses_fft(self):
        t = np.arange(100)*.01
        t[50:] += .01
        with patch('numpy.interp', side_effect=AssertionError('interpolation')), patch('numpy.fft.rfft', side_effect=AssertionError('FFT')):
            result = analyze_acquisition(t, np.sin(t), u=np.cos(t))
        self.assertFalse(result.stats['spectrum_available'])
        self.assertFalse(result.stats['correlation_available'])
        self.assertIn('未重采样', result.stats['spectrum_reason'])

    def test_duplicate_timestamps_are_reported_not_repaired(self):
        t = [0., .01, .01, .02]
        result = analyze_acquisition(t, [0., 1., 2., 3.])
        self.assertFalse(result.stats['timestamps_valid'])
        self.assertEqual(result.stats['duplicate_timestamp_count'], 1)
        self.assertEqual(result.stats['nonpositive_gap_count'], 1)
        for key in ('effective_fs', 'mean_dt', 'dt_ratio', 'high_frequency_energy_ratio'):
            self.assertIsNone(result.stats[key])
        self.assertIn('error', [r['severity'] for r in result.rows])
        self.assertEqual(t, [0., .01, .01, .02])

    def test_backward_time_reported_without_sorting(self):
        result = analyze_acquisition([0., .02, .01, .03], [1., 2., 3., 4.])
        self.assertEqual(result.stats['backward_timestamp_count'], 1)
        self.assertFalse(result.stats['spectrum_available'])

    def test_known_sine_frequency_and_high_band_power_are_observations(self):
        n, fs = 1000, 100.
        t = np.arange(n)/fs
        result = analyze_acquisition(t, np.sin(2*np.pi*45*t))
        self.assertAlmostEqual(result.stats['dominant_frequency_hz'], 45.)
        self.assertGreater(result.stats['high_frequency_energy_ratio'], .999)
        self.assertTrue(any('不能证明混叠' in s for s in result.warnings))

    def test_low_frequency_cannot_clear_aliasing(self):
        t = np.arange(1000)/100.
        # A 95 Hz analog sinusoid sampled at 100 Hz appears at 5 Hz.
        result = analyze_acquisition(t, np.sin(2*np.pi*95*t))
        self.assertAlmostEqual(result.stats['dominant_frequency_hz'], 5.)
        self.assertLess(result.stats['high_frequency_energy_ratio'], .001)
        self.assertTrue(any('低频' in s and '混叠' in s for s in result.warnings))

    def test_zero_input_has_no_correlation_peak(self):
        t = np.arange(100)/100.
        result = analyze_acquisition(t, np.sin(t), u=np.ones(100))
        self.assertFalse(result.stats['correlation_available'])
        self.assertIsNone(result.stats['correlation_peak_lag_s'])

    def test_delay_of_independent_random_input_has_disclosed_correlation_peak(self):
        rng = np.random.default_rng(943)
        u = rng.normal(size=1000)
        y = np.r_[np.zeros(7), u[:-7]]
        result = analyze_acquisition(np.arange(1000)*.01, y, u=u)
        self.assertAlmostEqual(result.stats['correlation_peak_lag_s'], .07)
        self.assertGreater(result.stats['correlation_peak'], .98)
        self.assertTrue(any('不是通信时延' in s for s in result.warnings))

    def test_rollover_and_sequence_gap_count_with_no_double_count(self):
        seq = [0xFFFFFFFD, 0xFFFFFFFE, 0xFFFFFFFF, 0, 2]
        stats = analyze_acquisition(np.arange(5)*.01, np.ones(5), seq=seq,
            transport_stats={'sequence_gaps': 100, 'accepted': 1200}).stats
        self.assertEqual(stats['sequence_wrap_count'], 1)
        self.assertEqual(stats['sequence_missing_count'], 1)
        self.assertEqual(stats['transport_stats']['sequence_gaps'], 100)
        self.assertEqual(stats['sequence_scope'], 'record_window')
        self.assertEqual(stats['transport_stats_scope'], 'provided_transport_session')

    def test_sequence_backwards_makes_total_unknown_and_reports_duplicates(self):
        stats = analyze_acquisition(np.arange(5)*.01, np.ones(5), seq=[10, 12, 12, 11, 13]).stats
        self.assertIsNone(stats['sequence_missing_count'])
        self.assertEqual(stats['sequence_forward_gap_count'], 2)
        self.assertEqual(stats['sequence_duplicate_count'], 1)
        self.assertEqual(stats['sequence_out_of_order_count'], 1)

    def test_transport_only_does_not_claim_window_loss(self):
        result = analyze_acquisition([0., 1.], [0., 1.], transport_stats={'sequence_gaps': 7, 'crc_errors': 2})
        self.assertIsNone(result.stats['sequence_missing_count'])
        self.assertEqual(result.stats['transport_stats']['sequence_gaps'], 7)
        self.assertTrue(any('不是本窗口' in row['label'] for row in result.rows))

    def test_sampling_bandwidth_screening_thresholds_are_not_stability(self):
        t = np.arange(101)*.01
        for ratio, risk in ((5, 'high'), (7, 'attention'), (10, 'screening_ok')):
            result = analyze_acquisition(t, np.zeros(101), bandwidth_hz=100/ratio)
            self.assertEqual(result.stats['sampling_risk'], risk)
            self.assertAlmostEqual(result.stats['samples_per_bandwidth'], ratio)
            self.assertTrue(any('不保证稳定' in s for s in result.warnings))
            row = next(row for row in result.rows if row['code'] == 'samples_per_bandwidth')
            self.assertEqual(row['severity'], 'error' if ratio <= 5 else 'warning' if ratio < 10 else 'info')

    def test_invalid_inputs_and_mismatched_lengths(self):
        cases = [([0., float('nan')], [0., 1.], {}), ([0., 1.], [0., float('inf')], {}),
                 ([0., 1.], [0.], {}), ([[0., 1.]], [0., 1.], {}),
                 ([0., 1.], [0., 1.], {'u': [0.]}),
                 ([0., 1.], [0., 1.], {'declared_dt': 0}),
                 ([0., 1.], [0., 1.], {'bandwidth_hz': True}),
                 ([0., 1.], [0., 1.], {'seq': [0, -1]}),
                 ([0., 1.], [0., 1.], {'transport_stats': {'crc_errors': .5}}),
                 ([0., 1.], [0., 1.], {'seq': [0, 2**32]})]
        for t, y, kwargs in cases:
            with self.subTest(t=t, y=y, kwargs=kwargs), self.assertRaises(ValueError):
                analyze_acquisition(t, y, **kwargs)

    def test_bandwidth_boundary_ignores_float_roundoff_of_device_milliseconds(self):
        t = [i*10/1000 for i in range(256)]
        result = analyze_acquisition(t, [0.]*len(t), bandwidth_hz=20.)
        self.assertEqual(result.stats['sampling_risk'], 'high')
        row = next(row for row in result.rows if row['code'] == 'samples_per_bandwidth')
        self.assertEqual(row['severity'], 'error')

    def test_point_limit_and_short_minimum(self):
        for count in (1, 150001):
            with self.assertRaises(ValueError):
                analyze_acquisition(np.arange(count), np.zeros(count))

    def test_mixed_boolean_samples_are_rejected(self):
        with self.assertRaises(ValueError):
            analyze_acquisition([0., 1.], [0., True])

    def test_extreme_finite_units_cannot_leak_infinite_json_fields(self):
        for t, kwargs in (([0., 1.], {'declared_dt': 1e-320}),
                          ([0., 1e-320], {}),
                          ([0., 1e-100], {'bandwidth_hz': 1e-320}),
                          ([0., 1e-320, 2e-320, 1e100], {})):
            with self.subTest(t=t, kwargs=kwargs), self.assertRaises(ValueError):
                analyze_acquisition(t, np.zeros(len(t)), **kwargs)

    def test_cancellation_before_fft_and_from_sequence_loop(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(SimulationCancelled):
            analyze_acquisition([0., .01], [0., 1.], cancel_event=event)
        class LaterCancel:
            def __init__(self): self.calls = 0
            def is_set(self):
                self.calls += 1
                return self.calls > 1
        with self.assertRaises(SimulationCancelled):
            analyze_acquisition(np.arange(100)*.01, np.zeros(100), seq=np.arange(100), cancel_event=LaterCancel())

    def test_largest_record_uses_fft_correlation_with_original_count(self):
        n = 150000
        t = np.arange(n)*.01
        u = np.sin(2*np.pi*.31*t)
        with patch('controllab.core.acquisition_health.signal.correlate', wraps=__import__('scipy').signal.correlate) as correlate:
            result = analyze_acquisition(t, np.sin(2*np.pi*.31*(t-.03)), u=u)
        self.assertEqual(result.stats['sample_count'], n)
        self.assertEqual(correlate.call_args.kwargs['method'], 'fft')
        self.assertEqual(len(correlate.call_args.args[0]), n)
        json.dumps(asdict(result), allow_nan=False)


if __name__ == '__main__':
    unittest.main()
