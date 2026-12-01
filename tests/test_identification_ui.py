"""Single-window model comparison and asynchronous identification workflows."""
import copy
import csv
import gc
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controllab.core.control_core import Config, MODELS
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.identification_ui import IdentificationPanel
from controllab.core.model_identification import identify_model
from controllab.ui.plot_widget import Plot


def pump(root, predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        root.update()
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise AssertionError("Identification exceeded its bounded timeout")
        time.sleep(0.005)


class IdentificationUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        apply_styles(cls.root, "Microsoft YaHei UI")
        cls.errors = []
        cls.root.report_callback_exception = lambda kind, value, trace: cls.errors.append(f"{kind.__name__}: {value}")

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()
        if cls.errors:
            raise AssertionError(cls.errors)

    def setUp(self):
        self.transfers = []
        self.status = tk.StringVar(master=self.root)
        self.panel = IdentificationPanel(self.root, Plot, PALETTE, "Microsoft YaHei UI", self.status,
            lambda result, record, processed: self.transfers.append((result, record, processed)) or True,
            lambda: None, on_tuning=lambda: None)
        self.panel.load_demo()

    def tearDown(self):
        self.panel.shutdown()
        self.panel.destroy()
        del self.panel
        self.root.update_idletasks()
        # Finalize dead Tk variables on their owning thread before another worker runs.
        gc.collect()
        self.assertEqual(self.errors, [])

    def synthetic_result(self, kind="second", transferable=True, ambiguous=False):
        count = len(self.panel.dataset["t"])
        candidates = [{"model_kind": model, "label": label, "gain": 1.4,
            "tau": .32 if model in ("first", "position") else None,
            "wn": 4.0 if model == "second" else None,
            "zeta": .4 if model == "second" else None, "delay": .04,
            "train_rmse": .01, "validation_rmse": .02, "validation_r2": .99,
            "transferable": model == kind and transferable,
            "rejection_reason": "" if model == kind and transferable else "验证回放误差较大"}
            for model, label in MODELS.items()]
        return SimpleNamespace(model_kind=kind, gain=1.4, tau=.32 if kind in ("first", "position") else None,
            wn=4.0 if kind == "second" else None, zeta=.4 if kind == "second" else None,
            delay=.04, offset=.35, a=None, b=None, transferable=transferable,
            fit_y=list(self.panel.dataset["signal"]), one_step_y=list(self.panel.dataset["signal"]),
            recommended_config=asdict(Config(model=kind, controller="lqr", dt=.02)),
            candidates=candidates, explanation="使用留出段比较模型，需要另一组记录复核。",
            stats={"method": "auto", "train_rmse": .01, "validation_rmse": .02,
                   "validation_r2": .99, "dt": .02, "ambiguous": ambiguous,
                   "rejection_reasons": [] if transferable else ["验证输入变化不足"],
                   "offset_semantics": "输出偏置作为增量零点；初始变化率另外传递。"})

    def accept(self, result):
        record = self.panel.selected_data()
        self.panel.accept_result(self.panel._generation, record, result, None)
        self.root.update_idletasks()

    def test_default_auto_and_existing_methods_are_available_without_extra_window(self):
        self.assertEqual(self.panel.method.get(), self.panel.METHODS["auto"])
        self.assertEqual(set(self.panel.METHODS), {"step_63", "step_peak", "step", "arx", "auto"})
        self.assertEqual([self.panel.notebook.tab(tab, "text") for tab in self.panel.notebook.tabs()],
                         ["电机模型", "实验输入规划", "阶跃与回放", "实测 Bode", "独立记录复验", "模型详情"])
        self.assertEqual(str(self.panel.transfer_button.cget("state")), "disabled")
        self.assertTrue(self.panel.candidate_table.cget("yscrollcommand"))
        self.assertTrue(self.panel.candidate_table.cget("xscrollcommand"))
        with patch("tkinter.Toplevel", side_effect=AssertionError("unexpected window")):
            self.accept(self.synthetic_result())

    def test_nonfirst_model_parameters_recommendation_and_apply_callback(self):
        for kind in ("second", "position", "double"):
            with self.subTest(model=kind):
                result = self.synthetic_result(kind)
                self.accept(result)
                self.assertEqual(len(self.panel.candidate_table.get_children()), 4)
                self.assertIn(MODELS[kind], self.panel.recommendation.get())
                self.assertIn("LQR", self.panel.recommendation.get())
                self.assertEqual(str(self.panel.transfer_button.cget("state")), "normal")
                self.assertEqual(str(self.panel.auto_button.cget("state")), "disabled")
                self.assertTrue(self.panel.transfer())
                self.assertIs(self.transfers[-1][0], result)
                self.assertEqual(len(self.transfers[-1][1]["t"]), len(self.panel.dataset["t"]))
        self.assertIn("ωn", self.panel.model_parameters(self.synthetic_result("second")))
        self.assertNotIn("τ", self.panel.model_parameters(self.synthetic_result("double")))

    def test_ambiguous_or_rejected_models_show_reason_and_cannot_apply(self):
        for result in (self.synthetic_result(ambiguous=True), self.synthetic_result(transferable=False)):
            self.accept(result)
            self.assertFalse(self.panel.transfer())
            self.assertEqual(str(self.panel.transfer_button.cget("state")), "disabled")
            self.assertIn("不能直接应用", self.panel.application_note.get())
            self.assertEqual(self.transfers, [])
        self.assertIn("输入变化不足", self.panel.application_note.get())

    def test_candidate_selection_displays_full_reason_and_condition_changes_clear_stale_fit(self):
        self.accept(self.synthetic_result())
        self.panel.candidate_table.selection_set("0")
        self.panel.show_candidate()
        self.assertIn("验证回放误差较大", self.panel.detail_text.get("1.0", "end"))
        self.panel.max_delay.set("not a number")
        self.assertIsNone(self.panel.result)
        self.assertIsNone(self.panel.fit_data)
        self.assertEqual(self.panel.candidate_table.get_children(), ())
        self.assertFalse(self.panel.fit())
        self.assertFalse(self.panel.transfer())
        self.assertEqual(len(self.panel.output_plot.series), 1)

    def test_missing_input_and_short_auto_interval_are_actionable_errors(self):
        record = copy.deepcopy(self.panel.dataset)
        record["u"] = None
        self.panel.set_data(record)
        self.assertFalse(self.panel.fit())
        self.assertIn("实际施加输入 u", self.panel.note.get())
        self.panel.load_demo()
        self.panel.end.set(str(self.panel.dataset["t"][39]))
        self.assertFalse(self.panel.fit())
        self.assertIn("60", self.panel.note.get())
        self.assertIsNone(self.panel.result)

    def test_cancel_discards_late_worker_and_bounds_concurrency(self):
        result = self.synthetic_result()
        entered, release = threading.Event(), threading.Event()
        def compute(*args, **kwargs):
            entered.set()
            release.wait(3)
            return result  # Ignores token deliberately: UI must reject late result.
        with patch('controllab.ui.identification_ui.identify_model', side_effect=compute) as worker:
            self.assertTrue(self.panel.fit(background=True))
            self.assertTrue(entered.wait(1))
            self.assertFalse(self.panel.fit(background=True))
            try:
                self.panel.cancel()
                self.root.update()
                self.assertIsNone(self.panel.result)
                self.assertEqual(worker.call_count, 1)
            finally:
                release.set()
            pump(self.root, lambda: self.panel._fit_thread is None)
        self.assertIsNone(self.panel.result)
        self.assertIsNone(self.panel.fit_data)
        self.assertFalse(self.panel.transfer())
        self.assertTrue(self.panel._fit_cancel.is_set())

    def test_textbook_peak_demo_marks_the_sample_and_exports_free_replay(self):
        self.assertTrue(self.panel.load_step_demo("step_peak"))
        pump(self.root, lambda: self.panel._fit_thread is None)
        self.assertIn("整段回放 RMSE", self.panel.scores.get())
        self.assertEqual(self.panel.output_plot.series[-1][0], "响应首峰")
        self.assertTrue(self.panel.transfer())
        self.assertEqual(self.transfers[-1][0].model_kind, "second")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "peak.json"
            with patch("controllab.ui.identification_ui.filedialog.asksaveasfilename", return_value=str(path)):
                self.panel.export()
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["stats"]["method"], "step_peak")
            with path.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(next(csv.reader(stream)), ["time_s", "u", "y", "model_y"])

    def test_sweep_plot_comes_from_current_record_and_clears_after_interval_change(self):
        self.panel.load_sweep_demo()
        bode = self.panel.frequency_panel
        pump(self.root, lambda: bool(bode.magnitude.series))
        self.assertEqual(self.panel.notebook.select(), str(self.panel.frequency_pane))
        self.assertEqual(bode.magnitude.series[0][0], "扫频 Y/U")
        self.assertLess(bode.phase.series[0][3][-1], -60)
        self.panel.start.set("1.2")
        self.assertEqual(bode.magnitude.series, [])
        self.assertEqual(bode.phase.series, [])

    def test_real_auto_comparison_populates_four_candidates(self):
        self.assertTrue(self.panel.fit(background=True))
        pump(self.root, lambda: self.panel._fit_thread is None, timeout=45)
        self.assertIsNotNone(self.panel.result, self.panel.note.get())
        self.assertEqual(self.panel.result.stats["method"], "auto")
        self.assertEqual({item["model_kind"] for item in self.panel.result.candidates}, set(MODELS))
        self.assertEqual(len(self.panel.candidate_table.get_children()), 4)
        self.assertEqual(len(self.panel.result.fit_y), len(self.panel.dataset["t"]))

    def test_explicit_legacy_arx_still_fits_and_exports_matching_replay(self):
        self.panel.method.set(self.panel.METHODS["arx"])
        self.assertTrue(self.panel.fit(), self.panel.note.get())
        self.assertEqual(self.panel.result.stats["method"], "arx")
        self.assertAlmostEqual(self.panel.result.gain, 1.4, places=8)
        self.assertEqual(str(self.panel.auto_button.cget("state")), "normal")
        workspace = Path(__file__).resolve().parents[1] / "verification"
        workspace.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=workspace, prefix="identification_ui_") as directory:
            path = Path(directory) / "fit.json"
            with patch('controllab.ui.identification_ui.filedialog.asksaveasfilename', return_value=str(path)):
                self.panel.export()
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["stats"]["method"], "arx")
            with path.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), len(self.panel.fit_data["t"]))
            self.assertAlmostEqual(float(rows[-1]["model_y"]), self.panel.result.fit_y[-1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
