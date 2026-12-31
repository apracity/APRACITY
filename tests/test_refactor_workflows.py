"""End-to-end workflows on Tk using isolated settings and no physical devices."""
import csv
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from controllab.app import App
from controllab.core.control_core import Config
from controllab.core.data_analysis import ALGORITHMS
from tests.test_model_validation import physical_record


class DesktopFlows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.folder = Path(directory.name)
        for mocked in (patch("controllab.app.data_dir", return_value=cls.folder),
                       patch("controllab.ui.debug_ui.list_ports", return_value=[]),
                       patch("controllab.ui.debug_ui.SerialReceiver", side_effect=AssertionError),
                       patch.object(App, "reveal", lambda app: app.withdraw())):
            mocked.start()
            cls.addClassCleanup(mocked.stop)
        cls.app = app = App()
        cls.addClassCleanup(app.destroy)
        cls.errors = []
        app.report_callback_exception = lambda k, v, tb: cls.errors.append(str(v))
        app.after_cancel(app._startup_id)
        app._startup_id = None
        app.auto.set(False)
        app.update()

    def pump(self, condition):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            self.app.update()
            if condition():
                return
            time.sleep(.01)
        self.fail(self.app.status.get())

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def test_a_example_to_two_comparisons_and_restore(self):
        app = self.app
        panel = app.identification
        panel.load_demo()
        panel.method.set(panel.METHODS["arx"])
        self.assertTrue(panel.fit())
        self.assertTrue(panel.transfer())
        self.pump(lambda: app._sim_thread is None)
        ids = []
        for kp in (1.25, 1.75):
            app.variables["kp"].set(str(kp))
            self.assertTrue(app.run())
            app.projects.save_run(f"同一工况测试方案 / PID  /  Kp = {kp}")
            ids.append(app.workspace.records[-1]["id"])
        app.variables["kp"].set("2")
        app.run()
        self.assertTrue(app.projects.compare(ids))
        self.assertEqual(len(app.response_plot.series), 4)
        labels = [series[0] for series in app.response_plot.series[-2:]]
        self.assertEqual(len(set(labels)), 2)
        self.assertTrue(labels[0].endswith("1.25"))
        self.assertTrue(labels[1].endswith("1.75"))
        app.projects.restore(app.workspace.by_id(ids[0]))
        self.assertEqual(app.get_config().kp, 1.25)
        self.assertAlmostEqual(app._model_offset, .35)
        app.clear_baseline()

    def test_b_csv_processing_identification_and_independent_replay(self):
        app, panel, lab = self.app, self.app.identification, self.app.signal_lab
        panel.load_demo()
        data = panel.dataset
        source = self.folder / "open_loop.csv"
        with source.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(("time_s","u","y"))
            writer.writerows(zip(data["t"], data["u"], data["signal"]))
        self.assertTrue(lab.open_import(source))
        self.assertTrue(lab.import_accept())
        lab.algorithm.set(ALGORITHMS["lowpass"])
        self.assertTrue(lab.rebuild_parameters())
        self.assertTrue(lab.send_to_identification())
        app.projects.save_data("采集")
        saved = app.workspace.records[-1]
        self.assertNotEqual(saved["processed"], saved["dataset"]["signal"])
        panel.method.set(panel.METHODS["arx"])
        panel.processed.set(False)
        self.assertTrue(panel.fit())
        _, t, u, y = physical_record("first")
        self.assertTrue(panel.validate_record(dict(t=t, u=u, y=y)))
        self.assertLess(panel.validation_result["rmse"], 1e-10)
        app.projects.restore(saved)
        self.assertEqual(list(lab.result.processed), saved["processed"])

    def test_c_frequency_design_project_reopen_and_exact_edit(self):
        app = self.app
        config = Config(model="second", kp=1.234567891234, kd=.5)
        app.set_config(config)
        self.assertEqual(app.get_config(), config)
        self.assertEqual(app.entries["kp"].get(), "1.23457")
        app.entries["kp"].focus_changed(True)
        self.assertEqual(app.entries["kp"].get(), str(config.kp))
        app.entries["kp"].focus_changed(False)
        app.open_frequency()
        self.assertTrue(app.frequency_panel.start())
        self.pump(lambda: not app.frequency_panel._worker)
        self.assertIsNotNone(app.frequency_panel.result)
        app.open_time_domain()
        app.set_config(replace(config, ki=2))
        self.assertTrue(app.run())
        app.projects.save_run("二阶")
        app.pin_baseline()
        path = self.folder / "roundtrip.clab.json"
        with patch("tkinter.filedialog.asksaveasfilename", return_value=str(path)):
            self.assertTrue(app.save_experiment())
        self.assertFalse(app.projects.unsaved)
        app.editor.reset_field("kp")
        self.assertEqual(app.get_config().kp, Config().kp)
        app.projects.load(path)
        self.pump(lambda: app._sim_thread is None)
        self.assertEqual(app.get_config(), replace(config, ki=2))
        self.assertEqual(app.workspace.records[-1]["name"], "二阶")
        self.assertEqual(app.baseline[0].comparison_config, app.get_config())
        app.set_config(replace(config, duration=7))
        app.run()
        self.assertEqual(len(app.response_plot.series), 2)
        self.assertIn("暂停", app.comparison_warning)

    def test_d_unsaved_history_cancel_and_save_failure_keep_project(self):
        app = self.app
        app.set_config(Config())
        app.run()
        app.projects.save_run("未写盘快照")
        self.assertTrue(app.projects.unsaved)
        current = app.workspace
        with patch("tkinter.messagebox.askyesnocancel", return_value=None):
            app.projects.load(self.folder/"missing.clab.json")
            app.close()
        self.assertIs(app.workspace, current)
        self.assertFalse(app._closed)
        with patch("tkinter.messagebox.askyesnocancel", return_value=True), \
                patch("tkinter.filedialog.asksaveasfilename", return_value=""):
            self.assertFalse(app.projects.may_leave())
        self.assertTrue(app.projects.unsaved)
        app.projects.open()
        app.update()
        history = app.grab_current()
        self.assertIn("工作空间", history.title())
        history.destroy()

    def test_e_teaching_edit_compute_and_reset(self):
        lab = self.app.open_modern_lab()
        try:
            key = next(k for k, (_, _, options) in lab.controls.items() if options is None)
            var = lab.controls[key][0]
            default = var.get()
            value = float(default)*.9 or .1
            var.set(str(value))
            first = lab.run
            lab.compute()
            self.assertIsNot(lab.run, first)
            previous = lab.run
            lab.restore_defaults()
            self.pump(lambda: lab.run is not previous)
            self.assertEqual(lab.controls[key][0].get(), default)
        finally:
            lab.destroy()
