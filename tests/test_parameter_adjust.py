import unittest

from controllab.core.parameter_adjust import adjust_numeric_text, validate_numeric_step


class ParameterAdjustmentTests(unittest.TestCase):
    def test_repeated_tenth_is_exact_and_reversible(self):
        value = "0"
        for _ in range(100):
            value = adjust_numeric_text(value, "0.1", 1)
        self.assertEqual(value, "10")
        for _ in range(100):
            value = adjust_numeric_text(value, "0.1", -1)
        self.assertEqual(value, "0")

    def test_scientific_and_small_additive_q_steps(self):
        self.assertEqual(adjust_numeric_text("0", "0.0001", 1, minimum=0), "0.0001")
        self.assertEqual(adjust_numeric_text("1e-3", "1e-4", 1, minimum=0), "0.0011")
        self.assertEqual(adjust_numeric_text("0.001", "0.001", -1, minimum=0), "0")

    def test_more_than_28_digits_keep_all_places(self):
        self.assertEqual(adjust_numeric_text("1.234567890123456789012345678901", "0.000000000000000000000000000001", 1),
                         "1.234567890123456789012345678902")

    def test_odd_window_preserves_odd_and_rejects_wrong_step(self):
        self.assertEqual(adjust_numeric_text("11", "2", 1, minimum=1, maximum=101, odd=True), "13")
        self.assertEqual(adjust_numeric_text("11", "2", -1, minimum=1, maximum=101, odd=True), "9")
        for current, step in (("10", "2"), ("11", "1"), ("11", "0.5")):
            with self.subTest(current=current, step=step), self.assertRaises(ValueError):
                adjust_numeric_text(current, step, 1, odd=True)

    def test_invalid_step_and_current_rejected(self):
        for step in ("0", "-0.1", "NaN", "Infinity", "", "abc", "1e99999"):
            with self.subTest(step=step), self.assertRaises(ValueError):
                validate_numeric_step(step)
        for current in ("NaN", "Infinity", "", "abc", "1e99999"):
            with self.subTest(current=current), self.assertRaises(ValueError):
                adjust_numeric_text(current, "1", 1)

    def test_bounds_reject_both_invalid_current_and_candidate(self):
        for current, step, direction in (("10", "1", 1), ("0", "1", -1), ("-1", "2", 1)):
            with self.subTest(current=current), self.assertRaises(ValueError):
                adjust_numeric_text(current, step, direction, minimum=0, maximum=10)
        self.assertEqual(adjust_numeric_text("9.9", "0.1", 1, minimum=0, maximum=10), "10")
        with self.assertRaises(ValueError):
            adjust_numeric_text("1", "0.5", 1, integer=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
