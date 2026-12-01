"""Cover round trips between exact parameter text and the shared slider."""

import tkinter as tk
import unittest

from controllab.ui.parameter_slider import ParameterSlider, SliderRange


class SliderRangeTests(unittest.TestCase):
    def test_integer_and_signed_ranges_preserve_ends(self):
        steps = SliderRange(2, 60, 1)
        self.assertEqual([steps.value(p) for p in (0, .5, 1)], [2, 31, 60])
        gains = SliderRange(-10000, 10000, bend=.1)
        self.assertEqual(gains.value(.5), 0)
        for value in (-10000, -1.23, 0, 1.23, 10000):
            self.assertAlmostEqual(gains.value(gains.position(value)), value)

    def test_noise_variances_reach_low_positive_values(self):
        limits = SliderRange(1e-9, 1e6, bend=1e-9)
        for value in (1e-9, 1e-7, 4e-4, 100, 1e6):
            self.assertAlmostEqual(limits.value(limits.position(value)) / value, 1)


class ParameterSliderTests(unittest.TestCase):
    def test_loaded_exact_value_and_user_drag_have_separate_paths(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        var = tk.StringVar(root, value="0.123456789")
        changes = []
        slider = ParameterSlider(root, var, SliderRange(0, 1, .001),
                                 lambda: changes.append(var.get()))
        self.assertEqual(var.get(), "0.123456789")
        slider.set_limits(SliderRange(0, 2, .001))
        self.assertEqual(var.get(), "0.123456789")
        self.assertEqual(changes, [])
        slider.set(.5)
        self.assertEqual(changes, ["1"])
        slider.destroy()
        var.set(".5")
