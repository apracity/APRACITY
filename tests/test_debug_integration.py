"""Device-page integration checks; all streams are fake or locally simulated."""
import math
import tkinter as tk
import unittest
from unittest.mock import patch

from controllab.ui.debug_ui import DebugPanel
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.core.model_identification import identify_model
from controllab.ui.plot_widget import Plot
from controllab.io.serial_transport import Frame


class NoNoise:
    def gauss(self, mean, deviation):
        return 0.0


class DisconnectedReceiver:
    status = "disconnected"
    error = "test device unplugged"
    stats = {"accepted": 0, "crc_errors": 0, "malformed": 0,
             "sequence_gaps": 0, "queue_dropped": 0}

    def drain(self, max_items):
        return []

    def stop(self):
        pass


class DebugIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        apply_styles(cls.root, "Microsoft YaHei UI")

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.published = []
        self.status = tk.StringVar(master=self.root)
        def publish(data, **options):
            self.published.append((data, options))
        with patch('controllab.ui.debug_ui.list_ports', return_value=[]), patch('controllab.ui.debug_ui.SerialReceiver') as serial:
            self.panel = DebugPanel(self.root, Plot, PALETTE, "Microsoft YaHei UI", self.status, publish)
            serial.assert_not_called()
        self.panel.demo_rng = NoNoise()

    def tearDown(self):
        self.panel.shutdown()
        self.panel.destroy()
        self.root.update_idletasks()

    def tick(self):
        self.panel.after_cancel(self.panel._tick_id)
        self.panel.tick()

    def test_live_waveform_updates_without_publishing_analysis(self):
        self.panel.start_demo()
        self.assertFalse(self.panel.live_analysis.get())
        self.tick()
        first_end = self.panel.live_plot.series[0][2][-1]
        self.tick()
        self.assertGreater(self.panel.live_plot.series[0][2][-1], first_end)
        self.assertEqual(len(self.panel.rows), 20)
        self.assertEqual(self.published, [])
        self.assertIn("最新 y", self.panel.live_note.get())

    def test_live_window_rolls_and_follow_clears_historical_zoom(self):
        self.panel.rows = [Frame(i,i*20,0,i*.001,0) for i in range(1001)]
        self.panel.refresh_live()
        self.assertEqual(self.panel.live_plot.visible_x_range(), (10.,20.))
        self.panel.live_plot.set_view_range(10,12)
        self.panel.rows.append(Frame(1001,20020,0,1.001,0))
        self.panel.refresh_live()
        xmin,xmax = self.panel.live_plot.visible_x_range()
        self.assertAlmostEqual(xmin,10.02)
        self.assertAlmostEqual(xmax,20.02)
        self.assertEqual(len(self.panel.rows),1002)

    def test_history_zoom_is_preserved_when_follow_is_off(self):
        self.panel.rows = [Frame(i,i*20,0,i*.001,0) for i in range(1001)]
        self.panel.follow_live.set(False)
        self.panel.refresh_live()
        self.panel.live_plot.set_view_range(2,4)
        self.panel.rows.append(Frame(1001,20020,0,1.001,0))
        self.panel.refresh_live()
        self.assertEqual(self.panel.live_plot.visible_x_range(),(2.,4.))

    def test_freeze_keeps_receiving_and_unfreeze_draws_without_next_batch(self):
        self.panel.start_demo()
        self.tick()
        previous = self.panel.live_plot.series[0][2][-1]
        self.panel.frozen.set(True)
        self.tick()
        self.assertEqual(len(self.panel.rows),20)
        self.assertEqual(self.panel.live_plot.series[0][2][-1],previous)
        self.assertIn("画面冻结",self.panel.live_note.get())
        self.panel.frozen.set(False)
        self.panel.refresh_live()
        self.assertGreater(self.panel.live_plot.series[0][2][-1],previous)

    def test_reference_toggle_does_not_change_capture_and_records_stay_complete(self):
        self.panel.rows = [Frame(i,i*100,0,-.000133,0) for i in range(1001)]
        self.panel.live_seconds.set("5")
        self.panel.show_reference.set(False)
        self.panel.refresh_live()
        self.assertEqual(len(self.panel.live_plot.series),1)
        self.assertEqual(len(self.panel.table.get_children()),200)
        self.assertEqual(len(self.panel.recording()["signal"]),1001)
        self.panel.show_reference.set(True)
        self.panel.refresh_live()
        self.assertEqual(len(self.panel.live_plot.series),2)

    def test_demo_never_opens_hardware_and_retains_sample_alignment(self):
        with patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("hardware open")):
            self.panel.start_demo()
            frames = []
            for _ in range(80):
                frames.extend(self.panel._demo_frames())
        self.assertEqual(len(frames), 800)
        self.assertEqual(self.panel.demo_parser.stats["accepted"], 800)
        self.assertEqual(self.panel.demo_parser.stats["crc_errors"], 0)
        self.assertEqual(frames[0].y, 0)
        a = math.exp(-0.01 / 0.3)
        for left, right in zip(frames, frames[1:]):
            self.assertEqual(right.seq - left.seq, 1)
            self.assertEqual(right.t_ms - left.t_ms, 10)
            self.assertAlmostEqual(right.y, a * left.y + 1.3 * (1 - a) * left.u, places=14)
        result = identify_model([frame.t_seconds for frame in frames],
                                [frame.u for frame in frames], [frame.y for frame in frames],
                                method="arx", max_delay=3)
        self.assertAlmostEqual(result.gain, 1.3, places=10)
        self.assertAlmostEqual(result.tau, 0.3, places=10)
        self.assertAlmostEqual(result.delay, 0, places=10)
        self.assertTrue(result.transferable)

    def test_publish_preserves_input_target_and_has_no_fake_truth(self):
        self.panel.start_demo()
        self.tick()
        self.assertTrue(self.panel.publish(navigate=True))
        data, options = self.published[0]
        self.assertEqual(data["t"][0], 0)
        self.assertEqual(data["u"], [frame.u for frame in self.panel.rows])
        self.assertEqual(data["r"], [frame.r for frame in self.panel.rows])
        self.assertIsNone(data["truth"])
        self.assertTrue(options["navigate"])
        self.assertFalse(options["live"])

    def test_bounded_live_window_has_consistent_relative_timebase(self):
        self.panel.rows = [Frame(i, 100000 + i * 10, 0.2, i / 100, 1) for i in range(10020)]
        self.assertTrue(self.panel.publish(live=True))
        data, options = self.published[0]
        self.assertEqual(len(data["t"]), 10000)
        self.assertEqual(data["t"][0], 0)
        self.assertEqual(data["t"][-1], 99.99)
        self.assertEqual(data["signal"][0], self.panel.rows[20].y)
        self.assertEqual(len(data["u"]), len(data["signal"]))
        self.assertTrue(options["live"])

    def test_publish_validation_error_keeps_capture_running(self):
        self.panel.start_demo()
        self.tick()
        parser, before = self.panel.demo_parser, len(self.panel.rows)
        def reject(data, **options):
            raise ValueError("timestamp repeated")
        self.panel.on_recording = reject
        self.assertFalse(self.panel.publish())
        self.assertIn("timestamp repeated", self.panel.connection_note.get())
        self.tick()
        self.assertIs(self.panel.demo_parser, parser)
        self.assertGreater(len(self.panel.rows), before)

    def test_frozen_plot_catches_up_when_unfrozen_after_disconnect(self):
        self.panel.start_demo()
        self.tick()
        self.assertEqual(len(self.panel.live_plot.series[0][2]), 10)
        self.panel.frozen.set(True)
        self.tick()
        self.assertEqual(len(self.panel.rows), 20)
        self.assertEqual(len(self.panel.live_plot.series[0][2]), 10)
        self.panel.disconnect()
        self.panel.frozen.set(False)
        self.tick()
        self.assertEqual(len(self.panel.live_plot.series[0][2]), 20)

    def test_reset_capture_clears_old_plots_even_when_frozen(self):
        self.panel.start_demo()
        self.tick()
        self.panel.disconnect()
        self.panel.frozen.set(True)
        with patch('controllab.ui.debug_ui.messagebox.askyesno', return_value=True):
            self.assertTrue(self.panel.reset_capture())
        self.assertEqual(self.panel.rows, [])
        self.assertEqual(self.panel.live_plot.series, [])
        self.assertEqual(self.panel.input_plot.series, [])

    def test_disconnected_receiver_cannot_keep_connected_status(self):
        self.panel.receiver = DisconnectedReceiver()
        self.panel.connection_note.set("已连接 / TEST_ONLY")
        self.tick()
        self.assertIn("test device unplugged", self.panel.connection_note.get())
        self.assertNotIn("已连接 /", self.panel.connection_note.get())

    def test_too_few_samples_never_publish(self):
        self.panel.rows = [Frame(0, 0, 0, 0, 1)]
        self.assertFalse(self.panel.publish())
        self.assertEqual(self.published, [])
        self.assertIn("至少采集 5", self.panel.connection_note.get())


if __name__ == "__main__":
    unittest.main(verbosity=2)
