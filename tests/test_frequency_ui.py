"""Frequency UI lifecycle, provenance and genuine logarithmic-axis checks."""
import copy
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from controllab.core.control_core import Config, SimulationCancelled
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.frequency_plot import FrequencyPlot
from controllab.ui.frequency_ui import FrequencyPanel, format_metric


@dataclass
class FixtureResult:
    f_hz: list = field(default_factory=lambda: [.1, 1., 10.])
    magnitude_db: list = field(default_factory=lambda: [20., 0., -20.])
    phase_deg: list = field(default_factory=lambda: [-90., -135., -170.])
    sensitivity_db: list = field(default_factory=lambda: [-20., 1., 0.])
    closed_loop_db: list = field(default_factory=lambda: [0., -3., -20.])
    open_loop_poles: list = field(default_factory=lambda: [[1., 0.], [.96, 0.]])
    closed_loop_poles: list = field(default_factory=lambda: [[.9, .04], [.9, -.04]])
    zeros: list = field(default_factory=lambda: [[.8, 0.]])
    stats: dict = field(default_factory=lambda: {
        "phase_margin_deg": 45., "gain_margin_db": None,
        "phase_margin_status": "finite", "gain_margin_status": "no_crossing",
        "gain_crossings": [{"frequency_hz": 1., "phase_deg": -135., "phase_margin_deg": 45., "delay_phase_deg": 0.}],
        "phase_crossings": [], "closed_loop_stable": True,
        "bandwidth_hz": 1., "fs_hz": 100., "fs_over_bandwidth": 100., "ms": 1.12, "delay_s": 0.,
    })
    warnings: list = field(default_factory=lambda: ["测试对象的名义线性模型。"])
    explanation: str = "控制器与 ZOH 对象均使用离散 z 域；多交越逐项列出。"
    method: str = "pid_discrete"


def pump(root, predicate=lambda: True, timeout=4):
    end = time.monotonic()+timeout
    while True:
        root.update()
        if predicate():
            return
        if time.monotonic() > end:
            raise AssertionError("Frequency UI action exceeded its bounded timeout")
        time.sleep(.005)


class FrequencyUITests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1000x620")
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, trace: self.errors.append(f"{kind.__name__}: {value}")
        apply_styles(self.root, "Microsoft YaHei UI")
        self.config = Config()
        self.status = tk.StringVar(self.root)
        self.returned = []
        self.panel = FrequencyPanel(self.root, None, PALETTE, "Microsoft YaHei UI", self.status,
                                    lambda: self.config, lambda: self.returned.append(True))
        self.panel.pack(fill="both", expand=True)
        self.root.update_idletasks()

    def tearDown(self):
        self.panel.shutdown()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def accept_fixture(self):
        result = FixtureResult()
        self.panel.accept_result(result)
        return result

    def test_scalar_format_keeps_empty_distinct_from_finite_and_rejects_nonfinite(self):
        self.assertEqual(format_metric(None, empty="不适用"), "不适用")
        self.assertEqual(format_metric(0., " dB"), "0 dB")
        self.assertEqual(format_metric(45., "°"), "45°")
        for invalid in (float("nan"), float("inf"), True, "3"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                format_metric(invalid)

    def test_display_distinguishes_no_crossing_from_inapplicable(self):
        result = self.accept_fixture()
        self.assertEqual(self.panel.metric_values["pm"].get(), "45°")
        self.assertEqual(self.panel.metric_values["gm"].get(), "无交越")
        self.assertEqual(self.panel.metric_values["stable"].get(), "名义稳定")
        result.stats.update(phase_margin_deg=None, phase_margin_status="not_applicable", gain_margin_status="not_applicable", closed_loop_stable=None)
        result.method = "mpc_terminal_lqr"
        self.panel.accept_result(result)
        self.assertEqual(self.panel.metric_values["pm"].get(), "不适用")
        self.assertEqual(self.panel.metric_values["gm"].get(), "不适用")
        self.assertEqual(self.panel.metric_values["stable"].get(), "未判定")

    def test_incomplete_crossing_search_never_looks_like_absent_crossing(self):
        result = FixtureResult()
        result.stats.update(phase_margin_deg=None, gain_margin_db=None, phase_margin_status="coverage_limited", gain_margin_status="coverage_limited")
        self.panel.accept_result(result)
        self.assertEqual(self.panel.metric_values["pm"].get(), "范围受限")
        self.assertEqual(self.panel.metric_values["gm"].get(), "范围受限")
        self.assertIn("未完成", self.panel.metric_states["pm"].get())

    def test_continuum_of_unity_gain_does_not_show_a_single_phase_margin(self):
        result = FixtureResult()
        result.stats.update(phase_margin_deg=None, phase_margin_status="continuum")
        self.panel.accept_result(result)
        self.assertEqual(self.panel.metric_values["pm"].get(), "连续交越")
        self.assertEqual(self.panel.metric_states["pm"].get(), "单值裕度不适用")

    def test_current_snapshot_is_independent_and_parameter_changes_preserve_but_mark_plot(self):
        self.accept_fixture()
        series = copy.deepcopy(self.panel.plots["magnitude"].series)
        self.assertEqual(asdict(self.panel.analyzed_config), asdict(self.config))
        self.assertIsNot(self.panel.analyzed_config, self.config)
        self.config.kp += .1
        self.panel.refresh_config()
        self.assertIsNone(self.panel.result)
        self.assertIsNone(self.panel.analyzed_config)
        self.assertEqual(self.panel.plots["magnitude"].series, series)
        self.assertIn("上次曲线", self.panel.progress_note.get())
        self.assertEqual(self.panel.metric_states["stable"].get(), "待重新分析")

    def test_nonfinite_result_rejected_before_replacing_verified_result(self):
        good = self.accept_fixture()
        bad = FixtureResult()
        bad.stats["ms"] = float("inf")
        with self.assertRaises(ValueError):
            self.panel.accept_result(bad)
        self.assertIs(self.panel.result, good)
        self.assertEqual(self.panel.metric_values["ms"].get(), "1.12")

    def test_invalid_config_does_not_start_worker_or_leave_current_result(self):
        self.accept_fixture()
        self.config.dt = 0.
        self.assertFalse(self.panel.start())
        self.assertIsNone(self.panel._worker)
        self.assertIsNone(self.panel.result)
        self.assertIn("未开始", self.status.get())

    def test_async_result_does_not_modify_control_parameters(self):
        before = asdict(self.config)
        fixture = FixtureResult()
        with patch('controllab.core.frequency_analysis.analyze_frequency', return_value=fixture):
            self.assertTrue(self.panel.start())
            pump(self.root, lambda: self.panel._worker is None)
        self.assertIs(self.panel.result, fixture)
        self.assertEqual(asdict(self.config), before)
        self.assertEqual(str(self.panel.start_button.cget("state")), "normal")

    def test_cancel_discards_worker_that_ignores_cancellation(self):
        entered, released = threading.Event(), threading.Event()
        tokens = []
        def slow_result(config, cancel_event=None):
            tokens.append(cancel_event)
            entered.set()
            released.wait(2)
            return FixtureResult()
        with patch('controllab.core.frequency_analysis.analyze_frequency', side_effect=slow_result):
            self.assertTrue(self.panel.start())
            self.assertTrue(entered.wait(1))
            try:
                self.panel.cancel()
                self.assertTrue(tokens[0].is_set())
                self.assertFalse(self.panel.start())
            finally:
                released.set()
            pump(self.root, lambda: self.panel._worker is None)
        self.assertIsNone(self.panel.result)
        self.assertIsNone(self.panel.analyzed_config)
        self.assertEqual(str(self.panel.start_button.cget("state")), "normal")

    def test_parameter_change_during_analysis_discards_previous_snapshot(self):
        entered, released = threading.Event(), threading.Event()
        def slow_result(config, cancel_event=None):
            entered.set()
            released.wait(2)
            return FixtureResult()
        with patch('controllab.core.frequency_analysis.analyze_frequency', side_effect=slow_result):
            self.assertTrue(self.panel.start())
            self.assertTrue(entered.wait(1))
            try:
                self.config.kp += 1.
                self.panel.refresh_config()
            finally:
                released.set()
            pump(self.root, lambda: self.panel._worker is None)
        self.assertIsNone(self.panel.result)
        self.assertIsNone(self.panel.analyzed_config)

    def test_worker_exception_is_inline_and_can_be_retried(self):
        with patch('controllab.core.frequency_analysis.analyze_frequency', side_effect=ValueError("模型不可计算")):
            self.assertTrue(self.panel.start())
            pump(self.root, lambda: self.panel._worker is None)
        self.assertIn("模型不可计算", self.status.get())
        self.assertIsNone(self.panel.result)
        with patch('controllab.core.frequency_analysis.analyze_frequency', return_value=FixtureResult()):
            self.assertTrue(self.panel.start())
            pump(self.root, lambda: self.panel._worker is None)
        self.assertIsNotNone(self.panel.result)

    def test_cooperative_cancel_is_not_shown_as_backend_failure(self):
        with patch('controllab.core.frequency_analysis.analyze_frequency', side_effect=SimulationCancelled()):
            self.assertTrue(self.panel.start())
            self.panel.cancel()
            pump(self.root, lambda: self.panel._worker is None)
        self.assertNotIn("分析未完成", self.status.get())
        self.assertIsNone(self.panel.result)

    def test_json_export_has_exact_snapshot_conditions_and_no_hardware_claim(self):
        result = self.accept_fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"health.json"
            self.assertTrue(self.panel.export_json(path))
            value = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(value["analysis"], asdict(result))
        self.assertEqual(value["config"], asdict(self.config))
        self.assertFalse(value["adopted_to_hardware"])
        self.assertIsNone(value["analysis"]["stats"]["gain_margin_db"])

    def test_stale_results_cannot_be_exported(self):
        self.accept_fixture()
        self.config.ki += .2
        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(self.panel.export_json(Path(directory)/"stale.json"))
            self.assertFalse(self.panel.export_svg(Path(directory)/"stale.svg"))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_export_failure_is_visible_and_leaves_current_result_usable(self):
        fixture = self.accept_fixture()
        with patch.object(Path, "write_text", side_effect=PermissionError("只读目录")):
            self.assertFalse(self.panel.export_json("ignored.json"))
        self.assertIn("只读目录", self.status.get())
        self.assertIs(self.panel.result, fixture)

    def test_svg_exports_visible_plot_and_rejects_details_tab(self):
        self.accept_fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"health.svg"
            self.assertTrue(self.panel.export_svg(path))
            ET.fromstring(path.read_text(encoding="utf-8"))
            self.assertIn("对数刻度", path.read_text(encoding="utf-8"))
            self.panel.tabs.select(self.panel.tabs.tabs()[-1])
            self.assertFalse(self.panel.export_svg(Path(directory)/"details.svg"))

    def test_crossing_table_lists_every_crossing_and_zero_values(self):
        result = FixtureResult()
        result.stats["gain_crossings"].append({"frequency_hz": 2., "phase_deg": -180., "phase_margin_deg": 0., "delay_phase_deg": 0.})
        result.stats["phase_crossings"].append({"frequency_hz": 2., "phase_deg": -180., "gain_db": -3., "gain_margin_db": 3.})
        self.panel.accept_result(result)
        rows = [self.panel.crossing_table.item(key, "values") for key in self.panel.crossing_table.get_children()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][-1], "0°")
        self.assertEqual(rows[2][-1], "3 dB")

    def test_empty_mpc_curves_still_show_method_conditions_and_terminal_poles(self):
        result = FixtureResult(f_hz=[], magnitude_db=[], phase_deg=[], sensitivity_db=[], closed_loop_db=[], open_loop_poles=[], zeros=[], method="mpc_terminal_lqr")
        result.stats.update(phase_margin_deg=None, gain_margin_db=None, phase_margin_status="not_applicable", gain_margin_status="not_applicable", closed_loop_stable=None, gain_crossings=[], bandwidth_hz=None, ms=None, fs_over_bandwidth=None)
        self.panel.accept_result(result)
        self.assertEqual(self.panel.plots["magnitude"].series, [])
        self.assertTrue(self.panel.plots["poles"].series)
        self.assertIn("mpc_terminal_lqr", self.panel.detail_note.get())
        self.assertEqual(self.panel.metric_values["stable"].get(), "未判定")
        self.assertEqual(self.panel.plots["poles"].series[0][0], "终端 LQR 参照极点")

    def test_actual_backend_pid_lqr_mpc_results_fit_same_ui_contract(self):
        from controllab.core.frequency_analysis import analyze_frequency
        for controller in ("pid", "lqr", "mpc"):
            with self.subTest(controller=controller):
                self.config = Config(controller=controller)
                result = analyze_frequency(self.config)
                self.panel.accept_result(result)
                self.assertEqual(asdict(self.panel.analyzed_config), asdict(self.config))
                if controller == "pid":
                    self.assertTrue(self.panel.plots["magnitude"].series)
                else:
                    self.assertEqual(self.panel.metric_values["pm"].get(), "不适用")
                    self.assertEqual(self.panel.plots["magnitude"].series, [])
                json.dumps(asdict(self.panel.result), allow_nan=False)

    def test_cascade_lists_inner_crossings_and_stability_separately(self):
        result = FixtureResult()
        result.stats["inner_loop"] = {"gain_crossings": [{"frequency_hz": 3., "phase_deg": -120., "phase_margin_deg": 60.}],
                                      "phase_crossings": [], "phase_margin_deg": 60., "gain_margin_db": None, "closed_loop_stable": True}
        self.panel.accept_result(result)
        rows = [self.panel.crossing_table.item(key, "values") for key in self.panel.crossing_table.get_children()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1][0], "速度内环增益交越")
        self.assertIn("速度闭环 名义稳定", self.panel.detail_note.get())

    def test_minimum_size_actions_and_scrollable_conditions_fit(self):
        # Real 1180x760 application leaves 932x459 for this nested panel.
        self.root.geometry("932x459")
        self.root.deiconify()
        self.root.update()
        for key, card in self.panel.metric_cards.items():
            self.assertGreaterEqual(card.winfo_width(), 120, key)
            self.assertLessEqual(card.winfo_x()+card.winfo_width(), self.panel.winfo_width(), key)
        self.assertLessEqual(self.panel.start_button.winfo_rootx()+self.panel.start_button.winfo_width(), self.root.winfo_rootx()+self.root.winfo_width())
        self.assertGreaterEqual(self.panel.plots["magnitude"].winfo_height(), 200)
        self.panel.tabs.select(self.panel.tabs.tabs()[-1])
        result = FixtureResult(explanation="适用条件及采样实现。\n"*60)
        self.panel.accept_result(result)
        self.root.update()
        self.assertGreater(self.panel.details_canvas.bbox("all")[3], self.panel.details_canvas.winfo_height())
        self.panel.details_canvas.yview_moveto(1)
        self.root.update()
        self.assertGreater(self.panel.details_canvas.yview()[0], 0)

    def test_return_callback_and_shutdown_are_reversible_without_toplevel(self):
        with patch("tkinter.Toplevel", side_effect=AssertionError("Unexpected child window")):
            self.panel.on_control()
            self.accept_fixture()
            self.panel.cancel()
            self.root.update()
        self.assertEqual(self.returned, [True])
        self.panel.shutdown()
        self.panel.shutdown()
        self.assertFalse(self.panel.start())


class FrequencyPlotTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def test_frequency_axis_uses_real_hz_at_equal_decade_spacing(self):
        plot = FrequencyPlot(self.root, "频率", "dB")
        plot.set_data([("L", PALETTE["blue"], [.1, 1, 10], [0, 1, 2], False)])
        elements = plot._elements()
        points = next(row[1] for row in elements if row[0] == "polyline")
        self.assertAlmostEqual(points[1][0]-points[0][0], points[2][0]-points[1][0])
        labels = [row[3] for row in elements if row[0] == "text"]
        self.assertTrue(all(value in labels for value in ("0.1", "1", "10")))
        self.assertIn("频率 f / Hz · 对数刻度", labels)
        ET.fromstring(plot.to_svg())

    def test_invalid_log_data_never_replaces_previous_valid_series(self):
        plot = FrequencyPlot(self.root, "频率", "dB")
        plot.set_data([("L", PALETTE["blue"], [1, 10], [0, 1], False)])
        before = copy.deepcopy(plot.series)
        for xs, ys in (([0, 1], [0, 1]), ([-1, 1], [0, 1]), ([10, 1], [0, 1]), ([1, 10], [0, float("nan")]), ([1, 10], [0])):
            with self.subTest(xs=xs, ys=ys), self.assertRaises(ValueError):
                plot.set_data([("L", PALETTE["blue"], xs, ys, False)])
            self.assertEqual(plot.series, before)

    def test_pole_plane_has_equal_scale_unit_circle_and_finite_svg(self):
        plot = FrequencyPlot(self.root, "极点", "", poles=True, width=700, height=270)
        plot.set_data([("closed", PALETTE["blue"], [.5, .5, -1.1], [.5, -.5, 0], False)])
        left, top, right, bottom, xmin, xmax, ymin, ymax = plot.geometry_data()
        self.assertAlmostEqual((right-left)/(xmax-xmin), (bottom-top)/(ymax-ymin))
        labels = [row[3] for row in plot._elements() if row[0] == "text"]
        self.assertIn("Re(z) · 单位圆 |z| = 1", labels)
        svg = plot.to_svg()
        document = ET.fromstring(svg)
        for element in document.iter():
            for key in ("x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "rx", "ry"):
                if key in element.attrib:
                    self.assertTrue(math.isfinite(float(element.attrib[key])))


if __name__ == "__main__":
    unittest.main()
