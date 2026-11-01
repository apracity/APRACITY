"""Hidden native controls for planning and fixed-model independent replay."""
import copy
import csv
from pathlib import Path
import tempfile
import threading
import tkinter as tk
import unittest
from unittest.mock import patch

import numpy as np

from controllab.core.model_identification import identify_model
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.identification_ui import IdentificationPanel
from controllab.ui.plot_widget import Plot
from tests.test_identification_ui import pump
from tests.test_model_validation import physical_record


class IdentificationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, trace: self.errors.append(str(value))
        apply_styles(self.root, "Microsoft YaHei UI")
        self.panel = IdentificationPanel(self.root, Plot, PALETTE, "Microsoft YaHei UI", tk.StringVar(),
                                         lambda *args: True, lambda: None)
        self.panel.load_demo()

    def tearDown(self):
        self.panel.shutdown()
        self.panel.destroy()
        self.root.update_idletasks()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def fit_model(self):
        self.panel.method.set(self.panel.METHODS["arx"])
        self.assertTrue(self.panel.fit())
        return self.panel.result

    def new_record(self):
        _, t, u, y = physical_record("first")
        return {"t": t, "u": u, "y": y}

    def test_planning_csv_only_contains_commands_and_preserves_identification_data(self):
        original = copy.deepcopy(self.panel.dataset)
        self.panel.plan_kind.set("伪随机二值")
        self.panel.plan_values["amplitude"].set(".3")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/"planned_u.csv"
            with patch("controllab.ui.identification_ui.filedialog.asksaveasfilename", return_value=str(output)), \
                 patch("tkinter.Toplevel", side_effect=AssertionError("unexpected window")):
                self.assertTrue(self.panel.export_plan())
            with output.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(set(rows[0]), {"t", "u"})
            self.assertEqual({round(float(row["u"]), 8) for row in rows}, {-.3, .3})
        self.assertEqual(self.panel.dataset, original)
        self.assertIsNone(self.panel.result)

    def test_invalid_planning_parameters_prevent_export_and_keep_applied_curve(self):
        applied = self.panel.plan_result
        self.panel.plan_values["dt"].set("0")
        with patch("controllab.ui.identification_ui.filedialog.asksaveasfilename") as chooser:
            self.assertFalse(self.panel.export_plan())
        chooser.assert_not_called()
        self.assertIs(self.panel.plan_result, applied)
        self.assertIn("上次", self.panel.plan_info.get())

    def test_independent_replay_does_not_refit_or_replace_training_data_and_is_invalidated(self):
        model = self.fit_model()
        original = copy.deepcopy(self.panel.dataset)
        stats = copy.deepcopy(model.stats)
        record = self.new_record()
        with patch("controllab.ui.identification_ui.identify_model", side_effect=AssertionError("no refit")):
            self.assertTrue(self.panel.validate_record(record))
        self.assertLess(self.panel.validation_result["rmse"], 1e-11)
        self.assertIs(self.panel.result, model)
        self.assertEqual(model.stats, stats)
        self.assertEqual(self.panel.dataset, original)
        self.assertEqual(len(self.panel.validation_output.series), 2)
        self.assertEqual(len(self.panel.validation_acf.series), 3)
        self.assertIn("不作独立性判定", self.panel.validation_info.get())
        self.panel.max_delay.set("9")
        self.assertIsNone(self.panel.validation_result)
        self.assertEqual(self.panel.validation_output.series, [])

    def test_csv_ms_mapping_is_inline_and_same_training_record_rejected(self):
        self.fit_model()
        record = self.new_record()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/"independent.csv"
            with source.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("t_ms", "u", "y"))
                writer.writerows(zip(record["t"]*1000, record["u"], record["y"]))
            with patch("tkinter.Toplevel", side_effect=AssertionError("unexpected window")):
                self.assertTrue(self.panel.load_validation_file(source))
                self.assertTrue(self.panel.validation_ms.get())
                self.assertTrue(self.panel.validate_record())
                np.testing.assert_allclose(self.panel.validation_result["t"], record["t"], atol=1e-14)
        self.assertFalse(self.panel.validate_record(copy.deepcopy(self.panel.fit_data)))
        self.assertIn("完全相同", self.panel.validation_info.get())
        self.assertIsNone(self.panel.validation_result)
        self.assertEqual(self.panel.validation_output.series, [])

    def test_background_result_is_discarded_after_model_changes(self):
        self.fit_model()
        entered, release = threading.Event(), threading.Event()
        from controllab.core.model_validation import validate_independent as actual_validation
        def slow(*args, **kwargs):
            entered.set()
            release.wait(3)
            return actual_validation(*args, **kwargs)
        with patch("controllab.ui.identification_ui.validate_independent", side_effect=slow):
            self.assertTrue(self.panel.validate_record(self.new_record(), background=True))
            self.assertTrue(entered.wait(1))
            self.assertFalse(self.panel.validate_record(self.new_record(), background=True))
            try:
                self.panel.load_demo()
                self.assertIsNone(self.panel.result)
            finally:
                release.set()
            pump(self.root, lambda: self.panel._validation_thread is None)
        self.assertIsNone(self.panel.validation_result)
        self.assertEqual(self.panel.validation_output.series, [])
        self.assertEqual(self.root.state(), "withdrawn")

    def test_bad_file_and_conflicting_column_mapping_do_not_reuse_previous_results(self):
        self.fit_model()
        self.assertTrue(self.panel.validate_record(self.new_record()))
        self.assertFalse(self.panel.load_validation_file("D:/nonexistent_independent_control_record.csv"))
        self.assertIsNone(self.panel.validation_result)
        self.assertEqual(self.panel.validation_output.series, [])
        self.panel._validation_rows = [{"time": i*.02, "input": i, "output": i*.2} for i in range(60)]
        self.panel.validation_columns["t"].set("time")
        self.panel.validation_columns["u"].set("input")
        self.panel.validation_columns["y"].set("input")
        self.assertFalse(self.panel.validate_record())
        self.assertIn("不同列", self.panel.validation_info.get())


if __name__ == "__main__":
    unittest.main()
