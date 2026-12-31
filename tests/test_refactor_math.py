"""Independent analytical references and short-window regressions."""
import math
import unittest

import numpy as np
from scipy.linalg import expm

from controllab.core.control_core import Config, Trace, advance, metrics, simulate


class ReferenceTests(unittest.TestCase):
    def test_last_point_alone_cannot_confirm_settling(self):
        y = [0, .1, .3, .5, .8, 1.]
        trace = Trace(list(range(6)), [1]*6, y, [0]*6, y, [0]*6)
        self.assertIsNone(metrics(trace)["settling"])

    def test_short_unreached_response_is_not_zero_overshoot(self):
        trace = simulate(Config(duration=.1, tau=100))
        self.assertIsNone(metrics(trace)["overshoot"])

    def test_zoh_against_augmented_exponential(self):
        for zeta in (0, .35, 1, 2.5):
            system = np.array([[0, 1, 0], [-25, -10*zeta, 25*1.6], [0, 0, 0]])
            expected = (expm(.07*system) @ [.4, -.3, .9])[:2]
            actual = advance("second", .4, -.3, .9, .07, 1.6, .2, 5, zeta)
            np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-13)

    def test_negative_first_order_step_timing(self):
        t = np.arange(0, 6, .001).tolist()
        y = [2*math.expm1(-time/.5) for time in t]
        m = metrics(Trace(t, [-2]*len(t), y, [0]*len(t), y, [0]*len(t)))
        self.assertAlmostEqual(m["rise"], .5*math.log(9), delta=1e-6)
        self.assertAlmostEqual(m["settling"], .5*math.log(50), delta=.001)
