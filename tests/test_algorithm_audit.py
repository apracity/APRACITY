import copy
import json
import unittest
from unittest.mock import patch

import controllab.core.algorithm_audit as verify_algorithms


class AlgorithmAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = verify_algorithms.run_audit()

    def test_all_numerical_checks_pass_and_cover_each_algorithm(self):
        expected = {"raw", "moving_average", "median", "lowpass", "butterworth", "notch", "savgol", "kalman",
                    "detrend", "fft", "pid", "cascade", "lqr", "mpc", "fopdt", "plant_first", "plant_second",
                    "plant_position", "plant_double", "metrics", "fractional_delay", "arx", "arx_validation", "auto_tuning",
                    "frequency_analysis", "acquisition_health", "diagnosis"}
        self.assertEqual({record["key"] for record in self.records}, expected)
        failures = [record for record in self.records if record["status"] != "passed"]
        self.assertEqual(failures, [])

    def test_records_are_self_contained_and_json_safe(self):
        for record in self.records:
            with self.subTest(key=record["key"]):
                self.assertTrue(record["tests"])
                self.assertTrue(record["measurements"])
                self.assertTrue(record["source"])
                self.assertIn(verify_algorithms.AUDIT_LIMITATION, record["assumptions"])
        encoded = json.dumps(self.records, ensure_ascii=False, allow_nan=False)
        self.assertEqual(len(json.loads(encoded)), len(self.records))

    def test_single_check_failure_stays_in_its_record(self):
        with patch('controllab.core.algorithm_audit._kalman', side_effect=ValueError("故意注入的检查失败")):
            records = verify_algorithms.run_audit()
        failures = [record for record in records if record["status"] == "failed"]
        self.assertEqual([record["key"] for record in failures], ["kalman"])
        self.assertIn("故意注入的检查失败", failures[0]["tests"][0])
        self.assertEqual(len(records), len(self.records))


if __name__ == "__main__":
    unittest.main(verbosity=2)
