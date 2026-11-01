"""Independent sinusoidal and transfer-function checks for the filter lesson."""
import unittest

import numpy as np

from controllab.core.filter_lab import filter_experiment, response_at


class FilterExperimentTests(unittest.TestCase):
    def setUp(self):
        self.fs = 100.
        self.t = np.arange(2000)/self.fs

    def test_bypass_preserves_samples_spectra_and_signed_dc_without_using_parameters(self):
        y = -.4+np.sin(4*np.pi*self.t)
        r = filter_experiment(self.t+12, y, "bypass", frequency="ignored", quality=None)
        np.testing.assert_array_equal(r.input, y)
        np.testing.assert_array_equal(r.output, y)
        np.testing.assert_array_equal(r.input_amplitude, r.output_amplitude)
        np.testing.assert_array_equal(r.response, 1)
        np.testing.assert_array_equal(response_at(r, [0, 2, 50]), 1)
        np.testing.assert_allclose(r.t, self.t, atol=4e-15)
        self.assertEqual(r.t[0], 0.)
        self.assertAlmostEqual(r.output_amplitude[0], .4)
        self.assertIsNone(r.frequency)
        self.assertIsNone(r.quality)

    def test_lowpass_two_tones_match_independent_bilinear_butterworth_response(self):
        frequencies = np.array([2., 7.])
        amplitudes = np.array([1., .35])
        phases = np.deg2rad([-90., 30.])
        x = .2+np.sum(amplitudes[:, None]*np.cos(2*np.pi*frequencies[:, None]*self.t+phases[:, None]), axis=0)
        r = filter_experiment(self.t, x, "lowpass", frequency=3)
        # Independent analog prototype plus bilinear frequency mapping; no
        # coefficient-generation or SciPy frequency-response calls in expected.
        s = 1j*np.tan(np.pi*frequencies/self.fs)/np.tan(np.pi*3/self.fs)
        expected = 1/(s*s+np.sqrt(2)*s+1)
        np.testing.assert_allclose(response_at(r, frequencies), expected, rtol=2e-14, atol=2e-14)
        tail_t, tail_y = self.t[1000:], r.output[1000:]
        measured = np.array([2*np.mean(tail_y*np.exp(-2j*np.pi*f*tail_t)) for f in frequencies])
        np.testing.assert_allclose(measured, amplitudes*np.exp(1j*phases)*expected, atol=2e-14)
        np.testing.assert_allclose(np.mean(tail_y), .2, atol=1e-14)
        self.assertAlmostEqual(abs(response_at(r, 3)), 1/np.sqrt(2), places=12)
        self.assertIn(3., r.response_frequencies)
        # Startup is the real causal result, not a periodic steady-state IFFT.
        self.assertAlmostEqual(r.output[0], x[0], places=13)
        initial_steady = .2+np.sum(amplitudes*np.real(np.exp(1j*phases)*expected))
        self.assertGreater(abs(r.output[0]-initial_steady), 1.)

    def test_fft_comes_from_the_actual_transient_output(self):
        t = np.arange(200)/self.fs
        x = np.sin(4*np.pi*t)+.35*np.cos(14*np.pi*t)
        r = filter_experiment(t, x)
        expected = abs(np.fft.rfft(r.output))/len(t)
        expected[1:-1] *= 2
        np.testing.assert_allclose(r.output_amplitude, expected, atol=1e-14)
        # A finite startup record can have bins absent from the periodic input.
        k = np.argmin(abs(r.frequencies-1))
        self.assertLess(r.input_amplitude[k], 1e-14)
        self.assertGreater(r.output_amplitude[k], .001)

    def test_notch_has_exact_center_and_removes_that_tone_after_settling(self):
        t = np.arange(4000)/self.fs
        x = np.sin(14*np.pi*t)
        r = filter_experiment(t, x, "notch", frequency=7., quality=10.)
        self.assertLess(abs(response_at(r, 7)), 2e-14)
        self.assertIn(7., r.response_frequencies)
        self.assertLess(abs(r.response[np.argmin(abs(r.response_frequencies-7))]), 2e-14)
        self.assertLess(np.max(abs(r.output[3000:])), 1e-12)
        self.assertAlmostEqual(abs(response_at(r, 0)), 1., places=12)
        self.assertAlmostEqual(abs(response_at(r, 50)), 1., places=12)

    def test_notch_rejects_unstable_bandwidth_and_nominal_equality(self):
        x = np.cos(14*np.pi*self.t)
        for frequency, quality in ((7., .1), (40., .5), (7., .14), (40., .8),
                                    (49., .98), (40., np.nextafter(.8, 1.))):
            with self.subTest(frequency=frequency, quality=quality), self.assertRaisesRegex(ValueError, "带宽"):
                filter_experiment(self.t, x, "notch", frequency, quality)

    def test_notch_accepted_coefficients_are_stable_across_bandwidth_range(self):
        for frequency, quality in ((.5, .1), (7., .140014), (40., .80008),
                                    (49., 1.), (49.999999, 10.), (7., 1e6)):
            with self.subTest(frequency=frequency, quality=quality):
                r = filter_experiment(self.t, np.zeros(len(self.t)), "notch", frequency, quality)
                self.assertLess(np.max(abs(np.roots(r.a))), 1.)
                self.assertTrue(np.all(np.isfinite(r.output)))
                self.assertTrue(np.all(np.isfinite(r.response)))

    def test_notch_rejects_float_rounded_unit_circle_pole(self):
        # Bandwidth is nominally legal, but this extreme Nyquist-adjacent
        # center rounds a coefficient pole onto the unit circle in float64.
        with self.assertRaisesRegex(ValueError, "稳定边界"):
            filter_experiment(self.t, np.zeros(len(self.t)), "notch", 49.999999, 1.0001)

    def test_constant_records_preserve_their_dc_for_both_filters(self):
        for kind in ("bypass", "lowpass", "notch"):
            with self.subTest(kind=kind):
                r = filter_experiment(self.t, np.full(len(self.t), -3.2), kind, 3., 10.)
                np.testing.assert_allclose(r.output, -3.2, atol=1e-12)
                self.assertAlmostEqual(r.output_amplitude[0], 3.2, places=12)
                self.assertLess(np.max(r.output_amplitude[1:]), 1e-12)

    def test_input_and_time_arrays_are_not_mutated_or_aliased(self):
        t = self.t+10
        x = np.sin(4*np.pi*t)
        saved_t, saved_x = t.copy(), x.copy()
        r = filter_experiment(t, x)
        np.testing.assert_array_equal(t, saved_t)
        np.testing.assert_array_equal(x, saved_x)
        r.t[0], r.input[0], r.output[1] = 9, 9, 9
        np.testing.assert_array_equal(t, saved_t)
        np.testing.assert_array_equal(x, saved_x)

    def test_response_scalar_vector_shape_and_sampling_endpoints(self):
        r = filter_experiment(self.t, np.zeros(len(self.t)))
        self.assertEqual(np.shape(response_at(r, 2.)), ())
        self.assertEqual(response_at(r, [0, 2, 50]).shape, (3,))
        self.assertEqual(response_at(r, []).shape, (0,))
        self.assertEqual(len(r.response), 513)
        self.assertEqual(r.response_frequencies[0], 0.)
        self.assertEqual(r.response_frequencies[-1], r.sample_rate/2)
        self.assertAlmostEqual(r.response_frequencies[-1], 50.)
        self.assertTrue(np.all(np.diff(r.response_frequencies) > 0))
        self.assertAlmostEqual(abs(response_at(r, 0)), 1., places=13)
        self.assertLess(abs(response_at(r, 50)), 1e-25)
        for frequency in (-.01, 50.01, np.nan, np.inf, [0, np.inf], [[1]], 2+1j):
            with self.subTest(frequency=frequency), self.assertRaises(ValueError):
                response_at(r, frequency)

    def test_rejects_bad_filter_parameters_before_producing_result(self):
        for kind, frequency, quality in (("unknown", 3, 10), (None, 3, 10),
                ("lowpass", 0, 10), ("lowpass", 50, 10), ("lowpass", np.nan, 10),
                ("lowpass", True, 10), ("lowpass", "3", 10),
                ("lowpass", 3+1j, 10),
                ("notch", -1, 10), ("notch", 50, 10), ("notch", 7, 0),
                ("notch", 7, np.inf), ("notch", 7, "10"), ("notch", 7, True),
                ("notch", 7, 10+1j)):
            with self.subTest(kind=kind, frequency=frequency, quality=quality), self.assertRaises(ValueError):
                filter_experiment(self.t, np.zeros(len(self.t)), kind, frequency, quality)

    def test_rejects_short_irregular_nonfinite_complex_or_mismatched_records(self):
        for t, y in (([0, 1, 2, 3], [1]*4), ([0, 1, 2, 3, 4], [1]*4),
                ([0, 1, 2.1, 3, 4], [1]*5), ([0, 1, 1, 3, 4], [1]*5),
                ([0, 1, 2, 3, 4], [0, 1, np.nan, 3, 4]),
                ([0, 1, 2, np.inf, 4], [1]*5), ([0, 1, 2, 3, 4], [1j]*5),
                (2., 1.), ([0, 1, 2, 3, 4], [1e101]*5),
                (np.arange(150001), np.zeros(150001))):
            with self.subTest(t=np.shape(t), y=np.shape(y)), self.assertRaises(ValueError):
                filter_experiment(t, y)


if __name__ == "__main__":
    unittest.main()
