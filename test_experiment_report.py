"""Evidence report export: pure rendering tests plus one real hidden App click."""
import json
import math
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from tkinter import filedialog
from unittest.mock import patch

from acquisition_health import analyze_acquisition
from app import App
from control_core import Config, Trace, metrics, simulate
from diagnosis import DiagnosisItem, DiagnosisResult
from experiment_report import _decimate, _public_payload, build_report, render_html, write_report
from frequency_analysis import analyze_frequency
from response_review import compare_recording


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
                    patch("app.messagebox.showerror") as showerror:
                self.assertTrue(self.app.export_report())
            self.assertFalse(showerror.called)
            self.assertTrue(target.exists())
            text = target.read_text(encoding="utf-8")
            self.assertIn("实验报告", text)
            self.assertIn("控制参数", text)
            self.assertIn("频域与极点", text)
            self.assertIn("<svg", text)
            self.assertIn(str(asdict(self.app.last_config)["dt"]), text)
