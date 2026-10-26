"""Data workflow checks against the real widgets, without opening COM ports."""
import csv
import json
import math
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from controllab.core.data_analysis import ALGORITHMS
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.plot_widget import Plot
from controllab.ui.signal_lab import GUIDANCE, SignalLab


class ScrollFrame(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.inner = ttk.Frame(self)
        self.inner.pack(fill="both", expand=True)


class SignalWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        apply_styles(cls.root, "Microsoft YaHei UI")

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.events = []
        self.status = tk.StringVar(master=self.root)
        self.lab = SignalLab(self.root, Plot, ScrollFrame, PALETTE,
                             "Microsoft YaHei UI", self.status, self.events.append)
        self.root.update_idletasks()
        self.t = [i / 100 for i in range(101)]
        self.y = [2 + math.sin(t * 3) for t in self.t]
        self.u = [0 if t < 0.3 else 1 for t in self.t]
        self.r = [100.0] * len(self.t)  # A target must never be treated as truth.

    def tearDown(self):
        self.lab.shutdown()
        self.lab.destroy()
        self.root.update_idletasks()

    def test_raw_dashed_overlay_and_processed_solid_use_distinct_colors(self):
        self.lab.set_data(self.t,self.y)
        processed,raw = self.lab.time_plot.series[:2]
        self.assertFalse(processed[4])
        self.assertTrue(raw[4])
        self.assertNotEqual(raw[1],processed[1])
        self.assertEqual(raw[3],self.y)
        self.assertEqual(processed[3],self.lab.result.processed)
        self.assertIn("虚线",raw[0])
        self.assertIn("实线",processed[0])
        self.assertTrue(self.lab.spectrum_plot.series[1][4])

    def test_coincident_curves_are_not_offset_to_distinguish_styles(self):
        self.lab.algorithm.set(ALGORITHMS["moving_average"])
        self.lab.rebuild_parameters()
        self.lab.set_data(self.t,self.y)
        self.lab.values["window"].set("1")
        self.assertTrue(self.lab.apply())
        processed,raw = self.lab.time_plot.series[:2]
        self.assertEqual(processed[2:4],raw[2:4])
        self.assertEqual(self.lab.result.stats["residual_rms"],0)

    def test_validated_metadata_and_failure_preserves_last_dataset(self):
        self.lab.set_data(self.t, self.y, name="run", u=self.u, r=self.r)
        previous, result = self.lab.dataset, self.lab.result
        for bad in ([1], [math.nan] * len(self.t), [[1]] * len(self.t),
                    [complex(1, 2)] * len(self.t)):
            with self.subTest(bad=type(bad[0]).__name__), self.assertRaises(ValueError):
                self.lab.set_data(self.t, self.y, u=bad)
            self.assertIs(self.lab.dataset, previous)
            self.assertIs(self.lab.result, result)
        self.assertEqual(previous["name"], "run")
        self.assertEqual(previous["u"], self.u)
        self.assertEqual(previous["r"], self.r)
        self.assertIsNone(previous["truth"])
        self.assertNotIn("rmse_processed", result.stats)

    def test_live_updates_preserve_widgets_focus_and_exact_coefficients(self):
        self.lab.set_data(self.t, self.y)
        variable, scale = self.lab.values["cutoff"], self.lab.scales["cutoff"]
        coefficient = "2.123456789012345"
        variable.set(coefficient)
        self.lab.apply()
        self.root.update_idletasks()
        for count in (111, 121, 141):
            times = [i / 120 for i in range(count)]
            self.lab.set_data(times, [math.sin(t) for t in times], u=[0] * count,
                              r=[1] * count, name="live", live=True)
            self.root.update_idletasks()
            self.assertIs(self.lab.values["cutoff"], variable)
            self.assertIs(self.lab.scales["cutoff"], scale)
            self.assertEqual(variable.get(), coefficient)
            self.assertEqual(self.lab.applied_params["cutoff"], float(coefficient))
            self.assertEqual(len(self.lab.result.processed), count)
        self.assertTrue(self.lab.dataset["live"])

    def test_live_nyquist_change_does_not_silently_change_parameter(self):
        self.lab.set_data(self.t, self.y)
        self.lab.values["cutoff"].set("30.123456789")
        self.assertTrue(self.lab.apply())
        # New sample rate is 20 Hz: the previously valid cutoff is invalid.
        slower = [i / 20 for i in range(101)]
        self.assertFalse(self.lab.set_data(slower, self.y, live=True))
        self.root.update_idletasks()
        self.assertEqual(self.lab.values["cutoff"].get(), "30.123456789")
        self.assertIsNone(self.lab.result)
        self.assertEqual(len(self.lab.time_plot.series), 1)
        self.assertEqual(self.lab.time_plot.series[0][3], self.y)
        self.assertEqual(self.lab.residual_plot.series, [])
        self.assertIn("参数未应用", self.lab.feedback.get())

    def test_identification_gets_processed_and_raw_data_as_independent_copies(self):
        self.lab.set_data(self.t, self.y, name="measured", u=self.u, r=self.r)
        self.assertTrue(self.lab.send_to_identification())
        self.assertEqual(len(self.events), 1)
        payload = self.events[0]
        self.assertEqual(payload["signal"], self.lab.result.processed)
        self.assertEqual(payload["raw_signal"], self.y)
        self.assertNotEqual(payload["signal"], payload["raw_signal"])
        self.assertEqual(payload["u"], self.u)
        self.assertEqual(payload["r"], self.r)
        self.assertIsNone(payload["truth"])
        self.assertEqual(payload["processing"]["algorithm"], "lowpass")
        payload["u"][0] = 999
        payload["signal"][0] = 999
        self.assertNotEqual(self.lab.dataset["u"][0], 999)
        self.assertNotEqual(self.lab.result.processed[0], 999)

    def write_csv(self, directory):
        path = Path(directory) / "telemetry.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["seq", "t_ms", "u", "y", "r"])
            for i in range(len(self.t)):
                writer.writerow([i, 1000 + i * 10, self.u[i], self.y[i], self.r[i]])
        return path

    def test_import_mapping_is_inline_and_retains_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_csv(directory)
            with patch('controllab.ui.signal_lab.tk.Toplevel', side_effect=AssertionError("unexpected window")):
                self.assertTrue(self.lab.open_import(path))
                self.assertEqual(self.lab.import_vars[0].get(), "t_ms")
                self.assertTrue(self.lab.import_vars[4].get())
                self.assertEqual(self.lab.import_vars[5].get(), "u")
                self.assertEqual(self.lab.import_vars[6].get(), "r")
                self.assertEqual(self.lab.import_panel.winfo_manager(), "pack")
                self.assertTrue(self.lab.import_accept())
            self.assertEqual(self.lab.import_panel.winfo_manager(), "")
            self.assertEqual(self.lab.dataset["u"], self.u)
            self.assertEqual(self.lab.dataset["r"], self.r)
            self.assertEqual(self.lab.dataset["t"][0], 0)
            self.assertAlmostEqual(self.lab.dataset["t"][-1], 1)
            self.assertIsNone(self.lab.dataset["truth"])

    def test_mapping_error_and_cancel_leave_data_unchanged(self):
        previous = self.lab.dataset
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_csv(directory)
            self.lab.open_import(path)
            self.lab.import_vars[5].set("missing_column")
            with patch('controllab.ui.signal_lab.messagebox.showerror') as dialog:
                self.assertFalse(self.lab.import_accept())
                self.assertFalse(dialog.called)
            self.assertIs(self.lab.dataset, previous)
            self.assertIn("未导入", self.lab.import_error.get())
            self.assertEqual(self.lab.import_panel.winfo_manager(), "pack")
            self.lab.cancel_import()
            self.assertEqual(self.lab.import_panel.winfo_manager(), "")
            self.assertIs(self.lab.dataset, previous)

    def test_exports_preserve_original_columns_and_optional_metadata(self):
        self.lab.set_data(self.t, self.y, u=self.u, r=self.r, live=True)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "processed.csv"
            with patch('controllab.ui.signal_lab.filedialog.asksaveasfilename', return_value=str(path)):
                self.lab.export_data()
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(list(rows[0]), ["time_s", "raw", "processed", "residual", "u", "r"])
            self.assertEqual(float(rows[-1]["u"]), self.u[-1])
            self.assertEqual(float(rows[-1]["r"]), self.r[-1])
            metadata = json.loads(path.with_suffix(".analysis.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["exported_optional_columns"], ["u", "r"])
            self.assertTrue(metadata["live_snapshot"])
            self.assertIn("非参考真值", metadata["columns"]["r"])

    def test_each_algorithm_handles_live_snapshots_without_widget_rebuild(self):
        self.lab.set_data(self.t, self.y)
        for key, label in ALGORITHMS.items():
            with self.subTest(algorithm=key):
                self.lab.algorithm.set(label)
                self.assertTrue(self.lab.rebuild_parameters())
                self.root.update_idletasks()
                variables = dict(self.lab.values)
                coefficients = {name: var.get() for name, var in variables.items()}
                self.assertTrue(self.lab.set_data(self.t, self.y, u=self.u, r=self.r, live=True))
                self.root.update_idletasks()
                self.assertEqual(self.lab.values, variables)
                self.assertEqual({name: var.get() for name, var in self.lab.values.items()}, coefficients)
                self.assertTrue(all(math.isfinite(value) for value in self.lab.result.processed))

    def test_manual_parameters_survive_algorithm_switch(self):
        exact = "2.123456789012345"
        self.lab.values["cutoff"].set(exact)
        self.assertTrue(self.lab.apply())
        self.lab.algorithm.set(ALGORITHMS["kalman"])
        self.lab.rebuild_parameters()
        self.lab.values["q"].set("0.000123456789")
        self.lab.apply()
        self.lab.algorithm.set(ALGORITHMS["lowpass"])
        self.lab.rebuild_parameters()
        self.assertEqual(float(self.lab.values["cutoff"].get()), float(exact))

    def test_near_nyquist_frequency_survives_full_cache_restore(self):
        for key, parameter in (("lowpass", "cutoff"), ("butterworth", "cutoff"), ("notch", "center")):
            with self.subTest(algorithm=key):
                # Same path used by full experiment restore: cache, algorithm,
                # then a newly imported dataset. Use the accepted core boundary.
                boundary = 100.0 * (0.5 - 1e-8)
                self.lab._parameter_cache[key] = {parameter: boundary}
                self.lab.algorithm.set(ALGORITHMS[key])
                self.lab.set_data(self.t, self.y)
                self.root.update_idletasks()
                self.assertEqual(float(self.lab.values[parameter].get()), boundary)
                self.assertEqual(self.lab.applied_params[parameter], boundary)

    def test_near_nyquist_parameter_json_preserves_exact_coefficient(self):
        self.lab.set_data(self.t, self.y)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "parameters.json"
            boundary = 100.0 * (0.5 - 1e-8)
            path.write_text(json.dumps({"algorithm": "lowpass", "parameters": {"cutoff": boundary}}),
                            encoding="utf-8")
            with patch('controllab.ui.signal_lab.filedialog.askopenfilename', return_value=str(path)), \
                    patch('controllab.ui.signal_lab.messagebox.showerror') as error:
                self.lab.load_parameters()
            self.root.update_idletasks()
            self.assertFalse(error.called)
            self.assertEqual(float(self.lab.values["cutoff"].get()), boundary)
            self.assertEqual(self.lab.applied_params["cutoff"], boundary)

    def test_outside_core_frequency_range_json_is_rejected_without_mutation(self):
        self.lab.set_data(self.t, self.y)
        old_value = self.lab.values["cutoff"].get()
        old_result = self.lab.result
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "parameters.json"
            path.write_text(json.dumps({"algorithm": "lowpass", "parameters": {"cutoff": 49.9999999}}),
                            encoding="utf-8")
            with patch('controllab.ui.signal_lab.filedialog.askopenfilename', return_value=str(path)), \
                    patch('controllab.ui.signal_lab.messagebox.showerror') as error:
                self.lab.load_parameters()
            self.assertTrue(error.called)
            self.assertEqual(self.lab.values["cutoff"].get(), old_value)
            self.assertIs(self.lab.result, old_result)

    def test_valid_zero_polyorder_is_preserved_when_cache_restored(self):
        self.lab._parameter_cache["savgol"] = {"window": 3, "polyorder": 0}
        self.lab.algorithm.set(ALGORITHMS["savgol"])
        self.assertTrue(self.lab.set_data(self.t, self.y))
        self.root.update_idletasks()
        self.assertEqual(float(self.lab.values["window"].get()), 3)
        self.assertEqual(float(self.lab.values["polyorder"].get()), 0)

    def test_offline_algorithms_are_explicit_and_plots_do_not_force_zero(self):
        for key in ("median", "savgol", "detrend"):
            self.assertIn("离线", GUIDANCE[key])
        self.assertFalse(self.lab.time_plot.include_zero)
        self.assertFalse(self.lab.residual_plot.include_zero)
        self.assertEqual(self.events, [])  # Loading a dataset never navigates itself.

    def test_custom_decimal_step_buttons_add_exactly_and_are_at_slider_sides(self):
        self.lab.set_data(self.t, self.y)
        self.lab.auto.set(False)
        self.lab.values["cutoff"].set("1")
        self.assertTrue(self.lab.set_parameter_step("cutoff", "0.1"))
        minus, plus = self.lab.step_buttons["cutoff"]
        self.assertIs(minus.master, self.lab.scales["cutoff"].master)
        self.assertIs(plus.master, self.lab.scales["cutoff"].master)
        self.assertEqual(minus.pack_info()["side"], "left")
        self.assertEqual(plus.pack_info()["side"], "right")
        for _ in range(10):
            plus.invoke()
        self.assertEqual(self.lab.values["cutoff"].get(), "2")
        for _ in range(10):
            minus.invoke()
        self.assertEqual(self.lab.values["cutoff"].get(), "1")
        self.root.update_idletasks()
        self.assertEqual(self.lab.values["cutoff"].get(), "1")

    def test_odd_window_step_and_integer_degree_keep_algorithm_constraints(self):
        self.lab.set_data(self.t, self.y)
        self.lab.auto.set(False)
        self.lab.algorithm.set(ALGORITHMS["median"])
        self.lab.rebuild_parameters()
        self.lab.values["window"].set("5")
        self.assertEqual(self.lab.step_values["window"].get(), "2")
        self.assertTrue(self.lab.adjust_parameter("window", 1))
        self.assertEqual(self.lab.values["window"].get(), "7")
        self.assertFalse(self.lab.set_parameter_step("window", "1"))
        self.assertEqual(self.lab.step_values["window"].get(), "2")
        self.lab.step_values["window"].set("0.5")
        self.assertFalse(self.lab.adjust_parameter("window", 1))
        self.assertEqual(self.lab.values["window"].get(), "7")
        self.lab.algorithm.set(ALGORITHMS["detrend"])
        self.lab.rebuild_parameters()
        self.lab.values["degree"].set("0")
        self.assertFalse(self.lab.adjust_parameter("degree", -1))
        self.assertEqual(self.lab.values["degree"].get(), "0")
        self.assertTrue(self.lab.adjust_parameter("degree", 1))
        self.assertEqual(self.lab.values["degree"].get(), "1")

    def test_q_zero_is_valid_and_variance_steps_are_additive(self):
        self.lab.algorithm.set(ALGORITHMS["kalman"])
        self.lab.rebuild_parameters()
        self.lab.values["q"].set("0")
        self.assertTrue(self.lab.set_parameter_step("q", "0.001"))
        self.assertTrue(self.lab.adjust_parameter("q", 1))
        self.assertEqual(self.lab.values["q"].get(), "0.001")
        self.assertTrue(self.lab.adjust_parameter("q", -1))
        self.assertEqual(self.lab.values["q"].get(), "0")
        self.lab.values["r"].set("0.1")
        self.assertTrue(self.lab.set_parameter_step("r", "0.01"))
        self.assertTrue(self.lab.adjust_parameter("r", 1))
        self.assertEqual(self.lab.values["r"].get(), "0.11")
        self.assertEqual(self.lab.applied_params["q"], 0)
        self.assertEqual(self.lab.applied_params["r"], 0.11)

    def test_invalid_step_current_or_boundary_leaves_value_and_result_unchanged(self):
        self.lab.set_data(self.t, self.y)
        self.lab.values["cutoff"].set(str(100 * (0.5 - 1e-8)))
        self.assertTrue(self.lab.apply())
        previous = self.lab.values["cutoff"].get()
        result = self.lab.result
        self.assertFalse(self.lab.adjust_parameter("cutoff", 1))
        self.assertEqual(self.lab.values["cutoff"].get(), previous)
        self.assertIs(self.lab.result, result)
        for step in ("0", "-1", "NaN", "abc"):
            self.lab.step_values["cutoff"].set(step)
            self.assertFalse(self.lab.adjust_parameter("cutoff", -1))
            self.assertEqual(self.lab.values["cutoff"].get(), previous)
            self.assertIs(self.lab.result, result)
        self.lab.step_values["cutoff"].set("0.1")
        self.lab.values["cutoff"].set("-1")
        self.assertFalse(self.lab.adjust_parameter("cutoff", 1))
        self.assertEqual(self.lab.values["cutoff"].get(), "-1")

    def test_step_cache_survives_algorithm_switch_and_live_snapshot(self):
        self.lab.set_data(self.t, self.y)
        self.assertTrue(self.lab.set_parameter_step("cutoff", "0.125"))
        self.lab.algorithm.set(ALGORITHMS["kalman"])
        self.lab.rebuild_parameters()
        self.lab.set_parameter_step("q", "0.00001")
        self.lab.algorithm.set(ALGORITHMS["lowpass"])
        self.lab.rebuild_parameters()
        self.assertEqual(self.lab.step_values["cutoff"].get(), "0.125")
        step_var = self.lab.step_values["cutoff"]
        self.lab.set_data(self.t, self.y, u=self.u, r=self.r, live=True)
        self.root.update_idletasks()
        self.assertIs(self.lab.step_values["cutoff"], step_var)
        self.assertEqual(step_var.get(), "0.125")
        self.assertTrue(self.lab.scales["cutoff"].bind("<Left>"))
        self.lab.auto.set(False)
        self.lab.values["cutoff"].set("1")
        self.assertEqual(self.lab._step_key("cutoff", 1), "break")
        self.assertEqual(self.lab.values["cutoff"].get(), "1.125")


if __name__ == "__main__":
    unittest.main(verbosity=2)
