import csv
import unittest
from pathlib import Path

from controllab.io.experiment_state import load_project
from controllab.core.textbook_identification import identify_textbook_step
from controllab.core.control_core import Config, simulate
from controllab.application.workspace import performance


class ServoDemoTests(unittest.TestCase):
    def test_csv_identification_and_saved_comparison(self):
        base = Path(__file__).resolve().parents[1] / "examples"
        with (base / "servo_step.csv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f))
        import numpy as np
        t, u, y = (np.array([float(r[key]) for r in rows]) for key in ("time_s", "u", "y"))
        result = identify_textbook_step(t, u, y, "step_peak")
        self.assertTrue(result.transferable)
        self.assertAlmostEqual(result.wn, 6, delta=.04)
        self.assertAlmostEqual(result.zeta, .42, places=3)
        project = load_project(base / "servo_step.clab.json")
        self.assertEqual(project["dataset"]["signal"], list(y))
        self.assertEqual(len(project["workspace"]["records"]), 2)
        for cfg, expected in [(project["config"], 2.75), (project["baseline"]["config"], 1.87)]:
            c = Config.from_dict(cfg)
            self.assertAlmostEqual(performance(c, simulate(c))["settling"], expected, places=2)
