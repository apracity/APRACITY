"""Real application checks for parameter editing and reviewed recommendations.

The application stays withdrawn. Physical serial access is prohibited throughout
the suite; only the built-in input/output example is used.
"""
import copy
from contextlib import ExitStack
from dataclasses import asdict
import json
from pathlib import Path
import threading
import tempfile
import time
import unittest
from unittest.mock import patch

from controllab.app import App, ROOT
from controllab.core.control_core import Config, CONTROLLERS
from controllab.core.data_analysis import ALGORITHMS


def pump(app, predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        app.update()
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise AssertionError("Application action exceeded its bounded timeout")
        time.sleep(0.005)


class ParameterTuningUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = ExitStack()
        cls.patches.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        cls.hardware = cls.patches.enter_context(patch('controllab.ui.debug_ui.SerialReceiver',
            side_effect=AssertionError("A test attempted to open physical serial hardware")))
        cls.patches.enter_context(patch.object(App, "reveal", lambda app: app.withdraw()))
        cls.app, cls.errors = App(), []
        cls.app.report_callback_exception = lambda kind, value, trace: cls.errors.append(f"{kind.__name__}: {value}")
        pump(cls.app, lambda: cls.app.trace is not None)

    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for attribute in ("_startup_id", "_sim_poll_id", "_usage_poll_id"):
            token = getattr(app, attribute, None)
            if token is not None:
                app.after_cancel(token)
        app.tuning_panel.shutdown()
        app.review_panel.shutdown()
        app.signal_lab.shutdown()
        app.identification.shutdown()
        app.debug_panel.shutdown()
        app.destroy()
        cls.patches.close()
        if cls.errors:
            raise AssertionError(cls.errors)

    def setUp(self):
        app, panel = self.app, self.app.tuning_panel
        panel.cancel()
        pump(app, lambda: panel._worker is None and app._sim_thread is None and app._sim_waiting is None)
        app.auto.set(False)
        app.cancel_simulation()
        app._tuning_undo = None
        app.baseline, app.model_context, app._identified_signature = None, "", None
        app.set_config(Config(kp=0.15, ki=0.05, kd=0))
        self.assertTrue(app.run())
        app.identification.clear()
        app.signal_lab.auto.set(False)
        app.signal_lab.algorithm.set(ALGORITHMS["lowpass"])
        app.signal_lab.load_demo()
        panel.goal.set(panel.GOALS["balanced"])
        panel.undo_button.configure(state="disabled")
        app.show_page("signal")
        self.app.usage_guide.topic.set("跟随当前页面")
        app.update()

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.hardware.assert_not_called()

    def fitted_source(self):
        app = self.app
        app.identification.load_demo()
        app.identification.method.set(app.identification.METHODS["arx"])
        self.assertTrue(app.identification.fit())
        self.assertTrue(app.identification.result.transferable)
        app.open_auto_tuning()
        return app.identification.result

    def recommendation(self):
        self.fitted_source()
        panel = self.app.tuning_panel
        self.assertTrue(panel.start())
        pump(self.app, lambda: panel._worker is None)
        self.assertIsNotNone(panel.result, panel.note.get())
        return panel.result

    def test_01_manual_parameter_buttons_keyboard_and_custom_decimal_steps(self):
        app = self.app
        app.variables["kp"].set("1")
        app.field_steps["kp"].set("0.1")
        minus, plus = app.field_adjusters["kp"]
        for _ in range(10):
            plus.invoke()
        self.assertEqual(app.variables["kp"].get(), "2")
        self.assertEqual(app.step_key("kp", -1), "break")
        self.assertEqual(app.variables["kp"].get(), "1.9")
        app.field_steps["kp"].set("0.025")
        minus.invoke()
        self.assertEqual(app.variables["kp"].get(), "1.875")
        self.assertTrue(app.entries["kp"].bind("<Up>"))
        self.assertTrue(app.entries["kp"].bind("<Down>"))
        self.assertIsNone(app.pending)

    def test_02_unrelated_fields_and_invalid_steps_cannot_change_values(self):
        app = self.app
        self.assertEqual(str(app.entries["wn"].cget("state")), "disabled")
        old = app.variables["wn"].get()
        app.field_adjusters["wn"][1].invoke()
        self.assertFalse(app.adjust_field("wn", 1))
        self.assertEqual(app.variables["wn"].get(), old)
        for bad in ("0", "-1", "NaN", "oops"):
            app.field_steps["kp"].set(bad)
            previous = app.variables["kp"].get()
            self.assertFalse(app.adjust_field("kp", 1))
            self.assertEqual(app.variables["kp"].get(), previous)
        app.variables["kp"].set("10000")
        app.field_steps["kp"].set("0.1")
        self.assertFalse(app.adjust_field("kp", 1))
        self.assertEqual(app.variables["kp"].get(), "10000")

    def test_03_mpc_horizon_step_requires_an_integer_and_respects_bounds(self):
        app = self.app
        app.variables["controller"].set(CONTROLLERS["mpc"])
        app.selection_changed("controller")
        app.variables["horizon"].set("20")
        app.field_steps["horizon"].set("1")
        self.assertTrue(app.adjust_field("horizon", 1))
        self.assertEqual(app.variables["horizon"].get(), "21")
        app.field_steps["horizon"].set("0.5")
        self.assertFalse(app.adjust_field("horizon", 1))
        self.assertEqual(app.variables["horizon"].get(), "21")
        app.variables["horizon"].set("60")
        app.field_steps["horizon"].set("1")
        self.assertFalse(app.adjust_field("horizon", 1))
        self.assertEqual(app.variables["horizon"].get(), "60")

    def test_04_usage_sidebar_and_context_cards_execute_real_actions(self):
        app = self.app
        self.assertEqual(list(app.nav_buttons), ["debug", "signal", "data", "sim", "review", "help"])
        app.guide_action("load_id_demo")
        app.identification.method.set(app.identification.METHODS["arx"])
        self.assertEqual(app.current_page, "data")
        app.show_usage()
        self.assertEqual(app.current_page, "help")
        self.assertEqual(app.usage_guide.content.title, "模型辨识")
        self.assertTrue(app.usage_guide.content.steps[1].enabled)
        with patch("tkinter.Toplevel", side_effect=AssertionError("unexpected window")):
            app.usage_guide.invoke_step(1)
            pump(app, lambda: app.identification._fit_thread is None)
        self.assertIsNotNone(app.identification.result)
        app.usage_guide.update_context("data", app.usage_context())
        self.assertTrue(app.usage_guide.content.steps[2].enabled)
        app.usage_guide.invoke_step(2)
        self.assertEqual(app.current_page, "sim")
        pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
        self.assertAlmostEqual(app.get_config().gain, 1.4, places=8)

    def test_05_real_recommendation_is_reviewable_without_changing_config(self):
        before = asdict(self.app.get_config())
        result = self.recommendation()
        self.assertEqual(asdict(self.app.get_config()), before)
        self.assertGreater(result.tested_count, 1)
        self.assertIsNotNone(result.before_score)
        self.assertLessEqual(result.after_score, result.before_score + 1e-12)
        self.assertTrue(self.app.tuning_panel.response_plot.series)
        self.assertTrue(self.app.tuning_panel.control_plot.series)
        self.assertGreaterEqual(len(self.app.tuning_panel.table.get_children()), 4)
        self.assertEqual(str(self.app.tuning_panel.apply_button.cget("state")), "normal")

    def test_06_apply_compares_baseline_and_undo_restores_original_config(self):
        before = asdict(self.app.get_config())
        result = self.recommendation()
        self.assertTrue(self.app.tuning_panel.apply_recommendation())
        self.assertEqual(asdict(self.app.get_config()), asdict(result.config))
        self.assertIsNotNone(self.app.baseline)
        self.assertEqual(self.app.baseline[0].y, result.baseline.y)
        self.assertEqual(self.app.trace.y, result.recommended.y)
        self.assertIn("仅采用到本地仿真", self.app.model_context)
        self.app.tuning_panel.undo()
        pump(self.app, lambda: self.app._sim_thread is None and self.app._sim_waiting is None)
        self.assertEqual(asdict(self.app.get_config()), before)
        self.assertIsNone(self.app.baseline)
        self.assertIsNone(self.app._tuning_undo)
        self.assertEqual(str(self.app.tuning_panel.apply_button.cget("state")), "normal")
        self.assertTrue(self.app.tuning_panel.apply_recommendation())
        self.assertEqual(asdict(self.app.get_config()), asdict(result.config))
        self.app.tuning_panel.undo()
        pump(self.app, lambda: self.app._sim_thread is None and self.app._sim_waiting is None)
        self.assertEqual(asdict(self.app.get_config()), before)

    def test_07_goal_model_and_input_conditions_invalidate_recommendations(self):
        for change in ("goal", "model", "input_limit"):
            with self.subTest(change=change):
                self.recommendation()
                panel = self.app.tuning_panel
                if change == "goal":
                    panel.goal.set(panel.GOALS["smooth"])
                elif change == "model":
                    self.app.variables["gain"].set("1.5")
                else:
                    panel.limit.set("2.5")
                panel.refresh_source()
                self.assertIsNone(panel.result)
                self.assertFalse(panel.apply_recommendation())
                self.assertEqual(str(panel.apply_button.cget("state")), "disabled")

    def test_08_cancel_discards_late_worker_result_without_parameter_changes(self):
        result = self.recommendation()
        panel = self.app.tuning_panel
        before = asdict(self.app.get_config())
        entered, release = threading.Event(), threading.Event()
        def delayed_result(*args, **kwargs):
            entered.set()
            release.wait(3)
            return result  # Deliberately ignore cancellation to test the UI guard.
        with patch('controllab.core.auto_tuning.recommend_controller', side_effect=delayed_result):
            self.assertTrue(panel.start())
            self.assertTrue(entered.wait(1))
            try:
                panel.cancel()
                self.app.status.set("UI still responds during cancellation")
                self.app.update()
                self.assertIsNone(panel.result)
            finally:
                release.set()
            pump(self.app, lambda: panel._worker is None)
        self.assertIsNone(panel.result)
        self.assertFalse(panel.apply_recommendation())
        self.assertEqual(asdict(self.app.get_config()), before)

    def test_09_missing_or_processed_data_never_recommends_automatically(self):
        before = asdict(self.app.get_config())
        self.assertFalse(self.app.tuning_panel.start())
        self.assertIsNone(self.app.tuning_panel._worker)
        self.fitted_source()
        self.app.identification.processed.set(True)
        self.assertFalse(self.app.tuning_panel.start())
        self.assertIn("原始 y", self.app.tuning_panel.note.get())
        self.assertIsNone(self.app.tuning_panel._worker)
        self.assertEqual(asdict(self.app.get_config()), before)

    def test_10_bad_model_quality_cannot_produce_adoptable_parameters(self):
        before = asdict(self.app.get_config())
        model = copy.deepcopy(self.fitted_source())
        model.transferable = False
        model.stats["quality_good"] = False
        self.app.identification.result = model
        self.assertTrue(self.app.tuning_panel.start())
        pump(self.app, lambda: self.app.tuning_panel._worker is None)
        self.assertIsNone(self.app.tuning_panel.result)
        self.assertFalse(self.app.tuning_panel.apply_recommendation())
        self.assertEqual(asdict(self.app.get_config()), before)

    def test_11_full_guided_example_runs_real_data_to_reviewable_tuning(self):
        before = asdict(self.app.get_config())
        with patch("tkinter.Toplevel", side_effect=AssertionError("unexpected window")):
            self.assertTrue(self.app.run_guided_example())
            pump(self.app, lambda: self.app.tuning_panel._worker is None)
        self.assertEqual(self.app.current_page, "sim")
        self.assertEqual(str(self.app.control_tabs.select()), str(self.app.tuning_page))
        self.assertIsNotNone(self.app.tuning_panel.result, self.app.tuning_panel.note.get())
        self.assertIsNotNone(self.app.signal_lab.dataset["u"])
        self.assertIsNone(self.app.signal_lab.dataset["truth"])
        self.assertAlmostEqual(self.app.identification.result.gain, 1.4, places=8)
        self.assertAlmostEqual(self.app.identification.result.tau, 0.32, places=8)
        self.assertEqual(asdict(self.app.get_config()), before)

    def test_12_custom_control_and_signal_steps_save_and_load_exactly(self):
        app, lab = self.app, self.app.signal_lab
        app.field_steps["kp"].set("0.025")
        self.assertTrue(lab.set_parameter_step("cutoff", "0.02"))
        workspace = ROOT / "verification"
        workspace.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=workspace, prefix="step_preferences_") as directory:
            path = Path(directory) / "steps.json"
            app.save_step_preferences(path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["control"]["kp"], "0.025")
            self.assertEqual(saved["signal"]["lowpass"]["cutoff"], "0.02")
            app.field_steps["kp"].set("0.5")
            self.assertTrue(lab.set_parameter_step("cutoff", "0.5"))
            self.assertTrue(app.load_step_preferences(path))
        self.assertEqual(app.field_steps["kp"].get(), "0.025")
        self.assertEqual(lab.step_values["cutoff"].get(), "0.02")
        self.assertEqual(lab._step_cache["lowpass"]["cutoff"], "0.02")

    def test_13_malformed_preferences_keep_existing_values_and_cache(self):
        app, lab = self.app, self.app.signal_lab
        app.field_steps["kp"].set("0.025")
        lab.set_parameter_step("cutoff", "0.02")
        before_control = {key: var.get() for key, var in app.field_steps.items()}
        before_signal = {key: var.get() for key, var in lab.step_values.items()}
        before_cache = copy.deepcopy(lab._step_cache)
        with tempfile.TemporaryDirectory(dir=ROOT / "verification", prefix="step_preferences_") as directory:
            path = Path(directory) / "steps.json"
            for malformed in ("not JSON", "[]", '{"control": []}', '{"signal": "wrong"}'):
                with self.subTest(malformed=malformed):
                    path.write_text(malformed, encoding="utf-8")
                    self.assertFalse(app.load_step_preferences(path))
                    self.assertEqual({key: var.get() for key, var in app.field_steps.items()}, before_control)
                    self.assertEqual({key: var.get() for key, var in lab.step_values.items()}, before_signal)
                    self.assertEqual(lab._step_cache, before_cache)

    def test_14_odd_window_invalid_preference_is_ignored_and_valid_step_restored(self):
        app, lab = self.app, self.app.signal_lab
        lab.algorithm.set(ALGORITHMS["median"])
        lab.rebuild_parameters()
        lab.set_parameter_step("window", "4")
        cleaned = app.clean_step_preferences({"control": {"horizon": "0.5"},
                                             "signal": {"median": {"window": "1"}}})
        self.assertNotIn("horizon", cleaned["control"])
        self.assertNotIn("median", cleaned["signal"])
        with tempfile.TemporaryDirectory(dir=ROOT / "verification", prefix="step_preferences_") as directory:
            path = Path(directory) / "steps.json"
            path.write_text(json.dumps({"signal": {"median": {"window": "1"}}}), encoding="utf-8")
            self.assertTrue(app.load_step_preferences(path))
            self.assertEqual(lab.step_values["window"].get(), "4")
            path.write_text(json.dumps({"signal": {"median": {"window": "2"}}}), encoding="utf-8")
            self.assertTrue(app.load_step_preferences(path))
        self.assertEqual(lab.step_values["window"].get(), "2")
        self.assertEqual(lab._step_cache["median"]["window"], "2")


if __name__ == "__main__":
    unittest.main(verbosity=2)
