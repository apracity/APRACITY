"""Capture synchronization must not overwrite a manually selected experiment."""
import copy
import csv
import tempfile
import time
import tkinter as tk
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from controllab.app import App, ROOT
from controllab.core.control_core import Config
from controllab.core.data_analysis import ALGORITHMS
from controllab.io.serial_transport import ProtocolParser, encode_frame
from controllab.ui.debug_ui import DebugPanel
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.plot_widget import Plot


def frames(start=0, count=30):
    parser = ProtocolParser()
    return parser.feed(b''.join(encode_frame(i, i*10, .5, .01*i, 1.) for i in range(start, start+count)))


class Receiver:
    """Only an in-memory accepted-frame queue; never constructs a COM device."""
    def __init__(self):
        self.status, self.error, self.queue = 'connected', None, []
        self.stats = dict(accepted=0, crc_errors=0, malformed=0, sequence_gaps=0, queue_dropped=0)
    def feed(self, batch):
        self.queue.extend(batch)
        self.stats['accepted'] += len(batch)
    def drain(self, count):
        batch, self.queue = self.queue[:count], self.queue[count:]
        return batch
    def stop(self):
        self.status = 'stopped'


def tick(panel):
    panel.after_cancel(panel._tick_id)
    panel.tick()


class CaptureSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        apply_styles(cls.root, 'Microsoft YaHei UI')
        cls.root.update_idletasks()
    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()
    def setUp(self):
        self.clock, self.target, self.published = 1., {'name': '初始分析'}, []
        self.clock_patch = patch('controllab.ui.debug_ui.time', SimpleNamespace(monotonic=lambda: self.clock))
        self.clock_patch.start()
        def receive(data, **options):
            self.target = copy.deepcopy(data)
            self.published.append((copy.deepcopy(data), options))
        with patch('controllab.ui.debug_ui.list_ports', return_value=[]):
            self.panel = DebugPanel(self.root, Plot, PALETTE, 'Microsoft YaHei UI', tk.StringVar(master=self.root),
                                    receive, get_analysis_target=lambda: self.target)
        self.receiver = self.panel.receiver = Receiver()
        self.panel.frozen.set(True)
        self.panel.live_analysis.set(True)
    def tearDown(self):
        self.panel.shutdown()
        self.root.update_idletasks()
        self.panel.destroy()
        self.root.update_idletasks()
        self.clock_patch.stop()
    def test_connected_without_new_frames_does_not_repeat_last_publish(self):
        self.receiver.feed(frames())
        tick(self.panel)
        self.assertEqual(len(self.published), 1)
        self.clock = 3.
        tick(self.panel)
        tick(self.panel)
        self.assertEqual(len(self.published), 1)
        self.assertIsNone(self.panel._sync_pending)
        self.assertTrue(self.panel.live_analysis.get())

    def test_throttle_coalesces_new_batches_and_flushes_the_last_quiet_batch(self):
        self.receiver.feed(frames())
        tick(self.panel)
        self.clock = 1.2
        self.receiver.feed(frames(30, 5))
        tick(self.panel)
        self.clock = 1.4
        self.receiver.feed(frames(35, 7))
        tick(self.panel)
        self.assertEqual(len(self.published), 1)
        self.assertIsNotNone(self.panel._sync_pending)
        self.clock = 1.81
        tick(self.panel)  # No new frames, but the last actual batch is pending.
        self.assertEqual(len(self.published), 2)
        self.assertEqual(self.published[-1][0]['seq'], list(range(42)))
        self.clock = 3.
        tick(self.panel)
        self.assertEqual(len(self.published), 2)

    def test_disconnect_clears_pending_but_preserves_raw_capture_for_manual_publish(self):
        self.receiver.feed(frames())
        tick(self.panel)
        self.clock = 1.2
        self.receiver.feed(frames(30, 5))
        tick(self.panel)
        original = self.panel.rows[:]
        self.panel.disconnect()
        self.assertIsNone(self.panel._sync_pending)
        self.clock = 5.
        tick(self.panel)
        self.assertEqual(len(self.published), 1)
        self.assertEqual(self.panel.rows, original)
        self.assertTrue(self.panel.publish(navigate=True))
        self.assertEqual(len(self.published), 2)
        self.assertEqual(self.published[-1][0]['seq'], list(range(35)))
        self.assertEqual(self.published[-1][1], {'navigate': True, 'live': False})

    def test_external_target_replacement_pauses_active_sync_before_new_batch_publish(self):
        self.receiver.feed(frames())
        tick(self.panel)
        chosen = self.target = {'name': '用户主动导入CSV', 'signal': [99.]}
        self.clock = 2.
        self.receiver.feed(frames(30, 4))
        tick(self.panel)
        self.assertIs(self.target, chosen)
        self.assertEqual(len(self.published), 1)
        self.assertFalse(self.panel.live_analysis.get())
        self.assertEqual(len(self.panel.rows), 34)
        self.assertIn('同步分析已暂停', self.panel.status.get())
        self.assertIn('同步分析已暂停', self.panel.event_note.get('1.0', 'end'))
        # Explicit opt-in is required to resume after selecting another dataset.
        self.panel.live_analysis.set(True)
        self.receiver.feed(frames(34, 3))
        self.clock = 3.
        tick(self.panel)
        self.assertEqual(len(self.published), 2)
        self.assertTrue(self.panel.live_analysis.get())

    def test_reset_and_new_demo_start_reset_generation_dirty_state_and_throttle(self):
        self.receiver.feed(frames())
        tick(self.panel)
        self.clock = 1.2
        self.receiver.feed(frames(30, 4))
        tick(self.panel)
        generation = self.panel._sync_generation
        with patch('controllab.ui.debug_ui.messagebox.askyesno', return_value=True):
            self.panel.start_demo()
        self.assertGreater(self.panel._sync_generation, generation)
        self.assertIsNone(self.panel._sync_pending)
        self.assertEqual(self.panel._last_publish, 0)
        self.assertEqual(self.panel.rows, [])
        self.assertEqual(self.panel._sync_revision, 0)
        for _ in range(3):
            tick(self.panel)
        self.assertEqual(len(self.published), 2)
        self.assertEqual(self.published[-1][0]['seq'], list(range(30)))

    def test_failed_publish_keeps_last_batch_pending_and_retries_with_throttle(self):
        receive = self.panel.on_recording
        with patch.object(self.panel, 'on_recording', side_effect=ValueError('invalid timestamp')) as rejected:
            self.receiver.feed(frames())
            tick(self.panel)
            self.assertEqual(rejected.call_count, 1)
            self.assertIsNotNone(self.panel._sync_pending)
            self.clock = 1.1
            tick(self.panel)
            self.assertEqual(rejected.call_count, 1)
        self.panel.on_recording = receive
        self.clock = 1.81
        tick(self.panel)
        self.assertEqual(len(self.published), 1)
        self.assertIsNone(self.panel._sync_pending)

    def test_manual_publish_without_new_work_and_without_guard_remains_compatible(self):
        self.panel.get_analysis_target = None
        self.panel.live_analysis.set(False)
        self.panel.rows = frames(count=5)
        self.assertTrue(self.panel.publish())
        self.assertTrue(self.panel.publish(navigate=True))
        self.assertEqual(len(self.published), 2)
        self.assertTrue(all(not options['live'] for _, options in self.published))

    def test_successful_own_publish_updates_target_identity_without_self_pause(self):
        self.receiver.feed(frames())
        tick(self.panel)
        first_target = self.target
        self.receiver.feed(frames(30, 3))
        self.clock = 2.
        tick(self.panel)
        self.assertIsNot(self.target, first_target)
        self.assertEqual(len(self.published), 2)
        self.assertTrue(self.panel.live_analysis.get())


class CaptureSyncAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = ExitStack()
        cls.patches.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        cls.hardware = cls.patches.enter_context(patch('controllab.ui.debug_ui.SerialReceiver',
            side_effect=AssertionError('tests never open real COM')))
        cls.patches.enter_context(patch.object(App, 'reveal', lambda app: app.withdraw()))
        cls.patches.enter_context(patch.object(App, 'load_step_preferences', return_value=False))
        cls.app, cls.errors = App(), []
        cls.app.report_callback_exception = lambda kind, value, trace: cls.errors.append(str(value))
        if cls.app._startup_id:
            cls.app.after_cancel(cls.app._startup_id)
            cls.app._startup_id = None
        cls.app.auto.set(False)
        cls.app.set_config(Config())
        cls.app.run()
        cls.directory = ROOT/'verification'/'capture_sync'
        cls.directory.mkdir(parents=True, exist_ok=True)
    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for name in ('pending', '_startup_id', '_sim_poll_id', '_usage_poll_id'):
            token = getattr(app, name, None)
            if token is not None:
                app.after_cancel(token)
        for panel in (app.capture_health, app.review_health, app.frequency_panel, app.review_panel,
                      app.tuning_panel, app.signal_lab, app.identification, app.debug_panel):
            panel.shutdown()
        if app._sim_thread is not None:
            app._sim_thread.join(3)
        app.update_idletasks()
        for token in app.tk.call('after', 'info'):
            app.after_cancel(token)
        app.destroy()
        cls.patches.close()
        if cls.errors:
            raise AssertionError(cls.errors)
    def setUp(self):
        app = self.app
        app.cancel_simulation()
        deadline = time.monotonic()+10
        while app._sim_thread is not None or app._sim_waiting is not None:
            app.update()
            if time.monotonic() > deadline:
                self.fail('simulation cancellation exceeded bound')
        app.auto.set(False)
        app.signal_lab.auto.set(False)
        app.signal_lab.algorithm.set(ALGORITHMS['raw'])
        app.debug_panel.disconnect()
        app.debug_panel.rows.clear()
        app.debug_panel._last_publish = app.debug_panel._last_sync_attempt = 0.
        app.debug_panel.live_analysis.set(False)
        self.clock = 1.
        self.clock_patch = patch('controllab.ui.debug_ui.time', SimpleNamespace(monotonic=lambda: self.clock))
        self.clock_patch.start()
        self.receiver = app.debug_panel.receiver = Receiver()
        app.debug_panel.live_analysis.set(True)
        self.receiver.feed(frames())
        tick(app.debug_panel)
        self.assertEqual(app.signal_lab.dataset['seq'], list(range(30)))
    def tearDown(self):
        self.clock_patch.stop()
        self.assertEqual(self.errors, [])
        self.hardware.assert_not_called()
    def import_csv(self):
        with tempfile.TemporaryDirectory(dir=self.directory) as directory:
            path = Path(directory)/'用户选择的新记录.csv'
            with path.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(['time_s', 'y', 'u', 'r'])
                writer.writerows((i*.01, 7.+i*.001, .2, 7.) for i in range(101))
            self.assertTrue(self.app.signal_lab.open_import(path))
            self.assertTrue(self.app.signal_lab.import_accept())
        return self.app.signal_lab.dataset
    def test_disconnected_capture_cannot_overwrite_new_csv_on_later_tick(self):
        self.app.debug_panel.disconnect()
        selected = self.import_csv()
        original = copy.deepcopy(selected)
        self.clock = 10.
        tick(self.app.debug_panel)
        self.assertIs(self.app.signal_lab.dataset, selected)
        self.assertEqual(self.app.signal_lab.dataset, original)
        self.assertFalse(self.app.debug_panel.live_analysis.get())
        self.assertEqual(len(self.app.debug_panel.rows), 30)
    def test_active_capture_continues_buffering_but_does_not_overwrite_new_csv(self):
        selected = self.import_csv()
        self.receiver.feed(frames(30, 7))
        self.clock = 10.
        tick(self.app.debug_panel)
        self.assertIs(self.app.signal_lab.dataset, selected)
        self.assertEqual(len(self.app.debug_panel.rows), 37)
        self.assertFalse(self.app.debug_panel.live_analysis.get())
        self.assertEqual(self.receiver.status, 'connected')
    def test_disconnected_capture_cannot_overwrite_restored_experiment(self):
        app = self.app
        app.signal_lab.set_data([i*.01 for i in range(101)], [9.]*101, name='用户打开的实验',
                                u=[.2]*101, r=[9.]*101)
        payload = copy.deepcopy(app.project_payload())
        # A manual publish is still allowed, and adopts its own target identity.
        self.assertTrue(app.debug_panel.publish())
        app.debug_panel.disconnect()
        app.restore_experiment(payload)
        selected = app.signal_lab.dataset
        self.clock = 10.
        tick(app.debug_panel)
        self.assertIs(app.signal_lab.dataset, selected)
        self.assertEqual(selected['name'], '用户打开的实验')
        self.assertEqual(selected['signal'], [9.]*101)
        self.assertFalse(app.debug_panel.live_analysis.get())


if __name__ == '__main__':
    unittest.main()
