"""Numerical checks of the textbook's direct estimators."""

import math
import unittest

import numpy as np

from controllab.core.experiment_design import excitation_plan
from controllab.core.model_identification import identify_model, simulate_fitted
from controllab.core.model_validation import validate_independent
from controllab.core.textbook_identification import measured_bode, motor_response


def step_record(order, input_step, t0=1., dt=.005):
    t = np.arange(int(11/dt) + 1) * dt
    elapsed = np.maximum(t-t0, 0.)
    if order == 1:
        step = -np.expm1(-elapsed/.45)
    else:
        zeta, wn = .32, 5.
        wd = wn*math.sqrt(1-zeta**2)
        step = 1-np.exp(-wn*zeta*elapsed)*(np.cos(wd*elapsed) + wn*zeta/wd*np.sin(wd*elapsed))
    return t, np.where(t < t0, .25, .25+input_step), .31+1.4*(.25+input_step*step)


class TextbookIdentificationTests(unittest.TestCase):
    def test_first_order_reads_crossing_relative_to_edge_and_baseline(self):
        t, u, y = step_record(1, .8)
        result = identify_model(t, u, y, method="step_63")
        self.assertAlmostEqual(result.gain, 1.4, places=6)
        self.assertAlmostEqual(result.tau, .45, places=6)
        self.assertAlmostEqual(result.offset, .31, places=6)
        self.assertAlmostEqual(result.stats["landmark_t_s"], 1.45, places=6)
        self.assertAlmostEqual(result.stats["landmark_y"], y[290], places=6)
        np.testing.assert_allclose(simulate_fitted(t, u, result), y, atol=1e-6)

    def test_second_order_reads_first_peak_for_decreasing_step_and_replays_new_input(self):
        t, u, y = step_record(2, -.8)
        result = identify_model(t, u, y, method="step_peak")
        self.assertEqual(result.model_kind, "second")
        self.assertAlmostEqual(result.gain, 1.4, places=5)
        self.assertAlmostEqual(result.zeta, .32, delta=.0002)
        self.assertAlmostEqual(result.wn, 5., delta=.02)
        self.assertAlmostEqual(result.stats["overshoot_percent"],
                               100*math.exp(-math.pi*.32/math.sqrt(1-.32**2)), delta=.003)
        record = step_record(2, .5, t0=.6, dt=.01)
        check = validate_independent(result, *record, open_loop=True)
        self.assertLess(check["rmse"], .002)
        self.assertFalse(check["parameters_refitted"])

    def test_peak_method_rejects_monotone_response_and_first_order_flags_bad_replay(self):
        with self.assertRaisesRegex(ValueError, "超调首峰"):
            identify_model(*step_record(1, 1.), method="step_peak")
        result = identify_model(*step_record(2, 1.), method="step_63")
        self.assertFalse(result.transferable)
        self.assertGreater(result.stats["peak_error_percent"], 20)

    def test_sine_recovers_amplitude_ratio_and_signed_phase_with_dc_offsets(self):
        t = 7. + np.arange(300)*.01
        phase = 2*np.pi*(t-t[0])
        u = 5. + .8*np.sin(phase)
        y = .6 + 2.*np.sin(phase - np.pi/3)
        result = measured_bode(t, u, y, tone_hz=1.)
        self.assertAlmostEqual(float(result["gain_db"][0]), 20*math.log10(2.5), places=10)
        self.assertAlmostEqual(float(result["phase_deg"][0]), -60., places=9)
        with self.assertRaisesRegex(ValueError, "三个周期"):
            measured_bode(t[:-1], u[:-1], y[:-1], tone_hz=1.)
        with self.assertRaisesRegex(ValueError, "奈奎斯特"):
            measured_bode(t, u, y, tone_hz=50.001)

    def test_fft_recovers_known_gain_and_delay_at_input_bins(self):
        dt, n, delay = .01, 1024, 3
        t = np.arange(n)*dt
        bins = np.array([10, 60])
        u = 2 + np.sin(2*np.pi*bins[0]*t/(n*dt)) + .6*np.sin(2*np.pi*bins[1]*t/(n*dt))
        y = 3 + 2*np.roll(u, delay)
        result = measured_bode(t, u, y)
        np.testing.assert_allclose(result["frequency"], bins/(n*dt), atol=1e-10)
        np.testing.assert_allclose(result["amplitude"], [2, 2], atol=1e-10)
        np.testing.assert_allclose(result["phase_deg"], -360*bins*delay/n, atol=1e-9)
        t[1] += dt*.1
        with self.assertRaisesRegex(ValueError, "等间隔"):
            measured_bode(t, u, y)

    def test_motor_model_has_expected_denominator_and_first_order_limit(self):
        small_l = motor_response(2., .0002, .08, .08, .004, .01, -2)
        large_l = motor_response(2., .05, .08, .08, .004, .01, -2)
        np.testing.assert_allclose(large_l["denominator"], [.0002, .0085, .0264])
        np.testing.assert_allclose(large_l["a"], [[-40., -1.6], [20., -2.5]])
        self.assertAlmostEqual(large_l["gain"], .08/.0264)
        self.assertAlmostEqual(large_l["mechanical_tau"], .008/.0264)
        self.assertAlmostEqual(large_l["electrical_tau"], .025)
        self.assertLess(abs(large_l["full"][-1]+2*large_l["gain"]), .06)
        self.assertLess(np.max(abs(small_l["full"] - small_l["approximation"])),
                        np.max(abs(large_l["full"] - large_l["approximation"])) / 100)
        with self.assertRaisesRegex(ValueError, "须为正|应为正"):
            motor_response(0., .05, .08, .08, .004, .01, 1)

    def test_plans_have_the_requested_edge_or_fixed_frequency(self):
        step = excitation_plan("step", dt=.02, duration=.6, hold=.06, bias=-.2, amplitude=.5)
        self.assertEqual(step["input_changes"], 1)
        np.testing.assert_allclose(step["u"][:3], [-.2]*3)
        np.testing.assert_allclose(step["u"][3:], [.3]*28)
        with self.assertRaisesRegex(ValueError, "阶跃前采样点"):
            excitation_plan("step", dt=.02, duration=.6, hold=.04)
        tone = excitation_plan("sine", dt=.01, duration=3., f_start=2.5, amplitude=.8, bias=.1)
        np.testing.assert_allclose(tone["u"], .1+.8*np.sin(5*np.pi*tone["t"]), atol=1e-12)


if __name__ == "__main__":
    unittest.main()
