"""Signed Fourier product areas stay inside their charts, including DC bounds.

The Tk root remains withdrawn. These are explicitly synthetic boundary records;
no serial port, native screenshot, or user capture buffer is opened.
"""
import unittest
from unittest.mock import patch

import numpy as np

from tests import test_fourier_principle_ui as principle_fixture


class FourierProductGeometryTests(unittest.TestCase):
    setUp = principle_fixture.FourierPrincipleUITests.setUp
    tearDown = principle_fixture.FourierPrincipleUITests.tearDown

    def check_product_areas(self, values, index):
        self.lab.set_data(np.arange(len(values))/50., values,
                          name="测试合成记录：单符号乘积边界")
        self.p.choose(index)
        self.p.stage.set(2)
        self.p.stage_changed()
        with patch.object(self.p.canvas, "winfo_width", return_value=1040), \
             patch.object(self.p.canvas, "winfo_height", return_value=900):
            self.root.update_idletasks()
        self.assertEqual(self.root.state(), "withdrawn")
        for key in ("steps_product_cos", "steps_product_sin"):
            with self.subTest(product=key):
                left, top, right, bottom, lo, hi = self.p.regions[key]
                self.assertLessEqual(lo, 0., "The signed-area baseline must be visible")
                self.assertGreaterEqual(hi, 0., "The signed-area baseline must be visible")
                area_ids = self.p.canvas.find_withtag("product_area_"+key)
                self.assertTrue(area_ids, "Product areas must be checked, not silently omitted")
                for item in area_ids:
                    self.assertEqual(self.p.canvas.type(item), "polygon")
                    coordinates = np.asarray(self.p.canvas.coords(item)).reshape(-1, 2)
                    self.assertTrue(np.all(np.isfinite(coordinates)))
                    self.assertGreaterEqual(float(coordinates[:, 0].min()), left-1e-7)
                    self.assertLessEqual(float(coordinates[:, 0].max()), right+1e-7)
                    self.assertGreaterEqual(float(coordinates[:, 1].min()), top-1e-7)
                    self.assertLessEqual(float(coordinates[:, 1].max()), bottom+1e-7)
        np.testing.assert_array_equal(self.lab.dataset["signal"], values)

    def test_positive_and_negative_dc_areas_include_zero_and_stay_in_their_charts(self):
        for value in (.125, -.125):
            with self.subTest(dc=value):
                self.check_product_areas(np.full(200, value), 0)

    def test_positive_and_negative_nyquist_products_include_zero_and_stay_in_their_charts(self):
        alternating = np.where(np.arange(200) % 2, -1., 1.)
        for amplitude in (.125, -.125):
            with self.subTest(nyquist_amplitude=amplitude):
                self.check_product_areas(amplitude*alternating, 100)


if __name__ == "__main__":
    unittest.main()
