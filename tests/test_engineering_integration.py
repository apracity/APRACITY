"""Hidden-window data and manual-control integration without device access."""
import copy
import csv
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import tkinter as tk
import time
import unittest
from unittest.mock import patch
import numpy as np
from controllab.core.control_core import Config
from controllab.core.classical_design import uncertainty_scan, recommend_under_variation
from controllab.core.channel_calibration import IMU_CHANNELS, IMU_UNITS
from controllab.io.experiment_state import validate_project
from controllab.io.parameter_transfer import TransferClient
from controllab.ui.signal_lab import SignalLab
from controllab.ui.plot_widget import Plot
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.deployment_ui import DeploymentPanel
from tests.test_signal_workflow import ScrollFrame
from tests.test_parameter_transfer import FakePort


class EngineeringIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda t, value, tb: self.errors.append(str(value))
        apply_styles(self.root, "Microsoft YaHei UI")
        self.lab = SignalLab(self.root, Plot, ScrollFrame, PALETTE, "Microsoft YaHei UI", tk.StringVar())
        self.lab.pack(fill="both", expand=True)
        self.t = (np.arange(100)/50).tolist()
        self.channels = {axis: [float(i+1)]*100 for i, axis in enumerate(IMU_CHANNELS)}
        self.cal = dict(offsets={"ax": .2, "gz": .1}, reference={"ax": .8, "gz": 0}, std={"ax":0,"gz":0})

    def tearDown(self):
        self.lab.shutdown()
        self.root.update_idletasks()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def six_axis(self):
        self.lab.set_data(self.t, [5.9]*100, channels=self.channels, channel_units=IMU_UNITS,
                          active_channel="gz", calibration=self.cal, name="合成六轴记录")

    def test_channel_switch_uses_raw_source_and_never_accumulates_offset(self):
        self.six_axis()
        for axis, expected in (("ax", .8), ("gz", 5.9), ("ax", .8), ("gz", 5.9)):
            self.lab.active_channel.set(axis)
            self.assertTrue(self.lab.select_channel())
            np.testing.assert_allclose(self.lab.dataset["signal"], expected)
        self.assertEqual(self.lab.dataset["channels"], self.channels)

    def test_invalid_metadata_is_transactional(self):
        self.six_axis()
        old = self.lab.dataset
        with self.assertRaises(ValueError):
            self.lab.set_data(self.t, [0]*100, channels={"gz": [0]*100})
        self.assertIs(self.lab.dataset, old)

    def test_csv_user_axis_wins_over_sidecar_and_calibration_is_applied_once(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/"imu.csv"
            with file.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(["seq", "t_ms", *IMU_CHANNELS, "active_channel", "selected_signal"])
                writer.writerows([i, i*20, *[self.channels[a][i] for a in IMU_CHANNELS], "gz", 5.9] for i in range(100))
            file.with_suffix(".capture.json").write_text(json.dumps(dict(active_channel="gz", channel_units=IMU_UNITS, calibration=self.cal)))
            with patch("controllab.ui.signal_lab.filedialog.askopenfilename", return_value=str(file)):
                self.lab.import_data()
            self.lab.import_vars[1].set("ax")
            self.assertTrue(self.lab.import_accept())
            self.assertEqual(self.lab.dataset["active_channel"], "ax")
            np.testing.assert_allclose(self.lab.dataset["signal"], .8)
            self.lab.select_channel()
            np.testing.assert_allclose(self.lab.dataset["signal"], .8)

    def test_project_preserves_six_raw_channels_and_calibration(self):
        self.six_axis()
        data = copy.deepcopy(self.lab.dataset)
        data.pop("live")
        result = validate_project(dict(version=1, config=asdict(Config()), dataset=data,
                                      signal_algorithm="raw", signal_params={}, signal_params_cache={}))
        self.assertEqual(result["dataset"]["channels"], self.channels)
        self.assertEqual(result["dataset"]["active_channel"], "gz")
        self.assertEqual(result["dataset"]["calibration"]["offsets"], self.cal["offsets"])

    def test_spectral_overlay_uses_current_data_and_blocks_unapplied_export(self):
        self.lab.set_data(self.t, np.sin(2*np.pi*5*np.asarray(self.t)))
        self.lab.open_spectral()
        ui = self.lab.spectral_lab
        self.assertEqual(len(ui.result["raw"]), 100)
        self.assertAlmostEqual(ui.result["frequency"][np.argmax(ui.result["amplitude"])], 5)
        ui.segment.set("32")
        with patch("controllab.ui.spectral_lab.filedialog.asksaveasfilename", side_effect=AssertionError("stale export")):
            ui.export()
        self.assertIn("重新分析", ui.note.get())
        self.lab.close_spectral()
        self.lab.open_fourier()
        self.assertFalse(ui.winfo_manager())

    def test_deployment_does_not_open_a_port_until_explicitly_started(self):
        config, callbacks = Config(kp=2.3), []
        panel = DeploymentPanel(self.root, PALETTE, "Microsoft YaHei UI", lambda: config,
                                callbacks.append, is_capture_active=lambda: True)
        fake = FakePort()
        panel.client_factory = lambda: TransferClient(lambda *a, **kw: fake)
        panel.port.set("TEST")
        self.assertFalse(panel.start())
        self.assertFalse(fake.opened)
        panel.is_capture_active = lambda: False
        with patch("tkinter.messagebox.askyesno", return_value=False) as confirm:
            self.assertFalse(panel.start())
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            self.assertFalse(fake.opened)
        with patch("tkinter.messagebox.askyesno", return_value=True):
            self.assertTrue(panel.start())
        config.kp = 7  # Worker must retain the original sending snapshot.
        deadline = time.monotonic()+3
        while not callbacks and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(callbacks[0].config.kp, 2.3)
        self.assertTrue(fake.closed)
        panel.shutdown()
        panel.destroy()


class VariationRecommendationTests(unittest.TestCase):
    def test_local_best_is_no_worse_than_current_on_same_corner_set(self):
        result = recommend_under_variation(Config(duration=.5), percent=10, delay_extra=.01)
        current = result["candidates"][0]
        self.assertLessEqual(result["best"]["worst_score"], current["worst_score"])
        self.assertEqual(result["source"], asdict(Config(duration=.5)))

    def test_out_of_range_corners_are_retained_as_failures(self):
        result = uncertainty_scan(Config(gain=100, duration=.5), percent=20)
        self.assertTrue(any(item.get("error") for item in result["scenarios"]))
        self.assertTrue(any(item["trace"] is not None for item in result["scenarios"]))

    def test_invalid_local_gain_candidate_does_not_abort_valid_comparisons(self):
        result = recommend_under_variation(Config(kp=10000, duration=.5), percent=0, delay_extra=0)
        self.assertTrue(any(item.get("error") for item in result["candidates"]))
        self.assertIsNotNone(result["best"]["worst_score"])


if __name__ == "__main__":
    unittest.main()
