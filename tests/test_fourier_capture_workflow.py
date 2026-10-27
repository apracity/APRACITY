"""Exercise the actual App capture callback through export/save, without hardware."""
import csv
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from controllab.app import App
from controllab.io.experiment_state import load_project, save_project
from controllab.io.serial_transport import ProtocolParser, encode_frame


class FourierCaptureWorkflowTests(unittest.TestCase):
    def test_capture_to_fourier_to_processing_save_and_identification(self):
        with ExitStack() as context:
            directory = Path(context.enter_context(tempfile.TemporaryDirectory(
                prefix="fourier_e2e_", dir=Path(__file__).resolve().parents[1]/"verification")))
            context.enter_context(patch("controllab.app.data_dir", return_value=directory))
            context.enter_context(patch("controllab.ui.debug_ui.list_ports", return_value=[]))
            hardware = context.enter_context(patch("controllab.ui.debug_ui.SerialReceiver",
                side_effect=AssertionError("Offline regression must not open a physical COM port")))
            context.enter_context(patch.object(App, "reveal", lambda app: app.withdraw()))
            context.enter_context(patch.object(App, "load_step_preferences", return_value=False))
            app = App()
            errors = []
            app.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
            try:
                app.after_cancel(app._startup_id)
                app._startup_id = None
                app.auto.set(False)
                app.show_page("signal")
                app.signal_lab.open_fourier()
                lab, ui, capture = app.signal_lab, app.signal_lab.fourier_lab, app.debug_panel
                ui.load_analysis("synthetic", select=True)
                app.show_page("debug")
                parser = ProtocolParser()
                t = np.arange(500)/50
                wanted = 1+np.sin(2*np.pi*2*t)
                capture.rows = parser.feed(b"".join(encode_frame(i, i*20, .3, wanted[i]+.2*np.cos(2*np.pi*12*t[i]), 1)
                                                     for i in range(500)))
                capture.source_name = "COM 数据交接回归（内存帧）"
                self.assertTrue(capture.publish(navigate=True))
                app.update()
                self.assertEqual(app.current_page, "signal")
                self.assertTrue(ui.active)
                self.assertEqual(ui.current_tab(), "analysis")
                self.assertEqual(len(ui.spectrum["signal"]), 500)
                self.assertAlmostEqual(ui.spectrum["sample_rate"], 50)
                self.assertIn("COM 数据交接回归", ui.source_banner.get())
                ui.band_high.set("5")
                ui.update_analysis()
                # Wire formatting rounds measurements; compare to the known
                # target within that quantization, not machine epsilon.
                np.testing.assert_allclose(ui.reconstructed, wanted, atol=3e-6)
                csv_path = directory/"frequency_result.csv"
                with patch("controllab.ui.fourier_ui.filedialog.asksaveasfilename", return_value=str(csv_path)):
                    ui.export()
                with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                    self.assertEqual(len(list(csv.DictReader(stream))), 500)
                output = ui.reconstructed.copy()
                self.assertTrue(ui.send_reconstructed())
                np.testing.assert_allclose(lab.result.processed, output, atol=1e-15)
                self.assertEqual(lab.key(), "raw")
                project_path = directory/"result.clab.json"
                save_project(project_path, app.project_payload())
                payload = load_project(project_path)
                np.testing.assert_array_equal(payload["dataset"]["signal"], output)
                self.assertEqual(payload["dataset"]["seq"], list(range(500)))
                self.assertIn("5 Hz", payload["dataset"]["name"])
                self.assertTrue(lab.send_to_identification())
                self.assertEqual(app.current_page, "data")
                self.assertEqual(app.identification.dataset["processing"]["fourier_offline"]["high"], 5)
                self.assertIn("离线重建", app.identification.application_note.get())
                self.assertFalse(ui.active)
                hardware.assert_not_called()
            finally:
                app.destroy()
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
