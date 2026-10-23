"""Actual hidden Tk App integration. Physical COM access is prohibited."""

import copy
import json
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from controllab.app import App, ROOT
from controllab.core.control_core import Config
from controllab.core.data_analysis import ALGORITHMS
from controllab.io.experiment_state import load_project, save_project
from controllab.core.response_review import compare_recording
from tests.test_response_review import refinement_fixture


def pump(app, predicate, timeout=12):
    deadline = time.monotonic()+timeout
    while True:
        app.update()
        if predicate():
            return
        if time.monotonic() > deadline:
            raise AssertionError("复盘界面操作超过有界等待时限")
        time.sleep(.005)


class ClosedLoopUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = ExitStack()
        cls.patches.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        cls.hardware = cls.patches.enter_context(patch('controllab.ui.debug_ui.SerialReceiver',
            side_effect=AssertionError("禁止测试访问真实 COM 设备")))
        cls.patches.enter_context(patch('controllab.io.serial_transport.SerialReceiver',
            side_effect=AssertionError("禁止测试访问真实串口")))
        cls.patches.enter_context(patch.object(App, "reveal", lambda app: app.withdraw()))
        cls.patches.enter_context(patch.object(App, "load_step_preferences", return_value=False))
        cls.app, cls.errors = App(), []
        cls.app.report_callback_exception = lambda kind, value, trace: cls.errors.append(f"{kind.__name__}: {value}")
        # Do not run a persisted user MPC/auto-model configuration during startup.
        if cls.app._startup_id:
            cls.app.after_cancel(cls.app._startup_id)
            cls.app._startup_id = None
        cls.app.auto.set(False)
        cls.app.set_config(Config())
        cls.app.run()
        cls.base_config, cls.base_record = refinement_fixture()

    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for name in ("pending", "_startup_id", "_sim_poll_id", "_usage_poll_id"):
            token = getattr(app, name, None)
            if token is not None:
                app.after_cancel(token)
        for panel in (app.review_panel, app.tuning_panel, app.signal_lab, app.identification, app.debug_panel):
            panel.shutdown()
        for worker in (app.review_panel._worker, app.tuning_panel._worker, app._sim_thread):
            if worker is not None:
                worker.join(3)
        app.destroy()
        cls.patches.close()
        if cls.errors:
            raise AssertionError(cls.errors)

    def setUp(self):
        app, panel = self.app, self.app.review_panel
        panel.cancel()
        app.cancel_simulation()
        pump(app, lambda: panel._worker is None and app._sim_thread is None and app._sim_waiting is None)
        app.auto.set(False)
        app.signal_lab.auto.set(False)
        app.signal_lab.algorithm.set(ALGORITHMS["raw"])
        app.identification.clear()
        app.model_context, app._identified_signature, app._model_offset = "", None, 0.
        app.set_config(copy.deepcopy(self.base_config))
        panel.restore_state(None)
        panel.confirmed.set(False)
        app.show_page("review")

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.hardware.assert_not_called()

    def load_record(self):
        record, lab = copy.deepcopy(self.base_record), self.app.signal_lab
        lab.set_data(record["t"], record["y"], name="独立实测闭环记录", u=record["u"], r=record["r"])
        self.assertTrue(self.app.review_panel.use_current_recording())
        return record

    def setup_review(self, confirmed=True):
        self.load_record()
        panel = self.app.review_panel
        panel.register_config(self.base_config, offset=.3, confirmed=confirmed)
        return panel

    def finish(self, panel):
        pump(self.app, lambda: panel._worker is None)

    def test_missing_r_or_u_and_bad_arrays_preserve_previous_record(self):
        self.load_record()
        panel = self.app.review_panel
        original = copy.deepcopy(panel.record)
        for omitted in ("u", "r"):
            bad = copy.deepcopy(self.app.signal_lab.dataset)
            bad[omitted] = None
            self.assertFalse(panel.set_recording(bad))
            self.assertEqual(panel.record, original)
            self.assertIn("缺少", panel.note.get())
        for key in ("u", "r", "signal", "t"):
            bad = copy.deepcopy(self.app.signal_lab.dataset)
            bad[key] = bad[key][:-1]
            self.assertFalse(panel.set_recording(bad))
            self.assertEqual(panel.record, original)

    def test_registered_configuration_is_an_independent_snapshot(self):
        self.load_record()
        app, panel = self.app, self.app.review_panel
        app.set_config(self.base_config)
        self.assertTrue(app.register_deployed_config())
        registered = asdict(panel.deployed_config)
        self.assertEqual(registered, asdict(self.base_config))
        self.assertFalse(panel.confirmed.get())
        app.variables["kp"].set("9")
        self.assertEqual(asdict(panel.deployed_config), registered)
        changed = replace(self.base_config, kp=.7)
        panel.register_config(changed, offset=.3, confirmed=True)
        changed.kp = 8
        self.assertEqual(panel.deployed_config.kp, .7)
        self.assertEqual(float(panel.offset.get()), .3)

    def test_compare_async_keeps_control_config_unchanged_and_renders_original_record(self):
        panel = self.setup_review(confirmed=False)
        before_config = asdict(self.app.get_config())
        before_record = copy.deepcopy(panel.record)
        self.assertTrue(panel.start("compare"))
        self.finish(panel)
        self.assertIsNotNone(panel.result, panel.note.get())
        self.assertEqual(panel.result.real_y, before_record["y"])
        self.assertEqual(panel.result.real_u, before_record["u"])
        self.assertEqual(panel.result.r, before_record["r"])
        self.assertEqual(asdict(self.app.get_config()), before_config)
        self.assertIsNone(panel.refinement)
        self.assertEqual(len(panel.output_plot.series), 3)
        self.assertEqual(len(panel.control_plot.series), 2)
        self.assertEqual(len(panel.error_plot.series), 1)
        self.assertGreater(len(panel.table.get_children()), 5)
        self.assertEqual(str(panel.apply_button.cget("state")), "disabled")
        self.assertTrue(any("未确认" in value for value in panel.result.warnings))

    def test_refine_requires_confirmation_then_produces_counterfactual_candidates(self):
        panel = self.setup_review(confirmed=False)
        self.assertFalse(panel.start("refine"))
        self.assertIsNone(panel._worker)
        self.assertIn("确认", panel.note.get())
        panel.confirmed.set(True)
        before = asdict(self.app.get_config())
        self.assertTrue(panel.start("refine"))
        self.finish(panel)
        self.assertIsNotNone(panel.refinement, panel.note.get())
        self.assertEqual(panel.refinement.status, "recommended", panel.refinement.reason)
        self.assertEqual(asdict(self.app.get_config()), before)
        self.assertLess(panel.refinement.score_after, panel.refinement.score_before)
        self.assertEqual(len(panel.output_plot.series), 4)
        self.assertEqual(str(panel.apply_button.cget("state")), "normal")
        self.assertIn("候选参数", str(panel.output_plot.series))

    def test_stale_result_after_cancel_or_changed_offset_cannot_be_displayed_or_applied(self):
        for operation in ("cancel", "offset"):
            panel = self.setup_review()
            old_config = asdict(self.app.get_config())
            entered, release = threading.Event(), threading.Event()
            result = compare_recording(panel.record["t"], panel.record["r"], panel.record["y"], panel.record["u"],
                                       panel.deployed_config, offset=.3)
            def delayed(*args, **kwargs):
                entered.set()
                if not release.wait(3):
                    raise AssertionError("测试释放超时")
                return result  # Ignore token deliberately: UI must reject late results.
            with self.subTest(operation=operation), patch('controllab.core.response_review.compare_recording', side_effect=delayed):
                self.assertTrue(panel.start("compare"))
                self.assertTrue(entered.wait(1))
                try:
                    if operation == "cancel":
                        panel.cancel()
                    else:
                        panel.offset.set(".4")
                    self.app.update()
                    self.assertIsNone(panel.result)
                finally:
                    release.set()
                self.finish(panel)
            self.assertIsNone(panel.result)
            self.assertFalse(panel.apply())
            self.assertEqual(panel.output_plot.series, [])
            self.assertEqual(asdict(self.app.get_config()), old_config)

    def test_apply_only_updates_control_page_not_registered_deployment_or_record(self):
        app, panel = self.app, self.setup_review()
        deployed, record = asdict(panel.deployed_config), copy.deepcopy(panel.record)
        dataset = copy.deepcopy(app.signal_lab.dataset)
        self.assertTrue(panel.start("refine"))
        self.finish(panel)
        recommended = asdict(panel.refinement.config)
        self.assertTrue(panel.apply())
        pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
        self.assertEqual(asdict(app.get_config()), recommended)
        self.assertEqual(asdict(panel.deployed_config), deployed)
        self.assertEqual(panel.record, record)
        self.assertEqual(app.signal_lab.dataset, dataset)
        self.assertTrue(panel.confirmed.get())
        self.assertEqual(app.current_page, "sim")
        self.assertIn("下一轮", app.model_context)
        self.assertAlmostEqual(app._model_offset, .3, places=9)

    def test_full_project_roundtrip_retains_distinct_deployed_config_and_record(self):
        app, panel = self.app, self.setup_review()
        panel.initial_rate.set("0.12")
        panel.goal.set(panel.GOALS["smooth"])
        app.set_config(replace(self.base_config, kp=.9))
        payload = app.project_payload()
        before_review = copy.deepcopy(payload["review"])
        self.assertNotEqual(payload["config"]["kp"], payload["review"]["config"]["kp"])
        with tempfile.TemporaryDirectory(dir=ROOT/"verification", prefix="review_project_") as temporary:
            path = Path(temporary)/"experiment.clab.json"
            save_project(path, payload)
            restored = load_project(path)
            json.dumps(restored, allow_nan=False)
            panel.restore_state(None)
            app.set_config(Config())
            app.restore_experiment(restored)
            pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
        state = panel.state_payload()
        self.assertEqual(state["config"], before_review["config"])
        self.assertEqual(state["record"]["t"], before_review["record"]["t"])
        self.assertEqual(state["record"]["signal"], before_review["record"]["signal"])
        self.assertEqual(state["record"]["u"], before_review["record"]["u"])
        self.assertEqual(state["record"]["r"], before_review["record"]["r"])
        self.assertEqual(state["record"]["name"], before_review["record"]["name"])
        self.assertEqual(state["initial_rate"], .12)
        self.assertEqual(state["offset"], .3)
        self.assertTrue(state["confirmed"])
        self.assertEqual(state["goal"], "smooth")
        self.assertIsNone(panel.result)
        self.assertIsNone(panel.refinement)
        self.assertEqual(app.get_config().kp, .9)

    def test_invalid_project_review_is_rejected_before_existing_ui_is_mutated(self):
        app, panel = self.app, self.setup_review()
        payload = app.project_payload()
        before_state = copy.deepcopy(panel.state_payload())
        before_config = asdict(app.get_config())
        payload["review"]["record"]["r"] = None
        with self.assertRaisesRegex(ValueError, "目标 r"):
            app.restore_experiment(payload)
        self.assertEqual(panel.state_payload(), before_state)
        self.assertEqual(asdict(app.get_config()), before_config)

    def test_restore_without_review_clears_old_confirmation_and_still_saves(self):
        app, panel = self.app, self.setup_review()
        self.assertTrue(panel.confirmed.get())
        panel.restore_state(None)
        self.assertIsNone(panel.deployed_config)
        self.assertIsNone(panel.record)
        self.assertFalse(panel.confirmed.get())
        with tempfile.TemporaryDirectory(dir=ROOT/"verification", prefix="review_empty_") as temporary:
            path = Path(temporary)/"empty.clab.json"
            save_project(path, app.project_payload())
            self.assertIsNone(load_project(path)["review"]["config"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
