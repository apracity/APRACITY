"""Actual hidden App: telemetry provenance, metadata and background health checks.

No physical COM port can be opened. Parser fixtures are independently encoded;
only the algorithm call boundary is gated to make cancellation races repeatable.
"""
import copy
import csv
import json
import math
import tempfile
import threading
import time
import tkinter as tk
import unittest
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from controllab.core.acquisition_health import analyze_acquisition
from controllab.app import App, ROOT
from controllab.core.control_core import Config
from controllab.core.data_analysis import ALGORITHMS
from controllab.io.experiment_state import load_project, save_project
from controllab.io.serial_transport import ProtocolParser, encode_frame


def pump(app, predicate, timeout=12):
    deadline = time.monotonic()+timeout
    while True:
        app.update()
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise AssertionError("采样体检界面超出有界等待时限")
        time.sleep(.005)


def cl1_fixture(count=256):
    parser = ProtocolParser()
    data = b''.join(encode_frame((0xFFFFFFA0+i+2*(i >= 100)) & 0xFFFFFFFF,
                    5000+i*10, .4*math.sin(i*.13), 1+.04*math.sin(i*.09), 1.)
                    for i in range(count))
    frames = parser.feed(data)
    assert len(frames) == count
    return parser, frames


class HealthUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_dir = ROOT/'verification'/'health_ui'
        cls.fixture_dir.mkdir(parents=True, exist_ok=True)
        cls.patches = ExitStack()
        cls.patches.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        cls.hardware = cls.patches.enter_context(patch('controllab.ui.debug_ui.SerialReceiver',
            side_effect=AssertionError('本测试禁止访问真实 COM 设备')))
        cls.patches.enter_context(patch('controllab.io.serial_transport.SerialReceiver',
            side_effect=AssertionError('本测试禁止访问真实串口')))
        cls.patches.enter_context(patch.object(App, 'reveal', lambda app: app.withdraw()))
        cls.patches.enter_context(patch.object(App, 'load_step_preferences', return_value=False))
        cls.app, cls.errors = App(), []
        cls.app.report_callback_exception = lambda kind, value, trace: cls.errors.append(f'{kind.__name__}: {value}')
        if cls.app._startup_id:
            cls.app.after_cancel(cls.app._startup_id)
            cls.app._startup_id = None
        cls.app.auto.set(False)
        cls.app.set_config(Config())
        cls.app.run()

    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for name in ('pending', '_startup_id', '_sim_poll_id', '_usage_poll_id'):
            token = getattr(app, name, None)
            if token is not None:
                app.after_cancel(token)
        panels = (app.capture_health, app.review_health, app.frequency_panel, app.review_panel,
                  app.tuning_panel, app.signal_lab, app.identification, app.debug_panel)
        for panel in panels:
            panel.shutdown()
        for panel in panels:
            worker = getattr(panel, '_worker', None)
            if worker is not None:
                worker.join(3)
        if app._sim_thread is not None:
            app._sim_thread.join(3)
        app.destroy()
        cls.patches.close()
        if cls.errors:
            raise AssertionError(cls.errors)

    def setUp(self):
        app = self.app
        app.auto.set(False)
        app.signal_lab.auto.set(False)
        app.cancel_simulation()
        for panel in (app.capture_health, app.review_health, app.review_panel, app.tuning_panel):
            panel.cancel()
        pump(app, lambda: all(p._worker is None for p in
            (app.capture_health, app.review_health, app.review_panel, app.tuning_panel))
            and app._sim_thread is None and app._sim_waiting is None)
        app.debug_panel.disconnect()
        app.debug_panel.rows.clear()
        app.debug_panel.demo_parser = None
        app.debug_panel.receiver = None
        app.identification.clear()
        app.review_panel.restore_state(None)
        app.set_config(Config())
        app.signal_lab.algorithm.set(ALGORITHMS['raw'])
        app.capture_health.source.set('当前采集记录')
        app.capture_health.bandwidth.set('')
        app.review_health.bandwidth.set('')
        app.show_page('debug')

    def tearDown(self):
        self.assertEqual(self.errors, [], 'Tk callback exception')
        self.hardware.assert_not_called()

    def capture(self):
        parser, frames = cl1_fixture()
        self.app.debug_panel.rows = frames
        self.app.debug_panel.demo_parser = parser
        self.app.debug_panel.source_name = '独立 CL1 原始记录'
        return frames

    def imported(self):
        self.capture()
        data = self.app.debug_panel.recording()
        self.app.signal_lab.set_data(data['t'], data['signal'], name='独立导入记录',
            u=data['u'], r=data['r'], seq=data['seq'], transport_stats=data['transport_stats'])
        return data

    def review(self):
        self.imported()
        self.assertTrue(self.app.review_panel.use_current_recording())
        self.app.review_panel.register_config(Config(), confirmed=True)
        return self.app.review_health

    def finish(self, panel):
        pump(self.app, lambda: panel._worker is None)

    def test_debug_source_raw_device_clock_gap_and_wrap(self):
        frames = self.capture()
        app, panel = self.app, self.app.capture_health
        app.open_capture_health()
        self.assertEqual(app.debug_panel.notebook.select(), str(app.capture_health_page))
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertIsNotNone(panel.result, panel.note.get())
        self.assertEqual(panel.result.stats['sample_count'], len(frames))
        self.assertEqual(panel.result.stats['sequence_missing_count'], 2)
        self.assertEqual(panel.result.stats['sequence_wrap_count'], 1)
        self.assertAlmostEqual(panel.result.stats['effective_fs'], 100.)
        self.assertEqual(panel.snapshot['record']['y'], [f.y for f in frames])
        self.assertEqual(len(panel.table.get_children()), len(panel.result.rows))
        self.assertEqual(panel.values['effective_fs'].cget('text'), '100')

    def test_imported_source_uses_raw_samples_and_preserves_metadata(self):
        data = self.imported()
        app, panel = self.app, self.app.capture_health
        app.signal_lab.algorithm.set(ALGORITHMS['lowpass'])
        app.signal_lab.rebuild_parameters()
        self.assertNotEqual(app.signal_lab.result.processed, data['signal'])
        panel.source.set('当前导入记录')
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertEqual(panel.snapshot['record']['y'], data['signal'])
        self.assertEqual(panel.snapshot['record']['seq'], data['seq'])
        self.assertEqual(panel.result.stats['transport_stats']['sequence_gaps'], 2)

    def test_device_same_millisecond_frames_show_timestamp_error_inside_app(self):
        parser = ProtocolParser()
        frames = parser.feed(b''.join(encode_frame(i, ms, 0., i*.1, 1.)
            for i, ms in enumerate((0, 10, 10, 20, 30))))
        self.assertEqual(len(frames), 5)
        self.app.debug_panel.rows = frames
        self.app.debug_panel.demo_parser = parser
        panel = self.app.capture_health
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertIsNotNone(panel.result, panel.note.get())
        self.assertEqual(panel.result.stats['duplicate_timestamp_count'], 1)
        self.assertIsNone(panel.result.stats['effective_fs'])
        self.assertEqual(panel.values['effective_fs'].cget('text'), '—')
        entries = [panel.table.item(i, 'values') for i in panel.table.get_children()]
        self.assertTrue(any('时间戳错误' in row[0] and row[2] == '先修复' for row in entries))

    def test_window_sequence_count_is_not_added_to_session_transport_gaps(self):
        self.capture()
        app, panel = self.app, self.app.capture_health
        data = app.debug_panel.recording(limit=50)
        # Both missing device sequences were before this final 50-point window.
        self.assertEqual(data['transport_stats']['sequence_gaps'], 2)
        app.signal_lab.set_data(data['t'], data['signal'], name='会话末尾窗口',
            u=data['u'], r=data['r'], seq=data['seq'], transport_stats=data['transport_stats'])
        panel.source.set('当前导入记录')
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertEqual(panel.result.stats['sequence_missing_count'], 0)
        self.assertEqual(panel.result.stats['transport_stats']['sequence_gaps'], 2)
        entries = [panel.table.item(i, 'values') for i in panel.table.get_children()]
        self.assertTrue(any('来源会话缺失序号' in row[0] and '不是本窗口' in row[0] and '2' in row[1]
                            for row in entries))

    def test_review_source_uses_registered_config_and_displays_actual_diagnosis(self):
        panel = self.review()
        # Current simulation settings are intentionally different from deployment.
        self.app.set_config(replace(Config(), dt=.02, kp=2.))
        self.app.open_review_health()
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertIsNotNone(panel.result, panel.note.get())
        self.assertIsNotNone(panel.diagnosis)
        self.assertEqual(panel.snapshot['config']['dt'], .01)
        self.assertEqual(panel.snapshot['config']['kp'], 1.6)
        self.assertNotIn('timing_mismatch', [i.code for i in panel.diagnosis.items])
        self.assertEqual(panel.result.stats['sequence_missing_count'], 2)
        self.assertEqual(self.app.review_panel.record['seq'], panel.snapshot['record']['seq'])

    def test_review_saturation_shows_evidence_verify_and_next_experiment(self):
        panel = self.review()
        self.app.review_panel.record['u'] = [3.]*len(self.app.review_panel.record['t'])
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertIn('sustained_limit_contact', [i.code for i in panel.diagnosis.items])
        selected = next(i for i, item in enumerate(panel.diagnosis.items) if item.code == 'sustained_limit_contact')
        panel.diagnosis_table.selection_set(str(selected))
        panel.show_diagnosis()
        text = panel.diagnosis_text.get('1.0', 'end')
        for phrase in ('已观察到的证据', '怎样验证', '下一轮实验', '可达'):
            self.assertIn(phrase, text)

    def test_cancel_rejects_late_background_result(self):
        self.capture()
        panel = self.app.capture_health
        entered, release = threading.Event(), threading.Event()
        def gated(*args, **kwargs):
            result = analyze_acquisition(*args, **kwargs)
            entered.set()
            self.assertTrue(release.wait(5), 'test gate timed out')
            return result
        with patch('controllab.core.acquisition_health.analyze_acquisition', side_effect=gated):
            self.assertTrue(panel.start())
            pump(self.app, entered.is_set)
            panel.cancel()
            release.set()
            self.finish(panel)
        self.assertIsNone(panel.result)
        self.assertIsNone(panel.snapshot)
        self.assertIn('取消', panel.note.get())
        self.assertEqual(str(panel.start_button.cget('state')), 'normal')

    def test_config_changed_during_worker_rejects_result_from_old_config(self):
        self.capture()
        panel = self.app.capture_health
        entered, release = threading.Event(), threading.Event()
        def gated(*args, **kwargs):
            result = analyze_acquisition(*args, **kwargs)
            entered.set()
            self.assertTrue(release.wait(5), 'test gate timed out')
            return result
        with patch('controllab.core.acquisition_health.analyze_acquisition', side_effect=gated):
            self.assertTrue(panel.start())
            pump(self.app, entered.is_set)
            self.app.set_config(replace(Config(), kp=2.))
            release.set()
            self.finish(panel)
        self.assertIsNone(panel.result)
        self.assertIsNone(panel.snapshot)
        self.assertIn('改变', panel.note.get())

    def test_config_changed_after_completion_invalidates_visible_and_exported_result(self):
        self.capture()
        panel = self.app.capture_health
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertIsNotNone(panel.result)
        self.app.set_config(replace(Config(), dt=.02))
        pump(self.app, lambda: panel.result is None)
        self.assertEqual(panel.table.get_children(), ())
        with patch('controllab.ui.health_ui.filedialog.asksaveasfilename') as dialog:
            self.assertFalse(panel.export())
            dialog.assert_not_called()

    def test_invalid_optional_bandwidth_is_rejected_before_worker(self):
        self.capture()
        panel = self.app.capture_health
        for value in ('nan', '0', '-1', 'inf', '不是频率'):
            panel.bandwidth.set(value)
            self.assertFalse(panel.start())
            self.assertIsNone(panel._worker)
            self.assertIn('未开始', panel.note.get())

    def test_bandwidth_screening_table_uses_backend_units_and_error(self):
        self.capture()
        panel = self.app.capture_health
        panel.bandwidth.set('20')
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertTrue(panel.values['sampling_ratio'].cget('text').startswith('5'))
        self.assertIn('先修正', panel.values['sampling_ratio'].cget('text'))
        entries = [panel.table.item(i, 'values') for i in panel.table.get_children()]
        self.assertTrue(any('采样频率 / 声明带宽' in row[0] and row[2] == '先修复' for row in entries))
        self.assertIn('不能仅凭此断言不稳定', panel.detail_text.get('1.0', 'end'))

    def test_no_device_sequence_csv_does_not_report_zero_loss(self):
        parser = ProtocolParser('csv')
        payload = b't_ms,u,y,r\n'+b''.join(f'{5000+i*10},0.5,{1+i*.001},1\n'.encode() for i in range(100))
        frames = parser.feed(payload)
        self.assertEqual(len(frames), 100)
        self.assertTrue(all(not f.seq_from_device for f in frames))
        self.app.debug_panel.rows = frames
        self.app.debug_panel.demo_parser = parser
        data = self.app.debug_panel.recording()
        self.assertIsNone(data['seq'])
        self.assertNotIn('sequence_gaps', data['transport_stats'])
        panel = self.app.capture_health
        self.assertTrue(panel.start())
        self.finish(panel)
        self.assertIsNone(panel.result.stats['sequence_missing_count'])
        entries = [panel.table.item(i, 'values') for i in panel.table.get_children()]
        self.assertTrue(any('丢帧' in row[0] and '未知' in row[1] for row in entries))

    def test_parser_provenance_distinguishes_real_and_generated_sequences(self):
        _, cl1 = cl1_fixture(5)
        csv_parser = ProtocolParser('csv')
        csv_frames = csv_parser.feed(b'seq,t_ms,u,y,r\n9,10,0,0,1\n10,20,0,0,1\n')
        no_seq_parser = ProtocolParser('csv')
        no_seq_frames = no_seq_parser.feed(b't_ms,u,y,r\n10,0,0,1\n20,0,0,1\n')
        self.assertTrue(all(f.seq_from_device for f in cl1+csv_frames))
        self.assertTrue(all(not f.seq_from_device for f in no_seq_frames))
        self.assertEqual([f.seq for f in no_seq_frames], [0, 1])

    def test_csv_import_sequence_mapping_and_experiment_roundtrip(self):
        app, lab = self.app, self.app.signal_lab
        _, frames = cl1_fixture()
        with tempfile.TemporaryDirectory(dir=self.fixture_dir) as directory:
            fixture = Path(directory)/'device.csv'
            with fixture.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(['timestamp_ms', 'y', 'u', 'r', 'seq'])
                writer.writerows((f.t_ms, f.y, f.u, f.r, f.seq) for f in frames)
            self.assertTrue(lab.open_import(fixture))
            self.assertEqual(lab.import_vars[7].get(), 'seq')
            self.assertTrue(lab.import_accept())
            expected_seq = [f.seq for f in frames]
            self.assertEqual(lab.dataset['seq'], expected_seq)
            self.assertAlmostEqual(lab.dataset['t'][1], .01)
            app.review_panel.set_recording(lab.dataset)
            app.review_panel.register_config(Config(), confirmed=True)
            experiment = Path(directory)/'metadata.clab.json'
            save_project(experiment, app.project_payload())
            payload = load_project(experiment)
            self.assertEqual(payload['dataset']['seq'], expected_seq)
            self.assertEqual(payload['review']['record']['seq'], expected_seq)
            lab.load_demo()
            app.review_panel.restore_state(None)
            app.restore_experiment(payload)
            pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
            self.assertEqual(lab.dataset['seq'], expected_seq)
            self.assertEqual(app.review_panel.record['seq'], expected_seq)

    def test_source_transport_counters_survive_full_experiment_roundtrip(self):
        data = self.imported()
        app = self.app
        app.review_panel.set_recording(app.signal_lab.dataset)
        app.review_panel.register_config(Config())
        payload = app.project_payload()
        self.assertEqual(payload['dataset']['transport_stats'], data['transport_stats'])
        self.assertEqual(payload['review']['record']['transport_stats'], data['transport_stats'])
        with tempfile.TemporaryDirectory(dir=self.fixture_dir) as directory:
            path = Path(directory)/'stats.clab.json'
            save_project(path, payload)
            app.restore_experiment(load_project(path))
            pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
        self.assertEqual(app.signal_lab.dataset['transport_stats'], data['transport_stats'])
        self.assertEqual(app.review_panel.record['source']['transport_stats'], data['transport_stats'])

    def test_invalid_signal_metadata_rejected_atomically(self):
        data = self.imported()
        lab = self.app.signal_lab
        original, result = copy.deepcopy(lab.dataset), lab.result
        for kwargs in ({'seq': [1]}, {'seq': [True]*len(data['t'])},
                       {'seq': [0.5]*len(data['t'])}, {'transport_stats': {'crc_errors': -1}},
                       {'transport_stats': {'sequence_gaps': float('nan')}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                lab.set_data(data['t'], data['signal'], name='不能覆盖', u=data['u'], r=data['r'], **kwargs)
            self.assertEqual(lab.dataset, original)
            self.assertIs(lab.result, result)

    def test_invalid_review_metadata_rejected_atomically(self):
        self.review()
        panel, lab = self.app.review_panel, self.app.signal_lab
        original = copy.deepcopy(panel.record)
        for metadata in ({'seq': [1]}, {'seq': [2**32]*len(lab.dataset['t'])},
                         {'transport_stats': {'queue_dropped': 1.2}}):
            bad = copy.deepcopy(lab.dataset)
            bad.update(metadata)
            self.assertFalse(panel.set_recording(bad))
            self.assertEqual(panel.record, original)
            self.assertIn('元数据无效', panel.note.get())

    def test_invalid_saved_metadata_does_not_partially_restore_project(self):
        self.review()
        app = self.app
        original = copy.deepcopy(app.project_payload())
        for section in ('dataset', 'review'):
            bad = copy.deepcopy(original)
            dataset = bad['dataset'] if section == 'dataset' else bad['review']['record']
            dataset['seq'] = [0]
            with self.subTest(section=section), self.assertRaises(ValueError):
                app.restore_experiment(bad)
            self.assertEqual(app.project_payload(), original)

    def test_exported_health_json_has_fixed_raw_snapshot_and_finite_metrics(self):
        self.capture()
        panel = self.app.capture_health
        self.assertTrue(panel.start())
        self.finish(panel)
        with tempfile.TemporaryDirectory(dir=self.fixture_dir) as directory:
            path = Path(directory)/'health.json'
            with patch('controllab.ui.health_ui.filedialog.asksaveasfilename', return_value=str(path)):
                self.assertTrue(panel.export())
            payload = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(payload['health']['stats']['sequence_missing_count'], 2)
        self.assertEqual(payload['snapshot']['record']['seq'], panel.snapshot['record']['seq'])
        self.assertEqual(payload['snapshot']['config'], asdict(Config()))
        self.assertIsNone(payload['diagnosis'])
        json.dumps(payload, allow_nan=False)

    def test_no_record_and_missing_deployment_context_fail_without_worker_crash(self):
        panel = self.app.capture_health
        self.assertFalse(panel.start())
        self.assertIn('没有记录', panel.note.get())
        self.imported()
        self.app.review_panel.use_current_recording()
        self.assertTrue(self.app.review_health.start())
        self.finish(self.app.review_health)
        self.assertIsNone(self.app.review_health.diagnosis)
        self.assertIn('实机参数', self.app.review_health.note.get())

    def test_export_of_synthetic_csv_sequence_does_not_relabel_it_as_device_seq(self):
        parser = ProtocolParser('csv')
        frames = parser.feed(b't_ms,u,y,r\n'+b''.join(f'{10*i},0,{i*.01},1\n'.encode() for i in range(20)))
        self.app.debug_panel.rows = frames
        with tempfile.TemporaryDirectory(dir=self.fixture_dir) as directory:
            path = Path(directory)/'received.csv'
            with patch('controllab.ui.debug_ui.filedialog.asksaveasfilename', return_value=str(path)):
                self.app.debug_panel.export_capture()
            with path.open(encoding='utf-8-sig', newline='') as stream:
                header = next(csv.reader(stream))
            self.assertNotIn('seq', header)
            self.assertIn('received_row', header)
            self.assertTrue(self.app.signal_lab.open_import(path))
            self.assertEqual(self.app.signal_lab.import_vars[7].get(), '（无）')
            self.assertTrue(self.app.signal_lab.import_accept())
            self.assertNotIn('seq', self.app.signal_lab.dataset)

    def test_preimport_raw_mapping_reports_bad_time_without_committing_signal_data(self):
        self.imported()
        app, lab, panel = self.app, self.app.signal_lab, self.app.capture_health
        original, processed = copy.deepcopy(lab.dataset), lab.result
        cases = (([5000, 5010, 5010, 5020, 5030, 5040], 'duplicate_timestamp_count'),
                 ([5000, 5020, 5010, 5030, 5040, 5050], 'backward_timestamp_count'))
        with tempfile.TemporaryDirectory(dir=self.fixture_dir) as directory:
            for timestamps, counter in cases:
                with self.subTest(counter=counter):
                    path = Path(directory)/(counter+'.csv')
                    with path.open('w', encoding='utf-8-sig', newline='') as stream:
                        writer = csv.writer(stream)
                        writer.writerow(['t_ms', 'y', 'u', 'r', 'seq'])
                        writer.writerows((ms, i*.1, .4, 1., i) for i, ms in enumerate(timestamps))
                    app.show_page('signal')
                    self.assertTrue(lab.open_import(path))
                    # This action is deliberately before normal validation and
                    # must not call the setter for the last usable experiment.
                    with patch.object(lab, 'set_data', side_effect=AssertionError('不能提交异常时间数据')) as setter:
                        self.assertTrue(lab.import_inspect(), lab.import_error.get())
                        self.finish(panel)
                        setter.assert_not_called()
                    self.assertEqual(app.current_page, 'debug')
                    self.assertEqual(panel.source.get(), '导入前原始映射')
                    self.assertIsNotNone(panel.result, panel.note.get())
                    self.assertFalse(panel.result.stats['timestamps_valid'])
                    self.assertEqual(panel.result.stats[counter], 1)
                    self.assertIsNone(panel.result.stats['effective_fs'])
                    self.assertEqual(panel.snapshot['record']['t'], [ms/1000 for ms in timestamps])
                    self.assertEqual(lab.dataset, original)
                    self.assertIs(lab.result, processed)
                    lab.cancel_import()

    def test_health_tabs_use_compact_context_and_restore_setup_without_new_window(self):
        self.review()
        app, review, debug = self.app, self.app.review_panel, self.app.debug_panel
        original_geometry = app.geometry()
        def buttons(widget):
            found = []
            for child in widget.winfo_children():
                if isinstance(child, ttk.Button):
                    found.append(child)
                found.extend(buttons(child))
            return found
        def button(widget, text):
            matches = [candidate for candidate in buttons(widget) if candidate.cget('text') == text]
            self.assertEqual(len(matches), 1, text)
            return matches[0]
        try:
            # Map only the application's own root, outside the visible desktop;
            # Tk's ismapped contract cannot be checked on a withdrawn root.
            app.geometry('1180x760+20000+20000')
            app.deiconify()
            pump(app, lambda: bool(app.winfo_ismapped()))
            with patch('tkinter.Toplevel', wraps=tk.Toplevel) as windows:
                app.open_review_health()
                app.update()
                self.assertEqual(review.notebook.index('current'), 4)
                self.assertTrue(review.compact_context.winfo_ismapped())
                self.assertFalse(review.setup_panel.winfo_ismapped())
                self.assertFalse(review.action_panel.winfo_ismapped())
                self.assertTrue(app.review_health.start_button.winfo_ismapped())
                for label in ('回采集补充记录', '核对控制参数', '查看频域体检'):
                    self.assertTrue(button(app.review_health, label).winfo_ismapped(), label)
                button(review.compact_context, '返回记录与实机设置').invoke()
                app.update()
                self.assertEqual(review.notebook.index('current'), 0)
                self.assertFalse(review.compact_context.winfo_ismapped())
                self.assertTrue(review.setup_panel.winfo_ismapped())
                self.assertTrue(review.compare_button.winfo_ismapped())
                app.open_capture_health()
                app.update()
                self.assertEqual(debug.notebook.select(), str(app.capture_health_page))
                self.assertTrue(debug.compact_connection.winfo_ismapped())
                self.assertFalse(debug.connection_toolbar.winfo_ismapped())
                self.assertTrue(app.capture_health.start_button.winfo_ismapped())
                for label in ('回采集补充记录', '核对控制参数', '查看频域体检'):
                    self.assertTrue(button(app.capture_health, label).winfo_ismapped(), label)
                button(debug.compact_connection, '返回连接与波形').invoke()
                app.update()
                self.assertEqual(debug.notebook.index('current'), 0)
                self.assertFalse(debug.compact_connection.winfo_ismapped())
                self.assertTrue(debug.connection_toolbar.winfo_ismapped())
                self.assertTrue(debug.port_box.winfo_ismapped())
                self.assertEqual(windows.call_count, 0)
                self.assertEqual((app.winfo_width(), app.winfo_height()), (1180, 760))
        finally:
            app.withdraw()
            app.geometry(original_geometry)


if __name__ == '__main__':
    unittest.main()
