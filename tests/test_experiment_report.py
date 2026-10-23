"""Evidence report export: pure rendering tests plus one real hidden App click."""
import json
import copy
import math
import tempfile
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tkinter import filedialog
from unittest.mock import patch

from controllab.core.acquisition_health import analyze_acquisition
from controllab.app import App
from controllab.core.control_core import Config, Trace, metrics, simulate
from controllab.core.diagnosis import DiagnosisItem, DiagnosisResult
from controllab.io.experiment_report import _decimate, _public_payload, build_report, render_html, write_report
from controllab.core.frequency_analysis import analyze_frequency
from controllab.core.response_review import compare_recording


def sample_trace(count=301):
    t = [i * 0.01 for i in range(count)]
    y = [1 - math.exp(-value / 0.2) for value in t]
    return Trace(t, [1.0] * count, y, [1.0] * count, y, [0.0] * count, "测试响应")


def pump(app, predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        app.update()
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise AssertionError("报告导出界面超出有界等待时限")
        time.sleep(.005)


class ReportRenderTests(unittest.TestCase):
    def test_report_contains_config_metrics_frequency_and_svg(self):
        config = Config()
        trace = simulate(config)
        frequency = analyze_frequency(config)
        report = build_report(config=config, trace=trace, metrics=metrics(trace, config.limit),
                              frequency=frequency, source={"name": "<实验> A&B", "kind": "单元测试"})
        text = render_html(report)
        self.assertIn("控制参数", text)
        self.assertIn("时域结果", text)
        self.assertIn("频域与极点", text)
        self.assertIn("名义闭环稳定", text)
        self.assertIn("<svg", text)
        self.assertIn("&lt;实验&gt; A&amp;B", text)
        self.assertNotIn("<实验>", text)
        self.assertIn("证据边界", text)

    def test_public_payload_is_strict_json_and_drops_waveforms(self):
        config = Config()
        trace = simulate(config)
        report = build_report(config=config, trace=trace, metrics=metrics(trace, config.limit))
        payload = _public_payload(report)
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        self.assertNotIn("magnitude_db", encoded)
        self.assertNotIn("real_y", encoded)
        self.assertEqual(payload["trace"]["points"], len(trace.t))
        self.assertNotIn("t", payload["trace"])

    def test_missing_optional_sections_are_explicit_placeholders(self):
        config = Config()
        trace = simulate(config)
        report = build_report(config=config, trace=trace, metrics=metrics(trace, config.limit))
        text = render_html(report)
        self.assertIn("没有频域结果", text)
        self.assertIn("没有采集体检快照", text)
        self.assertNotIn("诊断假设", text)
        self.assertNotIn("实测复盘", text)

    def test_frequency_stats_are_curated_not_dumped(self):
        config = Config()
        report = build_report(config=config, trace=simulate(config), metrics=metrics(simulate(config), config.limit),
                              frequency=analyze_frequency(config))
        text = render_html(report)
        visible = text.split("<details><summary>可复现数据")[0]
        self.assertIn("相位裕度", visible)
        self.assertIn("增益裕度", visible)
        self.assertNotIn("internal_state_count", visible)
        self.assertNotIn("refinement_limited", visible)
        self.assertNotIn("phase_margin_status", visible)

    def test_health_and_diagnosis_render_as_evidence(self):
        trace = sample_trace()
        health = analyze_acquisition(trace.t, trace.y, u=trace.u, r=trace.r, declared_dt=0.01)
        diagnosis = DiagnosisResult(
            items=[DiagnosisItem("sustained_limit_contact", "输入长时间接近限幅", "warning",
                                 ["u 在 2.0 s 后持续贴限幅"], ["降低幅值重测"], ["用 50% 幅值复测"])],
            stats={"sample_count": len(trace.t)}, warnings=["仅为待验证假设"], explanation="演示用诊断。")
        report = build_report(config=Config(), trace=trace, metrics=metrics(trace, 3.0), health=health,
                              diagnosis=diagnosis)
        text = render_html(report)
        self.assertIn("采集体检", text)
        self.assertIn("有效采样", text)
        self.assertIn("输入长时间接近限幅", text)
        self.assertIn("u 在 2.0 s 后持续贴限幅", text)
        self.assertIn("关注", text)
        self.assertIn("仅为待验证假设", text)

    def test_review_table_maps_reference_kind_and_model_metrics(self):
        config = Config()
        trace = sample_trace()
        comparison = compare_recording(trace.t, trace.r, trace.y, trace.u, config)
        report = build_report(config=config, trace=trace, metrics=metrics(trace, config.limit),
                              review={"comparison": comparison, "refinement": None, "goal": "均衡",
                                      "confirmed": True})
        text = render_html(report)
        self.assertIn("实测复盘", text)
        self.assertIn("常值", text)
        self.assertIn("模型预测", text)
        self.assertIn("超调量", text)

    def test_decimation_keeps_narrow_spikes_and_bounds_points(self):
        xs = list(range(20000))
        ys = [0.0] * 20000
        ys[12345] = 99.0
        points = _decimate(xs, ys, 800)
        self.assertLessEqual(len(points), 4000)
        self.assertIn(99.0, [value for _, value in points])

    def test_write_report_is_utf8_html(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_report(Path(folder) / "报告.html", build_report(config=Config(), trace=simulate(Config()),
                                                                          metrics=metrics(simulate(Config()), 3.0)))
            self.assertTrue(path.exists())
            text = path.read_text(encoding="utf-8")
            self.assertIn("<!DOCTYPE html>", text)
            self.assertIn("经典控制实验室", text)

    def test_report_requires_config(self):
        with self.assertRaises(ValueError):
            build_report(config=None)

    def test_weighted_pid_snapshot_describes_reference_bandwidth_and_unchanged_return_ratio(self):
        base = Config(kp=2., ki=1., kd=.05, dt=.02, duration=.6)
        config = replace(base, b=.3, c=.7, integral_separation=.2)
        baseline, weighted = analyze_frequency(base), analyze_frequency(config)
        self.assertAlmostEqual(baseline.stats['phase_margin_deg'], weighted.stats['phase_margin_deg'])
        self.assertAlmostEqual(baseline.stats['gain_margin_db'], weighted.stats['gain_margin_db'])
        self.assertNotAlmostEqual(baseline.stats['bandwidth_hz'], weighted.stats['bandwidth_hz'], places=4)
        report = build_report(config=config, frequency=weighted)
        boundaries = '\n'.join(report['caveats'])
        self.assertIn('Cr=b·Kp+I+c·D', boundaries)
        self.assertIn('Cy=Kp+I+D', boundaries)
        self.assertIn('跟踪带宽反映 b/c', boundaries)
        self.assertIn('积分开启时', boundaries)
        self.assertIn('局部线性化', boundaries)
        self.assertNotIn('两者都未进入裕度结论', boundaries)
        self.assertNotIn('频域段按 1-DOF', boundaries)

    def test_weighted_pid_missing_or_legacy_snapshot_does_not_claim_current_analysis(self):
        config = Config(b=.3, c=.7, integral_separation=.2)
        current = asdict(analyze_frequency(config))
        legacy = copy.deepcopy(current)
        for key in ('reference_weights', 'linearization_basis', 'integral_separation_threshold'):
            legacy['stats'].pop(key, None)
        mismatched = copy.deepcopy(current)
        mismatched['stats']['reference_weights'] = {'b': 1., 'c': 0.}
        for frequency in (None, legacy, mismatched):
            with self.subTest(frequency=frequency is None):
                report = build_report(config=config, frequency=frequency)
                self.assertIn('不能确认所列跟踪带宽已覆盖当前设置', '\n'.join(report['caveats']))
                self.assertNotIn('当前频域快照已包含参考通路', '\n'.join(report['caveats']))
                self.assertEqual(report['frequency'], frequency)

    def test_luenberger_current_snapshot_labels_actual_augmented_poles_and_timing(self):
        config = Config(controller='lqr', model='position', observer='luenberger', dt=.02, duration=.4, delay=.013)
        frequency = analyze_frequency(config)
        self.assertEqual(frequency.stats['pole_status'], 'computed')
        self.assertEqual(frequency.stats['pole_basis'], 'actual_luenberger_previous_posterior_velocity_and_delay')
        report = build_report(config=config, frequency=frequency)
        boundaries = '\n'.join(report['caveats'])
        self.assertIn('完整增广模型', boundaries)
        self.assertIn('上一拍后验速度反馈', boundaries)
        self.assertNotIn('理论极点仍按理想状态反馈', boundaries)
        self.assertIn('Luenberger 完整增广、一拍后验速度与执行时延', render_html(report))

    def test_luenberger_absent_old_or_unfinished_snapshot_cannot_be_upgraded_by_config(self):
        config = Config(controller='lqr', model='position', observer='luenberger', dt=.02, duration=.4)
        old = asdict(analyze_frequency(replace(config, observer='off')))
        for frequency in (None, old):
            report = build_report(config=config, frequency=frequency)
            boundaries = '\n'.join(report['caveats'])
            self.assertIn('未确认已覆盖观测器', boundaries)
            self.assertNotIn('已按对象、观测器', boundaries)
            self.assertEqual(report['frequency'], frequency)
            if frequency is not None:
                text = render_html(report)
                self.assertIn('频域快照所载', text)
                self.assertIn('缺少当前实现标记时请重新分析', text)
                self.assertNotIn('结论仅对应上面这一组模型', text)
        limited = asdict(analyze_frequency(config))
        limited['stats'].update(pole_status='state_limit', closed_loop_stable=None, bandwidth_hz=None)
        report = build_report(config=config, frequency=limited)
        self.assertIn('增广状态超过上限', '\n'.join(report['caveats']))
        self.assertNotIn('计算名义闭环极点与跟踪频响', '\n'.join(report['caveats']))

    def test_kalman_startup_snapshot_keeps_actual_analysis_unknown(self):
        config = Config(controller='lqr', model='second', observer='kalman', dt=.02, duration=.4)
        frequency = analyze_frequency(config)
        report = build_report(config=config, frequency=frequency)
        for key in ('closed_loop_stable', 'bandwidth_hz', 'spectral_radius'):
            self.assertIsNone(report['frequency']['stats'][key])
        self.assertEqual(report['frequency']['closed_loop_poles'], [])
        self.assertTrue(report['frequency']['stats']['ideal_reference_poles'])
        boundaries = '\n'.join(report['caveats'])
        self.assertIn('启动增益时变', boundaries)
        self.assertIn('实际闭环极点、跟踪带宽与稳定性未知', boundaries)
        self.assertIn('仅作参考', boundaries)
        text = render_html(report)
        self.assertIn('Kalman 启动时变未分析', text)
        self.assertIn('名义稳定性待确认', text)

    def test_old_kalman_snapshot_cannot_claim_time_varying_startup_was_analyzed(self):
        config = Config(controller='lqr', model='position', observer='kalman')
        old = asdict(analyze_frequency(replace(config, observer='off')))
        for frequency in (None, old):
            report = build_report(config=config, frequency=frequency)
            self.assertIn('未标明启动时变分析边界', '\n'.join(report['caveats']))
            self.assertNotIn('当前频域快照的实际闭环极点', '\n'.join(report['caveats']))
            self.assertEqual(report['frequency'], frequency)

    def test_mpc_terminal_reference_never_becomes_actual_observer_closed_loop(self):
        config = Config(controller='mpc', model='position', observer='luenberger', dt=.02, duration=.4, horizon=5)
        frequency = analyze_frequency(config)
        report = build_report(config=config, frequency=frequency)
        boundaries = '\n'.join(report['caveats'])
        self.assertIn('仅为无执行时延的终端 LQR 理想设计参考', boundaries)
        self.assertIn('受约束 MPC 的实际闭环极点', boundaries)
        self.assertNotIn('已按对象、观测器', boundaries)
        self.assertIsNone(report['frequency']['stats']['closed_loop_stable'])
        self.assertIn('仅终端 LQR 参照', render_html(report))
        absent = build_report(config=config)
        self.assertIn('缺少终端设计参考的分析标记', '\n'.join(absent['caveats']))

    def test_pid_observer_option_is_not_evidence_for_observer_frequency_model(self):
        config = Config(observer='luenberger')
        report = build_report(config=config, frequency=analyze_frequency(config))
        boundaries = '\n'.join(report['caveats'])
        self.assertIn('当前 PID/串级不使用', boundaries)
        self.assertNotIn('当前 Luenberger 频域快照已按', boundaries)


class ReportUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = patch.object(App, "reveal", lambda app: app.withdraw())
        cls.patch_load = patch.object(App, "load_step_preferences", return_value=False)
        cls.patches.start()
        cls.patch_load.start()
        cls.app, cls.errors = App(), []
        cls.app.report_callback_exception = lambda kind, value, trace: cls.errors.append(f"{kind.__name__}: {value}")
        if cls.app._startup_id is not None:
            cls.app.after_cancel(cls.app._startup_id)
            cls.app._startup_id = None
        cls.app.auto.set(False)
        cls.app.set_config(Config())
        cls.app.run()

    @classmethod
    def tearDownClass(cls):
        cls.patch_load.stop()
        cls.patches.stop()
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for name in ("pending", "_startup_id", "_sim_poll_id", "_usage_poll_id"):
            token = getattr(app, name, None)
            if token is not None:
                app.after_cancel(token)
        app.destroy()

    def test_export_report_button_writes_self_contained_html(self):
        self.assertIsNotNone(self.app.trace)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "实验报告.html"
            with patch.object(filedialog, "asksaveasfilename", return_value=str(target)), \
                    patch('controllab.app.messagebox.showerror') as showerror:
                self.assertTrue(self.app.export_report())
            self.assertFalse(showerror.called)
            self.assertTrue(target.exists())
            text = target.read_text(encoding="utf-8")
            self.assertIn("实验报告", text)
            self.assertIn("控制参数", text)
            self.assertIn("频域与极点", text)
            self.assertIn("<svg", text)
            self.assertIn(str(asdict(self.app.last_config)["dt"]), text)
