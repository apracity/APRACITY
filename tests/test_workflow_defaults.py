"""Workflow selection and reversible reset, with physical ports prohibited."""
import copy
from contextlib import ExitStack
from dataclasses import asdict
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from controllab.app import App, model_signature
from controllab.core.control_core import Config, MODELS, CONTROLLERS
from controllab.core.data_analysis import ALGORITHMS
from controllab.io.experiment_state import validate_project


def pump(app, predicate=lambda: True, timeout=15):
    deadline = time.monotonic()+timeout
    while True:
        app.update()
        if predicate():
            return
        if time.monotonic() > deadline:
            raise AssertionError("UI operation timed out")
        time.sleep(.005)


class WorkflowDefaultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = ExitStack()
        cls.patches.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        cls.hardware = cls.patches.enter_context(patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("Physical port forbidden")))
        cls.patches.enter_context(patch.object(App, "reveal", lambda app: app.withdraw()))
        cls.app, cls.errors = App(), []
        cls.app.report_callback_exception = lambda kind, error, tb: cls.errors.append(str(error))
        cls.initial_page = cls.app.current_page
        pump(cls.app, lambda: cls.app.trace is not None)

    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for token in (app._startup_id, app._sim_poll_id, app._usage_poll_id, app.pending):
            if token:
                app.after_cancel(token)
        for panel in (app.tuning_panel, app.review_panel, app.signal_lab, app.identification, app.debug_panel):
            panel.shutdown()
        app.destroy()
        cls.patches.close()
        if cls.errors:
            raise AssertionError(cls.errors)

    def setUp(self):
        app = self.app
        app.auto.set(False)
        app.cancel_simulation()
        pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
        app.debug_panel.disconnect()
        app.set_config(Config())
        app.model_context, app._identified_signature, app._model_offset = "", None, 0
        app.signal_lab.auto.set(False)
        app.signal_lab.load_demo()
        app.signal_lab.algorithm.set(ALGORITHMS["lowpass"])
        app.signal_lab._parameter_cache = {}
        app.signal_lab.rebuild_parameters()
        app.review_panel.restore_state(None)
        app.show_page("debug")

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.hardware.assert_not_called()

    def test_starts_at_collection_and_navigation_matches_closed_loop(self):
        self.assertEqual(self.initial_page, "debug")
        self.assertEqual(list(self.app.pages), ["debug", "signal", "data", "sim", "review", "help"])
        with patch("tkinter.Toplevel", side_effect=AssertionError("Unexpected window")):
            for page in self.app.pages:
                self.app.show_page(page)
                self.app.update()

    def test_apply_auto_models_selects_controller_and_all_shape_fields(self):
        app = self.app
        configs = [Config(), Config(model="second", kp=1, ki=1, kd=.4, wn=4, zeta=.6),
                   Config(model="position", cascade=True), Config(model="double", kp=4, ki=0, kd=3)]
        for config in configs:
            with self.subTest(model=config.model):
                result = SimpleNamespace(transferable=True, recommended_config=asdict(config), offset=.35,
                    gain=config.gain, tau=config.tau, wn=config.wn, zeta=config.zeta,
                    stats={"model_kind": config.model, "dt": config.dt})
                self.assertTrue(app.apply_identified_model(result, {}, False))
                self.assertEqual(asdict(app.get_config()), asdict(config))
                self.assertEqual(app.variables["model"].get(), MODELS[config.model])
                self.assertEqual(app.variables["controller"].get(), CONTROLLERS[config.controller])
                self.assertEqual(app._identified_signature, model_signature(config))
                self.assertEqual(app._model_offset, .35)

    def test_nontransferable_result_does_not_mutate_existing_config(self):
        before = asdict(self.app.get_config())
        self.assertFalse(self.app.apply_identified_model(SimpleNamespace(transferable=False), {}))
        self.assertEqual(asdict(self.app.get_config()), before)

    def test_second_order_shape_changes_clear_identification_context(self):
        app = self.app
        config = Config(model="second", kp=1, ki=1, kd=.4)
        app.set_config(config)
        app._identified_signature, app.model_context, app._model_offset = model_signature(config), "辨识", 4
        config = copy.deepcopy(config)
        config.wn *= 1.2
        app.set_config(config)
        self.assertTrue(app.run())
        self.assertEqual(app.model_context, "")
        self.assertIsNone(app._identified_signature)
        self.assertEqual(app._model_offset, 0)

    def test_reset_controls_recovers_invalid_text_and_is_reversible(self):
        app = self.app
        app.show_page("sim")
        app.variables["kp"].set("invalid")
        app.field_steps["kp"].set(".025")
        data = copy.deepcopy(app.signal_lab.dataset)
        self.assertTrue(app.reset_defaults())
        self.assertEqual(asdict(app.get_config()), asdict(Config()))
        self.assertEqual(app.field_steps["kp"].get(), "0.1")
        self.assertEqual(app.signal_lab.dataset, data)
        self.assertTrue(app.undo_reset())
        self.assertEqual(app.variables["kp"].get(), "invalid")
        self.assertEqual(app.field_steps["kp"].get(), ".025")

    def test_all_reset_keeps_measurements_and_registered_record_but_resets_settings(self):
        app, lab = self.app, self.app.signal_lab
        data = copy.deepcopy(lab.dataset)
        app.set_config(Config(kp=9))
        lab.values["cutoff"].set("2.25")
        lab.apply()
        app.identification.method.set(app.identification.METHODS["arx"])
        app.identification.max_delay.set("3")
        self.assertTrue(app.reset_defaults("all"))
        self.assertEqual(lab.dataset, data)
        self.assertEqual(asdict(app.get_config()), asdict(Config()))
        self.assertEqual(app.identification.method.get(), app.identification.METHODS["auto"])
        self.assertEqual(app.identification.max_delay.get(), "10")
        self.assertTrue(app.undo_reset())
        self.assertAlmostEqual(app.get_config().kp, 9)
        self.assertAlmostEqual(float(lab.values["cutoff"].get()), 2.25)
        self.assertEqual(app.identification.max_delay.get(), "3")

    def test_active_capture_settings_and_samples_survive_reset(self):
        app, debug = self.app, self.app.debug_panel
        debug.start_demo()
        debug.rows.extend(debug._demo_frames())
        before = copy.deepcopy(debug.rows)
        parser = debug.demo_parser
        debug.baud_var.set("9600")
        app.reset_defaults("all")
        self.assertIs(debug.demo_parser, parser)
        self.assertEqual(debug.rows, before)
        self.assertEqual(debug.baud_var.get(), "9600")

    def test_invalid_review_metadata_fails_before_changing_ui(self):
        app = self.app
        before = asdict(app.get_config())
        for review in ({"config": {}, "offset": float("inf")}, {"confirmed": True}, {"goal": "unknown"}):
            with self.subTest(review=review), self.assertRaises(ValueError):
                app.restore_experiment({"version": 1, "config": {"kp": 9}, "review": review})
            self.assertEqual(asdict(app.get_config()), before)
        with self.assertRaises(ValueError):
            validate_project({"version": 1, "config": {}, "review": {"confirmed": "yes"}})

    def test_new_record_requires_new_parameter_confirmation(self):
        panel = self.app.review_panel
        record = {"t": [0, .01, .02, .03, .04], "signal": [0, .1, .3, .5, .6], "u": [1]*5, "r": [1]*5, "name": "第一轮"}
        self.assertTrue(panel.set_recording(record))
        panel.register_config(Config(), confirmed=True)
        self.assertTrue(panel.confirmed.get())
        self.assertTrue(panel.set_recording(dict(record, name="第二轮")))
        self.assertFalse(panel.confirmed.get())
        self.assertEqual(panel.record["source"]["name"], "第二轮")

    def test_help_comparison_uses_chosen_review_record_without_replacing_it(self):
        panel = self.app.review_panel
        record = {"t": [0, .01, .02, .03, .04], "signal": [0, .1, .3, .5, .6], "u": [1]*5, "r": [1]*5, "name": "已选择的复盘轮次"}
        panel.set_recording(record)
        chosen = panel.record
        panel.register_config(Config(), confirmed=True)
        with patch.object(panel, "start", return_value=True) as start:
            self.assertTrue(self.app.guide_action("compare_recording"))
        start.assert_called_once_with("compare")
        self.assertIs(panel.record, chosen)
        self.assertTrue(panel.confirmed.get())

    def test_disconnected_receiver_does_not_prevent_restoring_port_defaults(self):
        debug = self.app.debug_panel
        debug.receiver = SimpleNamespace(status="stopped", stop=lambda: None)
        debug.baud_var.set("9600")
        self.app.reset_defaults()
        self.assertEqual(debug.baud_var.get(), "115200")
        self.app.undo_reset()
        self.assertEqual(debug.baud_var.get(), "9600")
        debug.receiver = None


if __name__ == "__main__":
    unittest.main()
