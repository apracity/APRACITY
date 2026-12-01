"""Integrated Tk workflows; encoded telemetry replaces physical COM devices."""
import copy
import csv
import json
import math
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
import unittest
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import patch

from controllab.app import App, ROOT
from controllab.core.control_core import Config, PRESETS, simulate
from controllab.core.data_analysis import ALGORITHMS
from controllab.io.experiment_state import load_project, save_project

OUT = ROOT / "verification" / "usability_tuning"


def pump(app, predicate=lambda: True, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        app.update()
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise AssertionError("UI operation exceeded its bounded timeout")
        time.sleep(0.01)


def idle_simulation(app):
    pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)


def capture_window(app, path):
    """Capture only this app's window, with a hard timeout.

    PrintWindow is avoided: it sends a synchronous WM_PRINT to the Tk window
    and could wedge the GUI thread inside ``app.update()``.  The native BitBlt
    runs in a disposable child process (see native_capture.py), the parent
    keeps pumping Tk, and a wedged child is killed and reported as a skip
    instead of hanging the suite.
    """
    import win32gui
    from tools.native_capture import capture_hwnd
    app.update_idletasks()
    hwnd = win32gui.GetParent(app.winfo_id())
    if not hwnd or not win32gui.IsWindow(hwnd):
        raise unittest.SkipTest(f"Own-window capture unavailable: no valid HWND for {app!r}")
    assert win32gui.GetWindowText(hwnd) == "经典控制实验室"
    result = capture_hwnd(hwnd, path, pump=app.update,
                          expected_title="经典控制实验室")
    if not result.ok:
        raise unittest.SkipTest(
            "Own-window native capture did not produce a screenshot: " + result.reason_text())


class WorkflowUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(parents=True, exist_ok=True)
        with patch.object(App, "reveal", lambda app: app.withdraw()):
            cls.app, cls.errors = App(), []
        cls.app.report_callback_exception = lambda kind, value, tb: cls.errors.append(f"{kind.__name__}: {value}")
        pump(cls.app, lambda: cls.app.trace is not None)
        idle_simulation(cls.app)

    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        if app.pending:
            app.after_cancel(app.pending)
        app.after_cancel(app._sim_poll_id)
        app.after_cancel(app._usage_poll_id)
        app.tuning_panel.shutdown()
        app.review_panel.shutdown()
        app.signal_lab.shutdown()
        app.identification.shutdown()
        app.debug_panel.shutdown()
        app.destroy()
        if cls.errors:
            raise AssertionError(cls.errors)

    def setUp(self):
        app = self.app
        app.auto.set(False)
        app.signal_lab.auto.set(False)
        app.cancel_simulation()
        idle_simulation(app)
        app.tuning_panel.cancel()
        pump(app, lambda: app.tuning_panel._worker is None)
        app._tuning_undo = None
        app.tuning_panel.undo_button.configure(state="disabled")
        app.debug_panel.disconnect()
        app.debug_panel.rows.clear()
        app.baseline, app.model_context = None, ""
        app.set_config(Config())
        app.identification.method.set(app.identification.METHODS["arx"])
        self.assertTrue(app.run())
        app.control_tabs.select(app.manual_page)
        lab = app.signal_lab
        lab._parameter_cache = {}
        lab.algorithm.set(ALGORITHMS["lowpass"])
        lab.load_demo()
        app.show_page("signal")
        app.update()

    def tearDown(self):
        self.assertEqual(self.errors, [], "Tk callback exception")

    def test_01_navigation_is_ordered_single_window_and_stable(self):
        app = self.app
        self.assertEqual(list(app.nav_buttons), ["debug", "signal", "data", "sim", "review", "help"])
        self.assertNotIn("guide", app.pages)
        self.assertNotIn("sources", app.pages)
        original = app.winfo_geometry()
        with patch("tkinter.Toplevel", wraps=tk.Toplevel) as windows:
            for _ in range(3):
                for page in app.pages:
                    app.show_page(page)
                    app.update()
                    self.assertEqual(app.winfo_geometry(), original)
            self.assertEqual(windows.call_count, 0)

    def test_02_nine_algorithms_effects_and_invalid_parameter_recovery(self):
        lab = self.app.signal_lab
        invalid = {"moving_average": ("window", "0"), "median": ("window", "0"),
                   "lowpass": ("cutoff", "10000"), "butterworth": ("cutoff", "10000"),
                   "notch": ("center", "10000"), "savgol": ("polyorder", "11"),
                   "kalman": ("r", "0"), "detrend": ("degree", "4")}
        for key, label in ALGORITHMS.items():
            with self.subTest(algorithm=key):
                lab.algorithm.set(label)
                self.assertTrue(lab.rebuild_parameters())
                self.assertTrue(lab.apply())
                result = lab.result
                self.assertEqual(len(result.processed), len(lab.dataset["t"]))
                self.assertTrue(all(math.isfinite(value) for value in result.processed))
                self.assertIn("rmse_processed", result.stats)
                difference = max(abs(a-b) for a, b in zip(result.processed, lab.dataset["signal"]))
                if key == "raw":
                    self.assertEqual(difference, 0)
                else:
                    self.assertGreater(difference, 0.005)
                    name, bad = invalid[key]
                    good = lab.values[name].get()
                    lab.values[name].set(bad)
                    self.assertFalse(lab.apply(quiet=True))
                    self.assertIs(lab.result, result)
                    self.assertIn("未应用", lab.feedback.get())
                    lab.values[name].set(good)
                    self.assertTrue(lab.apply())

    def test_03_coefficient_effect_and_cache_across_algorithm_switches(self):
        lab = self.app.signal_lab
        lab.values["cutoff"].set("2.75")
        self.assertTrue(lab.apply())
        slow = lab.result.processed[:]
        lab.values["cutoff"].set("15")
        self.assertTrue(lab.apply())
        self.assertGreater(max(abs(a-b) for a, b in zip(slow, lab.result.processed)), 0.1)
        lab.values["cutoff"].set("2.75")
        lab.apply()
        lab.algorithm.set(ALGORITHMS["kalman"])
        lab.rebuild_parameters()
        lab.values["q"].set("0.0123")
        lab.apply()
        lab.algorithm.set(ALGORITHMS["lowpass"])
        lab.rebuild_parameters()
        self.assertAlmostEqual(float(lab.values["cutoff"].get()), 2.75)
        lab.algorithm.set(ALGORITHMS["kalman"])
        lab.rebuild_parameters()
        self.assertAlmostEqual(float(lab.values["q"].get()), 0.0123)

    def test_04_inline_csv_maps_u_r_and_ms_without_extra_window(self):
        app, lab = self.app, self.app.signal_lab
        fixture = OUT / "mapped_fixture.csv"
        with fixture.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["timestamp_ms", "y", "u", "r"])
            for i in range(201):
                writer.writerow([5000+i*10, math.sin(i/20), i//50, 10])
        geometry = app.winfo_geometry()
        with patch("tkinter.Toplevel", wraps=tk.Toplevel) as windows:
            self.assertTrue(lab.open_import(fixture))
            app.update()
            self.assertEqual(lab.import_vars[0].get(), "timestamp_ms")
            self.assertTrue(lab.import_vars[4].get())
            self.assertEqual(lab.import_vars[5].get(), "u")
            self.assertEqual(lab.import_vars[6].get(), "r")
            self.assertTrue(lab.import_accept())
            app.update()
            self.assertEqual(windows.call_count, 0)
        self.assertEqual(app.winfo_geometry(), geometry)
        self.assertAlmostEqual(lab.dataset["t"][-1], 2)
        self.assertEqual(lab.dataset["u"][100], 2)
        self.assertEqual(lab.dataset["r"], [10.0]*201)
        self.assertIsNone(lab.dataset["truth"])
        self.assertNotIn("rmse_processed", lab.result.stats)

    def test_05_cl1_capture_to_raw_id_with_metadata_range_and_validation(self):
        app, debug, lab, panel = self.app, self.app.debug_panel, self.app.signal_lab, self.app.identification
        debug.start_demo()
        rows = []
        for _ in range(100):
            rows.extend(debug._demo_frames())
        self.assertEqual(debug.demo_parser.stats["crc_errors"], 0)
        self.assertEqual(debug.demo_parser.stats["accepted"], 1000)
        debug.disconnect()
        debug.rows = rows
        debug.draw_live()
        self.assertTrue(debug.publish(navigate=True))
        self.assertEqual(app.current_page, "signal")
        self.assertEqual(lab.dataset["u"], [row.u for row in rows])
        self.assertEqual(lab.dataset["r"], [row.r for row in rows])
        self.assertIsNone(lab.dataset["truth"])
        lab.values["cutoff"].set("2")
        self.assertTrue(lab.send_to_identification())
        self.assertEqual(app.current_page, "data")
        self.assertFalse(panel.processed.get())
        self.assertEqual(panel.dataset["raw_signal"], lab.dataset["signal"])
        self.assertEqual(panel.dataset["signal"], lab.result.processed)
        self.assertEqual(panel.dataset["processing"]["algorithm"], "lowpass")
        panel.select_range((1.0, 9.0))
        panel.open_loop.set(True)
        self.assertTrue(panel.fit())
        self.assertEqual(panel.fit_data["y"], [row.y for row in rows if 1 <= row.t_ms/1000 <= 9])
        self.assertAlmostEqual(panel.result.gain, 1.3, delta=0.12)
        self.assertAlmostEqual(panel.result.tau, 0.3, delta=0.06)
        self.assertGreater(panel.result.stats["validation_r2"], 0.98)
        self.assertEqual(panel.result.stats["train_end"], int(len(panel.fit_data["t"])*0.7))
        self.assertFalse(panel.result.stats["parameters_fit_on_validation"])

    def test_06_demo_id_transfers_explicit_increment_coordinates(self):
        app, panel = self.app, self.app.identification
        panel.load_demo()
        self.assertTrue(panel.fit())
        self.assertAlmostEqual(panel.result.gain, 1.4, places=9)
        self.assertAlmostEqual(panel.result.tau, 0.32, places=9)
        self.assertAlmostEqual(panel.result.delay, 0.04, places=9)
        self.assertAlmostEqual(panel.result.offset, 0.35, places=9)
        panel.transfer()
        idle_simulation(app)
        self.assertEqual(app.current_page, "sim")
        self.assertAlmostEqual(app.last_config.gain, 1.4)
        self.assertAlmostEqual(app.last_config.target, 1.0)
        self.assertIn("Δy", app.model_context)
        self.assertIn("0.35", app.model_context)
        self.assertIn("增量", app.summary.cget("text"))

    def test_07_target_cannot_replace_input_and_parameter_edits_invalidate_id(self):
        panel = self.app.identification
        panel.load_demo()
        self.assertTrue(panel.fit())
        panel.max_delay.set("4")
        self.assertIsNone(panel.result)
        self.assertEqual(str(panel.transfer_button.cget("state")), "disabled")
        data = dict(panel.dataset, u=None, r=[1.0]*len(panel.dataset["t"]))
        panel.set_data(data)
        self.assertFalse(panel.fit())
        self.assertIn("实际施加输入 u", panel.note.get())

    def test_08_cancelled_and_superseded_background_results_cannot_overwrite(self):
        app, started, release = self.app, threading.Event(), threading.Event()
        original = app.trace
        def controlled(config, cancel_event=None):
            if config.kp in (7.1, 6.9):
                started.set()
                if not release.wait(5):
                    raise RuntimeError("test synchronization timeout")
                return simulate(config)  # Deliberately complete despite cancellation.
            return simulate(config, cancel_event=cancel_event)
        with patch('controllab.app.simulate', side_effect=controlled):
            app.set_config(Config(kp=7.1, duration=1))
            app.run(background=True)
            pump(app, started.is_set)
            app.cancel_simulation()
            release.set()
            idle_simulation(app)
            self.assertIs(app.trace, original)
            started.clear()
            release.clear()
            app.set_config(Config(kp=6.9, duration=1))
            app.run(background=True)
            pump(app, started.is_set)
            app.set_config(Config(kp=1.5, duration=1))
            app.run(background=True)
            app.set_config(Config(kp=2.2, duration=1))
            app.run(background=True)
            release.set()
            idle_simulation(app)
        self.assertEqual(app.last_config.kp, 2.2)
        self.assertEqual(app.trace.y, simulate(Config(kp=2.2, duration=1)).y)

    def test_09_simulation_comparison_controllers_and_exports(self):
        app = self.app
        app.show_page("sim")
        app.pin_baseline()
        app.variables["kp"].set("2.1")
        self.assertTrue(app.run())
        self.assertIsNotNone(app.baseline)
        self.assertEqual(len(app.response_plot.series), 3)
        for suffix, method in (("07", "lqr"), ("08", "mpc")):
            preset = next(value for key, value in PRESETS.items() if key.startswith(suffix))
            app.set_config(copy.deepcopy(preset))
            self.assertTrue(app.run())
            self.assertEqual(app.last_config.controller, method)
            self.assertTrue(all(math.isfinite(value) for value in app.trace.y))
            self.assertLess(max(abs(value) for value in app.trace.u), preset.limit+1e-10)
            self.assertIn(method.upper(), app.trace.controller_info)
            self.assertEqual(str(app.export_menu.entrycget("导出 C 控制器", "state")), "disabled")
        app.set_config(Config())
        self.assertTrue(app.run())
        with patch('controllab.app.filedialog.asksaveasfilename', return_value=str(OUT/"response.csv")):
            app.export_csv()
        with patch('controllab.app.filedialog.asksaveasfilename', return_value=str(OUT/"response.svg")):
            app.export_svg()
        with patch('controllab.app.filedialog.askdirectory', return_value=str(OUT)), patch('controllab.app.messagebox.askyesno', return_value=True):
            app.export_controller()
        self.assertTrue((OUT/"response.csv").read_text(encoding="utf-8-sig").startswith("time_s,reference"))
        self.assertIn("clipPath", (OUT/"response.svg").read_text(encoding="utf-8"))
        self.assertIn("Control_Update", (OUT/"control_pid.c").read_text(encoding="utf-8"))
        app.variables["kp"].set("invalid")
        self.assertFalse(app.run(quiet=True))

    def test_10_project_roundtrip_and_invalid_restore_are_transactional(self):
        app, lab, panel = self.app, self.app.signal_lab, self.app.identification
        panel.load_demo()
        data = panel.dataset
        lab.set_data(data["t"], data["signal"], name="roundtrip", u=data["u"], r=data["r"])
        lab.values["cutoff"].set("3.7")
        lab.apply()
        app.model_context = "增量工作点 0.35"
        app.pin_baseline()
        original = copy.deepcopy(app.project_payload())
        path = OUT/"roundtrip.clab.json"
        save_project(path, original)
        app.set_config(Config(kp=4.8, model="second"))
        lab.algorithm.set(ALGORITHMS["raw"])
        lab.load_demo()
        app.restore_experiment(load_project(path))
        idle_simulation(app)
        self.assertEqual(asdict(app.last_config), original["config"])
        self.assertEqual(lab.key(), "lowpass")
        self.assertAlmostEqual(float(lab.values["cutoff"].get()), 3.7)
        for key in ("t", "signal", "u", "r", "truth", "name"):
            self.assertEqual(lab.dataset[key], original["dataset"][key])
        self.assertEqual(asdict(app.baseline[0]), original["baseline"]["trace"])
        self.assertEqual(app.model_context, "增量工作点 0.35")
        before = copy.deepcopy(app.project_payload())
        for invalid in (dict(before, version=100), dict(before, signal_params={"cutoff": -1})):
            with self.assertRaises(ValueError):
                app.restore_experiment(invalid)
            self.assertEqual(app.project_payload(), before)

    def test_12_empty_project_clears_old_identification_and_bad_context_is_transactional(self):
        app, panel = self.app, self.app.identification
        panel.load_demo()
        self.assertTrue(panel.fit())
        before = copy.deepcopy(app.project_payload())
        invalid = dict(before, identification={"model_context": []})
        with self.assertRaises(ValueError):
            app.restore_experiment(invalid)
        self.assertEqual(app.project_payload(), before)
        app.restore_experiment({"version": 1, "config": {}, "dataset": None})
        idle_simulation(app)
        self.assertIsNone(panel.dataset)
        self.assertIsNone(panel.result)
        self.assertEqual(panel.output_plot.series, [])
        self.assertIsNone(app.signal_lab.dataset)

    def test_13_cancel_also_stops_debounced_restart(self):
        app = self.app
        app.auto.set(True)
        app.variables["kp"].set("3.25")
        app.schedule()
        self.assertIsNotNone(app.pending)
        app.cancel_simulation()
        self.assertIsNone(app.pending)
        generation, old_trace = app._sim_generation, app.trace
        deadline = time.monotonic() + 0.8
        pump(app, lambda: time.monotonic() >= deadline)
        self.assertEqual(app._sim_generation, generation)
        self.assertIs(app.trace, old_trace)

    def test_11_async_id_result_ignored_after_range_edit(self):
        panel = self.app.identification
        panel.load_demo()
        from controllab.core.model_identification import identify_model
        started, release = threading.Event(), threading.Event()
        def controlled(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise RuntimeError("test identification synchronization timeout")
            return identify_model(*args, **kwargs)
        with patch('controllab.ui.identification_ui.identify_model', side_effect=controlled):
            self.assertTrue(panel.fit(background=True))
            pump(self.app, started.is_set)
            panel.start.set("1.0")
            release.set()
            deadline = time.monotonic()+0.3
            pump(self.app, lambda: time.monotonic() >= deadline)
        self.assertIsNone(panel.result)
        self.assertEqual(str(panel.transfer_button.cget("state")), "disabled")

    def test_14_interactive_help_dispatches_actual_workflow_without_window(self):
        app, guide, panel = self.app, self.app.usage_guide, self.app.identification
        with patch("tkinter.Toplevel", wraps=tk.Toplevel) as windows:
            app.show_page("signal")
            app.show_usage()
            self.assertEqual(app.current_page, "help")
            self.assertEqual(guide.content.title, "数据处理")
            guide.overview("overview")
            guide.invoke_step(1)
            self.assertEqual(app.current_page, "sim")
            pump(app, lambda: app.tuning_panel._worker is None)
            self.assertIsNotNone(panel.dataset["u"])
            app.show_page("data")
            app.show_usage()
            guide.update_context("data", app.usage_context())
            self.assertEqual(guide.content.title, "模型辨识")
            self.assertTrue(guide.content.steps[1].enabled)
            guide.invoke_step(1)
            pump(app, lambda: panel.result is not None)
            app.show_usage()
            guide.update_context("data", app.usage_context())
            self.assertTrue(guide.content.steps[2].enabled)
            guide.invoke_step(2)
            idle_simulation(app)
            self.assertEqual(app.current_page, "sim")
            self.assertEqual(windows.call_count, 0)

    def test_15_guided_example_recommendation_review_apply_and_undo(self):
        app, tuning = self.app, self.app.tuning_panel
        app.set_config(Config(kp=0.1, ki=0, kd=0, dt=0.02, duration=3))
        self.assertTrue(app.run())
        before = asdict(app.get_config())
        self.assertTrue(app.run_guided_example())
        pump(app, lambda: tuning._worker is None, timeout=20)
        self.assertIsNotNone(tuning.result, tuning.note.get())
        result = tuning.result
        self.assertEqual(asdict(app.get_config()), before, "Recommendation must wait for explicit adoption")
        self.assertLess(result.after_score, result.before_score)
        self.assertEqual(str(tuning.apply_button.cget("state")), "normal")
        self.assertGreaterEqual(len(tuning.response_plot.series), 2)
        self.assertTrue(tuning.apply_recommendation())
        self.assertEqual(asdict(app.get_config()), asdict(result.config))
        self.assertEqual(app.control_tabs.select(), str(app.manual_page))
        self.assertIn("仅采用到本地仿真", app.model_context)
        self.assertIsNotNone(app.baseline)
        tuning.undo()
        idle_simulation(app)
        self.assertEqual(asdict(app.get_config()), before)
        self.assertEqual(str(tuning.undo_button.cget("state")), "disabled")

    def test_16_recommendation_rejects_missing_processed_and_stale_models(self):
        app, tuning, panel = self.app, self.app.tuning_panel, self.app.identification
        panel.clear()
        self.assertFalse(tuning.start())
        self.assertIn("辨识", tuning.note.get())
        panel.load_demo()
        self.assertTrue(panel.fit())
        panel.processed.set(True)
        self.assertFalse(tuning.start())
        self.assertIn("原始", tuning.note.get())
        panel.processed.set(False)
        self.assertTrue(app.open_auto_tuning(start=True))
        pump(app, lambda: tuning._worker is None, timeout=20)
        self.assertIsNotNone(tuning.result, tuning.note.get())
        before = asdict(app.get_config())
        panel.start.set("1.0")
        self.assertFalse(tuning.apply_recommendation())
        self.assertEqual(asdict(app.get_config()), before)
        self.assertEqual(str(tuning.apply_button.cget("state")), "disabled")

    def test_17_control_plus_minus_respects_custom_step_and_invalid_step(self):
        app = self.app
        app.field_steps["kp"].set("0.05")
        app.variables["kp"].set("1.6")
        app.field_adjusters["kp"][1].invoke()
        self.assertAlmostEqual(float(app.variables["kp"].get()), 1.65)
        app.field_adjusters["kp"][0].invoke()
        self.assertAlmostEqual(float(app.variables["kp"].get()), 1.6)
        app.field_steps["kp"].set("-1")
        self.assertFalse(app.adjust_field("kp", 1))
        self.assertAlmostEqual(float(app.variables["kp"].get()), 1.6)
        app.field_steps["kp"].set("0.1")
        self.assertFalse(app.adjust_field("wn", 1), "Unavailable model parameters must stay disabled")

    def test_90_screenshots_and_toolbar_bounds_at_both_supported_sizes(self):
        app, debug = self.app, self.app.debug_panel
        app.deiconify()
        app.identification.load_demo()
        app.identification.fit()
        debug.start_demo()
        rows = []
        for _ in range(80):
            rows.extend(debug._demo_frames())
        debug.disconnect()
        debug.rows = rows
        debug.draw_live()
        self.assertTrue(app.open_auto_tuning(start=True))
        pump(app, lambda: app.tuning_panel._worker is None, timeout=20)
        self.assertIsNotNone(app.tuning_panel.result, app.tuning_panel.note.get())
        findings = []
        for width, height in ((1460, 940), (1180, 760)):
            app.geometry(f"{width}x{height}")
            pump(app, lambda: not app.host.busy)
            for page in app.pages:
                app.show_page(page)
                if page == "sim":
                    app.control_tabs.select(app.manual_page)
                if page == "help":
                    app.usage_guide.overview("overview")
                app.update()
                capture_window(app, OUT/f"{page}_{width}x{height}.png")
                if page == "sim":
                    for _label, value in app.metric_values:
                        self.assertLessEqual(value.metric_font.measure(value.cget("text")), value.master.winfo_width()-28)
                self.check_viewport(app.pages[page], page, width, height, findings)
            app.open_auto_tuning()
            plots = app.tuning_panel.response_plot.master.master
            for index, label in enumerate(("response", "input", "metrics")):
                plots.select(index)
                app.update()
                if label == "metrics":
                    app.tuning_panel.metrics_canvas.yview_moveto(0)
                    app.update()
                capture_window(app, OUT/f"tuning_{label}_{width}x{height}.png")
                self.check_viewport(app.tuning_page, "tuning_"+label, width, height, findings)
                if label == "metrics":
                    canvas = app.tuning_panel.metrics_canvas
                    region = list(map(float, app.tk.splitlist(canvas.cget("scrollregion"))))
                    self.assertEqual(len(app.tuning_panel.table.get_children()), 4)
                    self.assertTrue(app.tuning_panel.detail_note.get())
                    if width == 1180:
                        self.assertGreater(region[3]-region[1], canvas.winfo_height(), "Long recommendation details must remain scrollable at minimum size")
                    if region[3]-region[1] > canvas.winfo_height():
                        app.tuning_panel.scroll_metrics(SimpleNamespace(delta=-120))
                        app.update()
                        self.assertGreater(canvas.yview()[0], 0, "Wheel must scroll the complete metrics and explanation area")
                    canvas.yview_moveto(1)
                    app.update()
                    self.assertAlmostEqual(canvas.yview()[1], 1, places=3)
                    detail_bottom = app.tuning_panel.detail_text.winfo_rooty()+app.tuning_panel.detail_text.winfo_height()
                    self.assertLessEqual(detail_bottom, canvas.winfo_rooty()+canvas.winfo_height()+2)
                    capture_window(app, OUT/f"tuning_metrics_bottom_{width}x{height}.png")
            for topic in ("signal", "data", "sim", "debug"):
                app.usage_guide.overview(topic)
                app.show_page("help")
                app.update()
                capture_window(app, OUT/f"help_{topic}_{width}x{height}.png")
                self.check_viewport(app.pages["help"], "help_"+topic, width, height, findings)
        (OUT/"layout_findings.json").write_text(json.dumps(findings, ensure_ascii=False, indent=2), encoding="utf-8")
        app.geometry("1460x940")
        app.show_page("signal")
        pump(app, lambda: not app.host.busy)
        self.assertEqual(findings, [], "Clipped controls or toolbar bounds; see layout_findings.json")

    @staticmethod
    def in_selected_pane(widget):
        child = widget
        while child.master is not None:
            parent = child.master
            if (isinstance(parent, ttk.Notebook) and str(child) in parent.tabs()
                    and str(child) != parent.select()):
                return False
            child = parent
        return True

    def check_viewport(self, parent, page, width, height, findings):
        app = self.app
        page_left, page_top = parent.winfo_rootx(), parent.winfo_rooty()
        page_right, page_bottom = page_left+parent.winfo_width(), page_top+parent.winfo_height()
        for widget in self.widgets(parent):
            if widget.winfo_class() not in ("TButton", "Button", "TMenubutton", "Menubutton", "TCombobox", "TEntry"):
                continue
            if (not widget.winfo_ismapped() or self.in_scroll_canvas(widget)
                    or not self.in_selected_pane(widget)):
                continue
            if widget.winfo_class() in ("Button", "Menubutton"):
                font = tkfont.Font(root=app, font=widget.cget("font"))
                padding = 2*widget.winfo_pixels(widget.cget("padx"))+2*widget.winfo_pixels(widget.cget("borderwidth"))
            elif widget.winfo_class() in ("TButton", "TMenubutton"):
                style_name = widget.cget("style") or widget.winfo_class()
                style = ttk.Style(app)
                font = tkfont.Font(root=app, font=style.lookup(style_name, "font"))
                values = app.tk.splitlist(style.lookup(style_name, "padding") or "0")
                horizontal = [widget.winfo_pixels(value) for value in values]
                padding = 2*horizontal[0] if len(horizontal) < 3 else horizontal[0]+horizontal[2]
                if widget.winfo_class() == "TMenubutton":
                    padding += 16
            else:
                font, padding = None, 0
            if font is not None and widget.winfo_width()+2 < font.measure(widget.cget("text"))+padding:
                findings.append({"page": page, "size": [width,height], "widget": str(widget), "issue": "button label clipped", "text": widget.cget("text"),
                                 "available": widget.winfo_width(), "text_and_padding": font.measure(widget.cget("text"))+padding})
            x, y = widget.winfo_rootx()-app.winfo_rootx(), widget.winfo_rooty()-app.winfo_rooty()
            if x < 0 or y < 0 or x+widget.winfo_width() > app.winfo_width()+2 or y+widget.winfo_height() > app.winfo_height()+2:
                findings.append({"page": page, "size": [width, height], "widget": str(widget), "bounds": [x,y,widget.winfo_width(),widget.winfo_height()]})
            wx, wy = widget.winfo_rootx(), widget.winfo_rooty()
            if wx < page_left-2 or wy < page_top-2 or wx+widget.winfo_width() > page_right+2 or wy+widget.winfo_height() > page_bottom+2:
                findings.append({"page": page, "size": [width,height], "widget": str(widget), "issue": "clipped by workspace container",
                                 "bounds": [wx-page_left,wy-page_top,widget.winfo_width(),widget.winfo_height()],
                                 "container": [parent.winfo_width(),parent.winfo_height()]})
        if page == "sim":
            for key, label in app.field_labels.items():
                if label.winfo_ismapped():
                    font = tkfont.Font(root=app, font=label.cget("font"))
                    if font.measure(label.cget("text")) > label.winfo_width()+2:
                        findings.append({"page": page,"size": [width,height],"widget": str(label),"issue": "parameter caption clipped",
                                         "key": key,"text": label.cget("text"),"available": label.winfo_width(),"required": font.measure(label.cget("text"))})

    @staticmethod
    def widgets(parent):
        for child in parent.winfo_children():
            yield child
            yield from WorkflowUITests.widgets(child)

    @staticmethod
    def in_scroll_canvas(widget):
        ancestor = widget.master
        while ancestor is not None:
            if ancestor.winfo_class() == "Canvas":
                return True
            ancestor = getattr(ancestor, "master", None)
        return False


if __name__ == "__main__":
    unittest.main(verbosity=2)
